#!/usr/bin/env bash
# Go back to an earlier commit of the code (by default the one before the last update) and
# restart. The database is not rolled back: migrations stay applied. To restore the data as well,
# use the backup update.sh made: bash deploy/scripts/backup.sh --restore backups/<file>.dump
# Usage: bash deploy/scripts/rollback.sh [commit] [--yes]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

TARGET=""
YES=false
for arg in "$@"; do
    case "${arg}" in
        --yes|-y) YES=true ;;
        -*) error_exit "Unknown option ${arg}" ;;
        *) TARGET="${arg}" ;;
    esac
done

require_docker
cd "${PROJECT_ROOT}"
git rev-parse --git-dir >/dev/null 2>&1 || error_exit "Rollback needs the code in a git repository"
if [ -z "${TARGET}" ]; then
    [ -f "${PREVIOUS_RELEASE_FILE}" ] || error_exit "No previous release recorded: name a commit"
    TARGET="$(cat "${PREVIOUS_RELEASE_FILE}")"
fi
git rev-parse --verify --quiet "${TARGET}^{commit}" >/dev/null || error_exit "Unknown commit ${TARGET}"
git diff --quiet && git diff --cached --quiet || error_exit "Local changes: commit or discard them first"

log_warning "Rolling back from $(current_commit | cut -c1-12) to ${TARGET:0:12}. The database stays as it is."
if [ "${YES}" != true ]; then
    read -r -p "Continue? (yes/no): " answer
    [ "${answer}" = "yes" ] || { log_info "Cancelled"; exit 0; }
fi

from="$(current_commit)"
git checkout --quiet "${TARGET}"
log_info "Building the images..."
dc build
dc up -d --no-deps "${APP_SERVICES[@]}"
if ! wait_healthy api 120; then
    dc logs --tail=50 api
    error_exit "The API is not healthy after the rollback (back to the newer version: git checkout ${from})"
fi
echo "${from}" > "${PREVIOUS_RELEASE_FILE}"
current_commit > "${RELEASE_FILE}"
bash "${SCRIPT_DIR}/health-check.sh"
log_success "Rolled back to ${TARGET:0:12} (the code is checked out detached; git switch - returns)"
