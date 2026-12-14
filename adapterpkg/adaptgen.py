"""adaptgen: given a board we have never seen, derive its adapter.

No site-specific code. We walk any JSON, find the array of objects that looks
like a list of paid tasks, score every candidate key against field synonyms
and against the shape of its values, write a manifest, then try to read the
board through it before we accept it.
"""
import json, re, sys, time
import urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

SYN = {
    "id": ["id", "slug", "uuid", "uid", "key", "handle", "code", "ref"],
    "title": ["title", "name", "headline", "subject", "label", "task", "summary", "position"],
    "pot": ["pot", "prize", "reward", "bounty", "payout", "amount", "budget", "total", "usd",
            "reward_usd", "prize_pool", "bounty_usd", "pay"],
    "fee": ["fee", "entryfee", "entry_fee", "entryfeeusd", "cost", "price", "deposit", "charge"],
    "deadline": ["deadline", "applyby", "apply_by", "openuntil", "closes", "close", "ends", "end", "due", "duedate", "closesat",
                 "expires", "expiresat", "enddate", "close_date"],
}
MONEY = re.compile(r"[$]?\s*[\d,]+(\.\d+)?\s*(k|usd)?", re.I)


def walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk(v, (path + "." + k).lstrip("."))
    elif isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj[:10]):
            yield path or "items", obj
        for i, v in enumerate(obj[:3]):
            yield from walk(v, "%s[%d]" % (path, i))


def best_items(payload):
    cands = [(p, a) for p, a in walk(payload)]
    if not cands:
        return "items", []
    def score(c):
        p, a = c
        return (len(a), 1 if p else 0, -len(p))
    return max(cands, key=score)


def numeric_rate(rows, key):
    hits = 0
    for r in rows[:30]:
        v = r.get(key)
        if isinstance(v, (int, float)):
            hits += 1
        elif isinstance(v, str) and MONEY.search(v):
            hits += 1
    return hits / max(1, min(len(rows), 30))


def field_map(row, rows):
    out, used = {}, set()
    for want, names in SYN.items():
        best, best_s = None, -1
        for k in row.keys():
            if k in used:
                continue
            lk = str(k).lower().replace("_", "").replace("-", "")
            if lk in [n.replace("_", "") for n in names]:
                s = 1.0
            elif any(n.replace("_", "") in lk for n in names):
                s = 0.7
            else:
                continue
            if want in ("pot", "fee"):
                s = s * 0.6 + numeric_rate(rows, k) * 0.4
            if s > best_s:
                best, best_s = k, s
        if best is not None:
            out[want] = best
            used.add(best)
    return out, round(len(out) / 5.0, 2)


def economics(row, rows):
    keys = {str(k).lower() for k in row.keys()}
    comp = next((k for k in row.keys() if str(k).lower() in
                 ("submissions", "submissioncount", "entries", "players", "participants", "teams")), None)
    has_rank = any("rank" in str(k).lower() for k in row.keys())
    return {
        "entry_fee": "fee" if "fee" in keys or "entryfeeusd" in keys else "0",
        "competition_signal": comp or "none-on-board",
        "payout_shape": "ranked" if has_rank else "unknown",
        "cash_confidence": "high" if any(numeric_rate(rows, k) > 0.6 for k in row.keys()
                                        if any(n in str(k).lower() for n in SYN["pot"])) else "low",
        "source": "inferred-from-shape",
    }


def build(url, payload, name, kind="http_json"):
    items_path, rows = best_items(payload)
    if not rows:
        return None, "payload has no array of objects; cannot derive a task list"
    fields, conf = field_map(rows[0], rows)
    pot_from_text = None
    if "pot" not in fields:
        # money often lives in prose, not in its own field
        plist = []
        for k in rows[0].keys():
            if not isinstance(rows[0].get(k), str) or any(x in str(k).lower() for x in ("url", "link", "id", "html", "avatar", "_at")):
                continue
            hits = sum(1 for r in rows[:20] if MONEY.search(str(r.get(k) or "")))
            if hits >= max(1, int(0.3 * min(len(rows), 20))):
                plist.append(k)
        if plist:
            fields["pot"] = "@text:" + plist[0]
            pot_from_text = plist
        if pot_from_text:
            conf = round(min(1.0, conf + 0.15), 2)
    missing = [k for k in ("title", "deadline") if k not in fields]
    if "pot" not in fields:
        return None, "no payout field or payout text among keys %s: not a paid board" % sorted(rows[0].keys())[:8]
    base = re.sub(r"(/[^/]*)?(\?.*)?$", "", url)
    path = url[len(base):] or "/"
    man = {"name": name, "kind": kind, "base_url": base,
           "endpoints": {"list": path},
           "map": ({"items_path": items_path, "fields": fields} if not pot_from_text else
                   {"items_path": items_path, "fields": fields, "pot_from_text": (pot_from_text if isinstance(pot_from_text, list) else [pot_from_text])}),
           "economics": economics(rows[0], rows),
           "inferred": {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rows_seen": len(rows),
                        "confidence": conf, "missing": missing},
           "note": "generated by adaptgen from a board it had never seen"}
    return man, None


def selftest(name):
    import platform as core
    try:
        offers = core.list_open(name)
    except Exception as e:
        return False, "loader raised: %s: %s" % (type(e).__name__, str(e)[:80])
    live = [o for o in offers if (o.get("hours_left") or 0) > 0 or o.get("deadline") in (None, "")]
    if not offers:
        return False, "manifest read 0 rows"
    return True, "%d offers read, %d live, first=%r pot=%s" % (
        len(offers), len(live), (offers[0].get("title") or "")[:40], offers[0].get("pot"))


def register(man, verdict):
    path = ROOT / "platforms" / (man["name"] + ".json")
    for old in (str(path) + ".rejected",):
        try:
            Path(old).unlink()
        except Exception:
            pass
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    reg = ROOT / "state" / "platform_registry.json"
    try:
        d = json.loads(reg.read_text(encoding="utf-8")) if reg.exists() else {}
    except Exception:
        d = {}
    d[man["name"]] = {"manifest": str(path), "selftest": verdict, "economics": man.get("economics"),
                      "confidence": man.get("inferred", {}).get("confidence")}
    reg.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(path)


# --- when the site has no API but still carries a payload -------------------
EMBED = re.compile(r'<script[^>]*(?:id="__NEXT_DATA__"|type="application/(?:ld\+)?json")[^>]*>(.*?)</script>', re.S)


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"user-agent": "adaptgen/1.0", "accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        return r.headers.get("content-type", ""), raw


def embedded(html):
    for m in EMBED.finditer(html):
        try:
            yield json.loads(m.group(1).strip())
        except Exception:
            continue


def auto(url, name):
    """One entry point: JSON API, JSON inside HTML, or nothing at all."""
    try:
        ctype, raw = fetch(url)
    except Exception as e:
        if type(e).__name__ == "AuthRequired" or (type(e).__name__ == "HTTPError" and getattr(e, "code", 0) in (401, 403)):
            return None, "AUTH_REQUIRED: board needs a logged-in session before it lists work"
        return None, "cannot fetch: %s" % str(e)[:80]
    if "json" in ctype or raw.lstrip()[:1] in "{[":
        try:
            return build(url, json.loads(raw), name)
        except Exception as e:
            return None, "body was not valid json: %s" % str(e)[:60]
    tried = 0
    for block in embedded(raw):
        tried += 1
        man, err = build(url, block, name, kind="html_json")
        if man:
            man["inferred"]["payload_source"] = "json embedded in html"
            man["inferred"]["embedded_blocks_tried"] = tried
            return man, None
    # nothing on the wire: render the page, then read the dom
    try:
        import render
        dom = render.dom(url)
    except Exception:
        dom = ""
    if dom:
        for block in embedded(dom):
            tried += 1
            man, err = build(url, block, name, kind="html_json")
            if man:
                man["render"] = "chrome"
                man["inferred"]["payload_source"] = "headless render (chrome --dump-dom)"
                man["inferred"]["embedded_blocks_tried"] = tried
                return man, None
    if not tried:
        return None, "no json on the wire and nothing in the rendered dom; needs a manual inbox entry"
    return None, "embedded json present (%d blocks) but none looked like paid tasks" % tried
