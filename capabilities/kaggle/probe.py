import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kaggle_run as K
for cmd in (["kernels", "list", "--mine"], ["config", "view"]):
    r = K.run([K.PYBIN, "-m", "kaggle"] + cmd)
    print("---", " ".join(cmd), "---")
    print(((r.stdout or "") + (r.stderr or ""))[:1200])
