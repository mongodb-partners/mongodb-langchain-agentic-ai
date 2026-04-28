#!/usr/bin/env bash
# ============================================================================
# deploy.sh  --  One-command deployment for the Agentic AI reference app
# ============================================================================
#
# Deploy a single domain pack, every domain at once, or to Kanopy.
#
# Usage:
#   scripts/deploy.sh <domain>           # deploy one domain (Docker)
#   scripts/deploy.sh --all              # deploy all 5 domains (Docker)
#   scripts/deploy.sh --kanopy           # push + deploy to Kanopy staging
#   scripts/deploy.sh --kanopy <domain>  # seed a single domain on Kanopy
#   scripts/deploy.sh --status           # show running containers / pods
#   scripts/deploy.sh --down             # tear down the Docker stack
#
# Available domains:
#   reference | healthcare | finance | retail | telco | <your-pack>
#
# Environment overrides:
#   COMPOSE            compose CLI (default: "docker compose")
#   AGENTIC_AI_PORT    host port for backend (default: 8011)
#   FRONTEND_PORT      host port for frontend (default: 3000)
#   HEALTH_URL         override health probe URL
#   TIMEOUT            health-wait timeout in seconds (default: 180)
#   MONGODB_DB_PREFIX  DB-name prefix (default: agentic_ai)
#   NO_BUILD           set to 1 to skip image rebuild
#   NO_SEED            set to 1 to skip seeding
#   NO_FRONTEND        set to 1 to skip the frontend container
#
set -euo pipefail

# ---------- colour helpers ----------
red()    { printf '\033[0;31m%s\033[0m\n' "$*" >&2; }
green()  { printf '\033[0;32m%s\033[0m\n' "$*" >&2; }
yellow() { printf '\033[0;33m%s\033[0m\n' "$*" >&2; }
bold()   { printf '\033[1m%s\033[0m\n' "$*" >&2; }

# ---------- resolve repo root (works from any cwd) ----------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

# ---------- shared defaults ----------
COMPOSE="${COMPOSE:-docker compose}"
AGENTIC_AI_PORT="${AGENTIC_AI_PORT:-8011}"
FRONTEND_PORT="${FRONTEND_PORT:-3000}"
HEALTH_URL="${HEALTH_URL:-http://localhost:${AGENTIC_AI_PORT}/health}"
TIMEOUT="${TIMEOUT:-180}"
DB_PREFIX="${MONGODB_DB_PREFIX:-agentic_ai}"

# ---------- usage ----------
usage() {
  cat >&2 <<EOF
$(bold "Agentic AI Deploy Script")

Usage:
  $(basename "$0") <domain>           Deploy a single domain (Docker)
  $(basename "$0") --all              Deploy all domains (Docker)
  $(basename "$0") --kanopy           Build + deploy to Kanopy staging
  $(basename "$0") --kanopy <domain>  Seed a single domain on Kanopy
  $(basename "$0") --status           Show running services
  $(basename "$0") --down             Tear down the Docker stack

Available domains:
EOF
  for d in domains/*/; do
    [[ -d "$d" ]] && echo "  - $(basename "$d")" >&2
  done
  cat >&2 <<EOF

Environment overrides:
  AGENTIC_AI_PORT=$AGENTIC_AI_PORT  FRONTEND_PORT=$FRONTEND_PORT  TIMEOUT=$TIMEOUT
  MONGODB_DB_PREFIX=$DB_PREFIX  NO_BUILD=0  NO_SEED=0  NO_FRONTEND=0
EOF
  exit 2
}

# ---------- preflight checks ----------
preflight() {
  local ok=1

  # .env file
  if [[ ! -f ".env" ]]; then
    red "ERROR: .env file not found."
    echo "  Copy the example and fill in your credentials:"
    echo "    cp .env.example .env && \$EDITOR .env"
    ok=0
  else
    # Check for required keys (must have a non-placeholder value)
    for key in MONGODB_URI VOYAGE_API_KEY; do
      val=$(grep -E "^${key}=" .env 2>/dev/null | head -1 | cut -d= -f2-)
      if [[ -z "$val" || "$val" == *"..."* || "$val" == *"USER:PASS"* ]]; then
        red "ERROR: $key in .env is missing or still has a placeholder value."
        ok=0
      fi
    done
  fi

  # Docker / compose
  if ! command -v docker &>/dev/null; then
    red "ERROR: docker is not installed or not in PATH."
    ok=0
  elif ! $COMPOSE version &>/dev/null 2>&1; then
    red "ERROR: '$COMPOSE' is not available."
    echo "  Install Docker Compose v2 or set COMPOSE to your compose binary."
    ok=0
  fi

  # curl (for health checks)
  if ! command -v curl &>/dev/null; then
    red "ERROR: curl is not installed (needed for health checks)."
    ok=0
  fi

  [[ "$ok" -eq 1 ]] || { echo; red "Preflight checks failed. Fix the above and re-run."; exit 1; }
}

# ---------- validate domain name ----------
validate_domain() {
  local domain="$1"
  if [[ "$domain" == *"/"* || "$domain" == *"\\"* || "$domain" == *".."* ]]; then
    red "ERROR: domain '$domain' must be a simple identifier (no path separators)"
    exit 2
  fi
  if [[ ! -d "domains/$domain" ]]; then
    red "ERROR: domain '$domain' not found under ./domains/"
    usage
  fi
}

# ---------- list all available domains ----------
list_domains() {
  local domains=()
  for d in domains/*/; do
    [[ -d "$d" ]] && domains+=("$(basename "$d")")
  done
  echo "${domains[@]}"
}

# ---------- build images ----------
build_images() {
  if [[ "${NO_BUILD:-0}" == "1" ]]; then
    yellow "==> skipping image build (NO_BUILD=1)"
    return 0
  fi
  bold "==> building Docker images"
  $COMPOSE build
}

# ---------- wait for health ----------
wait_for_health() {
  local url="$1" timeout_s="$2"
  bold "==> waiting for $url (up to ${timeout_s}s)"
  local deadline=$(( $(date +%s) + timeout_s ))
  local dots=0
  while (( $(date +%s) < deadline )); do
    if curl --silent --fail --max-time 3 "$url" >/dev/null 2>&1; then
      echo
      green "==> health check passed"
      return 0
    fi
    printf "."
    dots=$((dots + 1))
    sleep 2
  done
  echo

  red "ERROR: service did not become healthy within ${timeout_s}s"
  echo
  yellow "--- Last 30 lines of backend logs ---"
  $COMPOSE logs --tail=30 agentic_ai 2>&1 || true
  echo
  yellow "--- Health endpoint response ---"
  curl --silent --max-time 5 "$url" 2>&1 || echo "(no response)"
  echo
  yellow "--- Troubleshooting ---"
  echo "  1. Check .env has valid MONGODB_URI (can the container reach Atlas?)"
  echo "  2. Check Docker network: docker network inspect $(basename "$REPO_ROOT")_default"
  echo "  3. Check container status: $COMPOSE ps"
  echo "  4. Full logs: $COMPOSE logs agentic_ai"
  return 1
}

# ---------- seed a domain ----------
seed_domain() {
  local domain="$1"
  local db_name="${DB_PREFIX}_${domain}"
  if [[ "${NO_SEED:-0}" == "1" ]]; then
    yellow "==> skipping seed (NO_SEED=1)"
    return 0
  fi
  bold "==> seeding domain '$domain' into database '$db_name'"
  if ! $COMPOSE exec -T \
    -e DOMAIN="$domain" \
    -e MONGODB_DB="$db_name" \
    agentic_ai agentic-ai seed 2>&1; then
    red "ERROR: seeding failed for domain '$domain'"
    yellow "  Check logs: $COMPOSE logs --tail=50 agentic_ai"
    return 1
  fi
  green "==> seeded $domain"
}

# ---------- seed all domains ----------
seed_all() {
  if [[ "${NO_SEED:-0}" == "1" ]]; then
    yellow "==> skipping seed (NO_SEED=1)"
    return 0
  fi
  bold "==> seeding all domains"
  if ! $COMPOSE exec -T agentic_ai agentic-ai seed --all 2>&1; then
    red "ERROR: seed --all failed"
    yellow "  Check logs: $COMPOSE logs --tail=50 agentic_ai"
    return 1
  fi
  green "==> all domains seeded"
}

# ---------- print summary ----------
print_summary() {
  local mode="$1"
  shift
  local domains=("$@")
  echo
  bold "============================================"
  green "  Deployment complete ($mode)"
  bold "============================================"
  echo
  echo "  Backend:    http://localhost:${AGENTIC_AI_PORT}"
  echo "  Frontend:   http://localhost:${FRONTEND_PORT}"
  echo "  Health:     ${HEALTH_URL}"
  echo "  Chat API:   http://localhost:${AGENTIC_AI_PORT}/chat"
  echo "  Domains:    http://localhost:${AGENTIC_AI_PORT}/domains"
  echo
  echo "  Deployed domains:"
  for d in "${domains[@]}"; do
    echo "    - $d  (db: ${DB_PREFIX}_${d})"
  done
  echo
  echo "  Quick test:"
  echo "    curl -N -X POST http://localhost:${AGENTIC_AI_PORT}/chat \\"
  echo "      -H 'Content-Type: application/json' \\"
  echo "      -H 'X-Domain: ${domains[0]}' \\"
  echo "      -d '{\"user_id\":\"demo\",\"message\":\"hello\"}'"
  echo
  if [[ "${#domains[@]}" -gt 1 ]]; then
    echo "  Open the web UI at http://localhost:${FRONTEND_PORT}"
    echo "  Use the sidebar to switch between domains."
  fi
  echo
}

# ---------- cleanup on failure ----------
_deploy_ok=0
cleanup() {
  if [[ "$_deploy_ok" -ne 1 ]]; then
    echo
    red "==> deployment failed; tearing down compose stack"
    $COMPOSE down >/dev/null 2>&1 || true
  fi
}

# ==========================================================================
#  DOCKER: deploy a single domain
# ==========================================================================
deploy_single() {
  local domain="$1"
  validate_domain "$domain"

  export DOMAIN="$domain"
  export MONGODB_DB="${DB_PREFIX}_${domain}"

  trap cleanup EXIT
  preflight
  build_images

  bold "==> starting compose stack (DOMAIN=$DOMAIN, MONGODB_DB=$MONGODB_DB)"
  if [[ "${NO_FRONTEND:-0}" == "1" ]]; then
    $COMPOSE up -d agentic_ai
  else
    $COMPOSE up -d
  fi

  wait_for_health "$HEALTH_URL" "$TIMEOUT" || exit 1
  seed_domain "$domain" || exit 1

  _deploy_ok=1
  print_summary "single-domain" "$domain"
}

# ==========================================================================
#  DOCKER: deploy all domains
# ==========================================================================
deploy_all() {
  local domains
  read -ra domains <<< "$(list_domains)"

  # Multi-domain: backend handles X-Domain routing; DOMAIN is the fallback.
  export DOMAIN="${domains[0]}"
  export MONGODB_DB="${DB_PREFIX}"

  trap cleanup EXIT
  preflight
  build_images

  bold "==> starting compose stack (multi-domain: ${domains[*]})"
  $COMPOSE up -d

  wait_for_health "$HEALTH_URL" "$TIMEOUT" || exit 1
  seed_all || exit 1

  _deploy_ok=1
  print_summary "all-domains" "${domains[@]}"
}

# ==========================================================================
#  KANOPY: build + deploy via git push (Drone picks it up)
# ==========================================================================
deploy_kanopy() {
  local domain="${1:-}"
  bold "==> Kanopy deployment"

  # Verify we're on main and up to date
  local branch
  branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
  if [[ "$branch" != "main" ]]; then
    yellow "WARNING: current branch is '$branch', not 'main'."
    echo "  Drone only triggers on main. Switch with: git checkout main"
    read -rp "  Continue anyway? [y/N] " ans
    [[ "$ans" =~ ^[Yy]$ ]] || exit 0
  fi

  # Check for uncommitted changes
  if ! git diff --quiet 2>/dev/null || ! git diff --cached --quiet 2>/dev/null; then
    red "ERROR: uncommitted changes detected."
    echo "  Commit or stash your changes before deploying to Kanopy."
    echo "  git status:"
    git status --short
    exit 1
  fi

  local sha
  sha="$(git rev-parse --short HEAD)"
  bold "==> deploying commit $sha to Kanopy staging"
  echo "  Drone pipeline will:"
  echo "    1. Build backend image  -> ECR maap/*/backend:git-$sha"
  echo "    2. Build frontend image -> ECR maap/*/frontend:git-$sha"
  echo "    3. Helm upgrade backend  to staging.corp.mongodb.com"
  echo "    4. Helm upgrade frontend to staging.corp.mongodb.com"

  # Push (Drone triggers on push to main)
  if git push origin main 2>&1; then
    green "==> pushed to origin/main -- Drone pipeline triggered"
  else
    red "ERROR: git push failed"
    exit 1
  fi

  echo
  bold "==> monitoring CI (GitHub Actions)"
  echo "  Waiting for CI check to appear..."
  sleep 10
  local ci_status="pending"
  local ci_deadline=$(( $(date +%s) + 600 ))  # 10 min max
  while (( $(date +%s) < ci_deadline )); do
    ci_status=$(gh api "repos/{owner}/{repo}/commits/$sha/check-runs" \
      --jq '.check_runs[0].conclusion // .check_runs[0].status' 2>/dev/null || echo "unknown")
    case "$ci_status" in
      success)
        green "==> CI passed"
        break
        ;;
      failure|cancelled|timed_out)
        red "==> CI failed ($ci_status)"
        echo "  Check: gh run list --branch main"
        exit 1
        ;;
      *)
        printf "."
        sleep 15
        ;;
    esac
  done
  echo

  # If a specific domain was requested, seed it via kubectl exec
  if [[ -n "$domain" ]]; then
    validate_domain "$domain"
    bold "==> seeding domain '$domain' on Kanopy"
    echo "  (requires kubectl access to staging cluster)"
    if kubectl exec -n maap deploy/langchain-agentic-ai-backend-web-app -- \
      env DOMAIN="$domain" MONGODB_DB="${DB_PREFIX}_${domain}" \
      agentic-ai seed 2>&1; then
      green "==> seeded $domain on Kanopy"
    else
      yellow "WARNING: kubectl seed failed (VPN or token may be required)"
      echo "  Manual seed: kubectl exec -n maap deploy/langchain-agentic-ai-backend-web-app -- agentic-ai seed --all"
    fi
  fi

  echo
  bold "============================================"
  green "  Kanopy deployment initiated"
  bold "============================================"
  echo
  echo "  Drone pipeline:  https://drone.corp.mongodb.com"
  echo "  Backend:         https://langchain-agentic-ai-api.maap.staging.corp.mongodb.com"
  echo "  Frontend:        https://langchain-agentic-ai.maap.staging.corp.mongodb.com"
  echo "  Health:          https://langchain-agentic-ai-api.maap.staging.corp.mongodb.com/health"
  echo
  echo "  Seed all domains (from any machine with kubectl access):"
  echo "    kubectl exec -n maap deploy/langchain-agentic-ai-backend-web-app -- agentic-ai seed --all"
  echo
}

# ==========================================================================
#  STATUS: show running services
# ==========================================================================
show_status() {
  bold "==> Docker Compose status"
  $COMPOSE ps 2>/dev/null || yellow "(no compose stack running)"
  echo

  bold "==> Kanopy pods (if kubectl is configured)"
  kubectl get pods -n maap -l app.kubernetes.io/instance=langchain-agentic-ai-backend 2>/dev/null || true
  kubectl get pods -n maap -l app.kubernetes.io/instance=langchain-agentic-ai-frontend 2>/dev/null || true
}

# ==========================================================================
#  TEARDOWN
# ==========================================================================
teardown() {
  bold "==> tearing down compose stack"
  $COMPOSE down --remove-orphans
  green "==> stack removed"
}

# ==========================================================================
#  MAIN: parse arguments and dispatch
# ==========================================================================
[[ $# -ge 1 ]] || usage

case "$1" in
  --all|-a)
    deploy_all
    ;;
  --kanopy|-k)
    deploy_kanopy "${2:-}"
    ;;
  --status|-s)
    show_status
    ;;
  --down|-d)
    teardown
    ;;
  --help|-h)
    usage
    ;;
  --*)
    red "ERROR: unknown flag '$1'"
    usage
    ;;
  *)
    deploy_single "$1"
    ;;
esac
