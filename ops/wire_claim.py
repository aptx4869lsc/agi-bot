import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
b = ROOT / "bot.py"
t = b.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
if "import claim" in t:
    print("already wired"); raise SystemExit
old = "                self.tr.sweep()"
assert old in t
new = old + nl + "                try:" + nl + "                    import claim as _claim_mod" + nl + "                    _claim_mod.scan(self)" + nl + "                except Exception as _e:" + nl + "                    self.state.log(\"claim_error\", err=str(_e)[:300])"
t = t.replace(old, new, 1)
b.write_bytes(t.encode("utf-8"))
py_compile.compile(str(b), doraise=True)
print("claim hooked into daemon + compile OK")

ev = ROOT / "evolve.py"
te = ev.read_text(encoding="utf-8")
if '"claim.py"' not in te:
    import re
    m = re.search(r'ALLOW\w*\s*=\s*\(([^)]*)\)', te)
    if m:
        body = m.group(1).rstrip()
        te = te[:m.start(1)] + body + (", " if body.strip() else "") + '"claim.py"' + te[m.end(1):]
        ev.write_bytes(te.encode("utf-8"))
        py_compile.compile(str(ev), doraise=True)
        print("evolve whitelist + claim.py OK")
    else:
        print("WARN: 未找到白名单常量，需手工加 claim.py")
else:
    print("evolve whitelist already has claim.py")
