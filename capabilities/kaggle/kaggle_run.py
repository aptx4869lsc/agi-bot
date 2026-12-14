"""Kaggle GPU 按量执行器：把一个脚本推成私有 kernel，跑完拉产物。
用法：
  python kaggle_run.py --dir <目录> --slug <slug> [--gpu] [--no-net] [--wait 1800] [--out <本地目录>]
目录里需有 main.py；可选 requirements.txt、data/ 等。跑完自动下载 output 到 --out。
"""
import argparse, json, os, pathlib, shutil, subprocess, sys, time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PYBIN = sys.executable
USER = os.environ.get("KAGGLE_USERNAME") or ""


def _resolve_user(default="aigcdreamer"):
    """以 CLI 实际认证到的账号为准（kaggle.json 里的 username 可能不是真实 slug 所属账号）。"""
    global USER
    if USER:
        return USER
    try:
        r = subprocess.run([PYBIN, "-m", "kaggle", "config", "view"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        for line in ((r.stdout or "") + (r.stderr or "")).splitlines():
            if "username:" in line.lower():
                USER = line.split(":", 1)[1].strip()
                break
    except Exception:
        pass
    if not USER:
        USER = default
    return USER

# 新版 kaggle CLI 要 KAGGLE_API_TOKEN；从 kaggle.json 自动喂进去，免手工设环境变量
def _bootstrap_token():
    home = pathlib.Path(os.path.expanduser("~")) / ".kaggle"
    kj = home / "kaggle.json"
    tok = os.environ.get("KAGGLE_API_TOKEN", "")
    if not tok and kj.exists():
        try:
            d = json.loads(kj.read_text(encoding="utf-8"))
            tok = d.get("key") or ""
            os.environ.setdefault("KAGGLE_USERNAME", d.get("username") or USER)
            os.environ.setdefault("KAGGLE_KEY", tok)
        except Exception:
            pass
    if tok:
        os.environ["KAGGLE_API_TOKEN"] = tok
        try:
            (home / "access_token").write_text(tok, encoding="utf-8")
        except Exception:
            pass


_bootstrap_token()
_resolve_user()


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def push(d: pathlib.Path, slug: str, gpu: bool, net: bool):
    _resolve_user()
    code = d / "main.py"
    if not code.exists():
        raise SystemExit(f"缺少 {code}")
    meta = {
        "id": f"{USER}/{slug}",
        "title": slug,
        "code_file": "main.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": bool(gpu),
        "enable_internet": bool(net),
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
    }
    (d / "kernel-metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    r = run([PYBIN, "-m", "kaggle", "kernels", "push", "-p", str(d)])
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0 or "error" in out.lower() and "successfully" not in out.lower():
        print(out[-1200:])
        raise SystemExit("push 失败")
    print("pushed:", meta["id"])


def wait(slug: str, limit: int, every: int = 25):
    _resolve_user()
    ref = f"{USER}/{slug}"
    t0 = time.time()
    last = ""
    while time.time() - t0 < limit:
        r = run([PYBIN, "-m", "kaggle", "kernels", "status", ref])
        s = ((r.stdout or "") + (r.stderr or "")).strip()
        s = s.split("\n")[-1].strip().replace("\ufffd", "").strip()
        if s != last:
            print(f"[{int(time.time()-t0)}s] status: {s}")
            last = s
        low = s.lower()
        if "complete" in low and "error" not in low:
            return True
        if "error" in low or "cancel" in low:
            return False
        time.sleep(every)
    print("超时未完成")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--gpu", action="store_true")
    ap.add_argument("--no-net", action="store_true")
    ap.add_argument("--wait", type=int, default=1800)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    d = pathlib.Path(a.dir).resolve()
    push(d, a.slug, a.gpu, not a.no_net)
    ok = wait(a.slug, a.wait)
    outdir = pathlib.Path(a.out or (d / "out")).resolve()
    if ok:
        outdir.mkdir(parents=True, exist_ok=True)
        r = run([PYBIN, "-m", "kaggle", "kernels", "output", f"{USER}/{a.slug}", "-p", str(outdir)])
        if r.returncode != 0:
            print(((r.stdout or "") + (r.stderr or ""))[-800:])
        else:
            print("产物已下载:", outdir)
    print("RESULT:", "ok" if ok else "fail")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
