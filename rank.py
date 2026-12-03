"""
Rank tracker: weekly Google positions for a domain (and competitors) on a list of keywords.

Positions come from Serper (Google results). Google returns 10 results per request, so each page of
10 costs one Serper credit. A check walks pages 1..depth/10 and stops as soon as the project's domain
and every competitor have been found, so a keyword you rank for on page 1 costs a single credit.

Storage: Postgres tables rt_projects / rt_keywords / rt_checks (schema.sql).
"""

import datetime as dt
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import requests

import kd as kdlib
import serper

# Organic click-through rate by position (industry averages); used for visibility and traffic estimates.
CTR = {1: .317, 2: .247, 3: .187, 4: .136, 5: .095, 6: .062, 7: .042, 8: .031, 9: .030, 10: .025}
BUCKETS = [("top3", 1, 3), ("top10", 4, 10), ("top20", 11, 20), ("top100", 21, 100)]  # Ahrefs: #1-3, #4-10, #11-20, #21+
DUE_AFTER_DAYS = 7  # weekly: the daily cron re-checks a keyword once its last check is 7+ days old


def ctr(pos):
    if pos is None:
        return 0.0
    return CTR.get(pos) or (0.01 if pos <= 20 else 0.005 if pos <= 30 else 0.002)


def clean_domain(s):
    s = (s or "").strip().lower()
    s = re.sub(r"^[a-z]+://", "", s).split("/")[0].split("?")[0]
    return kdlib.reg_domain(s) if s else ""


def clean_url(u):
    """Drop Google's tracking params (srsltid etc.) for display."""
    try:
        p = urlsplit(u)
        q = [(k, v) for k, v in parse_qsl(p.query) if not k.startswith(("srsltid", "utm_"))]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))
    except Exception:
        return u


# ---------------------------------------------------------------- one keyword

SAMPLES = 3  # page-1 samples per check (Google rotates result variants between requests; we take the median)


def _page(keyword, gl, hl, location, page, key, device="desktop"):
    body = {"q": keyword, "gl": gl, "hl": hl, "num": 10, "page": page}
    if location:
        body["location"] = location
    if device == "mobile":
        body["device"] = "mobile"
    d = serper.search(key, body)  # paced under Serper's 5 req/s limit, retries 429s
    rows = []
    for i, o in enumerate(d.get("organic") or []):
        link = o.get("link") or ""
        rows.append({"pos": (page - 1) * 10 + i + 1, "domain": kdlib.reg_domain(link), "url": clean_url(link),
                     "title": o.get("title", "")[:120]})
    return rows, int(d.get("credits") or 1)


def _first(rows, dom):
    return next((r for r in rows if r["domain"] == dom), None)


def check_keyword(keyword, domain, competitors, gl, hl, location, depth, key, samples=SAMPLES, device="desktop"):
    """Google serves different result variants from request to request (benchmarked: the same query
    alternated #8/#4/#8/#4). So page 1 is sampled `samples` times and each domain gets the median
    position, counted only if it shows up in most samples. Deeper pages are fetched once, only for
    domains not settled on page 1. Credits: `samples` for page 1, +1 per deeper page needed."""
    targets = [domain] + [c for c in competitors if c and c != domain]
    with ThreadPoolExecutor(max_workers=samples) as ex:
        page1 = list(ex.map(lambda _: _page(keyword, gl, hl, location, 1, key, device), range(samples)))
    credits = sum(c for _, c in page1)
    found, urls, variants = {}, {}, {}
    for t in targets:
        hits = [_first(rows, t) for rows, _ in page1]
        variants[t] = [h["pos"] if h else None for h in hits]
        got = sorted([h for h in hits if h], key=lambda h: h["pos"])
        if len(got) * 2 > samples:  # on page 1 in most samples -> median
            mid = got[(len(got) - 1) // 2]
            found[t], urls[t] = mid["pos"], mid["url"]
    # the variant whose own-domain position equals the median is the representative top 10
    rep = next((rows for rows, _ in page1 if (_first(rows, domain) or {}).get("pos") == found.get(domain)), page1[0][0])
    pending = [t for t in targets if t not in found]
    page = 2
    while pending and page <= max(1, depth // 10):
        rows, c = _page(keyword, gl, hl, location, page, key, device)
        credits += c
        for t in list(pending):
            h = _first(rows, t)
            if h:
                found[t], urls[t] = h["pos"], h["url"]
                pending.remove(t)
        if len(rows) < 7:
            break
        page += 1
    return {"position": found.get(domain), "url": urls.get(domain),
            "competitors": {c: found.get(c) for c in targets[1:]}, "serp": rep,
            "variants": variants.get(domain), "credits": credits}


# ---------------------------------------------------------------- database

def _id(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "project"
    return f"{slug}-{uuid.uuid4().hex[:6]}"


def create_project(c, name, domain, competitors, country, lang, location, depth, device="desktop"):
    pid = _id(name or domain)
    c.execute("""insert into rt_projects (id, name, domain, competitors, country, lang, location, depth, device)
                 values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s)""",
              (pid, name or domain, domain, _json(competitors), country, lang, location or None, depth, device))
    return pid


def update_project(c, pid, **f):
    allowed = {"name", "competitors", "location", "depth", "device"}
    sets, vals = [], []
    for k, v in f.items():
        if k in allowed:
            sets.append(f"{k} = %s::jsonb" if k == "competitors" else f"{k} = %s")
            vals.append(_json(v) if k == "competitors" else v)
    if sets:
        c.execute(f"update rt_projects set {', '.join(sets)} where id = %s", (*vals, pid))


def add_keywords(c, pid, keywords, volumes=None):
    volumes = volumes or {}
    n = 0
    for k in keywords:
        cur = c.execute("""insert into rt_keywords (project_id, keyword, volume) values (%s, %s, %s)
                           on conflict (project_id, keyword) do nothing""", (pid, k, volumes.get(k)))
        n += cur.rowcount
    return n


def _json(v):
    import json
    return json.dumps(v)


_PROJECT_COLS = ("id, name, domain, competitors, country, lang, location, depth, created, last_checked, last_error, "
                 "device, last_credits, created_by")


def _project(row):
    keys = [k.strip() for k in _PROJECT_COLS.split(",")]
    p = dict(zip(keys, row))
    for k in ("created", "last_checked"):
        p[k] = p[k].isoformat() if p[k] else None
    return p


def list_projects(c):
    projects = [_project(r) for r in c.execute(f"select {_PROJECT_COLS} from rt_projects order by created desc").fetchall()]
    rows = c.execute("""select k.project_id, k.id, k.volume, c.checked_on, c.position
                        from rt_keywords k left join rt_checks c on c.keyword_id = k.id
                        and c.checked_on > current_date - 120""").fetchall()
    by_p = {}
    for pid, kid, vol, day, pos in rows:
        by_p.setdefault(pid, []).append((kid, vol, day, pos))
    for p in projects:
        recs = by_p.get(p["id"], [])
        kws = {kid: vol for kid, vol, _, _ in recs}
        hist = [(kid, day, pos) for kid, _, day, pos in recs if day]
        tl = timeline(kws, hist, p["depth"])
        p["keywords"] = len(kws)
        p["unchecked"] = len(set(kws) - {kid for kid, _, _ in hist})
        p["timeline"] = tl
        p["summary"] = tl[-1] if tl else None
        p["previous"] = tl[-2] if len(tl) > 1 else None
    metrics = {}
    for pid, day, dr, rd, bl in c.execute("""select project_id, fetched_on, dr, ref_domains, backlinks
                                             from rt_site_metrics order by fetched_on""").fetchall():
        metrics.setdefault(pid, []).append({"d": day.isoformat(), "dr": dr, "ref_domains": rd, "backlinks": bl})
    for p in projects:
        p["site"] = metrics.get(p["id"], [])[-2:]
    return projects


def week_of(day):
    return day - dt.timedelta(days=day.weekday())


def timeline(kws, hist, depth):
    """Per ISO week: latest position per keyword -> aggregate stats. kws: {id: volume}; hist: [(id, date, pos)]."""
    weeks = {}
    for kid, day, pos in hist:
        w = weeks.setdefault(week_of(day), {})
        if kid not in w or w[kid][0] < day:
            w[kid] = (day, pos)
    out = []
    total = len(kws) or 1
    for w in sorted(weeks):
        latest = {kid: pos for kid, (_, pos) in weeks[w].items()}
        out.append(aggregate(latest, kws, depth) | {"week": w.isoformat(), "checked": len(latest)})
    return out


def aggregate(latest, kws, depth):
    """latest: {keyword_id: position|None}; kws: {keyword_id: volume}."""
    ranked = [p for p in latest.values() if p is not None]
    weights = {k: (kws.get(k) or 10) for k in latest}
    best_share = sum(weights[k] * ctr(1) for k in latest) or 1
    vis = sum(weights[k] * ctr(p) for k, p in latest.items()) / best_share
    traffic = sum((kws.get(k) or 0) * ctr(p) for k, p in latest.items())
    dist = {name: sum(1 for p in ranked if lo <= p <= hi) for name, lo, hi in BUCKETS}
    dist["none"] = len(latest) - len(ranked)
    return {"avg": round(sum(ranked) / len(ranked), 1) if ranked else None, "ranked": len(ranked),
            "total": len(latest), "visibility": round(vis * 100, 1), "traffic": round(traffic),
            "top3": dist["top3"], "top10": dist["top3"] + dist["top10"], "dist": dist}


def get_project(c, pid):
    r = c.execute(f"select {_PROJECT_COLS} from rt_projects where id = %s", (pid,)).fetchone()
    if not r:
        return None
    p = _project(r)
    kw_rows = c.execute("select id, keyword, volume, created from rt_keywords where project_id = %s order by keyword",
                        (pid,)).fetchall()
    checks = c.execute("""select c.keyword_id, c.checked_on, c.position, c.url, c.competitors, c.serp, c.variants
                          from rt_checks c join rt_keywords k on k.id = c.keyword_id
                          where k.project_id = %s and c.checked_on > current_date - 400
                          order by c.checked_on""", (pid,)).fetchall()
    by_k = {}
    for kid, day, pos, url, comp, serp, var in checks:
        by_k.setdefault(kid, []).append({"d": day.isoformat(), "p": pos, "url": url, "comp": comp or {}, "serp": serp,
                                         "var": var})
    keywords = []
    for kid, kw, vol, created in kw_rows:
        h = by_k.get(kid, [])
        last = h[-1] if h else None
        prev = h[-2] if len(h) > 1 else None
        ranked = [x["p"] for x in h if x["p"] is not None]
        keywords.append({
            "id": kid, "keyword": kw, "volume": vol, "added": created.isoformat(),
            "position": last["p"] if last else None, "checked_on": last["d"] if last else None,
            "prev": prev["p"] if prev else None, "has_prev": prev is not None,
            "best": min(ranked) if ranked else None, "url": last["url"] if last else None,
            "comp": last["comp"] if last else {}, "serp": last["serp"] if last else [],
            "variants": last["var"] if last else None,
            "history": [{"d": x["d"], "p": x["p"]} for x in h][-26:],
        })
    kws = {k["id"]: k["volume"] for k in keywords}
    hist = [(kid, dt.date.fromisoformat(x["d"]), x["p"]) for kid, hs in by_k.items() for x in hs]
    p["timeline"] = timeline(kws, hist, p["depth"])
    p["keywords"] = keywords
    # share of voice on the latest check: you vs competitors
    sov = []
    for d in [p["domain"]] + list(p["competitors"] or []):
        latest = {k["id"]: (k["position"] if d == p["domain"] else (k["comp"] or {}).get(d))
                  for k in keywords if k["checked_on"]}
        if latest:
            sov.append({"domain": d, "you": d == p["domain"], **aggregate(latest, kws, p["depth"])})
    p["sov"] = sov
    p["unchecked"] = sum(1 for k in keywords if not k["checked_on"])
    p["site"] = [{"d": d.isoformat(), "dr": dr, "ref_domains": rd, "backlinks": bl} for d, dr, rd, bl in
                 c.execute("""select fetched_on, dr, ref_domains, backlinks from rt_site_metrics
                              where project_id = %s order by fetched_on desc limit 2""", (pid,)).fetchall()][::-1]
    return p


def delete_project(c, pid):
    c.execute("delete from rt_projects where id = %s", (pid,))


def delete_keywords(c, pid, ids):
    c.execute("delete from rt_keywords where project_id = %s and id = any(%s)", (pid, list(ids)))


# ---------------------------------------------------------------- running checks

def due_keywords(c, pid=None, mode="weekly", limit=400):
    """weekly: not checked in the last 6.5 days. today: not checked today (manual 'Check now')."""
    if mode == "today":
        cond = "not exists (select 1 from rt_checks c where c.keyword_id = k.id and c.checked_on = current_date)"
    else:
        cond = f"""coalesce((select max(c.checked_on) from rt_checks c where c.keyword_id = k.id), date '1970-01-01')
                   <= current_date - {int(DUE_AFTER_DAYS)}"""
    q = f"""select k.id, k.keyword, p.id, p.domain, p.competitors, p.country, p.lang, p.location, p.depth, p.device
            from rt_keywords k join rt_projects p on p.id = k.project_id
            where {cond} {"and p.id = %s" if pid else ""} order by p.id, k.id limit {int(limit)}"""
    return c.execute(q, (pid,) if pid else ()).fetchall()


def run_checks(conn_factory, key, pid=None, mode="weekly", budget_s=240, workers=3, log=print):
    """Check due keywords until the time budget runs out. A keyword that fails stays due, so the next call
    (or the next 'Check now') retries it. Returns counts, including 'remaining' still due after this call."""
    t0 = time.time()
    with conn_factory() as c:
        todo = due_keywords(c, pid, mode)
    checked = credits = errors = 0
    err_msg = fatal = None
    spent = {}  # project -> credits this call

    def work(row):
        kid, kw, p_id, domain, comps, cc, lang, loc, depth, device = row
        if fatal:
            return row, None, fatal
        try:
            return row, check_keyword(kw, domain, comps or [], cc, lang, loc, depth, key, device=device or "desktop"), None
        except Exception as e:
            return row, None, str(e)

    i = 0
    # Serper allows 5 req/s; each keyword is 3+ requests, so a few keywords at a time saturate the (paced) limit.
    while i < len(todo) and time.time() - t0 < budget_s and not fatal:
        batch = todo[i:i + workers * 2]
        i += len(batch)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(work, batch))
        with conn_factory() as c:
            for row, res, err in results:
                kid, p_id = row[0], row[2]
                spent.setdefault(p_id, 0)
                if err:
                    errors += 1
                    err_msg = err
                    if "credits" in err or "API key" in err:
                        fatal = err
                    continue
                checked += 1
                credits += res["credits"]
                spent[p_id] += res["credits"]
                c.execute("""insert into rt_checks (keyword_id, checked_on, position, url, competitors, serp, variants)
                             values (%s, current_date, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb)
                             on conflict (keyword_id, checked_on) do update set position = excluded.position,
                             url = excluded.url, competitors = excluded.competitors, serp = excluded.serp,
                             variants = excluded.variants""",
                          (kid, res["position"], res["url"], _json(res["competitors"]), _json(res["serp"]),
                           _json(res.get("variants"))))
    with conn_factory() as c:
        for p_id, n in spent.items():
            # credits add up across the calls of one "Check now" session (calls < 15 min apart)
            c.execute("""update rt_projects set last_error = %s,
                           last_credits = case when last_checked > now() - interval '15 minutes'
                                               then coalesce(last_credits, 0) + %s else %s end,
                           last_checked = now()
                         where id = %s""", (err_msg[:300] if err_msg else None, n, n, p_id))
        remaining = len(due_keywords(c, pid, mode))
    log(f"rank check: {checked} checked, {errors} errors, {credits} credits, {remaining} still due")
    return {"checked": checked, "errors": errors, "credits": credits, "remaining": remaining,
            "error": err_msg, "fatal": fatal}


# ---------------------------------------------------------------- site authority (Ahrefs DR via Apify)

def fetch_site_metrics(domain, apify_token, actor="trakk~ahrefs-seo-scraper"):
    """Ahrefs Domain Rating, referring domains and backlinks for a domain (free Ahrefs data via an Apify
    actor, ~$0.004). Matches the numbers in Ahrefs' own dashboard."""
    r = requests.post(f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items",
                      headers={"Authorization": f"Bearer {apify_token}"},
                      params={"timeout": 150, "maxTotalChargeUsd": 0.05}, timeout=180,
                      json={"task": "website", "urls": [domain], "mode": "subdomains",
                            "includeWebsiteAuthority": True, "includeTraffic": False, "maxItems": 2})
    if not r.ok:
        raise RuntimeError(f"Apify {r.status_code}: {r.text[:200]}")
    items = [it for it in r.json() if it.get("type") == "url"] if isinstance(r.json(), list) else []
    if not items or items[0].get("domainRating") is None:
        raise RuntimeError("No authority data returned for this domain")
    it = items[0]
    return {"dr": it.get("domainRating"), "ref_domains": it.get("refDomains"), "backlinks": it.get("backlinks")}


def save_site_metrics(c, pid, m):
    c.execute("""insert into rt_site_metrics (project_id, fetched_on, dr, ref_domains, backlinks)
                 values (%s, current_date, %s, %s, %s)
                 on conflict (project_id, fetched_on) do update set dr = excluded.dr,
                 ref_domains = excluded.ref_domains, backlinks = excluded.backlinks""",
              (pid, m.get("dr"), m.get("ref_domains"), m.get("backlinks")))


def site_metrics_due(c):
    """Projects whose authority numbers are missing or a week old."""
    return c.execute("""select p.id, p.domain from rt_projects p where coalesce(
                          (select max(fetched_on) from rt_site_metrics s where s.project_id = p.id),
                          date '1970-01-01') <= current_date - 7""").fetchall()
