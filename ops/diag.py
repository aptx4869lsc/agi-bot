import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\logs\journal.jsonl")
rows = []
for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
    try: rows.append(json.loads(line))
    except Exception: pass
for r in rows[-160:]:
    if r.get("event") in ("bundle", "submit") :
        print("###", r["t"][5:19], r["event"], (r.get("slug") or "")[:40], "ok=", r.get("ok"))
        print((r.get("tail") or "").strip()[:1200])
        print()
