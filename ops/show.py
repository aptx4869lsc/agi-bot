import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8", errors="replace").splitlines()
a, b = int(sys.argv[1]), int(sys.argv[2])
for i in range(a, min(b, len(t)) + 1):
    print("%4d %s" % (i, t[i-1].rstrip()))
