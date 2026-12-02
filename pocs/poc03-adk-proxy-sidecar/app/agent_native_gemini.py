"""Mode 2A: Native ADK Gemini pointed at Headroom HTTP Proxy Sidecar (ZERO LiteLLM!).

Works identically for BOTH:
  - Native Vertex AI Gemini (`GOOGLE_GENAI_USE_VERTEXAI=TRUE` + Workload Identity / ADC)
  - Google AI Studio (`GOOGLE_GENAI_USE_VERTEXAI=FALSE` + `GEMINI_API_KEY`)

Notice zero Headroom imports are needed inside your ADK application code!
"""

from __future__ import annotations

import os
from typing import Any

from google.adk.agents import Agent
from google.adk.models.google_llm import Gemini

from shared.mock_data import make_gke_pod_metrics

PROXY_URL = os.getenv("HEADROOM_PROXY_URL", "http://127.0.0.1:8787")


def get_pod_metrics(namespace: str) -> dict[str, Any]:
    """Fetches Kubernetes pod health metrics (proxy compresses response transparently)."""
    return make_gke_pod_metrics(namespace=namespace, count=180)


def build_proxied_gemini_agent(
    *,
    model: str = "gemini-2.5-flash",
    proxy_url: str = PROXY_URL,
) -> Agent:
    """Creates a native ADK Gemini agent routed through a Headroom sidecar proxy."""
    proxied_model = Gemini(model=model, base_url=proxy_url)
    return Agent(
        name="proxied_gemini_sre_agent",
        model=proxied_model,
        instruction=(
            "You are an SRE assistant. Use get_pod_metrics to investigate issues. "
            "The Headroom sidecar transparently compresses large payloads and injects headroom_retrieve."
        ),
        tools=[get_pod_metrics],
    )


root_agent = build_proxied_gemini_agent()
