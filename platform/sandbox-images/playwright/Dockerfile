# syntax=docker/dockerfile:1
# aifp/sbx-playwright (08 §C4): a headless Chromium that takes screenshots of a sandbox's own
# pages (P6 UI slice 2). It runs as a companion sharing the sandbox's network namespace, so it
# reaches the sandbox's service on 127.0.0.1 and nothing else. Pinned by digest in the release
# manifest (12 §13); scanned with Trivy in CI.
FROM mcr.microsoft.com/playwright/python:v1.49.1-noble

# The base has the browsers (/ms-playwright) and their system libraries; the Python package of the
# same version drives them.
RUN pip install --no-cache-dir --break-system-packages playwright==1.49.1

# Never root (09 SC-28). Chromium runs with --no-sandbox: the container is the sandbox (no
# capabilities, read-only root, its own process and network namespaces). Its profile and caches
# are in /tmp, a tmpfs; the home is /tmp/home in the user database too.
RUN useradd --uid 10001 --user-group --home-dir /tmp/home --no-create-home \
        --shell /usr/sbin/nologin aif
USER 10001:10001
ENV HOME=/tmp/home \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /workspace
CMD ["sleep", "infinity"]
