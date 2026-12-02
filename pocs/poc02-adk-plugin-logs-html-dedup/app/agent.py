"""ADK App entrypoint for POC 02 (combining Mode 1A + Mode 1B BasePlugins)."""

from __future__ import annotations

import os

os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

from google.adk.agents import Agent
from google.adk.apps.app import App

from .plugins import PrefixSafeDedupPlugin, UnstructuredCompressorPlugin
from .tools import ccr_store, fetch_ci_build_log, fetch_incident_runbook_html

unstructured_plugin = UnstructuredCompressorPlugin(store=ccr_store)
dedup_plugin = PrefixSafeDedupPlugin(model="gemini-2.5-flash")

root_agent = Agent(
    name="devops_legacy_agent",
    model="gemini-2.5-flash",
    instruction=(
        "You are a DevOps incident assistant. Use fetch_ci_build_log and "
        "fetch_incident_runbook_html to diagnose build failures and cite runbook tickets."
    ),
    tools=[fetch_ci_build_log, fetch_incident_runbook_html],
)

app = App(name="app", root_agent=root_agent, plugins=[unstructured_plugin, dedup_plugin])
