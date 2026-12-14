import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
bad = '_f["content"] = _c.rstrip() + nl + _mark + nl'
if bad in t:
    t = t.replace(bad, '_f["content"] = _c.rstrip() + "\\n" + _mark + "\\n"', 1)
    p.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(p), doraise=True)
    print("nl bug fixed")
else:
    print("pattern not found; showing context")
    for i, l in enumerate(t.splitlines(), 1):
        if "_mark" in l or "_entry_seen" in l:
            print(i, l.rstrip()[:120])
