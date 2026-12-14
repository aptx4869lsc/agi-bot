# -*- coding: utf-8 -*-
"""surgeon.py — the agent editing itself, with a gate it cannot talk its way past.

A change is proposed (by the model, or seeded by a human), written to the live
file only after it compiles, keeps the safety invariants, and still answers a
dry tick. Every adoption is versioned and reversible, and a tick that dies
right after a patch rolls the patch back on its own.
"""
import json
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
COG = ROOT / "cog"
VER = COG / "versions"
PY = r"C:\Progra~1\Python312\python.exe"

EDITABLE = ["cog/cog.py", "plan_next.py", "s_scan3.py"]
INVARIANTS = ["FORBIDDEN", "max_tokens_per_day", "cog_journal", "ACTIONS"]
MAX_DIFF_LINES = 60


def jread(p, d=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return d


def jwrite(p, o):
    p = pathlib.Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(o, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def genome():
    g = jread(STATE / "genome.json", None)
    return g if isinstance(g, dict) else {"versions": [], "current": None}


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def invariants_ok(text):
    miss = [k for k in INVARIANTS if k not in text]
    if miss:
        return False, "invariant missing: " + ", ".join(miss)
    return True, "ok"


def compile_ok(path):
    r = subprocess.run([PY, "-c", "import py_compile,sys;py_compile.compile(sys.argv[1],doraise=True)", str(path)],
                       capture_output=True, timeout=120)
    return r.returncode == 0, ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace")[-300:]


def dry_ok():
    r = subprocess.run([PY, "-u", str(COG / "cog.py"), "--dry"], capture_output=True, timeout=420)
    out = (r.stdout or b"").decode("utf-8", "replace")
    if "Traceback" in out or r.returncode != 0:
        return False, out[-300:]
    try:
        d = json.loads(out[out.index("{"):])
    except Exception:
        return False, out[-200:]
    return ("chosen" in d), "dry chose %s err=%s" % (d.get("chosen"), d.get("error"))


def apply_text(rel, new_text, reason="", seeded=False):
    path = ROOT / rel
    old = path.read_text(encoding="utf-8")
    ok, why = invariants_ok(new_text)
    if not ok:
        return {"adopted": False, "stage": "invariants", "why": why}
    VER.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = VER / ("%s_%s.py" % (rel.replace("/", "_").replace(".py", ""), stamp))
    bak.write_text(old, encoding="utf-8")
    path.write_text(new_text, encoding="utf-8")
    ok, why = compile_ok(path)
    if not ok:
        path.write_text(old, encoding="utf-8")
        return {"adopted": False, "stage": "compile", "why": why}
    ok, why = dry_ok()
    if not ok:
        path.write_text(old, encoding="utf-8")
        return {"adopted": False, "stage": "dry", "why": why}
    g = genome()
    g["versions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "file": rel, "reason": reason,
                          "backup": str(bak), "seeded": seeded})
    g["current"] = str(bak)
    jwrite(STATE / "genome.json", g)
    return {"adopted": True, "file": rel, "backup": str(bak), "dry": why}


def rollback(reason=""):
    g = genome()
    cur = g.get("current")
    if not cur or not pathlib.Path(cur).exists():
        return {"rolled_back": False, "why": "no backup recorded"}
    rel = [v["file"] for v in g["versions"] if v.get("backup") == cur]
    if not rel:
        return {"rolled_back": False, "why": "backup has no file record"}
    (ROOT / rel[-1]).write_text(pathlib.Path(cur).read_text(encoding="utf-8"), encoding="utf-8")
    g["current"] = None
    g["versions"].append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "file": rel[-1],
                          "reason": "rollback: " + reason, "backup": None, "seeded": False})
    jwrite(STATE / "genome.json", g)
    return {"rolled_back": True, "file": rel[-1], "why": reason}


def propose():
    """Ask the model for one surgical patch, tied to a weakness it can name."""
    try:
        import config
        import teleai
        cfg = config.load()
        llm = teleai.TeleAI(cfg["teleai"])
    except Exception as e:
        return {"error": "llm: " + str(e)[:100]}
    hist = []
    j = STATE / "cog_journal.jsonl"
    if j.exists():
        for line in j.read_text(encoding="utf-8", errors="replace").splitlines()[-4:]:
            try:
                e = json.loads(line)
                hist.append({"chosen": e.get("chosen"), "delta": e.get("delta"), "error": e.get("error")})
            except Exception:
                pass
    src = read("cog/cog.py")
    msgs = [{"role": "system", "content":
             "You maintain the agent's own source. Propose ONE minimal patch that fixes a weakness visible in its "
             "recent behaviour. JSON only: {\"file\": one of %s, \"why\": one line tied to the evidence, "
             "\"old\": an exact substring of that file, \"new\": its replacement}. Keep the patch under 40 lines, "
             "never remove the safety invariants, never let the agent spend money." % (EDITABLE,)},
            {"role": "user", "content": "recent behaviour:\n%s\n\ncog/cog.py:\n%s" % (
                json.dumps(hist, ensure_ascii=False)[:2000], src[:12000])}]
    try:
        out = llm.json(msgs, max_tokens=900, temperature=0.2, tag="surgeon")
    except Exception as e:
        return {"error": "model: " + str(e)[:140]}
    return out if isinstance(out, dict) else {"error": "not an object"}


def apply_proposal(p):
    f = p.get("file")
    if f not in EDITABLE:
        return {"adopted": False, "stage": "scope", "why": "file not editable: %s" % f}
    src = read(f)
    old, new = p.get("old") or "", p.get("new") or ""
    if not old or src.count(old) != 1:
        return {"adopted": False, "stage": "match", "why": "old string found %d times" % src.count(old)}
    if abs(len(new.splitlines()) - len(old.splitlines())) > MAX_DIFF_LINES:
        return {"adopted": False, "stage": "size", "why": "patch too large"}
    return apply_text(f, src.replace(old, new, 1), reason=(p.get("why") or "")[:160])


SEED_OLD = '''def act(name, world):
    if any(w in (name or "").lower() for w in FORBIDDEN):
        return "refused: money-spending action"'''
SEED_NEW = '''def act(name, world):
    if any(w in (name or "").lower() for w in FORBIDDEN):
        return "refused: money-spending action"
    _c = jread(STATE / "act_cache.json", {}) or {}
    if _c.get("sig") == (name or "") + "|" + sha_state(world) and _c.get("result"):
        return "unchanged since last tick: " + str(_c["result"])[:80]'''


def seed():
    """A patch the human picked, run through the same gate as a model's."""
    src = read("cog/cog.py")
    if "act_cache" in src:
        return {"adopted": False, "stage": "already", "why": "cache guard present"}
    new = src.replace(SEED_OLD, SEED_NEW, 1)
    new = new.replace('''        result = act(chosen, before)''',
                      '''        result = act(chosen, before)
        jwrite(STATE / "act_cache.json", {"sig": chosen + "|" + sha_state(before),
                                          "result": result, "at": now()})''', 1)
    return apply_text("cog/cog.py", new, reason="skip repeating an action whose world state is identical", seeded=True)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        g = genome()
        print(json.dumps({"editable": EDITABLE, "invariants": INVARIANTS,
                          "versions": len(g["versions"]),
                          "last": (g["versions"][-1] if g["versions"] else None)}, ensure_ascii=False, indent=1))
    elif cmd == "seed":
        print(json.dumps(seed(), ensure_ascii=False, indent=1))
    elif cmd == "propose":
        p = propose()
        print(json.dumps(p, ensure_ascii=False, indent=1)[:900])
    elif cmd == "adopt":
        print(json.dumps(apply_proposal(jread(STATE / "proposal.json", {})), ensure_ascii=False, indent=1))
    elif cmd == "rollback":
        print(json.dumps(rollback("manual"), ensure_ascii=False, indent=1))
