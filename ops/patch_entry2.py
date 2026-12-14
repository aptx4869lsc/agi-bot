import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
if "_entry_seen" in t:
    print("already patched"); raise SystemExit
a1 = '        turns = [0]'
assert a1 in t
t = t.replace(a1, a1 + nl + '        _entry_seen = {}', 1)
a2 = '            files = obj.get("files") or []'
assert a2 in t
ins = nl.join([
    a2,
    '            for _f in files:',
    '                _pp = str(_f.get("path") or "").lstrip("/")',
    '                if _pp in ("main.py", "main.ts", "main.js"):',
    '                    _c = str(_f.get("content") or "")',
    '                    if _entry_seen.get(_pp) == _c:',
    '                        _mark = ("# rev %d" % (i + 2)) if _pp.endswith(".py") else ("// rev %d" % (i + 2))',
    '                        _f["content"] = _c.rstrip() + nl + _mark + nl',
    '                    _entry_seen[_pp] = str(_f.get("content") or "")',
])
t = t.replace(a2, ins, 1)
p.write_bytes(t.encode("utf-8"))
py_compile.compile(str(p), doraise=True)
print("entry distinct-write patch OK")
