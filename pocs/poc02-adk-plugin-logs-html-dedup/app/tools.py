"""Mock legacy log & HTML tools for POC 02."""

from __future__ import annotations

from typing import Any

from headroom.cache.compression_store import CompressionStore

from shared.mock_data import make_ci_build_log, make_legacy_portal_html

ccr_store = CompressionStore()


def fetch_ci_build_log(job_id: str) -> dict[str, Any]:
    """Fetches a raw CI/CD build log containing routine output and a chained exception."""
    return {"job_id": job_id, "raw_log": make_ci_build_log(180)}


def fetch_incident_runbook_html(incident_id: str) -> dict[str, Any]:
    """Fetches a legacy internal HTML postmortem portal page."""
    return {"incident_id": incident_id, "raw_html": make_legacy_portal_html(120)}
