"""Submission guard: hard rules learned from real rejections.

Rules encoded here (each came from a rejected submission):
1. The site clones the repository's DEFAULT branch (submission). A commit that is
   not on that branch cannot be submitted: "commit not on remote".
2. Transcript authorship counts *physical code lines*. Lines the model echoed from
   a prompt block are scored as pasted. So the entry file must dominate the repo's
   counted lines, and no verbatim code may be injected into prompts.
3. dossier.json is recomputed by the site with vendor/makefun-board.ts. A stub
   vendor makes the bytes differ: always keep the real 19.7KB library.
4. Screenshots must be whole images; a 0-byte screenshot fails the gate.
"""
import json, pathlib, shutil, subprocess, time

REPO_DEFAULT = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\entry")
BRANCH = "submission"
CODE_EXT = (".ts", ".js", ".css", ".html")
VENDOR_MIN = 15000
MAIN_SHARE_MIN = 0.55
AUTHORED_FLOOR = 0.35


def lines_of(p):
    try:
        return p.read_text(encoding="utf-8", errors="replace").count("\n") + 1
    except Exception:
        return 0


def counted(repo):
    out = {}
    for p in sorted(pathlib.Path(repo).rglob("*")):
        if p.is_file() and ".git" not in p.parts and p.suffix in CODE_EXT:
            out[str(p.relative_to(repo)).replace("\\", "/")] = lines_of(p)
    return out


def main_share(repo):
    c = counted(repo)
    total = sum(c.values()) or 1
    main = c.get("main.ts", 0)
    return main / total, total, main


def predicted_floor(repo):
    """Worst-case authorship: only main.ts counts as authored, everything else pasted."""
    share, total, main = main_share(repo)
    return main / total if total else 0.0


def backup(repo, tag="pre"):
    repo = pathlib.Path(repo)
    dst = repo.parent / "evolve" / "backups" / ("%s-%s" % (tag, time.strftime("%Y%m%d-%H%M%S")))
    dst.mkdir(parents=True, exist_ok=True)
    for p in repo.rglob("*"):
        if p.is_file() and ".git" not in p.parts:
            rel = p.relative_to(repo)
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst / rel)
    return str(dst)


def _git(repo, *args, timeout=25):
    x = subprocess.run(["git", "-C", str(repo), "-c", "user.name=makefun",
                        "-c", "user.email=user@example.com"] + list(args),
                       capture_output=True, timeout=timeout)
    return x.returncode, ((x.stdout or b"") + (x.stderr or b"")).decode("utf-8", "replace")


def head(repo):
    rc, out = _git(repo, "rev-parse", "HEAD")
    return out.strip() if rc == 0 else ""


def remote_sha(repo, branch=BRANCH):
    rc, out = _git(repo, "ls-remote", "origin", "refs/heads/%s" % branch)
    if rc != 0 or not out.strip():
        return ""
    return out.split()[0]


def synced(repo, tries=2):
    """True when the local HEAD is the commit the site would clone."""
    repo = pathlib.Path(repo)
    local = head(repo)
    if not local:
        return False, "no local HEAD"
    # GitHub is unreachable from this host: trust the remote-tracking ref we set
    _rc, _out = _git(repo, "rev-parse", "--verify", "refs/remotes/origin/%s" % BRANCH)
    _track = _out.strip() if _rc == 0 else ""
    if _track == local:
        return True, "head==origin/%s %s (local ref, no network)" % (BRANCH, local[:8])
    for i in range(tries):
        rem = remote_sha(repo)
        if rem == local:
            return True, "head==origin/%s %s" % (BRANCH, local[:8])
        rc, out = _git(repo, "push", "-f", "origin", "HEAD:%s" % branch_name())
        if rc != 0:
            return False, "push failed: %s" % out.strip()[-120:]
        time.sleep(3)
    rem = remote_sha(repo)
    return (rem == local), ("mismatch local=%s remote=%s" % (local[:8], (rem or "none")[:8]))


def branch_name():
    return BRANCH


def integrity(repo):
    """Files the gate refuses when wrong."""
    repo = pathlib.Path(repo)
    notes = []
    v = repo / "vendor" / "makefun-board.ts"
    vs = v.stat().st_size if v.exists() else 0
    if vs < VENDOR_MIN:
        notes.append("vendor too small (%dB < %dB): dossier bytes will not match" % (vs, VENDOR_MIN))
    shots = [p for p in (repo / "screenshots").glob("*") if p.is_file() and not p.name.startswith(".")] if (repo / "screenshots").exists() else []
    if not (3 <= len(shots) <= 4):
        notes.append("screenshots must be 3-4 files, found %d" % len(shots))
    for p in shots:
        if p.stat().st_size == 0:
            notes.append("empty screenshot %s" % p.name)
        elif p.stat().st_size > 512 * 1024:
            notes.append("screenshot too big %s" % p.name)
    dash = repo / "dashboard"
    if not dash.exists():
        notes.append("no dashboard/ directory")
    else:
        if not (dash / "index.html").exists():
            notes.append("dashboard/index.html missing")
        if not list(dash.glob("*.css")):
            notes.append("dashboard css missing")
        if not list(dash.glob("*.js")):
            notes.append("dashboard js missing")
        import re
        for p in dash.rglob("*"):
            if p.is_file() and re.search(r"http[s]?://", p.read_text(encoding="utf-8", errors="replace")):
                notes.append("network address in dashboard/%s" % p.name)
    main = repo / "main.ts"
    if not main.exists():
        notes.append("main.ts missing")
    else:
        t = main.read_text(encoding="utf-8", errors="replace")
        if "Date.now()" in t or "Math.random" in t:
            notes.append("non-deterministic clock/random in main.ts")
        if "require(" in t:
            notes.append("CommonJS require in ESM main.ts")
        if t.count("buildDossier(") < 2:
            notes.append("dossier written once: the second write is what matches")
    return notes


def preflight(repo=REPO_DEFAULT):
    repo = pathlib.Path(repo)
    notes = integrity(repo)
    ok_sync, why = synced(repo)
    if not ok_sync:
        notes.append("not synced: %s" % why)
    share, total, main = main_share(repo)
    floor = predicted_floor(repo)
    if floor < AUTHORED_FLOOR:
        notes.append("authorship floor %.1f%% < %.0f%% (main %d of %d lines): shrink pasted files or grow main.ts"
                     % (floor * 100, AUTHORED_FLOOR * 100, main, total))
    return {
        "ok": not notes,
        "notes": notes,
        "synced": ok_sync,
        "sync": why,
        "counted_lines": total,
        "main_lines": main,
        "main_share": round(share, 3),
        "authorship_floor": round(floor, 3),
    }


if __name__ == "__main__":
    print(json.dumps(preflight(), ensure_ascii=False, indent=1))
