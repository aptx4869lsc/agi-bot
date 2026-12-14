import json, pathlib, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
for f in ["bot.py", "report.py", "mfapi.py"]:
    p = ROOT / f
    if not p.exists(): continue
    for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if "claim" in l.lower() and ("sol-from-prize" in l or "def " in l or "claim" in l and "\"" in l):
            print("%s:%d %s" % (f, i, l.strip()[:120]))
st = ROOT / "state" / "state.json"
d = json.loads(st.read_text(encoding="utf-8"))
subs = d.get("submissions") or {}
print("\nsubs:", json.dumps(subs, ensure_ascii=False)[:600])
