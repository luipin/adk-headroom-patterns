"""Offline pytest suite for POC 01 (Mode 1A: BasePlugin + SmartCrusher + CCR)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from shared.poc_loader import load_poc_module

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

POC_DIR = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
async def test_gear2_achieves_high_savings_and_preserves_outlier_and_ccr():
    demo_mod = load_poc_module(POC_DIR, "demo.py", "poc01_demo")
    plugin_mod = load_poc_module(POC_DIR, "app/headroom_plugin.py", "poc01_plugin")
    tools_mod = load_poc_module(POC_DIR, "app/tools.py", "poc01_tools")

    baseline = await demo_mod.run_strategy("baseline", None)
    gear2 = await demo_mod.run_strategy(
        "gear2",
        plugin_mod.HeadroomToolPlugin(
            store=tools_mod.ccr_store,
            lossless_min_savings_ratio=0.99,
            max_items_after_crush=10,
            factor_out_constants=True,
        ),
    )

    savings_pct = (1.0 - gear2["tool_tokens"] / baseline["tool_tokens"]) * 100.0
    assert savings_pct > 85.0, f"Expected >85% token savings, got {savings_pct:.1f}%"
    assert gear2["outlier_kept_turn1"] is True, "Buried OOMKilled outlier must survive Gear 2"
    assert gear2["ccr_calls"] == 1
    assert gear2["routine_recovered"] is True, "Routine pod #042 must be recovered via CCR"


def test_sliced_headroom_retrieve_supports_search_and_pagination():
    tools_mod = load_poc_module(POC_DIR, "app/tools.py", "poc01_tools_slice")
    raw = json.dumps({"pods": [{"id": i, "tag": f"pod-{i}"} for i in range(60)]})
    h = tools_mod.ccr_store.store(original=raw, compressed="[]", tool_name="test_tool")

    page = tools_mod.headroom_retrieve(content_hash=h, start_index=10, limit=5)
    assert page["found"] is True
    assert page["total_rows"] == 60
    assert len(page["data"]) == 5
    assert page["data"][0]["id"] == 10

    search = tools_mod.headroom_retrieve(content_hash=h, search_term="pod-42")
    assert search["found"] is True
    assert search["matched_count"] == 1
    assert search["data"][0]["id"] == 42
