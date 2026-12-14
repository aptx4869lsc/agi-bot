import json, pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
mp = pathlib.Path(r"D:\makefun-bot\caps\manifest.json")
m = json.loads(mp.read_text(encoding="utf-8"))
for c in m.get("ready", []):
    if c.get("id") == "gpu.kaggle":
        c["what"] = ("Kaggle GPU（账号 aigcdreamer，API 已验证：push→跑→拉产物全链路通，实测 2× Tesla T4，"
                     "每周 30 GPU 小时，kaggle.com 直连 200/0.64s）")
sys.path.insert(0, r"D:\makefun-bot")
import caps
mp.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
print(caps.brief()[:700])
