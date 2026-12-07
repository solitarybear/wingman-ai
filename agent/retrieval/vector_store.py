"""Vector storage for dense retrieval.

* ``PgVectorStore``  - PostgreSQL + pgvector. Chunks and their embeddings live in the
  ``kb_chunks`` table (``embedding vector(384)``) with an HNSW cosine index.
* ``InMemoryVectorStore`` - exact cosine search in NumPy. Used with SQLite, in tests,
  and as a fallback when Postgres is unreachable. At 244 chunks exact search is
  sub-millisecond, so this is a deployment convenience, not a quality trade-off.
"""

from __future__ import annotations

import logging
import threading
from typing import Dict, List, Optional, Protocol, Sequence, Tuple

import numpy as np

from agent.retrieval.corpus import Chunk

logger = logging.getLogger("wingman.retrieval.vector_store")


class VectorStore(Protocol):
    backend: str

    def upsert(self, chunks: Sequence[Chunk], vectors: np.ndarray, model_name: str) -> int: ...

    def search(self, query_vec: np.ndarray, k: int) -> List[Tuple[str, float]]: ...

    def count(self) -> int: ...


class InMemoryVectorStore:
    backend = "memory"

    def __init__(self):
        self._ids: List[str] = []
        self._mat: Optional[np.ndarray] = None

    def upsert(self, chunks: Sequence[Chunk], vectors: np.ndarray, model_name: str) -> int:
        self._ids = [c.chunk_id for c in chunks]
        self._mat = np.asarray(vectors, dtype=np.float32)
        return len(self._ids)

    def search(self, query_vec: np.ndarray, k: int) -> List[Tuple[str, float]]:
        if self._mat is None or not self._ids:
            return []
        sims = self._mat @ np.asarray(query_vec, dtype=np.float32)
        k = min(k, len(self._ids))
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]
        return [(self._ids[i], float(sims[i])) for i in top]

    def count(self) -> int:
        return len(self._ids)


def sqlalchemy_url_to_libpq(url: str) -> str:
    """postgresql+asyncpg://u:p@h/db -> postgresql://u:p@h/db (psycopg understands the latter)."""
    if "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    if scheme.startswith("postgres"):
        return "postgresql://" + rest
    return url


class PgVectorStore:
    """pgvector-backed store using a small synchronous psycopg connection.

    Synchronous on purpose: retrieval runs inside LangGraph nodes executed in worker
    threads, so a blocking driver keeps the call path simple. Queries are tiny.
    """

    backend = "pgvector"
    TABLE = "kb_chunks"

    def __init__(self, dsn: str, dim: int, hnsw: bool = True):
        import psycopg
        from pgvector.psycopg import register_vector

        self.dsn = sqlalchemy_url_to_libpq(dsn)
        self.dim = dim
        self._lock = threading.Lock()
        self._conn = psycopg.connect(self.dsn, autocommit=True)
        self._conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(self._conn)
        self._ensure_schema(hnsw)

    def _ensure_schema(self, hnsw: bool) -> None:
        # Mirrors migrations/versions/c3a1f0e9d2b4_kb_chunks_pgvector.py so the store
        # also works on databases that were created with create_all() instead of Alembic.
        with self._lock:
            self._conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.TABLE} (
                    chunk_id      TEXT PRIMARY KEY,
                    doc_id        TEXT NOT NULL,
                    doc_type      TEXT NOT NULL,
                    title         TEXT NOT NULL,
                    section       TEXT NOT NULL,
                    content       TEXT NOT NULL,
                    fault_type    TEXT NOT NULL,
                    services      TEXT[] NOT NULL DEFAULT '{{}}',
                    content_hash  TEXT NOT NULL,
                    model_name    TEXT NOT NULL,
                    embedding     vector({self.dim}) NOT NULL,
                    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            if hnsw:
                self._conn.execute(
                    f"CREATE INDEX IF NOT EXISTS ix_{self.TABLE}_embedding_hnsw "
                    f"ON {self.TABLE} USING hnsw (embedding vector_cosine_ops)"
                )
            self._conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{self.TABLE}_doc_id ON {self.TABLE} (doc_id)")

    def existing_hashes(self, model_name: str) -> Dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT chunk_id, content_hash FROM {self.TABLE} WHERE model_name = %s", (model_name,)
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def upsert(self, chunks: Sequence[Chunk], vectors: np.ndarray, model_name: str) -> int:
        """Replace the table contents with exactly these chunks."""
        self.upsert_partial(chunks, vectors, model_name)
        keep = [c.chunk_id for c in chunks]
        with self._lock:
            # Remove chunks that no longer exist in the corpus or were embedded by another model.
            self._conn.execute(
                f"DELETE FROM {self.TABLE} WHERE NOT (chunk_id = ANY(%s)) OR model_name <> %s",
                (keep, model_name),
            )
        return len(chunks)

    def sync(self, chunks: Sequence[Chunk], embed_fn, model_name: str) -> Dict[str, int]:
        """Embed and write only chunks whose content changed since the last sync."""
        existing = self.existing_hashes(model_name)
        stale = [c for c in chunks if existing.get(c.chunk_id) != c.content_hash]
        all_ids = {c.chunk_id for c in chunks}
        removed = [cid for cid in existing if cid not in all_ids]
        if stale:
            vecs = embed_fn([c.text for c in stale])
            self.upsert_partial(stale, vecs, model_name)
        if removed:
            with self._lock:
                self._conn.execute(f"DELETE FROM {self.TABLE} WHERE chunk_id = ANY(%s)", (removed,))
        with self._lock:
            self._conn.execute(f"DELETE FROM {self.TABLE} WHERE model_name <> %s", (model_name,))
        return {"embedded": len(stale), "removed": len(removed), "total": self.count()}

    def upsert_partial(self, chunks: Sequence[Chunk], vectors: np.ndarray, model_name: str) -> None:
        rows = [
            (
                c.chunk_id, c.doc_id, c.doc_type, c.title, c.section, c.content, c.fault_type,
                list(c.services), c.content_hash, model_name, np.asarray(v, dtype=np.float32),
            )
            for c, v in zip(chunks, vectors)
        ]
        with self._lock, self._conn.cursor() as cur:
            cur.executemany(
                f"""
                INSERT INTO {self.TABLE}
                    (chunk_id, doc_id, doc_type, title, section, content, fault_type,
                     services, content_hash, model_name, embedding, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())
                ON CONFLICT (chunk_id) DO UPDATE SET
                    doc_id=EXCLUDED.doc_id, doc_type=EXCLUDED.doc_type, title=EXCLUDED.title,
                    section=EXCLUDED.section, content=EXCLUDED.content,
                    fault_type=EXCLUDED.fault_type, services=EXCLUDED.services,
                    content_hash=EXCLUDED.content_hash, model_name=EXCLUDED.model_name,
                    embedding=EXCLUDED.embedding, updated_at=now()
                """,
                rows,
            )

    def search(self, query_vec: np.ndarray, k: int) -> List[Tuple[str, float]]:
        q = np.asarray(query_vec, dtype=np.float32)
        with self._lock:
            # Ask HNSW for at least k candidates (default ef_search=40 is fine for k<=40).
            self._conn.execute(f"SET hnsw.ef_search = {max(40, int(k) * 2)}")
            rows = self._conn.execute(
                f"SELECT chunk_id, 1 - (embedding <=> %s) AS cosine FROM {self.TABLE} "
                f"ORDER BY embedding <=> %s LIMIT %s",
                (q, q, int(k)),
            ).fetchall()
        return [(r[0], float(r[1])) for r in rows]

    def count(self) -> int:
        with self._lock:
            return int(self._conn.execute(f"SELECT count(*) FROM {self.TABLE}").fetchone()[0])

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
