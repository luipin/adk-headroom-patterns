"""Offline demo for POC 04: Mode 3B Headroom-Wrapped MCP Gateway + Tenant Isolation.

Run from repo root:
    uv run python pocs/poc04-adk-mcp-gateway/demo.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

REPO_ROOT = Path(__file__).resolve().parents[2]
POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(POC_DIR))

from server.mcp_gateway import TenantScopedCCRGateway


def run_demo() -> dict:
    gw = TenantScopedCCRGateway()

    # 1. Tenant A queries 150 noisy inventory records -> compressed at MCP edge
    resp_a = gw.query_legacy_inventory(tenant_id="tenant-alpha")
    savings_pct = (1.0 - resp_a["tokens_after"] / resp_a["tokens_before"]) * 100.0
    outlier_kept = "DISK_QUOTA_EXCEEDED" in resp_a["data"]

    # 2. Tenant A recovers an omitted routine record via CCR
    rec_a = gw.retrieve_inventory_slice(
        tenant_id="tenant-alpha",
        content_hash=resp_a["_ccr_hash"],
        search_term="tenant-alpha-REC-0042",
    )

    # 3. Tenant B tries to access Tenant A's CCR hash -> MUST BE DENIED!
    cross_tenant = gw.retrieve_inventory_slice(
        tenant_id="tenant-beta",
        content_hash=resp_a["_ccr_hash"],
        search_term="tenant-alpha-REC-0042",
    )

    return {
        "tokens_before": resp_a["tokens_before"],
        "tokens_after": resp_a["tokens_after"],
        "savings_pct": savings_pct,
        "outlier_kept": outlier_kept,
        "ccr_hash": resp_a["_ccr_hash"],
        "tenant_a_recovery": rec_a,
        "cross_tenant_attempt": cross_tenant,
    }


def main() -> None:
    print("=" * 74)
    print("POC 04: Mode 3B — Headroom-Wrapped MCP Gateway + Tenant-Scoped CCR")
    print("=" * 74)
    out = run_demo()
    print(f"\n1. Tool-Edge Compression (tenant-alpha, 150 records):")
    print(f"   • Tokens: {out['tokens_before']:,} -> {out['tokens_after']:,} ({out['savings_pct']:.1f}% saved)")
    print(f"   • Outlier preserved (DISK_QUOTA_EXCEEDED): {out['outlier_kept']}")
    print(f"   • CCR Hash: {out['ccr_hash']}")
    print(f"\n2. Same-Tenant CCR Retrieval (tenant-alpha -> REC-0042):")
    print(f"   • Found: {out['tenant_a_recovery']['found']} | Record: {out['tenant_a_recovery']['data'][0]['record_id']}")
    print(f"\n3. Cross-Tenant Security Check (tenant-beta -> tenant-alpha's hash):")
    print(f"   • Blocked: {not out['cross_tenant_attempt']['found']} | Error: {out['cross_tenant_attempt']['error']}")


if __name__ == "__main__":
    main()
