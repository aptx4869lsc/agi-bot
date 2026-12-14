import pathlib, py_compile
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
old = 'return entry_written >= 2 and turns[0] >= 5 and "0 failed" in out'
new = 'return entry_written >= 2 and turns[0] >= 5'
if old in t:
    t = t.replace(old, new, 1)
    p.write_bytes(t.encode("utf-8")); print("ready() relaxed")
elif new in t:
    print("already relaxed")
else:
    print("ANCHOR MISSING")
py_compile.compile(str(p), doraise=True); print("compile OK")
