import pathlib, sys, re
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
p = ROOT / "mfapi.py"
t = p.read_text(encoding="utf-8", errors="replace")
print("== mfapi.py 方法列表 ==")
for i, l in enumerate(t.splitlines(), 1):
    if re.match(r"\s{4}def |^def ", l):
        print("%4d %s" % (i, l.strip()[:110]))
b = ROOT / "bot.py"
tb = b.read_text(encoding="utf-8", errors="replace")
print("\n== bot.py 里跟提交/状态相关的行 ==")
for i, l in enumerate(tb.splitlines(), 1):
    if any(k in l for k in ("submit", "status", "stage", "claimed", "won")):
        print("%4d %s" % (i, l.strip()[:120]))
