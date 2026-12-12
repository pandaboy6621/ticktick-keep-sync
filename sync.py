"""Two-way sync between one TickTick list and one shared Google Keep checklist.

TickTick -> Keep : open tasks appear as Keep items (subtasks indented, titles only,
                   no descriptions). Completed/deleted in TickTick -> item checked in Keep.
Keep -> TickTick : item checked or deleted in Keep -> task completed in TickTick.
                   New item added in Keep -> new task in TickTick.
                   Item text edited in Keep -> task title updated.
Tasks under EXCLUDE_TITLES (and their subtasks) are never shared.

python sync.py            one pass
python sync.py --dry-run  show what would change, change nothing
python sync.py --loop     run forever every INTERVAL seconds
"""
import json
import os
import re
import sys
import time
import traceback

import gkeepapi
import requests

DATA = "/data"
API = "https://api.ticktick.com/open/v1"
PROJECT = os.environ["TICKTICK_PROJECT_ID"]
NOTE_ID = os.environ.get("KEEP_NOTE_ID", "").strip()
EXCLUDE = {t.strip().lower() for t in os.environ.get("EXCLUDE_TITLES", "").split("|") if t.strip()}
INTERVAL = int(os.environ.get("INTERVAL", "300"))
KUMA = os.environ.get("KUMA_PUSH_URL", "").strip()
IMPORT_EXISTING = os.environ.get("IMPORT_EXISTING", "0") == "1"
DRY = "--dry-run" in sys.argv


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def load(name, default=None):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        return default
    with open(p) as f:
        return json.load(f)


def save(name, obj):
    p = os.path.join(DATA, name)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, p)


def clean(title):
    title = re.sub(r"\s*\[[^\]]*\]\(obsidian://[^)]*\)", "", title or "")  # drop Obsidian back-links
    title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)                 # [text](url) -> text
    return title.strip()


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip().lower()


# ---------------- TickTick ----------------
class TickTick:
    def __init__(self):
        self.tok = load("ticktick.json")
        if not self.tok:
            raise SystemExit("No /data/ticktick.json: run setup_ticktick.py first")
        self.s = requests.Session()
        self.s.headers["Authorization"] = "Bearer " + self.tok["access_token"]

    def _req(self, method, path, **kw):
        r = self.s.request(method, API + path, timeout=30, **kw)
        if r.status_code == 401:
            raise RuntimeError("TickTick token rejected (expired?): rerun setup_ticktick.py")
        r.raise_for_status()
        return r.json() if r.content else None

    def tasks(self):
        return self._req("GET", f"/project/{PROJECT}/data").get("tasks", [])

    def complete(self, tid):
        self._req("POST", f"/project/{PROJECT}/task/{tid}/complete")

    def create(self, title, parent=None):
        body = {"title": title, "projectId": PROJECT}
        if parent:
            body["parentId"] = parent
        return self._req("POST", "/task", json=body)

    def rename(self, tid, title):
        self._req("POST", f"/task/{tid}", json={"id": tid, "projectId": PROJECT, "title": title})


def desired_tasks(tasks):
    """Open tasks minus excluded subtrees -> {id: (title, parent_id, depth, sort)}."""
    by_id = {t["id"]: t for t in tasks}
    parent = {t["id"]: t.get("parentId") for t in tasks}
    for t in tasks:  # older responses only carry childIds
        for c in t.get("childIds") or []:
            parent.setdefault(c, t["id"])
            if not parent.get(c):
                parent[c] = t["id"]

    def chain(tid):
        out, seen = [], set()
        while tid and tid in by_id and tid not in seen:
            seen.add(tid)
            out.append(tid)
            tid = parent.get(tid)
        return out

    want = {}
    for t in tasks:
        ch = chain(t["id"])
        if any(norm(by_id[x]["title"]) in EXCLUDE for x in ch):
            continue
        title = clean(t["title"])
        if not title:
            continue
        p = parent.get(t["id"])
        want[t["id"]] = (title, p if p in by_id else None, len(ch) - 1, t.get("sortOrder") or 0)
    return want


# ---------------- Keep ----------------
def keep_login():
    cfg = load("keep.json")
    if not cfg:
        raise SystemExit("No /data/keep.json: run setup_keep.py first")
    keep = gkeepapi.Keep()
    keep.authenticate(cfg["email"], cfg["master_token"], state=load("keep_cache.json"),
                      device_id=cfg.get("device_id"))
    return keep


def keep_order(note, tt_sort):
    """Wanted item order, or None if the note already looks like that.

    tt_sort: keep item id -> TickTick sortOrder (lower = higher in TickTick).
    Each top-level item is followed by its indented children.
    """
    cur = sorted(note.items, key=lambda i: -int(i.sort))   # Keep: higher sort = higher up
    pos = {i.id: n for n, i in enumerate(cur)}

    def key(i):
        s = tt_sort.get(i.id)
        return (0, s, 0) if s is not None else (1, 0, pos[i.id])

    kids = {}
    for i in cur:
        if i.parent_item is not None:
            kids.setdefault(i.parent_item.id, []).append(i)
    order = []
    for root in sorted((i for i in cur if i.parent_item is None), key=key):
        order.append(root)
        order += sorted(kids.get(root.id, []), key=key)
    if len(order) != len(cur) or [i.id for i in order] == [i.id for i in cur]:
        return None
    return order


def run_once(keep, tt):
    state = load("state.json")
    first = state is None
    state = state or {"map": {}, "seen": []}
    mp = state["map"]            # tt_id -> {"keep": item_id, "title": last synced text}
    seen = set(state["seen"])    # keep item ids that are not ours to import

    keep.sync()
    note = keep.get(NOTE_ID)
    if note is None or not isinstance(note, gkeepapi.node.List):
        raise RuntimeError(f"Keep note {NOTE_ID!r} not found or not a checklist")
    items = {i.id: i for i in note.items}
    tasks = tt.tasks()
    open_ids = {t["id"] for t in tasks}
    want = desired_tasks(tasks)
    changes = []

    def act(desc, fn=None):
        changes.append(desc)
        log(("[dry] " if DRY else "") + desc)
        if fn and not DRY:
            return fn()

    # 1. existing pairs
    for tid, m in list(mp.items()):
        item = items.get(m["keep"])
        if tid not in want:
            if tid in open_ids:                       # newly excluded
                if item:
                    act(f"Keep: remove excluded {item.text!r}", item.delete)
            elif item and not item.checked:          # done in TickTick
                act(f"Keep: check {item.text!r}", lambda i=item: setattr(i, "checked", True))
            if item:
                seen.add(item.id)
            del mp[tid]
        elif item is None:                            # deleted in Keep
            act(f"TickTick: complete {want[tid][0]!r} (deleted in Keep)", lambda t=tid: tt.complete(t))
            del mp[tid]
            want.pop(tid)
        elif item.checked:                            # checked in Keep
            act(f"TickTick: complete {want[tid][0]!r}", lambda t=tid: tt.complete(t))
            seen.add(item.id)
            del mp[tid]
            want.pop(tid)
        else:
            title = want[tid][0]
            if item.text != m["title"] and title == m["title"] and item.text.strip():
                act(f"TickTick: rename {title!r} -> {item.text!r}", lambda t=tid, x=item.text: tt.rename(t, x))
                m["title"] = item.text
            elif item.text != title:
                act(f"Keep: rename {item.text!r} -> {title!r}", lambda i=item, x=title: setattr(i, "text", x))
                m["title"] = title

    mapped_keep = {m["keep"] for m in mp.values()}
    kid_to_tid = {m["keep"]: t for t, m in mp.items()}

    # 2. new items the other person added in Keep -> TickTick (not on the very first run)
    if not first:
        for item in note.items:
            if item.id in mapped_keep or item.id in seen:
                continue
            seen.add(item.id)
            if item.checked or not item.text.strip():
                continue
            par = item.parent_item.id if item.parent_item else None
            ptid = kid_to_tid.get(par)
            res = act(f"TickTick: add {item.text.strip()!r} (from Keep)",
                      lambda x=item.text.strip(), p=ptid: tt.create(x, p))
            if res and res.get("id"):
                mp[res["id"]] = {"keep": item.id, "title": item.text.strip()}
                mapped_keep.add(item.id)

    # 3. TickTick tasks not yet in Keep
    unmapped_by_text = {}
    for item in note.items:
        if item.id not in mapped_keep and item.id not in seen and not item.checked:
            unmapped_by_text.setdefault(norm(item.text), item)
    for tid, (title, ptid, depth, _) in sorted(want.items(), key=lambda kv: (kv[1][2], -kv[1][3])):
        if tid in mp:
            continue
        match = unmapped_by_text.pop(norm(title), None)
        if match:                                     # first run / same text already there
            log(f"Link existing Keep item {title!r}")
            mp[tid] = {"keep": match.id, "title": match.text}
            mapped_keep.add(match.id)
            continue
        # Keep only indents one level: hang deeper subtasks off their top-level ancestor
        root = ptid
        while root and want.get(root, (None, None))[1]:
            root = want[root][1]
        pitem = items.get(mp.get(root, {}).get("keep")) if root else None

        def add(t=title, p=pitem):
            if p is not None:
                new = note.add(t, False, int(p.sort) - 1)
                p.indent(new)
            else:
                new = note.add(t, False, gkeepapi.node.NewListItemPlacementValue.Bottom)
            items[new.id] = new
            return new
        new = act(f"Keep: add {title!r}" + (f" under {pitem.text!r}" if pitem else ""), add)
        if new is not None:
            mp[tid] = {"keep": new.id, "title": title}
            mapped_keep.add(new.id)

    if first and not IMPORT_EXISTING:
        seen |= {i.id for i in note.items if i.id not in mapped_keep}

    # 4. order: TickTick items on top in TickTick's order, Keep-only items below in their own order
    order = keep_order(note, {m["keep"]: want[t][3] for t, m in mp.items() if t in want})
    if order:
        def apply(order=order):
            for n, it in enumerate(order):
                it.sort = (len(order) - n) * 1024
        act(f"Keep: reorder {len(order)} items", apply)

    if DRY:
        log(f"dry run: {len(changes)} change(s), nothing written")
        return
    keep.sync()
    save("keep_cache.json", keep.dump())
    state["seen"] = sorted(seen)
    save("state.json", state)
    log(f"sync ok: {len(changes)} change(s), {len(mp)} linked items")


def main():
    if not NOTE_ID:
        raise SystemExit("Set KEEP_NOTE_ID in .env (setup_keep.py lists your notes)")
    keep, tt = keep_login(), TickTick()
    while True:
        try:
            run_once(keep, tt)
            if KUMA and not DRY:
                requests.get(KUMA, params={"status": "up", "msg": "OK"}, timeout=10)
        except Exception as e:
            log("ERROR", e)
            traceback.print_exc()
            if "--loop" not in sys.argv:
                sys.exit(1)
        if "--loop" not in sys.argv:
            return
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
