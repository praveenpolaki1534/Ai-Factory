# syntax=docker/dockerfile:1
# aifp/sbx-scanners (G-21): Semgrep and gitleaks for the `security` gate, on a commit's work
# directory. Pinned versions, the rules inside the image, and nothing fetched at run time: the
# sandbox it runs in has no network. Pinned by digest in the release manifest (12 §13).
#
#   docker build -t aifp/sbx-scanners:latest platform/sandbox-images/scanners
#
# The gate calls the two wrappers (aifp-semgrep, aifp-gitleaks), which print the tool's JSON
# report; aifp.gates.scanners parses it. To change a version: change it and its checksum here,
# rebuild, and run the wrappers on a project whose findings you know.
FROM python:3.12-slim-bookworm

ARG SEMGREP_VERSION=1.97.0
ARG GITLEAKS_VERSION=8.21.2
# sha256 of gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz, from the release's own checksums file
# (gitleaks_${GITLEAKS_VERSION}_checksums.txt). The build stops when the download differs.
ARG GITLEAKS_SHA256=5bc41815076e6ed6ef8fbecc9d9b75bcae31f39029ceb55da08086315316e3ba

# util-linux (setsid) and coreutils (timeout): the runner gives each command its own process
# group and time limit. curl only fetches gitleaks during the build and is removed again.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends util-linux ca-certificates curl \
    && test -n "${GITLEAKS_SHA256}" \
    && curl --fail --silent --show-error --location --output /tmp/gitleaks.tar.gz \
       "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
    && echo "${GITLEAKS_SHA256}  /tmp/gitleaks.tar.gz" | sha256sum --check --strict - \
    && tar --extract --gzip --file /tmp/gitleaks.tar.gz --directory /usr/local/bin gitleaks \
    && rm /tmp/gitleaks.tar.gz \
    && apt-get purge --yes curl && apt-get autoremove --yes \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "semgrep==${SEMGREP_VERSION}"

# The platform's own Semgrep rules (no registry, no rule download) and the wrappers. The build
# fails when a rule file does not validate.
COPY semgrep-rules /opt/aifp/semgrep-rules
COPY aifp-semgrep aifp-gitleaks /usr/local/bin/
RUN chmod 0555 /usr/local/bin/aifp-semgrep /usr/local/bin/aifp-gitleaks \
    && semgrep --version && gitleaks version \
    && SEMGREP_SEND_METRICS=off semgrep scan --validate --metrics=off --disable-version-check \
       --config /opt/aifp/semgrep-rules

# Never root (09 SC-28). The root filesystem is read-only at run time; /tmp is a tmpfs.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin aif
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp/home \
    SEMGREP_SEND_METRICS=off SEMGREP_ENABLE_VERSION_CHECK=0
WORKDIR /workspace
CMD ["sleep", "infinity"]
