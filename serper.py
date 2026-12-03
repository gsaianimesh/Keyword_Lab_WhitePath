"""
One Serper client for everything (rank checks and difficulty scoring).

Serper allows 5 requests/second per account. Earlier code fired up to 24 requests at once and got
"429 Too Many Requests", which silently dropped keywords. Every call now goes through one pacer
(PACE_RPS per process) and retries 429s/5xx with backoff. Running out of credits raises a clear error.
"""

import threading
import time

import requests

URL = "https://google.serper.dev/search"
PACE_RPS = 4.0          # stay under Serper's 5 req/s limit, leaving room for a second instance
RETRIES = 5

_lock = threading.Lock()
_next_slot = [0.0]


class SerperError(Exception):
    """A failure the user should see (no credits, bad key, persistent rate limiting)."""


def _wait_turn():
    with _lock:
        now = time.time()
        slot = max(now, _next_slot[0])
        _next_slot[0] = slot + 1.0 / PACE_RPS
    if slot > now:
        time.sleep(slot - now)


def search(key, body):
    """POST one Google search to Serper, paced and retried. Returns the JSON response."""
    if not key:
        raise SerperError("SERPER_API_KEY is not set.")
    delay = 1.0
    for attempt in range(RETRIES + 1):
        _wait_turn()
        try:
            r = requests.post(URL, timeout=30, json=body,
                              headers={"X-API-KEY": key, "Content-Type": "application/json"})
        except requests.RequestException as e:
            if attempt == RETRIES:
                raise SerperError(f"Could not reach Serper: {e}")
            time.sleep(delay)
            delay = min(delay * 2, 10)
            continue
        if r.status_code == 200:
            return r.json()
        text = r.text[:300]
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == RETRIES:
                raise SerperError("Serper kept rate-limiting requests (429). Try again in a minute.")
            time.sleep(delay)
            delay = min(delay * 2, 10)
            continue
        if "credit" in text.lower() or r.status_code == 402:
            raise SerperError("Serper credits are used up. Top up at serper.dev (Dashboard → Billing).")
        if r.status_code in (401, 403):
            raise SerperError("Serper rejected the API key (SERPER_API_KEY).")
        raise SerperError(f"Serper error {r.status_code}: {text}")
    raise SerperError("Serper request failed.")


_bal = {"t": 0, "v": None}


def balance(key):
    """{'balance': credits left, 'rateLimit': req/s} or None. Cached for 60 s; costs no credits."""
    if not key:
        return None
    if time.time() - _bal["t"] < 60:
        return _bal["v"]
    _bal["t"] = time.time()
    try:
        r = requests.get("https://google.serper.dev/account", headers={"X-API-KEY": key}, timeout=10)
        _bal["v"] = r.json() if r.ok else None
    except Exception:
        _bal["v"] = None
    return _bal["v"]
