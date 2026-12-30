#!/usr/bin/env bash
# Cron on a trusted backup host. Use PostgreSQL environment variables and .pgpass.
set -euo pipefail
umask 077
: "${PGHOST:?}" "${PGDATABASE:?}" "${BACKUP_DIR:?}" "${AGE_RECIPIENT:?}"
export PGSSLMODE="${PGSSLMODE:-require}"
mkdir -p "$BACKUP_DIR"
tmp=$(mktemp "$BACKUP_DIR/.pending.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
pg_dump --no-password --format=custom --schema=public --no-owner | age -r "$AGE_RECIPIENT" > "$tmp"
test -s "$tmp"
# Publish only complete ciphertext. Never replace an existing recovery point.
ln "$tmp" "$BACKUP_DIR/aidflow-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
