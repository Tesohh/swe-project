#!/usr/bin/env bash
# Starts the full stack, runs the API and browser e2e suites, then removes the stack and its volumes.
# Usage: tests/e2e/run.sh [api|ui]   (default: both). KEEP=1 keeps the stack up after the run
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
E2E="$ROOT/tests/e2e"
SUITES="${1:-api ui}"
export BASE_URL="${BASE_URL:-http://localhost:8080}"

compose() {
	docker compose -f "$ROOT/docker-compose.yml" -f "$E2E/docker-compose.e2e.yml" -p swe-e2e "$@"
}

cleanup() {
	status=$?
	if [ "$status" -ne 0 ]; then
		compose logs --no-color --tail 200 auth songs queues caddy || true
	fi
	if [ "${KEEP:-0}" != "1" ]; then
		compose down -v --remove-orphans
	fi
	exit "$status"
}
trap cleanup EXIT

# the frontend service reads .env
touch "$ROOT/.env"
compose up -d --build --wait

if [[ " $SUITES " == *" api "* ]]; then
	(cd "$E2E/api" && uv run --locked pytest -q)
fi

if [[ " $SUITES " == *" ui "* ]]; then
	(cd "$E2E/ui" && npm ci && npx playwright test)
fi
