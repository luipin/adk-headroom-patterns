"""Mode 1C: ADK LiteLlm + Headroom's official 3-line HeadroomCallback (Multi-Model).

Best for multi-model ADK fleets (Claude on Vertex, Anthropic, OpenAI, Bedrock, vLLM).
For pure-Gemini agents on Vertex AI, prefer POC 01 (Pattern 1A BasePlugin) to keep
native Gemini features and full Gear 2 SmartCrusher control.
"""

from __future__ import annotations

import os
from typing import Any

os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

import litellm
from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm
from headroom.integrations.litellm_callback import HeadroomCallback

from shared.mock_data import make_gke_pod_metrics


def register_headroom_callback(min_tokens: int = 200) -> HeadroomCallback:
    """Registers Headroom's official LiteLLM callback once at app startup."""
    cb = HeadroomCallback(min_tokens=min_tokens)
    litellm.callbacks = [cb]
    return cb


def get_pod_metrics(namespace: str) -> dict[str, Any]:
    """Fetches Kubernetes pod health metrics."""
    return make_gke_pod_metrics(namespace=namespace, count=180)


def build_multimodel_agent(model: str = "vertex_ai/claude-sonnet-4-5") -> Agent:
    """Builds an ADK agent backed by LiteLlm + HeadroomCallback."""
    register_headroom_callback(min_tokens=200)
    return Agent(
        name="multimodel_sre_agent",
        model=LiteLlm(model=model),
        instruction="You are a multi-model SRE assistant. Use get_pod_metrics to find anomalies.",
        tools=[get_pod_metrics],
    )


root_agent = build_multimodel_agent(
    model=os.getenv("LITELLM_MODEL", "openai/gpt-4o")
)
