#!/bin/bash

set -euo pipefail

MAX_ATTEMPTS=120
SLEEP_SECONDS=5

wait_for() {
    local label="$1"
    local container="$2"
    shift 2

    echo "Check ${label} running..."
    for _ in $(seq 1 "$MAX_ATTEMPTS"); do
        if "$@"; then
            echo "${label} DB is ready"
            return 0
        fi

        if ! docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null | grep -q '^true$'; then
            echo "${label} container is not running"
            docker logs "$container" 2>&1 | tail -n 100 || true
            return 1
        fi

        sleep "$SLEEP_SECONDS"
    done

    echo "Timed out waiting for ${label}"
    docker logs "$container" 2>&1 | tail -n 100 || true
    return 1
}

wait_for "MySQL" dd-mysql \
    docker exec dd-mysql mysqladmin ping -h 127.0.0.1 -uroot -pRootPassword1 --silent

wait_for "PostgreSQL" dd-postgresql \
    docker exec dd-postgresql pg_isready -U postgres -d postgres

if [ -n "${DATADIFF_CLICKHOUSE_URI:-}" ]; then
    wait_for "ClickHouse" dd-clickhouse \
        docker exec dd-clickhouse clickhouse-client --user clickhouse --password Password1 --query "SELECT 1"
fi

if [ -n "${DATADIFF_VERTICA_URI:-}" ]; then
    wait_for "Vertica" dd-vertica \
        bash -c "docker logs dd-vertica 2>&1 | tail -n 100 | grep -q -i 'vertica is now running'"
fi
