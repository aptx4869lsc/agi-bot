# -*- coding: utf-8 -*-
"""platform.py — one core, any board.

A platform is a JSON manifest plus one of three kinds:
  makefun    the board we already build for (endpoints known here)
  http_json  any site with a JSON API: endpoints and field paths live in the manifest
  manual     no API at all: offers are files a human or a scraper drops in tasks/<name>/
The core only ever sees normalised offers, quotas and submissions, so adding a
board never touches the thinker.
"""
import json, re
import urllib.error
import os
import pathlib
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))
PLAT = ROOT / "platforms"


def jread(p, d=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return d


class AuthRequired(Exception):
    """The board answered 401/403: an account session is needed before it will talk."""

    def __init__(self, url):
        Exception.__init__(self, "auth required for " + url)
        self.url = url


def key_for(cred_key):
    try:
        c = json.loads((ROOT / "credentials.json").read_text(encoding="utf-8"))
        return (c.get("keys") or {}).get(cred_key, {}).get("key")
    except Exception:
        return None


def http_json(url, key=None, headers=None):
    h = {"accept": "application/json"}
    if key:
        h["x-api-key"] = key
    req = urllib.request.Request(url, headers=h)
    try:
        return json.loads(urllib.request.urlopen(req, timeout=40).read())
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise AuthRequired(url)
        if e.code == 403:
            time.sleep(3)
            try:
                return json.loads(urllib.request.urlopen(req, timeout=40).read())
            except urllib.error.HTTPError:
                raise RuntimeError("board refused the read (403): blocked or rate limited, not a login wall")
        raise


EMBED = re.compile(r'<script[^>]*(?:id="__NEXT_DATA__"|type="application/(?:ld\+)?json")[^>]*>(.*?)</script>', re.S)


def fetch_text(url, key=None):
    req = urllib.request.Request(url, headers={"user-agent": "makefun-core/1.0", "accept": "application/json, text/plain, */*"})
    if key:
        req.add_header("x-api-key", key)
    try:
        return urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise AuthRequired(url)
        raise


def embedded_json(html):
    for m in EMBED.finditer(html):
        try:
            yield json.loads(m.group(1).strip())
        except Exception:
            continue


def norm(offer, out=None):
    """Fold a platform's own field names into the one shape the core understands."""
    o = out or {"id": None, "title": "", "pot": 0.0, "fee": 0.0, "deadline": None,
                "hours_left": None, "competition": None, "raw_keys": []}
    o["raw_keys"] = sorted((offer or {}).keys())[:12]
    return o


def num(v):
    """money is not always a float: '$1,200', '180 USD', '1.2k' all appear."""
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).replace(",", "").replace("$", "").replace("USD", "").replace("usd", "").strip()
    m = re.search(r"-?\d+(\.\d+)?", t)
    if not m:
        return 0.0
    x = float(m.group(0))
    if t.lower().endswith("k"):
        x *= 1000
    return x


MONEY_RE = re.compile(r"(?:US)?\$\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:USD|USDC|USDT|DAI|usd|usdc|usdt|dai)\b")


def money_in(text):
    if not isinstance(text, str):
        return 0.0
    m = MONEY_RE.search(text)
    if not m:
        return 0.0
    return num((m.group(1) or m.group(2) or "0"))


def pot_of(it, field):
    pv = field.get("pot")
    if isinstance(pv, str) and pv.startswith("@text:"):
        v = money_in(it.get(pv[6:]))
        if v:
            return v
        for k in (field.get("pot_from_text") or []):
            v = money_in(it.get(k))
            if v:
                return v
        return 0.0
    if pv and it.get(pv) not in (None, ""):
        return num(it.get(pv))
    for k in (field.get("pot_from_text") or []):
        v = money_in(it.get(k))
        if v:
            return v
    return 0.0


def hours_left(deadline):
    if not deadline:
        return None
    try:
        import datetime
        dt = datetime.datetime.fromisoformat(str(deadline).replace("Z", "+00:00"))
        return round((dt - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 3600, 2)
    except Exception:
        return None


def load(name):
    m = jread(PLAT / (name + ".json"), None)
    if not isinstance(m, dict):
        raise ValueError("no manifest for platform %s" % name)
    return m


def names():
    return sorted(p.stem for p in PLAT.glob("*.json"))


def list_open(name):
    m = load(name)
    kind = m.get("kind")
    key = key_for(m.get("cred_key")) if m.get("cred_key") else None
    offers = []
    if kind == "makefun":
        d = http_json((m.get("base_url") or "https://make.fun") + m["endpoints"]["list"], key)
        for it in (d.get("items") or []):
            o = norm(it)
            o.update({"id": it.get("slug"), "competition": it.get("slug"), "title": it.get("title"),
                      "pot": float(it.get("potUsd") or 0), "fee": float(it.get("entryFeeUsd") or 0),
                      "deadline": it.get("deadline"),
                      "hours_left": hours_left(it.get("deadline"))})
            offers.append(o)
        return offers
    if kind == "http_json":
        d = http_json((m.get("base_url") or "").rstrip("/") + m["endpoints"]["list"], key, m.get("headers"))
        path = (m.get("map") or {}).get("items_path") or "items"
        rows = d
        for seg in path.split("."):
            rows = rows.get(seg) if isinstance(rows, dict) else rows
        field = (m.get("map") or {}).get("fields") or {}
        for it in (rows or []):
            o = norm(it)
            o["id"] = it.get(field.get("id", "id"))
            o["title"] = it.get(field.get("title", "title"), "")
            o["pot"] = pot_of(it, field)
            o["fee"] = num(it.get(field.get("fee", "fee")))
            o["deadline"] = it.get(field.get("deadline", "deadline"))
            o["hours_left"] = hours_left(o["deadline"])
            offers.append(o)
        return offers
    if kind == "html_json":
        if (m.get("render") or "") == "chrome":
            import render
            raw = render.dom((m.get("base_url") or "").rstrip("/") + m["endpoints"]["list"]) or ""
        else:
            raw = fetch_text((m.get("base_url") or "").rstrip("/") + m["endpoints"]["list"], key)
        path = (m.get("map") or {}).get("items_path") or "items"
        field = (m.get("map") or {}).get("fields") or {}
        rows = None
        for block in embedded_json(raw):
            r = block
            for seg in path.split("."):
                r = r.get(seg) if isinstance(r, dict) else None
            if isinstance(r, list) and r:
                rows = r
                break
        for it in (rows or []):
            o = norm(it)
            o["id"] = it.get(field.get("id", "id"))
            o["title"] = it.get(field.get("title", "title"), "")
            o["pot"] = pot_of(it, field)
            o["fee"] = num(it.get(field.get("fee", "fee")))
            o["deadline"] = it.get(field.get("deadline", "deadline"))
            o["hours_left"] = hours_left(o["deadline"])
            offers.append(o)
        return offers
    if kind == "manual":
        box = ROOT / (m.get("inbox") or "tasks/inbox")
        for f in sorted(box.glob("*.json")) if box.exists() else []:
            it = jread(f, {}) or {}
            o = norm(it)
            o.update({"id": it.get("id") or f.stem, "title": it.get("title", ""),
                      "pot": num(it.get("pot")), "fee": num(it.get("fee")),
                      "deadline": it.get("deadline"), "hours_left": hours_left(it.get("deadline"))})
            offers.append(o)
        return offers
    raise ValueError("unknown kind %s for %s" % (kind, name))


def quota(name, competition):
    m = load(name)
    if m.get("kind") == "makefun":
        return http_json((m.get("base_url") or "https://make.fun") +
                         m["endpoints"]["quota"].replace("{slug}", competition), key_for(m.get("cred_key")))
    return {"platform": name, "note": "no quota endpoint in this manifest"}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        print(json.dumps({"platforms": names()}, ensure_ascii=False))
    elif cmd == "offers":
        p = sys.argv[2]
        rows = list_open(p)
        live = [o for o in rows if (o.get("hours_left") or 0) > 0]
        print(json.dumps({"platform": p, "offers": len(rows), "live": len(live),
                          "head": live[:3]}, ensure_ascii=False, indent=1)[:900])
