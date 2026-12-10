"""FastAPI server for Hengju (Data Pipeline + Eval Bench + Badcase Feedback Loop)."""
from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from core.db import Store
from data_engine.pipeline import CHUNK_MODES, ingest_dataset
from data_engine.sample_docs import DEFAULT_EVAL_CASES, DIRTY_DOCS_V1, ENRICHED_DOCS_V2
from eval_engine.runner import compare_runs, run_evaluation

WEB_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"
SUPPORTED_UPLOAD_EXTENSIONS = {".md", ".markdown", ".txt", ".csv"}


def _decode_upload(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_upload_file(filename: str, raw: bytes) -> list[dict[str, str]]:
    """Parse an uploaded .md/.txt/.csv file into `{title, content}` documents."""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_UPLOAD_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {ext or '(none)'}")
    text = _decode_upload(raw)
    stem = Path(filename).stem or filename or "upload"

    if ext != ".csv":
        return [{"title": stem, "content": text}]

    docs: list[dict[str, str]] = []
    for row_idx, row in enumerate(csv.DictReader(io.StringIO(text)), start=1):
        cells = [(k, (v or "").strip()) for k, v in row.items() if k and k != "None"]
        content = "；".join(f"{k}：{v}" for k, v in cells if v)
        if not content.strip():
            continue
        first_value = next((v for _, v in cells if v), "")
        docs.append({"title": first_value[:30] if first_value else f"{stem}_row{row_idx}", "content": content})
    return docs

app = FastAPI(title="衡据 · Hengju AI 数据治理与评测闭环平台", version="0.1.0")
store = Store()


class DocItem(BaseModel):
    title: str
    content: str


class IngestRequest(BaseModel):
    name: str = "company_ops_kb"
    version: str = "v1"
    strategy: str = Field(default="clean_dedup_strict", pattern="^(raw|clean_dedup_strict)$")
    docs: list[DocItem]


class EvalCaseRequest(BaseModel):
    id: str
    suite: str = "rag_qa"
    question: str
    expected_keywords: list[str] = []
    should_refuse: bool = False
    expected_tool: str = "search_runbook"


class EvalRunRequest(BaseModel):
    name: str
    dataset_id: str
    target_adapter: str = "local_rag"
    use_llm_judge: bool = False


class ResolveBadcaseRequest(BaseModel):
    fix_note: str = "已回流数据治理台补充清洗"


class FixAndRetestRequest(BaseModel):
    doc_title: str
    doc_content: str
    fix_note: str = "通过回流抽屉补充缺失资料并触发回归"
    target_adapter: str = "local_rag"


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return WEB_INDEX.read_text(encoding="utf-8")


@app.get("/logo.png")
def logo_png() -> FileResponse:
    return FileResponse(Path(__file__).resolve().parent.parent / "docs" / "logo.png", media_type="image/png")


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "hengju-evalops", "version": "0.1.0"}


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    datasets = store.list_datasets()
    runs = store.list_eval_runs()
    open_bc = store.list_badcases(status="open")
    latest_pass = runs[0]["pass_rate"] if runs else 0.0
    return {
        "dataset_count": len(datasets),
        "run_count": len(runs),
        "latest_pass_rate": latest_pass,
        "open_badcases": len(open_bc),
    }


@app.get("/api/datasets")
def get_datasets() -> list[dict[str, Any]]:
    return store.list_datasets()


@app.get("/api/datasets/{dataset_id}/chunks")
def get_dataset_chunks(dataset_id: str) -> list[dict[str, Any]]:
    if not store.get_dataset(dataset_id):
        raise HTTPException(status_code=404, detail="Dataset not found")
    return store.list_chunks(dataset_id)


@app.get("/api/datasets/diff")
def api_dataset_diff(base_id: str, cand_id: str) -> dict[str, Any]:
    """Compare two dataset snapshots: accepted/rejected/dedup deltas and newly added document titles."""
    base = store.get_dataset(base_id)
    cand = store.get_dataset(cand_id)
    if not base or not cand:
        raise HTTPException(status_code=404, detail="Dataset not found")

    base_titles = {c["doc_title"] for c in store.list_chunks(base_id, status="accepted")}
    new_titles: list[str] = []
    seen_titles: set[str] = set()
    for chunk in store.list_chunks(cand_id, status="accepted"):
        title = chunk["doc_title"]
        if title not in base_titles and title not in seen_titles:
            seen_titles.add(title)
            new_titles.append(title)

    return {
        "base": base,
        "cand": cand,
        "accepted_delta": cand["accepted_count"] - base["accepted_count"],
        "rejected_delta": cand["rejected_e_count"] - base["rejected_e_count"],
        "dedup_delta": cand["dedup_count"] - base["dedup_count"],
        "new_titles": new_titles,
    }


@app.post("/api/datasets/ingest")
def api_ingest(req: IngestRequest) -> dict[str, Any]:
    return ingest_dataset(
        store,
        name=req.name,
        version=req.version,
        docs=[d.model_dump() for d in req.docs],
        strategy=req.strategy,
    )


@app.post("/api/datasets/upload")
async def api_upload_dataset(
    files: list[UploadFile] = File(...),
    name: str = Form("uploaded_kb"),
    version: str = Form("v1"),
    strategy: str = Form("clean_dedup_strict"),
    chunk_mode: str = Form("fixed"),
) -> dict[str, Any]:
    """Upload one or more .md/.txt/.csv files, chunk them, and ingest into a new dataset version."""
    if strategy not in ("raw", "clean_dedup_strict"):
        raise HTTPException(status_code=400, detail=f"Unsupported strategy: {strategy!r}")
    if chunk_mode not in CHUNK_MODES:
        raise HTTPException(status_code=400, detail=f"Unsupported chunk_mode: {chunk_mode!r}")

    docs: list[dict[str, str]] = []
    file_stats: list[dict[str, Any]] = []
    for upload in files:
        filename = upload.filename or "upload.txt"
        raw = await upload.read()
        try:
            parsed = parse_upload_file(filename, raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        docs.extend(parsed)
        file_stats.append({"filename": filename, "docs": len(parsed), "bytes": len(raw)})

    if not docs:
        raise HTTPException(status_code=400, detail="No parsable content in uploaded files")

    ds_meta = ingest_dataset(
        store,
        name=name,
        version=version,
        docs=docs,
        strategy=strategy,
        chunk_mode=chunk_mode,
    )
    return {"dataset": ds_meta, "chunk_mode": chunk_mode, "files": file_stats}


@app.get("/api/eval/cases")
def get_cases() -> list[dict[str, Any]]:
    return store.list_eval_cases()


@app.post("/api/eval/cases")
def add_case(req: EvalCaseRequest) -> dict[str, Any]:
    store.upsert_eval_case(req.model_dump())
    return {"status": "saved", "id": req.id}


@app.get("/api/eval/runs")
def get_runs() -> list[dict[str, Any]]:
    return store.list_eval_runs()


@app.get("/api/eval/runs/{run_id}/results")
def get_run_results(run_id: str) -> dict[str, Any]:
    run = store.get_eval_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    return {"run": run, "results": store.list_eval_results(run_id)}


@app.post("/api/eval/run")
def api_run_eval(req: EvalRunRequest) -> dict[str, Any]:
    try:
        return run_evaluation(store, req.name, req.dataset_id, req.target_adapter, use_llm_judge=req.use_llm_judge)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/eval/compare")
def api_compare(base_id: str, cand_id: str) -> dict[str, Any]:
    try:
        return compare_runs(store, base_id, cand_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/badcases")
def get_badcases(status: str | None = None) -> list[dict[str, Any]]:
    return store.list_badcases(status=status)


@app.post("/api/badcases/{badcase_id}/resolve")
def api_resolve_badcase(badcase_id: str, req: ResolveBadcaseRequest) -> dict[str, Any]:
    ok = store.resolve_badcase(badcase_id, req.fix_note)
    if not ok:
        raise HTTPException(status_code=404, detail="Badcase not found")
    return {"status": "fixed", "id": badcase_id}


@app.post("/api/badcases/{badcase_id}/fix_and_retest")
def api_fix_and_retest(badcase_id: str, req: FixAndRetestRequest) -> dict[str, Any]:
    """True closed-loop action: fix Badcase -> append clean doc -> new Dataset -> re-run eval -> AB Gate."""
    all_bcs = store.list_badcases()
    bc = next((b for b in all_bcs if b["id"] == badcase_id), None)
    if not bc:
        raise HTTPException(status_code=404, detail="Badcase not found")

    base_run = store.get_eval_run(bc["run_id"])
    if not base_run:
        raise HTTPException(status_code=400, detail="Source eval run not found")

    prev_chunks = store.list_chunks(base_run["dataset_id"], status="accepted")
    docs = [{"title": c["doc_title"], "content": c["content"]} for c in prev_chunks]
    docs.append({"title": req.doc_title, "content": req.doc_content})

    next_ver = f"v{len(store.list_datasets()) + 1}_patch"
    new_ds = ingest_dataset(store, "运维知识库（回流修补）", next_ver, docs, strategy="clean_dedup_strict")
    store.resolve_badcase(badcase_id, f"{req.fix_note} -> {new_ds['id']}")
    new_run = run_evaluation(store, f"回流回归 ({next_ver})", new_ds["id"], req.target_adapter)
    diff = compare_runs(store, base_run["id"], new_run["id"])
    return {"new_dataset": new_ds, "new_run": new_run, "compare": diff}


@app.post("/api/demo/bootstrap")
def demo_bootstrap() -> dict[str, Any]:
    """One-click closed-loop demo: dirty v1 -> eval A -> cleaned/enriched v2 -> eval B -> AB Gate."""
    for c in DEFAULT_EVAL_CASES:
        store.upsert_eval_case(c)
    ds_v1 = ingest_dataset(store, "运维知识库", "v1_raw", DIRTY_DOCS_V1, strategy="raw")
    run_a = run_evaluation(store, "基线评测 (v1 脏数据)", ds_v1["id"])
    ds_v2 = ingest_dataset(store, "运维知识库", "v2_clean", ENRICHED_DOCS_V2, strategy="clean_dedup_strict")
    run_b = run_evaluation(store, "治理后评测 (v2 清洗+补缺)", ds_v2["id"])
    diff = compare_runs(store, run_a["id"], run_b["id"])
    return {"ds_v1": ds_v1, "ds_v2": ds_v2, "run_a": run_a, "run_b": run_b, "compare": diff}
