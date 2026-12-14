import pathlib, py_compile
ROOT = pathlib.Path(r"D:\makefun-bot")
p = ROOT / "builder.py"
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
old = '            if str(obj.get("commit") or "").strip():' + nl + '                turns[0] += 1'
new = '            if files or str(obj.get("commit") or "").strip():' + nl + '                turns[0] += 1'
if old in t:
    t = t.replace(old, new, 1)
    p.write_bytes(t.encode("utf-8"))
    print("turns counting fixed")
elif 'if files or str(obj.get("commit")' in t:
    print("already fixed")
else:
    print("ANCHOR MISSING")
# 确认 transcripts 分支还在
print("has transcripts branch:", "not ready:" in t and "transcripts_present" in t)
py_compile.compile(str(p), doraise=True)
print("compile OK")
