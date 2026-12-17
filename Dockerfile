# LogPulse image: the pipeline, the live API and the dashboard (same image, different commands in docker-compose.yml).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    LOGPULSE_DB=/app/state/logpulse.duckdb LOGPULSE_ARTIFACTS=/app/state/artifacts LOGPULSE_LIVE=/app/state/live

WORKDIR /app
# dependencies first, so code changes don't reinstall packages
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY src ./src
COPY app ./app
COPY frontend ./frontend
COPY .streamlit ./.streamlit
COPY config ./config
COPY scripts ./scripts
COPY data/sample ./data/sample
COPY data/unseen ./data/unseen

# non-root; /app/state holds the database, artifacts and live spool (a named volume in compose)
RUN useradd --create-home --uid 1000 logpulse \
    && mkdir -p /app/state/artifacts /app/state/live /app/data/raw \
    && chown -R logpulse:logpulse /app
USER logpulse

EXPOSE 8000 8501
CMD ["streamlit", "run", "app/dashboard.py", "--server.address=0.0.0.0", "--server.port=8501", \
     "--server.headless=true", "--browser.gatherUsageStats=false"]
