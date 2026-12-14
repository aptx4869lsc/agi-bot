"""al_cycle.py — 每次思考都调一次主动学习。

brain.py 的每个阶段在动手前调用 cycle()：把当前阶段的问题文本当查询，
在 state/methods.json 里做关键词打分，给出「可复用/需重验/无可用」三种结论，
并把这一次调用写进 logs/learn.log（可数、可审计）。

对外只有两个函数：
  cycle(root, phase, context) -> dict   记录并返回本次匹配结果
  guard(text) -> str                    任何外部检索前必须过它（脱敏）
"""
import json, pathlib, re, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import active_learning as al

ALIAS = {
 "未发币": "pre-token", "未发行": "pre-token", "没发币": "pre-token", "待发": "pre-token",
 "已发币": "trading", "已发行": "trading", "在交易": "trading",
 "闸门": "gate rules", "校验": "gate check", "合规": "gate", "规则": "rules",
 "裁判": "judge", "评审": "judge",
 "额度": "quota", "次数": "quota", "五次": "5 次", "重置": "reset", "恢复": "reset utc",
 "估值": "value implied", "推导": "derive value_parts", "乘子": "mult multiplier", "市值": "mcap",
 "提交": "submit ship", "推送": "push", "远端": "remote origin", "同步": "sync",
 "截图": "screenshot shot", "尺寸": "size", "长边": "1440 long", "短边": "800 short", "像素": "1440 size",
 "成本": "cost gas", "耗时": "time duration", "花费": "cost", "步骤": "steps",
 "断": "lost connection", "掉线": "lost connection", "重试": "retry", "传输": "scp",
 "重建": "rebuild builddossier", "比对": "hash byte", "仪表盘": "dashboard",
}

STOP = set("的 了 和 与 是 在 把 对 从 到 用 让 就 不 也 有 会 要 这 那 个 我 你 他 the a an and or of to in on for with is are be it this that".split())


def tokens(s, alias=True):
    s = str(s).lower()
    if alias:
        for k, v in ALIAS.items():
            if k in s:
                s += " " + v
    return [w for w in re.findall(r"[A-Za-z0-9_\-]+|[\u4e00-\u9fa5]{2,}", s)
            if w not in STOP and len(w) > 1]


def score(method, q):
    body = " ".join([str(method.get(k, "")) for k in ("name", "problem", "usage", "limits")])
    mt, qt = set(tokens(body)), set(tokens(q))
    inter = mt & qt
    if not inter or not qt:
        return 0.0
    return len(inter) / (len(qt) ** 0.5 + 1e-9)


def signature_hit(method, q):
    """仅当查询里出现该方法自己声明的高辨识度词才自动复用；关键词打分只用来生成提示。"""
    sig = [s for s in (method.get("signature") or "").split("|") if s.strip()]
    if not sig:
        return False
    low = str(q).lower()
    return any(s.strip().lower() in low for s in sig)


def state_of(m):
    if not m.get("verified"):
        return "unverified"
    try:
        age = (time.time() - time.mktime(time.strptime(m.get("last_verified", ""), "%Y-%m-%d"))) / 86400
    except Exception:
        age = 1e9
    return "stale" if age > al.STALE_DAYS else "fresh"


def guard(text):
    return al.scrub(text)


def cycle(root, phase, context, threshold=0.25):
    d = al.load(root)
    cands = []
    for m in d["methods"]:
        s = score(m, context)
        if s >= threshold:
            cands.append({"id": m["id"], "score": round(s, 3), "state": state_of(m),
                          "uses": m.get("uses", 0), "gain": m.get("gain_last", 0.0)})
    cands.sort(key=lambda x: (x["state"] != "fresh", -x["score"]))
    verdict, why = "none", "no method crossed 0.25"
    if cands:
        top = cands[0]
        mid = top["id"]
        m = next((x for x in d["methods"] if x["id"] == mid), None)
        if top["state"] != "fresh":
            verdict, why = "recheck", "matched but %s" % top["state"]
        elif m is not None and signature_hit(m, context):
            verdict, why = "reuse", "signature hit + fresh"
        else:
            verdict, why = "hint", "keyword overlap only; not auto-applied"
    res = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "phase": phase,
           "query": guard(context)[:200], "why": why, "use_alias": True, "signature_rule": True, "matched": cands[:3], "verdict": verdict,
           "methods_total": len(d["methods"]), "dead_ends": len(d.get("dead_ends") or [])}
    p = pathlib.Path(root) / "logs" / "learn.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(res, ensure_ascii=False) + "\n")
    return res


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else r"D:\makefun-bot"
    q = sys.argv[2] if len(sys.argv) > 2 else "board stage pre-token judge"
    print(json.dumps(cycle(root, "manual", q), ensure_ascii=False, indent=1))
