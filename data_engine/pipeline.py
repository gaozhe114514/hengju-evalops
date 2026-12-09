"""Data Governance & Quality Pipeline: cleaning, deduplication, E/W validation, dataset versioning."""
from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from core.db import Store, utc_now

NOISE_PATTERNS = [
    re.compile(r"<[^>]+>"),
    re.compile(r"(点击返回顶部|版权所有.*|免责声明：.*|首页\s*>\s*文档\s*>)"),
]
PLACEHOLDER_RE = re.compile(r"\b(TBD|TODO|FIXME)\b|(待补充|测试占位)", re.IGNORECASE)

CHUNK_MODES = ("none", "fixed", "parent_child")
FIXED_CHUNK_SIZE = 200
PARENT_CHUNK_SIZE = 600
CHILD_CHUNK_SIZE = 180


def clean_text(raw: str) -> tuple[str, list[str]]:
    issues: list[str] = []
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    for pat in NOISE_PATTERNS:
        new_text = pat.sub("", text)
        if new_text != text:
            if "W_NOISE_STRIPPED" not in issues:
                issues.append("W_NOISE_STRIPPED")
            text = new_text
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text, issues


def normalize_hash(text: str) -> str:
    norm = re.sub(r"\s+", "", text).lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _char_bigrams(text: str) -> set[str]:
    norm = re.sub(r"\s+", "", text).lower()
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def jaccard_similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _split_by_size(text: str, size: int) -> list[str]:
    """
    Split text into pieces of at most `size` chars, preferring newline boundaries.
    If the final cut would leave a fragment shorter than the E-level minimum (15 chars),
    the last two pieces are rebalanced evenly instead of emitting an unusable tail.
    """
    text = text.strip()
    if not text:
        return []
    pieces: list[str] = []
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        if pieces and len(pieces[-1]) + 2 + len(para) <= size:
            pieces[-1] = f"{pieces[-1]}\n\n{para}"
            continue
        while len(para) > size:
            cut = para.rfind("\n", 0, size)
            if cut < size // 2:
                cut = size
            if 0 < len(para) - cut < 15:
                cut = (len(para) + 1) // 2
            piece = para[:cut].strip()
            if piece:
                pieces.append(piece)
            para = para[cut:].strip()
        if para:
            pieces.append(para)
    return pieces


def split_text(text: str, chunk_mode: str = "none") -> list[dict[str, str]]:
    """
    Split a document into chunk dicts with `content` and `parent_content`.
    - none: keep the document as a single chunk (legacy behaviour).
    - fixed: fixed-size chunks of <=200 chars.
    - parent_child: parents of <=600 chars, each split into children of <=180 chars;
      every child keeps its parent text for context expansion.
    """
    if chunk_mode in ("", None, "none"):
        return [{"content": text, "parent_content": ""}]
    if chunk_mode == "fixed":
        return [{"content": p, "parent_content": ""} for p in _split_by_size(text, FIXED_CHUNK_SIZE)]
    if chunk_mode == "parent_child":
        chunks: list[dict[str, str]] = []
        for parent in _split_by_size(text, PARENT_CHUNK_SIZE):
            for child in _split_by_size(parent, CHILD_CHUNK_SIZE):
                chunks.append({"content": child, "parent_content": parent})
        return chunks
    raise ValueError(f"Unsupported chunk_mode: {chunk_mode!r}")


def inspect_chunk(text: str, base_issues: list[str]) -> tuple[str, float, list[str]]:
    """Return (status, quality_score, issues). E-level errors MUST NOT enter accepted pool."""
    issues = list(base_issues)
    score = 100.0

    effective_len = len(re.sub(r"\s+", "", text))
    if effective_len < 15:
        issues.append("E_EMPTY_OR_TOO_SHORT")
        return "rejected_e", 0.0, issues

    garbled_cnt = text.count("\ufffd") + len(re.findall(r"[□◆]{2,}", text))
    if garbled_cnt / max(len(text), 1) > 0.15 or "\ufffd\ufffd" in text:
        issues.append("E_GARBLED_TEXT")
        return "rejected_e", 10.0, issues

    if PLACEHOLDER_RE.search(text):
        issues.append("E_UNTRUSTED_PLACEHOLDER")
        return "rejected_e", 15.0, issues

    if effective_len < 40:
        issues.append("W_SHORT_CONTEXT")
        score -= 15.0
    if "W_NOISE_STRIPPED" in issues:
        score -= 8.0
    if not re.search(r"[。！？.!?：:]", text):
        issues.append("W_NO_PUNCTUATION")
        score -= 10.0

    return "accepted", max(0.0, round(score, 1)), issues


def ingest_dataset(
    store: Store,
    name: str,
    version: str,
    docs: list[dict[str, str]],
    strategy: str = "clean_dedup_strict",
    chunk_mode: str = "none",
) -> dict[str, Any]:
    """
    Ingest documents into a versioned Dataset snapshot.
    - strategy='raw': minimal processing, simulates uncleaned baseline (keeps noise/duplicates/weak chunks).
    - strategy='clean_dedup_strict': full cleaning + SHA256 dedup + E-level error blocking.
    - chunk_mode: 'none' (one chunk per doc) / 'fixed' (200-char chunks) /
      'parent_child' (600-char parents, 180-char children carrying parent_content).
    """
    if chunk_mode not in CHUNK_MODES:
        raise ValueError(f"Unsupported chunk_mode: {chunk_mode!r}")

    ds_id = f"ds_{version}_{uuid.uuid4().hex[:6]}"
    seen_hashes: set[str] = set()
    seen_bigrams: list[set[str]] = []
    chunk_rows: list[dict[str, Any]] = []
    accepted = 0
    rejected_e = 0
    dedup = 0

    units: list[dict[str, str]] = []
    for idx, doc in enumerate(docs):
        title = doc.get("title", f"doc_{idx + 1}")
        for piece in split_text(doc.get("content", ""), chunk_mode):
            units.append(
                {
                    "title": title,
                    "content": piece["content"],
                    "parent_content": piece["parent_content"],
                }
            )

    for doc in units:
        title = doc["title"]
        raw_content = doc["content"]

        if strategy == "raw":
            text = raw_content.strip()
            h = normalize_hash(text)
            issues = ["W_RAW_UNCHECKED"]
            score = 58.0 if len(text) >= 15 else 25.0
            status = "accepted"
            accepted += 1
        else:
            text, base_issues = clean_text(raw_content)
            h = normalize_hash(text)
            bg = _char_bigrams(text)
            is_near_dup = any(jaccard_similarity(bg, prev) >= 0.85 for prev in seen_bigrams)
            if h in seen_hashes:
                status, score, issues = "duplicate", 0.0, base_issues + ["W_DUPLICATE_DROPPED"]
                dedup += 1
            elif is_near_dup:
                status, score, issues = "duplicate", 0.0, base_issues + ["W_NEAR_DUPLICATE_DROPPED"]
                dedup += 1
            else:
                status, score, issues = inspect_chunk(text, base_issues)
                if status == "accepted":
                    seen_hashes.add(h)
                    seen_bigrams.append(bg)
                    accepted += 1
                else:
                    rejected_e += 1

        chunk_rows.append(
            {
                "id": f"chk_{uuid.uuid4().hex[:8]}",
                "doc_title": title,
                "content": text,
                "content_hash": h,
                "quality_score": score,
                "status": status,
                "issues": issues,
                "parent_content": doc["parent_content"],
            }
        )

    accepted_scores = [c["quality_score"] for c in chunk_rows if c["status"] == "accepted"]
    avg_score = round(sum(accepted_scores) / len(accepted_scores), 1) if accepted_scores else 0.0

    ds_meta = {
        "id": ds_id,
        "name": name,
        "version": version,
        "strategy": strategy,
        "total_input": len(units),
        "accepted_count": accepted,
        "rejected_e_count": rejected_e,
        "dedup_count": dedup,
        "avg_quality_score": avg_score,
        "created_at": utc_now(),
    }
    store.save_dataset(ds_meta, chunk_rows)
    return ds_meta
