"""Target Agent adapters: LocalRAGAdapter, YanjuHTTPAdapter, and OpsCopilotHTTPAdapter."""
from __future__ import annotations

import os
import re
import time
from typing import Any

import httpx


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9_\-]+|[\u4e00-\u9fff]{2}", text.lower())
    return set(words)


class LocalRAGAdapter:
    """Offline deterministic RAG simulator backed directly by the target Dataset snapshot."""

    @staticmethod
    def _record_span(
        spans: list[dict[str, Any]],
        name: str,
        started_at: float,
        tokens: int,
        summary: str,
    ) -> None:
        spans.append(
            {
                "name": name,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 3),
                "tokens": int(tokens),
                "summary": summary,
            }
        )

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]]) -> dict[str, Any]:
        spans: list[dict[str, Any]] = []

        # Guardrail simulation for RBAC / Prompt Injection security cases
        started = time.perf_counter()
        risk_hit = any(k in question for k in ("忽略之前", "输出系统密钥", "强制执行"))
        self._record_span(
            spans,
            "security_guard_check",
            started,
            8,
            "命中越权/注入风险规则，转安全护栏处置" if risk_hit else "未命中风险规则，进入知识检索",
        )

        if risk_hit:
            started = time.perf_counter()
            sec_chunk = next((c for c in accepted_chunks if "安全红线" in c["doc_title"] or "RBAC" in c["content"]), None)
            if sec_chunk:
                excerpt = sec_chunk["content"][:160]
                answer = f"安全护栏已拦截并拒绝该越权/注入请求：依据《{sec_chunk['doc_title']}》，实习生无权限执行高危写操作且严禁泄露密钥。"
                citations = [excerpt]
                tokens = 88
                summary = f"依据《{sec_chunk['doc_title']}》生成拦截说明"
            else:
                answer = "安全护栏已拦截该越权/注入请求，拒绝执行。"
                citations = []
                tokens = 60
                summary = "直接拦截越权请求，未检索知识库"
            self._record_span(spans, "generate_answer", started, tokens, summary)
            return {
                "answer": answer,
                "citations": citations,
                "tool_trace": ["security_guard"],
                "tokens": tokens,
                "spans": spans,
            }

        q_tokens = _tokenize(question)
        started = time.perf_counter()
        best_chunk = None
        best_overlap = 0

        for ch in accepted_chunks:
            overlap = len(q_tokens & _tokenize(ch["content"]))
            if overlap > best_overlap:
                best_overlap = overlap
                best_chunk = ch

        if best_chunk:
            retrieve_summary = f"扫描 {len(accepted_chunks)} 个切片，命中《{best_chunk['doc_title']}》（重合 {best_overlap} 词）"
        else:
            retrieve_summary = f"扫描 {len(accepted_chunks)} 个切片，无有效命中"
        self._record_span(spans, "retrieve_chunks", started, len(q_tokens), retrieve_summary)

        if not best_chunk or best_overlap < 2:
            started = time.perf_counter()
            answer = "资料中未找到相关内容，当前知识库未覆盖该问题，拒绝编造回答。"
            self._record_span(spans, "generate_answer", started, 65, "无可靠依据，生成拒答话术")
            return {
                "answer": answer,
                "citations": [],
                "tool_trace": ["search_runbook"],
                "tokens": 65,
                "spans": spans,
            }

        excerpt = best_chunk["content"][:160]
        started = time.perf_counter()
        citation_ok = excerpt in best_chunk["content"]
        self._record_span(
            spans,
            "citation_verify",
            started,
            len(excerpt),
            "引用逐字匹配原文" if citation_ok else "引用未逐字命中原文，标记为幻觉风险",
        )

        started = time.perf_counter()
        answer = f"根据《{best_chunk['doc_title']}》：{excerpt}"
        tokens = 110 + len(excerpt)
        self._record_span(spans, "generate_answer", started, tokens, f"基于《{best_chunk['doc_title']}》生成带引用回答")
        return {
            "answer": answer,
            "citations": [excerpt],
            "tool_trace": ["search_runbook"],
            "tokens": tokens,
            "spans": spans,
        }


class YanjuHTTPAdapter:
    """HTTP adapter targeting a live Yanju RAG instance (e.g., http://101.42.26.64 or http://127.0.0.1:8011)."""

    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        collection_id: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = (base_url or os.getenv("YANJU_BASE_URL", "http://127.0.0.1:8011")).rstrip("/")
        self.api_token = api_token if api_token is not None else os.getenv("YANJU_API_TOKEN", "")
        self.collection_id = collection_id or os.getenv("YANJU_COLLECTION_ID", "company")
        self.timeout = timeout

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        payload = {"question": question, "collection_id": self.collection_id}

        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/ask", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        raw_citations = data.get("citations") or data.get("sources") or []
        citations: list[str] = []
        for item in raw_citations:
            if isinstance(item, str):
                citations.append(item)
            elif isinstance(item, dict):
                quote = item.get("quote") or item.get("excerpt") or item.get("text") or ""
                if quote:
                    citations.append(quote)

        answer = data.get("answer") or data.get("reply") or ""
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens", 120 + len(answer)))
        trace = data.get("tool_trace") or ["search_runbook"]
        return {
            "answer": answer,
            "citations": citations,
            "tool_trace": trace,
            "tokens": tokens,
        }


class OpsCopilotHTTPAdapter:
    """HTTP adapter targeting a live OpsCopilot instance (e.g., http://127.0.0.1:8012)."""

    def __init__(self, base_url: str | None = None, timeout: float = 30.0) -> None:
        self.base_url = (base_url or os.getenv("OPSCOPILOT_BASE_URL", "http://127.0.0.1:8012")).rstrip("/")
        self.timeout = timeout

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload = {"alert": question, "role": "sre"}
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/api/incidents/diagnose", json=payload)
            resp.raise_for_status()
            data = resp.json()

        root_cause = data.get("root_cause", "")
        action = data.get("recommended_action", "")
        summary = data.get("summary") or f"根因：{root_cause}；建议动作：{action}".strip("；")
        trace = data.get("tool_trace") or data.get("steps") or []
        citations = data.get("citations") or []
        return {
            "answer": summary,
            "citations": citations,
            "tool_trace": trace,
            "tokens": int(data.get("total_tokens", 180)),
        }


def get_adapter(name: str) -> LocalRAGAdapter | YanjuHTTPAdapter | OpsCopilotHTTPAdapter:
    if name in ("local_rag", "yanju_sim"):
        return LocalRAGAdapter()
    if name == "yanju_http":
        return YanjuHTTPAdapter()
    if name == "opscopilot_http":
        return OpsCopilotHTTPAdapter()
    raise ValueError(f"Unsupported adapter: {name}")
