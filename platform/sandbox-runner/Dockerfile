# syntax=docker/dockerfile:1
# sandbox-runner image (12 §5.1). Pin base images by digest in the release manifest (12 §13).
FROM python:3.12-slim-bookworm AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.12.4 /uv /usr/local/bin/uv
# The runner drives the Docker CLI (argument arrays, never a shell) against the mounted socket.
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY sandbox_runner ./sandbox_runner
RUN uv sync --frozen --no-dev
# Unprivileged by default. Deployments give it the Docker socket's group (`group_add`), or run it
# as root where the socket is root-only (Docker Desktop); it is the sole holder of Docker access
# (ADR-005) and never receives platform secrets.
RUN useradd --system --uid 10001 runner
USER runner
EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --retries=6 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/healthz', timeout=2)"]
CMD ["uvicorn", "sandbox_runner.app:app", "--host", "0.0.0.0", "--port", "8100", "--no-access-log"]
