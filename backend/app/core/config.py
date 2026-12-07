import os
from typing import List
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"  # development | production | test
    PORT: int = 8000
    HOST: str = "0.0.0.0"
    CORS_ORIGINS: str = "http://localhost:5180,http://localhost:5173,http://localhost:3000,http://127.0.0.1:5180"

    # Security & Administration
    ADMIN_API_KEY: str = ""  # Mandatory in production unless PUBLIC_DEMO_MODE=True
    PUBLIC_DEMO_MODE: bool = False  # If True, enables safe public demo with controlled mutations
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_PER_MINUTE: int = 120
    RATE_LIMIT_SENSITIVE_PER_MINUTE: int = 20

    # Gemini LLM Provider (Google Gen AI SDK)
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: float = 15.0

    # Database (PostgreSQL for production, SQLite for local standalone demo)
    DATABASE_URL: str = "sqlite+aiosqlite:///./wingman.db"

    @field_validator("DATABASE_URL", mode="after")
    @classmethod
    def normalize_database_url(cls, v: str) -> str:
        if v.startswith("postgres://"):
            return v.replace("postgres://", "postgresql+asyncpg://", 1)
        elif v.startswith("postgresql://") and not v.startswith("postgresql+"):
            return v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    # Observability
    PROMETHEUS_URL: str = "http://localhost:9090"
    LOKI_URL: str = "http://localhost:3100"
    TEMPO_URL: str = "http://localhost:3200"
    OTEL_EXPORTER_OTLP_ENDPOINT: str = "http://localhost:4317"

    # Knowledge retrieval (hybrid RAG): BM25 + dense (ONNX) fused with RRF, then cross-encoder rerank
    RETRIEVAL_EMBEDDING_BACKEND: str = "fastembed"  # fastembed (ONNX) | hashing (tests/offline only)
    RETRIEVAL_EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    RETRIEVAL_QUERY_INSTRUCTION: bool = True  # prepend the BGE query instruction to queries
    RETRIEVAL_RERANK_MODEL: str = "Xenova/ms-marco-MiniLM-L-6-v2"  # empty string disables reranking
    RETRIEVAL_VECTOR_STORE: str = "auto"  # auto (pgvector when DATABASE_URL is Postgres) | pgvector | memory
    RETRIEVAL_DEFAULT_MODE: str = "hybrid"  # bm25 | dense | hybrid | hybrid_rerank (hybrid wins end-to-end; see docs/RETRIEVAL_EVALUATION.md)
    RETRIEVAL_CACHE_DIR: str = "./data/kb_index"  # embedding cache for the in-memory store
    RETRIEVAL_WARMUP_ON_STARTUP: bool = True

    # MLflow
    MLFLOW_TRACKING_URI: str = "./mlruns"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()
