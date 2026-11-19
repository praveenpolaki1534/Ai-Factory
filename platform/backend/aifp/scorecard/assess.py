"""Production readiness of an application's code: a deterministic scorecard, no model.

Ten areas, each a set of checks a reader can verify, with the files and lines that decided them:
security, scalability, performance, observability, delivery, testing, type safety, code quality,
accessibility and documentation. A check passes (1), warns (0.5) or fails (0), or does not apply
to the application; an area's score is the weighted share of what passed, out of 10, and the
overall score the mean of the areas.

The checks are the production standards the agents follow (platform/playbooks/standards) and the
security gate enforces (:mod:`aifp.gates.security`): a kit-built application scores well by
construction, and the failing checks are the fixes to ask for.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from aifp.exports import rules
from aifp.gates import security
from aifp.security.injection_scan import ISSUED_RULES

# Bumped when a check changes, so every version is scored again (2: migration environments
# need no sized pool).
VERSION = 2
MAX_FILE_BYTES = 512 * 1024
MAX_EVIDENCE = 8
LARGE_FILE_LINES = 600

Status = Literal["pass", "warn", "fail"]
VALUES: dict[str, float] = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
AREAS: tuple[tuple[str, str], ...] = (
    ("security", "Security"),
    ("scalability", "Scalability"),
    ("performance", "Performance"),
    ("observability", "Observability"),
    ("delivery", "DevOps and delivery"),
    ("testing", "Testing"),
    ("types", "Type safety"),
    ("quality", "Code quality"),
    ("accessibility", "Accessibility"),
    ("docs", "Documentation"),
)


@dataclass(frozen=True, slots=True)
class Evidence:
    file: str
    line: int | None = None


@dataclass(slots=True)
class Check:
    id: str
    area: str
    label: str
    weight: int
    status: Status
    detail: str
    fix: str = ""
    evidence: list[Evidence] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "weight": self.weight,
            "status": self.status,
            "detail": self.detail,
            "fix": self.fix if self.status != "pass" else "",
            "evidence": [{"file": e.file, "line": e.line} for e in self.evidence[:MAX_EVIDENCE]],
        }


# --- the code, as the checks see it -------------------------------------------------------------

_CODE = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte"})
_MARKUP = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte", ".html"})
_FRONTEND_PACKAGES = re.compile(r'"(?:react|vue|svelte|@angular/core|solid-js)"\s*:')
_PY_WEB = re.compile(r"^\s*(?:from|import)\s+(?:fastapi|flask|django|starlette)\b", re.MULTILINE)
_NODE_WEB = re.compile(
    r"""require\(\s*['"](?:express|fastify|koa)['"]|from\s+['"](?:express|fastify|koa|@nestjs/core)['"]"""
)
_SCRIPTS = re.compile(r"(?:^|/)(?:scripts|migrations|alembic|seed|seeds)/|(?:^|/)manage\.py$")


@dataclass(slots=True)
class Code:
    files: dict[str, str]
    raw: dict[str, bytes]

    def where(self, predicate: Callable[[str], bool]) -> list[tuple[str, str]]:
        return [(p, t) for p, t in self.files.items() if predicate(p)]

    def suffix(self, *suffixes: str, tests: bool = False) -> list[tuple[str, str]]:
        return self.where(
            lambda p: (
                PurePosixPath(p).suffix.lower() in suffixes and (tests or not rules.is_test(p))
            )
        )

    @property
    def python(self) -> list[tuple[str, str]]:
        return self.suffix(".py")

    @property
    def markup(self) -> list[tuple[str, str]]:
        return self.suffix(*_MARKUP)

    @property
    def has_frontend(self) -> bool:
        return any(
            PurePosixPath(p).name == "package.json" and _FRONTEND_PACKAGES.search(t)
            for p, t in self.files.items()
        )

    @property
    def has_python_backend(self) -> bool:
        return any(_PY_WEB.search(t) for _, t in self.python)

    @property
    def has_backend(self) -> bool:
        return self.has_python_backend or any(
            _NODE_WEB.search(t) for _, t in self.suffix(".js", ".ts", ".mjs")
        )

    @property
    def dockerfiles(self) -> list[tuple[str, str]]:
        return self.where(lambda p: PurePosixPath(p).name.lower().startswith("dockerfile"))

    @property
    def nginx(self) -> list[tuple[str, str]]:
        return [
            (p, t)
            for p, t in self.where(lambda p: p.endswith(".conf") or "nginx" in p.lower())
            if "server {" in t or "server{" in t
        ]

    @property
    def compose(self) -> list[tuple[str, str]]:
        return self.where(
            lambda p: PurePosixPath(p).name.lower().startswith(("docker-compose", "compose."))
        )

    def backend(self) -> list[tuple[str, str]]:
        """Server-side source: Python, and JavaScript/TypeScript outside the frontend's src."""
        node = [
            (p, t)
            for p, t in self.suffix(".js", ".ts", ".mjs")
            if not p.startswith(("frontend/", "web/", "client/")) and "/src/components/" not in p
        ]
        return [*self.python, *node]


def _code(files: Mapping[str, bytes]) -> Code:
    texts: dict[str, str] = {}
    raw: dict[str, bytes] = {}
    for path, data in files.items():
        if rules.exclusion(path, rules.Options()) is not None or len(data) > MAX_FILE_BYTES:
            continue
        if b"\0" in data[:4096]:
            continue
        raw[path] = data
        texts[path] = data.decode("utf-8", "replace")
    return Code(texts, raw)


def _line(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def _find(pattern: re.Pattern[str], sources: Iterable[tuple[str, str]]) -> list[Evidence]:
    found: list[Evidence] = []
    for path, text in sources:
        for match in pattern.finditer(text):
            found.append(Evidence(path, _line(text, match.start())))
            if len(found) >= MAX_EVIDENCE:
                return found
    return found


def _any(pattern: re.Pattern[str], sources: Iterable[tuple[str, str]]) -> bool:
    return any(pattern.search(text) for _, text in sources)


# --- the checks ---------------------------------------------------------------------------------


def _check(
    id_: str,
    area: str,
    label: str,
    weight: int,
    status: Status,
    detail: str,
    fix: str,
    evidence: list[Evidence] | None = None,
) -> Check:
    return Check(id_, area, label, weight, status, detail, fix, evidence or [])


def _n(count: int, noun: str) -> str:
    """'1 file', '3 files': details read as sentences, here and in the fix requests built from
    them."""
    return f"{count} {noun if count == 1 else f'{noun}s'}"


def _security(code: Code, gate: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> list[Check]:
    checks: list[Check] = []
    blockers, _ = gate
    if code.markup:
        sinks = [b for b in blockers if "html_without_sanitizer" in b.get("rules", [])]
        checks.append(
            _check(
                "xss",
                "security",
                "Rich text is sanitized before it is shown",
                3,
                "fail" if sinks else "pass",
                "HTML is set from data without a sanitizer (stored XSS) in "
                f"{_n(len(sinks), 'place')}"
                if sinks
                else "No HTML is set from data without a sanitizer",
                "Show rich text through a sanitizer (a SafeHtml component with DOMPurify) "
                "and clean "
                "HTML fields on the server (nh3) before storing them",
                [Evidence(b["file"], b.get("line")) for b in sinks],
            )
        )
    secrets = security.scan_files(code.raw)
    hard = [
        b
        for b in secrets
        if set(b.get("rules", [])) & (ISSUED_RULES | {"secret_file", "registry_credentials"})
    ]
    # Placeholders in example settings and fixtures in tests are expected: only application code
    # holding a password-like value is worth a look.
    soft = [
        b
        for b in secrets
        if b not in hard
        and not rules.is_test(b["file"])
        and PurePosixPath(b["file"]).name.lower() not in _EXAMPLES
    ]
    checks.append(
        _check(
            "secrets",
            "security",
            "No credentials committed",
            3,
            "fail" if hard else "warn" if soft else "pass",
            f"Keys, tokens or secret files in {_n(len(hard), 'file')}"
            if hard
            else f"Password-like values in {_n(len(soft), 'file')}: check they are not real"
            if soft
            else "No credentials found in the code",
            "Move real credentials to environment variables and rotate any that were committed; "
            "keep only placeholders in examples",
            [Evidence(b["file"], b.get("line")) for b in (hard or soft)],
        )
    )
    backend = code.backend()
    auth = _find(_AUTH_ROUTE, backend)
    if auth:
        limited = _any(_LIMITER, [*backend, *code.nginx])
        checks.append(
            _check(
                "rate_limits",
                "security",
                "Sign-in and sign-up are rate-limited",
                2,
                "pass" if limited else "fail",
                "A rate limiter guards the authentication endpoints"
                if limited
                else "Nothing limits password guessing or sign-up floods",
                "Rate-limit sign-in, sign-up, password reset and token refresh (a Redis counter "
                "or the proxy's limit_req), answering 429 with Retry-After",
                [] if limited else auth,
            )
        )
    if code.has_backend or code.has_frontend:
        headed = _any(_SECURITY_HEADERS, [*backend, *code.nginx, *code.markup])
        checks.append(
            _check(
                "headers",
                "security",
                "Security headers are sent",
                2,
                "pass" if headed else "fail",
                "A content security policy and nosniff are set"
                if headed
                else "No Content-Security-Policy, nosniff or framing protection",
                "Send Content-Security-Policy, X-Content-Type-Options: nosniff, frame-ancestors "
                "or X-Frame-Options and Referrer-Policy (in the web server and the API)",
            )
        )
    if code.has_python_backend:
        defaults = _find(_SECRET_DEFAULT, code.python)
        guarded = _any(_PRODUCTION_GUARD, code.python)
        checks.append(
            _check(
                "secret_default",
                "security",
                "Production refuses a default secret",
                1,
                "warn" if defaults and not guarded else "pass",
                "The signing secret has a default that production would accept"
                if defaults and not guarded
                else "No usable default signing secret",
                "Refuse to start in production when the secret is the example value or short",
                defaults if not guarded else [],
            )
        )
    if code.has_frontend:
        stored = _find(_LOCAL_TOKEN, code.markup)
        checks.append(
            _check(
                "token_storage",
                "security",
                "Tokens are kept out of script-readable storage",
                1,
                "warn" if stored else "pass",
                "The access token is kept in localStorage, readable by any injected script"
                if stored
                else "No token in localStorage",
                "Keep the access token in memory and the refresh token in an HttpOnly, SameSite "
                "cookie",
                stored,
            )
        )
    return checks


_EXAMPLES = frozenset({".env.example", ".env.sample", ".env.template", "readme.md"})
_AUTH_ROUTE = re.compile(
    r"""["'](?:/api)?(?:/v\d+)?(?:/auth)?/(?:login|signin|sign-in|token|register|signup|sign-up)["']""",
    re.IGNORECASE,
)
_LIMITER = re.compile(
    r"rate_limit\(|slowapi|\bLimiter\(|RateLimiter|express-rate-limit|rateLimit\(|limit_req"
    r"|throttle",
    re.IGNORECASE,
)
_SECURITY_HEADERS = re.compile(
    r"content-security-policy|x-content-type-options|helmet\(|secure_headers|SecurityHeaders",
    re.IGNORECASE,
)
_SECRET_DEFAULT = re.compile(
    r"""^\s*(?:\w*SECRET\w*|JWT_KEY)\s*(?::\s*str\s*)?=\s*(?:os\.(?:getenv|environ\.get)\(\s*["']\w+["']\s*,\s*)?["'][^"'\n]{6,}["']""",
    re.MULTILINE,
)
_PRODUCTION_GUARD = re.compile(
    r"production[\s\S]{0,400}?(?:raise|sys\.exit|ValueError|RuntimeError)"
    r"|(?:raise|ValueError)[\s\S]{0,200}?SECRET",
    re.IGNORECASE,
)
_LOCAL_TOKEN = re.compile(r"localStorage\.setItem\(\s*[^,)]*(?:token|jwt|auth)", re.IGNORECASE)


def _rule_hits(warnings: list[dict[str, Any]], rule: str) -> list[Evidence]:
    return [Evidence(w["file"], w.get("line")) for w in warnings if rule in w.get("rules", [])]


def _scalability(
    code: Code, gate: tuple[list[dict[str, Any]], list[dict[str, Any]]]
) -> list[Check]:
    checks: list[Check] = []
    _, warnings = gate
    dockerfiles = code.dockerfiles
    servers = [(p, t) for p, t in dockerfiles if re.search(r"uvicorn|gunicorn|hypercorn|daphne", t)]
    if servers:
        single = _rule_hits(warnings, "single_process_server")
        checks.append(
            _check(
                "workers",
                "scalability",
                "The API runs several processes",
                2,
                "fail" if single else "pass",
                "The API runs as one process" if single else "The API runs several workers",
                "Run gunicorn with uvicorn workers (WEB_CONCURRENCY), or uvicorn --workers",
                single,
            )
        )
    if dockerfiles:
        migrating = _rule_hits(warnings, "migrations_at_start")
        checks.append(
            _check(
                "migrations",
                "scalability",
                "Migrations are a release step",
                2,
                "fail" if migrating else "pass",
                "Every container start migrates the database: replicas race each other"
                if migrating
                else "Migrations do not run at container start",
                "Run migrations once per release (a one-off migrate service or job), not in the "
                "start command",
                migrating,
            )
        )
    in_process = _rule_hits(warnings, "background_tasks")
    queued = _any(_QUEUE, code.backend())
    if in_process or queued:
        checks.append(
            _check(
                "background_work",
                "scalability",
                "Slow work runs in a job queue",
                3,
                "fail" if in_process else "pass",
                "Work runs in FastAPI BackgroundTasks, inside the web process: lost on a restart "
                "and competing with requests"
                if in_process
                else "Slow work runs in a durable job queue",
                "Move AI calls, file processing, email and reports to a job queue (a worker "
                "process) and answer 202",
                in_process,
            )
        )
    backend = code.backend()
    uploads = _find(_UPLOADS, backend)
    if uploads:
        shared = _any(_SHARED_STORAGE, backend)
        checks.append(
            _check(
                "file_storage",
                "scalability",
                "Files are kept in shared storage",
                2,
                "pass" if shared else "warn",
                "Uploaded files go to S3-compatible storage"
                if shared
                else "Uploads go to the local disk: only one instance can serve them",
                "Store files through a storage interface with an S3-compatible backend",
                [] if shared else uploads,
            )
        )
    # Alembic's environment migrates on one short-lived connection: only the application's own
    # engines need a sized pool.
    runtime = [(p, t) for p, t in code.python if not _MIGRATIONS_DIR.search(p)]
    engines = _find(_ENGINE, runtime)
    if engines:
        pooled = _any(_POOL, runtime)
        checks.append(
            _check(
                "db_pool",
                "scalability",
                "The database pool is sized",
                1,
                "pass" if pooled else "warn",
                "The connection pool is configured"
                if pooled
                else "The connection pool keeps its defaults (5 + 10 per process)",
                "Configure pool_size and max_overflow from settings, sized to the processes",
                [] if pooled else engines[:1],
            )
        )
    return checks


_MIGRATIONS_DIR = re.compile(r"(?:^|/)(?:migrations|alembic)/")
_QUEUE = re.compile(
    r"\bcelery\b|from\s+rq\b|import\s+rq\b|\barq\b|dramatiq|\bhuey\b|bullmq|app\.modules\.jobs|@job\(",
    re.IGNORECASE,
)
_UPLOADS = re.compile(r"\bUploadFile\b|multer\(|formidable|request\.files\b|\bFileField\b")
_SHARED_STORAGE = re.compile(
    r"\bboto3\b|aioboto3|@aws-sdk/client-s3|\bminio\b|google\.cloud\s*import\s*storage|azure\.storage",
    re.IGNORECASE,
)
_ENGINE = re.compile(r"\bcreate_(?:async_)?engine\(")
_POOL = re.compile(r"\bpool_size\b")


def _performance(code: Code) -> list[Check]:
    checks: list[Check] = []
    python = code.python
    if code.has_python_backend:
        sliced = _find(_SLICE_PAGING, python)
        checks.append(
            _check(
                "db_paging",
                "performance",
                "Lists are paged in the database",
                3,
                "fail" if sliced else "pass",
                "Lists are loaded whole and sliced in Python"
                if sliced
                else "No list is paged in Python",
                "Page with LIMIT/OFFSET and one COUNT in SQL; never load every row to slice it",
                sliced,
            )
        )
        loops = _queries_in_loops(python)
        checks.append(
            _check(
                "n_plus_one",
                "performance",
                "No queries inside loops",
                2,
                "warn" if loops else "pass",
                f"A query per item (N+1) in {_n(len(loops), 'loop')}"
                if loops
                else "No query inside a loop",
                "Load related rows with a join, selectinload or one WHERE id IN (...); aggregate "
                "with GROUP BY",
                loops,
            )
        )
    if code.has_frontend:
        routed = _any(_ROUTES, code.markup)
        if routed:
            lazy = _any(_LAZY, code.markup)
            checks.append(
                _check(
                    "lazy_routes",
                    "performance",
                    "Pages load on demand",
                    1,
                    "pass" if lazy else "warn",
                    "Pages are code-split"
                    if lazy
                    else "Every page's code loads on the first visit",
                    "Load pages with React.lazy (or the kit's lazyPage) and heavy libraries only "
                    "where they are used",
                )
            )
        fan_out = _find(_FAN_OUT, code.markup)
        checks.append(
            _check(
                "fan_out",
                "performance",
                "No request per item",
                2,
                "warn" if fan_out else "pass",
                "A screen sends one request per item" if fan_out else "No per-item request fan-out",
                "Give the screen one endpoint that returns what it needs",
                fan_out,
            )
        )
    return checks


_SLICE_PAGING = re.compile(
    r"\[\s*\(?\s*(?:offset|skip|start|\(\s*page\s*-\s*1\s*\)\s*\*\s*\w+)\b[^\]\n]*:[^\]\n]*\]"
)
_ROUTES = re.compile(r"<Route\b|createBrowserRouter|defineFeature\(|routes\s*:\s*\[")
_LAZY = re.compile(r"\blazy\(|\blazyPage\(|import\(\s*['\"]\.")
_FAN_OUT = re.compile(
    r"Promise\.all\(\s*[\w.]+\.map\(\s*(?:async\s*)?\(?[\w\s,{}]*\)?\s*=>[\s\S]{0,200}?"
    r"(?:\bapi\.\w+\(|\bfetch\(|\baxios\.)"
)
_FOR = re.compile(r"^(?P<indent>[ \t]*)for\s+.+\s+in\s+.+:\s*$")
_QUERY = re.compile(r"\b(?:db|session)\.(?:scalars?|execute|query|get)\(")


def _queries_in_loops(python: list[tuple[str, str]]) -> list[Evidence]:
    found: list[Evidence] = []
    for path, text in python:
        lines = text.splitlines()
        for index, line in enumerate(lines):
            loop = _FOR.match(line)
            if loop is None:
                continue
            indent = len(loop.group("indent"))
            for body in lines[index + 1 : index + 5]:
                if body.strip() and len(body) - len(body.lstrip()) <= indent:
                    break
                if _QUERY.search(body):
                    found.append(Evidence(path, index + 1))
                    break
            if len(found) >= MAX_EVIDENCE:
                return found
    return found


def _observability(code: Code) -> list[Check]:
    if not code.has_backend:
        return []
    backend = code.backend()
    structured = _any(_STRUCTURED, backend)
    configured = _any(_LOGGING, backend)
    prints = _find(_PRINT, [(p, t) for p, t in code.python if not _SCRIPTS.search(p)])
    return [
        _check(
            "structured_logs",
            "observability",
            "Logs are structured",
            2,
            "pass" if structured else "warn" if configured else "fail",
            "Logs are JSON lines a collector can query"
            if structured
            else "Logs are plain text"
            if configured
            else "Logging is never configured",
            "Configure JSON logging (one object per line, with the request id) at startup",
        ),
        _check(
            "ready_endpoint",
            "observability",
            "A readiness check exists",
            1,
            "pass" if _any(_READY, backend) else "warn",
            "A readiness endpoint checks the dependencies"
            if _any(_READY, backend)
            else "No readiness endpoint for a load balancer",
            "Add GET /ready that checks the database (503 when it is unreachable)",
        ),
        _check(
            "request_ids",
            "observability",
            "Requests carry an id",
            1,
            "pass" if _any(_REQUEST_ID, backend) else "warn",
            "Each request has an id in its logs"
            if _any(_REQUEST_ID, backend)
            else "Logs cannot be tied to a request",
            "Set an X-Request-ID per request and add it to every log line",
        ),
        _check(
            "no_print",
            "observability",
            "No print statements",
            1,
            "warn" if prints else "pass",
            f"print() in {_n(len({e.file for e in prints}), 'file')}" if prints else "Logging only",
            "Use the module logger instead of print",
            prints,
        ),
    ]


_STRUCTURED = re.compile(
    r"JsonFormatter|json_formatter|pythonjsonlogger|\bstructlog\b|ecs_logging|\bpino\b|winston",
    re.IGNORECASE,
)
# Configured, not merely used: a getLogger() call alone logs nothing useful in production.
_LOGGING = re.compile(r"logging\.basicConfig|dictConfig|fileConfig|logging\.config\b")
_READY = re.compile(r"""["']/(?:ready|readyz|health/ready|healthz/ready)["']""")
_REQUEST_ID = re.compile(r"x-request-id|request_id|requestId|correlation_id", re.IGNORECASE)
_PRINT = re.compile(r"^\s*print\(", re.MULTILINE)


def _delivery(code: Code) -> list[Check]:
    checks: list[Check] = []
    ci = code.where(
        lambda p: (
            p.startswith(".github/workflows/")
            or p in {".gitlab-ci.yml", "azure-pipelines.yml", ".circleci/config.yml", "Jenkinsfile"}
        )
    )
    checks.append(
        _check(
            "ci",
            "delivery",
            "CI runs on every change",
            2,
            "pass" if ci else "fail",
            "A CI workflow runs the checks" if ci else "No CI pipeline",
            "Add a CI workflow: tests, lint, type checks, migrations and image builds",
        )
    )
    front = [(p, t) for p, t in code.dockerfiles if re.search(r"npm (?:run )?build|vite build", t)]
    if front:
        typed = any(re.search(r"\btsc\b|typecheck|vue-tsc", t) for _, t in front)
        checks.append(
            _check(
                "typecheck_build",
                "delivery",
                "The image build type-checks",
                1,
                "pass" if typed else "warn",
                "The web image type-checks before it builds"
                if typed
                else "Type errors reach the image",
                "Run the type check (tsc --noEmit) in the image build",
                [] if typed else [Evidence(front[0][0])],
            )
        )
    containers = [*code.dockerfiles, *code.compose]
    if containers:
        healthy = any(re.search(r"HEALTHCHECK|healthcheck:", t) for _, t in containers)
        checks.append(
            _check(
                "healthchecks",
                "delivery",
                "Containers have health checks",
                1,
                "pass" if healthy else "warn",
                "Containers report their health" if healthy else "No container health checks",
                "Add HEALTHCHECK to the images or healthcheck to the compose services",
            )
        )
    if code.nginx:
        zipped = any(re.search(r"^\s*gzip\s+on", t, re.MULTILINE) for _, t in code.nginx)
        checks.append(
            _check(
                "compression",
                "delivery",
                "Text is compressed",
                1,
                "pass" if zipped else "warn",
                "The web server compresses text" if zipped else "Responses are sent uncompressed",
                "Turn on gzip for text, JSON, CSS and JavaScript in the web server",
                [] if zipped else [Evidence(code.nginx[0][0])],
            )
        )
    return checks


def _count_status(count: int, enough: int) -> Status:
    return "pass" if count >= enough else "warn" if count else "fail"


def _testing(code: Code) -> list[Check]:
    checks: list[Check] = []
    if code.has_python_backend:
        backend_tests = [
            p
            for p in code.files
            if p.endswith(".py") and rules.is_test(p) and PurePosixPath(p).name != "conftest.py"
        ]
        checks.append(
            _check(
                "backend_tests",
                "testing",
                "The backend has tests",
                2,
                _count_status(len(backend_tests), 5),
                _n(len(backend_tests), "backend test file"),
                "Test every endpoint: success, validation, authorization and failure cases",
            )
        )
        api = any(p.startswith(("tests/api/", "tests/e2e/", "e2e/")) for p in code.files)
        checks.append(
            _check(
                "api_tests",
                "testing",
                "The running API is tested",
                1,
                "pass" if api else "warn",
                "Tests call the running API" if api else "No test calls the running API",
                "Add API tests against the started server (tests/api)",
            )
        )
    if code.has_frontend:
        frontend_tests = [
            p
            for p in code.files
            if rules.is_test(p) and PurePosixPath(p).suffix in {".ts", ".tsx", ".js", ".jsx"}
        ]
        checks.append(
            _check(
                "frontend_tests",
                "testing",
                "The frontend has tests",
                2,
                _count_status(len(frontend_tests), 5),
                _n(len(frontend_tests), "frontend test file"),
                "Test each screen's states: loading, empty, error and the main actions",
            )
        )
    return checks


def _types(code: Code) -> list[Check]:
    checks: list[Check] = []
    tsconfigs = code.where(lambda p: re.search(r"(?:^|/)tsconfig[\w.]*\.json$", p) is not None)
    if tsconfigs:
        strict = any(re.search(r'"strict"\s*:\s*true', t) for _, t in tsconfigs)
        checks.append(
            _check(
                "ts_strict",
                "types",
                "TypeScript is strict",
                2,
                "pass" if strict else "fail",
                "strict mode is on" if strict else "strict mode is off",
                'Set "strict": true in tsconfig.json and fix what it finds',
                [] if strict else [Evidence(tsconfigs[0][0])],
            )
        )
        anys = _find(_ANY, code.suffix(".ts", ".tsx"))
        count = sum(len(_ANY.findall(t)) for _, t in code.suffix(".ts", ".tsx"))
        checks.append(
            _check(
                "no_any",
                "types",
                "No any",
                1,
                "pass" if count <= 3 else "warn" if count <= 20 else "fail",
                f"{_n(count, 'use')} of any",
                "Replace any with the real types (or unknown and a check)",
                anys if count > 3 else [],
            )
        )
    if code.has_python_backend:
        checked = _any(_MYPY, code.where(lambda p: PurePosixPath(p).name in _PY_CONFIGS))
        checks.append(
            _check(
                "py_types",
                "types",
                "Python types are checked",
                1,
                "pass" if checked else "warn",
                "A type checker is configured" if checked else "No type checker is configured",
                "Configure mypy (or pyright) and run it in CI",
            )
        )
    return checks


_ANY = re.compile(r":\s*any\b|\bas\s+any\b|<any>")
_MYPY = re.compile(r"\[tool\.mypy\]|\[mypy\]|\"typeCheckingMode\"|\[tool\.pyright\]")
_PY_CONFIGS = frozenset({"pyproject.toml", "mypy.ini", "setup.cfg", "pyrightconfig.json"})


def _quality(code: Code) -> list[Check]:
    sources = code.suffix(*_CODE)
    if not sources:
        return []
    large = sorted(
        ((p, t.count("\n") + 1) for p, t in sources if t.count("\n") + 1 > LARGE_FILE_LINES),
        key=lambda item: -item[1],
    )
    linted: list[bool] = []
    if code.has_frontend:
        linted.append(
            any(
                re.search(r"(?:^|/)(?:eslint\.config\.\w+|\.eslintrc[\w.]*)$", p)
                for p in code.files
            )
        )
    if code.has_python_backend:
        linted.append(
            _any(
                re.compile(r"\[tool\.ruff|\[flake8\]|\[tool\.pylint"),
                code.where(
                    lambda p: (
                        PurePosixPath(p).name
                        in {"pyproject.toml", "setup.cfg", ".flake8", "ruff.toml"}
                    )
                ),
            )
            or any(PurePosixPath(p).name in {"ruff.toml", ".flake8"} for p in code.files)
        )
    checks = [
        _check(
            "file_size",
            "quality",
            "Files stay small",
            1,
            "warn" if large else "pass",
            f"{_n(len(large), 'file')} over {LARGE_FILE_LINES} lines"
            if large
            else "No oversized file",
            "Split large files by responsibility (components, services, helpers)",
            [Evidence(p) for p, _ in large],
        )
    ]
    if linted:
        checks.append(
            _check(
                "lint",
                "quality",
                "A linter is configured",
                1,
                "pass" if all(linted) else "warn",
                "Every part of the code has a linter"
                if all(linted)
                else "Part of the code has no linter",
                "Configure ESLint for the frontend and ruff for the backend, and run them in CI",
            )
        )
    return checks


def _accessibility(code: Code) -> list[Check]:
    # Templates only: an <img> inside a .ts string is not what a screen reader meets.
    markup = [(p, t) for p, t in code.suffix(*_TEMPLATES) if "<img" in t]
    if not markup:
        return []
    missing = _find(_IMG_NO_ALT, markup)
    return [
        _check(
            "img_alt",
            "accessibility",
            "Images have text alternatives",
            1,
            "warn" if missing else "pass",
            f"{_n(len(missing), 'image')} without alt" if missing else "Every image has alt text",
            'Give every image an alt text (alt="" for decoration)',
            missing,
        )
    ]


_IMG_NO_ALT = re.compile(r"<img\b(?![^>]*\balt\s*=)[^>]*>", re.IGNORECASE)
_TEMPLATES = (".tsx", ".jsx", ".vue", ".svelte", ".html")


def _docs(code: Code) -> list[Check]:
    readme = next((t for p, t in code.files.items() if p.lower() == "readme.md"), None)
    headings = len(re.findall(r"^#{1,3}\s", readme or "", re.MULTILINE))
    checks = [
        _check(
            "readme",
            "docs",
            "The README explains how to run it",
            1,
            "pass" if readme and headings >= 3 else "warn" if readme else "fail",
            "The README has setup and usage sections"
            if readme and headings >= 3
            else "The README is short"
            if readme
            else "There is no README",
            "Document what the application does, how to run it, configure it and test it",
        )
    ]
    if code.has_backend:
        example = any(PurePosixPath(p).name in {".env.example", ".env.sample"} for p in code.files)
        checks.append(
            _check(
                "env_example",
                "docs",
                "Settings are listed in .env.example",
                1,
                "pass" if example else "warn",
                "Every setting is listed" if example else "No .env.example",
                "List every environment variable in .env.example, without real values",
            )
        )
    return checks


# --- the scorecard ------------------------------------------------------------------------------


def _score(checks: list[Check]) -> float:
    total = sum(c.weight for c in checks)
    earned = sum(c.weight * VALUES[c.status] for c in checks)
    return round(10 * earned / total, 1) if total else 0.0


def assess(files: Mapping[str, bytes]) -> dict[str, Any]:
    """The scorecard of the files of a commit (path to bytes): every area with its checks."""
    code = _code(files)
    gate = security.scan_code(code.raw)
    checks = [
        *_security(code, gate),
        *_scalability(code, gate),
        *_performance(code),
        *_observability(code),
        *_delivery(code),
        *_testing(code),
        *_types(code),
        *_quality(code),
        *_accessibility(code),
        *_docs(code),
    ]
    areas: list[dict[str, Any]] = []
    for key, label in AREAS:
        mine = [c for c in checks if c.area == key]
        if mine:
            areas.append(
                {
                    "key": key,
                    "label": label,
                    "score": _score(mine),
                    "checks": [c.as_dict() for c in mine],
                }
            )
    overall = round(sum(a["score"] for a in areas) / len(areas), 1) if areas else 0.0
    return {
        "version": VERSION,
        "overall": overall,
        "areas": areas,
        "counts": {s: sum(1 for c in checks if c.status == s) for s in ("pass", "warn", "fail")},
        "files_assessed": len(code.files),
    }
