#!/usr/bin/env bash
# Update a running deployment to the code checked out now (or pulled with --pull): backup,
# build, migrations, restart, health. The previous commit is kept for rollback.sh.
# Usage: bash deploy/scripts/update.sh [--pull] [--no-backup]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

PULL=false
BACKUP=true
for arg in "$@"; do
    case "${arg}" in
        --pull) PULL=true ;;
        --no-backup) BACKUP=false ;;
        *) error_exit "Unknown option ${arg} (use --pull, --no-backup)" ;;
    esac
done

require_docker
cd "${PROJECT_ROOT}"
dc ps --status running --services 2>/dev/null | grep -qx api \
    || error_exit "The application is not running: use deploy.sh for the first deployment"

previous="$(current_commit)"
if [ "${BACKUP}" = true ]; then
    log_info "Backing up before the update..."
    bash "${SCRIPT_DIR}/backup.sh" || error_exit "The backup failed; nothing was changed (--no-backup to skip it)"
fi
if [ "${PULL}" = true ]; then
    git diff --quiet && git diff --cached --quiet || error_exit "Local changes: commit or discard them before --pull"
    log_info "Pulling the new code..."
    git pull --ff-only || error_exit "git pull failed; nothing was changed"
fi

log_info "Building the images..."
dc build
log_info "Running the database migrations..."
dc run --rm migrate || error_exit "The migrations failed; the running version is unchanged"

log_info "Restarting the application..."
dc up -d --no-deps "${APP_SERVICES[@]}"
if ! wait_healthy api 120; then
    dc logs --tail=50 api
    log_error "The API is not healthy after the update"
    echo "  Roll back:  bash deploy/scripts/rollback.sh ${previous}"
    exit 1
fi

echo "${previous}" > "${PREVIOUS_RELEASE_FILE}"
current_commit > "${RELEASE_FILE}"
bash "${SCRIPT_DIR}/health-check.sh"
log_success "Updated from ${previous:0:12} to $(current_commit | cut -c1-12)"
