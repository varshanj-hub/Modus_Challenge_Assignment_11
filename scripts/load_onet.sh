#!/usr/bin/env bash
# Loads the O*NET 30.3 database dump into the onet_raw staging schema.
#
# The dump is ANSI SQL and loads into Postgres unchanged. Two things matter:
#   1. Files must load in numeric order - they carry real foreign keys.
#   2. --single-transaction, or every INSERT autocommits and the load crawls.
#
# Usage: ./scripts/load_onet.sh /path/to/db_30_3_mysql.zip

set -euo pipefail

ZIP="${1:?usage: load_onet.sh <db_30_3_mysql.zip>}"
PGURL="${DATABASE_URL:-postgresql://pxrs:pxrs@localhost:5433/pxrs}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Only the tables this application needs. The full dump is ~298MB; these are ~65MB.
# work_context, abilities, interests and knowledge are deliberately excluded.
FILES=(
  01_content_model_reference    # element definitions - FK target for DWAs, skills
  03_occupation_data            # roles
  04_scales_reference           # FK target for all rating tables
  24_essential_skills           # role -> skill, with importance ratings
  25_transferable_skills        # role -> skill, broader set
  26_task_statements            # role -> task (our activity layer)
  28_work_activities            # role -> generic work activity, with ratings
  32_gwas_to_iwas_to_dwas       # activity hierarchy, 3 levels
  33_tasks_to_dwas              # task -> detailed work activity
  36_job_titles                 # 57k alternate titles - entity resolution input
)

echo "Extracting..."
for f in "${FILES[@]}"; do
  unzip -o -j "$ZIP" "db_30_3_mysql/${f}.sql" -d "$WORK" > /dev/null
done

echo "Loading into onet_raw..."
for f in "${FILES[@]}"; do
  echo "  ${f}"
  # search_path puts the tables in onet_raw; the dump itself is schema-unqualified.
  psql "$PGURL" \
    --quiet \
    --single-transaction \
    --set ON_ERROR_STOP=1 \
    -c "SET search_path TO onet_raw, public;" \
    -f "$WORK/${f}.sql"
done

psql "$PGURL" -c "
  SELECT relname AS table, n_live_tup AS rows
  FROM pg_stat_user_tables
  WHERE schemaname = 'onet_raw'
  ORDER BY relname;
"

echo "Done."
