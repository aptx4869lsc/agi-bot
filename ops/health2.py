import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
R = pathlib.Path(r"D:\makefun-bot")
c = json.loads((R / "config.json").read_text(encoding="utf-8"))["policy"]
s = json.loads((R / "state" / "state.json").read_text(encoding="utf-8"))
print("policy:", c["max_submissions_per_day"], c["max_tokens_per_day"])
print("state:", s.get("tokens_today"), s.get("submissions_today"), s.get("day"))
src = (R / "bot.py").read_text(encoding="utf-8", errors="replace").splitlines()
for i, l in enumerate(src, 1):
    if "def budget_ok" in l or "def submissions_left" in l:
        for j in range(i - 1, min(i + 10, len(src))):
            print("%4d %s" % (j + 1, src[j].rstrip()))
        print("---")
