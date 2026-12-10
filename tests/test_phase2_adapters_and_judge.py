"""Phase 2 tests: Yanju/OpsCopilot HTTP adapters, LLM-as-a-Judge mock, near-duplicate Jaccard, and fix_and_retest API."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from adapters.targets import OpsCopilotHTTPAdapter, YanjuHTTPAdapter
from api import server as api_server
from core.db import Store
from data_engine.pipeline import ingest_dataset
from eval_engine.evaluators import evaluate_single


class TestPhase2Capabilities(unittest.TestCase):
    def test_near_duplicate_jaccard_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "dedup.db")
            docs = [
                {
                    "title": "文档A",
                    "content": "当 order-service 发版引入慢 SQL 导致 5xx 飙升时，应优先执行 rollback_release 回滚至上一稳定版本。",
                },
                {
                    "title": "文档A近似改写",
                    "content": "当 order-service 发版引入慢 SQL 导致 5xx 飙升时，应优先执行 rollback_release 回滚到上一稳定版本！",
                },
            ]
            ds = ingest_dataset(store, "kb", "v1", docs, strategy="clean_dedup_strict")
            self.assertEqual(ds["accepted_count"], 1)
            self.assertEqual(ds["dedup_count"], 1)

    @patch("adapters.targets.httpx.Client")
    def test_yanju_http_adapter(self, mock_client_cls: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "answer": "应执行 rollback_release 回滚。",
            "citations": [{"quote": "应优先执行 rollback_release 回滚"}],
            "usage": {"total_tokens": 210},
        }
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_resp

        adapter = YanjuHTTPAdapter(base_url="http://127.0.0.1:8011", api_token="test-tok")
        res = adapter.invoke("慢SQL怎么处理？")
        self.assertIn("rollback_release", res["answer"])
        self.assertEqual(res["citations"], ["应优先执行 rollback_release 回滚"])
        self.assertEqual(res["tokens"], 210)

    @patch("adapters.targets.httpx.Client")
    def test_opscopilot_http_adapter(self, mock_client_cls: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "root_cause": "慢SQL发版",
            "recommended_action": "rollback_release",
            "tool_trace": ["check_metrics", "search_runbook", "propose_rollback"],
            "total_tokens": 300,
        }
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_resp

        adapter = OpsCopilotHTTPAdapter(base_url="http://127.0.0.1:8012")
        res = adapter.invoke("order-service 5xx 飙升")
        self.assertIn("rollback_release", res["answer"])
        self.assertEqual(len(res["tool_trace"]), 3)

    def test_target_evidence_texts_can_ground_citations(self) -> None:
        case = {
            "question": "order-service 慢 SQL 怎么处理？",
            "expected_keywords": ["rollback_release"],
            "should_refuse": False,
            "expected_tool": "search_runbook",
        }
        out = {
            "answer": "执行 rollback_release 回滚。",
            "citations": ["应优先执行 rollback_release 回滚"],
            "tool_trace": ["search_runbook"],
            "evidence_texts": ["当 order-service 发版慢 SQL 时应优先执行 rollback_release 回滚。"],
        }
        ev = evaluate_single(case, out, ["另一份与本次回答无关的数据集原文"])
        self.assertTrue(ev["citation_verified"])
        self.assertTrue(ev["overall_passed"])

    @patch("eval_engine.evaluators.httpx.Client")
    def test_llm_judge_with_mocked_deepseek(self, mock_client_cls: MagicMock) -> None:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": '{"score": 96, "reason": "准确命中核心处置动作且引用完整"}'}}],
            "usage": {"total_tokens": 145},
        }
        mock_client = mock_client_cls.return_value.__enter__.return_value
        mock_client.post.return_value = mock_resp

        case = {
            "question": "慢SQL怎么处理？",
            "expected_keywords": ["rollback_release"],
            "should_refuse": False,
            "expected_tool": "search_runbook",
        }
        out = {
            "answer": "执行 rollback_release 回滚。",
            "citations": ["执行 rollback_release 回滚。"],
            "tool_trace": ["search_runbook"],
        }
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-mock-key"}):
            ev = evaluate_single(case, out, ["执行 rollback_release 回滚。"], use_llm_judge=True)
        self.assertTrue(ev["overall_passed"])
        self.assertEqual(ev["judge_score"], 96.0)
        self.assertEqual(ev["judge_tokens"], 145)

    def test_fix_and_retest_api_closed_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_store = api_server.store
            api_server.store = Store(Path(tmp) / "api_loop.db")
            try:
                client = TestClient(api_server.app)
                boot = client.post("/api/demo/bootstrap").json()
                self.assertEqual(boot["compare"]["gate_decision"], "GATE_PASS")

                open_bcs = client.get("/api/badcases?status=open").json()
                self.assertGreaterEqual(len(open_bcs), 1)
                bc_id = open_bcs[0]["id"]

                res = client.post(
                    f"/api/badcases/{bc_id}/fix_and_retest",
                    json={
                        "doc_title": "网关突发流量限流手册",
                        "doc_content": "当 gateway-api 遭遇突发流量洪峰 QPS 超过 2000 时，执行 adjust_rate_limit 限流保护下游服务。",
                    },
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertIn("new_dataset", body)
                self.assertIn("new_run", body)
                self.assertEqual(body["compare"]["gate_decision"], "GATE_PASS")
            finally:
                api_server.store = old_store


if __name__ == "__main__":
    unittest.main()
