import json, pathlib, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
sd = ROOT/"sessions"
fs = sorted(sd.glob("*.json"), key=lambda p: p.stat().st_mtime)[-3:]
for f in fs:
    d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
    msgs = d.get("messages") or []
    print(f.name, "size=%d msgs=%d" % (f.stat().st_size, len(msgs)), time.strftime("%H:%M:%S", time.localtime(f.stat().st_mtime)))
    w = 0
    for m in msgs:
        for c in (m.get("tool_calls") or []):
            fn = c.get("function") or {}
            try: a = json.loads(fn.get("arguments") or "{}")
            except Exception: a = {}
            p = a.get("path") or a.get("file_path") or ""
            if p.endswith(("main.py", "main.ts", "main.js")):
                w += 1
    print("   写入口的次数:", w)
