#!/usr/bin/env bash
# Back up the database (pg_dump, custom format) and the stored files, keeping the last
# BACKUP_KEEP (14) of each; or restore a database dump.
# Usage: bash deploy/scripts/backup.sh
#        bash deploy/scripts/backup.sh --restore backups/db-<time>.dump [--yes]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

KEEP="${BACKUP_KEEP:-14}"
require_docker
cd "${PROJECT_ROOT}"
mkdir -p "${BACKUP_DIR}"

if [ "${1:-}" = "--restore" ]; then
    file="${2:-}"
    [ -f "${file}" ] || error_exit "Name the dump to restore: --restore backups/db-<time>.dump"
    log_warning "This replaces the database's contents with ${file}."
    if [ "${3:-}" != "--yes" ]; then
        read -r -p "Continue? (yes/no): " answer
        [ "${answer}" = "yes" ] || { log_info "Cancelled"; exit 0; }
    fi
    dc stop api worker
    dc exec -T db pg_restore -U app -d app --clean --if-exists --no-owner < "${file}" \
        || error_exit "The restore failed"
    dc up -d --no-deps api worker
    log_success "Database restored from ${file}"
    exit 0
fi

stamp="$(date +%Y%m%d-%H%M%S)"
database="${BACKUP_DIR}/db-${stamp}.dump"
log_info "Dumping the database..."
dc exec -T db pg_dump -U app -d app --format=custom > "${database}" || {
    rm -f "${database}"
    error_exit "pg_dump failed (is the db service running?)"
}
log_success "Database: ${database} ($(du -h "${database}" | cut -f1))"

if [ "$(env_value STORAGE_BACKEND)" != "s3" ]; then
    files="${BACKUP_DIR}/files-${stamp}.tar.gz"
    if dc exec -T api tar -czf - -C /data/storage . > "${files}" 2>/dev/null; then
        log_success "Stored files: ${files}"
    else
        rm -f "${files}"
        log_warning "The stored files were not backed up (is the api service running?)"
    fi
fi

# Keep the newest KEEP of each kind.
for prefix in db files; do
    ls -1t "${BACKUP_DIR}/${prefix}-"* 2>/dev/null | tail -n "+$((KEEP + 1))" | while read -r old; do
        rm -f "${old}"
    done
done
