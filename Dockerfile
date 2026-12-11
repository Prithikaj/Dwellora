# ============================================================
# dwellora — Dockerfile
# Multi-stage: builder → runtime
# ============================================================

# ---- Stage 1: builder (install deps) -----------------------
FROM python:3.11-slim AS builder

WORKDIR /build

# System build dependencies for psycopg2 and argon2
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install --prefix=/install --no-cache-dir -r requirements.txt


# ---- Stage 2: runtime --------------------------------------
FROM python:3.11-slim AS runtime

LABEL maintainer="dwellora <ops@dwellora.internal>"
LABEL description="dwellora — Intelligent Employee Accommodation Management System"

# Runtime system libraries only
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /install /usr/local

WORKDIR /app

# Non-root user for security
RUN addgroup --system dwellora && adduser --system --ingroup dwellora dwellora

COPY --chown=dwellora:dwellora . .

# Ensure uploads directory exists and is writable
RUN mkdir -p static/uploads && chown -R dwellora:dwellora static/uploads

USER dwellora

EXPOSE 5000

# Health check — Docker uses GET /health every 30 s
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
  CMD curl -f http://localhost:5000/health || exit 1

# Gunicorn for production; override with flask run for dev
CMD ["python", "run.py"]
