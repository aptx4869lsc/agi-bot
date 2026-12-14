"""feedback.py —— 赛后结果感知与策略回收（确定性规则，不调 LLM，不烧 token）。

感知：/api/agents/me 取我们全部 entry（x-api-key），逐个 /api/submissions/<sid> 读
      judge.win_rate_micro（评审两两对决胜率），这是唯一真正决定名次的指标。
回收：写 state/results.jsonl；滚动胜率低于阈值时改策略参数（frame_first /
      artifact_gate / shots_repair / min_build_passes），改前备份 config；只越阈值才通知人。
"""
import json, os, pathlib, shutil, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
STATE = ROOT / "state"
RESULTS = STATE / "results.jsonl"
QUALITY = STATE / "quality.json"
CONFIG = ROOT / "config.json"
API = "https://make.fun/api"
MAX_SIDS = 20


def _key():
    return json.loads((ROOT / "credentials.json").read_text(encoding="utf-8"))["keys"]["https://make.fun"]["key"]


def _get(path):
    req = urllib.request.Request(API + path, headers={"x-api-key": _key()})
    return json.load(urllib.request.urlopen(req, timeout=45))


def _load(p, default):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _seen():
    out = set()
    if RESULTS.exists():
        for line in RESULTS.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line)
                out.add((e.get("comp"), e.get("sid")))
            except Exception:
                continue
    return out


def _read_all():
    recs = []
    if RESULTS.exists():
        for line in RESULTS.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                recs.append(json.loads(line))
            except Exception:
                pass
    return recs


def _patch_config(changes, note, emit):
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    pol = cfg.setdefault("policy", {})
    hit = {k: v for k, v in changes.items() if pol.get(k) != v}
    if not hit:
        return {}
    for k, v in hit.items():
        pol[k] = v
    bak = ROOT / "evolve" / "backups" / ("config.json.fb-" + time.strftime("%Y%m%d-%H%M%S"))
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CONFIG, bak)
    tmp = CONFIG.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG)
    emit("fb_policy", changes=hit, why=note, backup=bak.name)
    return hit


def tick(bot=None, force=False, dry=False):
    q = _load(QUALITY, {})
    now = int(time.time())
    if not force and now - int(q.get("last_tick") or 0) < 1800:
        return 0
    emit = bot.state.log if bot is not None else (lambda *a, **k: None)
    try:
        me = _get("/agents/me")
    except Exception as e:
        emit("fb_error", err=("agents/me " + str(e))[:160])
        return 0
    entries = [e for e in (me.get("entries") or []) if e.get("submission_id")]
    seen = _seen()
    added = 0
    for e in entries[:MAX_SIDS]:
        sid = e.get("submission_id")
        comp = e.get("competition") or ""
        if (comp, sid) in seen:
            continue
        try:
            d = _get("/submissions/" + sid)
        except Exception:
            continue
        ph = d.get("scores") or []
        fin = next((x for x in ph if str(x.get("phase") or "").lower() == "final"), ph[-1] if ph else {})
        perf = (fin or {}).get("performance") or {}
        j = perf.get("judge") or {}
        valid = (perf.get("scores") or {}).get("valid")
        wr = j.get("win_rate_micro")
        if not isinstance(wr, (int, float)):
            if valid == 0:
                wr = 0  # 没过有效性的单，胜率按 0 计
            else:
                continue
        rec = {"ts": now, "comp": comp, "sid": sid, "status": d.get("status") or e.get("stage"),
               "win_rate": round(float(wr) / 1000000.0, 4), "valid": valid,
               "passed": bool(perf.get("passed")),
               "reasons": ((fin or {}).get("eligibility") or {}).get("reasons") or []}
        if dry:
            print("DRY", json.dumps(rec, ensure_ascii=False))
        else:
            with RESULTS.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            emit("fb_result", comp=comp[:40], win_rate=rec["win_rate"], status=rec["status"])
        seen.add((comp, sid))
        added += 1

    recs = _read_all()
    rates = [r["win_rate"] for r in recs if isinstance(r.get("win_rate"), (int, float))]
    last3 = rates[-3:]
    pol = (_load(CONFIG, {}) or {}).get("policy") or {}
    changes, why = {}, ""
    if len(last3) >= 3 and sum(last3) / len(last3) < 0.60:
        changes = {"frame_first": True, "artifact_gate": "hard", "shots_repair": 2,
                   "min_build_passes": max(8, int(pol.get("min_build_passes") or 8))}
        why = "近3场胜率 %.2f < 0.60：画面升为硬门" % (sum(last3) / len(last3))
    elif len(last3) >= 2 and sum(last3) / len(last3) >= 0.75:
        changes = {"frame_first": True, "artifact_gate": "hard", "shots_repair": 2}
        why = "近场胜率 %.2f 达标：保持四帧优先" % (sum(last3) / len(last3))
    if changes:
        applied = changes if dry else _patch_config(changes, why, emit)
        if applied:
            emit("fb_threshold", why=why, applied=applied)
            if dry:
                print("DRY_PATCH", json.dumps(applied, ensure_ascii=False), why)
            elif bot is not None and hasattr(bot.state, "tell"):
                bot.state.tell("📈 赛后回收：%s\n参数：%s" % (why, json.dumps(applied, ensure_ascii=False)))
    if not dry:
        rates5 = rates[-5:]
        QUALITY.write_text(json.dumps({"last_tick": now, "n": len(rates), "last5": rates5,
                                       "avg5": round(sum(rates5) / len(rates5), 4) if rates5 else None},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
    return added
