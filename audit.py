"""Local seven-row gate audit, written line by line against RULES.txt §The gate.

Each row mirrors one row of the sealed scorer, with the same scope: dashboard
names and network addresses, board rows, rank order, watchlist coverage, farm
steps, screenshots, and a dossier rebuilt from disk rather than trusted.
"""
import hashlib
import json
import pathlib
import re
import shutil
import struct
import subprocess
import sys

NODE = r"C:\nvm4w\nodejs\node.exe"
REPO = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\entry")
MAXV = 10 ** 14
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")

URL_ATTR = re.compile(r"""(?:href|src|action|poster|data|cite|xlink:href)\s*=\s*["']?\s*https?://""", re.I)
URL_STYLE_BODY = re.compile(r"<style[^>]*>([\s\S]*?)</style>", re.I)
URL_JS_SPEC = re.compile(r"""(?:from|import|require\s*\(|import\s*\()\s*["']https?://""")


def build(repo, snapshot, out):
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "main.ts",
                        "--input", str(snapshot), "--output", str(out)],
                       cwd=str(repo), capture_output=True, timeout=300)
    return r.returncode, ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace")[-300:]


def img_size(p):
    b = p.read_bytes()
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", b[16:24])
        return "PNG", w, h
    if b[:2] == b"\xff\xd8":
        i = 2
        while i < len(b) - 9:
            if b[i] == 0xFF and b[i + 1] in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                return "JPEG", w, h
            i += 1
    return "?", 0, 0


def network_address(f):
    """True when this file names an http(s) address where the gate refuses one."""
    suf = f.suffix.lower()
    if suf == ".css":
        t = f.read_text(encoding="utf-8", errors="replace")
        return "http://" in t or "https://" in t
    if suf in (".html", ".htm", ".svg"):
        t = f.read_text(encoding="utf-8", errors="replace")
        if URL_ATTR.search(t):
            return True
        for body in URL_STYLE_BODY.findall(t):
            if "http://" in body or "https://" in body:
                return True
        return False
    if suf in (".js", ".mjs"):
        t = f.read_text(encoding="utf-8", errors="replace")
        return bool(URL_JS_SPEC.search(t))
    return False


def str_of(v):
    return v if isinstance(v, str) else ""


def audit(out, snapshot):
    rows = []
    out = pathlib.Path(out)
    snap = json.loads(pathlib.Path(snapshot).read_text(encoding="utf-8"))
    protos = [p.get("slug") for p in snap.get("protocols") or []]
    protos_set = set(protos)
    watch = list(snap.get("watchlist") or [])

    # ---- dashboard_files --------------------------------------------------
    d = out / "dashboard"
    files = [f for f in d.rglob("*") if f.is_file()] if d.is_dir() else []
    derr = []
    if len(files) > 400:
        derr.append("files %d" % len(files))
    if sum(f.stat().st_size for f in files) > 4 * 1024 * 1024:
        derr.append("bytes %d" % sum(f.stat().st_size for f in files))
    if not any(f.name == "index.html" for f in files):
        derr.append("no index.html")
    if not any(f.suffix.lower() == ".css" for f in files):
        derr.append("no css")
    if not any(f.suffix.lower() == ".js" for f in files):
        derr.append("no js")
    for f in files:
        if not NAME_RE.match(f.name):
            derr.append("name %s" % f.name)
            break
    for part in d.rglob("*") if d.is_dir() else []:
        if part.is_dir() and part.name.startswith("."):
            derr.append("dot dir %s" % part.name)
            break
    bad_url = next((f for f in files if network_address(f)), None)
    if bad_url is not None:
        derr.append("url %s" % bad_url.name)
    rows.append(("dashboard_files", "ok" if not derr else "fail",
                 "; ".join(derr[:2]) or "%d files" % len(files)))

    # ---- board_file -------------------------------------------------------
    bp = out / "board.json"
    berr = []
    if not bp.exists():
        berr.append("no board.json")
        rows.append(("board_file", "fail", "no board.json"))
        rows.append(("sorted_by_value", "fail", "no board"))
        rows.append(("coverage", "fail", "no board"))
        rows.append(("farm_steps", "fail", "no board"))
        rs = []
    else:
        if bp.stat().st_size > 8 * 1024 * 1024:
            berr.append("board %dB" % bp.stat().st_size)
        board = json.loads(bp.read_text(encoding="utf-8"))
        rs = board.get("rows") if isinstance(board, dict) else board
        if not isinstance(rs, list):
            berr.append("rows not array")
            rs = []
        if not 100 <= len(rs) <= 4000:
            berr.append("rows %d" % len(rs))
        slugs = [str_of(r.get("slug")) for r in rs if isinstance(r, dict)]
        invented = [s for s in slugs if s not in protos_set]
        if invented:
            berr.append("invented %s" % invented[0])
        for s in slugs:
            if not 1 <= len(s) <= 128 or any(c.isspace() for c in s):
                berr.append("slug %r" % s)
                break
        if len(set(slugs)) != len(slugs):
            berr.append("dup slug (prose: once each)")
        vals = []
        for r in rs:
            if not isinstance(r, dict):
                berr.append("row not object")
                break
            v = r.get("implied_value_usd")
            if not (isinstance(v, int) and not isinstance(v, bool) and 0 < v <= MAXV):
                berr.append("value %r" % (v,))
            vals.append(v if isinstance(v, int) else 0)
            if not str_of(r.get("name")).strip():
                berr.append("name empty")
            rank = r.get("rank")
            if not (isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1):
                berr.append("rank %r" % (rank,))
            if not isinstance(r.get("farm_steps"), list):
                berr.append("farm_steps not array")
            if len(berr) > 6:
                break
        if len(rs) >= 2 and len(set(vals)) == 1:
            berr.append("all values equal")
        rows.append(("board_file", "ok" if not berr else "fail", "; ".join(berr[:3]) or "%d rows" % len(rs)))

    # ---- sorted_by_value (rank is the claim; array order is free) ---------
    serr = []
    if rs:
        ranks = [r.get("rank") if isinstance(r, dict) else None for r in rs]
        if sorted([x for x in ranks if isinstance(x, int)]) != list(range(1, len(rs) + 1)) or \
                any(not isinstance(x, int) for x in ranks):
            serr.append("ranks not 1..%d" % len(rs))
        else:
            by_rank = sorted(rs, key=lambda r: r["rank"])
            vs = [r.get("implied_value_usd") for r in by_rank]
            if any(not isinstance(v, int) for v in vs):
                serr.append("value not whole")
            elif any(vs[i] > vs[i - 1] for i in range(1, len(vs))):
                serr.append("value rises at rank %d" % (by_rank[[i for i in range(1, len(vs)) if vs[i] > vs[i - 1]][0]]["rank"]))
    rows.append(("sorted_by_value", "ok" if not serr else "fail", "; ".join(serr) or "ranks 1..%d" % len(rs)))

    # ---- coverage ---------------------------------------------------------
    have = {str_of(r.get("slug")) for r in rs if isinstance(r, dict)}
    miss = [w for w in watch if w not in have]
    rows.append(("coverage", "ok" if not miss else "fail",
                 "watchlist %d missing %d" % (len(watch), len(miss))))

    # ---- farm_steps -------------------------------------------------------
    ferr = []
    for r in rs:
        fs = r.get("farm_steps") if isinstance(r, dict) else None
        if not isinstance(fs, list):
            ferr.append("not array")
            break
        if not 3 <= len(fs) <= 12:
            ferr.append("count %d" % len(fs))
            break
        for s in fs:
            if not isinstance(s, str) or not 20 <= len(s.strip()) <= 600:
                ferr.append("len %s" % (len(s.strip()) if isinstance(s, str) else "?"))
                break
        if ferr:
            break
    rows.append(("farm_steps", "ok" if not ferr else "fail", "; ".join(ferr) or "steps 3-12"))

    # ---- model_cap_3x (self-imposed, not a gate row) -----------------------
    # The model says an implied value is capped at 3x TVL; the gate does not
    # check it, so this row keeps us from shipping a number the prose forbids.
    capbad = []
    for r in rs:
        if not isinstance(r, dict):
            continue
        tv = r.get("tvl_usd")
        v = r.get("implied_value_usd")
        if isinstance(tv, (int, float)) and tv > 0 and isinstance(v, int) and not isinstance(v, bool):
            if v > 3 * tv + 2 or v < 0.1 * tv - 2:
                capbad.append("%s %.2fx" % (r.get("slug"), v / tv))
    rows.append(("model_cap_3x", "ok" if not capbad else "fail",
                 "; ".join(capbad[:3]) or "within 0.1x-3x TVL"))


    # ---- screenshots ------------------------------------------------------
    sdir = out / "screenshots"
    shots = [p for p in sdir.glob("*") if p.is_file() and not p.name.startswith(".")] if sdir.is_dir() else []
    serr = []
    if not 3 <= len(shots) <= 4:
        serr.append("count %d" % len(shots))
    for s in shots:
        if not NAME_RE.match(s.name):
            serr.append("name %s" % s.name)
            continue
        k, w, h = img_size(s)
        if k == "?":
            serr.append(s.name + " not png/jpeg")
        elif not (s.stat().st_size <= 512 * 1024 and max(w, h) <= 1440 and min(w, h) >= 800):
            serr.append("%s %dx%d %dB" % (s.name, w, h, s.stat().st_size))
    rows.append(("screenshots", "ok" if not serr else "fail", "; ".join(serr[:2]) or "%d shots" % len(shots)))

    # ---- dossier_matches (rebuild, never trust the file) -------------------
    sha, size = dossier_sha(out)
    dp = out / "dossier.json"
    if sha is None:
        rows.append(("dossier_matches", "fail", "rebuild err %s" % str(size)[:120]))
    else:
        done = dp.exists() and dp.stat().st_size <= 1536 * 1024
        same = dp.exists() and hashlib.sha256(dp.read_bytes()).hexdigest() == sha
        detail = ("%dB same" % size) if same else ("rebuild differs %dB" % size)
        rows.append(("dossier_matches", "ok" if (done and same) else "fail", detail))
    return {"ok": all(r[1] == "ok" for r in rows), "rows": rows}


def dossier_sha(out):
    """Hash the bytes the scorer's own buildDossier writes for this output dir."""
    vendor = (REPO / "vendor" / "makefun-board.ts").as_posix()
    outpos = pathlib.Path(out).as_posix()
    tmp = pathlib.Path(out) / ".dossier-rebuild.json"
    script = ("import {pathToFileURL} from 'node:url';\n"
              "import {writeFileSync} from 'node:fs';\n"
              "const m = await import(pathToFileURL('%s').href);\n"
              "const d = m.buildDossier('%s', {text_max_bytes: 65536});\n"
              "writeFileSync('%s', Buffer.from(d));\n") % (vendor, outpos, tmp.as_posix())
    r = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
                       capture_output=True, timeout=300, cwd=str(REPO))
    if r.returncode != 0 or not tmp.exists():
        return None, ((r.stderr or b"").decode("utf-8", "replace"))[-200:]
    b = tmp.read_bytes()
    tmp.unlink()
    return hashlib.sha256(b).hexdigest(), len(b)


def run(repo, snapshot, out=None, quiet=False):
    out = pathlib.Path(out or pathlib.Path(repo).parent / "audit_out")
    rc, txt = build(repo, snapshot, out)
    if rc != 0:
        return {"ok": False, "rows": [("build", "fail", txt)]}
    res = audit(out, snapshot)
    if not quiet:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    repo = sys.argv[1] if len(sys.argv) > 1 else str(REPO)
    snap = sys.argv[2] if len(sys.argv) > 2 else str(sorted(pathlib.Path(r"D:\makefun-bot").rglob("snapshot.json"))[-1])
    sys.exit(0 if run(repo, snap)["ok"] else 1)
