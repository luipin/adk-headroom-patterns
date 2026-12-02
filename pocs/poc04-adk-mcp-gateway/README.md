# POC 04: Mode 3B — Custom Headroom-Wrapped MCP Gateway (Tenant-Scoped CCR)

When **multiple agent frameworks** (ADK, LangGraph, Claude Code, Cursor) share a single noisy enterprise backend (legacy ERP, CMDB, ticketing, inventory DB), compressing at the **MCP Server boundary** lets you fix context bloat **once for every consumer** — with zero compression code inside the ADK agent!

This POC builds a real **Streamable HTTP MCP server** (`mcp==2.3.0` `MCPServer`) wrapping a 150-record legacy inventory backend with **Gear 2 `SmartCrusher`** and **strict multi-tenant CCR isolation**.

---

## Architecture & Tenant-Isolation Boundary

```mermaid
sequenceDiagram
    autonumber
    participant ADK as ADK Agent<br/>(McpToolset — zero Headroom deps!)
    participant GW as MCP Gateway<br/>(server/mcp_gateway.py)
    participant SC as SmartCrusher<br/>(Gear 2)
    participant CCR as Tenant-Scoped CCR Store<br/>(hash -> owner tenant_id)

    ADK->>GW: MCP tool: query_legacy_inventory(tenant_id="tenant-alpha")
    GW->>SC: Crush 150 noisy inventory rows (~7,163 tokens)
    SC-->>GW: Compact summary (~394 tokens, 94.5% saved; DISK_QUOTA_EXCEEDED kept)
    GW->>CCR: store(raw_json) -> hash; owner[hash] = "tenant-alpha"
    GW-->>ADK: Compressed payload + _ccr_hash

    Note over ADK,CCR: Same-Tenant Follow-up (ALLOWED)
    ADK->>GW: headroom_retrieve(tenant_id="tenant-alpha", hash, search="REC-0042")
    GW->>CCR: Verify owner[hash] == "tenant-alpha" (OK!)
    CCR-->>ADK: Exact record tenant-alpha-REC-0042

    Note over ADK,CCR: Cross-Tenant Attack / Leak Attempt (BLOCKED!)
    ADK->>GW: headroom_retrieve(tenant_id="tenant-beta", hash, search="REC-0042")
    GW->>CCR: Verify owner[hash] == "tenant-beta" (MISMATCH!)
    CCR-->>ADK: PERMISSION_DENIED
```

---

## Why Tenant-Scoped CCR Is Mandatory in Production

> **Security Warning:** Headroom's default `CompressionStore` hashes raw payloads by content (`SHA-256`). If a shared MCP gateway exposes a global `headroom_retrieve(content_hash)` without verifying ownership, **Tenant B could read Tenant A's cached records** if a hash ever leaks or two tenants share identical payloads.

`TenantScopedCCRGateway` in [`server/mcp_gateway.py`](server/mcp_gateway.py) enforces ownership binding (`_tenant_owners[content_hash] = tenant_id`) on every retrieval call. In production, derive `tenant_id` from a **verified JWT / OAuth / IAP token** on the HTTP request rather than trusting a model-supplied argument!

---

## File Walkthrough

| File | Role |
|---|---|
| [`server/mcp_gateway.py`](server/mcp_gateway.py) | `TenantScopedCCRGateway` + `mcp.server.mcpserver.MCPServer` exposing `query_legacy_inventory` and `headroom_retrieve` over Streamable HTTP (`/mcp` on `:8790`). |
| [`app/agent.py`](app/agent.py) | Clean ADK `LlmAgent` consuming the gateway via ADK `McpToolset` (`StreamableHTTPConnectionParams`) — **zero Headroom imports in the agent!** |
| [`demo.py`](demo.py) | Offline demo verifying 94.5% compression, `DISK_QUOTA_EXCEEDED` outlier retention, same-tenant CCR retrieval, and cross-tenant `PERMISSION_DENIED`. |
| [`tests/test_poc04.py`](tests/test_poc04.py) | Automated offline `pytest` suite testing both the gateway isolation logic and ADK `McpToolset` agent wiring. |

---

## Verified Offline Benchmark Results

Output from `uv run python pocs/poc04-adk-mcp-gateway/demo.py` (`headroom-ai==0.45.0`, `mcp==2.3.0`, `google-adk==2.15.1`):

| Check | Result |
|---|---|
| **Tool-Edge Compression (`tenant-alpha`, 150 rows)** | `7,163 -> 394` tokens (**`94.5%` saved**) |
| **Buried Outlier Preserved (`DISK_QUOTA_EXCEEDED`)** | **`True`** |
| **Same-Tenant CCR Recovery (`tenant-alpha` -> `REC-0042`)** | **`Found: True`** (`tenant-alpha-REC-0042`) |
| **Cross-Tenant Access (`tenant-beta` -> `tenant-alpha`'s hash)** | **`Blocked: True`** (`PERMISSION_DENIED`) |

---

## How to Run

### 1. Offline Demo (Zero API Keys Required)

```bash
uv run python pocs/poc04-adk-mcp-gateway/demo.py
```

### 2. Automated Tests

```bash
uv run pytest pocs/poc04-adk-mcp-gateway/tests/test_poc04.py -v
```

### 3. Run Live Streamable HTTP MCP Server + ADK Agent

Terminal 1 (start MCP gateway):
```bash
export HEADROOM_OFFLINE=1
uv run python pocs/poc04-adk-mcp-gateway/server/mcp_gateway.py
```

Terminal 2 (launch ADK Web UI pointing at `http://127.0.0.1:8790/mcp`):
```bash
cd pocs/poc04-adk-mcp-gateway
uv run adk web .
```
