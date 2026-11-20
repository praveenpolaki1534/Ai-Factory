#!/usr/bin/env bash
# Is __APP_NAME__ healthy? The containers, the API's /health (the process) and /ready (it reaches
# the database), and the web app. Exits 1 when anything is not. Usage: bash deploy/scripts/health-check.sh
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

failures=0
check() {
    if "$@"; then return 0; fi
    failures=$((failures + 1))
    return 1
}

url_ok() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsS --max-time 5 -o /dev/null "$1"
    else
        wget -q -T 5 -O /dev/null "$1"
    fi
}

cd "${PROJECT_ROOT}"
for service in db redis "${APP_SERVICES[@]}"; do
    state="$(dc ps --format '{{.State}} {{.Health}}' "${service}" 2>/dev/null | head -n 1)"
    case "${state}" in
        "running healthy"|"running ") log_success "${service}: ${state% }" ;;
        *) log_error "${service}: ${state:-not running}"; failures=$((failures + 1)) ;;
    esac
done
check url_ok "${API_URL}/health" && log_success "API ${API_URL}/health" || log_error "API ${API_URL}/health"
check url_ok "${API_URL}/ready" && log_success "API ${API_URL}/ready" || log_error "API ${API_URL}/ready (the database?)"
check url_ok "${WEB_URL}/" && log_success "Web ${WEB_URL}/" || log_error "Web ${WEB_URL}/"

if [ "${failures}" -gt 0 ]; then
    log_error "${failures} check(s) failed"
    exit 1
fi
log_success "All checks passed"
