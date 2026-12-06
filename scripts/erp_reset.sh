#!/usr/bin/env bash
# Give the local demo ERPNext a fresh, empty site and seed it again, so a demo starts clean.
#
#   scripts/erp_reset.sh                 # compose project erpnext-demo, compose file ../erpnext-demo/pwd.yml
#   ERP_COMPOSE=/path/pwd.yml scripts/erp_reset.sh
#
# DELETES EVERY DOCUMENT in the ERPNext site "frontend" (the quick start's only site), then runs
# scripts/erp_seed.py, which completes the setup wizard, makes a new API key (written to .env) and
# loads the demo data. Only for the local, throwaway quick-start ERPNext. Restart Audrey afterwards:
# her old API key no longer works.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE="${ERP_COMPOSE:-$ROOT/../erpnext-demo/pwd.yml}"
PROJECT="${ERP_COMPOSE_PROJECT:-erpnext-demo}"
SITE="${ERP_SITE:-frontend}"
DB_ROOT_PASSWORD="${ERP_DB_ROOT_PASSWORD:-admin}"
ADMIN_PASSWORD="${ERP_ADMIN_PASSWORD:-admin}"
bench() { docker compose -p "$PROJECT" -f "$COMPOSE" exec -T backend bench "$@"; }

echo "Dropping site $SITE (a backup goes to the container's archived_sites)"
bench drop-site "$SITE" --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" --force
echo "Creating site $SITE with ERPNext (a few minutes)"
bench new-site "$SITE" --mariadb-user-host-login-scope='%' --admin-password "$ADMIN_PASSWORD" \
  --db-root-username root --db-root-password "$DB_ROOT_PASSWORD" --install-app erpnext --set-default

# the old key is gone with the old site: let the seed make a new one
if [ -f "$ROOT/.env" ]; then
  sed -i 's/^ERP_API_KEY=.*/ERP_API_KEY=/; s/^ERP_API_SECRET=.*/ERP_API_SECRET=/' "$ROOT/.env"
fi
"$ROOT/.venv/bin/python" "$ROOT/scripts/erp_seed.py"
echo "Done. Restart Audrey so she uses the new key."
