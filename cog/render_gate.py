"""Regenerate entry screenshots from the game itself and refuse blank/duplicate frames."""
import hashlib
import os
import subprocess
import sys
import time

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PY = r"C:\Progra~1\Python312\python.exe"
SHOTS = (("1-cover", "start"), ("2-play", "play"), ("3-shop", "shop"), ("4-end", "end"))
MIN_BYTES = 12000
PS1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jpg.ps1")
PS1_BODY = "\n".join([
    "param($src,$dst)",
    "Add-Type -AssemblyName System.Drawing",
    "$img=[System.Drawing.Image]::FromFile($src)",
    "$img.Save($dst,[System.Drawing.Imaging.ImageFormat]::Jpeg)",
    "$img.Dispose()",
    "",
])


def to_jpg(png, jpg):
    try:
        from PIL import Image
        Image.open(png).convert("RGB").save(jpg, "JPEG", quality=82, optimize=True)
        if os.path.exists(jpg) and os.path.getsize(jpg) > 0:
            return True
    except Exception:
        pass
    if not os.path.exists(PS1):
        with open(PS1, "w", encoding="utf-8") as fh:
            fh.write(PS1_BODY)
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1, png, jpg],
                   capture_output=True, timeout=120)
    return os.path.exists(jpg) and os.path.getsize(jpg) > 0


def _serve(game, port):
    return subprocess.Popen([PY, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                            cwd=game, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def shoot(repo, game_sub="game", port=8092):
    game = os.path.join(repo, game_sub)
    shots = os.path.join(repo, "screenshots")
    if not os.path.isdir(game):
        return False, "no %s/" % game_sub
    os.makedirs(shots, exist_ok=True)
    for f in os.listdir(shots):
        os.remove(os.path.join(shots, f))
    srv = _serve(game, port)
    time.sleep(2)
    rows = []
    errs = []
    try:
        for name, kind in SHOTS:
            png = os.path.join(shots, name + ".png")
            subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                            "--enable-logging=stderr", "--force-device-scale-factor=1",
                            "--screenshot=" + png, "--window-size=1280,720",
                            "--virtual-time-budget=6000",
                            "http://127.0.0.1:%d/index.html?shot=%s" % (port, kind)],
                           capture_output=True, text=True, timeout=90)
            if not os.path.exists(png):
                errs.append("no png " + name)
                continue
            jpg = os.path.join(shots, name + ".jpg")
            ok = to_jpg(png, jpg)
            os.remove(png)
            if not ok:
                errs.append("no jpg " + name)
                continue
            rows.append((name, os.path.getsize(jpg), hashlib.sha1(open(jpg, "rb").read()).hexdigest()[:8]))
    finally:
        srv.terminate()
    if len(rows) < 3:
        return False, "shots %d %s" % (len(rows), "|".join(errs[:2]))
    if min(r[1] for r in rows) < MIN_BYTES:
        return False, "blank frame %s" % str(rows)
    if len(set(r[2] for r in rows)) < len(rows):
        return False, "duplicate frames %s" % str(rows)
    return True, "|".join("%s:%d" % (r[0], r[1]) for r in rows)


if __name__ == "__main__":
    ok, note = shoot(sys.argv[1])
    print("RENDER_GATE", ok, note)
    sys.exit(0 if ok else 1)
