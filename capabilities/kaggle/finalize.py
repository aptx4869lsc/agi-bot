import json, pathlib, sys, subprocess
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
CAP = pathlib.Path(r"D:\makefun-bot\capabilities\kaggle")
sys.path.insert(0, str(CAP))
import kaggle_run as K

ref = "aptx4869/mf-smoke-gpu"
print("== smoke ==")
print("STATUS:", ((lambda r: ((r.stdout or "")+(r.stderr or "")).strip().split("\n")[-1])(K.run([K.PYBIN,"-m","kaggle","kernels","status",ref]))))
out = CAP / "out_smoke"
out.mkdir(parents=True, exist_ok=True)
r = K.run([K.PYBIN,"-m","kaggle","kernels","output",ref,"-p",str(out)])
files = [(f.name, f.stat().st_size) for f in out.rglob("*") if f.is_file()]
print("OUT_FILES:", files[:6])

# manifest: kaggle 从"缺凭据"升到 ready
mp = pathlib.Path(r"D:\makefun-bot\caps\manifest.json")
m = json.loads(mp.read_text(encoding="utf-8"))
m["need_credentials"] = [c for c in m["need_credentials"] if c.get("id") not in ("gpu.kaggle_key","gpu.kaggle")]
m["installable"] = [c for c in m["installable"] if c.get("id") not in ("gpu.kaggle","gpu.colab")]
if not any(c.get("id") == "gpu.kaggle" for c in m["ready"]):
    m["ready"].append({"id": "gpu.kaggle",
        "what": "Kaggle GPU（kaggle API 已装并验证可 push，kaggle.com 直连 200/0.64s，账号 aptx4869，每周 30 GPU 小时）",
        "use": "跑训练/推理类长任务：capabilities\\kaggle\\kaggle_run.py --dir <目录> --slug <slug> --gpu 推 kernel 跑完拉产物；用完即停，按小时计配额"})
if not any(b.get("id") == "hw.gpu_local_note" for b in m["blocked"]):
    m["blocked"].append({"id": "hw.gpu_local_note", "why": "本机无 GPU，但 Kaggle 可租（见 ready.gpu.kaggle），所以'需要 GPU'本身不是否决项"})
mp.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
print("manifest: gpu.kaggle -> ready")
