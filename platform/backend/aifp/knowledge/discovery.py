"""Project discovery for any stack (17 §4 phase 1, FR-EXT-06).

:func:`discover` reads the commit's file list (paths and sizes) and the text of its manifests,
and says what the application is made of: languages, the roots of its frontends and backends,
frameworks, package managers, build tools, databases and ORMs, third-party services,
authentication libraries, test frameworks, quality tools, CI, containers and its top-level
structure. Every finding names its evidence (``frontend/package.json: react``).

Only manifests and configuration are read, never source code, and ``.env`` files are never read:
example environment files (``.env.example``) give variable *names* only. Nothing is executed.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from aifp.analysis.source import SKIPPED_DIRS

# Directories of dependencies, builds and caches, counted but never analysed.
LEFT_OUT_DIRS = SKIPPED_DIRS | {
    "bower_components",
    ".turbo",
    ".parcel-cache",
    ".ruff_cache",
    ".svelte-kit",
    ".angular",
    ".expo",
    ".dart_tool",
    ".cache",
    "Pods",
}
MAX_MANIFEST_DEPTH = 5
MAX_LISTED = 60
MAX_TOP_DIRS = 30
MAX_ENV_KEYS = 80

LANGUAGES: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".mts": "TypeScript",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".php": "PHP",
    ".cs": "C#",
    ".cshtml": "Razor",
    ".razor": "Razor",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".scala": "Scala",
    ".go": "Go",
    ".rb": "Ruby",
    ".erb": "Ruby",
    ".rs": "Rust",
    ".swift": "Swift",
    ".dart": "Dart",
    ".ex": "Elixir",
    ".exs": "Elixir",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "Sass",
    ".sass": "Sass",
    ".less": "Less",
    ".sql": "SQL",
    ".sh": "Shell",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".hpp": "C++",
    ".m": "Objective-C",
}

Rule = tuple[str, str]  # (name, layer or kind)

# Dependency name (lower case) → framework and layer, per ecosystem.
FRAMEWORKS: dict[str, dict[str, Rule]] = {
    "npm": {
        "react": ("React", "frontend"),
        "next": ("Next.js", "frontend"),
        "vue": ("Vue", "frontend"),
        "nuxt": ("Nuxt", "frontend"),
        "@angular/core": ("Angular", "frontend"),
        "svelte": ("Svelte", "frontend"),
        "@sveltejs/kit": ("SvelteKit", "frontend"),
        "solid-js": ("Solid", "frontend"),
        "@remix-run/react": ("Remix", "frontend"),
        "astro": ("Astro", "frontend"),
        "preact": ("Preact", "frontend"),
        "react-native": ("React Native", "mobile"),
        "expo": ("Expo", "mobile"),
        "electron": ("Electron", "desktop"),
        "express": ("Express", "backend"),
        "@nestjs/core": ("NestJS", "backend"),
        "fastify": ("Fastify", "backend"),
        "koa": ("Koa", "backend"),
        "@hapi/hapi": ("hapi", "backend"),
        "@adonisjs/core": ("AdonisJS", "backend"),
        "hono": ("Hono", "backend"),
    },
    "pypi": {
        "fastapi": ("FastAPI", "backend"),
        "django": ("Django", "backend"),
        "flask": ("Flask", "backend"),
        "starlette": ("Starlette", "backend"),
        "tornado": ("Tornado", "backend"),
        "aiohttp": ("aiohttp", "backend"),
        "sanic": ("Sanic", "backend"),
        "litestar": ("Litestar", "backend"),
        "djangorestframework": ("Django REST framework", "backend"),
        "streamlit": ("Streamlit", "frontend"),
    },
    "composer": {
        "laravel/framework": ("Laravel", "backend"),
        "symfony/framework-bundle": ("Symfony", "backend"),
        "slim/slim": ("Slim", "backend"),
        "cakephp/cakephp": ("CakePHP", "backend"),
        "yiisoft/yii2": ("Yii", "backend"),
        "codeigniter4/framework": ("CodeIgniter", "backend"),
        "livewire/livewire": ("Livewire", "frontend"),
        "inertiajs/inertia-laravel": ("Inertia", "frontend"),
    },
    "nuget": {
        "microsoft.aspnetcore.app": ("ASP.NET Core", "backend"),
        "microsoft.aspnetcore.components.webassembly": ("Blazor", "frontend"),
    },
    "maven": {
        "spring-boot-starter-web": ("Spring Boot", "backend"),
        "spring-boot-starter-webflux": ("Spring Boot", "backend"),
        "spring-boot-starter": ("Spring Boot", "backend"),
        "quarkus-core": ("Quarkus", "backend"),
        "micronaut-http": ("Micronaut", "backend"),
    },
    "go": {
        "github.com/gin-gonic/gin": ("Gin", "backend"),
        "github.com/labstack/echo/v4": ("Echo", "backend"),
        "github.com/gofiber/fiber/v2": ("Fiber", "backend"),
        "github.com/go-chi/chi/v5": ("chi", "backend"),
        "github.com/gorilla/mux": ("Gorilla", "backend"),
    },
    "rubygems": {
        "rails": ("Rails", "backend"),
        "sinatra": ("Sinatra", "backend"),
        "hanami": ("Hanami", "backend"),
    },
    "cargo": {
        "actix-web": ("Actix Web", "backend"),
        "axum": ("Axum", "backend"),
        "rocket": ("Rocket", "backend"),
    },
    "pub": {"flutter": ("Flutter", "mobile")},
}

DATABASES: dict[str, str] = {
    "pg": "PostgreSQL",
    "postgres": "PostgreSQL",
    "psycopg": "PostgreSQL",
    "psycopg2": "PostgreSQL",
    "psycopg2-binary": "PostgreSQL",
    "asyncpg": "PostgreSQL",
    "npgsql": "PostgreSQL",
    "npgsql.entityframeworkcore.postgresql": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "github.com/lib/pq": "PostgreSQL",
    "github.com/jackc/pgx/v5": "PostgreSQL",
    "mysql": "MySQL",
    "mysql2": "MySQL",
    "pymysql": "MySQL",
    "mysqlclient": "MySQL",
    "mysql-connector-j": "MySQL",
    "mysql-connector-java": "MySQL",
    "mysql.data": "MySQL",
    "pomelo.entityframeworkcore.mysql": "MySQL",
    "github.com/go-sql-driver/mysql": "MySQL",
    "mariadb": "MariaDB",
    "sqlite3": "SQLite",
    "better-sqlite3": "SQLite",
    "aiosqlite": "SQLite",
    "microsoft.entityframeworkcore.sqlite": "SQLite",
    "sqlite-jdbc": "SQLite",
    "mongodb": "MongoDB",
    "mongoose": "MongoDB",
    "pymongo": "MongoDB",
    "motor": "MongoDB",
    "mongodb.driver": "MongoDB",
    "spring-boot-starter-data-mongodb": "MongoDB",
    "redis": "Redis",
    "ioredis": "Redis",
    "stackexchange.redis": "Redis",
    "predis/predis": "Redis",
    "spring-boot-starter-data-redis": "Redis",
    "mssql": "SQL Server",
    "tedious": "SQL Server",
    "pyodbc": "SQL Server",
    "microsoft.entityframeworkcore.sqlserver": "SQL Server",
    "mssql-jdbc": "SQL Server",
    "oracledb": "Oracle",
    "cx_oracle": "Oracle",
    "ojdbc8": "Oracle",
    "ojdbc11": "Oracle",
    "@elastic/elasticsearch": "Elasticsearch",
    "elasticsearch": "Elasticsearch",
    "cassandra-driver": "Cassandra",
    "neo4j-driver": "Neo4j",
    "neo4j": "Neo4j",
    "@supabase/supabase-js": "Supabase (PostgreSQL)",
    "firebase-admin": "Firestore",
    "h2": "H2",
    "com.h2database": "H2",
}

ORMS: dict[str, str] = {
    "@prisma/client": "Prisma",
    "prisma": "Prisma",
    "typeorm": "TypeORM",
    "sequelize": "Sequelize",
    "knex": "Knex",
    "drizzle-orm": "Drizzle",
    "@mikro-orm/core": "MikroORM",
    "mongoose": "Mongoose",
    "objection": "Objection",
    "sqlalchemy": "SQLAlchemy",
    "sqlmodel": "SQLModel",
    "tortoise-orm": "Tortoise ORM",
    "peewee": "Peewee",
    "django": "Django ORM",
    "alembic": "Alembic (migrations)",
    "flask-migrate": "Flask-Migrate (migrations)",
    "doctrine/orm": "Doctrine",
    "laravel/framework": "Eloquent",
    "microsoft.entityframeworkcore": "Entity Framework Core",
    "dapper": "Dapper",
    "spring-boot-starter-data-jpa": "JPA / Hibernate",
    "hibernate-core": "Hibernate",
    "mybatis": "MyBatis",
    "flyway-core": "Flyway (migrations)",
    "liquibase-core": "Liquibase (migrations)",
    "gorm.io/gorm": "GORM",
    "activerecord": "Active Record",
    "diesel": "Diesel",
}

# Dependency → (service, kind). Prefix rules end with "*".
SERVICES: dict[str, Rule] = {
    "stripe": ("Stripe", "payments"),
    "@stripe/stripe-js": ("Stripe", "payments"),
    "stripe/stripe-php": ("Stripe", "payments"),
    "stripe.net": ("Stripe", "payments"),
    "stripe-java": ("Stripe", "payments"),
    "paypal*": ("PayPal", "payments"),
    "@paypal*": ("PayPal", "payments"),
    "razorpay": ("Razorpay", "payments"),
    "braintree": ("Braintree", "payments"),
    "twilio": ("Twilio", "messaging"),
    "@sendgrid/mail": ("SendGrid", "email"),
    "sendgrid": ("SendGrid", "email"),
    "nodemailer": ("SMTP email", "email"),
    "mailgun.js": ("Mailgun", "email"),
    "postmark": ("Postmark", "email"),
    "resend": ("Resend", "email"),
    "@aws-sdk/*": ("AWS", "cloud"),
    "aws-sdk": ("AWS", "cloud"),
    "boto3": ("AWS", "cloud"),
    "awssdk.*": ("AWS", "cloud"),
    "aws/aws-sdk-php": ("AWS", "cloud"),
    "@azure/*": ("Azure", "cloud"),
    "azure.*": ("Azure", "cloud"),
    "azure-*": ("Azure", "cloud"),
    "@google-cloud/*": ("Google Cloud", "cloud"),
    "google-cloud-*": ("Google Cloud", "cloud"),
    "firebase": ("Firebase", "cloud"),
    "firebase-admin": ("Firebase", "cloud"),
    "@sentry/*": ("Sentry", "monitoring"),
    "sentry-sdk": ("Sentry", "monitoring"),
    "sentry/sentry-laravel": ("Sentry", "monitoring"),
    "sentry.aspnetcore": ("Sentry", "monitoring"),
    "dd-trace": ("Datadog", "monitoring"),
    "newrelic": ("New Relic", "monitoring"),
    "@opentelemetry/*": ("OpenTelemetry", "monitoring"),
    "opentelemetry-*": ("OpenTelemetry", "monitoring"),
    "auth0": ("Auth0", "identity"),
    "@auth0/*": ("Auth0", "identity"),
    "@okta/*": ("Okta", "identity"),
    "@clerk/*": ("Clerk", "identity"),
    "keycloak-js": ("Keycloak", "identity"),
    "@supabase/supabase-js": ("Supabase", "cloud"),
    "openai": ("OpenAI", "ai"),
    "@anthropic-ai/sdk": ("Anthropic", "ai"),
    "anthropic": ("Anthropic", "ai"),
    "pusher": ("Pusher", "realtime"),
    "pusher-js": ("Pusher", "realtime"),
    "socket.io": ("Socket.IO", "realtime"),
    "algoliasearch": ("Algolia", "search"),
    "meilisearch": ("Meilisearch", "search"),
    "cloudinary": ("Cloudinary", "media"),
    "@segment/*": ("Segment", "analytics"),
    "mixpanel": ("Mixpanel", "analytics"),
    "posthog-js": ("PostHog", "analytics"),
    "launchdarkly-*": ("LaunchDarkly", "feature flags"),
    "celery": ("Celery", "jobs"),
    "bullmq": ("BullMQ", "jobs"),
    "bull": ("Bull", "jobs"),
    "rq": ("RQ", "jobs"),
    "hangfire*": ("Hangfire", "jobs"),
    "amqplib": ("RabbitMQ", "messaging"),
    "pika": ("RabbitMQ", "messaging"),
    "kafkajs": ("Kafka", "messaging"),
    "kafka-python": ("Kafka", "messaging"),
    "spring-kafka": ("Kafka", "messaging"),
    "minio": ("MinIO", "storage"),
    "league/flysystem-aws-s3-v3": ("AWS S3", "storage"),
}

ENV_SERVICES: dict[str, Rule] = {
    "STRIPE_": ("Stripe", "payments"),
    "PAYPAL_": ("PayPal", "payments"),
    "RAZORPAY_": ("Razorpay", "payments"),
    "TWILIO_": ("Twilio", "messaging"),
    "SENDGRID_": ("SendGrid", "email"),
    "MAILGUN_": ("Mailgun", "email"),
    "MAIL_": ("SMTP email", "email"),
    "SMTP_": ("SMTP email", "email"),
    "AWS_": ("AWS", "cloud"),
    "S3_": ("AWS S3", "storage"),
    "AZURE_": ("Azure", "cloud"),
    "GOOGLE_": ("Google", "cloud"),
    "FIREBASE_": ("Firebase", "cloud"),
    "SENTRY_": ("Sentry", "monitoring"),
    "AUTH0_": ("Auth0", "identity"),
    "OKTA_": ("Okta", "identity"),
    "SLACK_": ("Slack", "messaging"),
    "OPENAI_": ("OpenAI", "ai"),
    "ANTHROPIC_": ("Anthropic", "ai"),
    "PUSHER_": ("Pusher", "realtime"),
    "ALGOLIA_": ("Algolia", "search"),
    "CLOUDINARY_": ("Cloudinary", "media"),
    "REDIS_": ("Redis", "cache"),
}

AUTH: dict[str, str] = {
    "passport": "Passport.js",
    "next-auth": "NextAuth.js",
    "@auth/core": "Auth.js",
    "jsonwebtoken": "JWT (jsonwebtoken)",
    "jose": "JWT (jose)",
    "express-session": "Sessions",
    "bcrypt": "bcrypt password hashing",
    "bcryptjs": "bcrypt password hashing",
    "argon2": "Argon2 password hashing",
    "laravel/sanctum": "Laravel Sanctum",
    "laravel/passport": "Laravel Passport",
    "laravel/breeze": "Laravel Breeze",
    "laravel/fortify": "Laravel Fortify",
    "spatie/laravel-permission": "Spatie roles and permissions",
    "djangorestframework-simplejwt": "Simple JWT",
    "django-allauth": "django-allauth",
    "python-jose": "JWT (python-jose)",
    "pyjwt": "JWT (PyJWT)",
    "authlib": "Authlib",
    "flask-login": "Flask-Login",
    "flask-jwt-extended": "Flask-JWT-Extended",
    "fastapi-users": "FastAPI Users",
    "passlib": "passlib password hashing",
    "microsoft.aspnetcore.authentication.jwtbearer": "JWT bearer (ASP.NET Core)",
    "microsoft.aspnetcore.identity.entityframeworkcore": "ASP.NET Core Identity",
    "spring-boot-starter-security": "Spring Security",
    "spring-boot-starter-oauth2-resource-server": "OAuth2 resource server (Spring)",
    "devise": "Devise",
    "casl": "CASL permissions",
    "@casl/ability": "CASL permissions",
}

TESTS: dict[str, str] = {
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
    "@playwright/test": "Playwright",
    "cypress": "Cypress",
    "@testing-library/react": "Testing Library",
    "supertest": "Supertest",
    "karma": "Karma",
    "pytest": "pytest",
    "pytest-django": "pytest-django",
    "hypothesis": "Hypothesis",
    "phpunit/phpunit": "PHPUnit",
    "pestphp/pest": "Pest",
    "xunit": "xUnit",
    "nunit": "NUnit",
    "mstest.testframework": "MSTest",
    "spring-boot-starter-test": "JUnit (Spring Boot Test)",
    "junit-jupiter": "JUnit 5",
    "junit": "JUnit",
    "rspec": "RSpec",
    "rspec-rails": "RSpec",
    "minitest": "Minitest",
}

QUALITY: dict[str, str] = {
    "eslint": "ESLint",
    "prettier": "Prettier",
    "stylelint": "Stylelint",
    "typescript": "TypeScript",
    "@biomejs/biome": "Biome",
    "ruff": "Ruff",
    "black": "Black",
    "flake8": "Flake8",
    "mypy": "mypy",
    "pylint": "Pylint",
    "isort": "isort",
    "phpstan/phpstan": "PHPStan",
    "laravel/pint": "Pint",
    "friendsofphp/php-cs-fixer": "PHP CS Fixer",
    "squizlabs/php_codesniffer": "PHP_CodeSniffer",
    "stylecop.analyzers": "StyleCop",
    "rubocop": "RuboCop",
    "checkstyle": "Checkstyle",
    "spotless-maven-plugin": "Spotless",
}

BUILD_FILES: dict[str, str] = {
    "vite.config.ts": "Vite",
    "vite.config.js": "Vite",
    "vite.config.mjs": "Vite",
    "webpack.config.js": "webpack",
    "next.config.js": "Next.js build",
    "next.config.mjs": "Next.js build",
    "next.config.ts": "Next.js build",
    "angular.json": "Angular CLI",
    "turbo.json": "Turborepo",
    "nx.json": "Nx",
    "lerna.json": "Lerna",
    "rollup.config.js": "Rollup",
    "Makefile": "Make",
    "justfile": "just",
    "Justfile": "just",
    "Taskfile.yml": "Task",
    "pom.xml": "Maven",
    "build.gradle": "Gradle",
    "build.gradle.kts": "Gradle",
    "mvnw": "Maven wrapper",
    "gradlew": "Gradle wrapper",
    "artisan": "Laravel Artisan",
    "manage.py": "Django manage.py",
}
BUILD_DEPS: dict[str, str] = {
    "vite": "Vite",
    "webpack": "webpack",
    "parcel": "Parcel",
    "esbuild": "esbuild",
    "rollup": "Rollup",
    "@angular/cli": "Angular CLI",
    "laravel-mix": "Laravel Mix",
    "turbo": "Turborepo",
    "nx": "Nx",
    "tsup": "tsup",
    "babel-loader": "Babel",
}

CI_FILES = {
    ".gitlab-ci.yml": "GitLab CI",
    "azure-pipelines.yml": "Azure Pipelines",
    "Jenkinsfile": "Jenkins",
    "bitbucket-pipelines.yml": "Bitbucket Pipelines",
    ".travis.yml": "Travis CI",
}
COMPOSE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
COMPOSE_IMAGES = {
    "postgres": "PostgreSQL",
    "postgis": "PostgreSQL",
    "mysql": "MySQL",
    "mariadb": "MariaDB",
    "mongo": "MongoDB",
    "redis": "Redis",
    "rabbitmq": "RabbitMQ",
    "elasticsearch": "Elasticsearch",
    "opensearch": "OpenSearch",
    "minio": "MinIO",
    "kafka": "Kafka",
    "mcr.microsoft.com/mssql": "SQL Server",
    "memcached": "Memcached",
    "mailhog": "MailHog",
    "mailpit": "Mailpit",
    "keycloak": "Keycloak",
}
LOCKFILES = {
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "yarn.lock": "yarn",
    "pnpm-lock.yaml": "pnpm",
    "bun.lockb": "bun",
    "bun.lock": "bun",
    "poetry.lock": "Poetry",
    "uv.lock": "uv",
    "Pipfile.lock": "Pipenv",
    "composer.lock": "Composer",
    "packages.lock.json": "NuGet",
    "Gemfile.lock": "Bundler",
    "Cargo.lock": "Cargo",
    "go.sum": "Go modules",
    "pubspec.lock": "pub",
}
MANIFESTS = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "Pipfile",
        "setup.py",
        "composer.json",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "go.mod",
        "Gemfile",
        "Cargo.toml",
        "pubspec.yaml",
    }
)
ENV_EXAMPLES = frozenset({".env.example", ".env.sample", ".env.dist", ".env.template"})

_VERSION = re.compile(r"^[\w.^~<>=*|@ -]{1,40}$")
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*([^;#]*)")
_PACKAGE_REF = re.compile(r'<PackageReference\s+Include="([^"]+)"(?:\s+Version="([^"]+)")?', re.I)
_WEB_SDK = re.compile(r'<Project\s+Sdk="Microsoft\.NET\.Sdk\.(Web|BlazorWebAssembly)"', re.I)
_POM_DEP = re.compile(
    r"<dependency>\s*<groupId>([^<]+)</groupId>\s*<artifactId>([^<]+)</artifactId>"
    r"(?:\s*<version>([^<]+)</version>)?",
    re.S,
)
_POM_PARENT = re.compile(r"<parent>.*?<artifactId>([^<]+)</artifactId>.*?</parent>", re.S)
_GRADLE_DEP = re.compile(
    r"""(?:implementation|api|compileOnly|runtimeOnly|testImplementation)\s*\(?\s*["']([^:"']+):([^:"']+)(?::([^"']+))?["']"""
)
_GO_REQUIRE = re.compile(
    r"^\s*(?:require\s+)?([a-z0-9][\w.\-/]*\.[a-z]{2,}/[\w.\-/]+)\s+(v[\w.\-+]+)", re.M
)
_GEM = re.compile(r"""^\s*gem\s+["']([\w\-]+)["'](?:\s*,\s*["']([^"']+)["'])?""", re.M)
_ENV_KEY = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]{1,80})\s*=", re.M)
_COMPOSE_SERVICE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$", re.M)
_COMPOSE_IMAGE = re.compile(r"^\s{4,}image:\s*['\"]?([^\s'\"]+)", re.M)


@dataclass(frozen=True, slots=True)
class Dependency:
    ecosystem: str
    name: str
    version: str | None
    manifest: str
    dev: bool = False


def _left_out(path: str) -> str | None:
    """The dependency, build or cache directory ``path`` sits in, if any."""
    for part in PurePosixPath(path).parts[:-1]:
        if part in LEFT_OUT_DIRS:
            return part
    return None


def _clean_version(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and _VERSION.match(value) else None


# --- manifests ------------------------------------------------------------------------------


def _package_json(path: str, text: str) -> list[Dependency]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    deps: list[Dependency] = []
    for section, dev in (
        ("dependencies", False),
        ("devDependencies", True),
        ("peerDependencies", False),
    ):
        block = data.get(section)
        if isinstance(block, dict):
            deps += [
                Dependency("npm", str(n).lower(), _clean_version(v), path, dev)
                for n, v in block.items()
            ]
    return deps


def _requirements(path: str, text: str) -> list[Dependency]:
    deps = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith(("#", "-")):
            continue
        match = _REQUIREMENT.match(line)
        if match:
            deps.append(
                Dependency("pypi", match.group(1).lower(), _clean_version(match.group(3)), path)
            )
    return deps


def _pyproject(path: str, text: str) -> list[Dependency]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    names: list[tuple[str, bool]] = []
    project = data.get("project") or {}
    names += [(str(d), False) for d in project.get("dependencies") or []]
    for group in (project.get("optional-dependencies") or {}).values():
        names += [(str(d), True) for d in group or []]
    for group in (data.get("dependency-groups") or {}).values():
        names += [(str(d), True) for d in group or [] if isinstance(d, str)]
    poetry = (data.get("tool") or {}).get("poetry") or {}
    names += [(str(n), False) for n in (poetry.get("dependencies") or {}) if n != "python"]
    names += [(str(n), True) for n in (poetry.get("dev-dependencies") or {})]
    deps = []
    for spec, dev in names:
        match = _REQUIREMENT.match(spec)
        if match:
            name = match.group(1).lower()
            deps.append(Dependency("pypi", name, _clean_version(match.group(3)), path, dev))
    return deps


def _composer(path: str, text: str) -> list[Dependency]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    deps: list[Dependency] = []
    for section, dev in (("require", False), ("require-dev", True)):
        block = data.get(section) if isinstance(data, dict) else None
        if isinstance(block, dict):
            deps += [
                Dependency("composer", str(n).lower(), _clean_version(v), path, dev)
                for n, v in block.items()
                if "/" in str(n)
            ]
    return deps


def _csproj(path: str, text: str) -> list[Dependency]:
    deps = [
        Dependency("nuget", m.group(1).lower(), _clean_version(m.group(2)), path)
        for m in _PACKAGE_REF.finditer(text)
    ]
    sdk = _WEB_SDK.search(text)
    if sdk:
        name = (
            "microsoft.aspnetcore.components.webassembly"
            if sdk.group(1).lower().startswith("blazor")
            else "microsoft.aspnetcore.app"
        )
        deps.append(Dependency("nuget", name, None, path))
    return deps


def _pom(path: str, text: str) -> list[Dependency]:
    deps = [
        Dependency("maven", m.group(2).strip().lower(), _clean_version(m.group(3)), path)
        for m in _POM_DEP.finditer(text)
    ]
    parent = _POM_PARENT.search(text)
    if parent and parent.group(1).strip() == "spring-boot-starter-parent":
        deps.append(Dependency("maven", "spring-boot-starter", None, path))
    return deps


def _gradle(path: str, text: str) -> list[Dependency]:
    return [
        Dependency("maven", m.group(2).lower(), _clean_version(m.group(3)), path)
        for m in _GRADLE_DEP.finditer(text)
    ]


def _go_mod(path: str, text: str) -> list[Dependency]:
    return [
        Dependency("go", m.group(1).lower(), _clean_version(m.group(2)), path)
        for m in _GO_REQUIRE.finditer(text)
    ]


def _gemfile(path: str, text: str) -> list[Dependency]:
    return [
        Dependency("rubygems", m.group(1).lower(), _clean_version(m.group(2)), path)
        for m in _GEM.finditer(text)
    ]


def _cargo(path: str, text: str) -> list[Dependency]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    deps: list[Dependency] = []
    for section, dev in (("dependencies", False), ("dev-dependencies", True)):
        for name, spec in (data.get(section) or {}).items():
            version = spec if isinstance(spec, str) else (spec or {}).get("version")
            deps.append(Dependency("cargo", str(name).lower(), _clean_version(version), path, dev))
    return deps


def _pubspec(path: str, text: str) -> list[Dependency]:
    deps = []
    section = None
    for line in text.splitlines():
        if re.match(r"^(dependencies|dev_dependencies):\s*$", line):
            section = line.split(":")[0]
            continue
        if line and not line.startswith(" "):
            section = None
        match = re.match(r"^  ([a-z_][a-z0-9_]*):", line)
        if section and match:
            deps.append(
                Dependency("pub", match.group(1), None, path, section == "dev_dependencies")
            )
    return deps


PARSERS: dict[str, Callable[[str, str], list[Dependency]]] = {
    "package.json": _package_json,
    "requirements.txt": _requirements,
    "pyproject.toml": _pyproject,
    "composer.json": _composer,
    "pom.xml": _pom,
    "build.gradle": _gradle,
    "build.gradle.kts": _gradle,
    "go.mod": _go_mod,
    "Gemfile": _gemfile,
    "Cargo.toml": _cargo,
    "pubspec.yaml": _pubspec,
}


def parse_manifest(path: str, text: str) -> list[Dependency]:
    name = PurePosixPath(path).name
    if name.endswith(".csproj"):
        return _csproj(path, text)
    if name.startswith("requirements") and name.endswith(".txt"):
        return _requirements(path, text)
    parser = PARSERS.get(name)
    return parser(path, text) if parser else []


def is_manifest(path: str) -> bool:
    name = PurePosixPath(path).name
    return (
        name in MANIFESTS
        or name.endswith(".csproj")
        or (name.startswith("requirements") and name.endswith(".txt"))
    )


def wanted(path: str) -> bool:
    """Files discovery reads: manifests, lockfiles' names suffice (never read), compose files,
    example environment files and CI definitions. Never ``.env`` itself."""
    pure = PurePosixPath(path)
    if _left_out(path) or len(pure.parts) > MAX_MANIFEST_DEPTH + 1:
        return False
    return (
        is_manifest(path)
        or pure.name in COMPOSE_NAMES
        or pure.name in ENV_EXAMPLES
        or pure.name in TASK_FILES
    )


TASK_FILES = frozenset({"Makefile", "makefile", "justfile", "Justfile"})
MIGRATION_PARTS = frozenset({"migrations", "Migrations", "migrate", "migration", "changelog"})
_TARGET = re.compile(r"^([A-Za-z][\w.-]*)\s*:(?!=)", re.M)


def _scripts(manifests: Iterable[str], read: Callable[[str], str | None]) -> list[dict[str, Any]]:
    """The commands a project declares: package.json and composer.json scripts, Make and just
    targets. Names only; a script's body is not run or shown."""
    out: list[dict[str, Any]] = []
    for path in manifests:
        name = PurePosixPath(path).name
        if name not in {"package.json", "composer.json"} and name not in TASK_FILES:
            continue
        text = read(path) or ""
        if name in TASK_FILES:
            targets = [t for t in dict.fromkeys(_TARGET.findall(text)) if not t.startswith(".")]
            if targets:
                out.append(
                    {
                        "file": path,
                        "runner": "make" if "akefile" in name else "just",
                        "names": targets[:30],
                    }
                )
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if isinstance(scripts, dict) and scripts:
            runner = "npm" if name == "package.json" else "composer"
            out.append({"file": path, "runner": runner, "names": [str(k) for k in scripts][:30]})
    return out


def _migrations(paths: Iterable[str]) -> list[dict[str, Any]]:
    """Directories holding schema migrations, with their file counts."""
    found: Counter[str] = Counter()
    for path in paths:
        parts = PurePosixPath(path).parts
        for i, part in enumerate(parts[:-1]):
            if part in MIGRATION_PARTS or (part == "versions" and i and parts[i - 1] == "alembic"):
                found["/".join(parts[: i + 1])] += 1
                break
    return [{"path": p, "files": n} for p, n in sorted(found.items())][:20]


# --- matching -------------------------------------------------------------------------------


def _match(table: Mapping[str, Any], name: str) -> Any:
    if name in table:
        return table[name]
    for key, value in table.items():
        if key.endswith("*") and name.startswith(key[:-1]):
            return value
    return None


def _evidence(dep: Dependency) -> str:
    return f"{dep.manifest}: {dep.name}" + (f" {dep.version}" if dep.version else "")


def _dedupe(items: Iterable[dict[str, Any]], key: str = "name") -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for item in items:
        current = seen.get(item[key])
        if current is None:
            seen[item[key]] = {**item, "evidence": [item["evidence"]]}
        elif item["evidence"] not in current["evidence"] and len(current["evidence"]) < 5:
            current["evidence"].append(item["evidence"])
    return list(seen.values())


def _root_of(path: str) -> str:
    parent = str(PurePosixPath(path).parent)
    return "" if parent == "." else parent


# --- discovery ------------------------------------------------------------------------------


def discover(files: Iterable[tuple[str, int]], read: Callable[[str], str | None]) -> dict[str, Any]:
    """What the application is made of. ``files``: every file of the commit with its size;
    ``read``: the text of a file :func:`wanted` chose, or None."""
    listing = sorted(files)
    kept: list[tuple[str, int]] = []
    left_out: Counter[str] = Counter()
    for path, size in listing:
        skipped = _left_out(path)
        if skipped:
            left_out[skipped] += 1
        else:
            kept.append((path, size))
    names = {PurePosixPath(p).name: p for p, _ in kept}
    paths = {p for p, _ in kept}

    # Languages by bytes of source.
    by_language: dict[str, list[int]] = {}
    for path, size in kept:
        suffix = PurePosixPath(path).suffix.lower()
        language = LANGUAGES.get(suffix)
        if language:
            entry = by_language.setdefault(language, [0, 0])
            entry[0] += 1
            entry[1] += size
    total = sum(b for _, b in by_language.values()) or 1
    languages = [
        {"name": n, "files": f, "bytes": b, "share": round(100 * b / total, 1)}
        for n, (f, b) in sorted(by_language.items(), key=lambda kv: (-kv[1][1], kv[0]))
    ]

    # Manifests and their dependencies.
    deps: list[Dependency] = []
    manifests: list[str] = []
    for path, _ in kept:
        if is_manifest(path) and len(PurePosixPath(path).parts) <= MAX_MANIFEST_DEPTH + 1:
            text = read(path)
            if text is None:
                continue
            manifests.append(path)
            deps += parse_manifest(path, text)

    frameworks, databases, orms, services, auth, tests, quality, build = ([] for _ in range(8))
    for dep in deps:
        evidence = _evidence(dep)
        if (rule := _match(FRAMEWORKS.get(dep.ecosystem, {}), dep.name)) and not dep.dev:
            frameworks.append(
                {
                    "name": rule[0],
                    "layer": rule[1],
                    "version": dep.version,
                    "root": _root_of(dep.manifest),
                    "evidence": evidence,
                }
            )
        if (db := DATABASES.get(dep.name)) and not dep.dev:
            databases.append({"name": db, "evidence": evidence})
        if orm := ORMS.get(dep.name):
            orms.append({"name": orm, "evidence": evidence})
        if (service := _match(SERVICES, dep.name)) and not dep.dev:
            services.append({"name": service[0], "kind": service[1], "evidence": evidence})
        if name := AUTH.get(dep.name):
            auth.append({"name": name, "evidence": evidence})
        if name := TESTS.get(dep.name):
            tests.append({"name": name, "evidence": evidence})
        if name := QUALITY.get(dep.name):
            quality.append({"name": name, "evidence": evidence})
        if name := BUILD_DEPS.get(dep.name):
            build.append({"name": name, "evidence": evidence})

    for path in sorted(paths):
        name = PurePosixPath(path).name
        if name in BUILD_FILES and len(PurePosixPath(path).parts) <= 3:
            build.append({"name": BUILD_FILES[name], "evidence": path})
        if name.endswith("_test.go"):
            tests.append({"name": "go test", "evidence": path})
    for config, label in (
        ("ruff.toml", "Ruff"),
        (".eslintrc.json", "ESLint"),
        ("eslint.config.js", "ESLint"),
        (".prettierrc", "Prettier"),
        ("phpstan.neon", "PHPStan"),
        ("pint.json", "Pint"),
        (".editorconfig", "EditorConfig"),
        ("tsconfig.json", "TypeScript"),
        ("phpunit.xml", "PHPUnit"),
        ("pytest.ini", "pytest"),
        ("jest.config.js", "Jest"),
        ("vitest.config.ts", "Vitest"),
        ("playwright.config.ts", "Playwright"),
        ("cypress.config.ts", "Cypress"),
        (".rubocop.yml", "RuboCop"),
    ):
        if config in names:
            target = (
                tests
                if label in {"PHPUnit", "pytest", "Jest", "Vitest", "Playwright", "Cypress"}
                else quality
            )
            target.append({"name": label, "evidence": names[config]})

    # Example environment files: names only. Their variables hint at services and databases.
    env_keys: list[str] = []
    for path in sorted(paths):
        if PurePosixPath(path).name in ENV_EXAMPLES:
            text = read(path) or ""
            for key in _ENV_KEY.findall(text):
                if key not in env_keys:
                    env_keys.append(key)
                for prefix, (service, kind) in ENV_SERVICES.items():
                    if key.startswith(prefix):
                        services.append(
                            {"name": service, "kind": kind, "evidence": f"{path}: {key}"}
                        )
            connection = re.search(r"^\s*DB_CONNECTION\s*=\s*([a-z]+)", text, re.M)
            if connection:
                engine = {
                    "mysql": "MySQL",
                    "pgsql": "PostgreSQL",
                    "sqlite": "SQLite",
                    "sqlsrv": "SQL Server",
                    "mariadb": "MariaDB",
                }.get(connection.group(1))
                if engine:
                    databases.append({"name": engine, "evidence": f"{path}: DB_CONNECTION"})

    # Containers.
    dockerfiles = sorted(p for p in paths if PurePosixPath(p).name.lower().startswith("dockerfile"))
    compose: list[dict[str, str]] = []
    for path in sorted(paths):
        if PurePosixPath(path).name in COMPOSE_NAMES:
            text = read(path) or ""
            section = re.split(r"^services:\s*$", text, maxsplit=1, flags=re.M)
            body = section[1] if len(section) == 2 else ""
            chunks = re.split(r"(?=^  [A-Za-z0-9_.-]+:\s*$)", body, flags=re.M)
            for chunk in chunks:
                head = _COMPOSE_SERVICE.match(chunk)
                if not head:
                    continue
                image = _COMPOSE_IMAGE.search(chunk)
                service_entry = {
                    "name": head.group(1),
                    "image": image.group(1) if image else "",
                    "file": path,
                }
                compose.append(service_entry)
                for marker, engine in COMPOSE_IMAGES.items():
                    if service_entry["image"].split(":")[0].endswith(marker):
                        target = (
                            databases
                            if engine in set(DATABASES.values()) | {"MariaDB"}
                            else services
                        )
                        target.append(
                            {
                                "name": engine,
                                "evidence": f"{path}: {head.group(1)}",
                                **({} if target is databases else {"kind": "infrastructure"}),
                            }
                        )
                        break

    ci = sorted(
        {
            ("GitHub Actions" if p.startswith(".github/workflows/") else CI_FILES.get(p, ""))
            for p in paths
        }
        - {""}
    )
    if ".circleci/config.yml" in paths:
        ci.append("CircleCI")

    # Package managers: the lockfiles present, else the ecosystems of the manifests.
    managers = sorted(
        {LOCKFILES[PurePosixPath(p).name] for p in paths if PurePosixPath(p).name in LOCKFILES}
    )
    ecosystems = Counter(d.ecosystem for d in deps)
    fallback = {
        "npm": "npm",
        "pypi": "pip",
        "composer": "Composer",
        "nuget": "NuGet",
        "maven": "Maven/Gradle",
        "go": "Go modules",
        "rubygems": "Bundler",
        "cargo": "Cargo",
        "pub": "pub",
    }
    for ecosystem in ecosystems:
        label = fallback[ecosystem]
        if not any(label.split("/")[0] in m or m in label for m in managers):
            managers.append(label)

    frameworks_out = _dedupe(frameworks)
    # The roots: each directory with a manifest that names a framework.
    roots: dict[str, dict[str, Any]] = {}
    for fw in frameworks:
        root = roots.setdefault(
            fw["root"] or ".", {"path": fw["root"] or ".", "frameworks": [], "layers": []}
        )
        if fw["name"] not in root["frameworks"]:
            root["frameworks"].append(fw["name"])
        if fw["layer"] not in root["layers"]:
            root["layers"].append(fw["layer"])
    for root in roots.values():
        prefix = "" if root["path"] == "." else root["path"] + "/"
        root["manifests"] = sorted(
            p for p in manifests if p.startswith(prefix) and "/" not in p[len(prefix) :]
        )
        layers = root["layers"]
        root["kind"] = (
            "fullstack"
            if {"frontend", "backend"} <= set(layers)
            else layers[0]
            if layers
            else "other"
        )

    top: Counter[str] = Counter()
    for path, _ in kept:
        parts = PurePosixPath(path).parts
        top[parts[0] + "/" if len(parts) > 1 else "(root files)"] += 1

    return {
        "files": len(kept),
        "bytes": sum(s for _, s in kept),
        "languages": languages,
        "roots": sorted(roots.values(), key=lambda r: r["path"]),
        "monorepo": len(roots) > 1,
        "manifests": manifests[:MAX_LISTED],
        "dependencies": {e: ecosystems[e] for e in sorted(ecosystems)},
        "frameworks": frameworks_out,
        "package_managers": managers,
        "build_tools": _dedupe(build),
        "databases": _dedupe(databases),
        "orms": _dedupe(orms),
        "services": _dedupe(services),
        "auth": _dedupe(auth),
        "tests": _dedupe(tests),
        "quality_tools": _dedupe(quality),
        "ci": ci,
        "containers": {"dockerfiles": dockerfiles[:20], "compose_services": compose[:30]},
        "env_keys": env_keys[:MAX_ENV_KEYS],
        "scripts": _scripts(
            [*manifests, *sorted(p for p in paths if PurePosixPath(p).name in TASK_FILES)], read
        ),
        "migrations": _migrations(paths),
        "top_dirs": [{"path": p, "files": n} for p, n in top.most_common(MAX_TOP_DIRS)],
        "left_out": dict(left_out.most_common()),
        # Every npm package with its version, dev ones included (Tailwind, Sass and most UI
        # tooling are dev dependencies); the frontend scan reads it.
        "npm": {d.name: d.version for d in deps if d.ecosystem == "npm"},
        # Every declared package, for what changed between two versions (E3).
        "packages": sorted({f"{d.ecosystem}:{d.name}" for d in deps})[:800],
    }
