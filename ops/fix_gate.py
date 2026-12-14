import pathlib, py_compile, re
ROOT = pathlib.Path(r"D:\makefun-bot")

# --- builder: transcripts_present 是打包后才满足的门，构建阶段不该因此判失败 ---
p = ROOT / "builder.py"
t = p.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in t else "\n"
old_cond = '            if "not ready: fix transcripts_present" in out or (rc != 0 and "transcripts_present" in out and "0 failed" not in out):'
new_cond = nl.join([
    '            if "not ready:" in out and "transcripts_present" in out:',
    '                _gates = re.findall(r"fix ([a-z_]+)", out.split("not ready:")[-1])',
    '                if not _gates or set(_gates) == {"transcripts_present"}:',
    '                    return True, out',
])
if old_cond in t:
    t = t.replace(old_cond, new_cond, 1)
    if "import re" not in t.split("class ")[0]:
        t = t.replace("import json", "import json" + nl + "import re", 1)
    p.write_bytes(t.encode("utf-8"))
    print("builder gate fixed")
else:
    print("builder gate anchor MISSING (already fixed?)")

# --- think: 这类"反正是打包后才满足"的提示，不要误判成窗口问题 ---
q = ROOT / "think.py"
s = q.read_text(encoding="utf-8")
if "fix transcripts_present" not in s:
    s = s.replace('    open_ts = window_epoch(txt)',
                  '    if "not ready: fix transcripts_present" in txt:\n'
                  '        return "bundle_gate"\n'
                  '    open_ts = window_epoch(txt)', 1)
    q.write_bytes(s.encode("utf-8"))
    print("think: bundle_gate short-circuit added")

for f in ("builder.py", "think.py"):
    py_compile.compile(str(ROOT / f), doraise=True)
    print("compile", f, "OK")
