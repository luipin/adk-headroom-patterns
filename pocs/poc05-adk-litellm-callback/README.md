# POC 05: Mode 1C — ADK `LiteLlm` + Official 3-Line `HeadroomCallback`

If your ADK agent **already uses `LiteLlm`** to route to third-party models (OpenAI GPT-4o, Anthropic Claude, Bedrock, Ollama), Headroom ships an official 3-line LiteLLM `CustomLogger` callback (`headroom.integrations.litellm_callback.HeadroomCallback`) that compresses every outgoing `messages[]` array automatically inside `async_pre_call_hook`.

---

## Architecture & Request Flow

```mermaid
sequenceDiagram
    autonumber
    participant ADK as ADK LlmAgent<br/>(model=LiteLlm("openai/gpt-4o"))
    participant LL as LiteLLM Router
    participant CB as HeadroomCallback<br/>(async_pre_call_hook)
    participant API as OpenAI / Anthropic / Bedrock API

    ADK->>LL: acompletion(messages=[..., tool: 180 pods])
    LL->>CB: async_pre_call_hook(data)
    CB->>CB: headroom.compress(messages)<br/>(Gear 1 Lossless CSV: 24,539 -> 12,701 tok)
    CB-->>LL: Mutated data["messages"] (48.2% smaller)
    LL->>API: Forward compressed messages
    API-->>ADK: Final diagnosis (OOMKilled preserved!)
```

---

## The 3-Line Integration

```python
import litellm
from headroom.integrations.litellm_callback import HeadroomCallback

litellm.callbacks = [HeadroomCallback()]
```

Then build your ADK agent with `LiteLlm` as usual:

```python
from google.adk.agents import LlmAgent
from google.adk.models.lite_llm import LiteLlm

agent = LlmAgent(
    name="multimodel_sre_agent",
    model=LiteLlm(model="openai/gpt-4o"),
    tools=[get_gke_pod_metrics],
)
```

---

## Trade-offs vs. POC 01 (`BasePlugin`)

| Dimension | POC 05 (`LiteLlm` + `HeadroomCallback`) | POC 01 (Native ADK `BasePlugin`) |
|---|---|---|
| **Setup Complexity** | **3 lines** | ~60-line reusable plugin |
| **Default Compression Mode** | Gear 1 Lossless CSV (**48.2% saved**) | Configurable Gear 1 or Gear 2 (**95.9% saved**) |
| **Native Vertex AI Features** | Lost (routes via LiteLLM wrapper) | **Full native Vertex AI** (Implicit Context Caching, Grounding, Code Execution) |
| **Best For** | Existing ADK agents targeting OpenAI / Claude / Bedrock | Production ADK agents on Vertex AI Gemini |

---

## File Walkthrough

| File | Role |
|---|---|
| [`app/agent.py`](app/agent.py) | Registers `HeadroomCallback()` on `litellm.callbacks` and constructs an ADK `LlmAgent` with `LiteLlm`. |
| [`demo.py`](demo.py) | Offline demo invoking `HeadroomCallback.async_pre_call_hook` directly on a 180-pod tool message (zero API keys required). |
| [`tests/test_poc05.py`](tests/test_poc05.py) | Automated offline `pytest` suite asserting agent construction, >45% token reduction, and `OOMKilled` preservation. |

---

## Verified Offline Benchmark Results

Output from `uv run python pocs/poc05-adk-litellm-callback/demo.py` (`headroom-ai==0.45.0`, `litellm==1.111.0`, `google-adk==2.15.1`):

| Metric | Result |
|---|---|
| **ADK Agent** | `multimodel_sre_agent` (`model=openai/gpt-4o`) |
| **Tool Payload Tokens** | `24,539 -> 12,701` (**`48.2%` saved** via Gear 1 lossless CSV) |
| **Buried Outlier Preserved (`OOMKilled`)** | **`True`** |

---

## How to Run

### 1. Offline Demo (Zero API Keys Required)

```bash
uv run python pocs/poc05-adk-litellm-callback/demo.py
```

### 2. Automated Tests

```bash
uv run pytest pocs/poc05-adk-litellm-callback/tests/test_poc05.py -v
```

### 3. Live Run (OpenAI / Anthropic)

Set `OPENAI_API_KEY` (or `ANTHROPIC_API_KEY` + change model to `anthropic/claude-sonnet-4-20250514`), then:

```bash
export HEADROOM_OFFLINE=1
cd pocs/poc05-adk-litellm-callback
uv run adk web .
```
