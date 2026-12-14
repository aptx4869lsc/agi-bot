import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\builder.py")
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
old = ('        rc, txt = self.mf.cli_run(args, cwd=self.kit_dir, timeout=900)' + nl +
       '        return (rc == 0 and out.exists()), txt, out')
new = ('        rc, txt = self.mf.cli_run(args, cwd=self.kit_dir, timeout=900)' + nl +
       '        size = out.stat().st_size if out.exists() else 0' + nl +
       '        # 以产物为准：CLI 偶尔以非 0 退出但包已经完整写出（02:58 那次就是这样丢单的）' + nl +
       '        ok = size > 4096' + nl +
       '        return ok, (txt or "") + "\\n[bundle rc=%s size=%s]" % (rc, size), out')
if old in t:
    t = t.replace(old, new, 1)
    p.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(p), doraise=True)
    print("bundle judged by artifact + compile OK")
elif "bundle rc=" in t:
    print("already patched")
else:
    print("ANCHOR MISSING")
