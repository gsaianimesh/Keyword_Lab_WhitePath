"""
One-time helper: get a Google Ads API refresh token and save it to .env.

Before running:
  1. console.cloud.google.com > create a project > enable "Google Ads API".
  2. APIs & Services > Credentials > Create credentials > OAuth client ID > "Desktop app".
  3. Put the client id/secret in .env as GOOGLE_ADS_CLIENT_ID / GOOGLE_ADS_CLIENT_SECRET.
  4. python google_ads_auth.py   -> a browser opens, sign in with the Google account that has the Ads account.
"""

import http.server
import secrets
import threading
import urllib.parse
import webbrowser
from pathlib import Path

import requests

ENV = Path(__file__).resolve().parent / ".env"
SCOPE = "https://www.googleapis.com/auth/adwords"


def read_env():
    env = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def set_env(key, value):
    lines = ENV.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == key:
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    env = read_env()
    cid, secret = env.get("GOOGLE_ADS_CLIENT_ID"), env.get("GOOGLE_ADS_CLIENT_SECRET")
    if not cid or not secret:
        raise SystemExit("Set GOOGLE_ADS_CLIENT_ID and GOOGLE_ADS_CLIENT_SECRET in .env first (see the top of this file).")

    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = q.get("state", [""])[0] == state and "code" in q
            result["code"] = q.get("code", [None])[0] if ok else None
            result["error"] = q.get("error", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            msg = "Done. You can close this tab and go back to the terminal." if ok else "Authorization failed."
            self.wfile.write(f"<p style='font:16px system-ui;margin:40px'>{msg}</p>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})
    print("Opening your browser to sign in. If it doesn't open, visit:\n" + url)
    threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    srv.handle_request()
    if not result.get("code"):
        raise SystemExit(f"No authorization code received ({result.get('error')}).")

    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "code": result["code"], "client_id": cid, "client_secret": secret,
        "redirect_uri": redirect, "grant_type": "authorization_code"})
    r.raise_for_status()
    token = r.json().get("refresh_token")
    if not token:
        raise SystemExit("Google did not return a refresh token. Remove the app's access at "
                         "myaccount.google.com/permissions and run this again.")
    set_env("GOOGLE_ADS_REFRESH_TOKEN", token)
    print("Saved GOOGLE_ADS_REFRESH_TOKEN to .env.")


if __name__ == "__main__":
    main()
