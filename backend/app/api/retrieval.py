"""Knowledge retrieval API: hybrid search playground, index status and evaluation results."""

import json
import os
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agent.retrieval.corpus import REPO_ROOT
from agent.retrieval.service import MODE_LABELS, default_mode, get_knowledge_retriever, infer_fault_from_hits, retriever_state

router = APIRouter(prefix="/retrieval", tags=["Knowledge Retrieval"])

RESULTS_PATH = os.path.join(REPO_ROOT, "benchmarks", "results", "retrieval_benchmark.json")


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000, description="Log line, metric description or symptom")
    mode: Optional[Literal["bm25", "dense", "hybrid", "hybrid_rerank"]] = None
    top_k: int = Field(default=5, ge=1, le=20)


@router.get("/status")
def retrieval_status() -> Dict[str, Any]:
    retriever = get_knowledge_retriever()  # waits for an in-progress warm-up
    state = retriever_state()
    return {"status": "success", "data": {**state, **retriever.status(), "default_mode": default_mode(), "mode_labels": MODE_LABELS}}


@router.post("/search")
def retrieval_search(req: SearchRequest) -> Dict[str, Any]:
    # Sync handler: FastAPI runs it in the threadpool, so ONNX inference never blocks the event loop.
    retriever = get_knowledge_retriever()
    res = retriever.search(req.query, mode=req.mode or default_mode(), top_k=req.top_k)
    res["diagnosis"] = infer_fault_from_hits(res["hits"], k=req.top_k)
    return {"status": "success", "data": res}


@router.get("/chunks/{chunk_id:path}")
def get_chunk(chunk_id: str) -> Dict[str, Any]:
    chunk = get_knowledge_retriever().corpus.chunk(chunk_id)
    if not chunk:
        raise HTTPException(status_code=404, detail=f"Chunk {chunk_id} not found")
    return {"status": "success", "data": chunk.to_dict()}


@router.get("/evaluation")
def retrieval_evaluation() -> Dict[str, Any]:
    if not os.path.exists(RESULTS_PATH):
        raise HTTPException(status_code=404, detail="No retrieval benchmark results yet. Run: python -m benchmarks.benchmark_retrieval")
    with open(RESULTS_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    # Per-query rows are large; the dashboard only needs the aggregates plus failures.
    for mode, block in data.get("retrieval", {}).items():
        rows = block.pop("per_query", [])
        block["misses"] = [r for r in rows if r.get("mrr@10", 0) == 0]
    data["mode_labels"] = MODE_LABELS
    return {"status": "success", "data": data}
