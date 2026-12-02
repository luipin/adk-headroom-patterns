"""Offline pytest suite for POC 04 (Mode 3B Headroom-Wrapped MCP Gateway)."""

from __future__ import annotations

import os
from pathlib import Path

from shared.poc_loader import load_poc_module

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

POC_DIR = Path(__file__).resolve().parents[1]


def test_mcp_gateway_compression_and_tenant_isolation():
    demo_mod = load_poc_module(POC_DIR, "demo.py", "poc04_demo")
    out = demo_mod.run_demo()

    assert out["savings_pct"] > 80.0
    assert out["outlier_kept"] is True
    assert out["tenant_a_recovery"]["found"] is True
    assert out["tenant_a_recovery"]["data"][0]["record_id"] == "tenant-alpha-REC-0042"

    # Cross-tenant CCR isolation MUST reject tenant-beta
    assert out["cross_tenant_attempt"]["found"] is False
    assert "PERMISSION_DENIED" in out["cross_tenant_attempt"]["error"]


def test_adk_mcp_toolset_agent_constructs_cleanly():
    agent_mod = load_poc_module(POC_DIR, "app/agent.py", "poc04_agent")
    agent = agent_mod.build_mcp_consumer_agent("http://127.0.0.1:8790/mcp")
    assert agent.name == "mcp_inventory_agent"
    assert len(agent.tools) == 1
