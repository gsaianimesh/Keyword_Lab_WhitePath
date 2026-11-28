"""
Keyword Lab: local web UI for kw.py.

    python app.py            # http://127.0.0.1:8765
    python app.py --port 9000 --open
"""

import argparse
import json
import re
import threading
import time
import traceback
import uuid
import webbrowser

import requests
from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import kw

app = Flask(__name__, static_folder="static", static_url_path="/static")
JOBS = {}
RUN_ID = re.compile(r"^[a-z0-9-]+_[a-z]{2}_\d{8}-\d{6}$")


def run_path(rid, ext):
    if not RUN_ID.match(rid):
        abort(404)
    p = kw.OUT_DIR / f"{rid}.{ext}"
    if not p.exists():
        abort(404)
    return p


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


_apify_plan = {}


def apify_plan():
    """Apify plan id (e.g. FREE). Free API call, cached for the life of the server."""
    if "plan" not in _apify_plan:
        try:
            r = requests.get("https://api.apify.com/v2/users/me", timeout=8,
                             headers={"Authorization": "Bearer " + kw.load_env().get("APIFY_TOKEN", "")})
            _apify_plan["plan"] = ((r.json().get("data") or {}).get("plan") or {}).get("id")
        except Exception:
            return None
    return _apify_plan["plan"]


_credit = {"t": 0, "v": None}


def apify_credit():
    """{'used', 'limit', 'left'} in USD for this billing cycle, or None. Cached for 60 s."""
    if time.time() - _credit["t"] < 60:
        return _credit["v"]
    _credit["t"], _credit["v"] = time.time(), _apify_credit()
    return _credit["v"]


def _apify_credit():
    try:
        r = requests.get("https://api.apify.com/v2/users/me/limits", timeout=8,
                         headers={"Authorization": "Bearer " + kw.load_env().get("APIFY_TOKEN", "")})
        d = r.json()["data"]
        used, limit = float(d["current"]["monthlyUsageUsd"]), float(d["limits"]["maxMonthlyUsageUsd"])
        return {"used": round(used, 2), "limit": limit, "left": round(max(0.0, limit - used), 2)}
    except Exception:
        return None


@app.get("/api/config")
def config():
    try:
        be = kw.make_backend()
        backend = {"kind": be.kind, "label": be.label, "paid": be.paid, "error": None, "notice": None,
                   "per_keyword_usd": be.per_keyword_usd}
    except RuntimeError as e:
        backend = {"kind": "free", "label": "Free", "paid": False, "error": str(e), "notice": None, "per_keyword_usd": 0}
    if backend["kind"] in ("apify", "apify-labs"):
        backend["credit"] = apify_credit()
    if backend["kind"] == "apify" and apify_plan() == "FREE":
        backend["notice"] = ("Your Apify account is on the free plan, so the DataForSEO gateway actor runs in trial "
                             "mode: 1 request and 10 results per run, 10 runs in total. Set KW_BACKEND=apify-labs "
                             "in .env to use the free-plan actors instead.")
    return jsonify({
        "backend": backend,
        "sources": kw.sources(),
        "countries": [{"code": c, "name": n} for c, (_, n) in sorted(kw.COUNTRIES.items(), key=lambda x: x[1][1])],
        "languages": [{"code": c, "name": n} for c, n in kw.LANGUAGES.items()],
    })


@app.post("/api/research")
def start_research():
    b = request.get_json(force=True) or {}
    seeds = [s for s in (b.get("seeds") or []) if isinstance(s, str) and s.strip()][:20]
    if not seeds:
        return jsonify({"error": "Add at least one seed keyword."}), 400
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "seeds": seeds, "status": "running", "log": [], "step": None, "steps": [],
           "run_id": None, "error": None, "started": time.time()}
    free = bool(b.get("free"))
    serp_kd = bool(b.get("serp_kd", True))
    job["steps"] = kw.plan_steps(free=free, use_autocomplete=bool(b.get("autocomplete", True)), serp_kd=serp_kd)
    JOBS[jid] = job

    def log(msg):
        job["log"].append({"t": round(time.time() - job["started"], 1), "msg": msg})

    def step(name):
        job["step"] = name

    def work():
        try:
            res = kw.research(seeds, country=b.get("country") or "in", lang=b.get("lang") or "en",
                              limit=int(b.get("limit", 200)), depth=int(b.get("depth", 1)),
                              min_volume=int(b.get("min_volume", 0)),
                              use_autocomplete=bool(b.get("autocomplete", True)),
                              free=free, use_cache=not b.get("no_cache"), serp_kd=serp_kd,
                              deep=bool(b.get("deep", True)),
                              kd_limit=int(b.get("kd_limit", 50)), log=log, step=step)
            job["run_id"] = kw.save_run(res)
            job["status"] = "done"
        except Exception as e:
            job["error"] = str(e) or e.__class__.__name__
            job["status"] = "error"
            log("Error: " + job["error"])
            traceback.print_exc()

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"job": jid})


@app.get("/api/jobs/<jid>")
def job_status(jid):
    job = JOBS.get(jid)
    if not job:
        abort(404)
    return jsonify(job)


@app.get("/api/runs")
def runs():
    out = []
    for p in kw.OUT_DIR.glob("*.json"):
        try:
            meta = json.loads(p.read_text(encoding="utf-8"))["meta"]
            meta.setdefault("id", p.stem)
            out.append(meta)
        except Exception:
            continue
    out.sort(key=lambda m: m.get("created") or "", reverse=True)
    return jsonify(out)


@app.get("/api/runs/<rid>")
def run(rid):
    return send_file(run_path(rid, "json"), mimetype="application/json")


@app.get("/api/runs/<rid>/xlsx")
def run_xlsx(rid):
    p = run_path(rid, "xlsx")
    return send_file(p, as_attachment=True, download_name=p.name)


@app.delete("/api/runs/<rid>")
def delete_run(rid):
    for ext in ("json", "xlsx"):
        p = kw.OUT_DIR / f"{rid}.{ext}"
        if RUN_ID.match(rid) and p.exists():
            p.unlink()
    return jsonify({"ok": True})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="open the browser")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}"
    print(f"Keyword Lab running at {url}")
    if a.open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=a.port, debug=False, threaded=True)
