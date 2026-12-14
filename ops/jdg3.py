import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
t = pathlib.Path(r"D:\makefun-bot\judge.py").read_text(encoding="utf-8", errors="replace").splitlines()
for i in range(90, 126):
    print("%4d %s" % (i + 1, t[i].rstrip()))
