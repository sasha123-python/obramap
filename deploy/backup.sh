#!/usr/bin/env bash
# Daily backup (cron): pg_dump of the database + archive of uploaded photos. Keeps the last 7.
# Restore:  deploy/backup.sh restore /var/backups/obramap/db-YYYYMMDD-HHMM.dump
set -euo pipefail
cd "$(dirname "$0")/.."
C="docker compose -f docker-compose.prod.yml"
DIR=/var/backups/obramap
env_get() { grep -E "^$1=" .env | cut -d= -f2-; }  # .env is not shell-safe (SMTP_FROM has <>)
POSTGRES_USER=$(env_get POSTGRES_USER); POSTGRES_DB=$(env_get POSTGRES_DB)
mkdir -p "$DIR"; chmod 700 "$DIR"

if [ "${1:-}" = "restore" ]; then
  f="${2:?usage: backup.sh restore <file.dump>}"
  echo "→ restoring $f into ${POSTGRES_DB} (site is stopped meanwhile)"
  $C stop api worker
  $C exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner < "$f"
  $C start api worker
  echo "✔ restored"; exit 0
fi

ts=$(date +%Y%m%d-%H%M)
$C exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$DIR/db-$ts.dump"
$C run --rm --no-deps -T --user root -v "$DIR:/backup" --entrypoint tar api \
  czf "/backup/files-$ts.tgz" -C /app/backend uploads chat_uploads
# keep the 7 most recent backups of each kind
for p in db-*.dump files-*.tgz; do
  ls -1t "$DIR"/$p 2>/dev/null | tail -n +8 | xargs -r rm -f --
done
echo "✔ backup $DIR/db-$ts.dump ($(du -h "$DIR/db-$ts.dump" | cut -f1))"
