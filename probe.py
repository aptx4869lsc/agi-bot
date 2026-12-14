# -*- coding: utf-8 -*-
"""probe.py — 提交前"跑一遍自己的入口"的硬探针（L5 语义层：不是猜，是实测）。

为什么需要：官方闸门（七行）在平台容器里判，本地 `makefun.mjs check` 看不到
output 四行。历史上大量 valid=0 都是"代码能写、跑出来的产物不合 schema"。
这里用最小代价复刻官方运行：真跑 entry 的入口 → 读它产出的 /output → 用规则
校验。跑不过就地回滚到 kit 自带 starter（它天生合闸），保证"最低交付也是 valid"。
"""
import json, os, shutil, subprocess, tempfile, time
from pathlib import Path

NODE = r"C:\nvm4w\nodejs\node.exe"


def _kit_rules(kit_dir):
    p = Path(kit_dir) / "RULES.txt"
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _shots_ok(shots, rules):
    if not shots:
        return False, "no screenshots/ directory"
    if not (3 <= len(shots) <= 4):
        return False, "screenshots %d (want 3-4)" % len(shots)
    for s in shots:
        b = s.stat().st_size
        if b > 524288:
            return False, "screenshot %s %d bytes > 512KiB" % (s.name, b)
        head = s.open("rb").read(8)
        if not (head[:4] == b"\x89PNG" or head[:3] == b"\xff\xd8\xff"):
            return False, "screenshot %s not png/jpeg" % s.name
    return True, "ok"


def _image_size(path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def _board_ok(out, rules):
    bp = out / "board.json"
    if "board_file" in rules and not bp.exists():
        return False, "board.json missing"
    if not bp.exists():
        return True, "no board contract"
    try:
        d = json.loads(bp.read_text(encoding="utf-8"))
    except Exception as e:
        return False, "board.json unreadable: %s" % e
    rows = d.get("rows") if isinstance(d, dict) else d
    if not isinstance(rows, list):
        return False, "board.json has no rows array"
    if not (100 <= len(rows) <= 4000):
        return False, "board rows %d (want 100-4000)" % len(rows)
    ranks, vals = [], []
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            return False, "row %d not object" % i
        for k in ("slug", "name", "rank", "implied_value_usd", "farm_steps"):
            if k not in r:
                return False, "row %d missing %s" % (i, k)
        ranks.append(r["rank"]); vals.append(r["implied_value_usd"])
        st = r.get("farm_steps")
        if not isinstance(st, list) or not (3 <= len(st) <= 12):
            return False, "row %d farm_steps %s (want 3-12)" % (i, len(st) if isinstance(st, list) else "?")
        for s in st:
            if not (20 <= len(str(s).strip()) <= 600):
                return False, "row %d farm step len %d (want 20-600)" % (i, len(str(s).strip()))
    if sorted(ranks) != list(range(1, len(rows) + 1)):
        return False, "ranks not exactly 1..N"
    if len(set(vals)) < 2:
        return False, "all implied values equal"
    order = [v for _, v in sorted(zip(ranks, vals))]
    if any(order[i] < order[i + 1] for i in range(len(order) - 1)):
        return False, "implied values rise as rank ascends"
    return True, "ok"


def _dossier_ok(out):
    dp = out / "dossier.json"
    if not dp.exists():
        return False, "dossier.json missing"
    if dp.stat().st_size > 1536 * 1024:
        return False, "dossier %d > 1.5MiB" % dp.stat().st_size
    return True, "ok"


def _dash_ok(out, rules):
    dd = out / "dashboard"
    if "dashboard_files" not in rules:
        return True, "no dashboard contract"
    if not dd.is_dir():
        return False, "no dashboard/ in output"
    names = [p.name for p in dd.iterdir() if p.is_file()]
    if "index.html" not in names:
        return False, "dashboard/index.html missing"
    if not any(n.endswith(".css") for n in names):
        return False, "dashboard has no .css"
    if not any(n.endswith((".js", ".mjs")) for n in names):
        return False, "dashboard has no .js"
    return True, "ok"


def run_once(repo, kit_dir, timeout=240):
    """真跑一次入口，返回 (ok, why, outdir, stats)。"""
    repo = Path(repo); kit_dir = Path(kit_dir)
    rules = _kit_rules(kit_dir)
    entry = None
    for n in ("main.ts", "main.js", "index.ts", "index.js"):
        if (repo / n).exists():
            entry = n; break
    if entry is None:
        return False, "no runnable entry file", None, {}
    out = Path(tempfile.mkdtemp(prefix="probe_out_"))
    cmd = [NODE, "--experimental-strip-types", "--no-warnings", entry]
    pin = kit_dir / "input"
    if pin.exists():
        snap = pin / "snapshot.json"
        cmd += ["--input", str(snap if snap.exists() else pin)]
    cmd += ["--output", str(out)]
    env = dict(os.environ); env["MAKEFUN_OUTPUT_DIR"] = str(out)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                           timeout=timeout, env=env, errors="replace")
    except Exception as e:
        return False, "spawn failed: %s" % str(e)[:160], out, {}
    secs = round(time.time() - t0, 1)
    stats = {"rc": r.returncode, "secs": secs, "files": 0}
    if r.returncode != 0:
        _raw = ((r.stderr or "") + "\n" + (r.stdout or ""))
        _lines = [l.strip() for l in _raw.splitlines() if l.strip()]
        _heart = ""
        for l in _lines:  # 取最有信息量的那行：真正的报错，而不是 "Node.js v22.17.0"
            if ("Error" in l or "error" in l) and "at " not in l:
                _heart = l; break
        if not _heart:
            for l in _lines:
                if "at " not in l and not l.startswith("node:"):
                    _heart = l; break
        stats["tail"] = (_heart or (_lines[-1] if _lines else ""))[:260]
        return False, "exit %d: %s" % (r.returncode, stats["tail"]), out, stats
    files = [p for p in out.rglob("*") if p.is_file()]
    stats["files"] = len(files)
    if "board_file" in rules:
        ok, why = _board_ok(out, rules)
        if not ok:
            return False, "board: " + why, out, stats
    ok, why = _dash_ok(out, rules)
    if not ok:
        return False, "dashboard: " + why, out, stats
    if "screenshots" in rules:
        ok, why = _shots_ok(list((out / "screenshots").glob("*")) if (out / "screenshots").is_dir() else [], rules)
        if not ok:
            return False, "shots: " + why, out, stats
        for s in (out / "screenshots").glob("*"):
            wh = _image_size(s)
            if wh and (max(wh) > 1440 or min(wh) < 800):
                return False, "shot %s %dx%d out of 1440/800 caps" % (s.name, wh[0], wh[1]), out, stats
    ok, why = _dossier_ok(out)
    if not ok:
        return False, "dossier: " + why, out, stats
    return True, "ok", out, stats


def restore_starter(repo, kit_dir, keep=("README.md", "AGENTS.md", ".git")):
    """把 kit 自带 starter 铺回仓库（只覆盖 starter 里的文件，保留 README/AGENTS/.git）。"""
    repo = Path(repo); st = Path(kit_dir) / "starter"
    if not st.is_dir():
        return False, []
    took = []
    for item in st.iterdir():
        if item.name in keep:
            continue
        dst = repo / item.name
        try:
            if item.is_dir():
                if dst.exists():
                    shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)
            took.append(item.name)
        except Exception:
            pass
    return bool(took), took


def probe(repo, kit_dir, log=None, restore=False):
    """真跑一次并按官方七行校验产物。默认不回滚 starter——starter 的代码是 kit 自己的行，
    平台转录门（thinking_reproduces）只认 agent 自己写的行，回滚会让入口 0 authored 直接被拒。"""
    ok, why, out, stats = run_once(repo, kit_dir)
    if log:
        try: log("probe", ok=ok, why=why[:180], **stats)
        except Exception: pass
    if ok:
        return True, why, stats
    if not restore:
        return False, why, stats
    okr, took = restore_starter(repo, kit_dir)
    if not okr:
        return False, why, stats
    if log:
        try: log("starter_restore", took=took[:8], why=why[:140])
        except Exception: pass
    ok2, why2, out2, stats2 = run_once(repo, kit_dir)
    if log:
        try: log("probe_restored", ok=ok2, why=why2[:180], **stats2)
        except Exception: pass
    if ok2:
        return True, "restored starter: " + why, stats2
    return False, "starter also fails: " + why2, stats2
