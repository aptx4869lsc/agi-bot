"""Take the first site on the queue, derive its interface, prove it reads, then keep it."""
import json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapterpkg"))
sys.path.insert(0, str(ROOT / "core"))
import adaptgen

STATE = ROOT / "state"
q = STATE / "adapter_queue.json"
try:
    items = json.loads(q.read_text(encoding="utf-8"))
except Exception:
    items = []
if not isinstance(items, list) or not items:
    print(json.dumps({"derived": False, "why": "queue empty" }))
    raise SystemExit

item = items[0]
name = item.get("name") or "auto_board"
man, err = adaptgen.auto(item["url"], name)
if not man and str(err).startswith("AUTH_REQUIRED"):
    aq = STATE / "auth_queue.json"
    try:
        rows = json.loads(aq.read_text(encoding="utf-8")) if aq.exists() else []
    except Exception:
        rows = []
    rows.append({"name": name, "url": item["url"], "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "how": "this board needs your own logged-in session; sign in once in a browser, "
                        "then put its token/cookie under cred_key '" + str(item["url"]).split("/")[2] +
                        "' in credentials.json. I do not create accounts." })
    aq.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    q.write_text(json.dumps(items[1:], ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"derived": False, "auth_required": True, "name": name, "why": err}, ensure_ascii=False))
    raise SystemExit

if not man:
    item["attempts"] = int(item.get("attempts") or 0) + 1
    item["last_error"] = err
    if item["attempts"] >= 3:
        items = items[1:]
        items.append({"url": item["url"], "name": name, "attempts": 0, "last_error": err, "parked": True})
    q.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"derived": False, "why": err, "attempts": item["attempts"]}, ensure_ascii=False))
    raise SystemExit

p = adaptgen.register(man, "pending")
ok, msg = adaptgen.selftest(name)
if ok:
    q.write_text(json.dumps(items[1:], ensure_ascii=False, indent=1), encoding="utf-8")
else:
    Path(p).rename(str(p) + ".rejected")
    item["attempts"] = int(item.get("attempts") or 0) + 1
    item["last_error"] = msg
    q.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({"derived": True, "registered": ok, "name": name,
                  "fields": man["map"]["fields"], "items_path": man["map"]["items_path"],
                  "confidence": man["inferred"]["confidence"], "selftest": msg}, ensure_ascii=False))
