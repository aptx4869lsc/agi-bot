import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import kaggle_run as K
print("USER =", K.USER)
ref = f"{K.USER}/mf-smoke-gpu"
r = K.run([K.PYBIN, "-m", "kaggle", "kernels", "status", ref])
print("STATUS:", ((r.stdout or "") + (r.stderr or "")).strip().split("\n")[-1][:300])
d = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "out_smoke").resolve()
d.mkdir(parents=True, exist_ok=True)
r = K.run([K.PYBIN, "-m", "kaggle", "kernels", "output", ref, "-p", str(d)])
print("OUT:", ((r.stdout or "") + (r.stderr or "")).strip()[-300:])
for f in d.rglob("*"):
    if f.is_file():
        print("FILE:", f.name, f.stat().st_size)
        if f.suffix in (".txt", ".log"):
            print("  >>", f.read_text(encoding="utf-8", errors="replace")[:400].replace("\n", " | "))
