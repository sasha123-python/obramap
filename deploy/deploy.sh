#!/usr/bin/env bash
# Update the site on the server: git pull → build → alembic upgrade → restart → /api/health check.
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
echo "→ restart"
$C up -d --remove-orphans
echo "→ health check $SITE/api/health"
for i in $(seq 1 30); do
  if curl -fsS --max-time 5 "$SITE/api/health"; then echo; echo "✔ deployed $(git rev-parse --short HEAD)"; exit 0; fi
  sleep 3
done
echo "✘ health check failed"; $C ps; $C logs --tail 50 api; exit 1
