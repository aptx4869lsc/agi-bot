# -*- coding: utf-8 -*-
import json, pathlib, sys
sys.path.insert(0, r"D:\makefun-bot"); sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import bot as bot_mod
b = bot_mod.Bot()
cands = b.candidates()
print("候选总数:", len(cands))
op = [c for c in cands if not c["_gate"]]
print("未受限:", len(op))
rows = []
for c in op:
    t = b.state.data["tasks"].get(c["slug"], {})
    rows.append((t.get("status"), int(t.get("score") or 0), float(c.get("reward_usd") or 0),
                 round(float(c.get("hours_left") or 0), 1), c["slug"][:44], c.get("submissions")))
rows.sort(key=lambda r: (-r[1], -r[2]))
print("%-13s %5s %8s %6s %s" % ("status", "score", "prize", "left_h", "slug"))
for r in rows[:14]:
    print("%-13s %5d %8.1f %6.1f %s subs=%s" % r)
from collections import Counter
print("未受限状态分布:", dict(Counter(r[0] for r in rows)))
print("门禁分布:", dict(Counter(c["_gate"] for c in cands if c["_gate"])))
