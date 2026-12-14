"""Feasibility judgement: hard gates in code, then the TeleAI model scores it."""
import datetime as dt
import json

PREFILTER_REASONS = {
    "closed": "entries已经关闭",
    "too_soon": "剩余时间不够",
    "no_prize": "奖金过低",
    "entry_fee": "需要交报名费",
    "quota": "本账号没有提交额度",
    "platform": "平台不支持 linux",
    "already": "本任务已处理过",
    "not_open": "还未开赛",
}


def _hours_until(iso: str) -> float:
    if not iso:
        return 0.0
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except Exception:
        return 0.0
    return (t - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600.0


def _hours_left(close_iso: str) -> float:
    if not close_iso:
        return 0.0
    try:
        t = dt.datetime.fromisoformat(close_iso.replace("Z", "+00:00"))
    except Exception:
        return 0.0
    return (t - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600.0


def _fee_usd(fee) -> float:
    if fee is None:
        return 0.0
    if isinstance(fee, (int, float)):
        return float(fee)
    if isinstance(fee, dict):
        for k in ("amount_usd", "amountUsd", "usd", "amount"):
            if k in fee:
                try:
                    return float(fee[k])
                except Exception:
                    return 0.0
        return 0.0
    try:
        return float(str(fee))
    except Exception:
        return 0.0


def summarize(comp: dict, req: dict) -> dict:
    deliverables = [d for d in (req.get("deliverables") or []) if isinstance(d, dict)]
    checks = req.get("checks") or []
    check_brief = []
    for c in checks[:24]:
        if not isinstance(c, dict):
            continue
        # 官方检查项里真正可执行的是 description（要求）与 fix（怎么补）。
        # 只给 id/title 等于让模型猜规则——这是之前"看着能接、接了必挂"的根因之一。
        check_brief.append({
            "id": c.get("check") or c.get("id") or c.get("name"),
            "phase": c.get("phase"),
            "title": c.get("title") or c.get("summary") or "",
            "require": (c.get("description") or "")[:220],
            "fix": (c.get("fix") or "")[:260],
        })
    pre = req.get("prerequisites") or {}
    return {
        "slug": comp.get("slug"),
        "title": comp.get("title"),
        "reward_usd": comp.get("rewardAmount") or comp.get("potUsd"),
        "paid_places": comp.get("paidPlaces"),
        "prize_bands": comp.get("prizeBands"),
        "entries_close": (req.get("deadlines") or {}).get("entries_close") or comp.get("deadline"),
        "hours_left": round(_hours_left((req.get("deadlines") or {}).get("entries_close") or comp.get("deadline")), 2),
        "submissions": comp.get("submissionCount") or len(comp.get("submissions") or []),
        "opens_at": comp.get("publishedAt"),
        "hours_until_open": round(_hours_until(comp.get("publishedAt")), 2),
        "is_open": _hours_until(comp.get("publishedAt")) <= 0,
        "skills": comp.get("skills") or [],
        "category": comp.get("category"),
        "description": (comp.get("description") or "")[:1800],
        "deliverables": [{"name": d.get("name"), "kind": d.get("kind"), "required": d.get("required"),
                          "desc": (d.get("description") or "")[:220]} for d in deliverables],
        "checks": check_brief,
        "checks_total": len(checks),
        "quota_total_left": None,
        "quota_day_left": None,
        "entry_fee": _fee_usd(req.get("entry_fee") if req.get("entry_fee") is not None else comp.get("entryFeeUsd")),
        "prerequisites": {"summary": pre.get("summary"), "platforms": pre.get("platforms")},
        "handed_over_places": req.get("handed_over_places"),
        "transcripts_required": any(d.get("kind") == "file" and "bundle" in str(d.get("name")) for d in deliverables),
    }


def prefilter(s: dict, policy: dict, known: dict) -> str | None:
    slug = (s.get("slug") or "").lower()
    for pat in policy.get("skip_slug_patterns") or []:
        if pat in slug:
            return "pattern"
    if known.get("status") in ("submitted", "building", "accepted", "claimed", "expired"):
        return "already"
    if not s.get("is_open"):
        return "not_open"
    if s["hours_left"] < policy["min_hours_left"]:
        return "too_soon"
    if float(s["reward_usd"] or 0) < policy["min_prize_usd"]:
        return "no_prize"
    if float(s.get("entry_fee") or 0) > 0 and not policy.get("allow_entry_fee"):
        return "entry_fee"
    # 报名费硬上限：只允许小额报名费，避免被高价付费赛吞钱包
    if float(s.get("entry_fee") or 0) > float(policy.get("max_entry_fee_usd") or 0):
        return "entry_fee"
    _pre = s.get("prerequisites") or {}
    plats = [str(p).lower() for p in (_pre.get("platforms") or [])]
    # 只挡"这台机器根本不可能"的平台：需要 macOS 等。浏览器、X、GPU、Lean 都交给下面的 LLM 判断
    # （本机有 Chrome/Edge，能装 playwright；GPU 可按量租，都是能力问题而不是硬约束）。
    if policy.get("require_prereq_linux") and plats:
        if not (set(plats) & {"win32", "linux"}):
            return "platform"
    # X 从本机网络不可达（实测三次握手超时），必须用 X 的单一律直接舍弃，不花评审 token 也不构建
    _pre_txt = (_pre.get("summary") or "").lower()
    _desc = (s.get("description") or "").lower()
    _hard = ("twitter", "x.com", "tweet", "retweet", "post on x", "post to x", "x account", "x handle", "follow @")
    if any(k in _pre_txt for k in _hard):
        return "needs_x"
    _soft = ("post on x", "post to x", "post a tweet", "tweet about", "on x.com",
             "twitter account", "your x account", "mention @", "tag @")
    if any(k in _desc for k in _soft):
        return "needs_x"
    return None


JUDGE_SYS = """你是 make.fun 赏金任务的可行性评审。执行者是一台 Windows Server（有桌面会话、Chrome/Edge 已装、
可装 playwright 做浏览器自动化、可用 curl 调外部 API、可用 GitHub token 推仓库、可按量租 Kaggle GPU 跑训练），
构建阶段全程联网；但参赛程序本身会在断网沙盒里跑两遍，所以"程序运行时依赖外部网络/人工操作"依然是否决项。

判断依据是 payload.capabilities 给出的能力清单：
- ready 里的，直接当作能做；
- installable 里的，算"分钟级可补齐"，只要补齐成本 ≤30 分钟就当作能做，不要因为它现在没装就否决；
- need_credentials 里的，只有用户给了凭据才算能做，否则算做不了；
- blocked 里的，一律做不了。

硬性否决项：需要 macOS 专有工具、需要用户在构建中人工操作、程序运行时必须联网、需要长期（数天）数据积累、
时间明显不够、规则在断网沙盒里根本不可能满足。
注意：需要截图、需要点击网页这些**都不是**否决项——本机有 Chrome。但 X（twitter.com/x.com）从本机网络完全不通，
凡是必须登录 X、发推、抓 X 页面的任务，一律做不了（这条已在前置过滤里先行挡掉）。

只输出一个 JSON 对象：
{"decision":"accept"|"skip","score":0-100,"est_hours":<数字>,"why":"中文两句话",
 "plan":["3-6 步构建计划"],"risks":["最可能失败的点"],"expected_rank":"realistic_win|maybe|long_shot",
 "missing":["要做成还缺什么：能力/凭据/时间"]}
score 是"在这个赏金上拿到付费名次的概率"折算（0-100）。宁缺毋滥。

如果 payload.attempt_history 显示这个单子已经被同一道 check 挡住两次以上、且原因指向平台硬限制或本机环境（断网沙盒里要求联网、要求人工操作、要求平台侧不存在的能力），直接给 skip，并在 missing 里写清那条硬限制。"""


def decide(llm, s: dict, history=None) -> dict:
    try:
        import caps as _caps
        _cap = _caps.brief()
    except Exception:
        _cap = ""
    payload = json.dumps(dict(s, capabilities=_cap,
                             attempt_history=(history or [])[-5:]), ensure_ascii=False)
    last = None
    for cut, toks in ((9000, 3000), (4200, 3000)):
        try:
            return _one(llm, payload[:cut], toks)
        except Exception as e:  # noqa: BLE001
            last = e
    return {"decision": "skip", "score": 0, "why": f"评审调用失败: {last}", "plan": [], "risks": []}


def _one(llm, user_payload: str, toks: int) -> dict:
    v = llm.json([{"role": "system", "content": JUDGE_SYS},
                  {"role": "user", "content": "赏金信息：\n" + user_payload}], max_tokens=toks,
                 tag="judge")
    if not isinstance(v, dict):
        raise ValueError(f"judge returned {type(v).__name__}, not an object")

    v.setdefault("decision", "skip")
    return v
