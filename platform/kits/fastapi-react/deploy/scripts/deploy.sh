#!/usr/bin/env bash
# First deployment of __APP_NAME__ on one machine: checks, build, database migrations, start,
# health. Usage: bash deploy/scripts/deploy.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

log_info "Checking the machine and the configuration..."
require_docker
[ -f "${ENV_FILE}" ] || error_exit ".env not found: copy .env.example to .env and set its values"

signing_key="$(env_value SECRET_KEY)"
[ "${#signing_key}" -ge 32 ] || error_exit "SECRET_KEY in .env must be at least 32 random characters"
case "${signing_key}" in
    *change*|*CHANGE*|*example*) error_exit "SECRET_KEY in .env is still the example value" ;;
esac
[ -n "$(env_value ADMIN_EMAIL)" ] || error_exit "ADMIN_EMAIL is not set in .env"
[ -n "$(env_value ADMIN_PASSWORD)" ] || error_exit "ADMIN_PASSWORD is not set in .env"
for name in SECRET_KEY ADMIN_PASSWORD; do
    if [ "$(env_value "${name}")" = "$(example_value "${name}")" ]; then
        error_exit "${name} in .env is still the value of .env.example"
    fi
done
[ -n "$(env_value POSTGRES_PASSWORD)" ] || log_warning "POSTGRES_PASSWORD is not set: the database uses the development password"
log_success "Checks passed"

cd "${PROJECT_ROOT}"
log_info "Building the images..."
dc build

log_info "Starting the database and Redis..."
dc up -d db redis
wait_healthy db 90 || error_exit "The database did not become healthy"
wait_healthy redis 60 || error_exit "Redis did not become healthy"

log_info "Running the database migrations (a release step, once)..."
dc run --rm migrate || error_exit "The migrations failed; nothing else was started"

log_info "Starting the application..."
dc up -d --no-deps "${APP_SERVICES[@]}"
if ! wait_healthy api 120; then
    dc logs --tail=50 api
    error_exit "The API did not become healthy"
fi

current_commit > "${RELEASE_FILE}"
bash "${SCRIPT_DIR}/health-check.sh"
log_success "__APP_NAME__ is running: ${WEB_URL}"
echo "  Logs:        bash deploy/scripts/logs.sh [service]"
echo "  Health:      bash deploy/scripts/health-check.sh"
echo "  Backup:      bash deploy/scripts/backup.sh"
echo "  Update:      bash deploy/scripts/update.sh"
echo "  Roll back:   bash deploy/scripts/rollback.sh"
