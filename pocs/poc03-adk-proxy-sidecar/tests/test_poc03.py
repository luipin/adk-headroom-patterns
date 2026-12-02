"""Offline pytest suite for POC 03 (Mode 2A & 2B HTTP Proxy Sidecar)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from shared.poc_loader import load_poc_module

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

POC_DIR = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
async def test_mode2a_routing_and_mode2b_tool_compression():
    demo_mod = load_poc_module(POC_DIR, "demo.py", "poc03_demo")
    res = await demo_mod.run_proxy_verification()

    # Mode 2A: Native ADK Gemini points cleanly at localhost:8787 for both Vertex & AI Studio
    assert res["vertex_client"]["vertexai"] is True
    assert res["vertex_client"]["base_url"] == "http://127.0.0.1:8787"
    assert res["vertex_client"]["api_version"] == "v1beta1"
    assert res["aistudio_client"]["vertexai"] is False
    assert res["aistudio_client"]["base_url"] == "http://127.0.0.1:8787"

    # Mode 2A: Vertex AI route accepted & forwarded cleanly (200 OK)
    assert res["mode2a_vertex_status"] == 200
    assert "/publishers/google/models/gemini-2.5-flash:generateContent" in res["mode2a_vertex_path"]
    assert res["mode2a_fn_response_preserved_verbatim"] is True

    # Mode 2B: OpenAI/LiteLLM /v1/chat/completions compresses tool outputs transparently!
    assert res["mode2b_fwd_bytes"] < res["mode2b_raw_bytes"]
    assert res["mode2b_savings_pct"] > 50.0
    assert res["mode2b_outlier_kept"] is True
