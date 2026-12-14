import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
R = pathlib.Path(r"D:\makefun-bot")
t = (R / "bot.py").read_text(encoding="utf-8", errors="replace").splitlines()
start = next((i for i, l in enumerate(t) if "def candidates(" in l), 60)
for j in range(start, min(start + 22, len(t))):
    print("%4d %s" % (j + 1, t[j].rstrip()[:130]))
print("---- fallback ----")
for j in range(152, min(198, len(t))):
    print("%4d %s" % (j + 1, t[j].rstrip()[:130]))
print("---- prefilter ----")
p = (R / "judge.py").read_text(encoding="utf-8", errors="replace").splitlines()
s2 = next((i for i, l in enumerate(p) if "def prefilter(" in l), 90)
for j in range(s2, min(s2 + 40, len(p))):
    print("%4d %s" % (j + 1, p[j].rstrip()[:130]))
