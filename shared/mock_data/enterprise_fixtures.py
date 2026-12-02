"""Deterministic, realistic noisy enterprise payloads for offline & live POCs.

Every fixture embeds BOTH:
  - An **outlier needle** (anomalous error/latency spike that SmartCrusher or
    LogCompressor keeps automatically with zero retrieval round-trips), AND
  - A **routine needle** (a normal healthy record that lossy compression drops,
    allowing tests to prove lossless CCR recovery via `headroom_retrieve`).
"""

from __future__ import annotations

from typing import Any


def make_gke_pod_metrics(
    namespace: str = "prod-checkout",
    count: int = 180,
) -> dict[str, Any]:
    """Generates a noisy Kubernetes pod inventory payload (~40–50 KB JSON).

    - Index 97: Outlier needle (`CrashLoopBackOff`, 14 restarts, 2048 MiB, OOMKilled).
    - Index 42: Routine needle (`Running`, unique `build_sha="sha-routine-042"`).
    """
    pods: list[dict[str, Any]] = []
    for i in range(count):
        pods.append(
            {
                "pod_name": f"checkout-worker-{i:03d}",
                "namespace": namespace,
                "cluster": "gke-us-central1-prod-01",
                "region": "us-central1",
                "node": f"gke-pool-a-{i % 12:02d}",
                "image": "registry.example.com/checkout:v4.12.0",
                "cpu_millicores": 115 + (i % 35),
                "memory_mib": 512 + (i % 64),
                "p99_latency_ms": 22 + (i % 9),
                "restarts": 0,
                "status": "Running",
                "build_sha": "sha-routine-042" if i == 42 else "sha-standard-v412",
                "last_probe": "2026-12-01T14:00:00Z",
            }
        )

    # Buried statistical outlier (should survive lossy SmartCrusher automatically!)
    pods[97].update(
        {
            "cpu_millicores": 1980,
            "memory_mib": 2048,
            "p99_latency_ms": 9840,
            "restarts": 14,
            "status": "CrashLoopBackOff",
            "last_error": "OOMKilled: heap limit 2048Mi exceeded in PaymentSessionCache",
        }
    )

    return {
        "namespace": namespace,
        "cluster": "gke-us-central1-prod-01",
        "pod_count": len(pods),
        "pods": pods,
    }


def make_ci_build_log(num_info_lines: int = 180) -> str:
    """Generates a noisy CI/CD build log with a buried chained Python exception."""
    lines = [
        f"2026-12-01 14:00:{i % 60:02d} INFO [worker-{i % 4}] "
        f"Compiling translation unit module_{i:03d}.cc (flags=-O2 -Wall) ... ok"
        for i in range(num_info_lines)
    ]
    chained_traceback = (
        'Traceback (most recent call last):\n'
        '  File "services/payments/db_pool.py", line 84, in acquire_conn\n'
        '    return await pool.checkout(timeout=5.0)\n'
        'TimeoutError: pg-primary-01 connection pool exhausted (200/200 active)\n\n'
        'During handling of the above exception, another exception occurred:\n\n'
        'Traceback (most recent call last):\n'
        '  File "services/payments/api.py", line 41, in capture_payment\n'
        '    raise RuntimeError("ERR_UPSTREAM_504_GATEWAY") from exc\n'
        'RuntimeError: ERR_UPSTREAM_504_GATEWAY'
    )
    lines.insert(95, chained_traceback)
    return "\n".join(lines)


def make_legacy_portal_html(nav_links: int = 120) -> str:
    """Generates a bloated legacy HTML incident portal page with nav/style/script chrome."""
    nav = "".join(
        f'<a class="nav-item" href="/portal/section/{i}">Department Portal Link {i}</a>\n'
        for i in range(nav_links)
    )
    return (
        "<!DOCTYPE html><html><head>"
        "<title>Internal Incident Runbook</title>"
        "<style>body{margin:0;font-family:sans-serif}.nav-item{display:inline-block;padding:8px}</style>"
        "<script>window.__ANALYTICS__={env:'prod',flags:[1,2,3,4,5]};console.log('boot');</script>"
        "</head><body>"
        f"<header><nav>{nav}</nav></header>"
        "<main><article>"
        "<h1>Incident Postmortem #INC-2026-409</h1>"
        "<p>At 14:22 UTC, Redis primary shard <code>redis-checkout-02</code> failed over "
        "after memory fragmentation reached 94%. Mitigation: increased maxmemory to 16GB "
        "and enabled active defragmentation (<code>activedefrag yes</code>).</p>"
        "<p>Action item owner: Platform SRE On-Call. Ticket: OPS-8841.</p>"
        "</article></main>"
        "<footer><p>Copyright 2026 Example Corp Internal Portal. All rights reserved.</p></footer>"
        "</body></html>"
    )


def make_repeated_source_file(num_functions: int = 45) -> str:
    """Generates a multi-line Python module for demonstrating prefix-monotonic CrossTurnDedup."""
    return "\n".join(
        f"def calculate_tier_{i}(amount: float, rate: float = 0.0{i % 9 + 1}) -> float:\n"
        f"    return round(amount * (1.0 + rate), 2)\n"
        for i in range(num_functions)
    )


def make_tenant_inventory(tenant_id: str, count: int = 150) -> dict[str, Any]:
    """Generates tenant-scoped legacy inventory records for POC 04 MCP Gateway."""
    items = [
        {
            "record_id": f"{tenant_id}-REC-{i:04d}",
            "tenant_id": tenant_id,
            "region": "us-east1",
            "tier": "enterprise",
            "health": "HEALTHY",
            "latency_ms": 18 + (i % 7),
            "checksum": f"chk-{tenant_id}-{i:04d}",
        }
        for i in range(count)
    ]
    # Outlier at index 112
    items[112].update(
        {
            "health": "CRITICAL_DEGRADED",
            "latency_ms": 8450,
            "error": f"DISK_QUOTA_EXCEEDED on {tenant_id}-shard-112",
        }
    )
    return {"tenant_id": tenant_id, "total_records": len(items), "records": items}
