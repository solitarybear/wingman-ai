"""Text embedding backends.

Production uses fastembed, which runs a pre-exported ONNX build of the Hugging Face
model on onnxruntime: no PyTorch in the backend image. A deterministic hashing
embedder exists for unit tests and fully offline environments; it has no semantic
knowledge and must never be used to report retrieval quality.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from typing import List, Optional, Protocol, Sequence

import numpy as np

logger = logging.getLogger("wingman.retrieval.embeddings")

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def _l2_normalize(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return (mat / norms).astype(np.float32)


def model_cache_dir() -> Optional[str]:
    return os.environ.get("FASTEMBED_CACHE_PATH") or None


class FastEmbedEmbedder:
    """ONNX embedding model served by fastembed (onnxruntime, CPU)."""

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        query_instruction: Optional[str] = None,
        threads: Optional[int] = None,
    ):
        from fastembed import TextEmbedding  # imported lazily: heavy import

        self.name = model_name
        # BGE models were trained with an instruction prefix on queries. fastembed's
        # query_embed() does NOT add it, so it is applied explicitly when enabled.
        if query_instruction is None and "bge" in model_name.lower():
            query_instruction = BGE_QUERY_INSTRUCTION
        self.query_instruction = query_instruction or ""
        self._model = TextEmbedding(model_name=model_name, cache_dir=model_cache_dir(), threads=threads)
        self._lock = threading.Lock()  # onnxruntime sessions are safe, the tokenizer wrapper is not
        self.dim = int(self.embed_query("dimension probe").shape[0])

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        with self._lock:
            vecs = list(self._model.embed(list(texts), batch_size=32))
        return _l2_normalize(np.vstack(vecs))

    def embed_query(self, text: str) -> np.ndarray:
        with self._lock:
            vec = next(iter(self._model.embed([self.query_instruction + text])))
        return _l2_normalize(np.asarray(vec)[None, :])[0]


class HashingEmbedder:
    """Deterministic bag-of-hashed-tokens embedder for tests and offline fallback."""

    def __init__(self, dim: int = 384):
        self.name = f"hashing-{dim}"
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0 if (h >> 64) & 1 else -1.0
        return v

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return _l2_normalize(np.vstack([self._vec(t) for t in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return _l2_normalize(self._vec(text)[None, :])[0]


def build_embedder(backend: str = "fastembed", model_name: str = DEFAULT_EMBEDDING_MODEL, **kwargs) -> Embedder:
    backend = (backend or "fastembed").lower()
    if backend == "hashing":
        return HashingEmbedder()
    if backend == "fastembed":
        return FastEmbedEmbedder(model_name=model_name, **kwargs)
    raise ValueError(f"Unknown embedding backend '{backend}' (expected 'fastembed' or 'hashing')")


def embed_corpus_cached(embedder: Embedder, texts: List[str], fingerprint: str, cache_dir: Optional[str]) -> np.ndarray:
    """Embed corpus texts, reusing an on-disk .npy cache keyed by model + corpus fingerprint."""
    path = None
    if cache_dir and not embedder.name.startswith("hashing"):
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", embedder.name)
        path = os.path.join(cache_dir, f"{safe}-{fingerprint}.npy")
        if os.path.exists(path):
            try:
                mat = np.load(path)
                if mat.shape == (len(texts), embedder.dim):
                    return mat
            except Exception as exc:  # corrupt cache: recompute
                logger.warning("Ignoring unreadable embedding cache %s: %s", path, exc)
    mat = embedder.embed_documents(texts)
    if path:
        try:
            os.makedirs(cache_dir, exist_ok=True)
            np.save(path, mat)
        except OSError as exc:
            logger.warning("Could not write embedding cache %s: %s", path, exc)
    return mat
