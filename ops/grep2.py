import pathlib, sys, re
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
pat = re.compile(sys.argv[1] if len(sys.argv) > 1 else "LICENSE|SPDX|push|remote|head_sha")
for f in ["builder.py", "github.py", "bot.py", "report.py"]:
    p = ROOT / f
    if not p.exists(): continue
    for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if pat.search(l):
            print("%s:%d %s" % (f, i, l.rstrip()[:130]))
