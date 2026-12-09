"""Phase 3 tests: file upload endpoint + fixed / parent-child chunking strategies."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from api import server as api_server
from core.db import Store
from data_engine.pipeline import ingest_dataset, split_text

SENTENCES = [
    "数据库主从延迟超过三十秒时，值班工程师应先检查复制链路状态，再确认是否存在长时间未提交的大事务。",
    "网关限流阈值调整必须经过变更审批，并同步更新监控告警规则，避免误伤核心交易链路。",
    "缓存雪崩的应急处置包括预热热点数据、启用本地降级缓存以及临时提高回源并发上限。",
    "日志检索系统在磁盘使用率高于百分之八十五时会触发自动清理，清理策略需保留最近七天数据。",
    "容器编排集群升级前要完成节点排水演练，确认副本数满足高可用要求后再逐台重启工作节点。",
    "配置中心发布灰度规则时，先对百分之一的实例生效，观察十五分钟无异常后再全量推送。",
    "消息队列积压超过一万条时应优先扩容消费组，同时检查下游接口的响应时间和错误码分布。",
    "证书到期前三十天必须完成续签，并将新证书同步到所有边缘节点，防止握手失败。",
    "对象存储跨区域复制中断时，先核对源桶策略与目标桶权限，再重建复制任务并校验数据一致性。",
    "应用发布回滚需要保留数据库变更脚本，确保旧版本代码可以兼容新增字段与索引。",
    "值班交接必须记录未闭环告警、临时变更和正在进行的故障处理，避免信息丢失。",
    "压测环境与生产环境严格隔离，压测流量需打标并禁止写入核心业务表。",
    "网络分区恢复后要先核对集群脑裂期间的写入记录，再决定是否需要人工补数。",
    "定时任务连续失败三次会自动暂停，恢复前需确认依赖服务健康并清理历史堆积任务。",
    "数据库备份每周执行一次全量校验，校验失败时立即触发重新备份并通知数据负责人。",
    "容器镜像扫描发现高危漏洞时，必须在二十四小时内完成修复或下线对应服务版本。",
]
DOC_TEXT = "".join(SENTENCES)

MD_EXTRA = (
    "灰度发布期间如果错误率上升超过百分之二，应立即停止放量并将流量切回稳定版本。"
    "发布窗口尽量避开业务高峰，所有变更都需要在变更系统留下可追溯的操作记录。"
)
TXT_EXTRA = (
    "磁盘告警处理流程要求先确认是日志膨胀还是数据写入异常，再选择清理或扩容。"
    "清理日志前必须确认备份已完成，禁止直接删除正在被进程占用的文件。"
)
CSV_QA = [
    (
        "缓存击穿如何处置？",
        "缓存击穿发生时先检查热点键的过期时间设置，启用互斥锁重建缓存，同时评估本地缓存兜底策略是否生效。"
        "若数据库压力仍然过高，可临时对热点接口限流并通知业务方。"
        "恢复后需要补齐缓存预热脚本，并在监控中增加热点键命中率与数据库连接池使用率两条告警。"
        "复盘时记录触发时间、影响范围与处置耗时，沉淀到值班手册的统一案例库中。"
        "对于长期未命中的冷键，应设置随机化的过期时间，避免同一时刻集中失效。",
    ),
    (
        "发布后接口超时怎么办？",
        "发布后接口超时先比对发布前后的慢调用链路，确认是否引入新的外部依赖。"
        "若确认由本次发布导致，立即执行回滚并保留现场日志，然后在预发环境复现问题。"
        "回滚完成后检查数据库变更脚本是否需要同步回退，避免新旧版本字段不兼容。"
        "最后补充对应的自动化冒烟用例，防止同类问题在下一次发布中重复出现。"
        "如果回滚窗口已经错过，应优先降级非核心功能并保留最小可用链路。",
    ),
]


def make_csv_bytes() -> bytes:
    lines = ["问题,答案"]
    for question, answer in CSV_QA:
        lines.append(f"{question},{answer}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class TestPhase3DataPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "phase3.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _client(self) -> TestClient:
        old_store = api_server.store
        api_server.store = Store(Path(self.tmp.name) / "api_phase3.db")
        self.addCleanup(lambda: setattr(api_server, "store", old_store))
        return TestClient(api_server.app)

    # ---------- Chunking strategies ----------

    def test_fixed_chunk_mode_splits_into_200_char_chunks(self) -> None:
        ds = ingest_dataset(
            self.store, "ops_kb", "v_fixed", [{"title": "运维手册", "content": DOC_TEXT}], chunk_mode="fixed"
        )
        chunks = self.store.list_chunks(ds["id"])
        accepted = [c for c in chunks if c["status"] == "accepted"]

        self.assertEqual(ds["total_input"], len(chunks))
        self.assertEqual(len(accepted), len(chunks))
        self.assertGreaterEqual(len(accepted), 3)
        for chunk in accepted:
            self.assertLessEqual(len(chunk["content"]), 200)
            self.assertEqual(chunk["parent_content"], "")
        self.assertEqual("".join(c["content"] for c in accepted), DOC_TEXT)

    def test_parent_child_chunk_mode_keeps_parent_content(self) -> None:
        ds = ingest_dataset(
            self.store, "ops_kb", "v_parent", [{"title": "运维手册", "content": DOC_TEXT}],
            chunk_mode="parent_child",
        )
        chunks = self.store.list_chunks(ds["id"])
        accepted = [c for c in chunks if c["status"] == "accepted"]
        parents = {c["parent_content"] for c in accepted}

        self.assertEqual(len(accepted), len(chunks))
        self.assertGreaterEqual(len(parents), 2)
        self.assertGreater(len(accepted), len(parents))
        for chunk in accepted:
            self.assertLessEqual(len(chunk["content"]), 180)
            self.assertLessEqual(len(chunk["parent_content"]), 600)
            self.assertTrue(chunk["parent_content"])
            self.assertIn(chunk["content"], chunk["parent_content"])
        self.assertEqual("".join(c["content"] for c in accepted), DOC_TEXT)

    def test_split_text_rejects_unknown_chunk_mode(self) -> None:
        with self.assertRaises(ValueError):
            split_text("任意内容", chunk_mode="semantic")
        with self.assertRaises(ValueError):
            ingest_dataset(self.store, "kb", "v_bad", [{"title": "t", "content": "x" * 30}], chunk_mode="semantic")

    # ---------- Upload API ----------

    def test_upload_md_and_txt_files_with_fixed_mode(self) -> None:
        client = self._client()
        md_bytes = (DOC_TEXT + "\n\n" + MD_EXTRA).encode("utf-8")
        txt_bytes = (TXT_EXTRA * 2).encode("utf-8")

        res = client.post(
            "/api/datasets/upload",
            files=[
                ("files", ("runbook.md", md_bytes, "text/markdown")),
                ("files", ("faq.txt", txt_bytes, "text/plain")),
            ],
            data={"name": "上传知识库", "version": "v_upload_fixed", "chunk_mode": "fixed"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["chunk_mode"], "fixed")
        self.assertEqual(len(body["files"]), 2)
        self.assertGreaterEqual(body["dataset"]["total_input"], 4)

        chunks = client.get(f"/api/datasets/{body['dataset']['id']}/chunks").json()
        accepted = [c for c in chunks if c["status"] == "accepted"]
        self.assertGreaterEqual(len(accepted), 4)
        self.assertEqual({c["doc_title"] for c in accepted}, {"runbook", "faq"})
        for chunk in accepted:
            self.assertLessEqual(len(chunk["content"]), 200)
            self.assertEqual(chunk["parent_content"], "")

    def test_upload_csv_with_parent_child_mode(self) -> None:
        client = self._client()
        res = client.post(
            "/api/datasets/upload",
            files=[("files", ("qa_pairs.csv", make_csv_bytes(), "text/csv"))],
            data={"name": "CSV 问答库", "version": "v_upload_parent", "chunk_mode": "parent_child"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["chunk_mode"], "parent_child")
        self.assertEqual(body["files"][0]["docs"], len(CSV_QA))

        chunks = client.get(f"/api/datasets/{body['dataset']['id']}/chunks").json()
        accepted = [c for c in chunks if c["status"] == "accepted"]
        self.assertGreaterEqual(len(accepted), 4)
        self.assertEqual({c["doc_title"] for c in accepted}, {q for q, _ in CSV_QA})
        for chunk in accepted:
            self.assertLessEqual(len(chunk["content"]), 180)
            self.assertTrue(chunk["parent_content"])
            self.assertIn(chunk["content"], chunk["parent_content"])
            self.assertIn("答案：", chunk["parent_content"])

    def test_dataset_diff_reports_deltas_and_new_titles(self) -> None:
        client = self._client()
        base_docs = [
            {"title": "旧手册 A", "content": "数据库主从延迟超过三十秒时，值班工程师应先检查复制链路状态，再确认是否存在长时间未提交的大事务。"},
            {"title": "旧手册 B", "content": "网关限流阈值调整必须经过变更审批，并同步更新监控告警规则，避免误伤核心交易链路。"},
        ]
        cand_docs = base_docs + [
            {"title": "新增手册 C", "content": "证书到期前三十天必须完成续签，并将新证书同步到所有边缘节点，防止握手失败。"},
            {"title": "未完成草稿", "content": "TBD"},
        ]
        base = ingest_dataset(api_server.store, "kb", "v_base", base_docs)
        cand = ingest_dataset(api_server.store, "kb", "v_cand", cand_docs)

        res = client.get("/api/datasets/diff", params={"base_id": base["id"], "cand_id": cand["id"]})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["base"]["id"], base["id"])
        self.assertEqual(body["cand"]["id"], cand["id"])
        self.assertEqual(body["accepted_delta"], cand["accepted_count"] - base["accepted_count"])
        self.assertEqual(body["rejected_delta"], cand["rejected_e_count"] - base["rejected_e_count"])
        self.assertEqual(body["dedup_delta"], cand["dedup_count"] - base["dedup_count"])
        self.assertEqual(body["accepted_delta"], 1)
        self.assertEqual(body["rejected_delta"], 1)
        self.assertEqual(body["new_titles"], ["新增手册 C"])

        missing = client.get("/api/datasets/diff", params={"base_id": "ds_missing", "cand_id": cand["id"]})
        self.assertEqual(missing.status_code, 404)

    def test_upload_rejects_unsupported_file_and_bad_chunk_mode(self) -> None:
        client = self._client()
        res = client.post(
            "/api/datasets/upload",
            files=[("files", ("runbook.pdf", b"%PDF-1.4 fake", "application/pdf"))],
            data={"chunk_mode": "fixed"},
        )
        self.assertEqual(res.status_code, 400)

        res = client.post(
            "/api/datasets/upload",
            files=[("files", ("runbook.md", DOC_TEXT.encode("utf-8"), "text/markdown"))],
            data={"chunk_mode": "semantic"},
        )
        self.assertEqual(res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
