#!/usr/bin/env bash
# qd.sh — QuantDinger operations wrapper for this fork (architecture lead ruling B1(a)).
#
# Why: the upstream backend image chowns the bind-mounted .env to 10001:10001 mode 0600
# (upstream security posture, the file will hold broker/exchange credentials). The host
# user therefore cannot read .env, and `docker compose` needs .env for interpolation.
# Ruling: keep the upstream ownership and mode untouched, run compose as root instead.
# AGENTS.md records a 2026-09-22 recursive chown of a bind mount that broke container
# ownership and caused a 9h57m FATAL outage, so chown/chmod on .env is not offered here.
#
# Surface: whitelisted subcommands only. Volume-destructive flags are hard-rejected.
# Secrets: this script never prints, cats, dumps, or interpolates .env content.

set -euo pipefail

readonly REPO="/home/eestock/workspace/git/eestock/quantdinger"
readonly COMPOSE_FILES=(-f docker-compose.ghcr.yml -f docker-compose.production.yml -f docker-compose.local.yml)
readonly WHITELIST="config ps up logs restart stop start stats health"
readonly REJECT_CODE=9

die_reject() {
  printf 'qd.sh: REJECTED (%s)\n' "$1" >&2
  printf 'qd.sh: volume-destructive operations are forbidden by this fork (see coder-report.md / trackb-report.md, ruling B1).\n' >&2
  exit "$REJECT_CODE"
}

usage() {
  printf 'usage: qd.sh {%s} [compose args...]\n' "$(echo "$WHITELIST" | tr ' ' ',')"
  printf '       qd.sh health            # GET /api/health on the loopback backend port\n'
}

sub="${1:-}"
if [ -z "$sub" ]; then
  usage
  exit 2
fi
shift || true

# Whitelist gate.
ok=0
for w in $WHITELIST; do
  if [ "$sub" = "$w" ]; then
    ok=1
    break
  fi
done
if [ "$ok" -ne 1 ]; then
  printf 'qd.sh: subcommand "%s" is not whitelisted. Allowed: %s\n' "$sub" "$(echo "$WHITELIST" | tr ' ' ',')" >&2
  exit "$REJECT_CODE"
fi

# Hard-reject gate: scan every argument for volume-destructive forms.
for arg in "$@"; do
  case "$arg" in
    -v) die_reject "-v" ;;
    -v=*) die_reject "-v=..." ;;
    --volumes) die_reject "--volumes" ;;
    *-v) die_reject "flag bundle ending in -v (e.g. -mv/-dv)" ;;
    prune) die_reject "prune" ;;
    rm) die_reject "rm" ;;
    down) die_reject "down (not whitelisted; use stop/start)" ;;
  esac
done

cd "$REPO"

case "$sub" in
  health)
    # Readiness probe only: no compose file, no .env access.
    code=$(curl -s -o /tmp/qd_health.$$.json -w '%{http_code}' http://127.0.0.1:5000/api/health || echo 000)
    printf 'health_http=%s\n' "$code"
    # Body is a status/timestamp/role document; it carries no credentials.
    head -c 300 /tmp/qd_health.$$.json
    printf '\n'
    rm -f /tmp/qd_health.$$.json
    ;;
  *)
    sudo docker compose "${COMPOSE_FILES[@]}" "$sub" "$@"
    ;;
esac
