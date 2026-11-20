# __APP_NAME__

__APP_TAGLINE__

A FastAPI backend with PostgreSQL and a React frontend, ready to run as several processes.

## Run it

With Docker (PostgreSQL, Redis, the migrations, the API, the background worker and the web app):

```bash
cp .env.example .env        # then change SECRET_KEY and ADMIN_PASSWORD
docker compose up --build
```

Open http://localhost:8080 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env`.

Without Docker:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                 # the app reads it: sign in with ADMIN_EMAIL / ADMIN_PASSWORD
alembic upgrade head                 # SQLite (app.db) unless DATABASE_URL is set
LOG_FORMAT=text uvicorn app.main:app --reload
python -m app.worker                 # background jobs, in a second terminal

cd frontend && npm install && npm run dev   # http://localhost:5173, /api goes to port 8000
```

The API documentation is at http://localhost:8000/docs (not served in production).

## Tests and checks

```bash
ruff check . && pytest                                    # backend
cd frontend && npm run lint && npm run typecheck && npm test   # frontend
```

`.github/workflows/ci.yml` runs them all, the migrations and the image builds on every push.

End-to-end tests are in `e2e/`, one per user story (see `e2e/README.md`). The platform runs them
in a browser against the built web app served by the API (`FRONTEND_DIST=frontend/dist`), and
records them as each phase's demo video.

## Production

| Concern | How it is handled |
|---|---|
| Processes | `gunicorn` with `WEB_CONCURRENCY` workers; `python -m app.worker` for jobs (scale with `--scale worker=N`) |
| Migrations | A release step (`migrate` in docker-compose), never at application start |
| Slow work | Background jobs in `app/modules/jobs` (AI calls, email, files, reports): durable, retried |
| Files | `app/core/storage.py`: a directory, or S3-compatible storage with `STORAGE_BACKEND=s3` |
| Sign-in abuse | Rate limits on sign-in, sign-up and password changes, shared through Redis |
| Sessions | The access token lives in the web app's memory only (`ACCESS_TOKEN_MINUTES`); a refresh token in an HttpOnly, SameSite=Strict cookie for the `/api/v1/auth` routes restores it after a reload. It is rotated at every use; a spent one coming back revokes its session. Sign-out and password changes revoke sessions on the server |
| Rich text | Cleaned on the way in (`SafeHtml` in `app/core/html.py`) and shown with `<SafeHtml>` |
| Headers | Security headers on the API and in nginx (CSP, nosniff, no framing; HSTS in production) |
| Secrets | `SECRET_KEY` must be 32+ random characters in production, or the API refuses to start |
| Logs | One JSON line per event with the request id (`LOG_FORMAT=text` to read them locally) |
| Health | `GET /health` (the process) and `GET /ready` (it reaches the database) |
| Database | Connection pool per process (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`); pages counted and cut in SQL |

### Deploying on one machine

The scripts in `deploy/scripts` run the Docker Compose setup on a server:

| Command | What it does |
|---|---|
| `bash deploy/scripts/deploy.sh` | First deployment: checks `.env` (no example secrets), builds, runs the migrations once, starts everything, checks health |
| `bash deploy/scripts/update.sh [--pull]` | Backs up, builds the checked-out (or pulled) code, migrates, restarts, checks health; remembers the previous commit |
| `bash deploy/scripts/rollback.sh [commit]` | Returns the code to the previous (or named) commit and restarts. The database is not rolled back |
| `bash deploy/scripts/backup.sh` | Dumps the database and the stored files into `backups/` (the last 14 of each); `--restore <dump>` restores a database dump |
| `bash deploy/scripts/health-check.sh` | The containers, `/health`, `/ready` and the web app; exits 1 when anything fails |
| `bash deploy/scripts/logs.sh [service] [--follow] [--errors]` | The services' logs |

`backups/` stays out of git and out of the images. Put TLS in front (a load balancer or a reverse
proxy with certificates) before exposing port 8080.

## How the code is organised

| Where | What |
|---|---|
| `app/main.py` | The application; it includes every module's router by itself |
| `app/core/` | Settings, logging, middleware, rate limits, rich text, paging, file storage, tokens, roles |
| `app/db/` | The declarative base, the session, the model registry |
| `app/modules/<name>/` | A feature module: `router.py`, `models.py`, `schemas.py`, `service.py`, `jobs.py` |
| `app/worker.py` | The background worker |
| `migrations/` | Alembic migrations, one chain numbered `0001_users`, `0002_jobs`, ...; add the next after `alembic heads` (see below) |
| `tests/` | pytest; `tests/conftest.py` has the database, client and user fixtures |
| `frontend/src/features/<name>/` | A feature's screens; its `index.tsx` registers its routes and menu entries |
| `frontend/src/components/` | The design system |
| `frontend/src/api/client.ts` | The API client |

### Add a backend module

Create `app/modules/<name>/` with an `APIRouter` named `router` in `router.py` and the tables in
`models.py`. The application and Alembic find them by themselves. Guard routes with
`require_roles(...)` from `app/core/deps.py`; page lists with `app/core/pagination.py`; put slow
work in `jobs.py` (see `app/modules/jobs/__init__.py`).

A new table or column ships with its migration, chained onto the last one. `alembic heads` prints
the head (one line; two lines mean two migrations took the same place). Take the next number,
never one already used, and name the file after its revision id:

```bash
alembic heads                                                        # 0003_refresh_tokens (head)
alembic revision --autogenerate --rev-id 0004_invoices -m "invoices"   # versions/0004_invoices.py
alembic upgrade head && alembic check     # "No new upgrade operations detected": nothing left out
```

### Add a screen

Create `frontend/src/features/<name>/index.tsx`:

```tsx
const CoursesPage = lazyPage(() => import('./CoursesPage'), 'CoursesPage');

export default defineFeature({
  key: 'courses',
  routes: [{ path: '/courses', element: <CoursesPage /> }],
  nav: [{ label: 'Courses', path: '/courses', icon: BookOpen, order: 10 }],
});
```

It appears in the menu and the routes by itself, and its code loads when it is first opened.

The kit's own pages are the sign-in page at `/login` and the sign-up page at `/sign-up`; they match
before any feature's routes, so a screen never uses those two paths. Every other path, `/register`
included, is free for the application's screens.

## Configuration

Every setting is an environment variable; `.env.example` lists them with their defaults.
