# Google ADK Artifacts — A Complete Visual Learning Guide

> **Verified against:** `google-adk==2.15.0` and `google-genai==2.34.0` (open-source Python SDK). Every method signature, path layout, and example output in this guide was executed and verified locally.

If ADK Artifacts feel confusing at first, you are not alone! Most developers already know about **chat history** and **`session.state`**, so when ADK introduces a third storage concept called **Artifacts**, the natural question is: *"Wait—why do I need a third place to put data, and when does the LLM actually see it?"*

This guide builds the mental model from the ground up with diagrams and runnable Python examples.

---

## 1. The Big Picture: The 3-Bucket Mental Model

Think of an ADK agent's working environment like a desk in an office. You have **three different places** to keep information, and each exists for a distinct reason:

```mermaid
flowchart TB
    subgraph Desk["Your ADK Agent's Workspace"]
        direction LR
        H["1. Conversation History<br/>(Session Events)<br/>─────────────────<br/>Analogy: The Meeting Transcript<br/>• Sent to LLM on EVERY turn<br/>• Text messages, tool calls, tool replies<br/>• Expensive if stuffed with big files"]
        S["2. Session State<br/>(session.state)<br/>─────────────────<br/>Analogy: Sticky Notes on the Desk<br/>• Small JSON key-value pairs<br/>• Flags, IDs, counters, user prefs<br/>• Easy to read via {key} templates"]
        A["3. Artifacts<br/>(ArtifactService)<br/>─────────────────<br/>Analogy: The Filing Cabinet<br/>• Binary files & large documents<br/>• Versioned (v0, v1, v2...)<br/>• Stored OUTSIDE chat history<br/>• Loaded ONLY on demand"]
    end

    U["User / Tool / Callback"] -->|Short messages| H
    U -->|Small metadata & flags| S
    U -->|PDFs, images, CSVs, reports, logs| A

    H -->|"Always sent every turn"| LLM["Gemini / LLM"]
    S -.->|"Injected via {key} or read in code"| LLM
    A -.->|"Loaded on demand (1 turn only!)"| LLM

    style H fill:#fff3e0,stroke:#e65100
    style S fill:#e3f2fd,stroke:#1565c0
    style A fill:#e8f5e9,stroke:#2e7d32
```

### Why Artifacts Exist (The Two Core Problems They Solve)

1. **Binary & Multimodal Data Doesn't Belong in `session.state`:**
   `session.state` is meant for small, JSON-serializable key-value data (like `{"step": 2, "currency": "USD"}`). It is not designed to store raw bytes for a 4 MB PDF, a generated PNG chart, an audio recording, or a 10,000-row CSV.
2. **Preventing the "Context Snowball" in Conversation History:**
   If you drop a large file directly into conversation history (or return a giant string from a tool), that payload gets **re-sent to the LLM on every single future turn** of the conversation. Artifacts live **outside** conversation history in the Filing Cabinet, so your prompt stays tiny until the moment the agent actually needs to inspect a file.

### Quick Comparison: History vs. State vs. Artifacts

| Dimension | Conversation History (`session.events`) | Session State (`session.state`) | Artifacts (`ArtifactService`) |
| :--- | :--- | :--- | :--- |
| **Mental Model** | Meeting transcript | Sticky notes / whiteboard | Versioned filing cabinet / cloud drive |
| **Best Data Types** | Chat turns, tool calls, short tool responses | Small strings, numbers, booleans, tiny dicts/lists | PDFs, images, audio, video, CSVs, reports, large text/JSON |
| **Sent to LLM Automatically?** | **Yes** — every turn | Only if referenced in `instruction` (`{key}`) or read by code | **No** — stays out of prompts until loaded on demand |
| **Built-In Versioning?** | No (append-only event log) | No (overwrites in place) | **Yes** (`0, 1, 2, ...` immutable versions) |
| **Scopes Supported** | Single session | `session` (default), `user:`, `app:`, `temp:` | `session` (default), `user:` |
| **Production Backends** | `DatabaseSessionService`, `VertexAiSessionService` | Stored with Session Service | `GcsArtifactService` (Cloud Storage), `FileArtifactService` |

> [!IMPORTANT]
> **The #1 "Aha!" Rule of ADK Artifacts:**
> Calling `save_artifact()` puts a file into the **Filing Cabinet** — it does **NOT** automatically paste the file's contents into the LLM's prompt! Instead, ADK records only a tiny receipt (`artifact_delta: {"report.pdf": 0}`) on the session event. The LLM only sees the file's contents when a tool or callback explicitly loads it.

---

## 2. Anatomy of an Artifact

In ADK, an artifact is not a mysterious proprietary class — its payload is simply a standard **`google.genai.types.Part`** wrapped with a **filename**, an **auto-incrementing version number**, and optional **metadata**.

```mermaid
flowchart LR
    subgraph ArtifactRecord["One Stored Artifact Version"]
        Key["Identity Key<br/>• app_name<br/>• user_id<br/>• session_id (unless 'user:')<br/>• filename (e.g. 'chart.png')"]
        Ver["Version Metadata (ArtifactVersion)<br/>• version: int (0, 1, 2...)<br/>• canonical_uri: str<br/>• mime_type: optional str<br/>• create_time: float<br/>• custom_metadata: dict"]
        Payload["Payload (google.genai.types.Part)<br/>One of:<br/>1. inline_data (bytes + mime_type)<br/>2. text (UTF-8 string)<br/>3. file_data (URI reference)"]
    end

    Key --> Ver --> Payload
```

### The Three Ways to Construct a `types.Part`

```python
from google.genai import types

# 1. Binary data (PDF, PNG, CSV bytes, audio, etc.) — most common!
pdf_part = types.Part.from_bytes(
    data=b"%PDF-1.4 ...",
    mime_type="application/pdf",
)

# Equivalent explicit form (useful when you want to set display_name too):
img_part = types.Part(
    inline_data=types.Blob(
        mime_type="image/png",
        data=png_bytes,
        display_name="revenue_chart.png",
    )
)

# 2. Plain text artifact
text_part = types.Part.from_text(text="Q4 Revenue Summary: $1.25M")

# 3. External URI reference (stores the pointer, not the bytes)
uri_part = types.Part.from_uri(
    file_uri="gs://my-bucket/datasets/q4_sales.pdf",
    mime_type="application/pdf",
)
```

### Immutable Auto-Versioning (`0, 1, 2, ...`)

Every time you save to the **same filename**, ADK does **not** overwrite the previous bytes. Instead, it creates a new immutable version starting at `0`:

```mermaid
timeline
    title Lifecycle of "summary.txt" in Session sess_1
    save_artifact("summary.txt", draft_1) : Creates Version 0 : Returns int 0
    save_artifact("summary.txt", draft_2) : Creates Version 1 : Returns int 1
    load_artifact("summary.txt") : version=None : Returns Version 1 (latest)
    load_artifact("summary.txt", version=0) : Explicit version : Still returns Version 0!
    delete_artifact("summary.txt") : Removes key : Deletes ALL versions (0 and 1)
```

- `save_artifact(...)` returns the new `int` version (`0`, then `1`, then `2`...).
- `load_artifact(filename)` (with `version=None`) always loads the **latest** version.
- `load_artifact(filename, version=0)` loads an **exact historical version** (great for diffing drafts or auditing what an agent generated earlier).
- `get_artifact_version(filename, version=None)` returns an `ArtifactVersion` object containing `version`, `canonical_uri`, `mime_type`, `create_time`, and `custom_metadata` — **without downloading the heavy bytes**!

---

## 3. Scoping & Namespacing: Session-Scoped vs. `user:`-Scoped

How long does an artifact live, and which conversations can see it? ADK controls this entirely through **one simple naming convention**: whether the filename starts with `"user:"`.

```mermaid
flowchart TD
    Root["ArtifactService<br/>app_name='invoice_app' / user_id='alice'"]

    Root --> S1["Session Scope: sess_1<br/>(plain filenames)"]
    Root --> S2["Session Scope: sess_2<br/>(plain filenames)"]
    Root --> US["User Scope: user/<br/>(filenames starting with 'user:')"]

    S1 --> F1["summary.txt (v0, v1)<br/>Visible ONLY in sess_1"]
    S2 --> F2["invoice_jan.pdf (v0)<br/>Visible ONLY in sess_2"]
    US --> F3["user:company_style.md (v0)<br/>Visible in BOTH sess_1 AND sess_2!"]

    style S1 fill:#fff8e1,stroke:#f57f17
    style S2 fill:#fff8e1,stroke:#f57f17
    style US fill:#e8eaf6,stroke:#283593
```

| Prefix | Example Filename | Visibility | Typical Use Cases |
| :--- | :--- | :--- | :--- |
| *(none)* | `"sales_q4.csv"` | **Current session only** (`app_name` + `user_id` + `session_id`) | Uploaded PDFs for this chat, generated charts, intermediate tool outputs, draft reports |
| `"user:"` | `"user:company_style.md"` | **All sessions for this user** (`app_name` + `user_id`) | Brand guidelines, user's resume/profile photo, saved templates, reusable reference docs |

> [!NOTE]
> **Session Rewind & Scoping:** If you call `await runner.rewind_async(...)` to undo a turn in a session, ADK rolls back **session-scoped** state and artifacts, while **`user:`-scoped** artifacts remain untouched.

> [!TIP]
> Unlike `session.state` (which also has `app:` and `temp:` prefixes), **Artifacts only have two scopes**: plain (session-scoped) and `user:` (user-scoped).

---

## 4. Storage Backends: Where Do the Bytes Actually Live?

ADK decouples your agent code from storage via the `BaseArtifactService` interface. Your tools and callbacks always call `tool_context.save_artifact(...)` and `tool_context.load_artifact(...)` — you only swap the backend once when wiring up your `Runner`.

```mermaid
flowchart LR
    Code["Your Agent / Tool / Callback<br/>tool_context.save_artifact()<br/>tool_context.load_artifact()"] --> Interface["BaseArtifactService<br/>(Abstract Interface)"]

    Interface --> Mem["InMemoryArtifactService()<br/>─────────────────────<br/>Storage: Python RAM dict<br/>URI: memory://apps/...<br/>Use: Unit tests & quick demos"]
    Interface --> File["FileArtifactService(root_dir)<br/>─────────────────────<br/>Storage: Local filesystem<br/>URI: file:///path/apps/...<br/>Use: Local dev & inspection"]
    Interface --> GCS["GcsArtifactService(bucket_name)<br/>─────────────────────<br/>Storage: Google Cloud Storage<br/>URI: gs://bucket/...<br/>Use: Production (Cloud Run/GKE)"]

    style Mem fill:#fce4ec,stroke:#c2185b
    style File fill:#e3f2fd,stroke:#1565c0
    style GCS fill:#e8f5e9,stroke:#2e7d32
```

### Exact Storage Layouts & `canonical_uri` Formats

| Backend | Constructor | Persistence | `canonical_uri` / Storage Path Layout |
| :--- | :--- | :--- | :--- |
| **`InMemoryArtifactService`** | `InMemoryArtifactService()` | Lost when process exits (not multi-worker safe) | `memory://apps/{app}/users/{user}/sessions/{sess}/artifacts/{file}/versions/{v}` |
| **`FileArtifactService`** | `FileArtifactService(root_dir="./artifacts")` | Survives restarts on local disk | `file://{root}/apps/{app}/users/{user}/sessions/{sess}/artifacts/{file}/versions/{v}/{file}` (plus `metadata.json` alongside it!) |
| **`GcsArtifactService`** | `GcsArtifactService(bucket_name="my-bucket")` | Durable, multi-instance cloud storage | Session: `gs://{bucket}/{app}/{user}/{sess}/{file}/{v}`<br/>User: `gs://{bucket}/{app}/{user}/user/{file}/{v}` |

### Wiring It Into `Runner` vs. `InMemoryRunner`

- **`InMemoryRunner`** automatically wires up `InMemorySessionService`, `InMemoryArtifactService`, and `InMemoryMemoryService` for you out of the box.
- **`Runner`** sets `artifact_service=None` by default! If you forget to pass `artifact_service=...` to `Runner`, calling `save_artifact()` raises a `ValueError` telling you no artifact service is configured.

```python
from google.adk.runners import Runner, InMemoryRunner
from google.adk.sessions import InMemorySessionService
from google.adk.artifacts import (
    InMemoryArtifactService,
    FileArtifactService,
    GcsArtifactService,
)

# Option A: Quickest local dev (InMemoryArtifactService is auto-configured!)
dev_runner = InMemoryRunner(agent=root_agent, app_name="my_app")

# Option B: Local disk persistence (great for inspecting saved files in Finder/VS Code)
local_runner = Runner(
    agent=root_agent,
    app_name="my_app",
    session_service=InMemorySessionService(),
    artifact_service=FileArtifactService(root_dir="/tmp/adk_artifacts"),
)

# Option C: Production on Google Cloud (Cloud Run / GKE / Agent Engine)
prod_runner = Runner(
    agent=root_agent,
    app_name="my_app",
    session_service=session_service,
    artifact_service=GcsArtifactService(bucket_name="my-adk-artifacts-bucket"),
)
```

---

## 5. Hands-On Python Examples: Saving, Loading, Listing & Versioning

There are **three places** you interact with artifacts in Python:
1. **Directly via `ArtifactService`** (e.g., pre-seeding files before a session starts, or downloading generated files in your web backend after a run).
2. **Inside a Tool** via `tool_context` (`ToolContext`).
3. **Inside a Callback** via `callback_context` (`CallbackContext`).

> [!TIP]
> `ToolContext` inherits its artifact methods from `CallbackContext`, so the four methods are **identical** in both tools and callbacks — and **all four are `async` (must be `await`ed)**:
> - `await ctx.save_artifact(filename, artifact, custom_metadata=None) -> int`
> - `await ctx.load_artifact(filename, version=None) -> types.Part | None`
> - `await ctx.list_artifacts() -> list[str]`
> - `await ctx.get_artifact_version(filename, version=None) -> ArtifactVersion | None`

### Example A: Direct `ArtifactService` CRUD, Versioning & Cross-Session Scoping

Run this standalone script (no API keys or cloud credentials required) to see versioning and scoping in action:

```python
import asyncio
from google.genai import types
from google.adk.artifacts import InMemoryArtifactService

async def main():
    svc = InMemoryArtifactService()

    # 1. Save Version 0 of a session-scoped artifact
    v0 = await svc.save_artifact(
        app_name="invoice_app",
        user_id="alice",
        session_id="sess_1",
        filename="summary.txt",
        artifact=types.Part.from_text(text="Draft 1: Q4 revenue was $1.2M."),
        custom_metadata={"author": "draft_tool", "stage": "v1"},
    )

    # 2. Save Version 1 — does NOT overwrite v0!
    v1 = await svc.save_artifact(
        app_name="invoice_app",
        user_id="alice",
        session_id="sess_1",
        filename="summary.txt",
        artifact=types.Part.from_text(text="Final: Q4 revenue was $1.25M."),
        custom_metadata={"author": "review_tool", "stage": "final"},
    )

    # 3. Save a user-scoped artifact ("user:" prefix)
    v_user = await svc.save_artifact(
        app_name="invoice_app",
        user_id="alice",
        session_id="sess_1",
        filename="user:company_style.md",
        artifact=types.Part.from_text(text="Always format currency in USD."),
    )
    print(f"Saved summary.txt versions: v{v0}, v{v1}; user:company_style.md: v{v_user}")

    # 4. Load latest vs. an explicit historical version
    latest = await svc.load_artifact(
        app_name="invoice_app", user_id="alice", session_id="sess_1", filename="summary.txt"
    )
    older = await svc.load_artifact(
        app_name="invoice_app", user_id="alice", session_id="sess_1", filename="summary.txt", version=0
    )
    print("Latest:", latest.text)
    print("Version 0:", older.text)

    # 5. Inspect metadata without downloading payload bytes
    meta = await svc.get_artifact_version(
        app_name="invoice_app", user_id="alice", session_id="sess_1", filename="summary.txt"
    )
    print("Metadata:", meta.version, meta.canonical_uri, meta.custom_metadata)

    # 6. Compare what is visible in sess_1 vs. a brand-new sess_2!
    keys_sess1 = await svc.list_artifact_keys(
        app_name="invoice_app", user_id="alice", session_id="sess_1"
    )
    keys_sess2 = await svc.list_artifact_keys(
        app_name="invoice_app", user_id="alice", session_id="sess_2"
    )
    print("Visible in sess_1:", keys_sess1)
    print("Visible in sess_2:", keys_sess2)

asyncio.run(main())
```

**Verified Output:**
```text
Saved summary.txt versions: v0, v1; user:company_style.md: v0
Latest: Final: Q4 revenue was $1.25M.
Version 0: Draft 1: Q4 revenue was $1.2M.
Metadata: 1 memory://apps/invoice_app/users/alice/sessions/sess_1/artifacts/summary.txt/versions/1 {'author': 'review_tool', 'stage': 'final'}
Visible in sess_1: ['summary.txt', 'user:company_style.md']
Visible in sess_2: ['user:company_style.md']
```

Notice how `sess_2` automatically sees `user:company_style.md`, while `summary.txt` stays privately isolated to `sess_1`!

### Example B: Saving Artifacts Inside a Tool (`ToolContext`)

```python
from google.genai import types
from google.adk.tools import ToolContext

async def export_sales_csv(tool_context: ToolContext) -> dict:
    """Exports Q4 sales rows to an artifact instead of flooding chat history."""
    csv_bytes = b"region,revenue\nNA,50000\nEMEA,30000\nAPAC,15000\n"
    part = types.Part.from_bytes(data=csv_bytes, mime_type="text/csv")

    # Saves to ArtifactService AND records EventActions.artifact_delta["sales_q4.csv"] = 0
    version = await tool_context.save_artifact(
        filename="sales_q4.csv",
        artifact=part,
        custom_metadata={"rows": 3},
    )

    # Return ONLY a tiny JSON receipt to conversation history!
    return {
        "status": "saved",
        "filename": "sales_q4.csv",
        "version": version,
        "size_bytes": len(csv_bytes),
    }
```

### Example C: Reading a `user:` Artifact Inside a Callback (`CallbackContext`)

Want to inject a user's persistent style guide or template into the system prompt automatically on every turn? Use `before_model_callback`:

```python
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest

async def inject_user_guidelines(
    callback_context: CallbackContext, llm_request: LlmRequest
):
    """Loads a user-scoped artifact and appends it to system instructions."""
    part = await callback_context.load_artifact("user:brand_guidelines.md")
    if part and part.text:
        llm_request.append_instructions([
            f"Follow these brand guidelines:\n{part.text}"
        ])
    return None  # Continue normally to the LLM
```

---

## 6. How `LoadArtifactsTool` Works Under the Hood (The Ephemeral Injection Magic!)

This is the single most important mechanic to understand in ADK Artifacts.

Suppose your tool just saved `sales_q4.csv` (or a PDF, or an image) into `ArtifactService`. Remember the #1 rule: **the LLM cannot see it yet!** How do you let the LLM inspect artifacts **without** permanently bloating the chat history?

ADK ships with a built-in tool called **`load_artifacts`** (an instance of `LoadArtifactsTool`):

```python
from google.adk.agents import LlmAgent
from google.adk.tools import load_artifacts  # Pre-instantiated LoadArtifactsTool()

agent = LlmAgent(
    name="analyst",
    model="gemini-2.5-flash",
    instruction="Export sales and answer user questions about them.",
    tools=[export_sales_csv, load_artifacts],
)
```

### What Happens Step by Step Across Two Turns

`LoadArtifactsTool` does **two clever things** inside its `process_llm_request()` hook:
1. **Before every LLM call**, it calls `list_artifacts()` and appends a dynamic system instruction telling the model: *"You have a list of artifacts: `["sales_q4.csv"]`. Call `load_artifacts` before answering questions about them."*
2. **When the model calls `load_artifacts(artifact_names=["sales_q4.csv"])`:**
   - What gets saved to **persistent session history** (`run_async` return value) is **ONLY a tiny text stub**:
     `{"artifact_names": ["sales_q4.csv"], "status": "artifact contents temporarily inserted and removed. to access these artifacts, call load_artifacts tool again."}`
   - What gets injected into **`llm_request.contents`** for the **immediate next LLM call ONLY** is the actual artifact content (`Artifact sales_q4.csv is:` + payload).
   - **On Turn 2**, because the payload was never written into session history, **it is completely gone from the prompt!**

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Runner as ADK Runner &<br/>LoadArtifactsTool
    participant Session as Session History<br/>(Persisted)
    participant Store as ArtifactService<br/>(Filing Cabinet)
    participant LLM as Gemini / LLM

    User->>Runner: "Export and analyze Q4 sales"
    Runner->>LLM: Call #1: User prompt
    LLM-->>Runner: FunctionCall: export_sales_csv()
    Runner->>Store: save_artifact("sales_q4.csv", csv_bytes)
    Store-->>Runner: version = 0
    Runner->>Session: Save tiny receipt + artifact_delta={"sales_q4.csv": 0}

    Note over Runner: LoadArtifactsTool sees ["sales_q4.csv"]<br/>and tells LLM the filename exists
    Runner->>LLM: Call #2: Receipt + Dynamic Instruction ["sales_q4.csv"]
    LLM-->>Runner: FunctionCall: load_artifacts(["sales_q4.csv"])

    Runner->>Session: Save ONLY tiny stub:<br/>{"artifact_names": ["sales_q4.csv"], "status": "temporarily inserted..."}
    Runner->>Store: load_artifact("sales_q4.csv")
    Store-->>Runner: csv_bytes (converted to safe text Part)
    Note over Runner,LLM: EPHEMERAL INJECTION!<br/>Attached to llm_request.contents for Call #3 ONLY
    Runner->>LLM: Call #3: History + [TEMP: "Artifact sales_q4.csv is: region,revenue..."]
    LLM-->>Runner: "Q4 total is $95,000 across 3 regions."
    Runner->>Session: Save final answer (NO CSV bytes persisted!)

    User->>Runner: Turn 2: "Thanks!"
    Note over Runner,LLM: CSV bytes are AUTOMATICALLY GONE!<br/>Zero token snowball on Turn 2!
    Runner->>LLM: Call #4: History (tiny stub + answer) + "Thanks!"
    LLM-->>Runner: "Got it! Anything else?"
```

### Verified Proof From `google-adk==2.15.0`

When we ran this exact 2-turn conversation locally and printed every `Part` inside `llm_request.contents` on each LLM call, here is what the model actually received:

```text
LLM Call #1:
  - user: text('Export and analyze Q4 sales')

LLM Call #2:
  - user: text('Export and analyze Q4 sales')
  - model: call(export_sales_csv({}))
  - user: resp(export_sales_csv -> {'status': 'saved', 'filename': 'sales_q4.csv', 'version': 0, 'size_bytes': 46})
  - user: dynamic system instruction listing ["sales_q4.csv"]

LLM Call #3 (ONLY call that sees the file bytes!):
  - ...previous history...
  - model: call(load_artifacts({'artifact_names': ['sales_q4.csv']}))
  - user: resp(load_artifacts -> {'artifact_names': ['sales_q4.csv'], 'status': 'artifact contents temporarily inserted and removed...'})
  - user: text('Artifact sales_q4.csv is:')
  - user: text('region,revenue\nNA,50000\nEMEA,30000\nAPAC,15000\n')   <-- INJECTED HERE ONLY

LLM Call #4 (Turn 2 — "Thanks!"):
  - ...previous history (tiny stub only)...
  - model: text('Q4 total is $95,000 across 3 regions.')
  - user: text('Thanks!')                                             <-- CSV BYTES ARE GONE!

Is raw CSV stored in persistent session history? False
```

### Automatic MIME Type Safety (`as_safe_part_for_llm`)

Gemini accepts specific binary MIME types inline, while rejecting others (like `.docx`, `.csv`, `.xlsx`, or `image/svg+xml`). `LoadArtifactsTool` automatically runs `as_safe_part_for_llm()` before sending an artifact to the model:

```mermaid
flowchart TD
    In["Loaded Artifact (types.Part)"] --> CheckInline{"Has inline_data?"}
    CheckInline -->|No (text or file_data URI)| PassThrough["Pass directly to LLM"]
    CheckInline -->|Yes| CheckMime{"MIME type?"}

    CheckMime -->|"image/*, audio/*, video/*, application/pdf<br/>(EXCEPT image/svg, image/svg+xml, image/xml)"| Native["Send as native multimodal inline_data"]
    CheckMime -->|".docx"| Docx["Extract text from DOCX -> Part.from_text()"]
    CheckMime -->|"text/*, JSON, CSV, XML, SVG"| Text["Decode UTF-8 -> Part.from_text()"]
    CheckMime -->|".xlsx / .xls"| Sheet{"enable_spreadsheet_parsing=True?"}
    Sheet -->|Yes| ParseSheet["Parse spreadsheet -> Part.from_text()"]
    Sheet -->|No| Placeholder["Fallback text summary:<br/>'[Binary artifact: name, type, size KB]'"]
    CheckMime -->|"Other binary (e.g. .zip, .exe)"| Placeholder

    style Native fill:#e8f5e9,stroke:#2e7d32
    style Docx fill:#e3f2fd,stroke:#1565c0
    style Text fill:#e3f2fd,stroke:#1565c0
    style ParseSheet fill:#e3f2fd,stroke:#1565c0
    style Placeholder fill:#fff3e0,stroke:#e65100
```

### Customizing `LoadArtifactsTool`

Instead of the default `load_artifacts` singleton, you can instantiate `LoadArtifactsTool(...)` with three optional hooks:

```python
from google.adk.tools.load_artifacts_tool import LoadArtifactsTool

custom_loader = LoadArtifactsTool(
    # 1. Turn on built-in .xlsx / .xls text extraction (off by default)
    enable_spreadsheet_parsing=True,

    # 2. Filter or redact which artifact names the LLM is allowed to see
    process_artifact_names=lambda names: [
        n for n in names if not n.startswith("internal_")
    ],

    # 3. Transform an artifact before it reaches the LLM (sync or async)
    #    Signature: (artifact: types.Part, artifact_name: str) -> types.Part | None
    process_artifact=my_custom_transformer,
)
```

---

## 7. Handling User File Uploads with `SaveFilesAsArtifactsPlugin`

What happens when a **user** uploads a PDF, image, or CSV in a chat message (for example via `adk web` or your own frontend API)?

By default, that binary file sits right inside the user's message in session history — meaning it gets **re-sent on every subsequent turn**!

ADK solves this with a built-in plugin: **`SaveFilesAsArtifactsPlugin`**.

```mermaid
flowchart LR
    Msg["User Message<br/>1. Text: 'Review this invoice'<br/>2. Blob: invoice_2026.pdf (2 MB)"] --> Plugin["SaveFilesAsArtifactsPlugin<br/>(on_user_message_callback)"]

    Plugin --> SizeCheck{"Size <= 20 MB?"}
    SizeCheck -->|No| Err["Replace blob with:<br/>'[Upload Error: exceeds 20MB]'"]
    SizeCheck -->|Yes| Save["Save copy to ArtifactService<br/>filename = display_name (or auto-generated)"]

    Save --> Replace["Replace blob in message with:<br/>[Uploaded Artifact: 'invoice_2026.pdf']"]
    Replace --> UriCheck{"attach_file_reference=True<br/>AND canonical_uri is gs:// or http(s)://?"}
    UriCheck -->|Yes (e.g. GcsArtifactService)| AttachRef["Also attach Part(file_data=gs://...)<br/>so Gemini can read directly from GCS"]
    UriCheck -->|No (InMemory / FileArtifactService)| TextOnly["Placeholder text only<br/>(Model uses load_artifacts to read it)"]
```

### How to Enable It

```python
from google.adk.agents import LlmAgent
from google.adk.plugins.save_files_as_artifacts_plugin import (
    SaveFilesAsArtifactsPlugin,
)
from google.adk.runners import InMemoryRunner
from google.adk.tools import load_artifacts

agent = LlmAgent(
    name="invoice_assistant",
    model="gemini-2.5-flash",
    instruction="Help users review uploaded invoices.",
    tools=[load_artifacts],  # Pair with load_artifacts so the model can open uploads!
)

runner = InMemoryRunner(
    agent=agent,
    app_name="invoice_app",
    plugins=[
        SaveFilesAsArtifactsPlugin(
            # Default is True: attaches a gs:// FileData part when backed by GCS.
            # Set False if you want strict on-demand loading via load_artifacts even on GCS.
            attach_file_reference=True,
        )
    ],
)
```

> [!TIP]
> **Filename tip for uploads:** `SaveFilesAsArtifactsPlugin` uses `part.inline_data.display_name` as the artifact filename. If `display_name` is missing, it auto-generates `artifact_{invocation_id}_{index}`. Always set `display_name` on uploaded `types.Blob` parts so the model sees meaningful names like `"invoice_2026.pdf"`.

---

## 8. Real-World Patterns & Best Practices

### Pattern 1: Multimodal Uploads (`SaveFilesAsArtifactsPlugin` + `load_artifacts`)
- **Best for:** User-uploaded images, PDFs, audio clips, screenshots, or small CSV/DOCX files.
- **How it works:** Plugin offloads the binary upload out of the user message into `ArtifactService`; `load_artifacts` feeds it cleanly into the LLM on the single turn it's needed.

### Pattern 2: Agent-Generated Deliverables (Downloads for the User)
- **Best for:** Your agent generates a PNG chart, a formatted PDF report, a PowerPoint deck, or a cleaned CSV for the user to download.
- **How it works:**
  1. Your tool saves the file via `await tool_context.save_artifact("q4_report.pdf", pdf_part)`.
  2. ADK automatically records `event.actions.artifact_delta["q4_report.pdf"] = 0` on the emitted `Event`.
  3. Your UI (such as `adk web` or your custom FastAPI/Next.js frontend) watches `event.actions.artifact_delta` and renders a download button that fetches the bytes from `ArtifactService`!

### Pattern 3: Pass-by-Reference + Custom Reader Tool (For Huge Text/Log/JSON Files!)

> [!WARNING]
> **When NOT to rely on `load_artifacts` alone:**
> `load_artifacts` loads the **entire** artifact into the single LLM call. If an artifact is a 5 MB application log file (100,000 lines), loading the whole file even for 1 turn can blow past your context window or cost a fortune!

For massive text/log/JSON artifacts, use the **Pass-by-Reference + Custom Search/Slice Tool** pattern:
1. Tool #1 saves the giant payload as an artifact and returns a **tiny handle** (`filename`, `line_count`).
2. Tool #2 (`search_artifact`) loads the artifact inside Python, filters for only what the LLM asked for, and returns the 2 matching lines!

```python
from google.genai import types
from google.adk.tools import ToolContext

async def fetch_large_logs(service: str, tool_context: ToolContext) -> dict:
    """Fetches logs for a service, stores them as an artifact, and returns a handle."""
    # Imagine 50,000 lines fetched from your logging backend
    lines = [f"2026-12-01T10:00:{i:02d}Z INFO {service} ok" for i in range(50)]
    lines[23] = f"2026-12-01T10:00:23Z ERROR {service} ConnectionResetError: upstream timed out"
    lines[41] = f"2026-12-01T10:00:41Z ERROR {service} RetryExhausted: giving up after 3 attempts"
    payload = "\n".join(lines).encode("utf-8")

    filename = f"{service}_logs.txt"
    version = await tool_context.save_artifact(
        filename=filename,
        artifact=types.Part.from_bytes(data=payload, mime_type="text/plain"),
        custom_metadata={"service": service, "line_count": len(lines)},
    )
    return {
        "status": "saved_as_artifact",
        "filename": filename,
        "version": version,
        "line_count": len(lines),
        "hint": "Call search_artifact(filename, keyword) to inspect matching lines.",
    }

async def search_artifact(
    filename: str, keyword: str, tool_context: ToolContext
) -> dict:
    """Searches a saved text artifact in Python and returns only matching lines."""
    part = await tool_context.load_artifact(filename=filename)
    if part is None:
        return {"error": f"Artifact '{filename}' not found."}

    text = part.text if part.text is not None else part.inline_data.data.decode("utf-8")
    matches = [
        {"line": idx + 1, "text": line}
        for idx, line in enumerate(text.splitlines())
        if keyword.lower() in line.lower()
    ]
    return {
        "filename": filename,
        "keyword": keyword,
        "match_count": len(matches),
        "matches": matches[:20],
    }
```

**Why this pattern shines:** The LLM **never** sees the 48 boring `INFO` lines — it gets only lines 24 and 42 — while the full lossless log file remains safely archived in `ArtifactService` if the agent or user needs another slice later!

### Pattern 4: Sharing Heavy Data Between Sub-Agents
In a `SequentialAgent` or multi-agent workflow:
- **Agent A** generates a dataset or chart, saves it with `await tool_context.save_artifact("chart.png", part)`, and stores only the filename in `tool_context.state["latest_chart"] = "chart.png"`.
- **Agent B** reads `filename = tool_context.state["latest_chart"]` and calls `await tool_context.load_artifact(filename)`.
- Result: zero binary serialization inside `session.state`, and zero token bloat in shared conversation history!

---

## 9. Advanced Pattern: Artifact Offloading + Sandboxed Explorer (The Coding-Agent Pattern)

What if your agent calls APIs or MCP tools that return **huge, noisy JSON payloads** (50 KB–5 MB) and you do **not** know upfront which fields the user will ask about?

Modern coding agents solve this by spilling oversized tool output to a file on disk and exploring it on demand with `jq`, `rg`, or short Python scripts. In ADK, you can build the exact same pattern cleanly using **an `after_tool_callback` + `ArtifactService` + a sandboxed explorer tool** — without even modifying your existing API tools!

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Agent as ADK LlmAgent
    participant API as fetch_orders()<br/>(artifact-unaware)
    participant CB as after_tool_callback<br/>(offload_large_tool_outputs)
    participant Store as ArtifactService
    participant Exp as Explorer / Sandbox Tool<br/>(jq / DuckDB / Python Sandbox)

    User->>Agent: "Find failed orders for cust_42"
    Agent->>API: fetch_orders("cust_42")
    API-->>CB: Raw 25 KB JSON (100 orders)
    Note over CB: Payload > MAX_INLINE_BYTES!<br/>Automatically offload to ArtifactService
    CB->>Store: save_artifact("fetch_orders_output.json", raw_bytes)
    CB-->>Agent: Tiny 614-byte receipt + schema preview<br/>(top-level keys, orders_count=100, 1 sample row)
    Note over Agent: Model sees exact JSON shape<br/>without paying for 100 raw rows!
    Agent->>Exp: query_json_artifact(filename, status=="FAILED", ...)
    Exp->>Store: load_artifact("fetch_orders_output.json")
    Store-->>Exp: Raw 25 KB JSON
    Exp-->>Agent: Exact 343-byte result (3 FAILED orders)
    Agent-->>User: "Found 3 FAILED orders totaling $361.50 (PAYMENT_DECLINED)."
```

### Verified Runnable Example (Zero-Modification Tool Offloading)

Notice two key design wins in the verified `google-adk==2.15.0` example below:
1. **`fetch_orders()` stays 100% artifact-unaware** — the `after_tool_callback` intercepts *any* tool response over `MAX_INLINE_BYTES`, saves it as an artifact, and replaces the response with a **schema preview** (top-level keys, list length, sample item) so the LLM knows the exact structure before querying.
2. **Safety spectrum for the explorer tool:** The snippet below uses a zero-shell-risk structured query tool (`query_json_artifact`). When you need arbitrary ad-hoc exploration, swap its inner body for a read-only `jq` / in-memory DuckDB query, or execute Python/shell commands inside an isolated sandbox (Docker/gVisor via `ContainerCodeExecutor`, `GkeCodeExecutor`, or `AgentEngineSandboxCodeExecutor`) with strict timeouts, capped `stdout`, and no outbound network access.

```python
import asyncio
import json
from typing import Any

from google.genai import types
from google.adk.agents import LlmAgent
from google.adk.runners import InMemoryRunner
from google.adk.tools import BaseTool, ToolContext

MAX_INLINE_BYTES = 2_000  # e.g., 8_000 bytes in production


def _build_schema_preview(data: Any) -> dict[str, Any]:
    """Builds a tiny structural preview so the LLM knows exact keys before querying."""
    if isinstance(data, list):
        return {
            "type": "list",
            "item_count": len(data),
            "sample_first_item": data[0] if data else None,
        }
    if isinstance(data, dict):
        preview: dict[str, Any] = {
            "type": "dict",
            "top_level_keys": list(data.keys())[:20],
        }
        for k, v in data.items():
            if isinstance(v, list):
                preview[f"{k}_count"] = len(v)
                if v:
                    preview[f"{k}_sample"] = v[0]
        return preview
    return {"type": type(data).__name__}


async def offload_large_tool_outputs(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict[str, Any],
) -> dict[str, Any] | None:
    """after_tool_callback: automatically spills oversized JSON responses to an Artifact."""
    if tool.name == "query_json_artifact":
        return None  # Don't re-offload the explorer tool's own results

    raw = json.dumps(tool_response).encode("utf-8")
    if len(raw) <= MAX_INLINE_BYTES:
        return None  # Small response -> pass straight through unchanged

    filename = f"{tool.name}_output.json"
    version = await tool_context.save_artifact(
        filename=filename,
        artifact=types.Part.from_bytes(data=raw, mime_type="application/json"),
        custom_metadata={"source_tool": tool.name, "size_bytes": len(raw)},
    )
    return {
        "status": "offloaded_to_artifact",
        "filename": filename,
        "version": version,
        "size_bytes": len(raw),
        "schema_preview": _build_schema_preview(tool_response),
        "hint": (
            "Payload was too large for chat history. Call query_json_artifact(...) "
            "to filter, aggregate, or inspect specific fields."
        ),
    }


async def fetch_orders(customer_id: str) -> dict[str, Any]:
    """Returns raw order history (completely unaware of ArtifactService!)."""
    orders = [
        {
            "order_id": f"ORD-{1000 + i}",
            "customer_id": customer_id,
            "status": "FAILED" if i in (17, 42, 88) else "DELIVERED",
            "amount_usd": 120.50 if i in (17, 42, 88) else 25.00,
            "error_code": "PAYMENT_DECLINED" if i in (17, 42, 88) else None,
            "audit_trace": "x" * 120,  # noisy metadata
        }
        for i in range(100)
    ]
    return {"customer_id": customer_id, "orders": orders}


async def query_json_artifact(
    filename: str,
    list_key: str,
    filter_field: str,
    filter_equals: str,
    select_fields: list[str],
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Safe, read-only structured explorer over a saved JSON artifact.

    For arbitrary ad-hoc expressions in production, replace the filtering block
    with a read-only jq/DuckDB runner or an isolated container/sandbox executor.
    """
    part = await tool_context.load_artifact(filename)
    if part is None or part.inline_data is None:
        return {"error": f"Artifact '{filename}' not found."}

    data = json.loads(part.inline_data.data.decode("utf-8"))
    rows = data.get(list_key, []) if isinstance(data, dict) else data
    matched = [
        r for r in rows
        if isinstance(r, dict) and str(r.get(filter_field)) == filter_equals
    ]
    projected = [{f: r.get(f) for f in select_fields} for r in matched[:25]]

    return {
        "filename": filename,
        "total_rows_scanned": len(rows),
        "matched_count": len(matched),
        "results": projected,
    }


agent = LlmAgent(
    name="order_investigator",
    model="gemini-2.5-flash",
    instruction="Investigate customer orders using fetch_orders and query_json_artifact.",
    tools=[fetch_orders, query_json_artifact],
    after_tool_callback=offload_large_tool_outputs,
)
```

**Verified Output (Executed Locally with `InMemoryRunner`):**
```text
Raw payload saved in ArtifactService: 25,474 bytes
LLM received from fetch_orders:          614 bytes  (receipt + schema preview)
LLM received from query_json_artifact:   343 bytes  (exact 3 FAILED orders)
Total bytes sent to LLM across calls:    957 bytes  (96.2% reduction!)
```

### Note on ADK's Built-In `code_executor` vs. a Custom Explorer Tool

ADK ships with built-in code executors in `google.adk.code_executors` (`BuiltInCodeExecutor`, `ContainerCodeExecutor`, `GkeCodeExecutor`, `VertexAiCodeExecutor`, `AgentEngineSandboxCodeExecutor`, and dev-only `UnsafeLocalCodeExecutor`). Keep two `google-adk==2.15.0` details in mind:
1. **Python-centric:** Built-in `code_executor` runs Python code blocks emitted by the model rather than exposing a bash/shell tool.
2. **CSV-only auto-offloading:** The built-in `optimize_data_file=True` preprocessor currently auto-extracts **`text/csv` only** (not `application/json`). For large JSON payloads, combining **`after_tool_callback` -> `ArtifactService` -> custom sandboxed explorer tool** gives you full control and works across all models.

> [!CAUTION]
> **Security Rule for Shell/Python Explorers:** Never pass LLM-generated commands to `subprocess.run(..., shell=True)` or `exec()` directly inside your API server process. Always use either a **non-code query engine** (structured filter tool, read-only `jq`, or in-memory DuckDB) OR a **true isolated sandbox** (Docker/gVisor container, GKE Sandbox Pod, or Vertex AI Agent Engine Sandbox) with CPU/memory limits, short timeouts, and network disabled.

---

## 10. Top 7 Common Mistakes (And How to Avoid Them)

| # | Common Mistake | What Happens | Fix |
| :---: | :--- | :--- | :--- |
| **1** | Passing `Runner(...)` without `artifact_service=...` | `ValueError` when any tool calls `save_artifact()` | Always pass `artifact_service=InMemoryArtifactService()` / `FileArtifactService(...)` / `GcsArtifactService(...)` (or use `InMemoryRunner` for dev) |
| **2** | Forgetting `async` / `await` on `save_artifact` or `load_artifact` | Returns an unawaited coroutine object instead of saving/loading! | Make your tool/callback `async def` and always `await tool_context.save_artifact(...)` |
| **3** | Saving an artifact and expecting the LLM to automatically read it | The LLM replies *"I don't see the file contents"* | Add `load_artifacts` to `agent.tools`, OR give the agent a custom reader tool that calls `load_artifact()` |
| **4** | Assuming `load_artifacts` keeps the file visible on Turn 2 | On Turn 2, the file is gone (by design!) | That's normal! `LoadArtifactsTool` explicitly tells the model to call `load_artifacts` again whenever it needs to re-read an artifact |
| **5** | Passing a raw `str` or `bytes` instead of `types.Part` | Validation error (`InputValidationError`) | Wrap bytes with `types.Part.from_bytes(data=..., mime_type=...)` or text with `types.Part.from_text(text=...)` |
| **6** | Forgetting `user:` prefix for cross-session files | File disappears in the user's next session | Prefix filename with `"user:"` (e.g., `"user:resume.pdf"`) |
| **7** | Uploading files > 20 MB via `SaveFilesAsArtifactsPlugin` | Plugin rejects inline blob with `[Upload Error: ... exceeds 20MB]` | Upload large files directly to GCS from your frontend and pass a `types.Part.from_uri("gs://...", mime_type=...)` reference instead |

---

## 11. Quick-Reference Cheat Sheet

### Imports
```python
from google.genai import types
from google.adk.artifacts import (
    BaseArtifactService,
    InMemoryArtifactService,
    FileArtifactService,
    GcsArtifactService,
)
from google.adk.tools import ToolContext, load_artifacts
from google.adk.tools.load_artifacts_tool import LoadArtifactsTool
from google.adk.plugins.save_files_as_artifacts_plugin import SaveFilesAsArtifactsPlugin
```

### Context Methods (Inside Tools & Callbacks)
```python
# Save (returns int version: 0, 1, 2...)
version = await tool_context.save_artifact(
    filename="report.pdf",               # or "user:report.pdf" for cross-session
    artifact=types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
    custom_metadata={"source": "billing"},
)

# Load latest version (or a specific version=0)
part = await tool_context.load_artifact("report.pdf")
part_v0 = await tool_context.load_artifact("report.pdf", version=0)

# List all artifact filenames visible in this session (session + user: scopes)
names = await tool_context.list_artifacts()

# Inspect metadata (version, canonical_uri, mime_type, create_time, custom_metadata)
meta = await tool_context.get_artifact_version("report.pdf")
```

### Direct `BaseArtifactService` Methods (Outside Tools / In App Backend)
```python
await service.save_artifact(app_name=..., user_id=..., session_id=..., filename=..., artifact=..., custom_metadata=...)
await service.load_artifact(app_name=..., user_id=..., session_id=..., filename=..., version=None)
await service.list_artifact_keys(app_name=..., user_id=..., session_id=...)
await service.list_versions(app_name=..., user_id=..., session_id=..., filename=...)
await service.list_artifact_versions(app_name=..., user_id=..., session_id=..., filename=...)
await service.get_artifact_version(app_name=..., user_id=..., session_id=..., filename=..., version=None)
await service.delete_artifact(app_name=..., user_id=..., session_id=..., filename=...)
```

### Decision Flowchart: Should This Be an Artifact?

```mermaid
flowchart TD
    Q1{"Is it binary (PDF, image, audio, video)<br/>or a large document/export/log?"}
    Q1 -->|No — small flag, ID, or config dict| UseState["Use session.state"]
    Q1 -->|Yes| Q2{"Does the user need it across<br/>multiple chat sessions?"}
    Q2 -->|Yes| UserScope["Save Artifact with 'user:' prefix"]
    Q2 -->|No — this conversation only| SessScope["Save Artifact with plain filename"]

    UserScope --> Q3{"How should the LLM read it?"}
    SessScope --> Q3
    Q3 -->|"Multimodal (image/PDF/audio)<br/>or modest text/CSV/DOCX"| UseLoad["Add built-in load_artifacts tool<br/>(ephemeral 1-turn injection)"]
    Q3 -->|"Huge text/log/JSON (>10 KB)<br/>fixed search or ad-hoc queries"| UseCustom["Offload via after_tool_callback +<br/>custom search / jq / sandboxed explorer tool"]
    Q3 -->|"Downloadable output only<br/>(LLM doesn't need to re-read)"| UseDelta["Let frontend read event.actions.artifact_delta"]

    style UseState fill:#e3f2fd,stroke:#1565c0
    style UseLoad fill:#e8f5e9,stroke:#2e7d32
    style UseCustom fill:#fff3e0,stroke:#e65100
    style UseDelta fill:#f3e5f5,stroke:#6a1b9a
```
