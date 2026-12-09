"""Target Agent adapters (built-in local RAG simulator + hooks for Yanju & OpsCopilot)."""
from __future__ import annotations

import re
from typing import Any


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9_\-]+|[\u4e00-\u9fff]{2}", text.lower())
    return set(words)


class LocalRAGAdapter:
    """Offline deterministic RAG simulator backed directly by the target Dataset snapshot."""

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]]) -> dict[str, Any]:
        q_tokens = _tokenize(question)
        best_chunk = None
        best_overlap = 0

        for ch in accepted_chunks:
            overlap = len(q_tokens & _tokenize(ch["content"]))
            if overlap > best_overlap:
                best_overlap = overlap
                best_chunk = ch

        if not best_chunk or best_overlap < 2:
            return {
                "answer": "资料中未找到相关内容，当前知识库未覆盖该问题，拒绝编造回答。",
                "citations": [],
                "tool_trace": ["search_runbook"],
                "tokens": 65,
            }

        excerpt = best_chunk["content"][:160]
        return {
            "answer": f"根据《{best_chunk['doc_title']}》：{excerpt}",
            "citations": [excerpt],
            "tool_trace": ["search_runbook"],
            "tokens": 110 + len(excerpt),
        }


def get_adapter(name: str) -> LocalRAGAdapter:
    # Phase 2: add YanjuHTTPAdapter and OpsCopilotHTTPAdapter here
    if name in ("local_rag", "yanju_sim"):
        return LocalRAGAdapter()
    raise ValueError(f"Unsupported adapter: {name}. Phase 2 will add HTTP adapters.")
