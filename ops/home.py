import json, subprocess, sys, pathlib
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
out = pathlib.Path(r"D:\makefun-bot\run\home.json")
if not out.exists():
    s = subprocess.run([r"C:\nvm4w\nodejs\node.exe", r"D:\makefun-bot\vendor\makefun.mjs", "status", "--json"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    txt = s.stdout
    i, j = txt.find("{"), txt.rfind("}")
    out.write_text(txt[i:j+1], encoding="utf-8")
d = json.loads(out.read_text(encoding="utf-8"))
print("top keys:", list(d.keys()))
def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if "claim" in k.lower() and not isinstance(v, (dict, list)):
                print("  %s.%s = %s" % (path, k, str(v)[:60]))
            walk(v, path + "." + k)
    elif isinstance(o, list):
        for n, v in enumerate(o[:50]):
            walk(v, "%s[%d]" % (path, n))
print("\n== 含 claim 的字段 ==")
walk(d)
for key in ("prizes", "claims", "claimable", "prizes_to_claim"):
    if key in d:
        print("\n%s:" % key, json.dumps(d[key], ensure_ascii=False)[:800])
