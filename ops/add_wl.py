import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\evolve.py")
t = p.read_text(encoding="utf-8")
if '"claim.py"' in t:
    print("already in whitelist"); raise SystemExit
old = '"tracker.py", "github.py", "teleai.py", "state.py", "config.py", "evolve.py", "think.py",'
new = '"tracker.py", "github.py", "teleai.py", "state.py", "config.py", "evolve.py", "think.py",\n    "claim.py",'
assert old in t
p.write_text(t.replace(old, new, 1), encoding="utf-8")
py_compile.compile(str(p), doraise=True)
print("claim.py added to evolve whitelist + compile OK")
