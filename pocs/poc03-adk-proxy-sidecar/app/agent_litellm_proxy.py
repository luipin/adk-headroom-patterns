"""Mode 2B: ADK LiteLlm pointed at a Headroom HTTP Proxy Sidecar for multi-model fleets."""

from __future__ import annotations

import os
from typing import Any

from google.adk.agents import Agent
from google.adk.models.lite_llm import LiteLlm

from shared.mock_data import make_gke_pod_metrics

PROXY_BASE = os.getenv("HEADROOM_PROXY_URL", "http://127.0.0.1:8787").rstrip("/") + "/v1"


def get_pod_metrics(namespace: str) -> dict[str, Any]:
    """Fetches Kubernetes pod health metrics."""
    return make_gke_pod_metrics(namespace=namespace, count=180)


def build_proxied_litellm_agent(
    *,
    model: str = "openai/gpt-4o",
    api_base: str = PROXY_BASE,
) -> Agent:
    """Creates a multi-model ADK agent routed through a Headroom HTTP sidecar."""
    return Agent(
        name="proxied_multimodel_agent",
        model=LiteLlm(model=model, api_base=api_base),
        instruction="You are an SRE assistant. Diagnose cluster anomalies using get_pod_metrics.",
        tools=[get_pod_metrics],
    )
