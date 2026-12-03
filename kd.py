"""
In-house keyword difficulty + intent (no paid metrics needed).

KD: fetch the Google top 10 for a keyword (Serper.dev), score each ranking site by how big it is
(Tranco top-1M list, free, no key), and average with more weight on the top positions.
Big, established sites in the top 10 = hard. Small/unknown sites = easy.

This is our own estimate, not Ahrefs' or DataForSEO's number. It measures site size/popularity,
not backlinks to the exact page, so treat it as a relative score.

Intent: keyword-modifier rules, used only when no data source gave an intent.
"""

import csv
import hashlib
import io
import json
import math
import os
import re
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("KW_CACHE_DIR") or ("/tmp/kwlab-cache" if os.environ.get("VERCEL") else HERE / ".cache"))
TRANCO_URL = "https://tranco-list.eu/top-1m.csv.zip"
TRANCO_FILE = CACHE / "tranco-top-1m.csv"
TRANCO_MAX_AGE_DAYS = 30

# Public suffixes with a second level, so 'amazon.co.in' -> 'amazon.co.in', not 'co.in'
SECOND_LEVEL = {
    "co.in", "net.in", "org.in", "firm.in", "gen.in", "ind.in", "ac.in", "edu.in", "gov.in", "res.in",
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au", "co.nz", "org.nz", "net.nz",
    "com.sg", "edu.sg", "gov.sg", "com.my", "com.ph", "co.id", "or.id", "co.za", "org.za",
    "com.sa", "com.ae", "co.ae", "com.qa", "com.pk", "com.bd", "com.np", "com.lk", "co.ke", "com.ng",
    "com.br", "com.mx", "com.ar", "co.jp", "ne.jp", "or.jp", "com.cn", "com.hk", "com.tr", "com.eg",
}

_tranco = None


def reg_domain(url_or_host):
    host = urlparse(url_or_host).netloc if "//" in url_or_host else url_or_host
    host = host.lower().split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def load_tranco(log=print):
    """{domain: rank} for the top 1M sites. Downloaded once, refreshed monthly."""
    global _tranco
    if _tranco is not None:
        return _tranco
    CACHE.mkdir(exist_ok=True)
    fresh = TRANCO_FILE.exists() and (time.time() - TRANCO_FILE.stat().st_mtime) < TRANCO_MAX_AGE_DAYS * 86400
    if not fresh:
        try:
            log("Downloading Tranco top-1M site list (one time, ~8 MB)...")
            r = requests.get(TRANCO_URL, timeout=120)
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                TRANCO_FILE.write_bytes(z.read(z.namelist()[0]))
        except Exception as e:
            if not TRANCO_FILE.exists():
                raise RuntimeError(f"Could not download the Tranco list: {e}")
            log(f"  (Tranco refresh failed, using the old copy: {e})")
    ranks = {}
    with TRANCO_FILE.open(encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) == 2:
                ranks[row[1]] = int(row[0])
    _tranco = ranks
    return ranks


# Big platforms whose *individual pages* are weak: a post, listing or uploaded doc ranking there means
# the keyword is easy, even though the domain is huge. Benchmarked against Semrush KD (Nov 2026):
# discounting these doubled rank agreement (0.20 -> 0.50).
PLATFORMS = {
    "instagram.com", "facebook.com", "linkedin.com", "pinterest.com", "youtube.com", "twitter.com", "x.com",
    "reddit.com", "quora.com", "medium.com", "tumblr.com", "threads.net", "tiktok.com",
    "justdial.com", "indiamart.com", "sulekha.com", "tradeindia.com", "exportersindia.com", "yelp.com",
    "tripadvisor.com", "glassdoor.com", "ambitionbox.com", "naukri.com", "internshala.com", "crunchbase.com",
    "zaubacorp.com", "tofler.in", "scribd.com", "slideshare.net", "behance.net", "issuu.com", "yumpu.com",
    "studocu.com", "pdfcoffee.com", "google.com", "yahoo.com", "sourceforge.net", "blogspot.com",
    "wordpress.com", "wixsite.com", "github.io", "canva.site", "notion.site",
}
PLATFORM_STRENGTH = 20.0


def site_strength(domain, ranks):
    """0-100. Rank 1 -> 100, 100 -> 70, 10k -> 40, 1M -> 10, not in top 1M -> 5. Platforms -> 20."""
    if domain in PLATFORMS:
        return PLATFORM_STRENGTH
    rank = ranks.get(domain)
    if rank is None:
        return 5.0
    return max(10.0, min(100.0, 100 - 15 * math.log10(rank)))


WEIGHTS = [1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55]


def kd_from_domains(domains, ranks):
    """Blend of the position-weighted top-10 strength and the 3 strongest sites (a few giants on page 1
    make a keyword hard even if the rest are small), stretched to 0-100."""
    if not domains:
        return None
    strengths = [site_strength(d, ranks) for d in domains]
    ws = WEIGHTS[:len(strengths)]
    avg = sum(w * s for w, s in zip(ws, strengths)) / sum(ws)
    top3 = sorted(strengths, reverse=True)[:3]
    s = 0.7 * avg + 0.3 * sum(top3) / len(top3)
    return int(round(max(0.0, min(100.0, s * 100 / 90))))


# ---------------------------------------------------------------- SERP providers

class Serper:
    """Google results via serper.dev (2,500 free searches on signup, then ~$1 per 1,000)."""
    name = "serper"

    def __init__(self, key):
        self.key = key

    def top10(self, keyword, gl, hl):
        import serper
        d = serper.search(self.key, {"q": keyword, "gl": gl, "hl": hl, "num": 10})
        return [o["link"] for o in (d.get("organic") or []) if o.get("link")][:10]


def serp_provider(env):
    if env.get("SERPER_API_KEY"):
        return Serper(env["SERPER_API_KEY"])
    return None


# Shared result cache (set by the web app to a Postgres-backed one) so the same keyword gets the same
# KD in every search and nobody pays twice for it. Falls back to local files (CLI).
SHARED_CACHE = None     # object with get(key) -> list|None and put(key, urls)
CACHE_DAYS = 14


def _serp_cached(provider, keyword, gl, hl):
    key = hashlib.sha1(f"serp|{provider.name}|{keyword}|{gl}|{hl}".encode()).hexdigest()
    if SHARED_CACHE is not None:
        try:
            hit = SHARED_CACHE.get(key)
            if hit is not None:
                return hit, True
        except Exception:
            pass
    p = CACHE / f"serp_{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < CACHE_DAYS * 86400:
        return json.loads(p.read_text(encoding="utf-8")), True
    urls = provider.top10(keyword, gl, hl)
    if SHARED_CACHE is not None:
        try:
            SHARED_CACHE.put(key, urls)
        except Exception:
            pass
    try:
        CACHE.mkdir(exist_ok=True)
        p.write_text(json.dumps(urls), encoding="utf-8")
    except OSError:
        pass
    return urls, False


def estimate_kd(rows, provider, gl, hl, limit=50, log=print, order=None):
    """Fill r['kd'] for up to `limit` rows that have no KD. Adds r['serp_top'].
    `order` ranks which rows to score first (default: highest volume). Returns new Serper searches used."""
    import serper
    todo = [r for r in rows if r.get("kd") is None]
    todo.sort(key=order or (lambda r: -(r.get("volume") or 0)))
    todo = todo[:limit]
    if not todo:
        return 0
    ranks = load_tranco(log)
    log(f"Estimating difficulty from Google top 10 for {len(todo)} keywords...")
    fresh = 0
    stop = {"err": None}

    def one(r):
        if stop["err"]:
            return r, None, stop["err"], False
        try:
            urls, cached = _serp_cached(provider, r["keyword"], gl, hl)
        except serper.SerperError as e:
            if "credits" in str(e) or "API key" in str(e):
                stop["err"] = str(e)  # no point trying the rest
            return r, None, str(e), False
        except Exception as e:
            return r, None, str(e), False
        return r, urls, None, cached

    errors = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for r, urls, err, cached in ex.map(one, todo):
            if err:
                errors += 1
                if errors <= 3:
                    log(f"  ! SERP failed for '{r['keyword']}': {err}")
                continue
            fresh += not cached
            domains = [reg_domain(u) for u in urls]
            kd = kd_from_domains(domains, ranks)
            if kd is not None:
                r["kd"] = kd
                r["kd_source"] = "serp"
            r["serp_top"] = list(dict.fromkeys(domains))[:10]
    log(f"  {len(todo) - errors} estimated ({fresh} new Google searches, rest cached)")
    if stop["err"]:
        log(f"  ! Stopped early: {stop['err']}")
    return fresh


# ---------------------------------------------------------------- intent rules

_RULES = [
    ("navigational", r"\b(login|log in|sign in|signin|official site|official website|customer care|contact number|helpline|app download)\b"),
    ("informational", r"^(how|what|what's|whats|why|when|where|which|who|is|are|can|does|do|should|will)\b|\b(meaning|definition|vs\.? meaning)\b"),
    ("transactional", r"\b(buy|price|prices|pricing|cost|cheap|order|shop|deal|deals|discount|coupon|sale|for sale|hire|book|booking|wholesale|wholesalers?|suppliers?|manufacturers?|dealers?|distributors?|near me|online|quote|rates?|jobs?|vacanc(?:y|ies)|hiring|openings?|recruitment|apply|internships?)\b"),
    ("commercial", r"\b(best|top|vs|versus|review|reviews|compare|comparison|alternatives?|companies|company|agency|agencies|services?|providers?|brands?|vendors?|platforms?|tools?|software|courses?|programmes?|programs?|training|certifications?|coach(?:es|ing)?|consultants?|firms?)\b"),
    ("informational", r"\b(guide|tips|ideas|examples?|tutorial|benefits|history|list|types|process|steps|salary|salaries|age|rules|act|kya|kaise)\b"),
]
DEFAULT_INTENT = "informational"  # nothing commercial about the wording and no advertisers bidding


def rule_intent(keyword):
    for intent, pat in _RULES:
        if re.search(pat, keyword):
            return intent
    return None
