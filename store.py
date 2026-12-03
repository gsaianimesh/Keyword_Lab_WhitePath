"""
Where searches (runs) and in-progress jobs are kept.

  DATABASE_URL set  -> Postgres (Neon on Vercel): shared history for everyone
  otherwise         -> local files: output/<id>.json for runs, .cache/jobs/<id>.json for jobs
"""

import atexit
import base64
import json
import os
import re
import threading
import time
import zlib
from contextlib import contextmanager
from pathlib import Path

RUN_ID = re.compile(r"^[a-z0-9-]+_[a-z]{2}_\d{8}-\d{6}$")
JOB_ID = re.compile(r"^[a-f0-9]{12}$")


HERE = Path(__file__).resolve().parent


def setting(key, default=""):
    """An environment variable (Vercel), else the value in the local .env file."""
    if os.environ.get(key):
        return os.environ[key].replace("﻿", "").strip()  # values pasted via some shells carry a BOM
    p = HERE / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or default
    return default


def _db_url():
    return setting("DATABASE_URL") or setting("POSTGRES_URL")


class FileStore:
    kind = "files"

    def __init__(self, out_dir, job_dir):
        self.out, self.jobs = Path(out_dir), Path(job_dir)

    # runs
    def save_run(self, result):
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / f"{result['meta']['id']}.json").write_text(json.dumps(result), encoding="utf-8")

    def get_run(self, rid):
        p = self.out / f"{rid}.json"
        return json.loads(p.read_text(encoding="utf-8")) if RUN_ID.match(rid) and p.exists() else None

    def list_runs(self):
        out = []
        for p in self.out.glob("*.json"):
            try:
                m = json.loads(p.read_text(encoding="utf-8"))["meta"]
                m.setdefault("id", p.stem)
                out.append(m)
            except Exception:
                continue
        return sorted(out, key=lambda m: m.get("created") or "", reverse=True)

    def delete_run(self, rid):
        if RUN_ID.match(rid):
            for ext in ("json", "xlsx"):
                p = self.out / f"{rid}.{ext}"
                if p.exists():
                    p.unlink()

    # jobs
    def save_job(self, job):
        self.jobs.mkdir(parents=True, exist_ok=True)
        (self.jobs / f"{job['id']}.json").write_text(json.dumps(job), encoding="utf-8")

    def get_job(self, jid):
        p = self.jobs / f"{jid}.json"
        return json.loads(p.read_text(encoding="utf-8")) if JOB_ID.match(jid) and p.exists() else None


class PgStore:
    kind = "postgres"

    def __init__(self, url):
        import psycopg  # only needed when a database is configured; tables come from schema.sql (migrate.py)
        from psycopg_pool import ConnectionPool
        self.psycopg = psycopg
        self.url = url
        # A small shared pool: requests reuse warm connections instead of paying TLS setup every time.
        # max_idle closes connections before Neon's pooler / scale-to-zero drops them underneath us.
        # prepare_threshold=None: required behind Neon's pooled (PgBouncer, transaction mode) endpoint.
        self.pool = ConnectionPool(url, min_size=0, max_size=8, max_idle=45, timeout=30, open=True,
                                   kwargs={"autocommit": True, "prepare_threshold": None, "connect_timeout": 15},
                                   check=ConnectionPool.check_connection if not os.environ.get("VERCEL") else None)
        atexit.register(self._close)

    def _close(self):
        try:
            self.pool.close(timeout=2)
        except Exception:
            pass

    @contextmanager
    def _conn(self):
        with self.pool.connection() as c:
            yield c

    def save_run(self, result):
        from psycopg.types.json import Jsonb
        m = result["meta"]
        rows_z = zlib.compress(json.dumps(result["rows"]).encode(), 6)
        with self._conn() as c:
            c.execute("""insert into kl_runs (id, created, meta, data, data_z) values (%s, %s, %s, null, %s)
                         on conflict (id) do update set meta = excluded.meta, data = null, data_z = excluded.data_z""",
                      (m["id"], m["created"], Jsonb(m), rows_z))

    def get_run(self, rid):
        if not RUN_ID.match(rid):
            return None
        with self._conn() as c:
            r = c.execute("select meta, data, data_z from kl_runs where id = %s", (rid,)).fetchone()
        if not r:
            return None
        rows = json.loads(zlib.decompress(r[2])) if r[2] is not None else r[1]
        return {"meta": r[0], "rows": rows}

    def list_runs(self):
        with self._conn() as c:
            return [r[0] for r in c.execute("select meta from kl_runs order by created desc limit 200").fetchall()]

    def delete_run(self, rid):
        with self._conn() as c:
            c.execute("delete from kl_runs where id = %s", (rid,))

    # In-progress pipeline state is 1-3 MB of repetitive JSON: stored zlib-compressed (~10x smaller transfer).
    def save_job(self, job):
        from psycopg.types.json import Jsonb
        doc = {k: v for k, v in job.items() if k != "state"}
        if job.get("state") is not None:
            doc["state_z"] = base64.b64encode(zlib.compress(json.dumps(job["state"]).encode(), 6)).decode()
        with self._conn() as c:
            c.execute("""insert into kl_jobs (id, job, updated) values (%s, %s, now())
                         on conflict (id) do update set job = excluded.job, updated = now()""", (job["id"], Jsonb(doc)))
            if int(time.time()) % 20 == 0:  # occasional cleanup of old job state
                c.execute("delete from kl_jobs where updated < now() - interval '2 days'")

    def get_job(self, jid):
        if not JOB_ID.match(jid):
            return None
        with self._conn() as c:
            r = c.execute("select job from kl_jobs where id = %s", (jid,)).fetchone()
        if not r:
            return None
        job = r[0]
        if job.get("state_z"):
            job["state"] = json.loads(zlib.decompress(base64.b64decode(job.pop("state_z"))))
        return job


class PgSerpCache:
    """Shared Google top-10 cache for difficulty scoring (kd.SHARED_CACHE): same keyword, same score,
    for everyone, for 14 days."""

    def __init__(self, st):
        self.st = st

    def get(self, key):
        with self.st._conn() as c:
            r = c.execute("select urls from kl_serp where key = %s and fetched > now() - interval '14 days'",
                          (key,)).fetchone()
        return r[0] if r else None

    def put(self, key, urls):
        from psycopg.types.json import Jsonb
        with self.st._conn() as c:
            c.execute("""insert into kl_serp (key, urls, fetched) values (%s, %s, now())
                         on conflict (key) do update set urls = excluded.urls, fetched = now()""", (key, Jsonb(urls)))


class HybridStore(PgStore):
    """Local machine + DATABASE_URL: shared history in Postgres, in-progress jobs in local files
    (no need to ship pipeline state over the internet between steps when one process runs them all)."""

    def __init__(self, url, job_dir):
        super().__init__(url)
        self.files = FileStore(job_dir, job_dir)

    def save_job(self, job):
        self.files.save_job(job)

    def get_job(self, jid):
        return self.files.get_job(jid)


_store = None


def get_store(out_dir, job_dir):
    global _store
    if _store is None:
        url = _db_url()
        if not url:
            _store = FileStore(out_dir, job_dir)
        elif os.environ.get("VERCEL"):
            _store = PgStore(url)  # serverless: requests don't share memory or disk, so jobs live in the DB too
        else:
            _store = HybridStore(url, job_dir)
    return _store
