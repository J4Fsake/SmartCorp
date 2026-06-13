# BGE reranker sidecar — serves BAAI/bge-reranker-v2-m3 over the
# Cohere-compatible /rerank contract the SmartCope backend client expects.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/models \
    TRANSFORMERS_CACHE=/models

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# CPU-only torch from PyTorch's CPU index (no CUDA payload; this host has no GPU).
# Generous network timeout/retries so a slow link doesn't abort the large download.
RUN pip install --no-cache-dir --timeout=120 --retries=10 \
        --index-url https://download.pytorch.org/whl/cpu torch==2.5.1 \
    && pip install --no-cache-dir --timeout=120 --retries=10 -r requirements.txt

COPY app.py .

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=180s --retries=10 \
    CMD curl -fsS http://127.0.0.1:8000/healthz >/dev/null || exit 1

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
