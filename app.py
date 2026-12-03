"""
Keyword Lab: web UI + JSON API for kw.py.

    python app.py            # http://127.0.0.1:8765
    python app.py --port 9000 --open

Runs locally (history in output/) or on Vercel (history in Postgres via DATABASE_URL).
Set APP_PASSWORD to require a password before anything loads.
"""

import argparse
import datetime as dt
import hashlib
import hmac
import io
import os
import threading
import time
import traceback
import uuid
import webbrowser

import requests
from flask import Flask, abort, jsonify, redirect, request, send_file, send_from_directory, session

import kd
import kw
import rank
import serper
from store import PgSerpCache, get_store, setting

app = Flask(__name__, static_folder="static", static_url_path="/static")
APP_PASSWORD = setting("APP_PASSWORD")
app.secret_key = setting("SECRET_KEY") or hashlib.sha256(f"kl|{APP_PASSWORD or 'local'}".encode()).hexdigest()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")),
                  PERMANENT_SESSION_LIFETIME=dt.timedelta(days=30))
AUTH_TOKEN = hashlib.sha256(f"auth|{APP_PASSWORD}".encode()).hexdigest()  # changing the password signs everyone out


def store():
    st = get_store(kw.OUT_DIR, kw.CACHE_DIR / "jobs")
    if kd.SHARED_CACHE is None and hasattr(st, "_conn"):
        kd.SHARED_CACHE = PgSerpCache(st)  # same keyword -> same difficulty in every search
    return st


# ---------------------------------------------------------------- password gate

@app.before_request
def gate():
    if not APP_PASSWORD or request.path in ("/login", "/favicon.ico") or request.path.startswith("/static/"):
        return None
    if request.path.startswith("/api/cron/"):
        return None  # scheduled jobs authenticate with CRON_SECRET instead (see cron_rank)
    if session.get("auth") == AUTH_TOKEN:
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Sign in required"}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if APP_PASSWORD and hmac.compare_digest(request.form.get("password", "").encode(), APP_PASSWORD.encode()):
            session.permanent = True
            session["auth"] = AUTH_TOKEN
            return redirect("/")
        time.sleep(0.8)  # slow down guessing
        return redirect("/login?e=1")
    if not APP_PASSWORD or session.get("auth") == AUTH_TOKEN:
        return redirect("/")
    return send_from_directory(app.static_folder, "login.html")


@app.get("/logout")
def logout():
    session.clear()
    return redirect("/login" if APP_PASSWORD else "/")


# ---------------------------------------------------------------- pages + config

@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


_apify = {"plan": None, "credit": None, "t": 0}


def apify_info():
    """Apify plan + monthly credit (free account calls), cached for 60 s."""
    if time.time() - _apify["t"] < 60:
        return _apify
    _apify["t"] = time.time()
    h = {"Authorization": "Bearer " + kw.load_env().get("APIFY_TOKEN", "")}
    try:
        _apify["plan"] = ((requests.get("https://api.apify.com/v2/users/me", headers=h, timeout=8).json()
                           .get("data") or {}).get("plan") or {}).get("id")
        d = requests.get("https://api.apify.com/v2/users/me/limits", headers=h, timeout=8).json()["data"]
        used, limit = float(d["current"]["monthlyUsageUsd"]), float(d["limits"]["maxMonthlyUsageUsd"])
        _apify["credit"] = {"used": round(used, 2), "limit": limit, "left": round(max(0.0, limit - used), 2)}
    except Exception:
        pass
    return _apify


@app.get("/api/balances")
def balances():
    """Apify credit and Serper searches left, fetched in parallel (each is cached for 60 s)."""
    kind = kw.load_env().get("KW_BACKEND", "")
    try:
        kind = kw.make_backend().kind
    except RuntimeError:
        pass
    out = {"apify": None, "notice": None, "serper": None}

    def _apify():
        if kind in ("apify", "apify-labs"):
            info = apify_info()
            out["apify"] = info["credit"]
            if kind == "apify" and info["plan"] == "FREE":
                out["notice"] = ("Your Apify account is on the free plan, so the DataForSEO gateway actor runs in trial "
                                 "mode: 1 request and 10 results per run. Set KW_BACKEND=apify-labs to use the free-plan actors.")

    t = threading.Thread(target=_apify)
    t.start()
    out["serper"] = serper.balance(kw.load_env().get("SERPER_API_KEY"))
    t.join(12)
    return jsonify(out)


@app.get("/api/config")
def config():
    try:
        be = kw.make_backend()
        backend = {"kind": be.kind, "label": be.label, "paid": be.paid, "error": None, "notice": None,
                   "per_keyword_usd": be.per_keyword_usd}
    except RuntimeError as e:
        backend = {"kind": "free", "label": "Free", "paid": False, "error": str(e), "notice": None, "per_keyword_usd": 0}
    # Balances (Apify credit, Serper searches left) are slow third-party calls: the page loads them
    # separately from /api/balances so it can render straight away.
    return jsonify({
        "backend": backend,
        "sources": kw.sources(),
        "noise_words": kw.NOISE_WORDS,
        "storage": store().kind,
        "auth": bool(APP_PASSWORD),
        "countries": [{"code": c, "name": n} for c, (_, n) in sorted(kw.COUNTRIES.items(), key=lambda x: x[1][1])],
        "languages": [{"code": c, "name": n} for c, n in kw.LANGUAGES.items()],
    })


# ---------------------------------------------------------------- research jobs (one step per request)

def public(job):
    return {k: v for k, v in job.items() if k != "state"}


@app.post("/api/research")
def start_research():
    b = request.get_json(force=True) or {}
    seeds = [s for s in (b.get("seeds") or []) if isinstance(s, str) and s.strip()][:20]
    if not seeds:
        return jsonify({"error": "Add at least one seed keyword."}), 400
    try:
        state = kw.new_job(seeds, country=b.get("country") or "in", lang=b.get("lang") or "en",
                           limit=int(b.get("limit", 200)), depth=int(b.get("depth", 1)),
                           min_volume=int(b.get("min_volume", 0)), use_autocomplete=bool(b.get("autocomplete", True)),
                           free=bool(b.get("free")), use_cache=not b.get("no_cache"), serp_kd=bool(b.get("serp_kd", True)),
                           kd_limit=int(b.get("kd_limit", 50)), deep=bool(b.get("deep", True)),
                           strict=bool(b.get("strict", True)),
                           exclude=b.get("exclude") if isinstance(b.get("exclude"), list) else None)
    except (ValueError, RuntimeError) as e:
        return jsonify({"error": str(e)}), 400
    job = {"id": uuid.uuid4().hex[:12], "seeds": state["params"]["seeds"], "status": "running", "log": [],
           "steps": state["steps"], "next": 0, "run_id": None, "error": None, "started": time.time(), "state": state}
    store().save_job(job)
    return jsonify({"job": job["id"], **public(job)})


@app.get("/api/jobs/<jid>")
def job_status(jid):
    job = store().get_job(jid)
    if not job:
        abort(404)
    return jsonify(public(job))


@app.post("/api/jobs/<jid>/step")
def job_step(jid):
    st = store()
    job = st.get_job(jid)
    if not job:
        abort(404)
    if job["status"] != "running":
        return jsonify(public(job))
    state = job["state"]

    def log(msg):
        job["log"].append({"t": round(time.time() - job["started"], 1), "msg": msg})

    try:
        kw.run_step(state, log)
        job["next"] = state["next"]
        if state["result"] is not None:
            st.save_run(state["result"])
            job["run_id"] = state["result"]["meta"]["id"]
            job["status"] = "done"
            job["finished"] = time.time()
            job.pop("state")
    except Exception as e:
        job["error"] = str(e) or e.__class__.__name__
        job["status"] = "error"
        log("Error: " + job["error"])
        traceback.print_exc()
    st.save_job(job)
    return jsonify(public(job))


# ---------------------------------------------------------------- saved searches

@app.get("/api/runs")
def runs():
    return jsonify(store().list_runs())


@app.get("/api/runs/<rid>")
def run(rid):
    r = store().get_run(rid)
    if not r:
        abort(404)
    return jsonify(r)


@app.get("/api/runs/<rid>/xlsx")
def run_xlsx(rid):
    r = store().get_run(rid)
    if not r:
        abort(404)
    buf = io.BytesIO()
    kw.export_xlsx(r, buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"{rid}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.delete("/api/runs/<rid>")
def delete_run(rid):
    store().delete_run(rid)
    return jsonify({"ok": True})


# ---------------------------------------------------------------- rank tracker

class RankUnavailable(Exception):
    pass


def rank_db():
    """Connection factory for the rank tracker (Postgres only)."""
    st = store()
    if not hasattr(st, "_conn"):
        raise RankUnavailable()
    return st._conn


@app.errorhandler(RankUnavailable)
def _rank_unavailable(_e):
    return jsonify({"error": "The rank tracker needs the database. Set DATABASE_URL."}), 400


def _keyword_list(raw):
    items = raw if isinstance(raw, list) else str(raw or "").splitlines()
    seen, out = set(), []
    for k in items:
        k = " ".join(str(k).strip().lower().split())
        if k and k not in seen and len(k) <= 120:
            seen.add(k)
            out.append(k)
    return out[:2000]


def _volumes(keywords, country, lang):
    """Free Google Ads volumes for newly tracked keywords (best effort)."""
    env = kw.load_env()
    if not keywords or not kw.google_ads.configured(env):
        return {}
    try:
        _, loc, _ = kw.resolve_country(country)
        return {r["keyword"]: r["volume"] for r in kw.google_ads.GoogleAds(env, print).metrics(keywords, loc, lang)}
    except Exception as e:
        print("volume lookup failed:", e)
        return {}


@app.get("/api/rank/projects")
def rank_projects():
    with rank_db()() as c:
        return jsonify(rank.list_projects(c))


@app.post("/api/rank/projects")
def rank_create():
    b = request.get_json(force=True) or {}
    domain = rank.clean_domain(b.get("domain"))
    if not domain or "." not in domain:
        return jsonify({"error": "Enter your website's domain, e.g. example.com"}), 400
    comps = [d for d in (rank.clean_domain(x) for x in (b.get("competitors") or [])) if d and d != domain][:5]
    country = (b.get("country") or "in").lower()
    lang = b.get("lang") or "en"
    try:
        kw.resolve_country(country)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    depth = int(b.get("depth") or 30)
    depth = depth if depth in (10, 20, 30, 50, 100) else 30
    device = "mobile" if b.get("device") == "mobile" else "desktop"
    keywords = _keyword_list(b.get("keywords"))
    with rank_db()() as c:
        pid = rank.create_project(c, (b.get("name") or "").strip()[:80], domain, comps, country, lang,
                                  (b.get("location") or "").strip()[:120], depth, device)
        added = rank.add_keywords(c, pid, keywords, _volumes(keywords, country, lang))
    return jsonify({"id": pid, "added": added})


@app.get("/api/rank/projects/<pid>")
def rank_project(pid):
    with rank_db()() as c:
        p = rank.get_project(c, pid)
    if not p:
        abort(404)
    return jsonify(p)


@app.patch("/api/rank/projects/<pid>")
def rank_update(pid):
    b = request.get_json(force=True) or {}
    f = {}
    if "name" in b:
        f["name"] = str(b["name"]).strip()[:80]
    if "competitors" in b:
        f["competitors"] = [d for d in (rank.clean_domain(x) for x in b["competitors"]) if d][:5]
    if "location" in b:
        f["location"] = (b["location"] or "").strip()[:120] or None
    if "depth" in b and int(b["depth"]) in (10, 20, 30, 50, 100):
        f["depth"] = int(b["depth"])
    if b.get("device") in ("desktop", "mobile"):
        f["device"] = b["device"]
    with rank_db()() as c:
        rank.update_project(c, pid, **f)
    return jsonify({"ok": True})


@app.delete("/api/rank/projects/<pid>")
def rank_delete(pid):
    with rank_db()() as c:
        rank.delete_project(c, pid)
    return jsonify({"ok": True})


@app.post("/api/rank/projects/<pid>/keywords")
def rank_add_keywords(pid):
    keywords = _keyword_list((request.get_json(force=True) or {}).get("keywords"))
    with rank_db()() as c:
        p = c.execute("select country, lang from rt_projects where id = %s", (pid,)).fetchone()
        if not p:
            abort(404)
        added = rank.add_keywords(c, pid, keywords, _volumes(keywords, p[0], p[1]))
    return jsonify({"added": added, "skipped": len(keywords) - added})


@app.post("/api/rank/projects/<pid>/keywords/delete")
def rank_delete_keywords(pid):
    ids = [int(i) for i in (request.get_json(force=True) or {}).get("ids", [])][:2000]
    with rank_db()() as c:
        rank.delete_keywords(c, pid, ids)
    return jsonify({"ok": True})


@app.post("/api/rank/projects/<pid>/check")
def rank_check(pid):
    key = kw.load_env().get("SERPER_API_KEY")
    if not key:
        return jsonify({"error": "SERPER_API_KEY is not set."}), 400
    return jsonify(rank.run_checks(rank_db(), key, pid=pid, mode="today", budget_s=200))


@app.post("/api/rank/projects/<pid>/site")
def rank_site(pid):
    """Refresh Ahrefs DR / referring domains for the project's domain (Apify, ~$0.004)."""
    token = kw.load_env().get("APIFY_TOKEN")
    if not token:
        return jsonify({"error": "APIFY_TOKEN is not set."}), 400
    with rank_db()() as c:
        row = c.execute("select domain from rt_projects where id = %s", (pid,)).fetchone()
    if not row:
        abort(404)
    try:
        m = rank.fetch_site_metrics(row[0], token)
    except Exception as e:
        return jsonify({"error": f"Couldn't fetch authority data: {e}"}), 502
    with rank_db()() as c:
        rank.save_site_metrics(c, pid, m)
    return jsonify(m)


@app.post("/api/runs/<rid>/kd")
def run_score_kd(rid):
    """Score difficulty on demand for chosen keywords of a saved search (1 Serper search each, cached)."""
    keywords = [k for k in (request.get_json(force=True) or {}).get("keywords", []) if isinstance(k, str)][:300]
    st = store()
    r = st.get_run(rid)
    if not r:
        abort(404)
    logs = []
    try:
        used, rows = kw.score_keywords(r, keywords, log=logs.append)
    except (RuntimeError, serper.SerperError) as e:
        return jsonify({"error": str(e)}), 400
    st.save_run(r)
    errs = [l.strip(" !") for l in logs if l.strip().startswith("!")]
    return jsonify({"searches": used, "rows": rows, "meta": {k: r["meta"][k] for k in ("avg_kd", "median_kd")},
                    "error": errs[-1] if errs and not any(x.get("kd") is not None for x in rows) else None})


@app.get("/api/cron/rank")
def cron_rank():
    secret = setting("CRON_SECRET")
    if not secret or not hmac.compare_digest(request.headers.get("Authorization", ""), f"Bearer {secret}"):
        return jsonify({"error": "unauthorized"}), 401
    key = kw.load_env().get("SERPER_API_KEY")
    if not key:
        return jsonify({"error": "SERPER_API_KEY is not set."}), 400
    t0 = time.time()
    res = rank.run_checks(rank_db(), key, mode="weekly", budget_s=220)
    token = kw.load_env().get("APIFY_TOKEN")
    res["site_refreshed"] = 0
    if token:  # weekly Ahrefs DR / referring domains, within what's left of the time budget
        with rank_db()() as c:
            due = rank.site_metrics_due(c)
        for pid, domain in due:
            if time.time() - t0 > 260:
                break
            try:
                m = rank.fetch_site_metrics(domain, token)
                with rank_db()() as c:
                    rank.save_site_metrics(c, pid, m)
                res["site_refreshed"] += 1
            except Exception as e:
                print("site metrics failed:", domain, e)
    return jsonify(res)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="open the browser")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    print(f"Keyword Lab running at {url} (history: {store().kind})")
    if a.open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=a.port, debug=False, threaded=True)
