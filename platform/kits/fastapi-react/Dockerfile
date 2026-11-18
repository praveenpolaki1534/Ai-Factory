# The API image. The same image runs three ways (see docker-compose.yml):
#   api      gunicorn with WEB_CONCURRENCY uvicorn workers (the default command)
#   worker   python -m app.worker (background jobs)
#   migrate  alembic upgrade head (a release step: run once, before the new version serves)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    WEB_CONCURRENCY=2

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini pyproject.toml ./

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"
# Each worker is a process: they share nothing but the database, Redis and the file storage.
CMD ["sh", "-c", "exec gunicorn app.main:app -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:8000 --workers ${WEB_CONCURRENCY} --forwarded-allow-ips='*' --graceful-timeout 30 --timeout 60 --access-logfile /dev/null"]
