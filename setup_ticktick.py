"""One-time TickTick Open API login.

  1. https://developer.ticktick.com/manage > New App. Set OAuth redirect URL to http://localhost:8765/callback
  2. Run:  docker compose run --rm keep-sync python setup_ticktick.py
  3. Open the printed link, allow access; the browser lands on a localhost page that fails to load.
     Copy that whole address bar URL and paste it here.
"""
import getpass
import json
import os
import secrets
import time
import urllib.parse

import requests

REDIRECT = "http://localhost:8765/callback"
SCOPE = "tasks:read tasks:write"

client_id = input("Client ID: ").strip()
client_secret = getpass.getpass("Client Secret (hidden): ").strip()
state = secrets.token_urlsafe(8)
url = "https://ticktick.com/oauth/authorize?" + urllib.parse.urlencode(
    {"client_id": client_id, "scope": SCOPE, "state": state,
     "redirect_uri": REDIRECT, "response_type": "code"})
print("\nOpen this link and allow access:\n" + url + "\n")
back = input("Paste the localhost URL you were sent to: ").strip()
q = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)
if q.get("state", [""])[0] != state:
    raise SystemExit("State mismatch; start again.")
r = requests.post("https://ticktick.com/oauth/token", auth=(client_id, client_secret), data={
    "code": q["code"][0], "grant_type": "authorization_code", "scope": SCOPE, "redirect_uri": REDIRECT})
r.raise_for_status()
tok = r.json()
tok.update(client_id=client_id, client_secret=client_secret,
           obtained_at=int(time.time()))
path = "/data/ticktick.json"
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(tok, f)
days = tok.get("expires_in", 0) // 86400
print(f"Saved {path}. Token valid ~{days} days.")
