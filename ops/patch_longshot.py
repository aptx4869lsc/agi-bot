import json, pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
R = pathlib.Path(r"D:\makefun-bot")
nl = "\r\n"
b = R / "bot.py"
t = b.read_text(encoding="utf-8")
old = "            pool = [(sc, c) for sc, c in pool if sc >= 10]"
if old in t:
    new = nl.join([
        "            _min_sc = int(self.cfg[\"policy\"].get(\"long_shot_min_score\", 35))",
        "            _min_pz = float(self.cfg[\"policy\"].get(\"long_shot_min_prize\", 5))",
        "            _before = len(pool)",
        "            pool = [(sc, c) for sc, c in pool if sc >= _min_sc",
        "                    and float(c.get(\"reward_usd\") or 0) >= _min_pz]",
        "            if len(pool) < _before:",
        "                self.state.log(\"longshot_dropped\", n=_before - len(pool),",
        "                               min_score=_min_sc, min_prize=_min_pz)",
    ])
    t = t.replace(old, new, 1)
    b.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(b), doraise=True)
    print("long-shot floor applied")
else:
    print("already patched" if "long_shot_min_score" in t else "ANCHOR MISSING")

c = R / "config.json"
d = json.loads(c.read_text(encoding="utf-8"))
pol = d["policy"]
pol["long_shot_min_score"] = 35
pol["long_shot_min_prize"] = 5
c.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
print("config: long_shot_min_score=35 long_shot_min_prize=5")
