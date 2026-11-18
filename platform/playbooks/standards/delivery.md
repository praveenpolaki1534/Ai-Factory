## Production standards: delivery

- The API runs several worker processes (gunicorn with uvicorn workers, or the stack's
  equivalent) as a non-root user, with a health check. Background jobs run in their own service,
  from the same image.
- Migrations are a release step (a one-off service or job before the new version serves), never
  part of the application's start command.
- Configuration and secrets come from the environment. `.env.example` lists every variable
  without real values, and the app refuses insecure defaults in production.
- The web server compresses text, caches hashed assets for a year and the HTML never, and sends
  Content-Security-Policy, nosniff, frame-ancestors or X-Frame-Options, Referrer-Policy, and HSTS
  behind TLS.
- Reproducible builds: install from the lockfile when there is one (`npm ci`); the image build
  type-checks.
- CI on every push: tests, lint, type checks, migrations on an empty database, image builds.
- Production file storage is S3-compatible (shared by every instance). Database pools are sized
  to the number of processes.
