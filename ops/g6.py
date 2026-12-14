import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\bot.py")
t = p.read_text(encoding="utf-8", errors="replace").splitlines()
start = None
for i, l in enumerate(t):
    if "def scan(" in l:
        start = i
        break
if start is not None:
    for j in range(start, min(start + 62, len(t))):
        print("%4d %s" % (j + 1, t[j].rstrip()[:120]))
