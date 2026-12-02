"""ADK Agent & App entrypoint for POC 01 (supports `adk web` and `Runner`)."""

from __future__ import annotations

import os

os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

from google.adk.agents import Agent
from google.adk.apps.app import App

from .headroom_plugin import HeadroomToolPlugin
from .tools import ccr_store, get_pod_metrics, headroom_retrieve

plugin = HeadroomToolPlugin(store=ccr_store, model="gemini-2.5-flash")

root_agent = Agent(
    name="sre_triage_agent",
    model="gemini-2.5-flash",
    instruction=(
        "You are an SRE triage assistant. Use get_pod_metrics to inspect cluster health. "
        "If a tool output is compressed and you need a specific omitted routine pod, "
        "call headroom_retrieve with its _ccr_hash and search_term or start_index/limit."
    ),
    tools=[get_pod_metrics, headroom_retrieve],
)

# IMPORTANT: Always export `app = App(..., plugins=[plugin])` for `adk web` / `adk run`!
app = App(name="app", root_agent=root_agent, plugins=[plugin])
