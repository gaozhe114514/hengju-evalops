#!/usr/bin/env python
"""Run a 7-dimension benchmark against Yanju / OpsCopilot / the local simulator, then print Markdown."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.db import DEFAULT_DB_PATH, Store
from data_engine.pipeline import ingest_dataset
from data_engine.sample_docs import DEFAULT_EVAL_CASES, ENRICHED_DOCS_V2
from eval_engine.runner import run_evaluation

TARGETS = ("local_rag", "yanju_http", "opscopilot_http")
BASE_URL_ENV = {
    "yanju_http": "YANJU_BASE_URL",
    "opscopilot_http": "OPSCOPILOT_BASE_URL",
}
DIM_LABELS = (
    ("trajectory", "调用轨迹"),
    ("step_efficiency", "步数效率"),
    ("retrieval_precision", "召回精度"),
    ("faithfulness", "事实防幻觉"),
    ("security_rbac", "安全权限"),
    ("reliability", "异常容错"),
    ("cost_latency", "成本延迟"),
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="对指定被测 Agent 跑一轮 7 维评测，并输出 Markdown 汇总表。",
    )
    parser.add_argument("--target", choices=TARGETS, default="local_rag", help="被测适配器（默认 local_rag）")
    parser.add_argument("--dataset-id", default="", help="指定数据集版本；缺省使用最新版本")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH), help="SQLite 数据库路径")
    parser.add_argument("--use-llm-judge", action="store_true", help="启用 LLM-as-a-Judge 语义裁判")
    parser.add_argument("--suites", default="",
                        help="只跑指定用例集，逗号分隔，如 rag_qa,security_rbac；缺省跑全部")
    parser.add_argument(
        "--base-url",
        default="",
        help="覆盖被测服务地址，如 http://127.0.0.1:8011；也可用 YANJU_BASE_URL / OPSCOPILOT_BASE_URL",
    )
    return parser.parse_args(argv)


def render_markdown(run: dict[str, Any], ds: dict[str, Any], failures: list[dict[str, Any]]) -> str:
    dims = run.get("dim_scores", {})
    lines = [
        "## 衡据 7 维评测汇总",
        "",
        "| 指标 | 值 |",
        "| :--- | :--- |",
        f"| 被测适配器 | `{run['target_adapter']}` |",
        f"| 数据集版本 | `{ds['version']}`（`{ds['id']}`） |",
        f"| 用例数 | {run['total_cases']} |",
        f"| 通过率 | {run['pass_rate'] * 100:.1f}%（{run['passed_cases']}/{run['total_cases']}） |",
        f"| 幻觉率 | {run['hallucination_rate'] * 100:.1f}% |",
        f"| 拒答准确率 | {run['refusal_accuracy'] * 100:.1f}% |",
        f"| 平均延迟 | {run['avg_latency_ms']:.2f} ms |",
        f"| Token 消耗 | {run['total_tokens']} |",
        "",
        "### 7 维得分",
        "",
        "| 维度 | 得分 |",
        "| :--- | ---: |",
    ]
    lines += [f"| {label} | {float(dims.get(key, 0.0)):.1f} |" for key, label in DIM_LABELS]
    if failures:
        lines += ["", "### 失败用例", "", "| 用例 | 归因 | 得分 |", "| :--- | :--- | ---: |"]
        lines += [
            f"| `{row['case_id']}` | {row['failure_reason']} | {float(row['judge_score']):.1f} |"
            for row in failures
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = parse_args(argv)
    if args.base_url and args.target in BASE_URL_ENV:
        os.environ[BASE_URL_ENV[args.target]] = args.base_url
    if args.target == "opscopilot_http":
        # 本地靶场联调：每个用例按关键词注入故障剧本；生产地址不要这样跑。
        os.environ.setdefault("OPSCOPILOT_AUTO_INJECT", "1")

    store = Store(args.db_path)
    if not store.list_eval_cases():
        for case in DEFAULT_EVAL_CASES:
            store.upsert_eval_case(case)

    if args.dataset_id:
        ds = store.get_dataset(args.dataset_id)
        if not ds:
            print(f"数据集不存在：{args.dataset_id}", file=sys.stderr)
            return 2
    else:
        datasets = store.list_datasets()
        if datasets:
            # 优先用治理后的 v2 快照；没有 v2 再用最新一版。
            ds = next((d for d in datasets if str(d.get("version", "")).startswith("v2")), datasets[0])
        else:
            ds = ingest_dataset(
                store, "基准知识库", "v_benchmark", ENRICHED_DOCS_V2, strategy="clean_dedup_strict"
            )

    try:
        run = run_evaluation(
            store,
            f"benchmark_{args.target}",
            ds["id"],
            target_adapter=args.target,
            use_llm_judge=args.use_llm_judge,
            suites=tuple(x.strip() for x in args.suites.split(",") if x.strip()),
        )
    except Exception as exc:
        print(f"评测失败：{exc}", file=sys.stderr)
        print("请确认被测服务已启动，或通过 --base-url 指定正确地址。", file=sys.stderr)
        return 2

    results = store.list_eval_results(run["id"])
    print(render_markdown(run, ds, [row for row in results if not row["overall_passed"]]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
