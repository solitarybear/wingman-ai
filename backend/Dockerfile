FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir greenlet

# Bake the ONNX retrieval models into the image (no PyTorch; ~150 MB on disk) so
# containers start without reaching Hugging Face and work in air-gapped clusters.
ENV FASTEMBED_CACHE_PATH=/opt/models
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ARG RERANK_MODEL=Xenova/ms-marco-MiniLM-L-6-v2
RUN python -c "import os; from fastembed import TextEmbedding; from fastembed.rerank.cross_encoder import TextCrossEncoder; \
c=os.environ['FASTEMBED_CACHE_PATH']; TextEmbedding('${EMBEDDING_MODEL}', cache_dir=c); TextCrossEncoder('${RERANK_MODEL}', cache_dir=c)"

COPY . .

RUN useradd -m -u 1000 appuser && \
    mkdir -p /app/data /app/ml/artifacts && \
    chown -R appuser:appuser /app /opt/models

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
