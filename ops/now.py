import json, pathlib, time
p = pathlib.Path(r"D:\makefun-bot\logs\journal.jsonl")
rows = [json.loads(l) for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:] if l.strip()]
cnt = {}
for r in rows: cnt[r.get("event")] = cnt.get(r.get("event"), 0) + 1
print("event counts (last 400):", {k: v for k, v in sorted(cnt.items(), key=lambda x: -x[1])[:12]})
print("-- last 8 --")
for r in rows[-8:]:
    print(r["t"][11:19], r.get("event"), (r.get("slug") or "")[:36], "ok=", r.get("ok"), (r.get("text") or "")[:40])
