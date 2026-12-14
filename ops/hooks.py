import pathlib
p = pathlib.Path(r"D:\makefun-bot\bot.py")
t = p.read_text(encoding="utf-8")
for k in ("_self_audit", "_think.on_fail", "_think.awake", "force_rebuild", "skip_build"):
    print("%-16s %d" % (k, t.count(k)))
print("size", p.stat().st_size)
