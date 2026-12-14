import pathlib, sys, re
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\evolve.py")
for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
    if re.search(r"bot\.py|ALLOW|think\.py|WHITE", l):
        print("%4d %s" % (i, l.rstrip()[:120]))
