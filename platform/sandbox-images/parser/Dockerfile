# syntax=docker/dockerfile:1
# aifp/parser (09 SC-26 [P8]; P10 slice 15): parses untrusted PDF, DOCX and XLSX documents in a
# sandbox, so that a parser that hangs, eats memory or is exploited never runs in the worker.
# Built with the backend as the context, for the parser's own modules only:
#
#   docker build -f platform/sandbox-images/parser/Dockerfile -t aifp/parser:latest platform/backend
#
# It holds no platform secret and no other part of the platform: aifp.documents.binary and the
# text segmenter it uses, and the four parsing libraries.
FROM python:3.12-slim-bookworm

# util-linux (setsid) and coreutils (timeout): the runner gives each command its own process
# group and time limit.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends util-linux \
    && rm -rf /var/lib/apt/lists/*

# The parsers, pinned to the versions in platform/backend/uv.lock.
RUN pip install --no-cache-dir pypdf==7.0.0 python-docx==1.2.0 openpyxl==3.1.5 et-xmlfile==2.0.0 \
    lxml==6.1.3 pyyaml==6.0.3 typing-extensions==4.16.0

# Into site-packages, so `python -I -m aifp.documents.binary` (isolated: no PYTHONPATH) finds it.
ARG SITE=/usr/local/lib/python3.12/site-packages
COPY aifp/__init__.py ${SITE}/aifp/__init__.py
COPY aifp/documents/__init__.py ${SITE}/aifp/documents/__init__.py
COPY aifp/documents/extract.py ${SITE}/aifp/documents/extract.py
COPY aifp/documents/binary.py ${SITE}/aifp/documents/binary.py
RUN python -I -c "import aifp.documents.binary"

# Never root (09 SC-28). The root filesystem is read-only at run time; /tmp is a tmpfs.
RUN useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin aif
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp/home
WORKDIR /workspace
CMD ["sleep", "infinity"]
