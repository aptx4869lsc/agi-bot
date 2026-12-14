import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
slug = sys.argv[1]
for w in (ROOT/"work").glob("*"+slug[-20:]+"*"):
    print("work:", w.name)
    for f in (w/"transcripts").glob("*.json"):
        try: d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except Exception as e: print(" ", f.name, "parse err", e); continue
        msgs = d.get("messages") or d.get("session", {}).get("messages") or []
        print(" ", f.name, "msgs=", len(msgs))
        for i, m in enumerate(msgs):
            role = m.get("role")
            tc = m.get("tool_calls") or []
            if role == "assistant" and tc:
                for c in tc:
                    fn = (c.get("function") or {})
                    nm = fn.get("name")
                    args = fn.get("arguments")
                    p = ""
                    try:
                        p = json.loads(args).get("path") or json.loads(args).get("file_path") or ""
                    except Exception:
                        p = str(args)[:40]
                    print("   #%d %s %s %s" % (i, role, nm, p))
