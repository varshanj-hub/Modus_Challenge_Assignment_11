import re, sys, time, zipfile
from pathlib import Path
import psycopg
from pxrs.config import get_settings

FILES = ["01_content_model_reference", "03_occupation_data",
         "04_scales_reference", "24_essential_skills",
         "25_transferable_skills", "26_task_statements",
         "28_work_activities", "32_gwas_to_iwas_to_dwas",
         "33_tasks_to_dwas", "36_job_titles"]

DIRECTIVE = re.compile(r"/\*!.*?\*/;?", re.S)


def member(zf, stem):
    target = (stem + ".sql").lower()
    for name in zf.namelist():
        if name.lower().endswith(target):
            return name
    return None


def main():
    if len(sys.argv) < 2:
        print("usage: python scripts/load_onet_staging.py <zip>")
        return 1
    zip_path = Path(sys.argv[1])
    if not zip_path.exists():
        print("Not found:", zip_path)
        return 1

    url = get_settings().database_url
    print("Loading", zip_path.name, "into onet_raw\n")
    start = time.time()

    with zipfile.ZipFile(zip_path) as zf, psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE SCHEMA IF NOT EXISTS onet_raw")
        conn.commit()

        for stem in FILES:
            name = member(zf, stem)
            if name is None:
                print("  %-32s SKIPPED" % stem)
                continue
            raw = zf.read(name).decode("utf-8", errors="replace")
            sql = DIRECTIVE.sub("", raw).replace("\r\n", "\n")
            # O*NET's own MySQL dump has a bug here: a FK against element_name, which
            # has no unique constraint in content_model_reference. MySQL tolerates
            # this silently; Postgres correctly rejects it. Drop just that clause.
            if stem == "32_gwas_to_iwas_to_dwas":
                sql = sql.replace(
                    ",\n  FOREIGN KEY (dwa_element_name) "
                    "REFERENCES content_model_reference(element_name)", ""
                )
            began = time.time()
            try:
                with conn.cursor() as cur:
                    cur.execute("SET search_path TO onet_raw, public")
                    cur.execute(sql)
                conn.commit()
                print("  %-32s ok  (%.1fs, %.1fMB)"
                      % (stem, time.time() - began, len(raw) / 1e6))
            except Exception as exc:
                conn.rollback()
                print("  %-32s FAILED\n     %s" % (stem, str(exc)[:300]))
                return 1

        with conn.cursor() as cur:
            cur.execute("SELECT relname, n_live_tup FROM pg_stat_user_tables"
                        " WHERE schemaname = 'onet_raw' ORDER BY relname")
            print("\nStaging tables (%.0fs):" % (time.time() - start))
            for tbl, rows in cur.fetchall():
                print("  %-32s %9d" % (tbl, rows))

    print("\nNext: python scripts\\load_onet.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())