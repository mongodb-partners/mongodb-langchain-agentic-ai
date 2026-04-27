#!/usr/bin/env bash
# Single-command deploy for a chosen domain pack.
#
# Usage:
#   scripts/demo.sh <domain>
#
# Effects (in order):
#   1. Validate that domains/<domain>/ exists.
#   2. export DOMAIN=<domain> and export MONGODB_DB=${MONGODB_DB_PREFIX:-agentic_ai}_<domain>
#      so each demo maps to an isolated database on your Atlas cluster.
#   3. docker compose up -d (re-using the existing image; bind mount picks up the pack).
#   4. Wait for GET /health to return 200 within 120 seconds.
#   5. Run `agentic_ai seed` inside the container.
#   6. Print the base URL.
#
# Environment overrides:
#   COMPOSE            override compose CLI (default: "docker compose")
#   HEALTH_URL         override health probe target
#                      (default: http://localhost:${AGENTIC_AI_PORT:-8011}/health)
#   AGENTIC_AI_PORT    host port mapped to container 8000 (default: 8011)
#   TIMEOUT            override health-wait timeout in seconds (default: 120)
#   MONGODB_DB_PREFIX  DB-name prefix (default: agentic_ai); final DB is
#                      ${MONGODB_DB_PREFIX}_${domain}
#
set -euo pipefail

usage() {
  cat >&2 <<USAGE
usage: $(basename "$0") <domain>

Available domains (subdirectories of ./domains/):
USAGE
  for d in domains/*/; do
    [[ -d "$d" ]] && echo "  - $(basename "$d")" >&2
  done
  exit 2
}

[[ $# -eq 1 ]] || usage
domain="$1"

if [[ "$domain" == *"/"* || "$domain" == *"\\"* || "$domain" == *".."* ]]; then
  echo "error: domain '$domain' must be a simple identifier (no path separators)" >&2
  exit 2
fi

if [[ ! -d "domains/$domain" ]]; then
  echo "error: domain '$domain' not found under ./domains/" >&2
  usage
fi

COMPOSE="${COMPOSE:-docker compose}"
HEALTH_URL="${HEALTH_URL:-http://localhost:${AGENTIC_AI_PORT:-8011}/health}"
TIMEOUT="${TIMEOUT:-120}"
db_prefix="${MONGODB_DB_PREFIX:-agentic_ai}"
export DOMAIN="$domain"
export MONGODB_DB="${db_prefix}_${domain}"

echo "==> bringing up compose stack (DOMAIN=$DOMAIN, MONGODB_DB=$MONGODB_DB)"
$COMPOSE up -d

# If anything past this point fails, tear the stack down so re-runs start clean
# instead of colliding with a half-booted container on the same host port.
_demo_ok=0
cleanup() {
  if [[ "$_demo_ok" -ne 1 ]]; then
    echo "==> demo failed; tearing down compose stack" >&2
    $COMPOSE down >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

echo "==> waiting for $HEALTH_URL (up to ${TIMEOUT}s)"
deadline=$(( $(date +%s) + TIMEOUT ))
while (( $(date +%s) < deadline )); do
  if curl --silent --fail --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
if ! curl --silent --fail --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then
  echo "error: service did not become healthy within ${TIMEOUT}s" >&2
  $COMPOSE logs --tail=80 agentic_ai >&2 || true
  exit 1
fi

echo "==> seeding domain '$DOMAIN' into database '$MONGODB_DB'"
$COMPOSE exec -T agentic_ai agentic-ai seed

_demo_ok=1
echo "==> ready: $HEALTH_URL"
echo "    domain:     $DOMAIN"
echo "    database:   $MONGODB_DB"
echo "    chat API:   ${HEALTH_URL%/health}/chat"
