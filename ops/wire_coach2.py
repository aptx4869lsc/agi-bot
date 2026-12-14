import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\evolve.py")
t = p.read_text(encoding="utf-8")
if "{_ct}" in t:
    print("prompt already uses _ct"); raise SystemExit
i = t.find("{reason}")
if i < 0:
    print("NO {reason} in prompt"); raise SystemExit
t = t[:i] + "{reason}{_ct}" + t[i+len("{reason}"):]
p.write_bytes(t.encode("utf-8"))
print("_ct inserted into prompt")
py_compile.compile(str(p), doraise=True); print("compile OK")
