# POC 03: Mode 2A & 2B — ADK + Headroom HTTP Proxy Sidecar (`:8787`)

This POC demonstrates deploying **Headroom as an out-of-process HTTP Proxy Sidecar** (`headroom proxy --port 8787`) alongside a Google ADK container — suitable for **local Docker Compose**, **GKE multi-container Pods**, and **Cloud Run multi-container sidecars**.

It empirically tests **both** proxy integration variants against a live local `headroom proxy` instance (with a local mock upstream, zero API keys required):

- **Mode 2A — Native ADK `Gemini(base_url="http://127.0.0.1:8787")` (ZERO LiteLLM)**
- **Mode 2B — ADK `LiteLlm(api_base="http://127.0.0.1:8787/v1")` (`/v1/chat/completions`)**

---

## Architecture: Sidecar Topology (GKE / Cloud Run / Docker Compose)

```mermaid
flowchart LR
    subgraph Pod["GKE Pod / Cloud Run Service / Docker Network"]
        ADK["ADK Agent Container<br/>(:8080)"]
        PX["Headroom Proxy Sidecar<br/>(127.0.0.1:8787)"]
        ADK -->|"Mode 2A: Vertex/AI Studio<br/>Gemini(base_url='http://127.0.0.1:8787')"| PX
        ADK -->|"Mode 2B: OpenAI/Anthropic<br/>LiteLlm(api_base='http://127.0.0.1:8787/v1')"| PX
    end

    PX -->|"HTTPS + ADC Bearer / API Key<br/>(forwarded unmodified)"| VTX["Vertex AI / Gemini API"]
    PX -->|"HTTPS (compressed role='tool' payloads)"| OAI["OpenAI / Anthropic API"]
```

---

## Critical Empirical Finding (`headroom-ai==0.45.0`)

Running [`demo.py`](demo.py) against a live `headroom proxy` (`0.45.0`) surfaces an **essential architectural distinction** that is easy to miss from docs alone:

1. **Mode 2A (Native Vertex AI / AI Studio Gemini without LiteLLM) DOES work cleanly on GKE & Cloud Run!**
   - ADK `Gemini(model="gemini-2.5-flash", base_url="http://127.0.0.1:8787")` constructs `genai.Client` with `vertexai=True`, `api_version='v1beta1'`, and `base_url='http://127.0.0.1:8787'`.
   - `headroom proxy` natively exposes `/{api_version}/projects/{project}/locations/{location}/publishers/{publisher}/models/{model}:generateContent` and `:streamGenerateContent`, forwarding ADC `Authorization: Bearer ...` headers with `200 OK`.
   - **HOWEVER (Important v0.45.0 Limitation!):** In `headroom/proxy/handlers/gemini.py`, `_gemini_contents_to_messages()` places any Gemini `contents[]` entry containing non-text parts — **including native `functionCall` and `functionResponse` parts** — into `preserved_indices` and restores them **verbatim (uncompressed)**!
   - **Takeaway:** Mode 2A proxy compresses **text-only** Gemini turns (e.g., pasted logs/JSON in user/model text parts), **not** native Gemini `functionResponse` tool payloads. For **tool-calling native Gemini ADK agents**, use **[POC 01 (Mode 1A `BasePlugin`)](../poc01-adk-plugin-smartcrusher-ccr/README.md)** (which achieves **95.9% reduction** on native Gemini tool responses!).
2. **Mode 2B (`LiteLlm` -> `/v1/chat/completions`) DOES compress tool responses in-flight!**
   - OpenAI-formatted `role="tool"` messages are routed through Headroom's `ContentRouter` + `SmartCrusher` transparently, shrinking the wire payload by **55.4%** (`24,587 -> 12,749` tokens) while keeping `OOMKilled` intact.

---

## File Walkthrough

| File | Role |
|---|---|
| [`app/agent_native_gemini.py`](app/agent_native_gemini.py) | Mode 2A: Native ADK `Gemini(base_url=...)` pointing at the sidecar with **zero LiteLLM** (supports both Vertex AI and AI Studio). |
| [`app/agent_litellm_proxy.py`](app/agent_litellm_proxy.py) | Mode 2B: ADK `LiteLlm(api_base="http://127.0.0.1:8787/v1")` for OpenAI/Anthropic multi-model traffic. |
| [`docker-compose.yml`](docker-compose.yml) | Local 2-container setup (ADK app + `headroom proxy` sidecar). |
| [`deploy/gke-pod-sidecar.yaml`](deploy/gke-pod-sidecar.yaml) | Ready-to-adapt **GKE Pod** manifest with native `restartPolicy: Always` sidecar container (`127.0.0.1:8787`, `HEADROOM_OFFLINE=1`). |
| [`deploy/cloudrun-sidecar.yaml`](deploy/cloudrun-sidecar.yaml) | Ready-to-adapt **Cloud Run** multi-container YAML with `dependsOn` startup ordering and health probe on `:8787/health`. |
| [`demo.py`](demo.py) | Offline live-proxy harness that starts real `headroom proxy` + mock upstream on loopback ports and verifies Mode 2A & Mode 2B end-to-end. |
| [`tests/test_poc03.py`](tests/test_poc03.py) | Automated offline `pytest` suite asserting client wiring, Vertex `200 OK` routing, and Mode 2B >50% compression. |

---

## Verified Offline Benchmark Results

Output from `uv run python pocs/poc03-adk-proxy-sidecar/demo.py` (`headroom-ai==0.45.0`, `google-adk==2.15.1`):

| Check | Result | Details |
|---|---|---|
| **ADK Native `Gemini(base_url=...)` (Vertex AI)** | Pass | `vertexai=True`, `api_version='v1beta1'`, `base_url='http://127.0.0.1:8787'` |
| **ADK Native `Gemini(base_url=...)` (AI Studio)** | Pass | `vertexai=False`, `api_version='v1beta'`, `base_url='http://127.0.0.1:8787'` |
| **Mode 2A Live Proxy (Vertex `functionResponse`)** | `200 OK` | `63,600 -> 63,600` bytes (`preserved_verbatim=True` in v0.45.0) |
| **Mode 2B Live Proxy (`/v1/chat/completions`)** | `200 OK` | `76,328 -> 34,053` bytes (**`55.4%` smaller**; `24,587 -> 12,749` tok; `OOMKilled` preserved) |

---

## How to Run

### 1. Offline Live-Proxy Verification (Zero API Keys Required)

```bash
uv run python pocs/poc03-adk-proxy-sidecar/demo.py
```

### 2. Automated Tests

```bash
uv run pytest pocs/poc03-adk-proxy-sidecar/tests/test_poc03.py -v
```

### 3. Run Standalone Sidecar Locally

```bash
export HEADROOM_OFFLINE=1
export HEADROOM_BEACON=off
uv run headroom proxy --host 127.0.0.1 --port 8787 --mode token
```

Then configure your ADK agent with `HEADROOM_PROXY_URL=http://127.0.0.1:8787`!
