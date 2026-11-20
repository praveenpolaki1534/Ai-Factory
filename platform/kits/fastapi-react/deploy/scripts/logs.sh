#!/usr/bin/env bash
# The services' logs (JSON lines with the request id; LOG_FORMAT=text in .env to read them).
# Usage: bash deploy/scripts/logs.sh [service] [--follow] [--since 10m] [--errors]
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

service=""
follow=()
since=(--tail 200)
errors=false
while [ $# -gt 0 ]; do
    case "$1" in
        -f|--follow) follow=(--follow) ;;
        --since) since=(--since "${2:?--since needs a duration, e.g. 10m}"); shift ;;
        --errors) errors=true ;;
        -*) error_exit "Unknown option $1" ;;
        *) service="$1" ;;
    esac
    shift
done

require_docker
cd "${PROJECT_ROOT}"
if [ "${errors}" = true ]; then
    dc logs --no-color "${since[@]}" ${service:+"${service}"} | grep -Ei '"level": ?"(error|critical)"|error|traceback' || true
else
    dc logs "${follow[@]}" "${since[@]}" ${service:+"${service}"}
fi
