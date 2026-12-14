# -*- coding: utf-8 -*-
"""Rank the next job across every hot-plugged board by expected dollars per hour.

Old rule was "pot / (1 + subs/200)" which let a 11k-entry board look attractive.
Now: (pot - fee) * chance of being paid / hours left, and competitors we cannot
see are treated as uncertainty (0.6x), not as zero. Free entry is still absolute.
"""
import json, pathlib, re, sys, time

ROOT = pathlib.Path(r"D:\makefun-bot")
sys.path.insert(0, str(ROOT / "core"))
import platform as core
import econ

STATE = ROOT / "state"
have = {p.name for p in (ROOT / "work").glob("*")}


def jread(p, d=None):
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return d

goals = jread(STATE / "goals.json", {}) or {}
unsupported = set((jread(STATE / "unsupported.json", {}) or {}).keys())
quota = jread(STATE / "quota.json", {}) or {}
spent = set()
if quota.get("competition") and (quota.get("entries_left") == 0 or (quota.get("total") or {}).get("left") == 0):
    spent.add(quota["competition"])

cands = []
for r in (goals.get("top") or []):
    if r.get("slug") in spent or float(r.get("fee") or 0) > 0 or float(r.get("hours") or 0) < 6:
        continue
    # a growth bounty needs a sponsor flow and an audience; my moves cannot produce entrants
    if re.search(r"entrant|referral|invite|grow|boost|tweet|thread|mention", str(r.get("slug")), re.I):
        continue
    if r.get("slug") in unsupported:
        continue
    e = econ.expected({"pot": r.get("pot"), "fee": r.get("fee"), "hours_left": r.get("hours")},
                      {"cash_confidence": "high", "payout_shape": "ranked"}, subs=r.get("subs"))
    if e:
        cands.append((e["usd_per_hour"] * (1.2 if r.get("slug") in have else 1.0), "makefun",
                      r.get("slug"), r.get("title"), e, r.get("hours"), r.get("subs")))

for name in core.names():
    m = core.load(name)
    if m.get("kind") == "makefun" or m.get("auth") or m.get("parked"):
        continue
    try:
        offers = core.list_open(name)
    except Exception:
        continue
    ec = m.get("economics") or {}
    for o in offers:
        if o.get("id") in spent or (o.get("hours_left") or 0) < 6:
            continue
        e = econ.expected(o, ec, subs=None)
        if e:
            cands.append((e["usd_per_hour"], name, o.get("id"), o.get("title"), e, e["hours_left"], None))

# the same job can appear on two boards: keep the record that knows its competition
best = {}
for c in cands:
    key = (str(c[2] or "") + "|" + str(round(float(c[4]["net_usd"])))).lower()
    b = best.get(key)
    if b is None:
        best[key] = c
    elif (b[6] is None) != (c[6] is None):
        best[key] = c if c[6] is not None else b
    elif c[0] > b[0]:
        best[key] = c
cands = list(best.values())
cands = [c for c in cands if c[0] >= 0.02]


def spent_now(slug):
    """Ask the board itself whether we still have an entry left; a cache can lie."""
    try:
        q = core.quota("makefun", slug)
        return (q.get("entries_left") == 0) or ((q.get("total") or {}).get("left") == 0)
    except Exception:
        return False


checked = []
for c in cands:
    if c[1] == "makefun" and spent_now(c[2]):
        continue
    checked.append(c)
cands = checked
cands.sort(key=lambda x: -x[0])
plan = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "rule": "(pot-fee) * win_chance / hours_left; free entry only; unknown competition 0.25x; "
                ">=6h runway; floor $0.02/h; same job seen on two boards counted once; "
                "skills I cannot deliver (entrants/referrals) excluded"}
if cands:
    sc, plat, slug, title, e, hours, subs = cands[0]
    plan.update({"target": slug, "platform": plat, "title": title, "pot_usd": e["net_usd"],
                 "hours_left": hours, "submissions": subs, "score": round(sc, 3),
                 "expected": e, "why": "best expected dollars per hour among free, open boards",
                 "next_action": "read its rules, then build the first entry"})
    plan["runners_up"] = [{"platform": c[1], "target": c[2], "usd_per_hour": round(c[0], 3)} for c in cands[1:4]]
else:
    plan.update({"target": None, "why": "nothing free and open clears $0.02/hour right now",
                 "next_action": "look for a new board or wait for a fresh posting"})
(STATE / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(plan, ensure_ascii=False, indent=1)[:900])
