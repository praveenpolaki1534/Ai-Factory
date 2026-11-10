# syntax=docker/dockerfile:1
# aifp/sbx-python312 (08 §C4): runs untrusted Python project code inside a sandbox.
# Pinned by digest in the release manifest (12 §13); scanned with Trivy in CI.
FROM python:3.12-slim-bookworm

# tini is PID 1 through `docker run --init`; util-linux (setsid) and coreutils (timeout) give
# each exec its own process group and time limit; curl serves the runner's health probes.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git curl build-essential util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.12.4 /uv /usr/local/bin/uv

# The FastAPI adapter's toolchain, preinstalled so gates run without network access until the
# egress proxy (08 §C8) lets `install` reach PyPI. Project-specific packages still need that.
COPY requirements.txt /opt/aifp/requirements.txt
RUN pip install --no-cache-dir --requirement /opt/aifp/requirements.txt

# Never root (09 SC-28). The root filesystem is read-only at run time; /tmp is a tmpfs.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin aif
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 HOME=/tmp/home
WORKDIR /workspace
CMD ["sleep", "infinity"]
