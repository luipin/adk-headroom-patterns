"""Offline demo for POC 02: Rust LogCompressor + HTMLExtractor + CacheAligner + CrossTurnDedup.

Run from repo root:
    uv run python pocs/poc02-adk-plugin-logs-html-dedup/demo.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import AsyncGenerator

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

REPO_ROOT = Path(__file__).resolve().parents[2]
POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(POC_DIR))

from google.adk.agents import LlmAgent
from google.adk.apps.app import App
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types
from headroom.cache.compression_store import CompressionStore

from app.plugins import PrefixSafeDedupPlugin, UnstructuredCompressorPlugin
from app.tools import fetch_ci_build_log, fetch_incident_runbook_html
from shared.mock_data import make_repeated_source_file


class DevOpsStubLlm(BaseLlm):
    model: str = "offline-stub"
    step: int = 0
    captured_contents: list[list[str]] = []
    captured_tool_responses: list[dict] = []

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        texts = [
            p.text
            for c in (llm_request.contents or [])
            for p in (c.parts or [])
            if p.text
        ]
        self.captured_contents.append(texts)
        if llm_request.contents and llm_request.contents[-1].parts:
            for p in llm_request.contents[-1].parts:
                if p.function_response:
                    self.captured_tool_responses.append(p.function_response.response)

        self.step += 1
        if self.step == 1:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="fetch_ci_build_log", args={"job_id": "ci-901"}
                            )
                        )
                    ],
                )
            )
        elif self.step == 2:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="fetch_incident_runbook_html", args={"incident_id": "INC-2026-409"}
                            )
                        )
                    ],
                )
            )
        else:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text="Diagnosed ERR_UPSTREAM_504_GATEWAY and runbook OPS-8841.")],
                )
            )


async def run_demo() -> dict:
    store = CompressionStore()
    unstructured = UnstructuredCompressorPlugin(store=store)
    dedup = PrefixSafeDedupPlugin()
    llm = DevOpsStubLlm()

    # Deliberately embed a volatile UUID + ISO-8601 timestamp in instruction so
    # CacheAligner demonstrates its detector-only prefix-drift warning!
    volatile_instruction = (
        "You are a DevOps assistant. Boot time: 2026-12-01T14:22:00Z. "
        "Request ID: 550e8400-e29b-41d4-a716-446655440000."
    )
    agent = LlmAgent(
        name="devops_agent",
        model=llm,
        instruction=volatile_instruction,
        tools=[fetch_ci_build_log, fetch_incident_runbook_html],
    )
    app = App(name="poc02", root_agent=agent, plugins=[unstructured, dedup])
    runner = InMemoryRunner(app=app)
    session = await runner.session_service.create_session(app_name="poc02", user_id="demo")

    source_blob = make_repeated_source_file(45)

    # Turn 1: User pastes a source file + triggers CI log & HTML runbook tool calls
    async for _ in runner.run_async(
        user_id="demo",
        session_id=session.id,
        new_message=types.Content(role="user", parts=[types.Part.from_text(text=source_blob)]),
    ):
        pass

    # Turn 2: User pastes the SAME source file again with a 1-line note -> CrossTurnDedup fires!
    async for _ in runner.run_async(
        user_id="demo",
        session_id=session.id,
        new_message=types.Content(
            role="user",
            parts=[types.Part.from_text(text=source_blob + "\n# Please double check tier_12")],
        ),
    ):
        pass

    return {
        "unstructured_stats": unstructured.stats,
        "cache_warnings": dedup.cache_warnings,
        "dedup_events": dedup.dedup_events,
        "tool_responses": llm.captured_tool_responses,
        "turn0_unchanged": llm.captured_contents[-1][0] == source_blob,
    }


async def main() -> None:
    print("=" * 74)
    print("POC 02: Rust LogCompressor + HTMLExtractor + CacheAligner + CrossTurnDedup")
    print("=" * 74)
    out = await run_demo()

    print("\n1. Mode 1A (after_tool_callback) — Unstructured Compression:")
    for st in out["unstructured_stats"]:
        pct = (1.0 - st["chars_after"] / st["chars_before"]) * 100.0
        print(f"   • {st['transform']:<22} ({st['tool']}): {st['chars_before']:,} -> {st['chars_after']:,} chars ({pct:.1f}% saved)")

    print("\n2. Mode 1B (before_model_callback) — CacheAligner (Detector-Only):")
    for w in out["cache_warnings"]:
        print(f"   • Warning: {w}")

    print("\n3. Mode 1B (before_model_callback) — Prefix-Monotonic CrossTurnDedup:")
    for ev in out["dedup_events"]:
        pct = (1.0 - ev["chars_after"] / ev["chars_before"]) * 100.0
        print(f"   • Turn {ev['turn_index']}: {ev['chars_before']:,} -> {ev['chars_after']:,} chars ({pct:.1f}% saved)")
    print(f"   • Turn 0 byte-identical (KV-cache preserved): {out['turn0_unchanged']}")


if __name__ == "__main__":
    asyncio.run(main())
