#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE="${SAFARIOS_ENV_FILE:-infra/.env}"
if [ ! -f "$ENV_FILE" ]; then
  echo "Missing $ENV_FILE. From the project root, copy .env.example to infra/.env and configure email delivery." >&2
  exit 1
fi
COMPOSE=(docker compose --env-file "$ENV_FILE" -f infra/docker-compose.yml)

: "${APP_ENV:=development}"
export APP_ENV

echo "[1/6] Validating Python syntax"
python3 -m compileall -q apps/api/app apps/api/alembic/versions

if [ -z "${TEST_DATABASE_ADMIN_URL:-}" ]; then
  echo "Set TEST_DATABASE_ADMIN_URL for an isolated PostgreSQL test database. Refusing to report a full acceptance result with integration tests skipped." >&2
  exit 1
fi

echo "[2/6] Running source/regression test suite"
(cd apps/api && python3 -m pytest -q -p no:cacheprovider)

echo "[3/6] Starting Docker stack without deleting volumes"
"${COMPOSE[@]}" up -d --build

echo "[4/6] Waiting for API health"
for i in $(seq 1 60); do
  if curl -fsS http://localhost:8000/health >/dev/null; then break; fi
  if [ "$i" -eq 60 ]; then
    "${COMPOSE[@]}" ps
    "${COMPOSE[@]}" logs --tail=200 api
    exit 1
  fi
  sleep 2
done

echo "[5/6] Verifying migrations and service health"
"${COMPOSE[@]}" exec -T api alembic current
curl -fsS http://localhost:8000/health
"${COMPOSE[@]}" exec -T api python -m app.ops.diagnose

if [ -n "${E2E_ADMIN_EMAIL:-}" ] && [ -n "${E2E_ADMIN_PASSWORD:-}" ]; then
  echo "[6/6] Running authenticated HTTP smoke tests"
  python3 e2e/runtime_smoke.py
else
  echo "Service checks passed. Authenticated acceptance is incomplete: set E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD for a dedicated test account."
  exit 2
fi

echo "Runtime acceptance completed. Docker volumes were preserved."
