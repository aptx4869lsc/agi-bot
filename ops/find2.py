import pathlib, re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\bot.py")
for i, l in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
    if re.search(r"sweep\(|def daemon|self\.tracker|tr\.sweep|_self_audit\(|def loop|while True|time\.sleep", l):
        print("%4d %s" % (i, l.rstrip()[:110]))
