# ticktick-keep-sync

Two-way sync between one **TickTick** list and one **shared Google Keep checklist**, so someone who only uses Keep can see and tick off your TickTick tasks.

Runs as a small Docker container on any always-on box (home server, NAS, Pi). No browser or phone needs to be online.

| You do this… | …and the sync does this |
|---|---|
| Add a task in TickTick | Adds a checklist item in Keep (subtasks are indented) |
| Complete or delete a task in TickTick | Checks the item off in Keep |
| Check off or delete an item in Keep | Completes the task in TickTick |
| Add an item in Keep | Creates a task in TickTick |
| Edit an item's text in Keep | Renames the task in TickTick |
| Reorder tasks in TickTick | Reorders them in Keep. TickTick items stay on top; items that only exist in Keep stay below, in their own order |

Only titles are shared: task descriptions never leave TickTick, and Obsidian back-links (`[note](obsidian://…)`) are stripped. List the top-level tasks you want to keep private in `EXCLUDE_TITLES`. They and all their subtasks are never shared.

## Why not the official Keep API?

Google only offers the Keep API to Google Workspace (business) accounts. For personal `@gmail.com` accounts this uses [gkeepapi](https://github.com/kiwiz/gkeepapi), an unofficial client. It talks to the same API the Keep apps use, so it can break if Google changes that API.

## Setup

```bash
git clone https://github.com/pandaboy6621/ticktick-keep-sync.git
cd ticktick-keep-sync
cp .env.example .env
mkdir -m 700 data
docker compose build
```

### 1. Google Keep login

1. In a browser, open <https://accounts.google.com/EmbeddedSetup>, sign in, and click **I agree**. The page may keep loading forever; that's fine.
2. Open DevTools → **Application** → **Cookies** → `accounts.google.com`, and copy the `oauth_token` value (it starts with `oauth2_4/`).
3. Run the following and paste the token when it asks:

   ```bash
   docker compose run --rm keep-sync python setup_keep.py
   ```

   It swaps the token for a Keep master token, saves it to `data/keep.json` (mode 600), and lists your checklists. Put the shared note's id in `.env` as `KEEP_NOTE_ID`.

> The master token can act on your whole Google account, not just Keep. Keep `data/` private. To revoke it, remove the "Android device" entry under Google Account → Security → Your devices.

### 2. TickTick login

1. At <https://developer.ticktick.com/manage>, create an app with the OAuth redirect URL `http://localhost:8765/callback`.
2. Run:

   ```bash
   docker compose run --rm keep-sync python setup_ticktick.py
   ```

   Enter the client ID and secret, open the printed link, and allow access. Your browser then lands on a `localhost` page that won't load; paste that page's full URL back into the prompt.

TickTick tokens last about 180 days. When the token expires, run `setup_ticktick.py` again.

### 3. Run

Set `TICKTICK_PROJECT_ID` in `.env`. The id is in the list's web URL: `ticktick.com/webapp/#p/<id>/tasks`.

```bash
docker compose run --rm keep-sync python sync.py --dry-run   # preview, changes nothing
docker compose up -d                                         # sync every INTERVAL seconds
docker compose logs -f
```

On the first run, Keep items whose text matches a task are linked to it. Other items already in the note are left alone, unless you set `IMPORT_EXISTING=1` to import them into TickTick.

Set `KUMA_PUSH_URL` to an [Uptime Kuma](https://github.com/louislam/uptime-kuma) push monitor URL to get an alert when the sync stops working, for example after the TickTick token expires.

## Notes

- Keep indents only one level, so deeper TickTick subtasks hang under their top-level task.
- Checklist items inside a TickTick "checklist" task aren't synced; only the task title is.
- State (`data/state.json`) maps TickTick task ids to Keep item ids. Delete it to start over.

## License

MIT
