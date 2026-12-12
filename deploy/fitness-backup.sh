#!/bin/sh
# Consistent backup of the dashboard data directory. Keeps the newest copies.
# The database is copied with SQLite's online backup API, so the service can
# keep running. Settings come from the process environment only.
set -eu

DATA_DIR="${FITNESS_DATA_DIR:-/var/lib/fitness-dashboard}"
BACKUP_DIR="${FITNESS_BACKUP_DIR:-/var/backups/fitness-dashboard}"
KEEP="${FITNESS_BACKUP_KEEP:-14}"

umask 077
mkdir -p "$BACKUP_DIR"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

python3 - "$DATA_DIR/fitness.db" "$WORK/fitness.db" <<'PY'
import sqlite3
import sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY

# Per-user state files and archives (everything except the live database files).
tar -C "$DATA_DIR" --exclude='./fitness.db' --exclude='./fitness.db-wal' \
    --exclude='./fitness.db-shm' -cf "$WORK/files.tar" .
tar -C "$WORK" -czf "$BACKUP_DIR/fitness-$STAMP.tar.gz" fitness.db files.tar

# Remove all but the newest $KEEP backups.
ls -1t "$BACKUP_DIR"/fitness-*.tar.gz | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f "$old"
done
echo "Backup written: fitness-$STAMP.tar.gz"
