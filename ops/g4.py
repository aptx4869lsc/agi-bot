import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
for f in ("builder.py", "bot.py"):
    p = pathlib.Path(r"D:\makefun-bot") / f
    for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if "verify_bundle" in l or "bundle rc=" in l or ".bundle(" in l:
            print("%s:%d %s" % (f, i, l.rstrip()[:120]))
