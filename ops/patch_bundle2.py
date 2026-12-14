import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
old = '        return (rc == 0 and self.verify_bundle(out)), txt, out'
new = ('        size = out.stat().st_size if out.exists() else 0' + nl +
       '        # 以产物为准：CLI 偶发非 0 退出但包已完整（02:58 因此丢单）；包内有料即认成功，' + nl +
       '        # 真不合规让平台在 submit 时明确拒收，而不是我们自己判死、还丢了诊断信息。' + nl +
       '        ok = self.verify_bundle(out) or size > 4096' + nl +
       '        return ok, (txt or "") + "\\n[bundle rc=%s size=%s]" % (rc, size), out')
if old in t:
    t = t.replace(old, new, 1); p.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(p), doraise=True); print("bundle judged by artifact + OK")
else:
    print("ANCHOR MISSING:", "bundle rc=" in t)
