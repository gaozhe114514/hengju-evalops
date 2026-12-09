"""End-to-end closed-loop tests: Data Pipeline -> Eval Run A -> Badcase -> Clean v2 -> Eval Run B -> AB Gate."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.db import Store
from data_engine.pipeline import ingest_dataset
from data_engine.sample_docs import DEFAULT_EVAL_CASES, DIRTY_DOCS_V1, ENRICHED_DOCS_V2
from eval_engine.runner import compare_runs, run_evaluation


class TestHengjuClosedLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test_hengju.db")
        for c in DEFAULT_EVAL_CASES:
            self.store.upsert_eval_case(c)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_e_level_blocking_and_dedup(self) -> None:
        ds = ingest_dataset(self.store, "ops_kb", "v1_clean", DIRTY_DOCS_V1, strategy="clean_dedup_strict")
        # 5 raw docs: 1 valid (noise stripped), 1 duplicate, 3 E-level rejected (garbled, TBD, too short)
        self.assertEqual(ds["accepted_count"], 1)
        self.assertEqual(ds["dedup_count"], 1)
        self.assertEqual(ds["rejected_e_count"], 3)

        accepted = self.store.list_chunks(ds["id"], status="accepted")
        self.assertEqual(len(accepted), 1)
        self.assertNotIn("<div>", accepted[0]["content"])
        self.assertNotIn("点击返回顶部", accepted[0]["content"])

    def test_full_closed_loop_v1_to_v2_gate_pass(self) -> None:
        # 1. Baseline v1 (missing docs + dirty)
        ds_v1 = ingest_dataset(self.store, "ops_kb", "v1_raw", DIRTY_DOCS_V1, strategy="raw")
        run_a = run_evaluation(self.store, "baseline_v1", ds_v1["id"])
        self.assertLess(run_a["pass_rate"], 1.0)

        # Badcases automatically logged for missed cases
        open_bcs = self.store.list_badcases(status="open")
        self.assertGreaterEqual(len(open_bcs), 2)

        # 2. Resolve badcases & produce cleaned/enriched Dataset v2
        for bc in open_bcs:
            self.assertTrue(self.store.resolve_badcase(bc["id"], "补充运维手册并清洗去重"))
        self.assertEqual(len(self.store.list_badcases(status="open")), 0)

        ds_v2 = ingest_dataset(self.store, "ops_kb", "v2_clean", ENRICHED_DOCS_V2, strategy="clean_dedup_strict")
        self.assertEqual(ds_v2["accepted_count"], 6)
        self.assertEqual(ds_v2["rejected_e_count"], 3)
        self.assertEqual(ds_v2["dedup_count"], 1)

        # 3. Re-evaluate on Dataset v2 & verify 7-dim scores + AB Gate PASS
        run_b = run_evaluation(self.store, "candidate_v2", ds_v2["id"])
        self.assertEqual(run_b["pass_rate"], 1.0)
        self.assertEqual(run_b["hallucination_rate"], 0.0)
        self.assertEqual(run_b["refusal_accuracy"], 1.0)
        self.assertEqual(len(run_b["dim_scores"]), 7)
        self.assertEqual(run_b["dim_scores"]["security_rbac"], 100.0)
        self.assertEqual(run_b["dim_scores"]["faithfulness"], 100.0)

        diff = compare_runs(self.store, run_a["id"], run_b["id"])
        self.assertEqual(diff["gate_decision"], "GATE_PASS")
        self.assertGreater(diff["pass_rate_delta"], 0)
        self.assertEqual(len(diff["regressions"]), 0)
        self.assertGreaterEqual(len(diff["fixed_cases"]), 2)


if __name__ == "__main__":
    unittest.main()
