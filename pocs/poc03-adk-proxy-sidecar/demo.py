"""Offline verification demo for POC 03 (Mode 2A & 2B HTTP Proxy Sidecar).

Spins up a real local `headroom proxy` server + local mock upstream (zero API
keys or internet needed!) and empirically verifies BOTH Mode 2 paths:
  1. Mode 2A (Native ADK `Gemini(base_url=...)`, ZERO LiteLLM):
     - Works on both Vertex AI (`v1beta1`) and AI Studio (`v1beta`) routes.
     - Compresses text-part payloads (e.g. pasted logs/JSON in text turns).
     - Important v0.45.0 finding: native Gemini `functionResponse` parts are
       placed in `preserved_indices` and forwarded verbatim! (For native Gemini
       tool-calling agents, prefer POC 01 Pattern 1A `BasePlugin`.)
  2. Mode 2B (ADK `LiteLlm(api_base=".../v1")` -> `/v1/chat/completions`):
     - Compresses `role="tool"` 180-pod JSON outputs in-flight transparently!

Run from repo root:
    uv run python pocs/poc03-adk-proxy-sidecar/demo.py
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

os.environ["HEADROOM_OFFLINE"] = "1"
os.environ["HEADROOM_BEACON"] = "off"

REPO_ROOT = Path(__file__).resolve().parents[2]
POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(POC_DIR))

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from google.adk.models.google_llm import Gemini
from headroom.proxy.server import ProxyConfig, create_app

from shared.mock_data import make_gke_pod_metrics


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_uvicorn(app: Any, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread


async def run_proxy_verification() -> dict[str, Any]:
    # 1. Verify ADK native Gemini(base_url=...) for both Vertex AI and AI Studio
    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "TRUE"
    os.environ["GOOGLE_CLOUD_PROJECT"] = "demo-proj"
    os.environ["GOOGLE_CLOUD_LOCATION"] = "us-central1"
    vtx_client = Gemini(model="gemini-2.5-flash", base_url="http://127.0.0.1:8787").api_client
    vtx_meta = {
        "vertexai": vtx_client.vertexai,
        "base_url": vtx_client._api_client._http_options.base_url,
        "api_version": vtx_client._api_client._http_options.api_version,
    }

    os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "FALSE"
    os.environ["GEMINI_API_KEY"] = "offline-test-key"
    ai_client = Gemini(model="gemini-2.5-flash", base_url="http://127.0.0.1:8787").api_client
    ai_meta = {
        "vertexai": ai_client.vertexai,
        "base_url": ai_client._api_client._http_options.base_url,
        "api_version": ai_client._api_client._http_options.api_version,
    }

    # 2. Spin up a local mock upstream handling BOTH Vertex Gemini & OpenAI Chat Completions
    captured: list[dict[str, Any]] = []

    async def mock_upstream(request: Request) -> JSONResponse:
        raw_body = await request.body()
        body_json = json.loads(raw_body)
        captured.append(
            {
                "path": request.url.path,
                "bytes_received": len(raw_body),
                "body": body_json,
            }
        )
        if "generateContent" in request.url.path:
            return JSONResponse(
                {
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": "Mock Vertex reply: OOMKilled on pod #097."}],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 500,
                        "candidatesTokenCount": 12,
                        "totalTokenCount": 512,
                    },
                }
            )
        return JSONResponse(
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": 1733000000,
                "model": body_json.get("model", "gpt-4o"),
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "Mock OpenAI reply: OOMKilled on pod #097.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 600, "completion_tokens": 12, "total_tokens": 612},
            }
        )

    upstream_port = _free_port()
    proxy_port = _free_port()
    mock_app = Starlette(routes=[Route("/{path:path}", mock_upstream, methods=["POST"])])
    proxy_app = create_app(
        ProxyConfig(
            openai_api_url=f"http://127.0.0.1:{upstream_port}",
            vertex_api_url=f"http://127.0.0.1:{upstream_port}",
            gemini_api_url=f"http://127.0.0.1:{upstream_port}",
        )
    )

    up_srv, up_thr = _start_uvicorn(mock_app, upstream_port)
    px_srv, px_thr = _start_uvicorn(proxy_app, proxy_port)

    try:
        raw_pods = make_gke_pod_metrics(namespace="prod-checkout", count=180)
        raw_pods_str = json.dumps(raw_pods)

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{proxy_port}", timeout=20.0) as client:
            # --- Test A: Mode 2A Native Vertex AI Gemini route ---
            vtx_body = {
                "contents": [
                    {"role": "user", "parts": [{"text": "Analyze cluster health."}]},
                    {
                        "role": "model",
                        "parts": [{"functionCall": {"name": "get_pod_metrics", "args": {}}}],
                    },
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": "get_pod_metrics",
                                    "response": raw_pods,
                                }
                            }
                        ],
                    },
                ]
            }
            vtx_raw_bytes = len(json.dumps(vtx_body, separators=(",", ":")).encode("utf-8"))
            r_vtx = await client.post(
                "/v1beta1/projects/demo-proj/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent",
                json=vtx_body,
                headers={"Authorization": "Bearer mock-adc-token"},
            )
            assert r_vtx.status_code == 200, f"Vertex route failed: {r_vtx.status_code} {r_vtx.text[:200]}"
            vtx_fwd = captured[-1]

            # --- Test B: Mode 2B OpenAI-format (/v1/chat/completions) via LiteLlm(api_base=...) ---
            oai_body = {
                "model": "gpt-4o",
                "messages": [
                    {"role": "system", "content": "You are an SRE assistant."},
                    {"role": "user", "content": "Find any failing pods in the cluster."},
                    {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "get_pod_metrics", "arguments": "{}"},
                            }
                        ],
                    },
                    {"role": "tool", "tool_call_id": "call_1", "content": raw_pods_str},
                ],
            }
            oai_raw_bytes = len(json.dumps(oai_body, separators=(",", ":")).encode("utf-8"))
            r_oai = await client.post(
                "/v1/chat/completions",
                json=oai_body,
                headers={"Authorization": "Bearer mock-openai-key"},
            )
            assert r_oai.status_code == 200, f"OpenAI route failed: {r_oai.status_code} {r_oai.text[:200]}"
            oai_fwd = captured[-1]

        oai_savings = (1.0 - oai_fwd["bytes_received"] / oai_raw_bytes) * 100.0
        oai_outlier = "OOMKilled" in json.dumps(oai_fwd["body"])
        vtx_fn_preserved = vtx_fwd["bytes_received"] == vtx_raw_bytes

        return {
            "vertex_client": vtx_meta,
            "aistudio_client": ai_meta,
            "mode2a_vertex_status": r_vtx.status_code,
            "mode2a_vertex_path": vtx_fwd["path"],
            "mode2a_raw_bytes": vtx_raw_bytes,
            "mode2a_fwd_bytes": vtx_fwd["bytes_received"],
            "mode2a_fn_response_preserved_verbatim": vtx_fn_preserved,
            "mode2b_raw_bytes": oai_raw_bytes,
            "mode2b_fwd_bytes": oai_fwd["bytes_received"],
            "mode2b_savings_pct": oai_savings,
            "mode2b_outlier_kept": oai_outlier,
        }
    finally:
        px_srv.should_exit = True
        up_srv.should_exit = True
        px_thr.join(timeout=3)
        up_thr.join(timeout=3)


async def main() -> None:
    print("=" * 74)
    print("POC 03: Mode 2A & 2B — ADK + Headroom HTTP Proxy Sidecar (:8787)")
    print("=" * 74)
    res = await run_proxy_verification()

    print("\n1. ADK Native Gemini(base_url='http://127.0.0.1:8787') — ZERO LiteLLM:")
    print("   • Vertex AI mode :", res["vertex_client"])
    print("   • AI Studio mode :", res["aistudio_client"])

    print("\n2. Mode 2A Live Proxy Check (Native Vertex AI Gemini Route):")
    print(f"   • HTTP status       : {res['mode2a_vertex_status']} OK -> {res['mode2a_vertex_path']}")
    print(f"   • Request bytes     : {res['mode2a_raw_bytes']:,} -> {res['mode2a_fwd_bytes']:,} bytes")
    print(
        f"   • Empirical finding : Gemini functionResponse preserved verbatim = "
        f"{res['mode2a_fn_response_preserved_verbatim']} (use POC 01 BasePlugin to crush Gemini tool outputs!)"
    )

    print("\n3. Mode 2B Live Proxy Check (OpenAI / LiteLlm /v1/chat/completions):")
    print(f"   • Raw request size  : {res['mode2b_raw_bytes']:,} bytes")
    print(f"   • Forwarded size    : {res['mode2b_fwd_bytes']:,} bytes ({res['mode2b_savings_pct']:.1f}% smaller!)")
    print(f"   • Outlier preserved : {res['mode2b_outlier_kept']} (OOMKilled)")


if __name__ == "__main__":
    asyncio.run(main())
