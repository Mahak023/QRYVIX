# Hardened production Dockerfile for QRYVIX FastAPI BI Backend
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY requirements.txt pyproject.toml ./
COPY src ./src
RUN pip install --upgrade pip && \
    pip wheel --wheel-dir /wheels -r requirements.txt && \
    pip wheel --wheel-dir /wheels --no-deps .

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    QRYVIX_ENV=production \
    QRYVIX_LOG_FORMAT=json \
    QRYVIX_WAREHOUSE_PATH=/app/data/warehouse.duckdb \
    QRYVIX_STATE_DIR=/app/data/runtime \
    QRYVIX_AUTH_DB_PATH=/app/data/runtime/auth.db \
    PORT=8000

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels

# Copy application code and source data
COPY src ./src
COPY data/sql_database ./data/sql_database
COPY data/excel ./data/excel
COPY data/google_sheets ./data/google_sheets
COPY data/csv ./data/csv
COPY docs/data_notes.md ./docs/data_notes.md
COPY scripts/loader.py ./scripts/loader.py

# Build validated DuckDB warehouse during image build and prepare persistent runtime dir
RUN mkdir -p /app/data/runtime && \
    python scripts/loader.py && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

CMD ["sh", "-c", "uvicorn qryvix.api:get_app --factory --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
