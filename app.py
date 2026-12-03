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
import json
import os
import pathlib
import secrets
import threading
import time
import traceback
import uuid
import webbrowser
from urllib.parse import quote, urlencode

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


# ---------------------------------------------------------------- activity log (who did what)

def actor():
    """The signed-in person, as recorded on activity and on what they create."""
    u = session.get("user")
    if u and u.get("email"):
        return {"email": u["email"], "name": u.get("name") or u["email"].split("@")[0]}
    return {"email": None, "name": "Team password" if AUTH_ON else "Local"}


def log_activity(action, label=None, kind=None, target=None, detail=None, who=None):
    """Record an action. Never lets a logging failure break the action itself."""
    try:
        store().log_activity({**(who or actor()), "action": action, "label": (label or "")[:300] or None,
                              "target_kind": kind, "target_id": target, "detail": detail or {}})
    except Exception as e:
        print("activity log failed:", action, e)


def _run_label(meta):
    return ", ".join((meta or {}).get("seeds") or []) or None


# ---------------------------------------------------------------- sign-in gate
# Google sign-in (company accounts only) when GOOGLE_OAUTH_CLIENT_ID/SECRET are set; the shared password
# (APP_PASSWORD) keeps working until then, or alongside it if ALLOW_PASSWORD_LOGIN=1.

G_CLIENT_ID = setting("GOOGLE_OAUTH_CLIENT_ID")
G_CLIENT_SECRET = setting("GOOGLE_OAUTH_CLIENT_SECRET")
GOOGLE_ON = bool(G_CLIENT_ID and G_CLIENT_SECRET)
ALLOWED_DOMAINS = [d.strip().lower().lstrip("@") for d in (setting("ALLOWED_EMAIL_DOMAINS") or "whitepath.in").split(",") if d.strip()]
PASSWORD_ON = bool(APP_PASSWORD) and (not GOOGLE_ON or (setting("ALLOW_PASSWORD_LOGIN") or "") in ("1", "true", "yes"))
AUTH_ON = GOOGLE_ON or PASSWORD_ON
GOOGLE_TOKEN = hashlib.sha256(f"google|{G_CLIENT_ID}|{','.join(ALLOWED_DOMAINS)}".encode()).hexdigest()
CANONICAL_HOST = (setting("CANONICAL_HOST") or "").strip().lower()  # e.g. keywordlab.whitepath.in


def _signed_in():
    tok = session.get("auth")
    return (GOOGLE_ON and tok == GOOGLE_TOKEN) or (PASSWORD_ON and tok == AUTH_TOKEN)


@app.before_request
def gate():
    # One address for everyone: the *.vercel.app URL forwards to the company subdomain once it is set.
    if CANONICAL_HOST and request.host.endswith(".vercel.app") and not request.path.startswith("/api/cron/"):
        return redirect(f"https://{CANONICAL_HOST}{request.full_path.rstrip('?')}", code=308)
    if not AUTH_ON or request.path in ("/login", "/favicon.ico", "/auth/google", "/auth/google/callback") or request.path.startswith("/static/"):
        return None
    if request.path.startswith("/api/cron/"):
        return None  # scheduled jobs authenticate with CRON_SECRET instead (see cron_rank)
    if _signed_in():
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Sign in required"}), 401
    return redirect("/login")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if PASSWORD_ON and hmac.compare_digest(request.form.get("password", "").encode(), APP_PASSWORD.encode()):
            session.permanent = True
            session["auth"] = AUTH_TOKEN
            return redirect("/")
        time.sleep(0.8)  # slow down guessing
        return redirect("/login?e=1")
    if not AUTH_ON or _signed_in():
        return redirect("/")
    page = (pathlib.Path(app.static_folder) / "login.html").read_text(encoding="utf-8")
    opts = {"google": GOOGLE_ON, "password": PASSWORD_ON, "domains": ALLOWED_DOMAINS}
    return page.replace("/*LOGIN_OPTS*/", "window.KL_LOGIN = " + json.dumps(opts) + ";"), 200, {"Content-Type": "text/html; charset=utf-8"}


def _origin():
    proto = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip()
    return f"{proto}://{request.host}"


@app.get("/auth/google")
def google_start():
    if not GOOGLE_ON:
        abort(404)
    session["oauth_state"] = state = secrets.token_urlsafe(24)
    params = {"client_id": G_CLIENT_ID, "redirect_uri": _origin() + "/auth/google/callback", "response_type": "code",
              "scope": "openid email profile", "state": state, "prompt": "select_account"}
    if len(ALLOWED_DOMAINS) == 1:
        params["hd"] = ALLOWED_DOMAINS[0]  # Google's picker shows only accounts on that domain
    return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))


@app.get("/auth/google/callback")
def google_callback():
    if not GOOGLE_ON:
        abort(404)
    state = session.pop("oauth_state", None)
    if not state or not hmac.compare_digest(state, request.args.get("state", "")) or "code" not in request.args:
        return redirect("/login?e=google")
    try:
        tok = requests.post("https://oauth2.googleapis.com/token", timeout=15, data={
            "code": request.args["code"], "client_id": G_CLIENT_ID, "client_secret": G_CLIENT_SECRET,
            "redirect_uri": _origin() + "/auth/google/callback", "grant_type": "authorization_code"}).json()
        # Google checks the token's signature and expiry; we check it was issued to this app.
        info = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": tok["id_token"]}, timeout=15).json()
    except Exception:
        return redirect("/login?e=google")
    email = (info.get("email") or "").lower()
    ok = (info.get("aud") == G_CLIENT_ID and info.get("iss") in ("accounts.google.com", "https://accounts.google.com")
          and str(info.get("email_verified")).lower() == "true" and email.rsplit("@", 1)[-1] in ALLOWED_DOMAINS)
    if not ok:
        return redirect("/login?e=domain" + ("&as=" + quote(email) if email else ""))
    session.clear()
    session.permanent = True
    session["auth"] = GOOGLE_TOKEN
    session["user"] = {"email": email, "name": info.get("name") or email.split("@")[0], "picture": info.get("picture")}
    log_activity("auth.signin")
    return redirect("/")


@app.get("/logout")
def logout():
    session.clear()
    return redirect("/login" if AUTH_ON else "/")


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
        "auth": AUTH_ON,
        "user": session.get("user") if AUTH_ON else None,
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
           "steps": state["steps"], "next": 0, "run_id": None, "error": None, "started": time.time(), "state": state, "by": actor()}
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
            m = state["result"]["meta"]
            m["by"] = job.get("by") or actor()
            st.save_run(state["result"])
            job["run_id"] = m["id"]
            job["status"] = "done"
            job["finished"] = time.time()
            job.pop("state")
            log_activity("search.run", _run_label(m), "run", m["id"], who=m["by"], detail={
                "keywords": m.get("keywords"), "country": m.get("country"), "spent_usd": m.get("spent_usd"),
                "secs": round(job["finished"] - job["started"])})
    except Exception as e:
        job["error"] = str(e) or e.__class__.__name__
        job["status"] = "error"
        log("Error: " + job["error"])
        traceback.print_exc()
        log_activity("search.fail", ", ".join(job.get("seeds") or []), "job", job["id"], who=job.get("by"),
                     detail={"error": job["error"][:300]})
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
    log_activity("search.export", _run_label(r["meta"]), "run", rid, detail={"keywords": len(r["rows"])})
    return send_file(buf, as_attachment=True, download_name=f"{rid}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.delete("/api/runs/<rid>")
def delete_run(rid):
    st = store()
    m = st.run_meta(rid)
    st.delete_run(rid)
    if m:
        log_activity("search.delete", _run_label(m), "run", rid, detail={"keywords": m.get("keywords")})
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


def _project_brief(c, pid):
    r = c.execute("select name, domain, competitors, location, depth, device from rt_projects where id = %s", (pid,)).fetchone()
    return dict(zip(("name", "domain", "competitors", "location", "depth", "device"), r)) if r else None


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
        c.execute("update rt_projects set created_by = %s::jsonb where id = %s", (json.dumps(actor()), pid))
    log_activity("rank.create", (b.get("name") or "").strip()[:80] or domain, "project", pid,
                 detail={"domain": domain, "keywords": added, "country": country, "competitors": comps})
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
        old = _project_brief(c, pid)
        if not old:
            abort(404)
        rank.update_project(c, pid, **f)
    changes = {k: [old.get(k), v] for k, v in f.items() if old.get(k) != v}
    if changes:
        log_activity("rank.update", old["name"] or old["domain"], "project", pid, detail={"changes": changes})
    return jsonify({"ok": True})


@app.delete("/api/rank/projects/<pid>")
def rank_delete(pid):
    with rank_db()() as c:
        old = _project_brief(c, pid)
        n = c.execute("select count(*) from rt_keywords where project_id = %s", (pid,)).fetchone()[0]
        rank.delete_project(c, pid)
    if old:
        log_activity("rank.delete", old["name"] or old["domain"], "project", pid,
                     detail={"domain": old["domain"], "keywords": n})
    return jsonify({"ok": True})


@app.post("/api/rank/projects/<pid>/keywords")
def rank_add_keywords(pid):
    keywords = _keyword_list((request.get_json(force=True) or {}).get("keywords"))
    with rank_db()() as c:
        p = c.execute("select country, lang, coalesce(nullif(name, ''), domain) from rt_projects where id = %s", (pid,)).fetchone()
        if not p:
            abort(404)
        added = rank.add_keywords(c, pid, keywords, _volumes(keywords, p[0], p[1]))
    if added:
        log_activity("rank.kw_add", p[2], "project", pid, detail={"added": added, "keywords": keywords[:25]})
    return jsonify({"added": added, "skipped": len(keywords) - added})


@app.post("/api/rank/projects/<pid>/keywords/delete")
def rank_delete_keywords(pid):
    ids = [int(i) for i in (request.get_json(force=True) or {}).get("ids", [])][:2000]
    with rank_db()() as c:
        old = _project_brief(c, pid)
        names = [r[0] for r in c.execute("select keyword from rt_keywords where project_id = %s and id = any(%s) order by keyword",
                                         (pid, ids)).fetchall()]
        rank.delete_keywords(c, pid, ids)
    if old and names:
        log_activity("rank.kw_remove", old["name"] or old["domain"], "project", pid,
                     detail={"removed": len(names), "keywords": names[:25]})
    return jsonify({"ok": True})


@app.post("/api/rank/projects/<pid>/check")
def rank_check(pid):
    key = kw.load_env().get("SERPER_API_KEY")
    if not key:
        return jsonify({"error": "SERPER_API_KEY is not set."}), 400
    res = rank.run_checks(rank_db(), key, pid=pid, mode="today", budget_s=200)
    if res.get("checked") or res.get("errors"):
        with rank_db()() as c:
            old = _project_brief(c, pid) or {}
        log_activity("rank.check", old.get("name") or old.get("domain") or pid, "project", pid,
                     detail={k: res.get(k) for k in ("checked", "credits", "remaining")} | {"errors": len(res.get("errors") or [])})
    return jsonify(res)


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
        old = _project_brief(c, pid) or {}
    log_activity("rank.site", old.get("name") or row[0], "project", pid, detail={"dr": m.get("dr"), "ref_domains": m.get("ref_domains")})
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
    if used or any(x.get("kd") is not None for x in rows):
        log_activity("search.kd", _run_label(r["meta"]), "run", rid,
                     detail={"keywords": len(keywords), "searches": used, "sample": keywords[:10]})
    errs = [l.strip(" !") for l in logs if l.strip().startswith("!")]
    return jsonify({"searches": used, "rows": rows, "meta": {k: r["meta"][k] for k in ("avg_kd", "median_kd")},
                    "error": errs[-1] if errs and not any(x.get("kd") is not None for x in rows) else None})


@app.get("/api/activity")
def activity():
    """Team activity, newest first. Filters: email, kind (auth|search|rank), target=<kind>:<id>, before=<id>."""
    a = request.args
    try:
        limit = max(1, min(int(a.get("limit") or 60), 200))
        before = int(a["before"]) if a.get("before") else None
    except ValueError:
        return jsonify({"error": "bad paging"}), 400
    kind = a.get("kind") if a.get("kind") in ("auth", "search", "rank") else None
    target = tuple(a["target"].split(":", 1)) if ":" in (a.get("target") or "") else None
    st = store()
    items = st.list_activity(limit=limit + 1, before=before, email=a.get("email") or None, kind=kind, target=target)
    out = {"items": items[:limit], "more": len(items) > limit}
    if a.get("people"):
        out["people"] = st.activity_people()
    return jsonify(out)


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
    if res.get("checked") or res.get("site_refreshed"):
        log_activity("rank.cron", "Weekly check", who={"email": None, "name": "Scheduled check"},
                     detail={k: res.get(k) for k in ("checked", "credits", "site_refreshed")} | {"errors": len(res.get("errors") or [])})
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
