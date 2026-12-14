import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
t = pathlib.Path(r"D:\makefun-bot\bot.py").read_text(encoding="utf-8", errors="replace").splitlines()
for j in range(153, 190):
    print("%4d %s" % (j + 1, t[j].rstrip()[:120]))
