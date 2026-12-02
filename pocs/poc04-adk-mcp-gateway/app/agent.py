"""ADK Agent connecting to the Headroom-Wrapped MCP Gateway via McpToolset."""

from __future__ import annotations

import os

from google.adk.agents import Agent
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

MCP_GATEWAY_URL = os.getenv("HEADROOM_MCP_GATEWAY_URL", "http://127.0.0.1:8790/mcp")


def build_mcp_consumer_agent(gateway_url: str = MCP_GATEWAY_URL) -> Agent:
    """Creates an ADK agent consuming the remote Headroom-Wrapped MCP Gateway."""
    headers = {}
    token = os.getenv("MCP_GATEWAY_BEARER_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    gateway_toolset = McpToolset(
        connection_params=StreamableHTTPConnectionParams(
            url=gateway_url,
            headers=headers or None,
        )
    )
    return Agent(
        name="mcp_inventory_agent",
        model="gemini-2.5-flash",
        instruction=(
            "Use query_legacy_inventory to inspect tenant shards. "
            "If an omitted record is needed, call headroom_retrieve with tenant_id and _ccr_hash."
        ),
        tools=[gateway_toolset],
    )


root_agent = build_mcp_consumer_agent()
