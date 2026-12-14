# -*- coding: utf-8 -*-
import json, sys, pathlib
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
req = json.loads((ROOT/"work"/("tok"+"en-radar-01")/"requirements.json").read_text(encoding="utf-8"))
print("## quota:", json.dumps(req.get("quota"), ensure_ascii=False)[:1500])
print("\n## how_to_submit:", str(req.get("how_to_submit"))[:2200])
