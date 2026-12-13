# Weather forecast model; the health prediction stays model_unavailable.
# Build from the repository root; ml.Dockerfile.dockerignore limits the context.
FROM python:3.12.14-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements-ml.txt ./
# Pull Debian fixes published after the base image was built (Trivy gate).
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir -r requirements-ml.txt && useradd --uid 10001 app \
    && install -d --owner 10001 /ml-tls
COPY ml_contract.py ./
COPY ml_service/ ./ml_service/
COPY ml_pipeline/ ./ml_pipeline/
COPY models/ ./models/
USER 10001
EXPOSE 8001
# HTTPS when ML_TLS_DIR is set (the ECS task does); plain HTTP otherwise.
CMD ["python", "-m", "ml_service.serve"]
