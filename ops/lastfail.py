import json, pathlib
p = pathlib.Path(r"D:\makefun-bot\logs\journal.jsonl")
rows = [json.loads(l) for l in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-200:] if l.strip()]
for r in reversed(rows):
    if r.get("event") in ("build_done", "submit", "triage", "window_defer", "window_stale", "bundle_gate"):
        print(r["t"], r["event"], r.get("slug", "")[:40], "ok=", r.get("ok"))
        txt = (r.get("tail") or "")
        for line in txt.splitlines():
            if "not ready" in line or "fix " in line or "failed" in line or "passed" in line:
                print("   |", line[:160])
        if r.get("event") == "triage":
            print("   |", {k: v for k, v in r.items() if k not in ("t", "event")})
        break
