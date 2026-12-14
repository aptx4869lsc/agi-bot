import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\logs\journal.jsonl")
rows = [json.loads(l) for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-600:] if l.strip()]
tri = [r for r in rows if r.get("event") in ("triage", "window_defer", "window_stale", "bundle_gate")]
print("triage-ish events:", len(tri))
for r in tri[-4:]:
    print(r["t"][11:19], r.get("event"), (r.get("slug") or "")[:34], r.get("kind"), r.get("action"), (r.get("why") or "")[:60])
last = [r for r in rows if r.get("event") in ("build_done", "submit")][-2:]
for r in last:
    print("==", r["t"][11:19], r["event"], (r.get("slug") or "")[:34], "ok=", r.get("ok"))
    for line in (r.get("tail") or "").splitlines():
        if any(k in line for k in ("not ready", "fix ", "failed", "passed", "rejected", "run_complete")):
            print("   |", line[:150])
