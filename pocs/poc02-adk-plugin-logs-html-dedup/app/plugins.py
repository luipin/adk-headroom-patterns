"""Mode 1A + 1B ADK Plugins: Unstructured compression + Prefix-Safe Dedup & CacheAligner."""

from __future__ import annotations

import os
from typing import Any, Optional

os.environ.setdefault("HEADROOM_OFFLINE", "1")
os.environ.setdefault("HEADROOM_BEACON", "off")

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from headroom import CacheAligner
from headroom.cache.compression_store import CompressionStore
from headroom.tokenizers import get_tokenizer
from headroom.transforms.cross_turn_dedup import DedupBlock, dedup_blocks
from headroom.transforms.html_extractor import HTMLExtractor
from headroom.transforms.log_compressor import LogCompressor


class UnstructuredCompressorPlugin(BasePlugin):
    """Mode 1A hook compressing raw CI/server logs (Rust) and bloated HTML pages."""

    def __init__(self, store: CompressionStore) -> None:
        super().__init__(name="unstructured_compressor_plugin")
        self.store = store
        self._log_compressor = LogCompressor()
        self._html_extractor = HTMLExtractor()
        self.stats: list[dict[str, Any]] = []

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        if not isinstance(result, dict):
            return None

        try:
            # 1. Plain-text CI / application logs -> Rust LogCompressor
            if "raw_log" in result and isinstance(result["raw_log"], str):
                raw = result["raw_log"]
                comp = self._log_compressor.compress(raw)
                h = self.store.store(original=raw, compressed=comp.compressed, tool_name=tool.name)
                self.stats.append(
                    {
                        "tool": tool.name,
                        "transform": "LogCompressor (Rust)",
                        "chars_before": len(raw),
                        "chars_after": len(comp.compressed),
                        "hash": h,
                    }
                )
                return {
                    **{k: v for k, v in result.items() if k != "raw_log"},
                    "_headroom_transform": "LogCompressor",
                    "_ccr_hash": h,
                    "log": comp.compressed,
                }

            # 2. Bloated portal/web HTML -> HTMLExtractor (trafilatura)
            if "raw_html" in result and isinstance(result["raw_html"], str):
                raw = result["raw_html"]
                ext = self._html_extractor.extract(raw)
                h = self.store.store(original=raw, compressed=ext.extracted, tool_name=tool.name)
                self.stats.append(
                    {
                        "tool": tool.name,
                        "transform": "HTMLExtractor",
                        "chars_before": len(raw),
                        "chars_after": len(ext.extracted),
                        "hash": h,
                    }
                )
                return {
                    **{k: v for k, v in result.items() if k != "raw_html"},
                    "_headroom_transform": "HTMLExtractor",
                    "_ccr_hash": h,
                    "content": ext.extracted,
                }
        except Exception:
            return None  # Fail-open guarantee

        return None


class PrefixSafeDedupPlugin(BasePlugin):
    """Mode 1B hook: detector-only CacheAligner + prefix-monotonic CrossTurnDedup.

    Updates ONLY the newest turn so Turns 0..k stay byte-identical for KV caching.
    """

    def __init__(self, model: str = "gemini-2.5-flash") -> None:
        super().__init__(name="prefix_safe_dedup_plugin")
        self._aligner = CacheAligner()
        self._tokenizer = get_tokenizer(model)
        self.cache_warnings: list[str] = []
        self.dedup_events: list[dict[str, Any]] = []

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> Optional[LlmResponse]:
        # 1. Detector-only audit on system instruction (NEVER mutates system prompt!)
        if llm_request.config and llm_request.config.system_instruction:
            sys_text = str(llm_request.config.system_instruction)
            res = self._aligner.apply([{"role": "system", "content": sys_text}], self._tokenizer)
            for w in getattr(res, "warnings", []) or []:
                if w not in self.cache_warnings:
                    self.cache_warnings.append(w)

        # 2. Prefix-monotonic deduplication across text parts
        if llm_request.contents and len(llm_request.contents) >= 2:
            text_entries: list[tuple[int, int, str]] = []
            for c_idx, content in enumerate(llm_request.contents):
                for p_idx, part in enumerate(content.parts or []):
                    if part.text and len(part.text) >= 120:
                        text_entries.append((c_idx, p_idx, part.text))

            if len(text_entries) >= 2:
                blocks = [DedupBlock(text=txt, turn=idx) for idx, (_, _, txt) in enumerate(text_entries)]
                deduped, _ = dedup_blocks(blocks)
                # Write back ONLY the newest block to guarantee prefix-monotonicity!
                last_c, last_p, orig_last = text_entries[-1]
                new_last = deduped[-1].text
                if len(new_last) < len(orig_last):
                    llm_request.contents[last_c].parts[last_p].text = new_last
                    self.dedup_events.append(
                        {
                            "turn_index": last_c,
                            "chars_before": len(orig_last),
                            "chars_after": len(new_last),
                        }
                    )
        return None
