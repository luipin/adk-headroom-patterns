"""Offline demo for POC 05: Mode 1C ADK LiteLlm + Official HeadroomCallback.

Exercises HeadroomCallback.async_pre_call_hook() directly (the exact hook LiteLLM
invokes before sending HTTP requests to Claude / OpenAI / vLLM) — zero API keys needed!

Run from repo root:
    uv run python pocs/poc05-adk-litellm-callback/demo.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

REPO_ROOT = Path(__file__).resolve().parents[2]
POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(POC_DIR))

from headroom.integrations.litellm_callback import HeadroomCallback
from headroom.tokenizers import get_tokenizer

from app.agent import build_multimodel_agent
from shared.mock_data import make_gke_pod_metrics


async def run_demo() -> dict:
    agent = build_multimodel_agent(model="openai/gpt-4o")
    cb = HeadroomCallback(min_tokens=200)
    tok = get_tokenizer("gpt-4o")

    raw_pods = json.dumps(make_gke_pod_metrics(namespace="prod-checkout", count=180))
    data = {
        "model": "openai/gpt-4o",
        "messages": [
            {"role": "system", "content": "You are an SRE triage assistant."},
            {"role": "user", "content": "Find any failing pods in the cluster."},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_pod_metrics", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": raw_pods},
        ],
    }

    tokens_before = tok.count_text(data["messages"][-1]["content"])
    optimized = await cb.async_pre_call_hook(
        user_api_key_dict=None,
        cache=None,
        data=data,
        call_type="acompletion",
    )
    after_content = optimized["messages"][-1]["content"]
    tokens_after = tok.count_text(after_content)
    savings_pct = (1.0 - tokens_after / tokens_before) * 100.0

    return {
        "agent_name": agent.name,
        "model": agent.model.model,
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "savings_pct": savings_pct,
        "outlier_kept": "OOMKilled" in after_content,
    }


async def main() -> None:
    print("=" * 74)
    print("POC 05: Mode 1C — ADK LiteLlm + Official 3-Line HeadroomCallback")
    print("=" * 74)
    out = await run_demo()
    print(f"\n• ADK Agent         : {out['agent_name']} (model={out['model']})")
    print(f"• Tool tokens       : {out['tokens_before']:,} -> {out['tokens_after']:,} ({out['savings_pct']:.1f}% saved)")
    print(f"• Outlier preserved : {out['outlier_kept']} (OOMKilled)")
    print("\nNote: HeadroomCallback uses default headroom.compress() (Gear 1 CSV by default).")
    print("      For native Vertex AI Gemini + 90% Gear 2 savings, prefer POC 01 (BasePlugin).")


if __name__ == "__main__":
    asyncio.run(main())
