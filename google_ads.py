"""
Free search volumes from the Google Ads API (Keyword Planner), via plain REST.

Needs, in .env (see README "Google Ads API"):
  GOOGLE_ADS_DEVELOPER_TOKEN   from ads.google.com > Tools > API Center (needs Basic access)
  GOOGLE_ADS_CLIENT_ID         OAuth client (Desktop app) from console.cloud.google.com
  GOOGLE_ADS_CLIENT_SECRET
  GOOGLE_ADS_REFRESH_TOKEN     run: python google_ads_auth.py
  GOOGLE_ADS_CUSTOMER_ID       the Ads account id, e.g. 123-456-7890
  GOOGLE_ADS_LOGIN_CUSTOMER_ID optional, manager (MCC) account id if you log in through one
  GOOGLE_ADS_CPC_TO_USD        optional, multiply CPCs by this (e.g. 0.012 if the account bills in INR)
  GOOGLE_ADS_API_VERSION       optional, e.g. v22. Otherwise the newest working version is found automatically.
"""

import time

import requests

# Google Ads language constants
LANG_IDS = {"en": 1000, "de": 1001, "fr": 1002, "es": 1003, "nl": 1010, "ar": 1019, "hi": 1023,
            "id": 1025, "ms": 1102}
MONTHS = {m: i for i, m in enumerate(["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST",
                                      "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"], 1)}
VERSIONS = ["v24", "v23", "v22", "v21", "v20"]
REQUIRED = ["GOOGLE_ADS_DEVELOPER_TOKEN", "GOOGLE_ADS_CLIENT_ID", "GOOGLE_ADS_CLIENT_SECRET",
            "GOOGLE_ADS_REFRESH_TOKEN", "GOOGLE_ADS_CUSTOMER_ID"]


def configured(env):
    return all(env.get(k) for k in REQUIRED)


class GoogleAds:
    def __init__(self, env, log=print):
        self.env = env
        self.log = log
        self.cid = env["GOOGLE_ADS_CUSTOMER_ID"].replace("-", "").strip()
        self.login_cid = (env.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID") or "").replace("-", "").strip()
        self.version = env.get("GOOGLE_ADS_API_VERSION") or None
        self.cpc_rate = float(env.get("GOOGLE_ADS_CPC_TO_USD") or 1)
        self._token, self._exp = None, 0

    def _access_token(self):
        if self._token and time.time() < self._exp - 60:
            return self._token
        r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
            "client_id": self.env["GOOGLE_ADS_CLIENT_ID"], "client_secret": self.env["GOOGLE_ADS_CLIENT_SECRET"],
            "refresh_token": self.env["GOOGLE_ADS_REFRESH_TOKEN"], "grant_type": "refresh_token"})
        if not r.ok:
            raise RuntimeError(f"Google OAuth failed ({r.status_code}): {r.text[:300]}. Re-run google_ads_auth.py")
        d = r.json()
        self._token, self._exp = d["access_token"], time.time() + int(d.get("expires_in", 3600))
        return self._token

    def _post(self, method, body):
        headers = {"Authorization": f"Bearer {self._access_token()}",
                   "developer-token": self.env["GOOGLE_ADS_DEVELOPER_TOKEN"], "Content-Type": "application/json"}
        if self.login_cid:
            headers["login-customer-id"] = self.login_cid
        for ver in ([self.version] if self.version else VERSIONS):
            r = requests.post(f"https://googleads.googleapis.com/{ver}/customers/{self.cid}:{method}",
                              headers=headers, json=body, timeout=120)
            if r.status_code == 404 or (r.status_code == 400 and "UNSUPPORTED_VERSION" in r.text):
                continue  # version not released yet, or sunset
            if not r.ok:
                raise RuntimeError(f"Google Ads API {r.status_code}: {_err(r)}")
            self.version = ver
            return r.json()
        raise RuntimeError("No working Google Ads API version found. Set GOOGLE_ADS_API_VERSION in .env "
                           "(see developers.google.com/google-ads/api/docs/release-notes).")

    def _base(self, loc, lang):
        return {"geoTargetConstants": [f"geoTargetConstants/{loc}"],
                "language": f"languageConstants/{LANG_IDS.get(lang, 1000)}",
                "keywordPlanNetwork": "GOOGLE_SEARCH"}

    def _row(self, text, m):
        m = m or {}
        cpc = m.get("averageCpcMicros") or m.get("highTopOfPageBidMicros")
        ms = sorted(m.get("monthlySearchVolumes") or [], key=lambda x: (int(x.get("year", 0)), MONTHS.get(x.get("month"), 0)))
        vol = m.get("avgMonthlySearches")
        return {"keyword": (text or "").lower().strip(),
                "volume": int(vol) if vol is not None else None,
                "cpc": round(int(cpc) / 1e6 * self.cpc_rate, 2) if cpc else None,
                "competition": m.get("competition") if m.get("competition") not in (None, "UNSPECIFIED", "UNKNOWN") else None,
                "kd": None, "intent": None,
                "trend": [int(x.get("monthlySearches") or 0) for x in ms][-12:],
                "trend_end": f"{int(ms[-1]['year']):04d}-{MONTHS.get(ms[-1].get('month'), 0):02d}" if ms else None,
                "source": "google ads api"}

    def metrics(self, keywords, loc, lang):
        """Volume, CPC, competition and 12-month trend for a keyword list. Free."""
        out = []
        kws = [k for k in keywords if len(k) <= 80 and len(k.split()) <= 10]
        for i in range(0, len(kws), 1000):
            d = self._post("generateKeywordHistoricalMetrics", {
                **self._base(loc, lang), "keywords": kws[i:i + 1000],
                "historicalMetricsOptions": {"includeAverageCpc": True}})
            for res in d.get("results") or []:
                row = self._row(res.get("text"), res.get("keywordMetrics"))
                out.append(row)
                for v in res.get("closeVariants") or []:  # Google merges close variants into one figure
                    out.append({**row, "keyword": v.lower().strip()})
        return out

    def ideas(self, seeds, loc, lang, limit=1000):
        """Keyword Planner ideas for up to 20 seeds, with metrics. Free."""
        out, token = [], None
        while len(out) < limit:
            body = {**self._base(loc, lang), "keywordSeed": {"keywords": seeds[:20]},
                    "pageSize": min(1000, limit - len(out))}
            if token:
                body["pageToken"] = token
            d = self._post("generateKeywordIdeas", body)
            out += [self._row(r.get("text"), r.get("keywordIdeaMetrics")) for r in d.get("results") or []]
            token = d.get("nextPageToken")
            if not token:
                break
        return out[:limit]


def _err(r):
    try:
        e = r.json()
        if isinstance(e, list):
            e = e[0]
        err = e.get("error", {})
        details = err.get("details") or []
        for det in details:
            for ee in det.get("errors") or []:
                return f"{ee.get('message')} ({list((ee.get('errorCode') or {}).values())})"
        return err.get("message") or r.text[:300]
    except Exception:
        return r.text[:300]
