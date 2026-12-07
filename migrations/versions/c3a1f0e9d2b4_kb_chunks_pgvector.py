"""knowledge-base chunks with pgvector embeddings

Revision ID: c3a1f0e9d2b4
Revises: bd87fdcfc69d
Create Date: 2026-12-07 10:00:00

Creates the ``vector`` extension and the ``kb_chunks`` table used by dense retrieval
(BAAI/bge-small-en-v1.5, 384 dimensions) with an HNSW cosine index. PostgreSQL only:
on SQLite the retriever keeps vectors in memory, so this migration is a no-op there.
The table definition mirrors ``agent/retrieval/vector_store.PgVectorStore``.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "c3a1f0e9d2b4"
down_revision: Union[str, Sequence[str], None] = "bd87fdcfc69d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EMBEDDING_DIM = 384


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS kb_chunks (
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
            embedding     vector({EMBEDDING_DIM}) NOT NULL,
            updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_kb_chunks_embedding_hnsw "
        "ON kb_chunks USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_kb_chunks_doc_id ON kb_chunks (doc_id)")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP TABLE IF EXISTS kb_chunks")
