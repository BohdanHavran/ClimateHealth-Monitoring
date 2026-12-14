FROM python:3.12.14-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    HOME=/tmp
WORKDIR /app
# Pull Debian fixes published after the base image was built (Trivy gate).
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app && useradd --uid 10001 --gid app --no-create-home app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 climat.py ./
COPY --chown=10001:10001 ml_contract.py ./
COPY --chown=10001:10001 climate_health/ ./climate_health/
COPY --chown=10001:10001 infrastructure/certificates/ ./infrastructure/certificates/
COPY --chown=10001:10001 templates/ ./templates/
COPY --chown=10001:10001 static/ ./static/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)" || exit 1
# Threads keep health checks answering while requests wait on upstream APIs; pyplot and fuzzy
# inference take locks. keep-alive outlasts the ALB idle timeout (60 s) to avoid 502s.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--worker-class", "gthread", "--threads", "4", "--keep-alive", "65", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-", "climat:app"]
