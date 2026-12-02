"""Mode 1A: Append-only ADK BasePlugin using SmartCrusher + CCR CompressionStore."""

from __future__ import annotations

import json
import os
from typing import Any, Optional

# Enterprise air-gap defaults: disable opt-out telemetry beacon & auto downloads.
os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from headroom import SmartCrusher, SmartCrusherConfig
from headroom.cache.compression_store import CompressionStore
from headroom.tokenizers import get_tokenizer


class HeadroomToolPlugin(BasePlugin):
    """Compresses large JSON tool responses ONCE at tool-return time (append-only).

    Because earlier conversation turns are never mutated, provider KV/prefix
    caches (such as Vertex AI Gemini's 90% implicit cache) stay hot across turns.
    """

    def __init__(
        self,
        store: CompressionStore,
        *,
        model: str = "gemini-2.5-flash",
        lossless_min_savings_ratio: float = 0.99,
        max_items_after_crush: int = 10,
        factor_out_constants: bool = True,
        min_chars_to_compress: int = 1200,
    ) -> None:
        super().__init__(name="headroom_tool_plugin")
        self.store = store
        self.min_chars_to_compress = min_chars_to_compress
        self._tokenizer = get_tokenizer(model)
        self._crusher = SmartCrusher(
            SmartCrusherConfig(
                lossless_min_savings_ratio=lossless_min_savings_ratio,
                max_items_after_crush=max_items_after_crush,
                factor_out_constants=factor_out_constants,
                min_tokens_to_crush=200,
            )
        )
        self.stats: list[dict[str, Any]] = []

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        # 1. Recursion guard: never compress the CCR retrieval tool itself.
        if tool.name == "headroom_retrieve":
            return None

        raw_json = json.dumps(result, default=str)
        if len(raw_json) < self.min_chars_to_compress:
            return None

        try:
            # 2. Omit broad scope filter args ("{}") to avoid the SmartCrusher
            #    constant-filter keyword trap where broad params match every row.
            synthetic_msgs = [
                {"role": "user", "content": f"Analyze {tool.name} output for anomalies"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": tool.name, "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": raw_json},
            ]
            crushed = self._crusher.apply(synthetic_msgs, self._tokenizer)
            if crushed.tokens_before - crushed.tokens_after <= 0:
                return None

            compressed_str = crushed.messages[-1]["content"]
            content_hash = self.store.store(
                original=raw_json,
                compressed=compressed_str,
                tool_name=tool.name,
            )
            self.stats.append(
                {
                    "tool": tool.name,
                    "tokens_before": crushed.tokens_before,
                    "tokens_after": crushed.tokens_after,
                    "tokens_saved": crushed.tokens_before - crushed.tokens_after,
                    "hash": content_hash,
                }
            )
            return {
                "_headroom_compressed": True,
                "_ccr_hash": content_hash,
                "_note": (
                    f"Compressed {crushed.tokens_before} -> {crushed.tokens_after} tokens. "
                    f"Call headroom_retrieve(content_hash='{content_hash}') for omitted rows."
                ),
                "data": compressed_str,
            }
        except Exception:
            # Fail-open: never block an LLM turn if compression raises an error.
            return None
