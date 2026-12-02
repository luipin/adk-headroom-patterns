"""Mode 3B: Custom Headroom-Wrapped MCP Gateway (Streamable HTTP + Tenant-Scoped CCR).

Wraps a noisy legacy inventory backend at the MCP tool boundary, compressing
responses with lossy SmartCrusher (Gear 2) and enforcing strict multi-tenant
CCR isolation keyed by `(tenant_id, content_hash)`.

Run standalone MCP server:
    uv run python pocs/poc04-adk-mcp-gateway/server/mcp_gateway.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from headroom import SmartCrusher, SmartCrusherConfig
from headroom.cache.compression_store import CompressionStore
from headroom.tokenizers import get_tokenizer
from mcp.server.mcpserver import MCPServer

from shared.mock_data import make_tenant_inventory


class TenantScopedCCRGateway:
    """Compresses noisy legacy API responses with strict tenant-isolated CCR."""

    def __init__(self, model: str = "gemini-2.5-flash") -> None:
        self._store = CompressionStore()
        self._tenant_owners: dict[str, str] = {}  # hash -> owning tenant_id
        self._tokenizer = get_tokenizer(model)
        self._crusher = SmartCrusher(
            SmartCrusherConfig(
                lossless_min_savings_ratio=0.99,
                max_items_after_crush=10,
                factor_out_constants=True,
                min_tokens_to_crush=200,
            )
        )

    def query_legacy_inventory(self, tenant_id: str) -> dict[str, Any]:
        """Fetches & compresses 150 noisy inventory records for `tenant_id`."""
        raw_obj = make_tenant_inventory(tenant_id=tenant_id, count=150)
        raw_json = json.dumps(raw_obj)
        msgs = [
            {"role": "user", "content": "Analyze legacy inventory for degraded shards"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "query_legacy_inventory", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": raw_json},
        ]
        res = self._crusher.apply(msgs, self._tokenizer)
        compressed_str = res.messages[-1]["content"]
        content_hash = self._store.store(
            original=raw_json,
            compressed=compressed_str,
            tool_name="query_legacy_inventory",
        )
        # Bind hash strictly to the owning tenant so Tenant B can never read Tenant A!
        self._tenant_owners[content_hash] = tenant_id

        return {
            "tenant_id": tenant_id,
            "_headroom_compressed": True,
            "_ccr_hash": content_hash,
            "tokens_before": res.tokens_before,
            "tokens_after": res.tokens_after,
            "data": compressed_str,
        }

    def retrieve_inventory_slice(
        self,
        tenant_id: str,
        content_hash: str,
        search_term: str = "",
        start_index: int = 0,
        limit: int = 15,
    ) -> dict[str, Any]:
        """Tenant-isolated CCR retrieval (denies cross-tenant hash access!)."""
        owner = self._tenant_owners.get(content_hash)
        if owner is None:
            return {"found": False, "error": f"Unknown hash: {content_hash}"}
        if owner != tenant_id:
            return {
                "found": False,
                "error": "PERMISSION_DENIED: CCR hash does not belong to requesting tenant.",
            }

        entry = self._store.retrieve(content_hash)
        if entry is None:
            return {"found": False, "error": "CCR entry expired."}

        records = json.loads(entry.original_content)["records"]
        safe_limit = max(1, min(limit, 50))
        if search_term:
            needle = search_term.lower()
            matched = [r for r in records if needle in json.dumps(r).lower()]
            return {"found": True, "matched_count": len(matched), "data": matched[:safe_limit]}
        return {
            "found": True,
            "total_records": len(records),
            "data": records[start_index : start_index + safe_limit],
        }


gateway = TenantScopedCCRGateway()
mcp = MCPServer("headroom-legacy-gateway")


@mcp.tool()
def query_legacy_inventory(tenant_id: str) -> dict[str, Any]:
    """Queries noisy legacy inventory and returns a Headroom-compressed view + _ccr_hash."""
    return gateway.query_legacy_inventory(tenant_id=tenant_id)


@mcp.tool()
def headroom_retrieve(
    tenant_id: str,
    content_hash: str,
    search_term: str = "",
    start_index: int = 0,
    limit: int = 15,
) -> dict[str, Any]:
    """Retrieves exact omitted inventory rows with strict tenant isolation."""
    return gateway.retrieve_inventory_slice(
        tenant_id=tenant_id,
        content_hash=content_hash,
        search_term=search_term,
        start_index=start_index,
        limit=limit,
    )


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="127.0.0.1", port=8790)
