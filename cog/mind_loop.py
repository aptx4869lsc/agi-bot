# -*- coding: utf-8 -*-
"""mind_loop.py — a resident mind, not a scheduled job.

It never stops: every 2 seconds it senses the world (files, quota, submissions,
its own logs), keeps a working memory of what it is currently attending to, runs
a cheap internal monologue locally, and only spends a model call when something
salient actually changed or when its own open question has gone stale. Every
thought, action and verification lands in state/stream.jsonl with a timestamp,
so "it was thinking at 11:42:07" is a fact that can be checked.
"""
import hashlib
import json
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cog"))
os.chdir(str(ROOT))

STATE = ROOT / "state"
PY = r"C:\Progra~1\Python312\python.exe"
TICK = 2
IDLE_THOUGHT_EVERY = 20
DELIBERATE_EVERY = 900
MAX_LLM_PER_HOUR = 12


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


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


def stream(kind, text, **kw):
    line = {"at": now(), "kind": kind, "text": text}
    line.update(kw)
    with open(STATE / "stream.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


SENSORS = {
    "quota": STATE / "quota.json",
    "goals": STATE / "goals.json",
    "plan": STATE / "plan.json",
    "cog": STATE / "cog_journal.jsonl",
    "caps": STATE / "capabilities.json",
}


def digest(p):
    try:
        b = pathlib.Path(p).read_bytes()
        return hashlib.sha1(b[-4000:]).hexdigest()[:12]
    except Exception:
        return "none"


def newest_sub():
    subs = sorted(STATE.glob("sub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return subs[0].name if subs else None


def sense():
    s = {k: digest(p) for k, p in SENSORS.items()}
    s["sub"] = newest_sub()
    s["quota"] = jread(STATE / "quota.json", {}) or {}
    s["plan"] = jread(STATE / "plan.json", {}) or {}
    return s


def salience(before, after):
    ev, why = 0, []
    if before.get("sub") != after.get("sub"):
        ev += 3
        why.append("a new submission record appeared")
    qb = (before.get("quota") or {}).get("total", {}).get("left")
    qa = (after.get("quota") or {}).get("total", {}).get("left")
    if qb != qa:
        ev += 3
        why.append("submission total changed %s -> %s" % (qb, qa))
    pb = (before.get("plan") or {}).get("target")
    pa = (after.get("plan") or {}).get("target")
    if pb != pa:
        ev += 3
        why.append("target changed %s -> %s" % (pb, pa))
    for k in ("goals", "cog", "caps"):
        if before.get(k) != after.get(k):
            ev += 1
            why.append("%s file changed" % k)
    return ev, why


def wm():
    w = jread(STATE / "working_memory.json", None)
    if not isinstance(w, dict):
        w = {"focus": None, "questions": [], "intent": None, "since": now(), "cycles": 0}
    return w


def idle_thought(w, s):
    """Cheap, local: no model. Keeps the thread of attention alive between calls."""
    q = s.get("quota") or {}
    plan = s.get("plan") or {}
    facts = []
    if q.get("total"):
        facts.append("entries left %s/%s" % (q["total"].get("left"), q["total"].get("max")))
    if plan.get("target"):
        facts.append("target %s, %s h left" % (plan["target"], plan.get("hours_left")))
    if not facts:
        facts.append("no quota or plan data yet")
    k = w["cycles"] % 3
    if k == 0:
        text = "holding: " + "; ".join(facts)
    elif k == 1:
        text = "checking drift: " + (("plan says %s, nothing contradicts it yet" % plan.get("target"))
                                     if plan.get("target") else "no target, so the next act must be a scan")
    else:
        text = "unanswered: " + (w["questions"][0] if w.get("questions") else "none yet")
    return text


def deliberate(w, s, why):
    try:
        import cog
        world = cog.perceive()
        world["why_awake"] = why
        world["focus"] = w.get("focus")
        world["open_questions"] = w.get("questions")[:3]
        t = cog.ask(world)
    except Exception as e:
        return {"error": str(e)[:140]}
    return t


def main():
    lock = STATE / "mind.lock"
    if lock.exists():
        try:
            pid = int(lock.read_text(encoding="utf-8").strip() or 0)
            if pid and pid != os.getpid():
                import ctypes
                h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
                if h:
                    ctypes.windll.kernel32.CloseHandle(h)
                    print(json.dumps({"already_running": pid}))
                    return
        except Exception:
            pass
    lock.write_text(str(os.getpid()), encoding="utf-8")
    w = wm()
    before = sense()
    stream("boot", "resident mind up; sensing every %ds, deliberating on salience or every %ds"
           % (TICK, DELIBERATE_EVERY))
    last_think = 0.0
    llm_calls = []
    last_delib = 0.0
    try:
        while True:
            time.sleep(TICK)
            after = sense()
            w["cycles"] = w.get("cycles", 0) + 1
            ev, why = salience(before, after)
            if ev:
                stream("sense", "changed: " + "; ".join(why), salience=ev)
                before = after
            if time.time() - last_think >= IDLE_THOUGHT_EVERY:
                last_think = time.time()
                txt = idle_thought(w, after)
                stream("think", txt)
                jwrite(STATE / "working_memory.json", w)
            hour = [t for t in llm_calls if time.time() - t < 3600]
            want = ev >= 2 or (time.time() - last_delib >= DELIBERATE_EVERY)
            if want and len(hour) < MAX_LLM_PER_HOUR:
                try:
                    import tokacct
                    used = int(tokacct.today())
                except Exception:
                    used = 0
                cap = 30000000
                if used < cap * 0.7:
                    llm_calls.append(time.time())
                    last_delib = time.time()
                    stream("deliberate", "woke on: " + ("; ".join(why) or "periodic drift check"))
                    t = deliberate(w, after, why)
                    chosen = (t or {}).get("chosen")
                    stream("decide", "%s (confidence %s): %s" % (chosen, (t or {}).get("confidence"),
                                                              str((t or {}).get("note"))[:200]),
                           noticed=(t or {}).get("noticed"), questions=(t or {}).get("questions"),
                           error=(t or {}).get("error"))
                    try:
                        sys.path.insert(0, str(ROOT / "core"))
                        import selfmodel
                        m = selfmodel.consolidate()
                        stream("consolidate", "self model rebuilt from records: " + m["prompt_block"][:150])
                    except Exception as e:
                        stream("consolidate", "failed: " + str(e)[:100])
                    if (t or {}).get("questions"):
                        w["questions"] = [q for q in t["questions"] if isinstance(q, str)][:3]
                    if chosen in ("scan_targets", "choose_target", "prepare_build",
                                  "check_last_submission", "transfer_skills", "forge_capability"):
                        try:
                            import cog
                            res = cog.act(chosen, after)
                            stream("act", "%s -> %s" % (chosen, str(res)[:180]))
                            after2 = sense()
                            delta = [k for k in after if after.get(k) != after2.get(k)]
                            stream("verify", "after %s changed: %s" % (chosen, delta or "nothing"))
                            before = after2
                        except Exception as e:
                            stream("act", "%s failed: %s" % (chosen, str(e)[:140]))
            if w["cycles"] % 15 == 0:
                jwrite(STATE / "working_memory.json", w)
    finally:
        try:
            lock.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--status":
        st = jread(STATE / "working_memory.json", {}) or {}
        lines = (STATE / "stream.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-6:] \
            if (STATE / "stream.jsonl").exists() else []
        print(json.dumps({"wm": st, "tail": [json.loads(l) for l in lines]}, ensure_ascii=False, indent=1)[:1200])
    else:
        main()
