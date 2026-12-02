"""Offline pytest suite for POC 05 (Mode 1C ADK LiteLlm + HeadroomCallback)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from shared.poc_loader import load_poc_module

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

POC_DIR = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
async def test_litellm_headroom_callback_compresses_in_pre_call_hook():
    demo_mod = load_poc_module(POC_DIR, "demo.py", "poc05_demo")
    out = await demo_mod.run_demo()

    assert out["agent_name"] == "multimodel_sre_agent"
    assert out["tokens_after"] < out["tokens_before"]
    assert out["savings_pct"] > 45.0
    assert out["outlier_kept"] is True
