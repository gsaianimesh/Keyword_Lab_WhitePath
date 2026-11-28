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

import kw
from store import get_store, setting

app = Flask(__name__, static_folder="static", static_url_path="/static")
APP_PASSWORD = setting("APP_PASSWORD")
app.secret_key = setting("SECRET_KEY") or hashlib.sha256(f"kl|{APP_PASSWORD or 'local'}".encode()).hexdigest()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")),
                  PERMANENT_SESSION_LIFETIME=dt.timedelta(days=30))
AUTH_TOKEN = hashlib.sha256(f"auth|{APP_PASSWORD}".encode()).hexdigest()  # changing the password signs everyone out


def store():
    return get_store(kw.OUT_DIR, kw.CACHE_DIR / "jobs")


# ---------------------------------------------------------------- password gate

@app.before_request
def gate():
    if not APP_PASSWORD or request.path in ("/login", "/favicon.ico") or request.path.startswith("/static/"):
        return None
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


@app.get("/api/config")
def config():
    try:
        be = kw.make_backend()
        backend = {"kind": be.kind, "label": be.label, "paid": be.paid, "error": None, "notice": None,
                   "per_keyword_usd": be.per_keyword_usd}
    except RuntimeError as e:
        backend = {"kind": "free", "label": "Free", "paid": False, "error": str(e), "notice": None, "per_keyword_usd": 0}
    if backend["kind"] in ("apify", "apify-labs"):
        info = apify_info()
        backend["credit"] = info["credit"]
        if backend["kind"] == "apify" and info["plan"] == "FREE":
            backend["notice"] = ("Your Apify account is on the free plan, so the DataForSEO gateway actor runs in trial "
                                 "mode: 1 request and 10 results per run. Set KW_BACKEND=apify-labs to use the free-plan actors.")
    return jsonify({
        "backend": backend,
        "sources": kw.sources(),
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
                           kd_limit=int(b.get("kd_limit", 50)), deep=bool(b.get("deep", True)))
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
