"""Backward-compatible facade over the hybrid knowledge retriever.

The original module implemented BM25 over six runbooks. Retrieval now lives in
``agent.retrieval.service`` (BM25 + dense ONNX embeddings + RRF + cross-encoder
rerank over runbooks, postmortems and error-code references). This shim keeps the
``runbook_rag.retrieve(query, service_id, top_k)`` call signature working.
"""

from typing import Any, Dict, List, Optional

from agent.retrieval.service import default_mode, get_knowledge_retriever


class RunbookRAG:
    def retrieve(self, query: str, service_id: Optional[str] = None, top_k: int = 3, mode: Optional[str] = None) -> List[Dict[str, Any]]:
        q = f"{service_id}: {query}" if service_id else query
        return get_knowledge_retriever().search(q, mode=mode or default_mode(), top_k=top_k)["hits"]


runbook_rag = RunbookRAG()
