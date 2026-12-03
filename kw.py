"""
In-house keyword research (Ahrefs Keywords Explorer replacement).

Sources (each optional, switched on by keys in .env)
  - Google Autocomplete (free): long-tail + question ideas
  - Metrics backend (KW_BACKEND):
      dataforseo  - DataForSEO API direct (cheapest per keyword, needs a deposit)
      apify-labs  - DataForSEO data through Apify actors, works on the free Apify plan (~$0.003/keyword)
      apify       - DataForSEO gateway actor on Apify (paid Apify plan only)
  - Google Ads API (free): Keyword Planner ideas + volumes. See google_ads.py
  - Serper.dev + Tranco (free tier): in-house keyword difficulty from the Google top 10. See kd.py
  - Intent rules (free) for anything still missing intent

CLI
  python kw.py "corporate gifting"                       # India, English
  python kw.py "corporate gifting" "employee gifts" --country us
  python kw.py "corporate gifting" --free                # only free sources
  python kw.py --balance                                 # DataForSEO credit (direct backend)

Web UI
  python app.py
"""

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import google_ads
import kd as kdlib

HERE = Path(__file__).resolve().parent
# On Vercel the code folder is read-only; /tmp is the only writable place (kept while an instance is warm).
CACHE_DIR = Path(os.environ.get("KW_CACHE_DIR") or ("/tmp/kwlab-cache" if os.environ.get("VERCEL") else HERE / ".cache"))
OUT_DIR = HERE / "output"
DFS_API = "https://api.dataforseo.com/v3"
APIFY_API = "https://api.apify.com/v2"

# ISO alpha-2 -> (Google/DataForSEO location code, name). Code = 2000 + ISO numeric.
COUNTRIES = {
    "in": (2356, "India"), "us": (2840, "United States"), "gb": (2826, "United Kingdom"),
    "ae": (2784, "United Arab Emirates"), "sg": (2702, "Singapore"), "au": (2036, "Australia"),
    "ca": (2124, "Canada"), "de": (2276, "Germany"), "sa": (2682, "Saudi Arabia"),
    "qa": (2634, "Qatar"), "nz": (2554, "New Zealand"), "ie": (2372, "Ireland"),
    "fr": (2250, "France"), "nl": (2528, "Netherlands"), "my": (2458, "Malaysia"),
    "id": (2360, "Indonesia"), "ph": (2608, "Philippines"), "za": (2710, "South Africa"),
    "ng": (2566, "Nigeria"), "ke": (2404, "Kenya"), "bd": (2050, "Bangladesh"),
    "np": (2524, "Nepal"), "lk": (2144, "Sri Lanka"), "pk": (2586, "Pakistan"),
}
ALIASES = {"uk": "gb"}
LANGUAGES = {"en": "English", "hi": "Hindi", "ar": "Arabic", "de": "German", "fr": "French",
             "es": "Spanish", "nl": "Dutch", "id": "Indonesian", "ms": "Malay"}

QUESTION_WORDS = ("how", "what", "what's", "whats", "why", "when", "where", "which", "who", "is",
                  "are", "can", "does", "do", "should", "will")
STOPWORDS = {"a", "an", "the", "for", "of", "in", "on", "to", "and", "or", "with", "at",
             "by", "from", "near", "me", "my", "is", "are", "best", "top", "vs"}


def noop(*_a, **_k):
    pass


# ---------------------------------------------------------------- env

ENV_KEYS = re.compile(r"^(KW_|APIFY_|DATAFORSEO_|GOOGLE_ADS_|SERPER_)")


def load_env():
    """Settings from environment variables (Vercel) overlaid with the local .env file."""
    env = {k: v for k, v in os.environ.items() if ENV_KEYS.match(k) and v}
    p = HERE / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


# ---------------------------------------------------------------- cache

def _cache_path(endpoint, payload):
    key = hashlib.sha1((endpoint + json.dumps(payload, sort_keys=True)).encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def cache_get(endpoint, payload):
    p = _cache_path(endpoint, payload)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def cache_put(endpoint, payload, data):
    CACHE_DIR.mkdir(exist_ok=True)
    _cache_path(endpoint, payload).write_text(json.dumps(data), encoding="utf-8")


def task_ok(data):
    try:
        return data["tasks"][0]["status_code"] == 20000
    except (KeyError, IndexError, TypeError):
        return False


def task_msg(data):
    try:
        t = data["tasks"][0]
        return f"{t.get('status_code')} {t.get('status_message')}"
    except (KeyError, IndexError, TypeError):
        return "no task in response"


def result0(data):
    try:
        return data["tasks"][0]["result"][0] or {}
    except (KeyError, IndexError, TypeError):
        return {}


def result_list(data):
    try:
        return data["tasks"][0]["result"] or []
    except (KeyError, IndexError, TypeError):
        return []


def chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


# ---------------------------------------------------------------- rows

def empty_row(keyword, source):
    return {"keyword": keyword, "volume": None, "cpc": None, "competition": None, "kd": None,
            "intent": None, "trend": [], "source": source}


def trend_list(monthly):
    if not monthly:
        return []
    ms = sorted(monthly, key=lambda m: (m.get("year", 0), m.get("month", 0)))[-12:]
    return [int(m.get("search_volume") or 0) for m in ms]


def trend_end(monthly):
    """'YYYY-MM' of the last month in a monthly_searches list (labels the trend in the UI)."""
    if not monthly:
        return None
    m = max(monthly, key=lambda m: (m.get("year", 0), m.get("month", 0)))
    return f"{int(m.get('year', 0)):04d}-{int(m.get('month', 0)):02d}" if m.get("year") else None


def row_from_labs(item, source):
    """DataForSEO Labs item (keyword_info / keyword_properties / search_intent_info)."""
    kd = item.get("keyword_data") or item  # related_keywords nests under keyword_data
    info = kd.get("keyword_info") or {}
    props = kd.get("keyword_properties") or {}
    intent = kd.get("search_intent_info") or {}
    return {
        "keyword": (kd.get("keyword") or "").lower().strip(),
        "volume": info.get("search_volume"),
        "cpc": info.get("cpc"),
        "competition": info.get("competition_level") or info.get("competition"),
        "kd": props.get("keyword_difficulty"),
        "intent": intent.get("main_intent"),
        "trend": trend_list(info.get("monthly_searches")),
        "trend_end": trend_end(info.get("monthly_searches")),
        "source": source,
    }


def row_from_ads(item):
    return {
        "keyword": (item.get("keyword") or "").lower().strip(),
        "volume": item.get("search_volume"),
        "cpc": item.get("cpc"),
        "competition": item.get("competition"),
        "kd": None,
        "intent": None,
        "trend": trend_list(item.get("monthly_searches")),
        "trend_end": trend_end(item.get("monthly_searches")),
        "source": "google ads",
    }


def row_from_flat(item, source):
    """Flat rows from the Apify keyword actors (search_volume, keyword_difficulty, search_intent...)."""
    comp = item.get("competition_level") or item.get("competition")
    return {
        "keyword": (item.get("keyword") or "").lower().strip(),
        "volume": item.get("search_volume"),
        "cpc": item.get("cpc"),
        "competition": comp if isinstance(comp, str) else None,
        "kd": item.get("keyword_difficulty"),
        "intent": item.get("search_intent"),
        "trend": trend_list(item.get("monthly_searches")),
        "trend_end": trend_end(item.get("monthly_searches")),
        "source": source,
    }


def merge(rows, new):
    """Keep the richest row per keyword."""
    k = new["keyword"]
    if not k:
        return
    old = rows.get(k)
    if old is None:
        rows[k] = new
        return
    for f in ("volume", "cpc", "competition", "kd", "intent", "trend", "trend_end"):
        if old.get(f) in (None, "", []) and new.get(f) not in (None, "", []):
            old[f] = new[f]
    if new["source"] not in old["source"]:
        old["source"] += f", {new['source']}"


# ---------------------------------------------------------------- metrics backends
# A backend implements:
#   ideas(seeds, ctx)    -> rows (keyword ideas with metrics)
#   enrich(keywords, ctx) -> rows (metrics for keywords that still lack volume or KD)

class Backend:
    kind = "free"
    label = "Free sources only"
    paid = False
    can_enrich = True
    per_keyword_usd = 0.0

    def __init__(self, use_cache=True, log=noop):
        self.use_cache = use_cache
        self.log = log
        self.spent = 0.0
        self.warnings = []

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)
            self.log("  ! " + msg)

    def ideas(self, seeds, ctx):
        return []

    def enrich(self, keywords, ctx):
        return []


class DFSBackend(Backend):
    """Anything that speaks raw DataForSEO: post_many([(endpoint, payload)]) -> [response]."""

    def post_many(self, calls):
        raise NotImplementedError

    def _split_cached(self, calls):
        out, todo = [None] * len(calls), []
        for i, (ep, payload) in enumerate(calls):
            hit = cache_get(ep, payload) if self.use_cache else None
            if hit is not None:
                out[i] = hit
            else:
                todo.append(i)
        if len(todo) < len(calls):
            self.log(f"  {len(calls) - len(todo)} of {len(calls)} calls served from cache ($0)")
        return out, todo

    def ideas(self, seeds, ctx):
        base = {"location_code": ctx["loc"], "language_code": ctx["lang"]}
        calls = []
        for seed in seeds:
            calls.append(("dataforseo_labs/google/keyword_suggestions/live",
                          {**base, "keyword": seed, "limit": ctx["limit"], "include_seed_keyword": True}))
            if ctx["depth"]:
                calls.append(("dataforseo_labs/google/related_keywords/live",
                              {**base, "keyword": seed, "depth": ctx["depth"], "limit": ctx["limit"]}))
        rows = []
        for (ep, _), d in zip(calls, self.post_many(calls)):
            res = result0(d)
            items = list(res.get("items") or [])
            if res.get("seed_keyword_data"):
                items.append(res["seed_keyword_data"])
            src = "suggestions" if "suggestions" in ep else "related"
            rows += [row_from_labs(it, src) for it in items]
            self.log(f"  {src}: {len(items)}")
        return rows

    def enrich(self, keywords, ctx):
        base = {"location_code": ctx["loc"], "language_code": ctx["lang"]}
        rows = []
        calls = [("dataforseo_labs/google/keyword_overview/live", {**base, "keywords": b})
                 for b in chunks(keywords, 700)]
        for d in self.post_many(calls):
            rows += [row_from_labs(it, "overview") for it in result0(d).get("items") or []]
        have = {r["keyword"] for r in rows if r["volume"] is not None}
        still = [k for k in keywords if k not in have and len(k) <= 80 and len(k.split()) <= 10]
        if still:
            self.log(f"  Google Ads volume fallback for {len(still)} keywords...")
            calls = [("keywords_data/google_ads/search_volume/live", {**base, "keywords": b})
                     for b in chunks(still, 1000)]
            for d in self.post_many(calls):
                rows += [row_from_ads(it) for it in result_list(d)]
        return rows


class DataForSEO(DFSBackend):
    kind = "dataforseo"
    label = "DataForSEO (direct)"
    paid = True
    per_keyword_usd = 0.0002

    def __init__(self, login, password, **kw):
        super().__init__(**kw)
        token = base64.b64encode(f"{login}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

    def post_many(self, calls):
        out, todo = self._split_cached(calls)
        for i in todo:
            ep, payload = calls[i]
            r = requests.post(f"{DFS_API}/{ep}", headers=self.headers, json=[payload], timeout=180)
            r.raise_for_status()
            data = r.json()
            self.spent += float(data.get("cost") or 0)
            if task_ok(data):
                cache_put(ep, payload, data)
            else:
                self.log(f"  ! {ep}: {task_msg(data)}")
            out[i] = data
        return out

    def balance(self):
        r = requests.get(f"{DFS_API}/appendix/user_data", headers=self.headers, timeout=60)
        r.raise_for_status()
        return r.json()["tasks"][0]["result"][0].get("money", {}).get("balance")


class ApifyRunner:
    """Run an Apify actor synchronously, with caching, cost accounting and plan-limit warnings."""

    def __init__(self, token, backend):
        self.headers = {"Authorization": f"Bearer {token}"}
        self.be = backend

    def run(self, actor, inp, max_usd=None):
        ck = f"apify|{actor}"
        if self.be.use_cache:
            hit = cache_get(ck, inp)
            if hit is not None:
                return hit
        params = {"waitForFinish": 240}
        if max_usd:
            params["maxTotalChargeUsd"] = round(max_usd, 2)
        r = requests.post(f"{APIFY_API}/acts/{actor}/runs", headers=self.headers, params=params, json=inp, timeout=300)
        if not r.ok:
            raise RuntimeError(f"Apify {actor}: {r.status_code} {r.text[:300]}")
        run = r.json()["data"]
        while run["status"] in ("READY", "RUNNING"):
            r = requests.get(f"{APIFY_API}/actor-runs/{run['id']}", headers=self.headers,
                             params={"waitForFinish": 60}, timeout=90)
            r.raise_for_status()
            run = r.json()["data"]
        items = requests.get(f"{APIFY_API}/datasets/{run['defaultDatasetId']}/items", headers=self.headers,
                             params={"clean": "true", "format": "json"}, timeout=120).json()
        self._account(run, actor)
        if run["status"] not in ("SUCCEEDED", "ABORTED") or (run["status"] == "ABORTED" and not items):
            raise RuntimeError(f"Apify {actor} run {run['status']}: {run.get('statusMessage') or ''}")
        if items and run["status"] == "SUCCEEDED":
            cache_put(ck, inp, items)
        return items

    _prices = {}

    def _event_prices(self, actor, run):
        """{event: usd} for this actor. Pay-per-event charges aren't in usageTotalUsd."""
        if actor not in self._prices:
            pi = run.get("pricingInfo")
            if not pi:
                d = requests.get(f"{APIFY_API}/acts/{actor}", timeout=30).json().get("data") or {}
                pi = (d.get("pricingInfos") or [{}])[-1]
            plan = (run.get("options") or {}).get("userPlan") or "FREE"
            prices = {}
            for name, ev in ((pi.get("pricingPerEvent") or {}).get("actorChargeEvents") or {}).items():
                tiers = ev.get("eventTieredPricingUsd") or {}
                p = ev.get("eventPriceUsd")
                if p is None and tiers:
                    p = (tiers.get(plan) or tiers.get("FREE") or next(iter(tiers.values()))).get("tieredEventPriceUsd")
                prices[name] = float(p or 0)
            self._prices[actor] = prices
        return self._prices[actor]

    def _account(self, run, actor):
        try:
            run = requests.get(f"{APIFY_API}/actor-runs/{run['id']}", headers=self.headers, timeout=30).json()["data"]
            # usageTotalUsd includes pay-per-event charges but can lag a moment after the run ends,
            # so take whichever is larger: it, or the charged events priced from the actor's price list.
            try:
                prices = self._event_prices(actor, run)
            except Exception:
                prices = {}
            charged = sum(n * prices.get(e, 0) for e, n in (run.get("chargedEventCounts") or {}).items())
            self.be.spent += max(charged, float(run.get("usageTotalUsd") or 0))
        except Exception as e:
            self.be.log(f"  (could not read Apify run cost: {e})")
        try:
            log = requests.get(f"{APIFY_API}/logs/{run['id']}", headers=self.headers, timeout=30).text
            for line in log.splitlines():
                if re.search(r"free trial|free apify plan|free plan can|maximum of \d+ items|available on paid", line, re.I):
                    msg = re.sub(r"^\S+\s+(\[[^\]]+\]\s+)?(INFO|WARN|WARNING)\s+", "", line.strip())
                    if re.search(r"run \d+ of \d+ today", msg):  # daily allowance, not a problem
                        self.be.log(f"  Apify ({actor.split('~')[-1]}): {msg[:160]}")
                    else:
                        self.be.warn(f"Apify ({actor.split('~')[-1]}): {msg[:220]}")
                    break
        except Exception:
            pass  # log scan is best-effort


class ApifyDFS(DFSBackend):
    """DataForSEO through the Apify actor clearpath~dataforseo (paid Apify plan). One batch = one run."""
    kind = "apify"
    label = "DataForSEO via Apify gateway"
    paid = True
    per_keyword_usd = 0.0006

    def __init__(self, token, actor="clearpath~dataforseo", **kw):
        super().__init__(**kw)
        self.actor = actor
        self.runner = ApifyRunner(token, self)

    def post_many(self, calls):
        out, todo = self._split_cached(calls)
        if not todo:
            return out
        self.log(f"  Apify run: {len(todo)} DataForSEO call(s)...")
        items = self.runner.run(self.actor, {"outputFormat": "tasks",
                                             "requests": [{"path": calls[i][0], "payload": calls[i][1]} for i in todo]})
        by_req = {}
        for row in items:
            by_req.setdefault(row.get("request_index"), []).append(row)
        for n, i in enumerate(todo, 1):  # request_index is 1-based, in order of `requests`
            rows = by_req.get(n, [])
            ep, payload = calls[i]
            if len(rows) == 1 and "result" in rows[0]:
                row = rows[0]
                data = {"tasks": [{"status_code": row.get("status_code"), "status_message": row.get("status_message"),
                                   "result": row.get("result")}]}
            elif rows:  # a call too big for one row arrives as one row per item
                data = {"tasks": [{"status_code": 20000, "status_message": "Ok.", "result": [{"items": rows}]}]}
            else:
                data = {"tasks": [{"status_code": None, "status_message": "no rows returned", "result": None}]}
            if task_ok(data):
                cache_put(ep, payload, data)
            else:
                self.log(f"  ! {ep}: {task_msg(data)}")
            out[i] = data
        return out


class ApifyLabs(Backend):
    """DataForSEO Labs data through santhej/dataforseo-labs-keyword-explorer on Apify ($0.003 per keyword,
    works on the free Apify plan): keyword suggestions + related keywords with volume, CPC, KD and intent.

    No paid enrichment of Autocomplete keywords: every Apify actor that measures a keyword *list* caps the
    free plan at 25-50 keywords per run (tested Nov 2026), so those get volumes from the Google Ads API
    and KD from the in-house SERP check instead, when configured."""
    kind = "apify-labs"
    label = "DataForSEO via Apify"
    paid = True
    can_enrich = False
    per_keyword_usd = 0.003
    LABS_LOCATIONS = {2840, 2826, 2124, 2036, 2356, 2276, 2250, 2724, 2380, 2528, 2392, 2076, 2710, 2784}

    def __init__(self, token, ideas_actor, **kw):
        super().__init__(**kw)
        self.runner = ApifyRunner(token, self)
        self.ideas_actor = ideas_actor

    def ideas(self, seeds, ctx):
        if ctx["loc"] not in self.LABS_LOCATIONS:
            self.warn(f"The Apify ideas actor doesn't cover {ctx['country_name']}; using Autocomplete ideas only.")
            return []
        jobs = []
        for seed in seeds:
            for mode in ["keyword_suggestions"] + (["related_keywords"] if ctx["depth"] else []):
                jobs.append((seed, mode, {"mode": mode, "seedKeyword": seed, "locationCode": str(ctx["loc"]),
                                          "languageCode": ctx["lang"], "limit": ctx["limit"]}))

        def go(job):
            seed, mode, inp = job
            try:
                return seed, mode, self.runner.run(self.ideas_actor, inp, max_usd=ctx["limit"] * 0.004 + 0.1), None
            except Exception as e:
                return seed, mode, [], str(e)

        rows = []
        with ThreadPoolExecutor(max_workers=4) as ex:
            for seed, mode, items, err in ex.map(go, jobs):
                src = "suggestions" if mode == "keyword_suggestions" else "related"
                if err:
                    self.log(f"  ! {src} for '{seed}': {err}")
                    continue
                rows += [row_from_flat(it, src) for it in items if it.get("data_status", "ok") == "ok"]
                self.log(f"  {src} '{seed}': {len(items)}")
        return rows



def make_backend(kind=None, use_cache=True, log=noop):
    env = load_env()
    kind = (kind or env.get("KW_BACKEND") or "auto").lower()
    has_dfs = env.get("DATAFORSEO_LOGIN") and env.get("DATAFORSEO_PASSWORD")
    has_apify = bool(env.get("APIFY_TOKEN"))
    if kind == "auto":
        kind = "dataforseo" if has_dfs else "apify-labs" if has_apify else "free"
    if kind == "dataforseo":
        if not has_dfs:
            raise RuntimeError("DataForSEO login/password missing in .env")
        return DataForSEO(env["DATAFORSEO_LOGIN"], env["DATAFORSEO_PASSWORD"], use_cache=use_cache, log=log)
    if kind in ("apify", "apify-labs"):
        if not has_apify:
            raise RuntimeError("APIFY_TOKEN missing in .env")
        if kind == "apify":
            return ApifyDFS(env["APIFY_TOKEN"], env.get("APIFY_ACTOR") or "clearpath~dataforseo",
                            use_cache=use_cache, log=log)
        return ApifyLabs(env["APIFY_TOKEN"], env.get("APIFY_IDEAS_ACTOR") or "eX2444CIbUMWQ9emC",
                         use_cache=use_cache, log=log)
    return Backend(use_cache=use_cache, log=log)


def sources(env=None):
    """What's configured, for the UI."""
    env = env or load_env()
    return {"google_ads": google_ads.configured(env), "serp_kd": kdlib.serp_provider(env) is not None}


def plan_steps(free=False, use_autocomplete=True, serp_kd=True, backend=None):
    env = load_env()
    src = sources(env)
    try:
        be = None if free else make_backend(backend)
    except RuntimeError:
        be = None
    paid = bool(be and be.paid)
    steps = ["autocomplete"] if use_autocomplete else []
    if paid or src["google_ads"]:
        steps.append("ideas")
    if src["google_ads"]:
        steps.append("volume")
    if paid and be.can_enrich:
        steps.append("enrich")
    if src["serp_kd"] and serp_kd:
        steps.append("difficulty")
    return steps + ["cluster"]


# ---------------------------------------------------------------- free: Google Autocomplete

_tls = threading.local()


def _session():
    if not hasattr(_tls, "s"):  # one keep-alive connection per thread
        _tls.s = requests.Session()
        _tls.s.headers["User-Agent"] = "Mozilla/5.0"
    return _tls.s


def _suggest(q, gl, hl):
    """client=chrome returns 15 suggestions (firefox: 10). Drops URL ('NAVIGATION') suggestions."""
    try:
        d = _session().get("https://suggestqueries.google.com/complete/search",
                           params={"client": "chrome", "q": q, "hl": hl, "gl": gl}, timeout=15).json()
        types = (d[4].get("google:suggesttype") if len(d) > 4 and isinstance(d[4], dict) else None) or []
        return [s.strip().lower() for i, s in enumerate(d[1])
                if (i >= len(types) or types[i] != "NAVIGATION") and "://" not in s and not s.startswith("www.")]
    except Exception:
        return []


def _suggest_all(queries, gl, hl, workers=8):
    out = set()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for sugs in ex.map(lambda q: _suggest(q, gl, hl), queries):
            out.update(s for s in sugs if s)
    return out


def autocomplete(seed, gl="in", hl="en", deep=False, deep_phrases=8):
    """Expand a seed via Google Autocomplete: seed, seed+a..z, question/modifier variants.
    deep=True also expands the most common next words ('<seed> companies', '<seed> ideas'...) with a..z,
    which is how city/brand/long-tail variants surface (benchmark: 33 -> 59 of Semrush's top 100)."""
    queries = [seed]
    queries += [f"{seed} {c}" for c in "abcdefghijklmnopqrstuvwxyz"]
    queries += [f"{w} {seed}" for w in ("how", "what", "why", "which", "best", "top", "is", "can", "where")]
    queries += [f"{seed} {m}" for m in ("for", "vs", "near me", "price", "ideas", "online", "with", "in", "meaning")]
    out = _suggest_all(queries, gl, hl)
    if deep:
        nxt = {}
        for k in out:
            if k.startswith(seed + " "):
                w = k[len(seed) + 1:].split(" ")[0]
                if len(w) > 2 and w not in STOPWORDS:
                    nxt[w] = nxt.get(w, 0) + 1
        phrases = [f"{seed} {w}" for w, _ in sorted(nxt.items(), key=lambda x: -x[1])[:deep_phrases]]
        out |= _suggest_all([f"{p} {c}" for p in phrases for c in " abcdefghijklmnopqrstuvwxyz"], gl, hl, workers=12)
    return out


def relevant(keyword, seeds):
    """Keeps Planner ideas on-topic: shares at least one meaningful word with a seed."""
    t = tokens(keyword)
    return any(t & tokens(s) for s in seeds)


# ---------------------------------------------------------------- clustering & scoring

def tokens(kw):
    toks = set()
    for t in re.findall(r"[a-z0-9]+", kw.lower()):
        if t in STOPWORDS or t in QUESTION_WORDS:
            continue
        if len(t) > 5 and t.endswith("ing"):
            t = t[:-3]  # gifting -> gift
        elif len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]  # gifts -> gift
        toks.add(t)
    return frozenset(toks)


def cluster(rows, seeds=()):
    """Greedy topic grouping. Seed words are stripped first (every keyword in a seed search shares
    them), so keywords group on their modifiers: 'diwali', 'for employees', 'hampers'...
    Highest-volume (then shortest) keyword heads each cluster; others join on token overlap."""
    seed_toks = [(tokens(s), s) for s in seeds if tokens(s)]
    ordered = sorted(rows, key=lambda r: (-(r["volume"] or 0), len(r["keyword"])))
    heads = []  # (tokens, head keyword)
    seed_heads = {}
    for r in ordered:
        t, stripped = tokens(r["keyword"]), False
        for st, s in seed_toks:
            if st <= t:
                t, stripped = t - st, True
                if not t:  # the seed itself (or seed + filler words)
                    r["cluster"] = seed_heads.setdefault(s, r["keyword"])
                break
        if stripped and not t:
            continue
        min_sub = 1 if stripped else 2
        best = None
        for ht, hk in heads:
            if not t or not ht:
                continue
            if len(t & ht) / len(t | ht) >= 0.5 or (ht <= t and len(ht) >= min_sub):
                best = hk
                break
        if best is None:
            heads.append((t, r["keyword"]))
            best = r["keyword"]
        r["cluster"] = best
    return rows


def opportunity(r):
    if r["kd"] is None or r["volume"] is None:
        return None
    return round(r["volume"] / (r["kd"] + 10), 1)


def kd_label(kd):
    """Keyword Lab's own competition scale (site strength of the Google top 10). It runs well below
    Ahrefs / Keywords Everywhere KD on the same keyword, so it is labelled as competition, not 'easy'."""
    if kd is None:
        return ""
    return "Low" if kd < 30 else "Medium" if kd < 50 else "High" if kd < 70 else "Very high"


# Words that drag in off-topic Autocomplete/Planner ideas ("youtube chief marketing officer", "mentor quotes").
# Editable per search in Options; whole-word match.
NOISE_WORDS = ["youtube", "facebook", "instagram", "linkedin", "twitter", "tiktok", "reddit", "quora", "wikipedia",
               "netflix", "spotify", "lyrics", "song", "songs", "movie", "movies", "film", "series", "episode", "game",
               "games", "meme", "memes", "wallpaper", "wallpapers", "quotes", "tattoo", "drawing", "cartoon", "anime"]


def seed_match(keyword, seeds):
    """True if the keyword contains every meaningful word of at least one seed (word order free, plurals ok)."""
    t = tokens(keyword)
    return any(tokens(s) <= t for s in seeds if tokens(s))


ARTICLES = {"a", "an", "the"}


def dup_key(keyword):
    """Words that make two phrasings the same search: order-free, singular/plural, ignoring a/an/the.
    Question words, 'near me', 'best' etc. are kept, because they change what the searcher wants."""
    out = set()
    for w in re.findall(r"[a-z0-9]+", keyword.lower()):
        if w in ARTICLES:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return frozenset(out)


def _natural_order(keyword, seeds):
    """1 if the keyword keeps some seed's words in the seed's order ('fractional cmo', not 'cmo fractional')."""
    ws = keyword.split()
    for s in seeds:
        it = iter(ws)
        if all(any(w == x or w.rstrip("s") == x.rstrip("s") for x in it) for w in s.split()):
            return 1
    return 0


def dedupe(rows, seeds=()):
    """Merge near-duplicates: the same words (any order, singular/plural, a/an/the aside) AND the same volume.
    The head is the seed itself or the most natural phrasing; the others are kept on it as r['variants']."""
    groups = {}
    for r in rows:
        groups.setdefault((dup_key(r["keyword"]), r["volume"]), []).append(r)
    out, merged = [], 0
    for (toks, _vol), rs in groups.items():
        if len(rs) == 1 or not toks:
            out += rs
            continue
        rs.sort(key=lambda r: (r["keyword"] not in seeds, -_natural_order(r["keyword"], seeds), r["kd"] is None,
                               len(r["keyword"]), r["keyword"]))
        head = rs[0]
        head["variants"] = [r["keyword"] for r in rs[1:]]
        for r in rs[1:]:  # carry over anything the head lacks
            for f in ("kd", "kd_source", "serp_top", "intent", "cpc", "competition", "trend", "trend_end"):
                if head.get(f) in (None, [], "") and r.get(f) not in (None, [], ""):
                    head[f] = r[f]
        merged += len(rs) - 1
        out.append(head)
    return out, merged


def is_question(kw):
    return kw.split(" ", 1)[0] in QUESTION_WORDS or kw.endswith("?")


# ---------------------------------------------------------------- pipeline

def resolve_country(country):
    cc = ALIASES.get(country.lower(), country.lower())
    if cc not in COUNTRIES:
        raise ValueError(f"unknown country '{country}'. Known: {', '.join(sorted(COUNTRIES))}")
    return cc, *COUNTRIES[cc]


def new_job(seeds, country="in", lang="en", limit=500, depth=1, min_volume=0, use_autocomplete=True,
            free=False, use_cache=True, backend=None, serp_kd=True, kd_limit=50, deep=True, planner_limit=3000,
            strict=True, exclude=None):
    """A resumable pipeline state (plain JSON). Run it with run_step() until state['result'] is set.
    Each step is a separate call, so the web app can run one step per request (fits serverless limits)."""
    seeds = [s.strip().lower() for s in seeds if s and s.strip()]
    if not seeds:
        raise ValueError("give at least one seed keyword")
    cc, loc, country_name = resolve_country(country)
    ctx = {"loc": loc, "lang": lang, "cc": cc, "country_name": country_name,
           "limit": max(10, min(int(limit), 1000)), "depth": max(0, min(int(depth), 4))}
    params = {"seeds": seeds, "min_volume": int(min_volume), "use_autocomplete": bool(use_autocomplete),
              "free": bool(free), "use_cache": bool(use_cache), "backend": backend, "serp_kd": bool(serp_kd),
              "kd_limit": int(kd_limit), "deep": bool(deep), "planner_limit": int(planner_limit),
              "strict": bool(strict),
              "exclude": sorted({w.strip().lower() for w in (NOISE_WORDS if exclude is None else exclude) if w.strip()})}
    return {"params": params, "ctx": ctx, "rows": {}, "spent": 0.0, "warnings": [], "used": [],
            "gads_ok": True, "steps": plan_steps(free, use_autocomplete, serp_kd, backend), "next": 0, "result": None}


def run_step(state, log=print):
    """Run the next step of a job state in place. Returns the step name."""
    p, ctx, rows = state["params"], state["ctx"], state["rows"]
    seeds, cc, loc, lang = p["seeds"], ctx["cc"], ctx["loc"], ctx["lang"]
    name = state["steps"][state["next"]]
    env = load_env()
    be = Backend(log=log) if p["free"] else make_backend(p["backend"], use_cache=p["use_cache"], log=log)
    gads = google_ads.GoogleAds(env, log) if google_ads.configured(env) and state["gads_ok"] else None
    if state["next"] == 0:
        serp_on = p["serp_kd"] and kdlib.serp_provider(env) is not None
        log(f"Sources: {'Autocomplete' if p['use_autocomplete'] else ''}" + (" + Google Ads API" if gads else "")
            + (f" + {be.label}" if be.paid else "") + (" + in-house KD" if serp_on else ""))
        if be.paid and be.label not in state["used"]:
            state["used"].append(be.label)

    def missing(field):
        return [k for k, r in rows.items() if r[field] is None]

    if name == "autocomplete":
        for seed in seeds:
            ac = autocomplete(seed, gl=cc, hl=lang, deep=p["deep"])
            log(f"Autocomplete '{seed}'{' (deep)' if p['deep'] else ''}: {len(ac)} ideas")
            for k in ac:
                merge(rows, empty_row(k, "autocomplete"))

    elif name == "ideas":
        if gads:
            try:
                ideas = gads.ideas(seeds, loc, lang, limit=p["planner_limit"])
                on_topic = [r for r in ideas if relevant(r["keyword"], seeds)]
                log(f"Google Keyword Planner ideas: {len(on_topic)} on-topic (of {len(ideas)})")
                for r in on_topic:
                    merge(rows, r)
                if "Google Ads API" not in state["used"]:
                    state["used"].append("Google Ads API")
            except Exception as e:
                log(f"  ! Google Ads ideas failed: {e}")
                state["gads_ok"] = False
        if be.paid:
            log(f"Fetching keyword ideas for {len(seeds)} seed(s)...")
            for r in be.ideas(seeds, ctx):
                merge(rows, r)

    elif name == "volume":
        todo = missing("volume")
        if gads and todo:
            log(f"Google Ads volumes for {len(todo)} keywords (free)...")
            try:
                for r in gads.metrics(todo, loc, lang):
                    merge(rows, r)
                if "Google Ads API" not in state["used"]:
                    state["used"].append("Google Ads API")
            except Exception as e:
                log(f"  ! Google Ads volumes failed: {e}")

    elif name == "enrich":
        todo = [k for k, r in rows.items() if r["volume"] is None or r["kd"] is None]
        if todo:
            log(f"Metrics for {len(todo)} more keywords...")
            for r in be.enrich(todo, ctx):
                merge(rows, r)

    elif name == "difficulty":
        serp = kdlib.serp_provider(env)
        out, _ = dedupe(_kept(state), seeds)  # score what will be shown: on-topic, no duplicates
        on_topic_first = lambda r: (0 if seed_match(r["keyword"], seeds) else 1, -(r.get("volume") or 0))
        try:
            if serp and (kdlib.estimate_kd(out, serp, cc, lang, limit=p["kd_limit"], log=log, order=on_topic_first)
                         or any(r.get("kd_source") for r in out)):
                if "in-house KD" not in state["used"]:
                    state["used"].append("in-house KD")
        except Exception as e:
            log(f"  ! In-house KD failed: {e}")

    elif name == "cluster":
        if be.paid and not be.can_enrich and not gads and missing("volume"):
            log(f"{len(missing('volume'))} Autocomplete keywords have no volume. Connect the Google Ads API (free) to fill them in.")
        state["result"] = _finalize(state, be, log)

    state["spent"] = round(state["spent"] + be.spent, 6)
    for w in be.warnings:
        if w not in state["warnings"]:
            state["warnings"].append(w)
    state["next"] += 1
    return name


def _kept(state, counts=None):
    """Rows that pass min volume, the off-topic word list and (if strict) contain the seed words."""
    p = state["params"]
    mv, seeds = p["min_volume"], p["seeds"]
    excl = set(p.get("exclude") or [])
    strict = p.get("strict", False)
    out, off = [], 0
    for r in state["rows"].values():
        if not ((r["volume"] or 0) >= mv or (r["volume"] is None and mv <= 0)):
            continue
        words = set(re.findall(r"[a-z0-9]+", r["keyword"]))
        if (excl and words & excl) or (strict and not seed_match(r["keyword"], seeds)):
            off += 1
            continue
        out.append(r)
    if counts is not None:
        counts["offtopic"] = off
    return out


def research(seeds, log=print, step=noop, **kw):
    """Run the whole pipeline in one go (CLI). Returns {"meta": {...}, "rows": [...]}."""
    state = new_job(seeds, **kw)
    while state["result"] is None:
        step(state["steps"][state["next"]])
        run_step(state, log)
    return state["result"]


def _finalize(state, be, log):
    p, ctx = state["params"], state["ctx"]
    seeds, cc, loc, lang, min_volume = p["seeds"], ctx["cc"], ctx["loc"], ctx["lang"], p["min_volume"]
    country_name, used = ctx["country_name"], state["used"]
    counts = {}
    out, merged = dedupe(_kept(state, counts), seeds)
    if counts.get("offtopic"):
        log(f"Left out {counts['offtopic']} off-topic keywords" + (" (no seed words, or an excluded word)" if p.get("strict") else ""))
    if merged:
        log(f"Merged {merged} near-duplicate keywords")
    for r in out:
        if not r["intent"]:
            # word rules; else advertisers bidding means people buy from it; else informational
            r["intent"] = kdlib.rule_intent(r["keyword"]) or (
                "commercial" if str(r["competition"]).upper() in ("HIGH", "MEDIUM") else kdlib.DEFAULT_INTENT)
    cluster(out, seeds)
    for r in out:
        r["opportunity"] = opportunity(r)
        r["difficulty"] = kd_label(r["kd"])
        r["question"] = is_question(r["keyword"])
    out.sort(key=lambda r: (-(r["volume"] or 0), r["keyword"]))

    with_vol = [r for r in out if r["volume"]]
    kds = [r["kd"] for r in out if r["kd"] is not None]
    paid_or_free_metrics = bool(with_vol)
    meta = {
        "seeds": seeds, "country": cc, "country_name": country_name, "location_code": loc,
        "lang": lang, "limit": ctx["limit"], "depth": ctx["depth"], "min_volume": min_volume,
        "backend": be.kind, "backend_label": " + ".join(used) if used else "Free (Google Autocomplete)",
        "paid": be.paid, "has_metrics": paid_or_free_metrics,
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),  # with UTC offset (Vercel runs in UTC)
        "spent_usd": round(state["spent"] + be.spent, 4), "warnings": state["warnings"] + be.warnings,
        "keywords": len(out), "with_volume": len(with_vol),
        "total_volume": sum(r["volume"] for r in with_vol),
        "avg_kd": round(sum(kds) / len(kds)) if kds else None,
        "median_kd": round(statistics.median(kds)) if kds else None,
        "clusters": len({r["cluster"] for r in out}),
        "questions": sum(1 for r in out if r["question"]),
        "trend_end": max((r["trend_end"] for r in out if r.get("trend_end")), default=None),
        "offtopic_removed": counts.get("offtopic", 0), "merged": merged,
        "strict": p.get("strict", False), "exclude": p.get("exclude", []),
    }
    season = [0] * 12
    for r in out:
        if len(r.get("trend") or []) == 12 and r.get("trend_end") in (None, meta["trend_end"]):
            season = [a + b for a, b in zip(season, r["trend"])]
    meta["season"] = season if any(season) else None  # combined monthly demand, for the history cards
    meta["id"] = run_id_for(meta)
    log(f"Done: {len(out)} keywords, {meta['clusters']} clusters, spent ${meta['spent_usd']:.4f}")
    return {"meta": meta, "rows": out}


def refresh_scores(result):
    """Recompute per-row labels and the summary KD after KD changed (e.g. on-demand scoring)."""
    for r in result["rows"]:
        r["difficulty"] = kd_label(r.get("kd"))
        r["opportunity"] = opportunity(r)
    kds = [r["kd"] for r in result["rows"] if r.get("kd") is not None]
    result["meta"]["avg_kd"] = round(sum(kds) / len(kds)) if kds else None
    result["meta"]["median_kd"] = round(statistics.median(kds)) if kds else None


def score_keywords(result, keywords, log=print):
    """On demand: in-house KD for chosen keywords of a saved search. Returns (searches used, updated rows)."""
    serp = kdlib.serp_provider(load_env())
    if not serp:
        raise RuntimeError("SERPER_API_KEY is not set.")
    want = {k.strip().lower() for k in keywords}
    rows = [r for r in result["rows"] if r["keyword"] in want]
    todo = [r for r in rows if r.get("kd") is None]
    used = kdlib.estimate_kd(todo, serp, result["meta"]["country"], result["meta"]["lang"], limit=len(todo), log=log) \
        if todo else 0
    refresh_scores(result)
    return used, rows


# ---------------------------------------------------------------- saving

def run_id_for(meta):
    slug = re.sub(r"[^a-z0-9]+", "-", meta["seeds"][0])[:40].strip("-") or "run"
    stamp = dt.datetime.fromisoformat(meta["created"]).strftime("%Y%m%d-%H%M%S")
    return f"{slug}_{meta['country']}_{stamp}"


def save_run(result, out_dir=None):
    out_dir = Path(out_dir or OUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    rid = result["meta"].get("id") or run_id_for(result["meta"])
    result["meta"]["id"] = rid
    (out_dir / f"{rid}.json").write_text(json.dumps(result), encoding="utf-8")
    export_xlsx(result, out_dir / f"{rid}.xlsx")
    return rid


HEAD_FILL = PatternFill("solid", fgColor="1F2937")
HEAD_FONT = Font(bold=True, color="FFFFFF")


def _sheet(ws, headers, data, widths):
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HEAD_FILL, HEAD_FONT
        c.alignment = Alignment(vertical="center")
    for row in data:
        ws.append(row)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def export_xlsx(result, path):
    meta, rows = result["meta"], result["rows"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    for k, v in [("Seeds", ", ".join(meta["seeds"])), ("Country", meta["country_name"]),
                 ("Language", meta["lang"]), ("Date", meta["created"]), ("Sources", meta["backend_label"]),
                 ("Keywords", meta["keywords"]), ("With volume", meta["with_volume"]),
                 ("Total monthly volume", meta["total_volume"]), ("Average KD", meta["avg_kd"]),
                 ("Clusters", meta["clusters"]), ("Spend (USD)", meta["spent_usd"]), ("", ""),
                 ("KD scale", "0-29 Easy · 30-49 Medium · 50-69 Hard · 70+ Very hard"),
                 ("KD (est.)", "KD Source 'serp' = in-house estimate from the Google top 10 (site size), not DataForSEO's KD"),
                 ("Opportunity", "volume / (KD + 10). Higher = more traffic per unit of difficulty")]:
        ws.append([k, v])
    for w in meta.get("warnings") or []:
        ws.append(["Warning", w])
    for c in ws["A"]:
        c.font = Font(bold=True)
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 90

    _sheet(wb.create_sheet("Keywords"),
           ["Keyword", "Volume", "KD", "Difficulty", "KD source", "CPC (USD)", "Competition", "Intent",
            "Opportunity", "Cluster", "Top results", "Trend (last 12 mo)", "Source"],
           [[r["keyword"], r["volume"], r["kd"], r["difficulty"], r.get("kd_source") or ("data" if r["kd"] is not None else ""),
             r["cpc"], r["competition"], r["intent"], r["opportunity"], r["cluster"],
             ", ".join(r.get("serp_top") or []), " ".join(map(str, r["trend"])), r["source"]]
            for r in rows],
           [45, 10, 7, 11, 10, 10, 13, 14, 12, 38, 40, 48, 28])

    groups = {}
    for r in rows:
        groups.setdefault(r["cluster"], []).append(r)
    cl = []
    for head, members in groups.items():
        kds = [m["kd"] for m in members if m["kd"] is not None]
        cl.append([head, len(members), sum(m["volume"] or 0 for m in members),
                   round(sum(kds) / len(kds)) if kds else None,
                   ", ".join(m["keyword"] for m in members if m["keyword"] != head)[:2000]])
    cl.sort(key=lambda x: (-x[2], -x[1]))
    _sheet(wb.create_sheet("Clusters"),
           ["Cluster (head keyword)", "Keywords", "Total volume", "Avg KD", "Other keywords"],
           cl, [40, 10, 13, 9, 110])

    _sheet(wb.create_sheet("Questions"), ["Question", "Volume", "KD", "Intent", "Cluster"],
           [[r["keyword"], r["volume"], r["kd"], r["intent"], r["cluster"]] for r in rows if r["question"]],
           [60, 10, 7, 14, 38])
    if isinstance(path, (str, Path)):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)  # a path, or a file-like object such as io.BytesIO


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="In-house keyword research")
    ap.add_argument("seeds", nargs="*", help="seed keywords")
    ap.add_argument("--country", default="in", help=f"one of {', '.join(sorted(COUNTRIES))} (default in)")
    ap.add_argument("--lang", default="en", help="language code (default en; hi for Hindi)")
    ap.add_argument("--limit", type=int, default=200, help="max ideas per seed per source (10-1000)")
    ap.add_argument("--depth", type=int, default=1, choices=[0, 1, 2, 3, 4], help="related keywords (0 = off)")
    ap.add_argument("--min-volume", type=int, default=0, help="drop keywords below this volume")
    ap.add_argument("--backend", choices=["auto", "dataforseo", "apify-labs", "apify", "free"], help="override KW_BACKEND")
    ap.add_argument("--kd-limit", type=int, default=50, help="max keywords to estimate KD for in-house (Serper)")
    ap.add_argument("--no-autocomplete", action="store_true", help="skip Google Autocomplete")
    ap.add_argument("--shallow", action="store_true", help="one level of Autocomplete only (faster, fewer ideas)")
    ap.add_argument("--free", action="store_true", help="only free sources (Autocomplete, Google Ads API, Serper)")
    ap.add_argument("--no-cache", action="store_true", help="ignore cached API responses")
    ap.add_argument("--balance", action="store_true", help="print DataForSEO balance and exit")
    ap.add_argument("--check-google-ads", action="store_true", help="test the Google Ads API connection and exit")
    ap.add_argument("--out", help="output .xlsx path (default output/<id>.xlsx + .json)")
    a = ap.parse_args()

    if a.balance:
        print(f"DataForSEO balance: ${make_backend('dataforseo').balance()}")
        return
    if a.check_google_ads:
        env = load_env()
        missing = [k for k in google_ads.REQUIRED if not env.get(k)]
        if missing:
            sys.exit("Missing in .env: " + ", ".join(missing))
        cc, loc, name = resolve_country(a.country)
        seed = a.seeds[0] if a.seeds else "corporate gifting"
        try:
            g = google_ads.GoogleAds(env, print)
            rows = g.metrics([seed], loc, a.lang)
        except Exception as e:
            sys.exit(f"Google Ads API check failed: {e}")
        print(f"OK (API {g.version}). '{seed}' in {name}: " +
              (f"{rows[0]['volume']} searches/month, CPC {rows[0]['cpc']}, competition {rows[0]['competition']}"
               if rows else "no data returned"))
        return
    if not a.seeds:
        ap.error("give at least one seed keyword")
    try:
        res = research(a.seeds, country=a.country, lang=a.lang, limit=a.limit, depth=a.depth,
                       min_volume=a.min_volume, use_autocomplete=not a.no_autocomplete,
                       free=a.free or a.backend == "free", use_cache=not a.no_cache,
                       backend=a.backend, kd_limit=a.kd_limit, deep=not a.shallow)
    except (ValueError, RuntimeError) as e:
        sys.exit(str(e))
    if a.out:
        export_xlsx(res, Path(a.out))
        print(f"Saved: {a.out}")
    else:
        rid = save_run(res)
        print(f"Saved: {OUT_DIR / (rid + '.xlsx')}")


if __name__ == "__main__":
    main()
