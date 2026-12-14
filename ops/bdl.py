import json, pathlib, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
for line in (ROOT/"logs"/"journal.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-400:]:
    try: d = json.loads(line)
    except Exception: continue
    if d.get("event") in ("bundle",) and d.get("ok") is False:
        print("###", d["t"], d.get("slug"))
        print("tail:", (d.get("tail") or "")[:600])
# 看该单工作目录
for w in (ROOT/"work").glob("*washing*"):
    print("\nwork:", w.name)
    for f in w.iterdir():
        print("  ", f.name, f.stat().st_size if f.is_file() else "<dir>")
    tp = w/"transcripts.tar.gz"
    print("  tar exists:", tp.exists(), tp.stat().st_size if tp.exists() else 0)
