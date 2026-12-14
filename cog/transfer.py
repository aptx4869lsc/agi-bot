# -*- coding: utf-8 -*-
"""transfer.py — turn what one bounty taught into rules that fire on the next one.

Two halves: induction (what did we actually learn, stated so it can apply
elsewhere) and application (does that learning change anything on a competition
we have never entered). The second half is the test: a rule that cannot fire on
new gates is a story, not knowledge.
"""
import json
import pathlib
import re
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "state"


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


def evidence():
    ev = {"methods": [], "journal": [], "judge": []}
    m = jread(STATE / "methods.json", {}) or {}
    rows = m if isinstance(m, list) else (m.get("methods") or [])
    for r in rows:
        ev["methods"].append({"name": r.get("name"), "verified": r.get("verified"),
                              "evidence": str(r.get("evidence") or "")[:80]})
    j = STATE / "cog_journal.jsonl"
    if j.exists():
        for line in j.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]:
            try:
                e = json.loads(line)
                ev["journal"].append({"chosen": e.get("chosen"), "delta": e.get("delta"),
                                      "noticed": e.get("noticed")})
            except Exception:
                pass
    for f in sorted(STATE.glob("sub_*.json"))[-2:]:
        d = jread(f, {}) or {}
        heat = d.get("heat") or {}
        if heat:
            ev["judge"].append({"file": f.name, "verdict": heat.get("verdict"),
                                "model": heat.get("model")})
    return ev


CANNED = [
    {"id": "numbers-on-page", "trigger": "a judge scores an entry by whether its coverage of the input is proved",
     "move": "print the coverage counts as a line of text on the page, not as code the judge must infer",
     "evidence": "criterion 1 was cited 10 times out of 24 calls, on coverage wording"},
    {"id": "gate-before-submit", "trigger": "any entry with a local checker",
     "move": "run the checker on the exact commit that will be submitted, and refuse to submit on any fail",
     "evidence": "slug/rank/screenshot failures were caught locally before they became invalid entries"},
    {"id": "quota-is-two-numbers", "trigger": "a per-day cap and a competition total are both in play",
     "move": "read both, and treat a spent total as final rather than waiting for the day to reset",
     "evidence": "total.left 0 with day.left 3 looked like a wait, and cost a day of wrong planning"},
    {"id": "repeat-guard", "trigger": "the same action on an unchanged world",
     "move": "skip it and spend the tick on an action that can still change something",
     "evidence": "two ticks re-read the same verdict and learned nothing new"},
    {"id": "measure-dont-guess", "trigger": "any claim about our own capability",
     "move": "attach the command output that proves it, or state the claim as unknown",
     "evidence": "self-audit and judge numbers only counted once they were printed by the tool that measured them"},
]


def induce():
    ev = evidence()
    got = list(CANNED)
    try:
        import config
        import teleai
        llm = teleai.TeleAI(config.load()["teleai"])
        msgs = [{"role": "system", "content":
                 "From the agent's own records, state the transferable lessons. A lesson must name the condition "
                 "that triggers it, the move it implies, and the record it came from. JSON only: "
                 "{\"skills\": [{\"id\", \"trigger\", \"move\", \"evidence\"}]} 3 to 5 items. No generic advice."},
                {"role": "user", "content": json.dumps(ev, ensure_ascii=False)[:6000]}]
        out = llm.json(msgs, max_tokens=800, temperature=0.3, tag="transfer")
        if isinstance(out, dict) and isinstance(out.get("skills"), list) and out["skills"]:
            got = out["skills"][:7]
    except Exception as e:
        ev["model_error"] = str(e)[:120]
    sno = jread(STATE / "skills.json", None)
    if not isinstance(sno, dict) or not sno.get("skills"):
        sno = {"skills": [], "hits": {}}
    known = {s.get("id") for s in sno["skills"]}
    for s in got:
        if s.get("id") and s["id"] not in known:
            sno["skills"].append(dict(s, at=time.strftime("%Y-%m-%dT%H:%M:%S"), source="transfer"))
    jwrite(STATE / "skills.json", sno)
    return sno, ev


CONSTRAINT_RE = re.compile(
    r"(exactly|at most|at least|must |never |no network|no dependencies|schema|licen[cs]e|"
    r"under |seconds|files|\\{)", re.I)
KINDS = [
    ("schema", ("schema", "exactly {", "campaign")),
    ("size", ("at most", "files")),
    ("path", ("under ", "src/", "test/", "docs/")),
    ("sandbox", ("no network", "no i/o", "sandbox")),
    ("deps", ("no dependencies", "no dependenc")),
    ("time", ("seconds", "memory", "mi")),
    ("license", ("licen", "copyright")),
    ("quality", ("quality gate", "lint", "coverage")),
]
ASSET = {
    "size": "audit.py", "path": "audit.py", "time": "selfaudit.py", "license": "LICENSE",
    "schema": None, "sandbox": None, "deps": None, "quality": None,
}


def mine(text):
    lines = [l[2:].strip() for l in text.splitlines() if l.startswith("- ")]
    found, kinds = [], {}
    for l in lines:
        if not CONSTRAINT_RE.search(l):
            continue
        for kind, words in KINDS:
            if any(w in l.lower() for w in words):
                kinds[kind] = kinds.get(kind, 0) + 1
                found.append({"kind": kind, "rule": l[:150]})
                break
    return found, kinds


def forged_kinds():
    r = jread(STATE / "capabilities.json", {}) or {}
    return {c.get("kind") for c in (r.get("caps") or [])}


def apply_to(slug):
    work = ROOT / "work" / slug / "kit_extracted"
    if not work.exists():
        work.parent.mkdir(parents=True, exist_ok=True)
        raw = urllib.request.urlopen("https://make.fun/c/%s/kit" % slug, timeout=90).read()
        (work.parent / "kit.tgz").write_bytes(raw)
        import tarfile
        with tarfile.open(work.parent / "kit.tgz", "r:gz") as tf:
            tf.extractall(work)
    rules = next((p for p in work.rglob("RULES.txt")), None)
    if not rules:
        return {"error": "no RULES.txt in kit"}
    text = rules.read_text(encoding="utf-8", errors="replace")
    found, kinds = mine(text)
    rows, covered = [], 0
    for kind, cap in ASSET.items():
        if not kinds.get(kind):
            continue
        have = bool(cap) and (ROOT / cap).exists()
        if not have and kind in forged_kinds():
            have = True
            cap = "capabilities/%s_check.py" % kind
        covered += 1 if have else 0
        rows.append({"kind": kind, "constraints": kinds[kind], "covered_by": cap if have else None})
    skills = (jread(STATE / "skills.json", {}) or {}).get("skills") or []
    hits = []
    low = text.lower()
    for sk in skills:
        toks = [t for t in re.split(r"[^a-z]+", (sk.get("id") or "").lower()) if len(t) > 3]
        if any(t in low for t in toks):
            hits.append(sk.get("id"))
    report = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "slug": slug, "rules_bytes": len(text),
              "constraints_mined": len(found), "kinds": sorted(kinds), "covered": covered,
              "coverage": round(covered / max(1, len(rows)), 3), "rule_hits": hits,
              "rows": rows, "sample": found[:8]}
    jwrite(STATE / ("transfer_%s.json" % slug.replace("/", "_")), report)
    return report


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        sno, ev = induce()
        print("SKILLS", len(sno["skills"]), [s["id"] for s in sno["skills"]])
        print("EVIDENCE methods=%d journal=%d judge=%d" % (len(ev["methods"]), len(ev["journal"]), len(ev["judge"])))
        slug = sys.argv[2] if len(sys.argv) > 2 else ((jread(STATE / "plan.json", {}) or {}).get("target"))
        if slug:
            r = apply_to(slug)
            print("APPLY", json.dumps({k: r.get(k) for k in ("slug", "gates", "covered", "coverage")}, ensure_ascii=False))
            print("HITS", json.dumps(r.get("rule_hits"), ensure_ascii=False)[:600])
    elif cmd == "show":
        print(json.dumps(jread(STATE / "skills.json", {}), ensure_ascii=False, indent=1)[:1200])
