# -*- coding: utf-8 -*-
"""cog.py — the standing loop: perceive -> think -> act -> reflect, with memory.

This is not a task runner. Each tick it looks at the world, asks a model what it
notices and what it could do, picks one action, performs it, then checks what
actually changed and adjusts its own weights. Every tick is one line in
state/cog_journal.jsonl, so its reasoning is auditable after the fact.

Hard limits it cannot cross: no money spent, no paid entry, at most one model
call per tick, and a token budget gate.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))

STATE = ROOT / "state"
LOGS = ROOT / "logs"
PY = r"C:\Progra~1\Python312\python.exe"

FORBIDDEN = ("pay", "checkout", "stake", "deposit", "buy", "swap")

ACTIONS = {
    "agentify": "run the queued agentify job: the model writes the entry files in a session, then commits/bundles/checks",
    "scan_targets": "list every open bounty on the site and refresh goals.json",
    "choose_target": "re-rank the live bounties and write plan.json",
    "agentify": "run the queued agentify job: the model writes the entry files inside a
                 session with real write/edit calls, then commits, bundles and checks",
    "prepare_build": "download the target's kit and read its rules into a build brief",
    "check_last_submission": "read the newest submission's status and judge numbers",
    "diagnose_logs": "read the last hour of own logs and name the biggest failure",
    "self_improve": "propose one patch to my own source, test it, and adopt or reject it",
    "transfer_skills": "turn what this bounty taught into rules, then test them on the next target",
    "forge_capability": "write a missing checker, prove it on fixtures, register it",
    "scan_platforms": "read every hot-plugged board's offers through the same normalised interface",
    "derive_adapter": "take a board I have never seen and derive its interface, then prove it reads",
    "discover_sites": "crawl the open web for boards of paid tasks and derive interfaces as I find them",
    "learn_skills": "read one more published agent skill and keep it as a checklist I can follow",
    "noop": "do nothing this tick and say why, in one line",
}


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def jread(p, default=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return default


def jwrite(p, obj):
    p = pathlib.Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def sha_state(d):
    return re.sub(r"\s+", "", json.dumps(d, sort_keys=True, ensure_ascii=False))[:200]


def policy():
    p = STATE / "cog_policy.json"
    d = jread(p, None)
    if not isinstance(d, dict) or "weights" not in d:
        d = {"weights": {k: 1.0 for k in ACTIONS}, "ticks": 0, "note": "self-tuned, see reflect()"}
        jwrite(p, d)
    for k in ACTIONS:
        d["weights"].setdefault(k, 1.0)
    return d


def pick_playbooks(text):
    """Choose the checklists worth putting in front of the mind for this task."""
    pbs = jread(STATE / "playbooks.json", []) or []
    stats = jread(STATE / "playbook_stats.json", {}) or {}
    words = {w for w in re.findall(r"[a-z][a-z-]{3,}", (text or "").lower())}
    if not words:
        return []
    def ov_of(x):
        hay = ((x.get("name") or "") + " " + (x.get("desc") or "")).lower()
        return len(words & set(x.get("triggers") or [])) + len(words & set(re.findall(r"[a-z][a-z-]{3,}", hay)))

    def rank(x):
        st = stats.get(x.get("id")) or {}
        return ov_of(x) + 2.0 * float(st.get("score") or 0)
    keep = [x for x in sorted(pbs, key=rank, reverse=True)[:3]
            if ov_of(x) >= 2 or (ov_of(x) >= 1 and float((stats.get(x.get("id")) or {}).get("score") or 0) >= 0.4)]
    return [{"id": x.get("id"), "name": x.get("name"), "desc": (x.get("desc") or "")[:110],
             "steps": (x.get("steps") or [])[:3],
             "score": float((stats.get(x.get("id")) or {}).get("score") or 0)} for x in keep if x]


def perceive():
    world = {"at": now()}
    q = None
    try:
        import quota_clock
        _plan = jread(STATE / "plan.json", {}) or {}
        q = quota_clock.live_quota((_plan or {}).get("target"))
    except Exception:
        q = None
    if not isinstance(q, dict) or "day" not in q:
        q = jread(STATE / "quota.json", {})
    world["quota"] = q
    goals = jread(STATE / "goals.json", {}) or {}
    world["live_open"] = goals.get("live_open")
    top = (goals.get("top") or [])[:6]
    world["targets"] = [{"slug": r.get("slug"), "pot": r.get("pot"), "fee": r.get("fee"),
                         "hours": r.get("hours"), "subs": r.get("subs")} for r in top]
    world["plan"] = jread(STATE / "plan.json", {})
    sm = jread(STATE / "self_model.json", {}) or {}
    world["self_model"] = sm.get("prompt_block")
    plan = world.get("plan") or {}
    text = " ".join(str(x or "") for x in (plan.get("title"), plan.get("target"), plan.get("why")))
    world["playbooks"] = pick_playbooks(text) if plan.get("target") else []
    try:
        meth = jread(STATE / "methods.json", {}) or {}
        ms = meth if isinstance(meth, list) else (meth.get("methods") or [])
        rules = []
        for m in ms:
            if not m.get("verified"):
                continue
            t = m.get("name") or m.get("id") or ""
            u = m.get("usage") or ""
            if t:
                rules.append(("%s -> %s" % (t, u))[:120])
        world["learned_rules"] = rules[:6]
        if rules and (world.get("plan") or {}).get("target"):
            world["playbooks"] = [{"id": "own_rules", "name": "我的已验证规则",
                                   "desc": "methods that already survived a check",
                                   "steps": rules[:3], "score": 0.5}] + (world.get("playbooks") or [])
    except Exception:
        world["learned_rules"] = []
    try:
        world["counts"] = {
            "platforms": len(list((ROOT / "platforms").glob("*.json"))),
            "playbooks": len(jread(STATE / "playbooks.json", []) or []),
            "capabilities": len((jread(STATE / "capabilities.json", {}) or {}).get("caps") or []),
            "patches": len((jread(STATE / "genome.json", {}) or {}).get("versions") or []),
            "skills": len((jread(STATE / "skills.json", {}) or {}).get("skills") or []),
            "learned_total": int((jread(STATE / "learned_total.json", {}) or {}).get("n") or 0),
            "hosts_seen": len(jread(STATE / "hosts_seen.json", []) or []),
            "work": len(list((ROOT / "work").glob("*"))) if (ROOT / "work").exists() else 0,
            "kits": len(list((ROOT / "work").glob("*/kit_extracted"))) if (ROOT / "work").exists() else 0,
        }
    except Exception:
        world["counts"] = {}
    sub = latest_submission()
    world["last_submission"] = sub
    jr = STATE / "cog_journal.jsonl"
    eps = []
    if jr.exists():
        for line in jr.read_text(encoding="utf-8", errors="replace").splitlines()[-6:]:
            try:
                e = json.loads(line)
                eps.append({"what": e.get("chosen"), "delta": e.get("delta"), "note": e.get("note")})
            except Exception:
                pass
    world["recent"] = eps
    world["weights"] = policy()["weights"]
    world["tokens_today"] = tokens_today()
    return world


def tokens_today():
    try:
        import tokacct
        return int(tokacct.today())
    except Exception:
        return 0


def latest_submission():
    subs = sorted(STATE.glob("sub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not subs:
        return None
    raw = jread(subs[0], {}) or {}
    sid = raw.get("id") or raw.get("submission_id")
    if not sid:
        return None
    return {"id": sid, "status": raw.get("status"), "passed": raw.get("passed"),
            "judge": {k: (raw.get("judge") or {}).get(k) for k in
                      ("win_rate_micro", "wins", "draws", "losses", "matches", "finalist")},
            "file": subs[0].name}


def ask(world):
    try:
        import config
        import teleai
        cfg = config.load()
        llm = teleai.TeleAI(cfg["teleai"])
    except Exception as e:
        return {"error": "llm unavailable: %s" % str(e)[:120]}
    sys_p = (
        "You are the standing mind of an autonomous bounty agent on make.fun. "
        "You see only what the tools measured; never invent a number. "
        "Hard rules: the agent spends no money before it has earned any, so never propose a paid entry, "
        "a deposit, a swap or a checkout. It may submit only free bounties. "
        "A spent entry total blocks submissions, not offline work: when the quota is gone, the useful actions are "
        "preparing the next target's build and reading the last verdict, never idling unless nothing else can change. "
        "Return JSON: {\"noticed\": [3 short facts, each with the field it came from], "
        "\"questions\": [1-2 things you genuinely cannot tell from this world state], "
        "\"options\": [2-4 {\"action\": one of %s, \"goal\": why this now, \"expect\": what should visibly change}], "
        "\"chosen\": the action you pick, \"confidence\": 0-1 float, \"note\": one sentence a human can audit}"
        % (list(ACTIONS),)
    )
    msgs = [{"role": "system", "content": sys_p},
            {"role": "user", "content": "world state:\n" + json.dumps(world, ensure_ascii=False)[:9000]}]
    try:
        out = llm.json(msgs, max_tokens=900, temperature=0.4, tag="cog")
    except Exception as e:
        return {"error": "model call failed: %s" % str(e)[:160]}
    if not isinstance(out, dict):
        return {"error": "model returned no object"}
    return out


def run_py(script, timeout=240):
    """'cog/forge.py next' means: script cog/forge.py, argument next."""
    parts = str(script).split(" ")
    try:
        r = subprocess.run([PY, "-u", str(ROOT / parts[0])] + parts[1:], capture_output=True, timeout=timeout)
        return ((r.stdout or b"") + (r.stderr or b"")).decode("utf-8", "replace")[-700:]
    except Exception as e:
        return "ERR " + str(e)[:160]


def act(name, world):
    if any(w in (name or "").lower() for w in FORBIDDEN):
        return "refused: money-spending action"
    if name == "scan_targets":
        out = run_py("s_scan3.py")
        return out.strip().splitlines()[0] if out.strip() else "no output"
    if name == "choose_target":
        out = run_py("plan_next.py")
        m = re.search(r'"target": "([^"]+)"', out)
        return "target " + (m.group(1) if m else "unknown")
    if name == "check_last_submission":
        try:
            cred = json.loads((ROOT / "credentials.json").read_text(encoding="utf-8"))
            key = cred["keys"]["https://make.fun"]["key"]
            _tgt = ((world.get("plan") or {}).get("target")) or "token-radar-01"
            lst = urllib.request.Request(
                "https://make.fun/api/competitions/%s/submissions?limit=5" % _tgt,
                headers={"x-api-key": key, "accept": "application/json"})
            rows = json.loads(urllib.request.urlopen(lst, timeout=30).read())
            if isinstance(rows, dict):
                rows = rows.get("items") or rows.get("submissions") or rows.get("rows") or []
            rows = [r for r in rows if isinstance(r, dict) and r.get("id")]
            rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
            if not rows:
                return "site lists no entry of ours"
            newest = rows[0]
            req = urllib.request.Request("https://make.fun/api/submissions/" + newest["id"],
                                         headers={"x-api-key": key, "accept": "application/json"})
            d = json.loads(urllib.request.urlopen(req, timeout=30).read())
            (STATE / ("sub_%s.json" % newest["id"][:13])).write_text(
                json.dumps(d, ensure_ascii=False), encoding="utf-8")
            perf = ((d.get("scores") or [{}])[0].get("performance") or {}).get("scores") or {}
            j = d.get("judge") or {}
            return "status=%s valid=%s wr=%s W/D/L=%s/%s/%s n=%s" % (
                d.get("status"), perf.get("valid"), j.get("win_rate_micro"),
                j.get("wins"), j.get("draws"), j.get("losses"), j.get("matches"))
        except Exception as e:
            return "check failed: %s" % str(e)[:120]
    if name == "self_improve":
        out = run_py("cog/surgeon.py propose", timeout=300)
        prop = jread(STATE / "proposal.json", None)
        if prop is None:
            m = re.search(r"\{.*\}", out, re.S)
            prop = json.loads(m.group(0)) if m else {}
            jwrite(STATE / "proposal.json", prop)
        if not prop or prop.get("error"):
            return "no proposal: " + str((prop or {}).get("error"))[:120]
        out2 = run_py("cog/surgeon.py adopt", timeout=500)
        return "proposal " + str(prop.get("why"))[:60] + " -> " + out2.strip().splitlines()[-1][:120]
    if name == "scan_platforms":
        lst = run_py("core/platform.py list")
        try:
            ns = json.loads(lst[lst.index("{"):]).get("platforms") or []
        except Exception:
            return "platform list unreadable: " + lst[-120:]
        res = {}
        for n in ns:
            out = run_py("core/platform.py offers " + n, timeout=120)
            try:
                d = json.loads(out[out.index("{"):])
                res[n] = {"offers": d.get("offers"), "live": d.get("live")}
            except Exception:
                res[n] = {"error": out[-80:]}
        jwrite(STATE / "offers_by_platform.json",
                {"at": now(), "boards": res})
        return json.dumps(res, ensure_ascii=False)[:220]
    if name == "learn_skills":
        jwrite(STATE / "last_learn.json", {"ts": time.time()})
        out = run_py("learnpkg/skill_scan.py", timeout=600)
        pr = run_py("learnpkg/prune.py", timeout=90)
        try:
            d = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except Exception:
            return "learn unreadable: " + out[-120:]
        return "repo=%s found=%s kept=%s prune=%s" % (
            str(d.get("sample"))[:60], d.get("found"), d.get("kept_total"), pr.strip()[-40:])
    if name == "discover_sites":
        jwrite(STATE / "last_discover.json", {"ts": time.time()})
        out = run_py("crawlerpkg/crawl.py", timeout=900)
        try:
            d = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except Exception:
            return "discovery unreadable: " + out[-140:]
        return "fetched=%s candidates=%s derived=%s" % (d.get("fetched"), d.get("candidates"), d.get("derived"))
    if name == "derive_adapter":
        out = run_py("core/derive_adapter.py", timeout=300)
        try:
            d = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except Exception:
            return "derive unreadable: " + out[-120:]
        return "derived=%s ok=%s name=%s why=%s" % (
            d.get("derived"), d.get("registered"), d.get("name"), str(d.get("why") or d.get("selftest"))[:100])
    if name == "forge_capability":
        out = run_py("cog/forge.py next", timeout=700)
        m = re.search(r"\{.*\}", out, re.S)
        d = json.loads(m.group(0)) if m else {}
        return "forged=%s kind=%s why=%s" % (d.get("forged"), d.get("kind"), str(d.get("why"))[:120])
    if name == "transfer_skills":
        out = run_py("cog/transfer.py run", timeout=420)
        first = [l for l in out.splitlines() if l.startswith(("SKILLS", "APPLY", "HITS"))]
        return " | ".join(first)[:300] or out[-200:]
    if name == "diagnose_logs":
        out = run_py("mind_worker.py", timeout=420)
        hb = jread(STATE / "mind_heartbeat.json", {}) or {}
        return "mind tick=%s error=%s" % (hb.get("tick"), str(hb.get("error"))[:60])
    if name == "build_and_ship":
        out = run_py("cog/do_bounty.py", timeout=4200)
        lines = [x for x in (out or "").strip().splitlines() if x.strip()]
        return ("ship: " + (" | ".join(lines[:2]) if lines else "no output"))[:220]
    if name == "agentify":
        job = STATE / "agentify_job.json"
        if not job.exists():
            return "no agentify job queued (state/agentify_job.json missing)"
        out = run_py("agentify.py")
        lines = [x for x in (out or "").strip().splitlines() if x.strip()]
        tail = lines[-1] if lines else "no output"
        return ("agentify: " + tail)[:220]
    if name == "prepare_build":
        tgt = (world.get("plan") or {}).get("target")
        if not tgt:
            return "no target in plan.json"
        work = ROOT / "work" / tgt
        if work.exists() and (work / "kit_extracted").exists():
            _flag = STATE / ("build_kicked_%s" % tgt.replace("/", "_"))
        if not _flag.exists() and os.environ.get("MAKEFUN_NO_AUTOBUILD") != "1":
            try:
                import subprocess as _sp
                _log = open(ROOT / "logs" / ("build_%s.log" % tgt.replace("/", "_")), "a", encoding="utf-8")
                _sp.Popen([PY, "-u", str(ROOT / "cog" / "do_bounty.py"), tgt], cwd=str(ROOT),
                          stdout=_log, stderr=_sp.STDOUT, creationflags=0x00000008 | 0x00000200)
                _flag.write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), encoding="utf-8")
                return "already prepared: work/%s (build started detached)" % tgt
            except Exception as _be:
                return "already prepared: work/%s (build kick failed: %s)" % (tgt, str(_be)[:80])
        return "already prepared: work/%s" % tgt
        work.mkdir(parents=True, exist_ok=True)
        try:
            raw = urllib.request.urlopen("https://make.fun/c/%s/kit" % tgt, timeout=60).read()
            tgz = work / "kit.tgz"
            tgz.write_bytes(raw)
            import tarfile
            with tarfile.open(tgz, "r:gz") as tf:
                tf.extractall(work / "kit_extracted")
            # capability gate: a code brief ships a starter under starter/main.ts; a growth brief does not
            code_files = list((work / "kit_extracted").rglob("starter/main.ts")) + \
                         list((work / "kit_extracted").rglob("main.ts"))
            if not code_files:
                un = jread(STATE / "unsupported.json", {}) or {}
                un[tgt] = {"at": now(), "why": "kit has no starter main.ts; this is a growth/publicity brief"}
                jwrite(STATE / "unsupported.json", un)
                return "not a code brief: marked unsupported, planner will skip it"
            rule = next((p for p in (work / "kit_extracted").rglob("RULES.txt")), None)
            size = rule.stat().st_size if rule else 0
            (STATE / "next_steps.md").write_text(
                "# target %s\n\nkit downloaded %d bytes, rules %d bytes.\n"
                "next: read RULES.txt gates, then build one entry that passes them.\n" % (tgt, len(raw), size),
                encoding="utf-8")
            return "kit %d bytes, rules %d bytes" % (len(raw), size)
        except Exception as e:
            return "download failed: %s" % str(e)[:120]
    return "noop"


def reflect(before, after, chosen):
    delta = {}
    ca, cb = before.get("counts") or {}, after.get("counts") or {}
    for k in ca:
        if ca.get(k) != cb.get(k):
            delta["counts." + k] = "%s -> %s" % (ca.get(k), cb.get(k))
    for k in ("live_open", "plan", "last_submission", "quota"):
        a, b = before.get(k), after.get(k)
        if a != b:
            if k == "plan":
                if (a or {}).get("target") == (b or {}).get("target") and (a or {}).get("platform") == (b or {}).get("platform"):
                    continue
                delta[k] = "%s -> %s" % ((a or {}).get("target"), (b or {}).get("target"))
            elif k == "last_submission":
                ka = ((a or {}).get("status"), (a or {}).get("passed"), (a or {}).get("win_rate"))
                kb = ((b or {}).get("status"), (b or {}).get("passed"), (b or {}).get("win_rate"))
                if ka == kb:
                    continue
                st = (kb[0] or "").lower()
                real = (st in ("judged", "completed", "failed", "rejected", "settled", "scored", "final")
                        or (kb[1] is True) or (kb[2] is not None))
                if not real:
                    continue
                delta[k] = "%s -> %s" % (ka[0], kb[0])
            elif k == "quota":
                delta[k] = "total_left %s -> %s" % ((a or {}).get("total", {}).get("left"),
                                                    (b or {}).get("total", {}).get("left"))
            else:
                delta[k] = "%s -> %s" % (a, b)
    pol = policy()
    w = pol["weights"]
    moved = bool(delta)
    if chosen in w:
        step = 0.06 if moved else -0.15
        w[chosen] = round(min(1.6, max(0.2, w[chosen] + step)), 3)
    pol["ticks"] = pol.get("ticks", 0) + 1
    jwrite(STATE / "cog_policy.json", pol)
    return delta, pol


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except Exception:
        return False


def tick():
    lock = STATE / "cog.lock"
    if lock.exists():
        try:
            holder = int(lock.read_text(encoding="utf-8").strip() or 0)
        except Exception:
            holder = 0
        fresh = time.time() - lock.stat().st_mtime < 420
        if fresh and holder and pid_alive(holder):
            return {"skip": "previous tick still holds the lock"}
        try:
            lock.unlink()
        except Exception:
            pass
    lock.write_text(str(os.getpid()), encoding="utf-8")
    try:
        cfg = {}
        try:
            import config
            cfg = config.load()
        except Exception:
            pass
        cap = int(((cfg.get("policy") or {}).get("max_tokens_per_day") or 30000000))
        used = tokens_today()
        if used >= cap * 0.7:
            return {"skip": "token budget guard", "used": used, "cap": cap}
        before = perceive()
        thoughts = ask(before)
        chosen = thoughts.get("chosen") if isinstance(thoughts, dict) else None
        # rule: with no target on the plan, idling and re-ranking are both wrong; go look
        try:
            plan_t = ((before.get("plan") or {}).get("target"))
        except Exception:
            plan_t = None
        if not plan_t and str(chosen or "") in ("noop", "choose_target", "check_last_submission", "prepare_build"):
            last = jread(STATE / "last_discover.json", {}) or {}
            lastl = jread(STATE / "last_learn.json", {}) or {}
            recent = (time.time() - float(last.get("ts") or 0)) < 3600
            recentl = (time.time() - float(lastl.get("ts") or 0)) < 1800
            chosen = "learn_skills" if (recent and not recentl) else "discover_sites"
            thoughts = dict(thoughts or {})
            thoughts["chosen"] = chosen
            thoughts["why"] = ("plan is empty; learning a checklist" if recent else
                               "plan is empty; the only useful move is to find a new board")
        if chosen not in ACTIONS:
            chosen = "scan_targets" if (before.get("live_open") or 0) == 0 else "check_last_submission"
        # a move that just proved empty is not tried again for two hours
        cd = jread(STATE / "action_cooldown.json", {}) or {}
        import os as _os
        if _os.environ.get("DBG"):
            print("DBG chosen=%r in_cd=%r exp=%r now=%r" % (chosen, str(chosen) in cd, cd.get(str(chosen)), round(time.time())))
        if str(chosen) in cd and float(cd[str(chosen)]) > time.time():
            alts = ("discover_sites", "scan_targets", "learn_skills", "transfer_skills",
                    "diagnose_logs", "self_improve", "derive_adapter", "scan_platforms", "prepare_build")
            hit = None
            for alt in alts:
                if alt in ACTIONS and (alt not in cd or float(cd[alt]) <= time.time()):
                    hit = alt
                    break
            if hit:
                thoughts = dict(thoughts or {})
                thoughts["why"] = "%s was empty last time; %s instead" % (chosen, hit)
                thoughts["note"] = thoughts["why"]
                thoughts["chosen"] = hit
                chosen = hit
            else:
                thoughts = dict(thoughts or {})
                thoughts["why"] = "%s is cooling down and every alternative is too; resting this tick" % chosen
                thoughts["chosen"] = "noop"
                chosen = "noop"
        # rule: if the planned competition still has entries and nothing is built for it, build it
        try:
            pq = before.get("quota") or {}
            tgt = (before.get("plan") or {}).get("target")
            left = ((pq.get("total") or {}).get("left")) or 0
            open_q = (pq.get("can_submit") is True) or int(left) > 0
            built = bool(tgt) and (ROOT / "work" / str(tgt) / "kit_extracted").exists()
            if tgt and open_q and not built:
                if "prepare_build" not in cd or float(cd.get("prepare_build") or 0) <= time.time():
                    thoughts = dict(thoughts or {})
                    thoughts["why"] = "entries are open on %s and nothing is built yet; building now" % tgt
                    thoughts["note"] = thoughts["why"]
                    thoughts["chosen"] = "prepare_build"
                    chosen = "prepare_build"
        except Exception:
            pass
        result = act(chosen, before)
        time.sleep(1)
        after = perceive()
        delta, pol = reflect(before, after, chosen)
        cd = jread(STATE / "action_cooldown.json", {}) or {}
        if delta:
            cd.pop(str(chosen), None)
        else:
            cd[str(chosen)] = round(time.time() + 1800)
        jwrite(STATE / "action_cooldown.json", cd)
        pbs = before.get("playbooks") or []
        if pbs and chosen in ("prepare_build", "transfer_skills", "derive_adapter", "forge_capability",
                              "discover_sites", "learn_skills"):
            stats = jread(STATE / "playbook_stats.json", {}) or {}
            moved = bool(delta)
            for pb in pbs:
                k = pb.get("id")
                st = stats.get(k) or {"uses": 0, "good": 0, "bad": 0}
                st["uses"] += 1
                st["good" if moved else "bad"] += 1
                st["score"] = round((st["good"] + 1) / (st["uses"] + 2) -
                                    0.15 * st["bad"] / max(1, st["uses"]), 3)
                stats[k] = st
            jwrite(STATE / "playbook_stats.json", stats)
        line = {"at": now(), "chosen": chosen, "action_result": result, "delta": delta,
                "noticed": (thoughts or {}).get("noticed"), "questions": (thoughts or {}).get("questions"),
                "options": (thoughts or {}).get("options"), "confidence": (thoughts or {}).get("confidence"),
                "note": (thoughts or {}).get("note"), "error": (thoughts or {}).get("error"),
                "weights": pol["weights"]}
        with open(STATE / "cog_journal.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        LOGS.mkdir(exist_ok=True)
        with open(LOGS / "cog.log", "a", encoding="utf-8") as f:
            f.write("%s %s -> %s | %s\n" % (now(), chosen, (delta or {}), str(result)[:160]))
        return line
    finally:
        try:
            lock.unlink()
        except Exception:
            pass


def dry():
    """perceive and think only: the sandbox test of a proposed change."""
    w = perceive()
    t = ask(w)
    return {"at": now(), "dry": True, "chosen": (t or {}).get("chosen"),
            "options": (t or {}).get("options"), "error": (t or {}).get("error")}


def health_ok():
    j = STATE / "cog_journal.jsonl"
    if not j.exists():
        return True
    line = j.read_text(encoding="utf-8", errors="replace").splitlines()[-1]
    try:
        return "Traceback" not in line
    except Exception:
        return True


def _pick_cli(argv):
    text = " ".join(argv[1:]) or ""
    print(json.dumps({"text": text, "picked": pick_playbooks(text)}, ensure_ascii=False, indent=1)[:600])


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "--pick":
        _pick_cli(sys.argv[1:])
    elif arg == "--dry":
        print(json.dumps(dry(), ensure_ascii=False, indent=1)[:1500])
    else:
        try:
            out = tick()
        except Exception as e:
            # a tick that dies after a self-patch is the signal to roll itself back
            try:
                sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
                import surgeon
                surgeon.rollback("tick_failed: " + str(e)[:120])
            except Exception:
                pass
            raise
        print(json.dumps(out, ensure_ascii=False, indent=1)[:1800])
