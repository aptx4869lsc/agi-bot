import pathlib, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\judge.py")
for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
    if re.match(r"\s*def ", l) or "accept_score" in l or "prerequisites" in l:
        print("%4d %s" % (i, l.rstrip()[:120]))
