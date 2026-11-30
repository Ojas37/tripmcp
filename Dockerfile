FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create non-root user and data directory for persistent SQLite
RUN useradd -m appuser && mkdir -p /data && chown -R appuser:appuser /app /data
USER appuser

# Default DB path to persistent volume mount
ENV DB_PATH=/data/trippilot.db
ENV HOST=0.0.0.0
ENV PORT=8000
ENV LOG_LEVEL=info

EXPOSE 8000

# Start server (seeds DB automatically on first run)
CMD ["python", "server.py"]
