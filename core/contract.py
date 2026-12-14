"""通用数据契约：任何站点/任务只要产出这几个字典，核心大脑就能驱动。

Offer  一次可接的任务
  {"id","title","pot_usd","places","entries","hours_left","fee_usd","kind","raw"}
Entry  我方已投的条目（用于回收）
  {"id","ref","valid","win_rate","rank","reasons"}
Facts  一次感知快照
  {"site","offers":[...],"entries":[...],"budget":{...},"holds":[...],"incidents":[...]}
Action 一个决策动作
  {"kind":"build_submit"|"sweep"|"repair"|"release_hold"|"observe"|"idle", ...}
"""

import time


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def norm_offer(d):
    o = {
        "id": str(d.get("id") or d.get("slug") or ""),
        "title": str(d.get("title") or d.get("id") or "")[:120],
        "pot_usd": float(d.get("pot_usd") or 0),
        "places": int(d.get("places") or 0),
        "entries": int(d.get("entries") or 0),
        "hours_left": float(d.get("hours_left") or 0),
        "fee_usd": float(d.get("fee_usd") or 0),
        "kind": str(d.get("kind") or "unknown"),
        "raw": d.get("raw") or {},
    }
    return o


def norm_entry(d):
    return {
        "id": str(d.get("id") or ""),
        "ref": str(d.get("ref") or ""),
        "valid": int(d.get("valid") or 0),
        "win_rate": float(d.get("win_rate") or 0.0),
        "rank": int(d.get("rank") or 0),
        "reasons": list(d.get("reasons") or []),
        "open": bool(d.get("open", True)),  # 赛事还开着才值得返修
    }


def norm_facts(d):
    return {
        "site": str(d.get("site") or "unknown"),
        "t": now(),
        "offers": [norm_offer(x) for x in (d.get("offers") or [])][:200],
        "entries": [norm_entry(x) for x in (d.get("entries") or [])][:100],
        "budget": dict(d.get("budget") or {}),
        "holds": [str(x) for x in (d.get("holds") or [])][:200],
        "incidents": [str(x) for x in (d.get("incidents") or [])][:50],
    }


ACTION_KINDS = {"build_submit", "sweep", "repair", "release_hold", "observe", "idle"}


def norm_action(a, offer_ids=None):
    """把模型/规则给出的动作收敛到合法集合；非法一律降级为 idle。"""
    if not isinstance(a, dict):
        return {"kind": "idle", "why": "not_a_dict"}
    k = str(a.get("kind") or "").strip()
    if k not in ACTION_KINDS:
        return {"kind": "idle", "why": "unknown_kind:%s" % k[:20]}
    out = {"kind": k, "why": str(a.get("why") or "")[:160]}
    if k in ("build_submit", "repair"):
        oid = str(a.get("id") or "")
        if not oid:
            return {"kind": "idle", "why": "missing_id"}
        # 只有"新接单"必须在当前 offer 池里；repair 指向的是历史条目（赛事可能已关闭）
        if k == "build_submit" and offer_ids is not None and oid not in offer_ids \
                and not a.get("allow_unknown"):
            return {"kind": "idle", "why": "id_not_in_offers:%s" % oid[:40]}
        out["id"] = oid
    return out
