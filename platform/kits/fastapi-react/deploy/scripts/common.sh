#!/usr/bin/env bash
# Shared by the deployment scripts (sourced, never run): paths, logging and compose helpers.
# Adapted from the AI Factory dockerize templates for this application's docker-compose.yml
# (services db, redis, migrate, api, worker and web).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${PROJECT_ROOT}/docker-compose.yml"
ENV_FILE="${PROJECT_ROOT}/.env"
BACKUP_DIR="${BACKUP_DIR:-${PROJECT_ROOT}/backups}"
RELEASE_FILE="${PROJECT_ROOT}/deploy/.release"            # the commit running now
PREVIOUS_RELEASE_FILE="${PROJECT_ROOT}/deploy/.previous-release"  # the one before the last update
API_URL="${API_URL:-http://localhost:8000}"
WEB_URL="${WEB_URL:-http://localhost:8080}"
# The application's services; db and redis are infrastructure.
APP_SERVICES=(api worker web)

if [ -t 1 ]; then
    RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
else
    RED=''; GREEN=''; YELLOW=''; BLUE=''; NC=''
fi
log_info()    { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[OK]${NC} $1"; }
log_warning() { echo -e "${YELLOW}[WARNING]${NC} $1"; }
log_error()   { echo -e "${RED}[ERROR]${NC} $1" >&2; }
error_exit()  { log_error "$1"; exit 1; }

dc() { docker compose --project-directory "${PROJECT_ROOT}" -f "${COMPOSE_FILE}" "$@"; }

require_docker() {
    command -v docker >/dev/null 2>&1 || error_exit "Docker is not installed"
    docker compose version >/dev/null 2>&1 || error_exit "Docker Compose v2 is not installed"
    docker info >/dev/null 2>&1 || error_exit "The Docker daemon is not running"
    [ -f "${COMPOSE_FILE}" ] || error_exit "docker-compose.yml not found in ${PROJECT_ROOT}"
}

# The value of a variable in .env (empty when unset).
env_value() {
    [ -f "${ENV_FILE}" ] || return 0
    grep -E "^${1}=" "${ENV_FILE}" | tail -n 1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'
}

# The value of a variable in .env.example (empty when unset).
example_value() {
    local example="${PROJECT_ROOT}/.env.example"
    [ -f "${example}" ] || return 0
    grep -E "^${1}=" "${example}" | tail -n 1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'
}

# Wait until a service's container reports healthy (or, without a health check, runs).
wait_healthy() {
    local service="$1" timeout="${2:-90}" waited=0 state
    while [ "${waited}" -lt "${timeout}" ]; do
        state="$(dc ps --format '{{.Health}}' "${service}" 2>/dev/null | head -n 1)"
        if [ -z "${state}" ]; then
            state="$(dc ps --format '{{.State}}' "${service}" 2>/dev/null | head -n 1)"
            [ "${state}" = "running" ] && return 0
        fi
        [ "${state}" = "healthy" ] && return 0
        sleep 2
        waited=$((waited + 2))
    done
    return 1
}

current_commit() {
    git -C "${PROJECT_ROOT}" rev-parse HEAD 2>/dev/null || echo "unknown"
}
