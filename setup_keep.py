"""One-time Google Keep login.

Get an oauth_token cookie first:
  1. In a browser, open https://accounts.google.com/EmbeddedSetup and sign in.
  2. Click "I agree" (the page may then spin forever; that's fine).
  3. DevTools > Application > Cookies > accounts.google.com > copy `oauth_token` (starts with oauth2_4/).
Then run:  docker compose run --rm keep-sync python setup_keep.py
"""
import getpass
import json
import os
import secrets

import gkeepapi
import gpsoauth

DATA = "/data"

email = input("Google account email: ").strip()
oauth_token = getpass.getpass("oauth_token cookie (hidden): ").strip()
android_id = secrets.token_hex(8)

res = gpsoauth.exchange_token(email, oauth_token, android_id)
token = res.get("Token")
if not token:
    raise SystemExit(f"Token exchange failed: {res.get('Error', res)}")

path = os.path.join(DATA, "keep.json")
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({"email": email, "master_token": token, "device_id": android_id}, f)
print(f"Saved {path}")

keep = gkeepapi.Keep()
keep.authenticate(email, token, device_id=android_id)
print("\nYour checklist notes (put the right id in KEEP_NOTE_ID):")
for n in keep.all():
    if isinstance(n, gkeepapi.node.List) and not n.trashed:
        shared = "shared" if len(n.collaborators.all()) else ""
        print(f"  {n.id}  {n.title or '(untitled)'!r}  {len(n.items)} items  {shared}")
