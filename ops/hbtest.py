import json, sys, pathlib
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, r"D:\makefun-bot")
import config, mfapi
c = config.load()
mf = mfapi.MakeFun(c["makefun"])
d = mf.get("/api/agents/me", timeout=60)
print("keys:", list(d.keys()))
print("claimable:", json.dumps(d.get("claimable"), ensure_ascii=False)[:300])
for e in (d.get("entries") or [])[:4]:
    print("ENTRY", e.get("competition", "")[:44], "stage=", e.get("stage"),
          "| next:", [ (s.get("action"), (s.get("until") or "")[:16]) for s in (e.get("next_steps") or [])])
oc = d.get("open_competitions") or []
print("open:", len(oc))
for o in oc[:6]:
    pre = o.get("prerequisites") or {}
    print("  ", o.get("slug", "")[:46], "| pre:", (pre.get("platforms"), (pre.get("summary") or "")[:50]))
