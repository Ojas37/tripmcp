FROM python:3.11-slim

WORKDIR /app

# Install pinned dependencies first (layer caching, no secrets)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code and strip any local SQLite files
COPY . .
RUN rm -f /app/*.db /app/*.db-wal /app/*.db-shm

# Create non-root user and persistent /data directory
RUN useradd -m appuser && mkdir -p /data && chown -R appuser:appuser /app /data
USER appuser

# Default DB path to persistent volume mount
ENV DB_PATH=/data/trippilot.db
ENV HOST=0.0.0.0
ENV PORT=8000
ENV LOG_LEVEL=info
ENV AUTO_RESET_ON_BOOT=false

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\",\"8000\")}/health', timeout=3)"

# IMPORTANT: Must run as a single worker/process because db.py uses
# thread-local SQLite connections and a process-local _write_lock.
CMD ["python", "server.py"]
