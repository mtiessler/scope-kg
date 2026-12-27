# syntax=docker/dockerfile:1.7
#
# SCOPE query API image (FastAPI, api.main:app).
#
# Build context MUST be the repository root (the API imports the top-level
# `reasoning` package):
#   docker build -f api/Dockerfile -t scope-api:dev .
#
# The image contains code + public model weights only. It contains NO graph
# data, NO search index data and NO secrets. All connection settings and the
# Neo4j password are injected at runtime through environment variables.

ARG PYTHON_IMAGE=python:3.12.15-slim-bookworm

# ---------------------------------------------------------------------------
# Stage 1: dependencies + embedding model
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

# CPU-only torch first (avoids CUDA wheels on amd64; arm64 wheels are CPU-only anyway).
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0

COPY api/requirements.txt api/requirements.lock /tmp/
RUN pip install -r /tmp/requirements.txt -c /tmp/requirements.lock

# Bake the public query-embedding model into the image so the container never
# needs internet access at runtime (the DB network is internal-only). The model
# is saved as a plain directory and referenced by path via EMBED_MODEL: with
# sentence-transformers 2.7 + HF_HUB_OFFLINE, loading by hub name from a cache
# fails to resolve the tokenizer.
ARG EMBED_MODEL=all-MiniLM-L6-v2
RUN HF_HOME=/tmp/hf python -c "from sentence_transformers import SentenceTransformer as S; m=S('${EMBED_MODEL}'); print('model dim', m.get_sentence_embedding_dimension()); m.save('/opt/models/embed')" \
 && find /opt/venv -name '__pycache__' -type d -prune -exec rm -rf {} + \
 && rm -rf /root/.cache /tmp/hf

# ---------------------------------------------------------------------------
# Stage 2: runtime
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ARG VERSION=dev
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.title="scope-api" \
      org.opencontainers.image.description="SCOPE neuro-symbolic expert-finding query API (code only, no data)" \
      org.opencontainers.image.source="https://github.com/mtiessler/scope-kg" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}"

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    EMBED_MODEL=/opt/models/embed \
    HF_HOME=/tmp/hf \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false

RUN groupadd --system --gid 10001 scope \
 && useradd --system --uid 10001 --gid scope --no-create-home --home-dir /app --shell /usr/sbin/nologin scope

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/models /opt/models

WORKDIR /app
# Only the two packages the API needs. Everything else in the repo (data,
# experiments, caches, .env) is excluded by the allowlist in /.dockerignore.
COPY --chown=root:root api/ /app/api/
COPY --chown=root:root reasoning/ /app/reasoning/

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "*"]
