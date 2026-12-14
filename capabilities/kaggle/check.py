import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kaggle_run as K

ref = sys.argv[1] if len(sys.argv) > 1 else "aptx4869/mf-smoke-gpu"
r = K.run([K.PYBIN, "-m", "kaggle", "kernels", "status", ref])
print("STATUS:", ((r.stdout or "") + (r.stderr or "")).strip().split("\n")[-1])
if "--out" in sys.argv:
    d = pathlib.Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
    d.mkdir(parents=True, exist_ok=True)
    r = K.run([K.PYBIN, "-m", "kaggle", "kernels", "output", ref, "-p", str(d)])
    print("OUT:", ((r.stdout or "") + (r.stderr or "")).strip()[-400:])
    for f in d.iterdir():
        print("FILE:", f.name, f.stat().st_size)
