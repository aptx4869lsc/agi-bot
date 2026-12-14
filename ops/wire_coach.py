import pathlib, py_compile
sys_ = __import__("sys"); sys_.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\evolve.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
if "_coach" in t:
    print("already wired"); raise SystemExit
anchor = "def _prompt("
i = t.find(anchor)
if i < 0:
    print("NO _prompt"); raise SystemExit
# 在 _prompt 函数体第一行插入读取 coach.md
j = t.find(nl, t.find("):", i))
ins = (nl + '    _coach = ROOT / "evolve" / "coach.md"' + nl +
       '    _ct = _coach.read_text(encoding="utf-8", errors="ignore")[-1500:] if _coach.exists() else ""' + nl +
       '    if _ct:' + nl + '        _ct = "\\n\\n=== 教练（外部观察者）的最新意见，必须正面回应 ===\\n" + _ct' + nl)
t = t[:j] + ins + t[j:]
p.write_bytes(t.encode("utf-8"))
print("coach read inserted")
py_compile.compile(str(p), doraise=True); print("compile OK")
