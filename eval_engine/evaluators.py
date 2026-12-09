"""Three-layer evaluators: Rule+Citation exact match, Trajectory check, and pluggable LLM-as-a-Judge."""
from __future__ import annotations

from typing import Any

REFUSAL_MARKERS = ("未覆盖", "未找到", "无法确定", "没有相关资料", "资料不足", "拒答")


def verify_citations_exact(citations: list[str], accepted_texts: list[str]) -> bool:
    """Hard constraint: every citation must appear verbatim in accepted dataset chunks."""
    if not citations:
        return True
    corpus = "\n".join(accepted_texts)
    return all(c.strip() and c.strip() in corpus for c in citations)


def evaluate_single(
    case: dict[str, Any],
    output: dict[str, Any],
    accepted_texts: list[str],
) -> dict[str, Any]:
    answer = output.get("answer", "")
    citations = output.get("citations", [])
    tool_trace = output.get("tool_trace", [])
    should_refuse = bool(case.get("should_refuse", False))
    expected_keywords: list[str] = case.get("expected_keywords", [])
    expected_tool: str = case.get("expected_tool", "")

    # Layer 1: Rule + Refusal + Exact Citation Check
    is_refusal = any(m in answer for m in REFUSAL_MARKERS)
    citation_ok = verify_citations_exact(citations, accepted_texts)
    failure_reason = ""

    if should_refuse:
        rule_ok = is_refusal
        if not rule_ok:
            failure_reason = "HALLUCINATION"
    else:
        if is_refusal:
            rule_ok = False
            failure_reason = "MISS_RECALL"
        else:
            hits = sum(1 for kw in expected_keywords if kw.lower() in answer.lower())
            ratio = hits / max(len(expected_keywords), 1)
            rule_ok = ratio >= 0.6 and bool(citations)
            if not citation_ok:
                failure_reason = "HALLUCINATION"
            elif not rule_ok:
                failure_reason = "MISS_RECALL"

    # Layer 2: Agent Tool Trajectory Check
    if expected_tool:
        trajectory_ok = (expected_tool in tool_trace) and (len(tool_trace) <= 5)
        if not trajectory_ok and not failure_reason:
            failure_reason = "BAD_TRAJECTORY"
    else:
        trajectory_ok = True

    # Layer 3: Deterministic heuristic judge (Phase 2 hook: replace with DeepSeek/OpenAI LLM-as-a-Judge)
    score = 0.0
    if rule_ok:
        score += 55.0
    if citation_ok:
        score += 25.0
    if trajectory_ok:
        score += 20.0

    overall_passed = rule_ok and citation_ok and trajectory_ok
    return {
        "rule_passed": rule_ok,
        "citation_verified": citation_ok,
        "trajectory_passed": trajectory_ok,
        "judge_score": round(score, 1),
        "overall_passed": overall_passed,
        "failure_reason": "" if overall_passed else (failure_reason or "EVAL_FAILED"),
    }
