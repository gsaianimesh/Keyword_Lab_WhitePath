# Keyword Lab

In-house replacement for Ahrefs Keywords Explorer. Seeds in → keyword ideas with volume, KD, CPC, intent, trend, opportunity score and topic clusters out. Web UI + CLI + Excel export.

## Run

```
python app.py --open        # web UI at http://127.0.0.1:8765
```

or the CLI:

```
python kw.py "corporate gifting"                          # India, English
python kw.py "corporate gifting" "diwali gifts for employees"
python kw.py "crm software" --country us --min-volume 50
python kw.py "corporate gifting" --free                   # free sources only
```

Every run is saved to `output/` as `.json` (what the web UI reads) and `.xlsx` (Summary, Keywords, Clusters, Questions). Every paid response is cached in `.cache/`, so repeating a search costs $0.

## Data sources

All optional. Each one switches on when its keys are in `.env` (copy `.env.example`).

| Source | Gives | Cost | Key |
|---|---|---|---|
| Google Autocomplete | ideas, questions | free | none |
| **Apify** (`apify-labs`) | DataForSEO ideas with volume, CPC, KD, intent | $0.003 per keyword | `APIFY_TOKEN` |
| DataForSEO direct | same, plus trend + metrics for any keyword list | ~$0.0002 per keyword, prepaid deposit | `DATAFORSEO_LOGIN/PASSWORD` |
| **Google Ads API** | Keyword Planner ideas + volume, CPC, trend for any keyword list | free | see below |
| **Serper + Tranco** | in-house KD from who ranks in the Google top 10 | 2,500 free searches, then ~$1 / 1,000 | `SERPER_API_KEY` |
| Intent rules | intent for anything without one | free | none |

`KW_BACKEND=auto` picks DataForSEO direct if set, else Apify, else free sources only.

**Apify on the free plan:** only the ideas actor (`eX2444CIbUMWQ9emC`) runs without caps. Every actor tested that measures a *list* of keywords caps free plans at 25–50 keywords per run, so the Autocomplete keywords get their volumes from the Google Ads API instead. Apify's free plan has a monthly usage limit; the sidebar shows what's left.

### The $0 setup: Google Ads API + Serper

**Google Ads API (volumes, free):**
1. Have a Google Ads account (no need to run ads). Note its customer ID (`123-456-7890`).
2. Get a developer token: ads.google.com → Tools → API Center. It needs **Basic access** (apply in the API Center; approval takes a few days). Test-level tokens only work on test accounts with no real data.
3. console.cloud.google.com → new project → enable **Google Ads API** → Credentials → OAuth client ID → **Desktop app**.
4. Put `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_CUSTOMER_ID` in `.env` (and `GOOGLE_ADS_LOGIN_CUSTOMER_ID` if you sign in through a manager account).
5. `python google_ads_auth.py` → sign in → it saves `GOOGLE_ADS_REFRESH_TOKEN` to `.env`.
6. If the Ads account bills in INR, set `GOOGLE_ADS_CPC_TO_USD=0.012` so CPCs show in USD.

**Serper (difficulty, free tier):** sign up at serper.dev and put the key in `SERPER_API_KEY`. The site list for scoring (Tranco top 1M) downloads automatically on first use.

## Reading the output

- **KD** 0–29 Easy · 30–49 Medium · 50–69 Hard · 70+ Very hard. A dashed KD badge ("est.") is the in-house estimate: how big the sites in Google's top 10 are (Tranco rank), weighted toward the top positions and the 3 strongest sites. It's a relative score, not Ahrefs' number.
- **Top results**: the domains ranking for that keyword (from the in-house KD check).
- **Opportunity** = volume / (KD + 10). Sort by it for easy wins.
- **Clusters**: seed words are stripped, then keywords group on what's left (diwali, for employees, hampers…). The highest-volume keyword names each cluster.

## Benchmark (Nov 2026, "corporate gifting", India, free mode)

Compared against Semrush (100 keywords) and DataForSEO Labs (91 keywords):

| | Result | Pro-tool baseline |
|---|---|---|
| **Volume** | Same as DataForSEO on 99% (both are Google's numbers). Within 2× of Semrush on 76%, rank correlation 0.76 | DataForSEO vs Semrush: within 2× on 57% |
| **KD** (in-house) | Same Easy/Medium/Hard bucket as Semrush on 80%, average gap 7 points, rank correlation 0.47 | DataForSEO vs Semrush: 82% same bucket, 0.85 correlation |
| **Intent** | Matches Semrush 33% | DataForSEO vs Semrush: 36% (tools disagree; Semrush calls "X companies in <city>" navigational) |
| **Coverage** | 72 of Semrush's top 100, 88% of their search volume | |
| **Speed / cost** | ~15–30 s per seed, $0 (≈50 Serper searches for a new seed) | |

Volume is as good as the paid tools. KD is a usable easy/medium/hard guide but not Semrush-grade on fine ordering; for that, run Full metrics (DataForSEO KD) on the shortlist.

## Rank tracker

Weekly Google positions for your domain (and up to 5 competitors) on a keyword list, like Ahrefs Rank Tracker.

- **Projects**: domain, competitors, country (optional city), depth (top 10/30/50/100). Add keywords by pasting, or select keywords in a research result and click **Track rankings**.
- **Checks**: Serper (Google results). Google returns 10 results per request (1 Serper credit each). Google also rotates result versions between requests (measured: the same query returned #8, #4, #8, #4 back to back, even with a city pinned), so page 1 is sampled 3 times and the **median** is stored, plus the 3 readings (`variants`). Deeper pages are fetched once, only for domains not settled on page 1. Cost: 3 credits for page-1 keywords, up to 5 for top-30 depth.
- **Vs Ahrefs** (20 keywords, Nov 2026): for the sites both list in the top ~8, positions agreed within 1 place 72% and within 2 places 92%. Exact positions for one domain often differ because both tools sample a churning results page at different times (Ahrefs snapshots were 1–19 days old).
- **Schedule**: a Vercel cron calls `/api/cron/rank` daily (authenticated with `CRON_SECRET`); any keyword last checked 7+ days ago is re-checked, so each keyword refreshes weekly. **Check now** runs immediately.
- **Dashboard**: visibility (CTR-weighted share of clicks), average position, top 3/top 10, movement since last check, weekly charts, you vs competitors, per-keyword history and the top 10 at the last check.
- Tables: `rt_projects`, `rt_keywords`, `rt_checks` (`schema.sql`). Needs `DATABASE_URL` and `SERPER_API_KEY`.

## Deploy (Vercel + Neon)

- **History** lives in Neon Postgres when `DATABASE_URL` is set (pooled URL); otherwise in `output/`. Apply the schema with `python migrate.py` (uses the direct URL); `--import-local` copies `output/*.json` searches in.
- **Searches run one step per request** (`POST /api/jobs/<id>/step`), so each request stays well under Vercel's function limit; in-progress state is kept compressed in `kl_jobs`.
- **Password**: set `APP_PASSWORD` (and `SECRET_KEY`) to require sign-in. Leave unset locally.
- Env vars on Vercel: `DATABASE_URL`, `APP_PASSWORD`, `SECRET_KEY`, `GOOGLE_ADS_*`, `SERPER_API_KEY`, `APIFY_TOKEN`, `APIFY_IDEAS_ACTOR`, `KW_BACKEND`.
- `vercel deploy --prod`. Functions run in `cle1` (next to the Neon database in us-east-2).

## Files

- `kw.py`: pipeline, metrics backends, clustering, Excel export (importable + CLI)
- `google_ads.py` / `google_ads_auth.py`: Google Ads API (Keyword Planner) client + one-time OAuth helper
- `kd.py`: in-house KD (Serper + Tranco) and intent rules
- `app.py`: Flask server and JSON API
- `static/`: the web UI (plain HTML/CSS/JS, no build step)
