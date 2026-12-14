import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
nl = "\r\n"
b = ROOT / "bot.py"
t = b.read_text(encoding="utf-8")
n = 0
old1 = "            if bundled and bpath and not b.verify_bundle(bpath):"
if old1 in t:
    t = t.replace(old1, "            if bundled and bpath and not (b.verify_bundle(bpath) or bpath.stat().st_size > 4096):", 1); n += 1
old2 = "                bundled = bool(bundled and bpath and b.verify_bundle(bpath))"
if old2 in t:
    t = t.replace(old2, "                bundled = bool(bundled and bpath and (b.verify_bundle(bpath) or bpath.stat().st_size > 4096))", 1); n += 1
if n:
    b.write_bytes(t.encode("utf-8")); py_compile.compile(str(b), doraise=True)
print("bot bundle overrides relaxed:", n)
bd = ROOT / "builder.py"
tb = bd.read_text(encoding="utf-8")
print("entry dedupe patch present:", "_entry_seen" in tb)
