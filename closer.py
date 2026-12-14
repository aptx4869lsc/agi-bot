"""验证闭环：agent 改完登记 watch，这里按时复核，没达标就把它重新叫起来。

只做三件事：读日志算指标、判定达标/超时、把没达标的塞回重开队列。
"""
import json
import os
import time

import agent as A
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
FIXLOG = STATE / "agent_fixes.jsonl"


def _log(ev, **kw):
    try:
        import state
        state.log(ev, **kw)
    except Exception:
        pass


def load():
    """同一 id 取最后一条记录。"""
    out = {}
    if not FIXLOG.exists():
        return out
    for l in FIXLOG.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(l)
        except Exception:
            continue
        out[r.get("id")] = r
    return out


def append(rec):
    with FIXLOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _reached(rec, cur):
    tgt = rec.get("target")
    if tgt is None:
        base = rec.get("baseline")
        if base is None:
            return False
        tgt = base + 0.1 if rec.get("direction") == "up" else max(0, base * 0.7)
    if rec.get("direction") == "up":
        return cur >= float(tgt)
    return cur <= float(tgt)


def sweep():
    recs = load()
    now = time.time()
    done, reopened, waiting = [], [], []
    for rid, r in recs.items():
        if r.get("status") != "watching":
            continue
        cur, n = A.metric(r.get("metric"), float(r.get("hours") or 6),
                          r.get("check"), r.get("event"))
        if cur is None:
            if now > float(r.get("deadline") or 0):
                r2 = dict(r, status="no_data", ended=time.strftime("%Y-%m-%dT%H:%M:%S+0800"),
                          note="窗口内没有样本，无法判定")
                append(r2)
                waiting.append(rid)
            continue
        if _reached(r, cur):
            r2 = dict(r, status="verified", now_value=cur, ended=time.strftime("%Y-%m-%dT%H:%M:%S+0800"))
            append(r2)
            _log("fix_verified", id=rid, metric=r.get("metric"), baseline=r.get("baseline"),
                 now=cur, target=r.get("target"))
            done.append(rid)
            continue
        if now > float(r.get("deadline") or 0):
            r2 = dict(r, status="regressed", now_value=cur, reopens=int(r.get("reopens") or 0) + 1,
                      ended=time.strftime("%Y-%m-%dT%H:%M:%S+0800"))
            append(r2)
            _log("fix_regressed", id=rid, metric=r.get("metric"), baseline=r.get("baseline"),
                 now=cur, target=r.get("target"), why=r.get("why"))
            reopened.append(r2)
            continue
        waiting.append(rid)

    if reopened:
        try:
            import state
            st = state.State()
            q = st.data.setdefault("agent_reopen", [])
            for r in reopened:
                q.append({"id": r["id"], "metric": r.get("metric"), "check": r.get("check"),
                          "baseline": r.get("baseline"), "now": r.get("now_value"),
                          "target": r.get("target"), "why": r.get("why")})
            st.save()
        except Exception:
            pass
    return {"verified": len(done), "regressed": len(reopened), "watching": len(waiting)}


if __name__ == "__main__":
    print(json.dumps(sweep(), ensure_ascii=False))
