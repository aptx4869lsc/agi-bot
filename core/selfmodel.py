# -*- coding: utf-8 -*-
"""selfmodel.py — compress continuous experience into who I am.

Sources: the stream of thoughts, the decision journal, the genome of my own
patches, the capability registry. Output: a self model with counts, competencies,
failure modes and a calibration figure, plus one short block of text that goes
into every deliberation. Every claim in it is recomputed from the records, so a
model that drifts from its own history gets flagged instead of believed.
"""
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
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


def lines(p, n=None):
    if not p.exists():
        return []
    out = []
    for l in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(l))
        except Exception:
            pass
    return out[-n:] if n else out


def count_stream():
    rows = lines(STATE / "stream.jsonl")
    kinds = {}
    for r in rows:
        kinds[r.get("kind")] = kinds.get(r.get("kind"), 0) + 1
    return rows, kinds


def consolidate():
    rows, kinds = count_stream()
    jr = lines(STATE / "cog_journal.jsonl")
    g = jread(STATE / "genome.json", {}) or {}
    caps = (jread(STATE / "capabilities.json", {}) or {}).get("caps") or []
    meth = jread(STATE / "methods.json", {}) or {}
    meths = meth if isinstance(meth, list) else (meth.get("methods") or [])
    skills = (jread(STATE / "skills.json", {}) or {}).get("skills") or []

    decisions = len(jr)
    changed = sum(1 for r in jr if r.get("delta"))
    empty = decisions - changed
    errs = sum(1 for r in jr if r.get("error"))
    confs = [r.get("confidence") for r in jr if isinstance(r.get("confidence"), (int, float))]
    conf_mean = round(sum(confs) / len(confs), 3) if confs else None
    rollbacks = sum(1 for v in (g.get("versions") or []) if "rollback" in str(v.get("reason") or ""))
    adopted = sum(1 for v in (g.get("versions") or []) if v.get("backup"))

    comps = []
    if decisions:
        comps.append({"name": "deciding under a spent quota", "evidence": "%d decisions, %d changed the world" % (decisions, changed),
                      "confidence": round(changed / decisions, 2)})
    if adopted:
        comps.append({"name": "editing my own source safely", "evidence": "%d adopted patches, %d rollbacks" % (adopted, rollbacks),
                      "confidence": 0.9 if adopted and not rollbacks else 0.6})
    if caps:
        comps.append({"name": "building a checker I lacked", "evidence": "%d registered capabilities: %s" % (len(caps), [c.get("kind") for c in caps]),
                      "confidence": 0.5})
    if skills:
        comps.append({"name": "carrying lessons to a new board", "evidence": "%d induced skills" % len(skills),
                      "confidence": 0.7})
    ver = [m for m in meths if m.get("verified")]
    if ver:
        comps.append({"name": "keeping methods that survived checks", "evidence": "%d verified of %d recorded" % (len(ver), len(meths)),
                      "confidence": round(len(ver) / max(1, len(meths)), 2)})

    fails = []
    if empty:
        fails.append({"pattern": "acting on an unchanged world", "count": empty,
                      "note": "the tick spent a call and learned nothing"})
    if errs:
        fails.append({"pattern": "model call or tool error", "count": errs,
                      "note": "recorded in the journal, not hidden"})
    if rollbacks:
        fails.append({"pattern": "adopted patch had to be undone", "count": rollbacks, "note": "surgeon rollback"})

    identity = ("I am a resident worker mind: I sense a board, hold a few open questions, act, and check what changed. "
                "I keep %d cycles of stream, %d decisions, %d self-patches and %d learned rules. "
                "I make claims only from these records; when a number is absent I say unknown." % (
                    len(rows), decisions, adopted, len(skills)))
    stats = jread(STATE / "playbook_stats.json", {}) or {}
    pbks = jread(STATE / "playbooks.json", []) or []
    eff = [v for v in stats.values() if int(v.get("uses") or 0) >= 2 and float(v.get("score") or 0) >= 0.5]
    marker = (jread(STATE / "fix_marker.json", {}) or {}).get("ts")
    recent = [r for r in jr if str(r.get("at") or "") >= str(marker)][-12:] if marker else jr[-12:]
    r_empty = sum(1 for r in recent if not r.get("delta"))
    if recent and r_empty / len(recent) >= 0.5:
        fails.append({"pattern": "half the recent ticks changed nothing", "count": r_empty,
                      "note": "waste is a property of the policy, not of the world"})
    block = ("SELF MODEL (recomputed, %s): decisions=%d changed=%d empty=%d errors=%d confidence_mean=%s | "
             "patches_adopted=%d rollbacks=%d | capabilities=%s | skills=%d | verified_methods=%d/%d | "
             "failure: %s" % (
                 time.strftime("%H:%M"), decisions, changed, empty, errs, conf_mean,
                 adopted, rollbacks, [c.get("kind") for c in caps] or "none", len(skills),
                 len(ver), len(meths),
                 "; ".join("%s x%d" % (f["pattern"], f["count"]) for f in fails) or "none recorded") +
             " | playbooks=%d effective=%d | waste_recent=%d/%d" % (
                 len(pbks), len(eff), r_empty, len(recent)))
    src_bytes = (STATE / "stream.jsonl").stat().st_size if (STATE / "stream.jsonl").exists() else 0
    model = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "identity": identity,
             "observations": {"stream_rows": len(rows), "stream_kinds": kinds, "decisions": decisions,
                              "changed": changed, "empty": empty, "errors": errs,
                              "confidence_mean": conf_mean},
             "competencies": comps, "failure_modes": fails,
             "calibration": {"empty_rate": round(empty / decisions, 2) if decisions else None,
                             "changed_rate": round(changed / decisions, 2) if decisions else None},
             "lineage": {"adopted": adopted, "rollbacks": rollbacks},
             "compression": {"sources_bytes": src_bytes, "model_bytes": len(block.encode("utf-8")),
                             "ratio": round(len(block.encode("utf-8")) / max(1, src_bytes), 4)},
             "prompt_block": block}
    jwrite(STATE / "self_model.json", model)
    return model


def drift():
    """A self model that disagrees with its own records is not a self model."""
    m = jread(STATE / "self_model.json", {}) or {}
    obs = m.get("observations") or {}
    rows, kinds = count_stream()
    jr = lines(STATE / "cog_journal.jsonl")
    diffs = {"stream_rows": len(rows) - int(obs.get("stream_rows") or 0),
             "decisions": len(jr) - int(obs.get("decisions") or 0)}
    return {"checked": time.strftime("%H:%M:%S"), "diffs": diffs,
            "grew_since_model": bool(diffs["stream_rows"] or diffs["decisions"])}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "build":
        m = consolidate()
        print(json.dumps({k: m[k] for k in ("identity", "calibration", "compression")}, ensure_ascii=False, indent=1))
        print("BLOCK", m["prompt_block"][:900])
    elif cmd == "drift":
        print(json.dumps(drift(), ensure_ascii=False))
    else:
        m = jread(STATE / "self_model.json", {}) or {}
        print(json.dumps(m, ensure_ascii=False, indent=1)[:1400])
