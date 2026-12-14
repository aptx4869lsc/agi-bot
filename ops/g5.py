import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\bot.py")
t = p.read_text(encoding="utf-8", errors="replace").splitlines()
for i, l in enumerate(t, 1):
    if "def budget_ok" in l or "def submissions_left" in l:
        for j in range(i - 1, min(i + 14, len(t))):
            print("%4d %s" % (j + 1, t[j].rstrip()))
        print("---")
