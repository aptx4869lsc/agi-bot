"""通用决策脑：把「感知快照 + 画像规则」变成一个合法动作序列。

两层结构，保证不会因为模型抽风把机器带沟里：
  1) 规则层 policy_score()：确定性算出候选排序与硬闸（永远可用，不烧 token）
  2) 模型层 think()：在规则层给出的"允许动作集"里挑，输出 param_updates 也只能动白名单
任何非法输出都会被 contract.norm_action 降级成 idle，绝不执行未知动作。
"""

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import contract  # noqa: E402

# 允许自动调的参数：键 -> (类型, 下限, 上限)
PARAM_BOUNDS = {
    "min_pot_usd": ("float", 5.0, 500.0),
    "min_places": ("int", 5, 200),
    "min_hours_left": ("float", 0.5, 72.0),
    "max_actions_per_cycle": ("int", 1, 6),
    "max_concurrent_builds": ("int", 1, 4),
    "shots_repair": ("int", 0, 3),
    "frame_first": ("bool", None, None),
    "artifact_gate": ("enum", ("soft", "hard"), None),
    "rework_threshold": ("float", 0.0, 1.0),
}

SYSTEM = (
    "你是通用接单机器人的决策脑。只输出一个 JSON 对象，不要解释。\n"
    'schema: {"actions":[{"kind":"build_submit|sweep|repair|release_hold|observe|idle",'
    '"id":"<offer id 或 slug>","why":"<=60字"}],"notes":"<=120字","param_updates":{...}}\n'
    "规则：只能从 allowed_actions 里选；build_submit 的 id 必须出现在 offers 里；"
    "不确定就给 idle。不要发明新动作。"
)


def _clip(s, n=60):
    s = str(s or "").replace("\n", " ")
    return s[:n]


def policy_score(offer, profile):
    """确定性打分：奖金/名额/竞争/时长；返回 (score, blocked_reason)。"""
    p = profile.get("rules") or {}
    if offer["fee_usd"] > float(p.get("max_fee_usd", 0.0)):
        return -1.0, "fee"
    if offer["pot_usd"] < float(p.get("min_pot_usd", 20.0)):
        return -1.0, "pot_low"
    if offer["places"] < int(p.get("min_places", 10)):
        return -1.0, "places_low"
    if offer["hours_left"] < float(p.get("min_hours_left", 1.0)):
        return -1.0, "deadline_close"
    if offer["kind"] in (p.get("blocked_kinds") or []):
        return -1.0, "kind_blocked"
    crowd = offer["entries"] / float(max(1, offer["places"]))
    if crowd > float(p.get("max_crowd_per_place", 8.0)):  # 万人坑：名额 10、条目 7 万，概率上不可能进头部
        return -1.0, "crowded"
    entries = max(1, offer["entries"])
    density = offer["places"] / float(entries)          # 名额/竞争者
    payoff = offer["pot_usd"] / float(offer["places"])  # 每名额奖金
    score = payoff * (1.0 + 0.35 * min(density, 3.0)) + 0.05 * min(offer["hours_left"], 48.0)
    return round(score, 3), None


def rank_offers(facts, profile):
    rows = []
    for o in facts["offers"]:
        s, why = policy_score(o, profile)
        rows.append({"offer": o, "score": s, "blocked": why})
    rows.sort(key=lambda r: -r["score"])
    return rows


def heuristic_actions(facts, profile, memory):
    """不需要模型也能跑的最小闭环决策。"""
    acts = []
    holds = set(facts.get("holds") or [])
    rows = [r for r in rank_offers(facts, profile) if r["blocked"] is None]
    known_holds_bad = set((memory.get("blacklist") or {}).keys())

    max_a = int((profile.get("params") or {}).get("max_actions_per_cycle", 2))
    for r in rows:
        o = r["offer"]
        if o["id"] in holds or o["id"] in known_holds_bad:
            continue
        acts.append({"kind": "build_submit", "id": o["id"],
                     "why": "score=%.2f pot=%.0f/%d places/%d entries" % (
                         r["score"], o["pot_usd"], o["places"], o["entries"])})
        if len(acts) >= max_a:
            break

    # 回收永远做：判分结果必须回到决策里，否则是假闭环
    acts.append({"kind": "sweep", "why": "cycle_always"})

    # 低胜率→修，而不是换新单硬撞
    th = float((profile.get("params") or {}).get("rework_threshold", 0.6))
    bad = [e for e in facts["entries"]
           if (e["valid"] == 0 or e["win_rate"] < th) and e.get("open", True)]
    if bad:
        e = bad[0]
        acts.append({"kind": "repair", "id": e["ref"] or e["id"],
                     "why": "valid=%d win=%.3f" % (e["valid"], e["win_rate"])})
    if not rows:
        acts.append({"kind": "observe", "why": "no_qualified_offer"})
    return acts


def _facts_brief(facts, profile, memory, limit=24):
    rows = rank_offers(facts, profile)
    brief = {
        "site": facts["site"],
        "budget": facts["budget"],
        "offers": [{"id": r["offer"]["id"][:48], "pot": r["offer"]["pot_usd"],
                    "places": r["offer"]["places"], "entries": r["offer"]["entries"],
                    "h": round(r["offer"]["hours_left"], 1), "kind": r["offer"]["kind"],
                    "score": r["score"], "blocked": r["blocked"]}
                   for r in rows[:limit]],
        "entries": [{"ref": e["ref"][:40], "valid": e["valid"], "open": e.get("open", True),
                     "win": round(e["win_rate"], 3), "reasons": e["reasons"][:4]}
                    for e in facts["entries"][:6]],
        "holds": facts["holds"][:12],
        "blacklist": list((memory.get("blacklist") or {}).keys())[:8],
        "incidents": facts["incidents"][:5],
    }
    return brief


def think(facts, profile, memory, allow_control=True):
    """返回 (actions, notes, param_updates)。模型不可用则退回规则层。"""
    base = heuristic_actions(facts, profile, memory)
    if not allow_control:
        base = [a for a in base if a["kind"] in ("sweep", "repair", "observe")]
    try:
        import config as cfgmod
        from teleai import TeleAI
        llm = TeleAI(cfgmod.load()["teleai"])
        payload = json.dumps({
            "profile": profile.get("name"),
            "rules": profile.get("rules"),
            "params": profile.get("params"),
            "facts": _facts_brief(facts, profile, memory),
            "heuristic": base,
            "allowed_actions": sorted(set(a["kind"] for a in base) | {"idle", "observe"}),
        }, ensure_ascii=False)
        out = llm.json([{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": payload}],
                       max_tokens=700, temperature=0.2, tag="brain")
        if not isinstance(out, dict):
            raise ValueError("non-dict")
        acts = out.get("actions") or []
        ids = set(o["id"] for o in facts["offers"])
        norm = [contract.norm_action(a, ids) for a in acts][:6]
        if not allow_control:
            norm = [a for a in norm if a["kind"] in ("sweep", "repair", "observe", "idle")]
        if not norm:
            raise ValueError("empty")
        # 强制项：回收(sweep)与修复(repair)不能被模型丢掉，否则闭环就断在"感知"这一端
        must = [a for a in base if a["kind"] == "sweep"] + [a for a in base if a["kind"] == "repair"][:1]
        for m in must:
            if not any(x["kind"] == m["kind"] for x in norm):
                norm.insert(0, m)
        return norm[:6], _clip(out.get("notes"), 160), (out.get("param_updates") or {})
    except Exception as e:  # noqa: BLE001
        return base, "heuristic_fallback:%s" % _clip(e, 80), {}


def clamp_params(profile, updates):
    """只允许白名单键，且强制夹在安全区间。返回 (applied, rejected)。"""
    applied, rejected = {}, {}
    params = profile.setdefault("params", {})
    for k, v in (updates or {}).items():
        spec = PARAM_BOUNDS.get(k)
        if not spec:
            rejected[k] = "not_whitelisted"
            continue
        kind, lo, hi = spec
        try:
            if kind == "bool":
                nv = bool(v) if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes")
            elif kind == "enum":
                nv = v if v in lo else params.get(k)
                if nv is None:
                    rejected[k] = "bad_enum"
                    continue
            elif kind == "int":
                nv = max(lo, min(hi, int(v)))
            else:
                nv = max(float(lo), min(float(hi), float(v)))
        except Exception:  # noqa: BLE001
            rejected[k] = "bad_value"
            continue
        if params.get(k) == nv:
            continue
        params[k] = nv
        applied[k] = nv
    return applied, rejected
