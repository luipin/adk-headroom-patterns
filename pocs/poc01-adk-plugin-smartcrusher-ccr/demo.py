"""Offline runnable 3-way benchmark for POC 01 (Zero API keys required!).

Compares:
  1. Raw Baseline (no compression)
  2. Gear 1: Default Lossless CSV SmartCrusher (lossless_min_savings_ratio=0.15)
  3. Gear 2: Tuned Lossy SmartCrusher (ratio=0.99, factor_out_constants=True) + CCR

Run from repo root:
    uv run python pocs/poc01-adk-plugin-smartcrusher-ccr/demo.py
"""

from __future__ import annotations

import asyncio
import json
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
from headroom.tokenizers import get_tokenizer

from app.headroom_plugin import HeadroomToolPlugin
from app.tools import ccr_store, get_pod_metrics, headroom_retrieve


class TriageStubLlm(BaseLlm):
    """Deterministic offline LLM driving a 2-step triage + CCR recovery flow."""

    model: str = "offline-stub"
    step: int = 0
    seen_tool_payloads: list[dict] = []

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        # Capture latest function_response sent into the LLM
        if llm_request.contents and llm_request.contents[-1].parts:
            for p in llm_request.contents[-1].parts:
                if p.function_response:
                    self.seen_tool_payloads.append(
                        {
                            "name": p.function_response.name,
                            "response": p.function_response.response,
                        }
                    )

        self.step += 1
        if self.step == 1:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="get_pod_metrics",
                                args={"namespace": "prod-checkout"},
                            )
                        )
                    ],
                )
            )
        elif self.step == 2:
            # If compressed, also test CCR recovery for dropped routine pod #42!
            last = self.seen_tool_payloads[-1]["response"]
            ccr_hash = last.get("_ccr_hash")
            if ccr_hash:
                yield LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                function_call=types.FunctionCall(
                                    name="headroom_retrieve",
                                    args={
                                        "content_hash": ccr_hash,
                                        "search_term": "checkout-worker-042",
                                        "limit": 5,
                                    },
                                )
                            )
                        ],
                    )
                )
                return
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text="Triage complete (uncompressed baseline).")],
                )
            )
        else:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text="Outlier pod #097 (OOMKilled) spotted immediately; routine pod #042 recovered via CCR."
                        )
                    ],
                )
            )


async def run_strategy(label: str, plugin: HeadroomToolPlugin | None) -> dict:
    llm = TriageStubLlm()
    agent = LlmAgent(
        name="sre_triage",
        model=llm,
        instruction="Triage pods and recover routine details via headroom_retrieve if needed.",
        tools=[get_pod_metrics, headroom_retrieve],
    )
    app = App(name="poc01", root_agent=agent, plugins=[plugin] if plugin else [])
    runner = InMemoryRunner(app=app)
    session = await runner.session_service.create_session(app_name="poc01", user_id="demo")

    async for _ in runner.run_async(
        user_id="demo",
        session_id=session.id,
        new_message=types.Content(
            role="user",
            parts=[types.Part.from_text(text="Find anomalies and check build_sha on worker-042.")],
        ),
    ):
        pass

    tok = get_tokenizer("gemini-2.5-flash")
    first_tool_resp = llm.seen_tool_payloads[0]["response"]
    first_json = json.dumps(first_tool_resp, default=str)
    first_tokens = tok.count_text(first_json)
    outlier_kept = "OOMKilled" in first_json and "CrashLoopBackOff" in first_json
    routine_recovered = any(
        "sha-routine-042" in json.dumps(item["response"], default=str)
        for item in llm.seen_tool_payloads
    )
    ccr_calls = sum(1 for item in llm.seen_tool_payloads if item["name"] == "headroom_retrieve")

    return {
        "label": label,
        "tool_tokens": first_tokens,
        "outlier_kept_turn1": outlier_kept,
        "routine_recovered": routine_recovered,
        "ccr_calls": ccr_calls,
    }


async def main() -> None:
    print("=" * 74)
    print("POC 01: ADK BasePlugin (after_tool_callback) + SmartCrusher + Sliced CCR")
    print("=" * 74)

    baseline = await run_strategy("1. Raw Baseline (No Plugin)", None)
    gear1 = await run_strategy(
        "2. Gear 1: Default Lossless CSV (ratio=0.15)",
        HeadroomToolPlugin(store=ccr_store, lossless_min_savings_ratio=0.15),
    )
    gear2 = await run_strategy(
        "3. Gear 2: Lossy + Constants + CCR (ratio=0.99)",
        HeadroomToolPlugin(store=ccr_store, lossless_min_savings_ratio=0.99, factor_out_constants=True),
    )

    base_tok = baseline["tool_tokens"]
    print(f"\n{'Strategy':<48} {'Tokens':>8} {'Saved':>8} {'Outlier':>8} {'CCR':>5}")
    print("-" * 80)
    for row in [baseline, gear1, gear2]:
        saved_pct = (1.0 - row["tool_tokens"] / base_tok) * 100.0
        print(
            f"{row['label']:<48} {row['tool_tokens']:>8,} {saved_pct:>7.1f}% "
            f"{str(row['outlier_kept_turn1']):>8} {row['ccr_calls']:>5}"
        )
    print("\nRoutine needle (checkout-worker-042 / sha-routine-042) recovered via CCR:", gear2["routine_recovered"])


if __name__ == "__main__":
    asyncio.run(main())
