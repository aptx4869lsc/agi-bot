import pathlib, py_compile
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
lines = t.split(nl)
head = [l for l in lines[:30] if l.startswith("import ") or l.startswith("from ")]
if any(l.strip() in ("import re", "import re as _re") for l in lines[:40]):
    print("already has import re at top")
else:
    idx = 0
    for i, l in enumerate(lines[:30]):
        if l.startswith("import ") or l.startswith("from "):
            idx = i + 1
    lines.insert(idx, "import re")
    t = nl.join(lines)
    p.write_bytes(t.encode("utf-8"))
    print("import re inserted at line", idx + 1)
py_compile.compile(str(p), doraise=True); print("compile OK")
