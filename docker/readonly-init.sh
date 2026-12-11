#!/bin/sh
set -eu
export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"
for n in $(seq 1 30); do
  count=$(mysql -h db -u root -N -e "SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA='museum_logs'" 2>/dev/null || echo 0)
  if [ "$count" -gt 0 ]; then break; fi
  sleep 2
done
if [ "$count" -eq 0 ]; then echo 'Dashboard views were not migrated.' >&2; exit 1; fi
mysql -h db -u root -e "CREATE USER IF NOT EXISTS 'museum_readonly'@'%' IDENTIFIED BY '${MYSQL_READONLY_PASSWORD}'"
mysql -h db -u root -N -e "SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA='museum_logs'" | while read -r view; do
  case "$view" in *[!a-zA-Z0-9_]*|'') echo 'Unsafe view name' >&2; exit 1;; esac
  mysql -h db -u root -e "GRANT SELECT ON museum_logs.\`$view\` TO 'museum_readonly'@'%'"
done
echo 'Read-only dashboard views provisioned.'
