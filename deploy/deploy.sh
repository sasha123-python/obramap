#!/usr/bin/env bash
# Zero-downtime update on the server:
# git pull → build → alembic upgrade → start new api & wait healthy → stop old api → worker & caddy → /api/health.
# Run on the server:  /opt/obramap/deploy/deploy.sh
set -euo pipefail
cd "$(dirname "$0")/.."
C="docker compose -f docker-compose.prod.yml"
SITE=$(grep -E '^PUBLIC_URL=' .env | cut -d= -f2-)

echo "→ git pull"
git pull --ff-only
echo "→ build"
$C build --pull
$C up -d --wait db
echo "→ alembic upgrade head"
$C run --rm --no-deps api alembic upgrade head

echo "→ rolling restart api"
OLD_API=$($C ps -q api | head -n 1 || true)
if [ -n "$OLD_API" ]; then
  $C up -d --no-deps --scale api=2 --no-recreate api
  NEW_API=$($C ps -q api | grep -vx "$OLD_API" | head -n 1 || true)
  if [ -n "$NEW_API" ]; then
    healthy=0
    for i in $(seq 1 30); do
      st=$(docker inspect -f '{{.State.Health.Status}}' "$NEW_API" 2>/dev/null || echo "starting")
      if [ "$st" = "healthy" ]; then healthy=1; break; fi
      sleep 2
    done
    if [ "$healthy" != "1" ]; then
      echo "✘ new api failed healthcheck — rolling back"
      docker logs --tail 50 "$NEW_API" || true
      docker stop "$NEW_API" && docker rm "$NEW_API"
      exit 1
    fi
    sleep 3  # let Caddy discover the healthy new api container before stopping the old one
    docker stop "$OLD_API" && docker rm "$OLD_API"
    $C up -d --no-deps --scale api=1 --no-recreate api
  fi
else
  $C up -d --no-deps --wait api
fi

echo "→ restart worker & caddy"
$C up -d --no-deps worker
$C up -d --no-deps caddy
$C exec -T caddy caddy reload --config /etc/caddy/Caddyfile || true

echo "→ health check $SITE/api/health"
for i in $(seq 1 15); do
  if curl -fsS --max-time 5 "$SITE/api/health"; then echo; echo "✔ deployed $(git rev-parse --short HEAD)"; exit 0; fi
  sleep 2
done
echo "✘ health check failed"; $C ps; $C logs --tail 50 api; exit 1
