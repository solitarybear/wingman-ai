import os
import sys

# Ensure test environment settings
os.environ.setdefault("ENVIRONMENT", "test")

# Unit tests must not download ONNX models: use the deterministic hashing embedder,
# no reranker, and in-memory vectors. Real-model quality is measured by
# benchmarks/benchmark_retrieval.py (and the retrieval-eval CI job), not by unit tests.
os.environ.setdefault("RETRIEVAL_EMBEDDING_BACKEND", "hashing")
os.environ.setdefault("RETRIEVAL_RERANK_MODEL", "")
os.environ.setdefault("RETRIEVAL_VECTOR_STORE", "memory")
os.environ.setdefault("RETRIEVAL_WARMUP_ON_STARTUP", "false")
if "ADMIN_API_KEY" not in os.environ or os.environ.get("ADMIN_API_KEY") == "your_admin_secret_key_here":
    os.environ["ADMIN_API_KEY"] = ""

# Ensure test database isolation: divert from production /wingman to /wingman_test
db_url = os.environ.get("DATABASE_URL", "")
if db_url and db_url.endswith("/wingman"):
    os.environ["DATABASE_URL"] = db_url[:-8] + "/wingman_test"

# Synchronize backend settings if already loaded
try:
    from backend.app.core.config import settings
    if settings.ADMIN_API_KEY == "your_admin_secret_key_here":
        settings.ADMIN_API_KEY = ""
    settings.ENVIRONMENT = "test"
except ImportError:
    pass

