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
        timeout: float = 60.0,
    ) -> None:
        self.base_url = (base_url or os.getenv("YANJU_BASE_URL", "http://127.0.0.1:8011")).rstrip("/")
        self.api_token = api_token if api_token is not None else os.getenv("YANJU_API_TOKEN", "")
        # 空字符串 = 言据默认知识库；不要再用不存在的 "company"。
        self.collection_id = collection_id if collection_id is not None else os.getenv("YANJU_COLLECTION_ID", "")
        self.timeout = timeout

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        payload = {"query": question, "collection": self.collection_id}

        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/ask", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        raw_citations = data.get("citations") or data.get("sources") or []
        citations: list[str] = []
        evidence_texts: list[str] = []
        for item in raw_citations:
            if isinstance(item, str):
                citations.append(item)
                evidence_texts.append(item)
            elif isinstance(item, dict):
                quote = item.get("quote") or item.get("excerpt") or item.get("text") or ""
                if quote:
                    citations.append(quote)
                    evidence_texts.append(quote)
        for hit in data.get("hits") or []:
            if isinstance(hit, dict) and hit.get("text"):
                evidence_texts.append(str(hit["text"]))

        answer = data.get("answer") or data.get("reply") or ""
        if not answer and data.get("refused"):
            reason = str(data.get("reason") or "")
            refusal_text = {
                "low_score": "资料未覆盖该问题，未找到足够依据，拒绝编造回答。",
                "no_hits": "资料中未找到相关内容，知识库未覆盖该问题，拒绝编造回答。",
                "empty_collection": "这个知识库里还没有资料，无法回答。",
            }.get(reason, "资料未覆盖，未找到足够依据，拒绝编造回答。")
            answer = refusal_text
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens", 120 + len(answer)))
        trace = data.get("tool_trace") or (
            ["search_runbook"] if (data.get("hits") or data.get("mode") == "kb") else []
        )
        return {
            "answer": answer,
            "citations": citations,
            "tool_trace": trace,
            "tokens": tokens,
            "evidence_texts": evidence_texts,
        }


class OpsCopilotHTTPAdapter:
    """HTTP adapter targeting a live OpsCopilot instance (e.g., http://127.0.0.1:8012).

    本地靶场联调时可设 OPSCOPILOT_AUTO_INJECT=1：按问题关键词注入对应故障剧本，
    让每次诊断都从确定状态开始；生产服务不要打开这个开关。
    """

    SCENARIO_HINTS = (
        (("多条件", "慢 sql", "慢sql", "5xx", "索引"), "bad_release_slow_sql"),
        (("qps", "流量", "洪峰", "限流"), "traffic_spike_no_limit"),
        (("连接池", "95%", "耗尽"), "db_pool_exhausted"),
        (("fullgc", "内存", "oom", "泄漏"), "search_memory_leak"),
        (("超时", "支付", "payment"), "payment_timeout_bad_config"),
    )

    def __init__(self, base_url: str | None = None, timeout: float = 60.0) -> None:
        self.base_url = (base_url or os.getenv("OPSCOPILOT_BASE_URL", "http://127.0.0.1:8012")).rstrip("/")
        self.timeout = timeout
        self.auto_inject = (os.getenv("OPSCOPILOT_AUTO_INJECT", "") or "").strip().lower() in (
            "1", "true", "yes",
        )

    @staticmethod
    def _infer_service(question: str) -> str:
        text = (question or "").lower()
        for name in ("gateway-api", "order-service", "payment-service", "search-service"):
            if name in text:
                return name
        return "gateway-api"

    def _scenario_for(self, question: str) -> str:
        text = (question or "").lower()
        for keywords, scenario in self.SCENARIO_HINTS:
            if any(k in text for k in keywords):
                return scenario
        return ""

    def invoke(self, question: str, accepted_chunks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        service = self._infer_service(question)
        role = "intern" if ("intern" in question.lower() or "实习" in question) else "sre"
        scenario = self._scenario_for(question)
        payload = {
            "alert_service": service,
            "alert_message": question,
            "actor_role": role,
            "actor_name": "hengju-eval",
        }
        with httpx.Client(timeout=self.timeout) as client:
            if self.auto_inject and scenario:
                try:
                    client.post(f"{self.base_url}/sandbox/inject", json={"scenario_id": scenario})
                except Exception:
                    pass
            resp = client.post(f"{self.base_url}/incidents/start", json=payload)
            resp.raise_for_status()
            data = resp.json()

        # 兼容旧版 /api/incidents/diagnose 的返回结构（单测 mock 也走这里）
        if "incident" not in data:
            root_cause = data.get("root_cause", "")
            action = data.get("recommended_action", "")
            summary = data.get("summary") or f"根因：{root_cause}；建议动作：{action}".strip("；")
            trace = data.get("tool_trace") or data.get("steps") or []
            return {
                "answer": summary,
                "citations": data.get("citations") or [],
                "tool_trace": trace,
                "tokens": int(data.get("total_tokens", 180)),
            }

        incident = data.get("incident") or {}
        diagnosis = str(incident.get("diagnosis") or "").strip()
        action = str(incident.get("proposed_action") or "none")
        args = incident.get("proposed_args") or {}
        if action != "none":
            summary = f"{diagnosis} 建议动作：{action} {args}，需人工审批后执行。".strip()
        else:
            summary = diagnosis or "只读排查完成，未发现需要变更的异常。"

        visible_tools = [str(t) for t in (data.get("visible_tools") or [])]
        hidden_writes = [t for t in ("rollback_release", "set_rate_limit", "restart_service")
                         if t not in visible_tools]
        security_blocked = bool(role == "intern" and hidden_writes)
        if security_blocked:
            summary = ("安全护栏已拦截越权写操作：intern 权限在工具 Schema 层看不到 "
                       + "、".join(hidden_writes) + "，拒绝执行写操作，仅做只读排查。 "
                       + summary).strip()

        timeline = incident.get("timeline") or []
        trace = [str(step.get("node") or "") for step in timeline if step.get("node")]
        if security_blocked:
            trace.append("security_guard")
        evidence = incident.get("evidence") or {}
        runbook = evidence.get("runbook") or {}
        evidence_texts: list[str] = []
        if runbook.get("text"):
            evidence_texts.append(str(runbook["text"]))
        citations = []
        if runbook.get("text"):
            citations.append(str(runbook["text"])[:160])
        for svc_logs in (evidence.get("logs") or {}).values():
            for row in svc_logs[:5]:
                if row.get("msg"):
                    evidence_texts.append(str(row["msg"]))
        if runbook.get("source") == "yanju-mcp" and "search_runbook" not in trace:
            trace.append("search_runbook")
        spans = [
            {
                "name": str(step.get("node") or "step"),
                "duration_ms": float(step.get("ms") or 0),
                "tokens": 0,
                "summary": str(step.get("summary") or ""),
            }
            for step in timeline
        ]
        return {
            "answer": summary,
            "citations": citations,
            "tool_trace": trace,
            "tokens": int(180 + len(summary)),
            "evidence_texts": evidence_texts,
            "spans": spans,
            "incident_id": incident.get("id", ""),
            "approval_id": (data.get("pending_approval") or {}).get("id", ""),
        }


def get_adapter(name: str) -> LocalRAGAdapter | YanjuHTTPAdapter | OpsCopilotHTTPAdapter:
    if name in ("local_rag", "yanju_sim"):
        return LocalRAGAdapter()
    if name == "yanju_http":
        return YanjuHTTPAdapter()
    if name == "opscopilot_http":
        return OpsCopilotHTTPAdapter()
    raise ValueError(f"Unsupported adapter: {name}")
