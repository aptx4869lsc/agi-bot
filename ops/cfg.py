import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\config.json")
d = json.loads(p.read_text(encoding="utf-8"))
pol = d["policy"]
pol["max_submissions_per_day"] = 10
pol["max_tokens_per_day"] = 10000000
p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
print("subs/day =", pol["max_submissions_per_day"], "| tokens/day =", pol["max_tokens_per_day"])
