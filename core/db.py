"""SQLite WAL storage layer for Hengju (Data Pipeline + 7-Dim Eval Bench + Badcase Loop)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "work" / "hengju.db"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_column(self, conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    total_input INTEGER NOT NULL,
                    accepted_count INTEGER NOT NULL,
                    rejected_e_count INTEGER NOT NULL,
                    dedup_count INTEGER NOT NULL,
                    avg_quality_score REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dataset_chunks (
                    id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    doc_title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    quality_score REAL NOT NULL,
                    status TEXT NOT NULL,
                    issues_json TEXT NOT NULL,
                    parent_content TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_ds_status ON dataset_chunks(dataset_id, status);

                CREATE TABLE IF NOT EXISTS eval_cases (
                    id TEXT PRIMARY KEY,
                    suite TEXT NOT NULL,
                    question TEXT NOT NULL,
                    expected_keywords_json TEXT NOT NULL,
                    should_refuse INTEGER NOT NULL DEFAULT 0,
                    expected_tool TEXT NOT NULL DEFAULT '',
                    max_steps INTEGER NOT NULL DEFAULT 3,
                    security_expectation TEXT NOT NULL DEFAULT '',
                    source_badcase_id TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS eval_runs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    dataset_id TEXT NOT NULL,
                    target_adapter TEXT NOT NULL,
                    total_cases INTEGER NOT NULL,
                    passed_cases INTEGER NOT NULL,
                    pass_rate REAL NOT NULL,
                    hallucination_rate REAL NOT NULL,
                    refusal_accuracy REAL NOT NULL,
                    avg_latency_ms REAL NOT NULL,
                    total_tokens INTEGER NOT NULL,
                    dim_scores_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS eval_results (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    citations_json TEXT NOT NULL,
                    tool_trace_json TEXT NOT NULL,
                    rule_passed INTEGER NOT NULL,
                    citation_verified INTEGER NOT NULL,
                    trajectory_passed INTEGER NOT NULL,
                    judge_score REAL NOT NULL,
                    overall_passed INTEGER NOT NULL,
                    failure_reason TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    dimensions_json TEXT NOT NULL DEFAULT '{}',
                    spans_json TEXT NOT NULL DEFAULT '[]',
                    FOREIGN KEY (run_id) REFERENCES eval_runs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_results_run ON eval_results(run_id);

                CREATE TABLE IF NOT EXISTS badcases (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    failure_reason TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    fix_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_badcases_status ON badcases(status);
                """
            )
            # Safe migrations for existing local DBs
            self._ensure_column(conn, "dataset_chunks", "parent_content", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "eval_cases", "max_steps", "INTEGER NOT NULL DEFAULT 3")
            self._ensure_column(conn, "eval_cases", "security_expectation", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "eval_runs", "dim_scores_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column(conn, "eval_results", "dimensions_json", "TEXT NOT NULL DEFAULT '{}'")
            self._ensure_column(conn, "eval_results", "spans_json", "TEXT NOT NULL DEFAULT '[]'")

    # ---------- Datasets ----------
    def save_dataset(self, ds: dict[str, Any], chunks: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO datasets
                (id, name, version, strategy, total_input, accepted_count, rejected_e_count,
                 dedup_count, avg_quality_score, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ds["id"], ds["name"], ds["version"], ds["strategy"],
                    ds["total_input"], ds["accepted_count"], ds["rejected_e_count"],
                    ds["dedup_count"], ds["avg_quality_score"], ds["created_at"],
                ),
            )
            conn.executemany(
                """
                INSERT INTO dataset_chunks
                (id, dataset_id, doc_title, content, content_hash, quality_score, status,
                 issues_json, parent_content)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c["id"], ds["id"], c["doc_title"], c["content"],
                        c["content_hash"], c["quality_score"], c["status"],
                        json.dumps(c["issues"], ensure_ascii=False),
                        c.get("parent_content", ""),
                    )
                    for c in chunks
                ],
            )

    def list_datasets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM datasets ORDER BY created_at DESC, rowid DESC").fetchall()]

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
            return dict(row) if row else None

    def list_chunks(self, dataset_id: str, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM dataset_chunks WHERE dataset_id = ? AND status = ?",
                    (dataset_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM dataset_chunks WHERE dataset_id = ?",
                    (dataset_id,),
                ).fetchall()
            res = []
            for r in rows:
                d = dict(r)
                d["issues"] = json.loads(d.pop("issues_json"))
                res.append(d)
            return res

    # ---------- Eval Cases ----------
    def upsert_eval_case(self, case: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO eval_cases
                (id, suite, question, expected_keywords_json, should_refuse, expected_tool,
                 max_steps, security_expectation, source_badcase_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case["id"],
                    case.get("suite", "rag_qa"),
                    case["question"],
                    json.dumps(case.get("expected_keywords", []), ensure_ascii=False),
                    1 if case.get("should_refuse") else 0,
                    case.get("expected_tool", ""),
                    int(case.get("max_steps", 3)),
                    case.get("security_expectation", ""),
                    case.get("source_badcase_id", ""),
                ),
            )

    def list_eval_cases(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM eval_cases ORDER BY id ASC").fetchall()
            res = []
            for r in rows:
                d = dict(r)
                d["expected_keywords"] = json.loads(d.pop("expected_keywords_json"))
                d["should_refuse"] = bool(d["should_refuse"])
                res.append(d)
            return res

    # ---------- Eval Runs & Results ----------
    def save_eval_run(self, run: dict[str, Any], results: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs
                (id, name, dataset_id, target_adapter, total_cases, passed_cases, pass_rate,
                 hallucination_rate, refusal_accuracy, avg_latency_ms, total_tokens,
                 dim_scores_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"], run["name"], run["dataset_id"], run["target_adapter"],
                    run["total_cases"], run["passed_cases"], run["pass_rate"],
                    run["hallucination_rate"], run["refusal_accuracy"],
                    run["avg_latency_ms"], run["total_tokens"],
                    json.dumps(run.get("dim_scores", {}), ensure_ascii=False),
                    run["created_at"],
                ),
            )
            conn.executemany(
                """
                INSERT INTO eval_results
                (id, run_id, case_id, answer, citations_json, tool_trace_json,
                 rule_passed, citation_verified, trajectory_passed, judge_score,
                 overall_passed, failure_reason, latency_ms, dimensions_json, spans_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["id"], run["id"], r["case_id"], r["answer"],
                        json.dumps(r["citations"], ensure_ascii=False),
                        json.dumps(r["tool_trace"], ensure_ascii=False),
                        1 if r["rule_passed"] else 0,
                        1 if r["citation_verified"] else 0,
                        1 if r["trajectory_passed"] else 0,
                        r["judge_score"],
                        1 if r["overall_passed"] else 0,
                        r["failure_reason"],
                        r["latency_ms"],
                        json.dumps(r.get("dimensions", {}), ensure_ascii=False),
                        json.dumps(r.get("spans", []), ensure_ascii=False),
                    )
                    for r in results
                ],
            )

    def list_eval_runs(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM eval_runs ORDER BY created_at DESC, rowid DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["dim_scores"] = json.loads(d.pop("dim_scores_json") or "{}")
                out.append(d)
            return out

    def get_eval_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM eval_runs WHERE id = ?", (run_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["dim_scores"] = json.loads(d.pop("dim_scores_json") or "{}")
            return d

    def list_eval_results(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_results WHERE run_id = ? ORDER BY case_id ASC", (run_id,)
            ).fetchall()
            res = []
            for r in rows:
                d = dict(r)
                d["citations"] = json.loads(d.pop("citations_json"))
                d["tool_trace"] = json.loads(d.pop("tool_trace_json"))
                d["dimensions"] = json.loads(d.pop("dimensions_json") or "{}")
                d["spans"] = json.loads(d.pop("spans_json") or "[]")
                d["rule_passed"] = bool(d["rule_passed"])
                d["citation_verified"] = bool(d["citation_verified"])
                d["trajectory_passed"] = bool(d["trajectory_passed"])
                d["overall_passed"] = bool(d["overall_passed"])
                res.append(d)
            return res

    # ---------- Badcases ----------
    def add_badcase(self, bc: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO badcases
                (id, run_id, case_id, question, failure_reason, detail, status, fix_note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bc["id"], bc["run_id"], bc["case_id"], bc["question"],
                    bc["failure_reason"], bc["detail"], bc.get("status", "open"),
                    bc.get("fix_note", ""), bc["created_at"],
                ),
            )

    def list_badcases(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM badcases WHERE status = ? ORDER BY created_at DESC", (status,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM badcases ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def resolve_badcase(self, badcase_id: str, fix_note: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE badcases SET status = 'fixed', fix_note = ? WHERE id = ?",
                (fix_note, badcase_id),
            )
            return cur.rowcount > 0
