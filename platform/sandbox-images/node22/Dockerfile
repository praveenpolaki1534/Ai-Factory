# syntax=docker/dockerfile:1
# aifp/sbx-node22 (08 §C4): runs untrusted Node project code inside a sandbox.
# Pinned by digest in the release manifest (12 §13); scanned with Trivy in CI.
FROM node:22-bookworm-slim

RUN apt-get update \
    && apt-get install --yes --no-install-recommends git curl util-linux ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && corepack enable

# Never root (09 SC-28): uid 10001, as in every sandbox image.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin aif
USER 10001:10001
ENV HOME=/tmp/home NPM_CONFIG_UPDATE_NOTIFIER=false NPM_CONFIG_FUND=false CI=1
WORKDIR /workspace
CMD ["sleep", "infinity"]
