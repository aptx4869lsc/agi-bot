# -*- coding: utf-8 -*-
"""conform.py —— 把入口仓库改成平台能过闸的形状。

闸门（RULES.txt「The gate」）四行：game_files / references / screenshots / dossier_matches。
浏览器游戏的实际契约是「仓库根的 main.ts + vendor/makefun-game.ts 把 game/ 与 screenshots/
拷进 /output 并写 dossier.json」——少一样就是 valid=0 failed_tests。
仅对浏览器游戏 kit 生效：非游戏 kit 直接跳过，只补 LICENSE。
本模块做三件事：铺对 vendor 与 main.ts（逐字节取 kit starter 的原件）、保证 screenshots
是自家 game/ 的真实渲染、补齐 LICENSE。
"""
import json
import os
import pathlib
import shutil
import subprocess
import re
import time

ROOT = pathlib.Path(__file__).resolve().parent
CHROME = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]


def _cp(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _starter(kit_dir):
    for p in sorted(pathlib.Path(kit_dir).glob("**/starter/main.ts")):
        return p.parent
    return None


def _serve(repo):
    """file:// 下 ES module 会被 CORS 拦死，必须走 http；起一个临时静态服务器。"""
    import socket
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(repo / "game"), **k)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def _shot(idx, budget_ms, tmpdir, port=None, query="", size="1280,720"):
    exe = next((c for c in CHROME if pathlib.Path(c).exists()), None)
    if not exe:
        return None
    out = tmpdir / ("shot%d.png" % idx)
    url = ("http://127.0.0.1:%d/index.html%s" % (port, query)) if port else None
    if not url:
        return None
    udd = tmpdir / "prof"
    cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
           "--user-data-dir=%s" % udd,
           "--window-size=%s" % size, "--screenshot=%s" % out, url]
    try:
        subprocess.run(cmd, capture_output=True, timeout=120, creationflags=0x08000000)
    except Exception:
        return None
    return out if out.exists() and out.stat().st_size > 8000 else None


SHOTS_FALLBACK = [
    {"name": "1-start.jpg", "query": "?shot=start&seed=1"},
    {"name": "2-play.jpg", "query": "?shot=play&seed=1"},
    {"name": "3-end.jpg", "query": "?shot=end&seed=1"},
]


def _shot_specs(repo, kit_dir):
    """kit 的 shots.json 就定义了判官想看的三帧：?shot=start / play / end。
    不按 query 渲染只会得到三张同一画面（起点菜单），判官看的是 contact sheet，等于白交。"""
    for base in ([pathlib.Path(kit_dir) / "starter"] if kit_dir else []) + [pathlib.Path(repo)]:
        p = base / "shots.json"
        if not p.exists():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, list) and d:
                return [x for x in d if isinstance(x, dict) and x.get("query")]
        except Exception:
            pass
    return list(SHOTS_FALLBACK)


def _safe_name(name, i):
    base = re.sub(r"[^A-Za-z0-9._-]", "-", str(name or ("%d-shot" % i)))
    if not re.search(r"\.(jpg|jpeg|png)$", base, re.I):
        base += ".jpg"
    return base


def _usable(p):
    """截图必须不是白板：判白用像素极差，比文件大小可靠。"""
    try:
        from PIL import Image
        im = Image.open(p).convert("L")
        lo, hi = im.getextrema()
        return (hi - lo) > 12 and p.stat().st_size > 9000
    except Exception:
        return p.exists() and p.stat().st_size > 9000


def ensure_shots(repo, force=False, n=3, kit_dir=None):
    """按 shots.json 的 query 逐帧真渲染，带重试与白板检查，并保证三帧不同。"""
    shots = pathlib.Path(repo) / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    if not force and len([p for p in shots.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")]) >= n:
        return 0, 0
    for p in shots.glob("*"):
        if p.suffix.lower() in (".png", ".jpg", ".jpeg"):
            p.unlink()
    specs = _shot_specs(repo, kit_dir)[:n]
    tmp = pathlib.Path(repo) / ".shots_tmp"
    tmp.mkdir(exist_ok=True)
    srv, port = _serve(pathlib.Path(repo))
    made, hashes = 0, []
    for i, spec in enumerate(specs, start=1):
        dst = shots / _safe_name(spec.get("name"), i)
        for attempt, budget in enumerate((1800, 3000, 5000), start=1):
            o = _shot(i * 10 + attempt, budget, tmp, port=port, query=spec.get("query") or "")
            if not o or not _usable(o):
                time.sleep(0.6)
                continue
            try:
                from PIL import Image
                im = Image.open(o).convert("RGB")
                im.thumbnail((1280, 1280))
                q = 84
                while q >= 40:
                    im.save(dst, "JPEG", quality=q, optimize=True)
                    if dst.stat().st_size <= 256 * 1024:
                        break
                    q -= 8
            except Exception:
                _cp(o, dst)
            import hashlib
            hashes.append(hashlib.md5(dst.read_bytes()).hexdigest())
            made += 1
            break
    try:
        srv.shutdown()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)
    return made, len(set(hashes))


GAME_MAX_FILES = 993
GAME_MAX_BYTES = 48 * 1024 * 1024
INDEX_MAX_BYTES = 1024 * 1024


def lint_game(repo):
    """本地复刻闸门前三行（game_files / references / screenshots），提交前先自查。
    平台那四行只有跑完构建才判；这里把能静态判的部分提前拦下来，省一次废提交的 token。"""
    repo = pathlib.Path(repo)
    game = repo / "game"
    errs, warns = [], []
    if not game.is_dir():
        return {"game_files": "fail", "references": "skip", "screenshots": "skip",
                "errs": ["game/ missing"], "warns": []}
    files = [p for p in game.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    if len(files) > GAME_MAX_FILES:
        errs.append("game_files: %d files > %d" % (len(files), GAME_MAX_FILES))
    if total > GAME_MAX_BYTES:
        errs.append("game_files: %.1fMB > 48MB" % (total / 1048576))
    idx = game / "index.html"
    if not idx.exists():
        errs.append("game_files: index.html missing")
    elif idx.stat().st_size > INDEX_MAX_BYTES:
        errs.append("game_files: index.html %.0fKB > 1MB" % (idx.stat().st_size / 1024))
    bad = []
    for p in files:
        if p.suffix.lower() not in (".html", ".js", ".mjs", ".css", ".ts", ".json"):
            continue
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in re.finditer(r"""["'`(]\s*(https?:|//)[^"'`)\s]{2,}""", t):
            frag = t[m.start():m.start() + 80].strip()
            bad.append("%s: %s" % (p.relative_to(repo), frag[:60]))
        for m in re.finditer(r"""["'`](\.\./)+""", t):
            bad.append("%s: parent-relative reference" % p.relative_to(repo))
    refs = "fail" if bad else "pass"
    for b in bad[:6]:
        errs.append("references: " + b)
    shots = repo / "screenshots"
    imgs = [p for p in shots.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")] if shots.is_dir() else []
    shot_bad = []
    if not (3 <= len(imgs) <= 4):
        shot_bad.append("count=%d (need 3-4)" % len(imgs))
    for p in imgs:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", p.name):
            shot_bad.append("name " + p.name)
        if p.stat().st_size > 256 * 1024:
            shot_bad.append("%s %.0fKB>256KB" % (p.name, p.stat().st_size / 1024))
        try:
            from PIL import Image
            w, h = Image.open(p).size
            if max(w, h) > 1280:
                shot_bad.append("%s %dx%d long>1280" % (p.name, w, h))
            if min(w, h) < 480:
                shot_bad.append("%s %dx%d short<480" % (p.name, w, h))
        except Exception:
            pass
    shot_row = "fail" if shot_bad else "pass"
    errs.extend(["screenshots: " + x for x in shot_bad[:6]])
    return {"game_files": "fail" if [e for e in errs if e.startswith("game_files")] else "pass",
            "references": refs, "screenshots": shot_row,
            "errs": errs, "warns": warns, "files": len(files), "mb": round(total / 1048576, 2)}


def is_game_kit(kit_dir):
    """只有浏览器游戏 kit 才有 starter/game 这一套；别的赛题硬套 game/ 会被 gate lint 判死。"""
    kd = pathlib.Path(kit_dir)
    return any(p.is_dir() for p in (kd / "starter" / "game", kd / "game")) or \
        any(p.is_dir() for p in kd.glob("**/starter/game"))


def conform(repo, kit_dir, log=None):
    repo = pathlib.Path(repo)
    # 非游戏 kit：不做 starter 覆盖、不抓三态截图、不跑 game lint，只补 LICENSE
    if not is_game_kit(kit_dir):
        lic = repo / "LICENSE"
        if not lic.exists() or "MIT License" not in lic.read_text(encoding="utf-8", errors="replace"):
            lic.parent.mkdir(parents=True, exist_ok=True)
            lic.write_text("MIT License\n\nCopyright (c) 2026 make.fun entry authors\n", encoding="utf-8")
        return {"skipped": "non-game-kit", "lint": {}, "license": True}
    res = {"vendor": False, "main": False, "shots": 0, "distinct": 0, "license": False}
    st = _starter(kit_dir)
    if st:
        vend = st / "vendor" / "makefun-game.ts"
        if vend.exists():
            _cp(vend, repo / "vendor" / "makefun-game.ts")
            res["vendor"] = (repo / "vendor" / "makefun-game.ts").stat().st_size
        main = st / "main.ts"
        if main.exists():
            _cp(main, repo / "main.ts")
            res["main"] = (repo / "main.ts").stat().st_size
    _sh = ensure_shots(repo, force=True, kit_dir=kit_dir)
    res["shots"], res["distinct"] = (_sh if isinstance(_sh, tuple) else (_sh, 0))
    try:
        res["lint"] = lint_game(repo)
    except Exception as _le:
        res["lint"] = {"errs": ["lint crashed: %s" % str(_le)[:120]]}
    lic = repo / "LICENSE"
    if not lic.exists() or "MIT License" not in lic.read_text(encoding="utf-8", errors="replace"):
        lic.write_text("MIT License\n\nCopyright (c) 2026 make.fun entry authors\n\n"
                       "Permission is hereby granted, free of charge, to any person obtaining a copy "
                       "of this software and associated documentation files (the \"Software\"), to deal "
                       "in the Software without restriction, including without limitation the rights "
                       "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies "
                       "of the Software, and to permit persons to whom the Software is furnished to do so, "
                       "subject to the following conditions:\n\nThe above copyright notice and this "
                       "permission notice shall be included in all copies or substantial portions of the "
                       "Software.\n\nTHE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND.\n",
                       encoding="utf-8")
        res["license"] = True
    if log:
        try: log(res)
        except Exception: pass
    return res
