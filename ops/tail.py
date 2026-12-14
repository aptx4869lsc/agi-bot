import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\logs\journal.jsonl")
rows = p.read_text(encoding="utf-8", errors="replace").splitlines()[-14:]
for l in rows:
    try: d = json.loads(l)
    except Exception: continue
    ex = {k: v for k, v in d.items() if k not in ("t", "event")}
    s = json.dumps(ex, ensure_ascii=False)
    print(d["t"][11:19], d["event"], s[:180])
