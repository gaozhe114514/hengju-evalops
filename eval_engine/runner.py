"""Eval runner, AB version comparison, release gate, and automatic Badcase feedback loop."""
from __future__ import annotations

import time
import uuid
from typing import Any

from adapters.targets import get_adapter
from core.db import Store, utc_now
from eval_engine.evaluators import evaluate_single

DIM_KEYS = (
    "trajectory",
    "step_efficiency",
    "retrieval_precision",
    "faithfulness",
    "security_rbac",
    "reliability",
    "cost_latency",
)


def run_evaluation(
    store: Store,
    name: str,
    dataset_id: str,
    target_adapter: str = "local_rag",
    use_llm_judge: bool = False,
    suites: tuple[str, ...] = (),
) -> dict[str, Any]:
    ds = store.get_dataset(dataset_id)
    if not ds:
        raise ValueError(f"Dataset not found: {dataset_id}")

    accepted_chunks = store.list_chunks(dataset_id, status="accepted")
    accepted_texts = [c["content"] for c in accepted_chunks]
    cases = store.list_eval_cases()
    if suites:
        cases = [c for c in cases if c.get("suite") in suites]
    if not cases:
        raise ValueError("No eval cases found. Please add eval cases first.")

    adapter = get_adapter(target_adapter)
    run_id = f"run_{uuid.uuid4().hex[:8]}"

    results: list[dict[str, Any]] = []
    passed_cnt = 0
    hallucination_cnt = 0
    refusal_total = 0
    refusal_correct = 0
    total_latency = 0.0
    total_tokens = 0

    for case in cases:
        t0 = time.perf_counter()
        out = adapter.invoke(case["question"], accepted_chunks)
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        total_latency += latency_ms
        total_tokens += int(out.get("tokens", 120))

        ev = evaluate_single(case, out, accepted_texts, use_llm_judge=use_llm_judge, latency_ms=latency_ms)
        total_tokens += int(ev.get("judge_tokens", 0))
        if ev["overall_passed"]:
            passed_cnt += 1
        if ev["failure_reason"] == "HALLUCINATION":
            hallucination_cnt += 1
        if case["should_refuse"]:
            refusal_total += 1
            if ev["rule_passed"]:
                refusal_correct += 1

        res_row = {
            "id": f"res_{uuid.uuid4().hex[:8]}",
            "case_id": case["id"],
            "answer": out.get("answer", ""),
            "citations": out.get("citations", []),
            "tool_trace": out.get("tool_trace", []),
            "latency_ms": latency_ms,
            "spans": out.get("spans", []),
            **ev,
        }
        results.append(res_row)

        if not ev["overall_passed"]:
            store.add_badcase(
                {
                    "id": f"bc_{uuid.uuid4().hex[:8]}",
                    "run_id": run_id,
                    "case_id": case["id"],
                    "question": case["question"],
                    "failure_reason": ev["failure_reason"],
                    "detail": f"实际回答：{out.get('answer', '')[:140]} | 期望关键词：{case.get('expected_keywords', [])}",
                    "status": "open",
                    "fix_note": "",
                    "created_at": utc_now(),
                }
            )

    total = len(cases)
    dim_scores = {
        k: round(sum(r.get("dimensions", {}).get(k, 0.0) for r in results) / total, 1)
        for k in DIM_KEYS
    }
    run_meta = {
        "id": run_id,
        "name": name,
        "dataset_id": dataset_id,
        "target_adapter": target_adapter,
        "total_cases": total,
        "passed_cases": passed_cnt,
        "pass_rate": round(passed_cnt / total, 4),
        "hallucination_rate": round(hallucination_cnt / total, 4),
        "refusal_accuracy": round(refusal_correct / refusal_total, 4) if refusal_total else 1.0,
        "avg_latency_ms": round(total_latency / total, 2),
        "total_tokens": total_tokens,
        "dim_scores": dim_scores,
        "created_at": utc_now(),
    }
    store.save_eval_run(run_meta, results)
    return run_meta


def compare_runs(store: Store, base_run_id: str, cand_run_id: str) -> dict[str, Any]:
    base_run = store.get_eval_run(base_run_id)
    cand_run = store.get_eval_run(cand_run_id)
    if not base_run or not cand_run:
        raise ValueError("Both base_run_id and cand_run_id must exist.")

    base_map = {r["case_id"]: r for r in store.list_eval_results(base_run_id)}
    cand_map = {r["case_id"]: r for r in store.list_eval_results(cand_run_id)}

    regressions = []
    fixed = []
    for cid, c_res in cand_map.items():
        b_res = base_map.get(cid)
        if not b_res:
            continue
        if b_res["overall_passed"] and not c_res["overall_passed"]:
            regressions.append({"case_id": cid, "reason": c_res["failure_reason"]})
        elif not b_res["overall_passed"] and c_res["overall_passed"]:
            fixed.append({"case_id": cid, "prev_reason": b_res["failure_reason"]})

    pass_delta = round(cand_run["pass_rate"] - base_run["pass_rate"], 4)
    hallu_delta = round(cand_run["hallucination_rate"] - base_run["hallucination_rate"], 4)
    gate_pass = (
        pass_delta >= 0
        and cand_run["hallucination_rate"] <= 0.05
        and len(regressions) == 0
    )

    dim_deltas = {
        k: round(
            float(cand_run.get("dim_scores", {}).get(k, 0.0))
            - float(base_run.get("dim_scores", {}).get(k, 0.0)),
            1,
        )
        for k in DIM_KEYS
    }

    case_diffs = []
    for cid in sorted(set(base_map) & set(cand_map)):
        b_res = base_map[cid]
        c_res = cand_map[cid]
        if b_res["overall_passed"] and not c_res["overall_passed"]:
            status = "regression"
        elif not b_res["overall_passed"] and c_res["overall_passed"]:
            status = "fixed"
        elif c_res["overall_passed"]:
            status = "same_pass"
        else:
            status = "same_fail"
        case_diffs.append(
            {
                "case_id": cid,
                "status": status,
                "base_score": b_res["judge_score"],
                "cand_score": c_res["judge_score"],
                "base_answer": b_res["answer"],
                "cand_answer": c_res["answer"],
                "base_reason": b_res["failure_reason"],
                "cand_reason": c_res["failure_reason"],
            }
        )

    return {
        "base_run": base_run,
        "cand_run": cand_run,
        "pass_rate_delta": pass_delta,
        "hallucination_delta": hallu_delta,
        "dim_deltas": dim_deltas,
        "case_diffs": case_diffs,
        "fixed_cases": fixed,
        "regressions": regressions,
        "gate_decision": "GATE_PASS" if gate_pass else "GATE_BLOCK",
        "gate_reason": (
            "无退化用例且幻觉率达标，允许升级上线"
            if gate_pass
            else f"门禁拦截：退化 {len(regressions)} 条，候选幻觉率 {cand_run['hallucination_rate']:.1%}"
        ),
    }
