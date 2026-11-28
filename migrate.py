"""
Apply schema.sql to the Neon database, and optionally import saved searches from output/.

    python migrate.py                 # create/update tables
    python migrate.py --import-local  # also copy output/*.json searches into the database

Uses the DIRECT connection (pooled hostname without '-pooler'): schema changes shouldn't go through PgBouncer.
"""

import argparse
import json
import re
import sys
import zlib
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

import store

HERE = Path(__file__).resolve().parent


def direct_url(url):
    return re.sub(r"-pooler(?=\.)", "", url, count=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--import-local", action="store_true", help="copy output/*.json searches into the database")
    a = ap.parse_args()
    url = store._db_url()
    if not url:
        sys.exit("DATABASE_URL is not set (in .env or the environment).")
    with psycopg.connect(direct_url(url), autocommit=True, connect_timeout=20) as c:
        c.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
        print("schema applied:", [r[0] for r in c.execute(
            "select table_name from information_schema.tables where table_name like 'kl\\_%' or table_name like 'rt\\_%' order by 1").fetchall()])
        if a.import_local:
            n = 0
            for p in sorted((HERE / "output").glob("*.json")):
                d = json.loads(p.read_text(encoding="utf-8"))
                m = d["meta"]
                m.setdefault("id", p.stem)
                c.execute("""insert into kl_runs (id, created, meta, data, data_z) values (%s, %s, %s, null, %s)
                             on conflict (id) do update set meta = excluded.meta, data = null, data_z = excluded.data_z""",
                          (m["id"], m["created"], Jsonb(m), zlib.compress(json.dumps(d["rows"]).encode(), 6)))
                n += 1
                print("  imported", m["id"], f"({len(d['rows'])} keywords)")
            print(f"imported {n} searches")
        print("kl_runs rows:", c.execute("select count(*) from kl_runs").fetchone()[0])


if __name__ == "__main__":
    main()
