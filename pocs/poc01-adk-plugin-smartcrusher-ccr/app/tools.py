"""Mock noisy SRE tool and sliced CCR recovery tool for POC 01."""

from __future__ import annotations

import json
from typing import Any

from headroom.cache.compression_store import CompressionStore

from shared.mock_data import make_gke_pod_metrics

# Shared store for local dev / `adk web`.
# In multi-replica production (Agent Engine / Cloud Run / GKE), set
# HEADROOM_CCR_BACKEND=redis with TLS (rediss://...) or back with GCS Artifacts.
ccr_store = CompressionStore()


def get_pod_metrics(namespace: str) -> dict[str, Any]:
    """Fetches Kubernetes pod health metrics for a namespace.

    Args:
        namespace: Kubernetes namespace (e.g. 'prod-checkout').
    """
    return make_gke_pod_metrics(namespace=namespace, count=180)


def headroom_retrieve(
    content_hash: str,
    start_index: int = 0,
    limit: int = 15,
    search_term: str = "",
) -> dict[str, Any]:
    """Retrieves exact omitted rows from the Headroom CCR store.

    Supports pagination (start_index, limit) and substring filtering (search_term)
    so the model pulls only the needed slice instead of re-injecting 50KB at once.

    Args:
        content_hash: The _ccr_hash returned alongside a compressed tool output.
        start_index: Zero-based row offset into the primary list.
        limit: Maximum number of rows to return (capped at 50).
        search_term: Optional case-insensitive filter matched against each row.
    """
    entry = ccr_store.retrieve(content_hash)
    if entry is None:
        return {"found": False, "error": f"No CCR entry found for hash '{content_hash}'."}

    raw = json.loads(entry.original_content)
    safe_limit = max(1, min(limit, 50))

    # Locate the primary list (either top-level list or first list value in a dict).
    rows = raw if isinstance(raw, list) else None
    list_key = None
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, list):
                rows = v
                list_key = k
                break

    if rows is None:
        return {"found": True, "data": raw}

    if search_term:
        needle = search_term.lower()
        matched = [r for r in rows if needle in json.dumps(r, default=str).lower()]
        return {
            "found": True,
            "list_key": list_key,
            "search_term": search_term,
            "matched_count": len(matched),
            "data": matched[:safe_limit],
        }

    return {
        "found": True,
        "list_key": list_key,
        "total_rows": len(rows),
        "start_index": start_index,
        "data": rows[start_index : start_index + safe_limit],
    }
