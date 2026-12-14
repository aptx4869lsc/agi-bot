import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\evolve.py")
t = p.read_text(encoding="utf-8")
if '"heartbeat.py"' in t:
    print("already"); raise SystemExit
old = '"claim.py",'
assert old in t
p.write_text(t.replace(old, '"claim.py", "heartbeat.py",', 1), encoding="utf-8")
py_compile.compile(str(p), doraise=True)
print("heartbeat.py whitelisted")
