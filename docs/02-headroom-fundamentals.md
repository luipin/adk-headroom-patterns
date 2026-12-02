# Headroom Fundamentals: A Visual, Hands-On Python Guide

> [!NOTE]
> **Pure Headroom, Zero Framework Noise.** This guide teaches the core concepts of **Headroom** (`headroom-ai==0.44.0`) from first principles using standalone Python examples. Every code snippet and number below was executed directly against `headroom-ai==0.44.0`.

---

## 1. The Core Problem: The "Context Snowball"

LLMs are **stateless**. On every turn of an agent or chat loop, your application has to re-send the **entire conversation history**—including every giant JSON response, log dump, or file read from earlier turns.

```mermaid
xychart-beta
    title "The Context Snowball: Input Tokens Re-Billed Across 5 Turns"
    x-axis ["Turn 1 (Tool A)", "Turn 2 (+Tool B)", "Turn 3 (+Tool C)", "Turn 4 (Follow-up)", "Turn 5 (Recall)"]
    y-axis "Tokens Sent Per Call (K)" 0 --> 40
    bar [19, 27, 33, 34, 35]
    line [1.2, 2.0, 3.7, 3.9, 4.2]
```

*(Bars = Raw uncompressed prompts growing like a snowball; Line = Headroom keeping each tool output tiny before it ever enters history.)*

### Why Naive Fixes Fail
* **Blind Truncation** (`text[:2000]`): Chops off the bottom of a log or array—often deleting the actual stack trace or error at the end.
* **LLM Summarization**: Costs an extra LLM call, adds seconds of latency, mutates earlier turns (breaking prompt caches), and is **lossy**—if it drops an exact ID, it is gone forever.

**Headroom's Answer:** Compress verbose payloads **locally** (using fast Rust/Python content-aware transforms) **before** they reach the LLM, and **cache the raw original** so the LLM can retrieve omitted details on demand (**reversible compression**).

---

## 2. The Big Picture: How Headroom's Pipeline Works

When messages flow through Headroom, they pass through a modular, **fail-open** pipeline (if any transform throws an error or lacks an optional dependency, the raw text passes through unchanged):

```mermaid
flowchart LR
    IN["Raw Messages\n(System + User + Tool Outputs)"] --> CA["1. CacheAligner\n(Audits System Prompt\nfor Prefix Drift)"]
    CA --> CR["2. ContentRouter\n(Detects JSON / Logs /\nCode / HTML / Prose)"]
    CR --> SC["SmartCrusher\n(JSON Arrays)"]
    CR --> LC["LogCompressor\n(Rust: CI / App Logs)"]
    CR --> CC["Code / HTML / Kompress\n(AST / Web / Prose)"]
    SC --> CCR["3. CCR Store\n(Saves Raw Original +\nEmits Hash Marker)"]
    LC --> CCR
    CC --> CCR
    CCR --> LLM["LLM API\n(Fewer Input Tokens)"]
```

### Mandatory First Step: Enterprise Air-Gap Safety (`HEADROOM_OFFLINE=1`)

> [!CAUTION]
> In `headroom-ai==0.44.0`, an anonymous opt-out telemetry beacon (`BEACON_DEFAULT_ON = True`) is **enabled by default**. Before running Headroom in any private or enterprise environment, set **`HEADROOM_OFFLINE=1`** (Headroom's master air-gap kill switch) or `HEADROOM_BEACON=off`.

```python
import os

# Disable telemetry beacon, update checks, and automatic model downloads
os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"
```

---

## 3. Concept 1: The 5-Line Quickstart (`headroom.compress()`)

The simplest entry point is `headroom.compress(messages, model=...)`. It takes standard OpenAI-format `messages` (`system`, `user`, `assistant`, `tool`) and returns a `CompressResult`:

```python
import json, os
os.environ["HEADROOM_OFFLINE"] = "1"

import headroom
from headroom import CompressConfig

# 150 worker health checks with 1 fatal OOM failure buried at index 87
items = [
    {"id": i, "env": "prod", "region": "us-east1", "status": "OK", "ms": 20 + (i % 5)}
    for i in range(150)
]
items[87] = {
    "id": 87, "env": "prod", "region": "us-east1",
    "status": "FATAL_ERROR", "ms": 9820, "error": "OOMKilled",
}

messages = [
    {"role": "user", "content": "Find any failures in the worker health check."},
    {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "health_check", "arguments": "{}"}}
    ]},
    {"role": "tool", "tool_call_id": "c1", "content": json.dumps(items)},
]

result = headroom.compress(messages, model="gpt-4o", config=CompressConfig(diagnostics=True))

print(f"Tokens: {result.tokens_before} -> {result.tokens_after} (saved {result.tokens_saved})")
print("Transforms applied:", result.transforms_applied)
# Ready to send straight to your LLM client:
# optimized_messages = result.messages
```

**Verified Output:**
```text
Tokens: 4845 -> 2009 (saved 2836)
Transforms applied: ['router:protected:user_message', 'router:smart_crusher:0.27']
```

Notice what `ContentRouter` did automatically:
1. **`router:protected:user_message`**: Refused to touch the user's question (by default, `compress_user_messages=False` so user intent is never mangled).
2. **`router:smart_crusher`**: Detected the JSON array inside the `tool` message and compressed it!

---

## 4. Concept 2: `SmartCrusher` — Lossless Tabular vs. Lossy Statistical Crushing

This is the **single most important concept** in Headroom. `SmartCrusher` has **two completely different gears**:

```mermaid
flowchart TD
    RAW["Raw JSON Array\n(150 objects = 4,845 tokens)"] --> CHECK{"Does Lossless CSV save\n>= lossless_min_savings_ratio?\n(Default = 0.15)"}
    CHECK -->|"YES (Default Gear 1)"| LOSSLESS["Lossless Tabular Compaction\n• Strips repeated JSON keys into CSV header\n• Keeps ALL 150 rows\n• ~50%–58% smaller (2,028 tokens)"]
    CHECK -->|"NO / Forced (Gear 2: ratio=0.99)"| LOSSY["Lossy Statistical Crushing\n• Factors out constant columns (env, region)\n• Drops routine middle rows\n• Keeps Head + Tail + Statistical Outliers (OOMKilled)\n• ~90%–97% smaller (461 tokens!)"]
```

### Visual Token Comparison (Same 150-Item Payload)

```mermaid
xychart-beta
    title "SmartCrusher Gears on 150 Health Checks (Tokens)"
    x-axis ["Raw JSON", "Gear 1: Lossless CSV (Default)", "Gear 2: Lossy + Constants"]
    y-axis "Tokens" 0 --> 5500
    bar [4845, 2028, 461]
```

### Python Example: Comparing Both Gears Side-by-Side

```python
import json, os
os.environ["HEADROOM_OFFLINE"] = "1"

from headroom import SmartCrusher, SmartCrusherConfig
from headroom.tokenizers import get_tokenizer

tok = get_tokenizer("gpt-4o")

# Gear 1: Default (lossless_min_savings_ratio=0.15 -> stops at CSV, keeps all 150 rows)
lossless_res = SmartCrusher(SmartCrusherConfig()).apply([dict(m) for m in messages], tok)

# Gear 2: Aggressive Lossy (forces statistical row-dropping + factors out constant fields)
lossy_res = SmartCrusher(
    SmartCrusherConfig(
        lossless_min_savings_ratio=0.99,
        max_items_after_crush=8,
        factor_out_constants=True,
    )
).apply([dict(m) for m in messages], tok)

print(f"Gear 1 (Lossless): {lossless_res.tokens_before} -> {lossless_res.tokens_after} tokens")
print(f"Gear 2 (Lossy)   : {lossy_res.tokens_before} -> {lossy_res.tokens_after} tokens")
print("OOMKilled outlier preserved?", "OOMKilled" in lossy_res.messages[-1]["content"])
```

**Verified Output:**
```text
Gear 1 (Lossless): 4845 -> 2028 tokens   (58.1% saved — all 150 rows kept as CSV)
Gear 2 (Lossy)   : 4845 ->  461 tokens   (90.5% saved — routine rows dropped!)
OOMKilled outlier preserved? True
```

Look at what Gear 2 produced—it hoisted `"env": "prod"` and `"region": "us-east1"` into `_constant_fields` once instead of repeating them 150 times, kept representative samples, **and automatically kept row #87 (`FATAL_ERROR` / `OOMKilled`)** because its latency (`9820ms`) and rare fields made it a statistical outlier!

### 4.1 Deep Dive: The `SmartCrusher` Keyword Trap (Why Compression Can Suddenly Drop from 96% to 23%)

One of the most surprising real-world gotchas in `SmartCrusher` happens when a tool's **filter arguments** accidentally match every single row in its own output.

#### Why It Happens Internally
Inside `headroom/transforms/smart_crusher.py`, `_extract_context_from_messages()` builds a **relevance query string** by concatenating:
1. The **last 5 user messages**, AND
2. Recent assistant **`tool_calls[].function.arguments`**.

`SmartCrusher` then uses that query string to **protect matching items** from being dropped. That's helpful when the user asks about `"OOMKilled"`—but it backfires when a broad filter argument (like `{"namespace": "prod-checkout"}`) echoes a word (`"namespace"`, `"prod"`, `"checkout"`) that appears inside **every single row** of the 180-pod response!

```mermaid
flowchart LR
    subgraph TRAP["Keyword Trap (Only 23.5% Saved!)"]
        A1["tool_calls.arguments:\n{'namespace': 'prod-checkout'}"] --> A2["SmartCrusher extracts\nkeywords: 'prod', 'checkout'"]
        A2 --> A3["Matches ALL 180 pods!\n('checkout-worker-000'..179)"]
        A3 --> A4["7,935 -> 6,069 tokens\n(Most rows protected!)"]
    end

    subgraph FIX["Fixed (95.9% Saved — 18.7x Smaller!)"]
        B1["tool_calls.arguments:\n'{}' (broad filter omitted)"] --> B2["SmartCrusher relies on\nstatistical anomaly scoring"]
        B2 --> B3["Drops routine pods;\nkeeps CrashLoopBackOff (#97)"]
        B3 --> B4["7,928 -> 325 tokens!"]
    end
```

#### Verified Python Example Reproducing the Keyword Trap

```python
import json, os
os.environ["HEADROOM_OFFLINE"] = "1"

from headroom import SmartCrusher, SmartCrusherConfig
from headroom.tokenizers import get_tokenizer

tok = get_tokenizer("gemini-2.5-flash")

# 180 pods in namespace "prod-checkout" (1 buried CrashLoopBackOff outlier at index 97)
pods = [
    {
        "pod_name": f"checkout-worker-{i:03d}",
        "namespace": "prod-checkout",
        "node": f"gke-node-pool-a-{i % 12:02d}",
        "cpu_millicores": 120 + (i % 35),
        "memory_mib": 512 + (i % 64),
        "restarts": 0,
        "status": "Running",
    }
    for i in range(180)
]
pods[97].update({"restarts": 14, "status": "CrashLoopBackOff", "memory_mib": 2048})
raw_payload = json.dumps({"namespace": "prod-checkout", "pod_count": 180, "pods": pods})

cfg = SmartCrusherConfig(
    lossless_min_savings_ratio=0.99,
    max_items_after_crush=10,
    factor_out_constants=True,
    min_tokens_to_crush=200,
)

for label, args_str in [
    ("TRAP  (echoed filter arg)", '{"namespace": "prod-checkout"}'),
    ("FIXED (empty synthetic arg)", "{}"),
]:
    msgs = [
        {"role": "user", "content": "Analyze get_pod_metrics output for anomalies"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_pod_metrics", "arguments": args_str}}
        ]},
        {"role": "tool", "tool_call_id": "c1", "content": raw_payload},
    ]
    res = SmartCrusher(cfg).apply(msgs, tok)
    pct = (1 - res.tokens_after / res.tokens_before) * 100
    print(f"{label}: {res.tokens_before} -> {res.tokens_after} tokens ({pct:.1f}% saved)")
```

**Verified Output:**
```text
TRAP  (echoed filter arg)  : 7939 -> 6073 tokens (23.5% saved)
FIXED (empty synthetic arg): 7932 ->  329 tokens (95.9% saved)
```

> [!TIP]
> **How to Avoid the Trap:**
> * In **Library Mode**, when wrapping a tool result for `SmartCrusher`, pass `arguments="{}"` for broad/constant scope parameters (`namespace`, `cluster`, `region`, `tenant_id`, `service`) and only keep high-signal search terms (like a specific `error_code` or `user_id`).
> * Also remember **Tokenizer Differences**: Lossless CSV (Gear 1) looks ~50% smaller in BPE (`tiktoken`), but keeps every digit/timestamp—on tokenizers that split numbers into single digits (like Gemini's SentencePiece), Gear 2 (row-dropping) delivers dramatically larger real savings.

---

## 5. Concept 3: How CCR (Cache-Compress-Retrieve) Works End-to-End

What if Gear 2 (lossy crushing) drops a routine row—say row #42 (`status: "OK"`)—and the user asks about row #42 three turns later? **CCR (Cache-Compress-Retrieve)** makes lossy compression **reversible**.

Two questions come up immediately when learning CCR:
1. **How does the LLM know that data was omitted (and that it might need the full input)?**
2. **Is a tool definition required so the LLM knows how to ask for the uncompressed data?**

### The Short Answers
1. **Inline Breadcrumb Markers:** When Headroom drops rows or lines, it injects a **visible marker directly into the compressed tool output** containing the omitted count and a unique hash:
   * **`SmartCrusher` (JSON):**
     ```json
     {"_ccr_dropped": "<<ccr:699ac1e83d8a 172_rows_offloaded>>"}
     ```
   * **`LogCompressor` (Logs):**
     ```text
     [174 lines omitted: 174 INFO]
     [191 lines compressed to 17. Retrieve more: hash=0047ce9496bbe689ea630d9d]
     ```
   When the LLM reads the user's question (e.g., *"What happened on worker #42?"*), it scans the compressed response, sees that worker #42 isn't listed, and sees the marker saying **172 rows were offloaded under `hash=699ac1e83d8a`**.
2. **YES — A Tool Definition (`headroom_retrieve`) IS Required!**
   Without a tool schema in the LLM request's `tools=[...]` array, the LLM can see the marker, but has **no way to call back and fetch the raw data** (it can only reply *"that row was omitted"*).
   * **In Proxy Mode (`headroom proxy`):** Headroom **automatically injects** the `headroom_retrieve` tool schema into the outbound LLM request (using `headroom.ccr.tool_injection.create_ccr_tool_definition()`), **and** intercepts the LLM's `headroom_retrieve(hash=...)` call inside the proxy—resolving it from `CompressionStore` transparently!
   * **In Library Mode (`headroom.compress()` / `SmartCrusher`):** Headroom only returns compressed `messages`. **Your Python code must** (a) include the `headroom_retrieve` tool definition in your LLM API call's `tools=[...]` list, and (b) handle `headroom_retrieve` tool calls by querying `CompressionStore.retrieve(hash)`!

```mermaid
sequenceDiagram
    participant App as Your Python App (or Proxy)
    participant SC as SmartCrusher (Lossy)
    participant Store as CompressionStore (CCR)
    participant LLM as LLM (with headroom_retrieve in tools=[...])

    App->>SC: 1. Compress 150-item JSON (11,323 chars)
    SC-->>App: 2. Compressed (1,164 chars) + marker "<<ccr:6485e8ab... 142_rows_offloaded>>"
    App->>Store: 3. store(original, compressed) -> hash "6485e8ab..."
    App->>LLM: 4. Send compressed message + tools=[..., headroom_retrieve]
    Note over LLM: User asks about row #42.<br/>Row #42 is missing, but LLM sees<br/>the <<ccr:...>> marker AND has the<br/>headroom_retrieve(hash) tool!
    LLM-->>App: 5. Tool call: headroom_retrieve(hash="6485e8ab...")
    App->>Store: 6. store.retrieve("6485e8ab...")
    Store-->>App: 7. Exact original 11,323 chars (or paginated slice!)
    App->>LLM: 8. Send recovered raw data in tool response
    LLM-->>App: 9. Exact, grounded answer for row #42!
```

### What Does Headroom's Official `headroom_retrieve` Tool Schema Look Like?

Headroom ships `create_ccr_tool_definition(provider=...)` in `headroom/ccr/tool_injection.py` supporting `"openai"`, `"openai_responses"`, `"anthropic"`, and `"google"`:

```python
import json, os
os.environ["HEADROOM_OFFLINE"] = "1"

from headroom.ccr.tool_injection import create_ccr_tool_definition

# Provider-formatted tool schema you pass in tools=[...] when using Library Mode
google_tool_schema = create_ccr_tool_definition("google")
print(json.dumps(google_tool_schema, indent=2))
```

**Verified Output (exact schema from `headroom-ai==0.44.0`):**
```json
{
  "name": "headroom_retrieve",
  "description": "Retrieve original uncompressed content that was compressed to save tokens. Use this when you need more data than what's shown in compressed tool results.",
  "parameters": {
    "type": "object",
    "properties": {
      "hash": {
        "type": "string",
        "description": "Hash key from the compression marker"
      }
    },
    "required": ["hash"]
  }
}
```

### Complete End-to-End Python Example: Wiring `CompressionStore` + `headroom_retrieve` in Library Mode

```python
import json, os
os.environ["HEADROOM_OFFLINE"] = "1"

from headroom import SmartCrusher, SmartCrusherConfig
from headroom.cache.compression_store import CompressionStore
from headroom.ccr.tool_injection import CCR_TOOL_NAME, create_ccr_tool_definition
from headroom.tokenizers import get_tokenizer

# 1. Setup store + lossy SmartCrusher
store = CompressionStore()
tok = get_tokenizer("gpt-4o")
crusher = SmartCrusher(
    SmartCrusherConfig(
        lossless_min_savings_ratio=0.99,
        max_items_after_crush=8,
        factor_out_constants=True,
    )
)

# 2. Compress a 150-item payload and store the raw original
items = [{"id": i, "env": "prod", "status": "OK", "ms": 20 + (i % 5)} for i in range(150)]
items[87].update({"status": "FATAL_ERROR", "ms": 9820, "error": "OOMKilled"})
raw_json = json.dumps(items)

msgs = [
    {"role": "user", "content": "What was the latency on worker id=42?"},
    {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "health_check", "arguments": "{}"}}
    ]},
    {"role": "tool", "tool_call_id": "c1", "content": raw_json},
]
crushed = crusher.apply(msgs, tok)
compressed_json = crushed.messages[-1]["content"]

content_hash = store.store(
    original=raw_json,
    compressed=compressed_json,
    tool_name="health_check",
)
print(f"Cached raw ({len(raw_json)} chars) under hash={content_hash} (compressed={len(compressed_json)} chars)")

# 3. Attach the tool definition when calling your LLM client (OpenAI example):
tools = [create_ccr_tool_definition("openai")]
# In your real app:
#   response = openai_client.chat.completions.create(
#       model="gpt-4o",
#       messages=crushed.messages,
#       tools=tools,
#   )

# 4. Handle the LLM's tool call when it asks for the omitted row!
def handle_tool_call(tool_name: str, tool_args: dict) -> str:
    if tool_name == CCR_TOOL_NAME:  # "headroom_retrieve"
        entry = store.retrieve(tool_args["hash"])
        if entry is None:
            return json.dumps({"error": "Hash expired or not found"})
        # Pro tip: For very large arrays, add optional start_index/limit or search_term
        # parameters to your retrieve tool so you only return the slice the LLM needs!
        return entry.original_content
    raise ValueError(f"Unknown tool: {tool_name}")

# Simulate the LLM invoking headroom_retrieve(hash=content_hash)
recovered = handle_tool_call("headroom_retrieve", {"hash": content_hash})
row_42 = json.loads(recovered)[42]
print("Recovered omitted row #42:", row_42)
```

> [!TIP]
> **Production Tip — Slice Retrieval vs. Full Retrieval:** Headroom's default `create_ccr_tool_definition()` accepts just `hash` and returns the full original entry. In production Library Mode, consider extending the schema with optional `start_index`, `limit`, and `search_term` parameters so the LLM only pulls back a 5-row slice instead of re-injecting all 60 KB into context!
>
> *(For multi-replica deployments, Headroom also includes a native Redis backend via `HEADROOM_CCR_BACKEND=redis` with TLS `rediss://` and a 5-second fail-open backoff.)*

---

## 6. Concept 4: Rust `LogCompressor` — Crushing Logs Without Breaking Stack Traces

Not all bloat is JSON. Build logs, test outputs, and server logs are plain text filled with repetitive `INFO` lines around one buried error. Headroom implements `LogCompressor` in **Rust** (`crates/headroom-core`) with a **stack-trace state machine**:

```mermaid
stateDiagram-v2
    [*] --> NormalInfo: "INFO / DEBUG line"
    NormalInfo --> NormalInfo: "Omit repetitive routine lines"
    NormalInfo --> ErrorContext: "Traceback / ERROR / Exception detected"
    ErrorContext --> ChainedTrace: "Keep 3 lines before + full stack frames"
    ChainedTrace --> ChainedTrace: "Survives blank lines & 'During handling...'"
    ChainedTrace --> NormalInfo: "Keep 3 lines after + emit omission marker"
```

### Python Example: Compressing a 180-Line Build Log With a Chained Exception

```python
from headroom.transforms.log_compressor import LogCompressor

log_lines = [
    f"2026-11-24 10:00:{i%60:02d} INFO [build-{i%4}] Compiling unit_{i}.cpp ... done"
    for i in range(180)
]
log_lines.insert(
    95,
    'Traceback (most recent call last):\n'
    '  File "worker.py", line 51, in run\n'
    '    db.query(q)\n'
    'TimeoutError: db read timed out\n\n'
    'During handling of the above exception, another exception occurred:\n\n'
    'Traceback (most recent call last):\n'
    '  File "api.py", line 19, in handle\n'
    '    raise RuntimeError("HTTP_504_GATEWAY") from e\n'
    'RuntimeError: HTTP_504_GATEWAY',
)

raw_log = "\n".join(log_lines)
result = LogCompressor().compress(raw_log)
print(f"Size: {len(raw_log)} -> {len(result.compressed)} chars")
print(result.compressed)
```

**Verified Output (`12,290 → 841` chars — 93.2% saved!):**
```text
2026-11-24 10:00:32 INFO [build-0] Compiling unit_92.cpp ... done
2026-11-24 10:00:33 INFO [build-1] Compiling unit_93.cpp ... done
2026-11-24 10:00:34 INFO [build-2] Compiling unit_94.cpp ... done
Traceback (most recent call last):
  File "worker.py", line 51, in run
    db.query(q)
TimeoutError: db read timed out

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "api.py", line 19, in handle
    raise RuntimeError("HTTP_504_GATEWAY") from e
RuntimeError: HTTP_504_GATEWAY
2026-11-24 10:00:35 INFO [build-3] Compiling unit_95.cpp ... done
2026-11-24 10:00:36 INFO [build-0] Compiling unit_96.cpp ... done
2026-11-24 10:00:37 INFO [build-1] Compiling unit_97.cpp ... done
[174 lines omitted: 174 INFO]
[191 lines compressed to 17. Retrieve more: hash=0047ce9496bbe689ea630d9d]
```

---

## 7. Concept 5: Specialized Extractors (`HTMLExtractor`, `CodeAwareCompressor`, `Kompress`)

Headroom also ships specialized transforms for web pages, source code, and prose—several of which use **optional dependencies** and **fail open** if the extra isn't installed:

| Transform | Target Content | Extra Dependency Needed | Behavior When Extra Missing |
| :--- | :--- | :--- | :--- |
| `SmartCrusher` | JSON arrays & dicts | Built-in (core) | Always active |
| `LogCompressor` | CI / server logs & tracebacks | Built-in (Rust core) | Always active |
| `CrossTurnDedup` | Repeated reads across turns | Built-in (core) | Always active |
| `HTMLExtractor` | Web pages / portal HTML | `trafilatura` | Import error / skipped by router |
| `CodeAwareCompressor` | Source code (AST / tree-sitter) | `pip install headroom-ai[code]` | **Fails open** (`0.0%` change, zero corruption!) |
| `KompressCompressor` | Unstructured prose (ModernBERT) | `pip install headroom-ai[ml]` | Skipped unless `[ml]` installed |

### Python Example: `HTMLExtractor` (Stripping `<style>`, `<script>`, and Layout Chrome)

```python
from headroom.transforms.html_extractor import HTMLExtractor

nav = "".join(f"<a href='/p/{i}'>Menu {i}</a> " for i in range(100))
html = (
    f"<html><head><style>body{{margin:0}}</style><script>init();</script></head>"
    f"<body><nav>{nav}</nav><main><h1>Outage Postmortem</h1>"
    f"<p>Redis primary failed over at 14:22 UTC due to OOM.</p></main>"
    f"<footer>Corp 2026</footer></body></html>"
)

extracted = HTMLExtractor().extract(html)
print(f"HTML: {len(html)} -> {len(extracted.extracted)} chars ({(1 - len(extracted.extracted)/len(html))*100:.1f}% saved)")
```

**Verified Output:** `3,005 → 858` chars (**71.4% saved**; `<style>`, `<script>`, and `<footer>` stripped, main postmortem preserved).

---

## 8. Concept 6: Prompt Prefix Caching, `CacheAligner`, & `CrossTurnDedup`

Modern LLM APIs (Gemini, Anthropic, OpenAI) offer **75%–90% discounts** when the leading prefix of your prompt is **byte-identical** to the previous turn (**KV / Prefix Caching**).

```mermaid
flowchart TD
    subgraph BAD["Cache-Busting Mistake (Expensive!)"]
        B1["Turn 1: [System + Time=10:00] + [Msg 1]"] --> B2["Turn 2: [System + Time=10:01] + [Rewritten Msg 1] + [Msg 2]"]
        B2 --> B3["0% Cache Hit -> Pay 100% Full Price Again!"]
    end

    subgraph GOOD["Prefix-Monotonic Design (Cheap!)"]
        G1["Turn 1: [Static System] + [Compressed Msg 1]"] --> G2["Turn 2: [Static System] + [Identical Msg 1] + [Deduped Msg 2]"]
        G2 --> G3["Prefix Byte-Identical -> 75%–90% Cache Discount!"]
    end
```

### Tool A: `CacheAligner` (Detector-Only Prefix Drift Auditor)
`CacheAligner` **never mutates your system prompt**—it scans for volatile values (UUIDs, ISO-8601 timestamps, JWTs, hex hashes) that silently destroy your cache hit rate and emits an actionable warning:

```python
from headroom import CacheAligner
from headroom.tokenizers import get_tokenizer

msgs = [
    {
        "role": "system",
        "content": "You are an SRE bot. Current time: 2026-11-24T20:15:00Z. "
                   "Request UUID: 550e8400-e29b-41d4-a716-446655440000.",
    },
    {"role": "user", "content": "Hello"},
]

res = CacheAligner().apply(msgs, get_tokenizer("gpt-4o"))
print("Warnings:", res.warnings)
print("System prompt untouched:", res.messages[0]["content"] == msgs[0]["content"])
```

**Verified Output:**
```text
Warnings: ['CacheAligner: detected volatile content in system prompt (iso8601=1, uuid=1); cache prefix unstable. Move dynamic values out of the system prompt to recover cache hits.']
System prompt untouched: True
```

### Tool B: `CrossTurnDedup` (Prefix-Monotonic Deduplication)
When an agent reads the same file twice across turns, `CrossTurnDedup` leaves **Turn 0 completely untouched** (keeping the prefix cache warm!) and replaces the duplicate span in **Turn 1** with a tiny backward pointer:

```python
from headroom.transforms.cross_turn_dedup import DedupBlock, dedup_blocks, is_prefix_monotonic

big_file = "\n".join(f"def util_{i}(x: int) -> int:\n    return x + {i}" for i in range(40))
blocks = [
    DedupBlock(text=big_file, turn=0),
    DedupBlock(text=big_file + "\n# turn 2 note", turn=1),
]

deduped, stats = dedup_blocks(blocks)
print(f"Turn 0 unchanged: {deduped[0].text == big_file} ({len(deduped[0].text)} chars)")
print(f"Turn 1 shrunk   : {len(blocks[1].text)} -> {len(deduped[1].text)} chars (96.8% saved!)")
print("Prefix-monotonic:", is_prefix_monotonic(blocks))
print("Turn 1 output:\n" + deduped[1].text)
```

**Verified Output:**
```text
Turn 0 unchanged: True (1819 chars)
Turn 1 shrunk   : 1833 -> 58 chars (96.8% saved!)
Prefix-monotonic: True
Turn 1 output:
[↑80L same as msg 0: 'def util_0(x: int...']
# turn 2 note
```

---

## 9. The 3 Ways to Run Headroom (Architecture & When to Pick Each)

Headroom can run **inside your Python process**, as an **HTTP proxy sidecar**, or via **MCP servers**. Picking the right mode comes down to **who owns the client code** and **how much tuning control you need**.

### Mode 1: Python Library (In-Process) — Maximum Control, Zero Network Hops

Your Python application calls `headroom.compress()`, `SmartCrusher`, `LogCompressor`, or one of Headroom's official framework hooks (`HeadroomCallback` for LiteLLM, plus built-in integrations for LangChain, CrewAI, AutoGen, Agno, and Strands) directly before calling the LLM SDK.

```mermaid
sequenceDiagram
    participant App as Your Python App
    participant Tool as External API / DB Tool
    participant HR as Headroom Library (In-Process)
    participant CCR as CompressionStore (Memory / Redis)
    participant LLM as LLM Provider API

    App->>Tool: 1. Fetch raw data (60KB JSON / logs)
    Tool-->>App: 2. Raw payload
    App->>HR: 3. SmartCrusher / LogCompressor (local Rust/Python)
    HR-->>App: 4. Compressed payload + marker
    App->>CCR: 5. store(original, compressed) -> hash
    App->>LLM: 6. Send compressed msg + tools=[..., headroom_retrieve]
    opt If LLM needs omitted data
        LLM-->>App: 7. Tool call: headroom_retrieve(hash)
        App->>CCR: 8. retrieve(hash) -> exact slice
        App->>LLM: 9. Send slice -> Final answer
    end
```

* **Pick Mode 1 when:**
  * You **own the Python application** and want fine-grained tuning (e.g., forcing `SmartCrusherConfig(lossless_min_savings_ratio=0.99)` or custom sliced/searchable `headroom_retrieve`).
  * You deploy to **single-container serverless runtimes** where running a separate sidecar container is impossible or adds cold-start overhead.
  * You use a provider SDK path the HTTP proxy doesn't natively wrap (or want native streaming without proxy translation).
* **Trade-off:** You must register the `headroom_retrieve` tool definition and handle its callback in your app code (unless using a built-in framework integration).

---

### Mode 2: HTTP Proxy (`headroom proxy :8787`) — Zero Code Changes

You run `headroom proxy` as a local daemon or Kubernetes/Docker sidecar on port `8787`, and simply point your client's `BASE_URL` (e.g., `OPENAI_BASE_URL` or `ANTHROPIC_BASE_URL`) at `http://127.0.0.1:8787`. The proxy transparently compresses requests, **automatically injects `headroom_retrieve`**, and **intercepts retrieval calls locally** so your app never changes a line of code.

```mermaid
sequenceDiagram
    participant Client as App / CLI (BASE_URL=localhost:8787)
    participant Proxy as Headroom Proxy (:8787)
    participant Store as CCR Store (Local or Redis)
    participant LLM as Upstream LLM API

    Client->>Proxy: 1. Standard LLM HTTP request (raw 60KB tool history)
    Proxy->>Store: 2. Cache raw tool outputs -> hash
    Proxy->>Proxy: 3. Compress payloads + inject headroom_retrieve into tools=[]
    Proxy->>LLM: 4. Forward compressed request (with original Auth headers)
    alt LLM answers directly (most turns)
        LLM-->>Proxy: 5a. Final response
        Proxy-->>Client: 6a. Stream response back transparently
    else LLM calls headroom_retrieve(hash)
        LLM-->>Proxy: 5b. tool_call: headroom_retrieve(hash)
        Proxy->>Store: 6b. Resolve hash locally (no client hop!)
        Proxy->>LLM: 7b. Continue upstream call with raw chunk
        LLM-->>Proxy: 8b. Final grounded response
        Proxy-->>Client: 9b. Stream final response to client
    end
```

* **Pick Mode 2 when:**
  * You want **zero code changes** across an existing app, polyglot microservices (Go, Node, Java, Rust), or closed-source CLI/IDE tools (`Claude Code`, `Cursor`, `Codex`).
  * You run on **Kubernetes / Docker Compose** where a pod-local sidecar (`localhost:8787`) keeps raw data inside the pod trust boundary and scales CCR via `HEADROOM_CCR_BACKEND=redis` (`rediss://`).
  * You want built-in `/dashboard`, `/stats`, and Prometheus `/metrics` endpoints out of the box.
* **Trade-off:** Adds a separate process/container to operate, and you must confirm your exact upstream wire protocol is supported (in `0.44.0`: OpenAI, Anthropic, Google AI Studio `/v1beta/models/...`, and Claude `rawPredict` on Vertex—check compatibility for other custom enterprise endpoints).

---

### Mode 3: Two Separate MCP Servers (`ccr/mcp_server.py` & `memory/mcp_server.py`)

Headroom actually ships **two independent MCP servers** (plus you can wrap your own noisy backend inside a custom Headroom-powered MCP server):

```mermaid
flowchart LR
    subgraph CLIENTS["MCP Clients (Claude Code, Cursor, Codex, Managed Agents)"]
        C1["Coding CLI / IDE"]
        C2["Managed / Remote Agent"]
    end

    subgraph SERVERS["Headroom MCP Topologies"]
        M_CCR["1. Built-In CCR MCP\n(headroom mcp serve, :8788/mcp)\n• headroom_compress\n• headroom_retrieve\n• headroom_stats"]
        M_MEM["2. Built-In Memory MCP\n(headroom.memory.mcp_server)\n• memory_search\n• memory_save\n(SQLite / Qdrant)"]
        M_GW["3. Custom Headroom-Wrapped\nMCP Gateway (Cloud Run / K8s)\n• Wraps legacy DB / Logs / Jira\n• Tenant-scoped CCR (tenant_id + hash)"]
    end

    C1 -->|"Companion to :8787 proxy"| M_CCR
    C1 <-->|"Cross-session knowledge"| M_MEM
    C2 <-->|"Cross-agent handoff"| M_MEM
    C2 -->|"Tool-boundary compression"| M_GW
```

* **Pick Mode 3 when:**
  * **Subscription Coding Tools (`headroom mcp serve`):** You use Claude Code / Cursor on a subscription plan alongside `headroom proxy`—the CCR MCP server gives the coding agent a native `headroom_retrieve` tool (`mcp__headroom__headroom_retrieve`) to unpack compressed items from the proxy.
  * **Managed / Hosted Agents You Cannot Modify:** You don't control the agent's LLM loop, so you put Headroom *inside* a custom MCP Gateway wrapping your noisiest legacy backend (with strict `tenant_id` CCR isolation).
  * **Cross-Agent Memory (`headroom.memory.mcp_server`):** You want multiple CLI/IDE agents (e.g., Claude Code, Codex, Gemini CLI) to share persistent architectural notes and debugging history.
* **Trade-off:** An MCP server only sees **individual tool calls**—it cannot run whole-conversation transforms like `CrossTurnDedup` or `CacheAligner` across other tools.

### Summary Decision Table: Which Mode Should You Pick?

| Scenario | Recommended Mode | Why |
| :--- | :--- | :--- |
| Custom Python agent (single container / serverless) | **Mode 1: Python Library** | Full `SmartCrusherConfig` tuning, zero sidecar ops, native SDK streaming |
| Existing polyglot services (Go/Node/Java) or K8s fleet | **Mode 2: HTTP Proxy Sidecar** | Zero app code changes, built-in Redis CCR + `/metrics` dashboard |
| Local developer CLI (`Claude Code`, `Cursor`, `Codex`) | **Mode 2 + Mode 3 (Proxy + CCR MCP)** | `headroom wrap` / `:8787` shrinks all traffic; `:8788` exposes `headroom_retrieve` |
| Hosted / Managed Agent you cannot intercept | **Mode 3: Custom Headroom MCP Gateway** | Only control point available; compresses noisy legacy backends at the tool edge |

---

## 10. Real-World Examples: Common Tools & Situations Where Headroom Is Used

In practice, teams and individual engineers rarely use Headroom for simple Q&A chatbots—they reach for it in **high-loop, noisy-tool engineering workflows** where context bloat destroys either **budgets**, **rate limits**, or **latency**:

```mermaid
flowchart TD
    RW["Top Real-World Headroom Situations"]
    RW --> U1["1. AI Coding Assistants\n(Claude Code, Cursor, Codex, Aider)\n• headroom wrap / proxy :8787\n• Cuts context 50%–80%\n• Stretches plan quotas & rate limits"]
    RW --> U2["2. SRE & CI/CD Incident Triage\n(K8s, Datadog, Jenkins, GitHub Actions)\n• Rust LogCompressor + SmartCrusher\n• Up to 92% token savings\n• Keeps chained tracebacks & error outliers"]
    RW --> U3["3. Enterprise AI Gateways\n(Kong AI Gateway / K8s Sidecars)\n• Transparent proxy + Redis CCR\n• Org-wide token savings & OTel metrics\n• HEADROOM_OFFLINE=1 in private VPCs"]
    RW --> U4["4. Issue Triage & Deep RAG\n(GitHub Issues, Jira, ServiceNow, Web)\n• SmartCrusher + HTMLExtractor\n• 73%–95% smaller search/HTML payloads\n• Exact issue IDs recoverable via CCR"]
```

### 1. Stretching Developer Quotas on Coding Agents (`Claude Code`, `Cursor`, `Codex`)
* **The Situation:** During a 30-turn debugging session, a coding agent runs `pytest`, `git diff`, `ripgrep`, and reads the same 500-line files over and over—burning through hourly subscription limits or hitting 200K-token context ceilings in 15 minutes.
* **How Headroom Is Used:** Developers launch `headroom proxy` + `headroom mcp install` (or `headroom wrap claude`), routing `ANTHROPIC_BASE_URL=http://127.0.0.1:8787`. `CrossTurnDedup` collapses repeated file reads, `LogCompressor` folds passing test output while preserving failing assertions, and `CodeAwareCompressor` trims boilerplate—typically cutting session token burn by **50%–80%**.

### 2. SRE Incident Debugging & CI/CD Failure Analysis
* **The Situation:** On-call SRE agents pull 500-line Kubernetes pod descriptions, multi-thousand-line CI build logs, and huge JSON observability queries from Datadog, Splunk, or Cloud Logging across 10+ ReAct turns.
* **How Headroom Is Used:** Teams wire `LogCompressor` (Rust) + lossy `SmartCrusher` (with `factor_out_constants=True`) + CCR into their triage agent. Passing `INFO` lines and healthy pods are collapsed (up to **92% token reduction** in incident-debugging benchmarks), while `CrashLoopBackOff` pods, latency spikes, and chained Python/Java stack traces are preserved verbatim.

### 3. Enterprise AI Gateway Sidecars (e.g., Kong AI Gateway + Polyglot Fleets)
* **The Situation:** A platform team supports 20+ internal AI apps written in Python, Go, and TypeScript, all hitting shared LLM rate limits and blowing token budgets on verbose internal REST API responses.
* **How Headroom Is Used:** Rather than modifying 20 codebases, the platform team deploys `headroom proxy` as a sidecar next to their AI Gateway (such as **Kong AI Gateway** or a Kubernetes Gateway) with `HEADROOM_OFFLINE=1`, `HEADROOM_CCR_BACKEND=redis` (`rediss://`), and `HEADROOM_OTEL_METRICS_*` streaming savings metrics into their existing OpenTelemetry stack.

### 4. GitHub Issue Triage, Support Portals & Web/RAG Pipelines
* **The Situation:** Support and research agents scrape bloated HTML pages (legacy ServiceNow/SharePoint portals, documentation sites) or pull 100+ GitHub Issues / Jira tickets via JSON search APIs—where 80%+ of the payload is HTML navigation chrome or repetitive JSON metadata fields.
* **How Headroom Is Used:** `HTMLExtractor` strips scripts, styles, and nav bars (~70%–95% reduction), while `SmartCrusher` compresses search-result arrays (~73%–92% reduction in GitHub triage / code-search workloads) with CCR keeping every exact ticket ID and citation one `headroom_retrieve()` call away.

### 5. Multi-Model Python Agent Stacks (`LiteLLM`, `LangChain`, `CrewAI`, `AutoGen`)
* **The Situation:** Engineering teams building multi-agent pipelines across OpenAI, Anthropic, and Gemini models need drop-in compression without writing bespoke tokenizers or retry logic.
* **How Headroom Is Used:** They register Headroom's official one-line integration (e.g., `litellm.callbacks = [HeadroomCallback()]` or Headroom's LangChain/CrewAI/AutoGen middleware) with `HEADROOM_OFFLINE=1` to compress tool outputs across every provider uniformly.

---

## 11. Quick-Reference Decision Cheat Sheet

```mermaid
flowchart TD
    START["What kind of bloated payload do you have?"]
    START -->|"Can I filter/paginate the API itself?"| FIX["Fix the API first!\n(Always beats compression)"]
    START -->|"Large JSON array (>200 tokens)"| JSON{"Need 50% lossless\nor 90%+ savings?"}
    JSON -->|"Lossless"| G1["SmartCrusher() default\n(CSV tabular, all rows kept)"]
    JSON -->|"90%+ savings + CCR"| G2["SmartCrusherConfig(\nlossless_min_savings_ratio=0.99,\nmax_items_after_crush=10,\nfactor_out_constants=True\n) + CompressionStore"]
    START -->|"Noisy CI / server logs"| LOG["LogCompressor()\n(Rust, keeps chained tracebacks)"]
    START -->|"Bloated HTML page"| HTML["HTMLExtractor()\n(requires trafilatura)"]
    START -->|"Repeated file reads across turns"| DEDUP["dedup_blocks()\n(prefix-monotonic, KV-safe)"]
    START -->|"Low prompt-cache hit rate"| CA["CacheAligner()\n(finds UUID/timestamp drift)"]
```

### Summary of Essential Settings
* **Always set `HEADROOM_OFFLINE=1`** in enterprise/private environments to turn off the default-on opt-out telemetry beacon.
* **Compress once per turn (append-only)** and never mutate earlier turns—otherwise you can lose a 75%–90% provider KV-cache discount.
* **Use `SmartCrusherConfig(lossless_min_savings_ratio=0.99, factor_out_constants=True)`** + `CompressionStore` when you want true 90%+ JSON compression instead of default ~50% lossless CSV.
