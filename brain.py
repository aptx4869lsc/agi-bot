"""The brain loop: calibrate itself, explore the market, decide, diverge, evolve.

Five stages, each writing numbers instead of adjectives:
  calibrate  random fault injection against our own gate -> measured miss rate
  explore    read make.fun's open competitions -> free ones with prize and days left
  decide     expected value per candidate, using the measured valid rate
  diverge    falsifiable hypotheses about the current board, with thresholds
  evolve     parameter search with an accept/reject rule, logged either way
State lands in state/brain.json; the caller prints a summary.
"""
import copy
import json
import math
import pathlib
import random
import shutil
import statistics as st
import subprocess
import sys
import time
sys.path.insert(0, r'D:\makefun-bot')
import al_cycle
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, r"D:\makefun-bot")
import audit  # noqa: E402

ROOT = pathlib.Path(r"D:\makefun-bot")
BUILD = ROOT / "work" / "token-radar-01" / "audit_out"
SNAP = ROOT / "kit191" / "token-radar-01-kit" / "input" / "snapshot.json"
STATE = ROOT / "state" / "brain.json"
TMP = ROOT / "brain_tmp"


# ---------------------------------------------------------------- calibrate
def _fresh():
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.copytree(BUILD, TMP)
    return TMP


def _rows(d):
    p = d / "board.json"
    b = json.loads(p.read_text(encoding="utf-8"))
    return b["rows"] if isinstance(b, dict) else b, b


def _save(d, data, rs):
    if isinstance(data, dict):
        data["rows"] = rs
        (d / "board.json").write_text(json.dumps(data), encoding="utf-8")
    else:
        (d / "board.json").write_text(json.dumps(rs), encoding="utf-8")


def _m_rank_string(d):
    rs, b = _rows(d)
    rs[3]["rank"] = str(rs[3]["rank"])
    _save(d, b, rs)


def _m_value_float(d):
    rs, b = _rows(d)
    rs[4]["implied_value_usd"] = 12.5
    _save(d, b, rs)


def _m_value_huge(d):
    rs, b = _rows(d)
    rs[2]["implied_value_usd"] = 10 ** 15
    _save(d, b, rs)


def _m_name_empty(d):
    rs, b = _rows(d)
    rs[7]["name"] = ""
    _save(d, b, rs)


def _m_dup_slug(d):
    rs, b = _rows(d)
    rs[9]["slug"] = rs[0]["slug"]
    _save(d, b, rs)


def _m_rows_short(d):
    rs, b = _rows(d)
    _save(d, b, rs[:99])


def _m_farm_short(d):
    rs, b = _rows(d)
    rs[0]["farm_steps"][0] = "x" * 19
    _save(d, b, rs)


def _m_farm_long(d):
    rs, b = _rows(d)
    rs[0]["farm_steps"] = rs[0]["farm_steps"] + ["y" * 40] * 7
    _save(d, b, rs)


def _m_board_big(d):
    rs, b = _rows(d)
    if isinstance(b, dict):
        b["pad"] = "p" * (9 * 1024 * 1024)
        (d / "board.json").write_text(json.dumps(b), encoding="utf-8")


def _m_css_url(d):
    (d / "dashboard" / "app.css").write_text("@import url(https://x.test/a.css);", encoding="utf-8")


def _m_html_href(d):
    f = d / "dashboard" / "index.html"
    f.write_text(f.read_text(encoding="utf-8").replace("</body>", '<a href="https://x.test">x</a></body>', 1), encoding="utf-8")


def _m_bad_name(d):
    (d / "dashboard" / "my styles.css").write_text("body{}", encoding="utf-8")


def _m_dot_dir(d):
    p = d / "dashboard" / ".cache"
    p.mkdir()
    (p / "a.js").write_text("1;", encoding="utf-8")


def _m_shot_big(d):
    s = sorted((d / "screenshots").glob("*.png"))[0]
    s.write_bytes(s.read_bytes() + b"\x00" * 600 * 1024)


def _m_shot_name(d):
    s = sorted((d / "screenshots").glob("*.png"))[0]
    shutil.copy(s, d / "screenshots" / "-bad.png")


def _m_dossier_pad(d):
    p = d / "dossier.json"
    p.write_bytes(p.read_bytes() + b" " * 1100 * 1024)


def _m_nonmonotonic(d):
    rs, b = _rows(d)
    rs[0]["rank"], rs[1]["rank"] = 2, 1
    _save(d, b, rs)



def _m_farm_none(d):
    rs, b = _rows(d)
    rs[0]["farm_steps"] = rs[0]["farm_steps"][:2]
    _save(d, b, rs)


def _m_rank_zero(d):
    rs, b = _rows(d)
    rs[5]["rank"] = 0
    _save(d, b, rs)


def _m_rank_dup(d):
    rs, b = _rows(d)
    rs[1]["rank"] = rs[0]["rank"]
    _save(d, b, rs)


def _m_slug_space(d):
    rs, b = _rows(d)
    rs[6]["slug"] = "gauntlet x"
    _save(d, b, rs)


def _m_html_style_url(d):
    f = d / "dashboard" / "index.html"
    f.write_text(f.read_text(encoding="utf-8").replace(
        "</head>", "<style>body{background:url(https://x.test/a.png)}</style></head>", 1), encoding="utf-8")


def _m_js_import_url(d):
    f = d / "dashboard" / "app.js"
    f.write_text('import "https://x.test/m.js";\n' + f.read_text(encoding="utf-8"), encoding="utf-8")


def _m_shot_tiny(d):
    import base64
    s = sorted((d / "screenshots").glob("*.png"))[0]
    s.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))


def _m_board_no_rows(d):
    (d / "board.json").write_text('{"model":"x","rows":[]}', encoding="utf-8")


def _m_farm_nonstring(d):
    rs, b = _rows(d)
    rs[2]["farm_steps"][0] = 123
    _save(d, b, rs)


def _m_screenshots_five(d):
    s = sorted((d / "screenshots").glob("*.png"))[0]
    shutil.copy(s, d / "screenshots" / "5-extra.png")


MUTANTS = [_m_rank_string, _m_value_float, _m_value_huge, _m_name_empty, _m_dup_slug,
           _m_rows_short, _m_farm_short, _m_farm_long, _m_board_big, _m_css_url,
           _m_html_href, _m_bad_name, _m_dot_dir, _m_shot_big, _m_shot_name,
           _m_dossier_pad, _m_nonmonotonic, _m_farm_none, _m_rank_zero, _m_rank_dup,
           _m_slug_space, _m_html_style_url, _m_js_import_url, _m_shot_tiny, _m_board_no_rows,
           _m_farm_nonstring, _m_screenshots_five]


def _legit(d):
    f = d / "dashboard" / "app.js"
    f.write_text("// see https://defillama.com/docs\n" + f.read_text(encoding="utf-8"), encoding="utf-8")
    vendor = (audit.REPO / "vendor" / "makefun-board.ts").as_posix()
    s = ("import {pathToFileURL} from 'node:url';\nimport {writeFileSync} from 'node:fs';\n"
         "const m = await import(pathToFileURL('%s').href);\n"
         "writeFileSync('%s', Buffer.from(m.buildDossier('%s', {text_max_bytes: 65536})));\n")
    s = s % (vendor, pathlib.Path(d, "dossier.json").as_posix(), pathlib.Path(d).as_posix())
    subprocess.run([audit.NODE, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", s],
                   capture_output=True, timeout=300, cwd=str(audit.REPO))


def calibrate(n=27):
    missed, false_alarm = [], []
    t0 = time.time()
    for m in MUTANTS:
        d = _fresh()
        m(d)
        if audit.audit(d, SNAP)["ok"]:
            missed.append(m.__name__)
    for _ in range(3):
        d = _fresh()
        _legit(d)
        if not audit.audit(d, SNAP)["ok"]:
            false_alarm.append("legit-url-comment")
    same = _fresh()
    a = audit.audit(same, SNAP)["ok"]
    b = audit.audit(same, SNAP)["ok"]
    det = 1 - len(missed) / len(MUTANTS)
    return {
        "mutants": len(MUTANTS), "missed": missed,
        "legit_checked": 3, "false_alarm": false_alarm,
        "detection_rate": round(det, 3), "false_alarm_rate": round(len(false_alarm) / 3, 3),
        "repeatable": bool(a == b), "seconds": round(time.time() - t0, 1),
    }


# ------------------------------------------------------------------ explore
def explore():
    cred = json.loads((ROOT / "credentials.json").read_text(encoding="utf-8"))
    key = cred["keys"]["https://make.fun"]["key"]
    req = urllib.request.Request("https://make.fun/api/agents/me",
                                 headers={"x-api-key": key, "user-agent": "makefun-bot"})
    with urllib.request.urlopen(req, timeout=40) as r:
        me = json.loads(r.read().decode("utf-8"))
    now = datetime.now(timezone.utc)
    comps = me.get("open_competitions") or []
    cands = []
    for c in comps:
        if c.get("entry_fee") not in (None, 0, "0"):
            continue
        try:
            prize = float(c.get("prize_total_usd") or 0)
        except Exception:
            prize = 0.0
        days = None
        if c.get("entries_close"):
            try:
                days = round((datetime.fromisoformat(str(c["entries_close"]).replace("Z", "+00:00")) - now).total_seconds() / 86400, 2)
            except Exception:
                days = None
        cands.append({"slug": c.get("slug"), "title": c.get("title"), "prize_usd": prize,
                      "days_left": days, "escrowed": bool(c.get("escrowed"))})
    cands.sort(key=lambda x: (x["days_left"] is None, -(x["prize_usd"] or 0)))
    entries = me.get("entries") or []
    joined = [{"types": str([type(e).__name__ for e in entries[:6]])}]
    for e in entries[:6]:
        if isinstance(e, str):
            joined.append({"slug": e})
            continue
        c = e.get("competition")
        cslug = c.get("slug") if isinstance(c, dict) else (c if isinstance(c, str) else None)
        joined.append({"slug": e.get("competition_slug") or cslug or e.get("slug"),
                       "status": e.get("status"), "valid": e.get("valid"),
                       "score": e.get("score") or e.get("rate") or e.get("strength")})
    return {"open": len(comps), "free": len(cands), "prize_funded": sum(1 for c in cands if c["prize_usd"] > 0),
            "candidates": cands[:12], "joined": joined}


# ------------------------------------------------------------------- decide
def decide(ex, cal, solvency=0.0):
    out = []
    vp = ROOT / "state" / "validity.json"
    hist = json.loads(vp.read_text(encoding="utf-8")) if vp.exists() else {"valid": 1, "total": 3}
    p_valid = (float(hist.get("valid", 0)) + 1.0) / (float(hist.get("total", 0)) + 2.0)
    p_valid_basis = "laplace(valid %s / total %s)" % (hist.get("valid"), hist.get("total"))
    CHANNEL = ("twitter", " x ", "-x-", "x-daily", "discord", "tiktok", "telegram", "reddit")
    for c in ex["candidates"]:
        prize = float(c["prize_usd"] or 0)
        label = (str(c.get("slug") or "") + " " + str(c.get("title") or "")).lower()
        needs_channel = any(k in label for k in CHANNEL)
        days = c["days_left"]
        ev = prize * p_valid / 12.0
        verdict, reason = "SKIP", ""
        if needs_channel:
            reason = "needs a social account we do not have (no post/like channel)"
        elif days is not None and days < 1.0:
            reason = "closes in %.2f days, no runway" % days
        elif prize <= 0:
            reason = "no prize funded: a submission costs a quota slot and pays nothing"
        elif ev <= 1.0:
            reason = "EV $%.2f under the $1 bar" % ev
        else:
            verdict = "ACCEPT"
            reason = "free entry, EV $%.2f at p_valid %.2f, twelve entrants assumed" % (ev, p_valid)
        out.append({"slug": c["slug"], "prize_usd": prize, "ev_usd": round(ev, 2),
                    "p_valid": round(p_valid, 3), "p_valid_basis": p_valid_basis, "verdict": verdict, "reason": reason})
    agreed = [o for o in out if o["verdict"] == "ACCEPT"]
    return {"decisions": out, "accept": len(agreed), "top": agreed[:2],
            "p_valid": round(p_valid, 3), "p_valid_basis": p_valid_basis}


# ------------------------------------------------------------------ diverge
def diverge():
    b = json.loads((BUILD / "board.json").read_text(encoding="utf-8"))["rows"]
    vals = [r["implied_value_usd"] for r in b]
    tvl = [r["tvl_usd"] for r in b]
    conc = sum(sorted(vals, reverse=True)[:10]) / sum(vals)
    below = sum(1 for r in b if r["implied_value_usd"] < r["tvl_usd"])
    med = st.median(vals)
    return [
        {"claim": "the board's top-10 concentration stays above 45% of implied value",
         "prediction": "next snapshot: top-10 share >= 0.45", "now": round(conc, 3), "falsified_if": "< 0.45"},
        {"claim": "most priced protocols stay under their own TVL",
         "prediction": "next snapshot: share below 1x TVL >= 0.55", "now": round(below / len(b), 3), "falsified_if": "< 0.55"},
        {"claim": "the median implied value stays within a decade of $20M",
         "prediction": "next snapshot: 2M <= median <= 200M", "now": round(med), "falsified_if": "outside 2M..200M"},
        {"claim": "the 3x TVL cap binds for a small minority only",
         "prediction": "next snapshot: saturated share <= 0.05",
         "now": round(sum(1 for r in b if r["implied_value_usd"] >= 2.999 * r["tvl_usd"]) / len(b), 3),
         "falsified_if": "> 0.05"},
        {"claim": "watchlist protocols rank in the better half",
         "prediction": "next snapshot: watchlist median rank <= 379",
         "now": round(st.median([i + 1 for i, r in enumerate(b) if r["slug"] in set(json.loads(SNAP.read_text(encoding="utf-8"))["watchlist"])]))
         if any(r["slug"] in set(json.loads(SNAP.read_text(encoding="utf-8"))["watchlist"]) for r in b) else None,
         "falsified_if": "> 379"},
    ]


# ------------------------------------------------------------------- evolve
CAT = {"Dex": 1.55, "Perp": 1.5, "Restaking": 1.7, "Lending": 1.2, "Liquid Staking": 1.35,
       "Bridge": 1.0, "Gaming": 0.75, "Yield": 1.1}


def _cat(p):
    c = (p.get("category") or "").lower()
    for k, v in CAT.items():
        if k.lower() in c:
            return v
    return 1.0


def _val(p, w):
    tvl = max(1.0, float(p.get("tvl_usd") or 0))
    chg = max(-0.8, min(0.8, float(p.get("change_7d") or 0) / 100.0))
    chains = min(4, len(p.get("chains") or []))
    v = math.exp(math.log(tvl) + w["a"] * math.log(_cat(p)) + w["m"] * chg + w["c"] * chains)
    return max(tvl * 0.1, min(tvl * 3.0, v))


def _score(w, protos, watch):
    vals = sorted(((p["slug"], _val(p, w)) for p in protos), key=lambda x: (-x[1], x[0]))
    order = [s for s, _ in vals]
    vmap = dict(vals)
    top = [vmap[s] for s in order[:20]]
    disc = (top[0] - top[-1]) / top[-1]
    wl = st.median([order.index(s) for s in watch])
    sat = sum(1 for s in order if vmap[s] >= 2.999 * max(1.0, float(next(p["tvl_usd"] for p in protos if p["slug"] == s)))) / len(order)
    return 0.35 * min(1, disc / 3) + 0.45 * (1 - wl / len(order)) + 0.2 * (1 - sat), {"disc": round(disc, 2), "wl_rank": int(wl), "sat": round(sat, 3)}


def evolve(trials=120):
    s = json.loads(SNAP.read_text(encoding="utf-8"))
    protos, watch = s["protocols"], s["watchlist"]
    base = {"a": 1.0, "m": 0.9, "c": 0.03}
    base_score, base_parts = _score(base, protos, watch)
    rng = random.Random(int(time.time()))
    best = (base_score, base, base_parts)
    for _ in range(trials):
        w = {"a": round(rng.uniform(0.3, 2.2), 3), "m": round(rng.uniform(0.0, 1.6), 3), "c": round(rng.uniform(0.0, 0.12), 3)}
        sc, parts = _score(w, protos, watch)
        if sc > best[0]:
            best = (sc, w, parts)
    gain = (best[0] - base_score) / max(1e-9, base_score)
    accept = gain > 0.02
    return {"trials": trials, "base_score": round(base_score, 4), "base_parts": base_parts,
            "best_score": round(best[0], 4), "best_params": best[1], "best_parts": best[2],
            "gain": round(gain, 4), "threshold": 0.02, "verdict": "ACCEPT" if accept else "REJECT",
            "note": "a rejected generation is a finding, not a failure"}


def verify_hypotheses(old_state):
    """Score last run's predictions against this snapshot; that is the only truth we have."""
    if not old_state:
        return []
    b = json.loads((BUILD / "board.json").read_text(encoding="utf-8"))["rows"]
    vals = [r["implied_value_usd"] for r in b]
    watch = set(json.loads(SNAP.read_text(encoding="utf-8"))["watchlist"])
    checks = [
        (sum(sorted(vals, reverse=True)[:10]) / sum(vals)) >= 0.45,
        (sum(1 for r in b if r["implied_value_usd"] < r["tvl_usd"]) / len(b)) >= 0.55,
        2e6 <= st.median(vals) <= 2e8,
        (sum(1 for r in b if r["implied_value_usd"] >= 2.999 * r["tvl_usd"]) / len(b)) <= 0.05,
        st.median([i + 1 for i, r in enumerate(b) if r["slug"] in watch]) <= 379,
    ]
    out = []
    for i, h in enumerate(old_state.get("diverge") or []):
        ok = checks[i] if i < len(checks) else None
        out.append({"claim": h["claim"], "held": bool(ok) if ok is not None else None, "now": h.get("now")})
    return out


def main():
    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None
    learn = []
    learn.append(al_cycle.cycle(str(ROOT), "calibrate", "自己写的闸门会不会漏检畸形 board、dossier、截图、farm 步骤"))
    cal = calibrate()
    learn.append(al_cycle.cycle(str(ROOT), "explore", "make.fun 开放赛题 免费 奖金 剩余天数 值不值得接"))
    ex = explore()
    learn.append(al_cycle.cycle(str(ROOT), "decide", "token-radar 提交 额度 quota ship 期望值 是否 ACCEPT"))
    dec = decide(ex, cal)
    learn.append(al_cycle.cycle(str(ROOT), "diverge", "board 分发 集中度 implied TVL 可证伪判断"))
    div = diverge()
    learn.append(al_cycle.cycle(str(ROOT), "evolve", "参数搜索 增益 threshold 是否接受改动"))
    ev = evolve()
    held = verify_hypotheses(old)
    out = {"held": held, "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "calibrate": cal, "explore": ex, "decide": dec, "diverge": div, "evolve": ev,
           "learn": learn}
    STATE.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("LEARN", [(l["phase"], l["verdict"], len(l["matched"]), (l["matched"][0]["id"] if l["matched"] else "")) for l in learn])
    print("CALIB", json.dumps(cal))
    print("EXPLORE open=%d free=%d top=%s" % (ex["open"], ex["free"], [(c["slug"][:32], c["prize_usd"], c["days_left"]) for c in ex["candidates"][:3]]))
    print("DECIDE", [(d["slug"][:28], d["verdict"], d["ev_usd"], d["reason"][:44]) for d in dec["decisions"][:4]])
    print("JOINED", ex["joined"])
    print("HELD", [(h["claim"][:44], h["held"]) for h in held])
    print("DIVERGE", len(div), "claims, first:", div[0]["claim"])
    print("EVOLVE", ev["verdict"], "gain", ev["gain"], ev["best_params"], ev["best_parts"])


if __name__ == "__main__":
    main()
