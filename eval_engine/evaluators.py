"""Three-layer evaluators: Rule+Citation exact match, Trajectory check, and pluggable LLM-as-a-Judge."""
from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

REFUSAL_MARKERS = ("未覆盖", "未找到", "无法确定", "没有相关资料", "资料不足", "拒答")


def verify_citations_exact(citations: list[str], accepted_texts: list[str]) -> bool:
    """Hard constraint: every citation must appear verbatim in accepted dataset chunks."""
    if not citations:
        return True
    corpus = "\n".join(accepted_texts)
    return all(c.strip() and c.strip() in corpus for c in citations)


def llm_judge_score(
    question: str,
    answer: str,
    expected_keywords: list[str],
    should_refuse: bool,
    timeout: float = 20.0,
) -> dict[str, Any] | None:
    """
    Optional Layer-3 LLM-as-a-Judge via DeepSeek/OpenAI compatible chat completions API.
    Returns None when no API key is configured so offline runs remain 100% deterministic.
    """
    api_key = os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None

    base_url = (
        os.getenv("LLM_JUDGE_BASE_URL")
        or ("https://api.deepseek.com/v1" if os.getenv("DEEPSEEK_API_KEY") else "https://api.openai.com/v1")
    ).rstrip("/")
    model = os.getenv("LLM_JUDGE_MODEL") or ("deepseek-chat" if os.getenv("DEEPSEEK_API_KEY") else "gpt-4o-mini")

    prompt = (
        "你是严格的 AI 评测裁判。请根据问题、期望标准与实际回答，返回纯 JSON：\n"
        '{"score": 0到100整数, "reason": "一句话中文评价"}\n'
        f"问题：{question}\n"
        f"是否应拒答：{'是' if should_refuse else '否'}\n"
        f"期望关键事实：{expected_keywords}\n"
        f"实际回答：{answer}"
    )

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model,
                    "temperature": 0.0,
                    "messages": [
                        {"role": "system", "content": "只输出合法 JSON，不要输出 Markdown 代码块。"},
                        {"role": "user", "content": prompt},
                    ],
                },
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip()
            m = re.search(r"\{.*\}", content, re.S)
            parsed = json.loads(m.group(0) if m else content)
            score = float(max(0, min(100, parsed.get("score", 0))))
            usage = data.get("usage") or {}
            return {
                "score": round(score, 1),
                "reason": str(parsed.get("reason", "")),
                "judge_tokens": int(usage.get("total_tokens", 0)),
            }
    except Exception:
        return None


def evaluate_single(
    case: dict[str, Any],
    output: dict[str, Any],
    accepted_texts: list[str],
    use_llm_judge: bool = False,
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
            rule_ok = ratio >= 0.6 and (bool(citations) or not accepted_texts)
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

    # Layer 3: Pluggable LLM-as-a-Judge with deterministic fallback
    heuristic_score = (55.0 if rule_ok else 0.0) + (25.0 if citation_ok else 0.0) + (20.0 if trajectory_ok else 0.0)
    judge_score = heuristic_score
    judge_tokens = 0
    if use_llm_judge:
        judged = llm_judge_score(case["question"], answer, expected_keywords, should_refuse)
        if judged is not None:
            judge_score = judged["score"]
            judge_tokens = judged["judge_tokens"]

    overall_passed = rule_ok and citation_ok and trajectory_ok
    return {
        "rule_passed": rule_ok,
        "citation_verified": citation_ok,
        "trajectory_passed": trajectory_ok,
        "judge_score": round(judge_score, 1),
        "judge_tokens": judge_tokens,
        "overall_passed": overall_passed,
        "failure_reason": "" if overall_passed else (failure_reason or "EVAL_FAILED"),
    }
