"""Offline pytest suite for POC 02 (Mode 1A + 1B plugins)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from shared.poc_loader import load_poc_module

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

POC_DIR = Path(__file__).resolve().parents[1]


@pytest.mark.asyncio
async def test_poc02_logs_html_cache_aligner_and_prefix_monotonic_dedup():
    demo_mod = load_poc_module(POC_DIR, "demo.py", "poc02_demo")
    out = await demo_mod.run_demo()

    # 1. Rust LogCompressor saves >85% while preserving BOTH sides of chained traceback
    log_stat = next(s for s in out["unstructured_stats"] if "LogCompressor" in s["transform"])
    log_pct = (1.0 - log_stat["chars_after"] / log_stat["chars_before"]) * 100.0
    assert log_pct > 85.0
    log_resp = out["tool_responses"][0]["log"]
    assert "TimeoutError: pg-primary-01" in log_resp
    assert "ERR_UPSTREAM_504_GATEWAY" in log_resp

    # 2. HTMLExtractor strips chrome (>65% saved) and keeps key postmortem facts
    html_stat = next(s for s in out["unstructured_stats"] if "HTMLExtractor" in s["transform"])
    html_pct = (1.0 - html_stat["chars_after"] / html_stat["chars_before"]) * 100.0
    assert html_pct > 65.0
    html_resp = out["tool_responses"][1]["content"]
    assert "INC-2026-409" in html_resp
    assert "OPS-8841" in html_resp

    # 3. CacheAligner detected volatile UUID/ISO-8601 in system prompt
    assert len(out["cache_warnings"]) >= 1

    # 4. Prefix-monotonic CrossTurnDedup shrank Turn 2 by >90% while leaving Turn 0 untouched
    assert len(out["dedup_events"]) >= 1
    ev = out["dedup_events"][-1]
    dedup_pct = (1.0 - ev["chars_after"] / ev["chars_before"]) * 100.0
    assert dedup_pct > 90.0
    assert out["turn0_unchanged"] is True
