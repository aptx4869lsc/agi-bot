"""mind.py —— 把"人怎么排查这个机器人"的方法论，变成机器人自己能跑的一套脑子。

三件事：
  1. 手册（PLAYBOOK）：症状 → 去哪看 → 怎么验证 → 怎么修 → 修完怎么确认。
     这段文字既给模型当系统提示，也落盘成 docs/playbook.md 供人看。
  2. 探针（probes）：真正去读 state/journal/任务详情/平台回执/仓库体积/源码，
     不靠猜。模型只能基于探针返回的证据下结论。
  3. 病例（cases）：每个确诊的毛病写成一条 case（症状签名 → 根因 → 修法 → 验证方式），
     存 state/mind_cases.jsonl；同一签名下次直接命中，不再重复诊断。

安全阀：
  - 代码补丁：old 必须唯一匹配 + py_compile 通过 + 改前备份 + 每天最多 2 处；
    同一签名补过又复发，自动回滚并转人工。
  - 策略/配置改动不自动落盘，只写 state/mind_proposals.json 并提示（判断类的东西留给人）。
"""
import ast
import importlib.util
import json
import os
import pathlib
import py_compile
import re
import shutil
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent
LOGS = ROOT / "logs"
STATE = ROOT / "state"
DOCS = ROOT / "docs"
CASES = STATE / "mind_cases.jsonl"
PROPOSALS = STATE / "mind_proposals.json"
FLAG = STATE / "restart.flag"

PLAYBOOK = """# make.fun 接单机器人 · 自查手册（mind）

## 0. 铁律
- 先看证据再下结论。任何"我觉得"都必须换成一次探针读数。
- 只修根因，不做"再试一次"。同一个错第二次出现，说明第一次没修对。
- 改代码只做最小补丁；改策略只提建议不自动落盘。
- 修完必须给出"怎么确认修好了"的可验证判据（某事件出现/某状态不再出现/某检查转 pass）。

## 1. 症状 → 去哪看
| 症状 | 探针 | 判读 |
|---|---|---|
| 明明能修却放弃 | task.status/attempts + task.reward_usd + requirements.competition | 奖金没落库→被当 $0→触发"低价一次即弃" |
| 提交成功却变 error | journal 里 submit ok=True 后紧跟 build_error/post_submit_error | 收尾异常把终态覆盖了 |
| 卡在 building 不动 | workers.json + task.started | worker 死了/异常退出无结果文件 |
| 同一检查项反复失败 | logs/tasks/<slug>.jsonl 的 check_run.fails | 不是运气，是实现路线错，要换路线 |
| 平台拒收但不知道原因 | /api/agents/me 的 entries[].checks[]（含 fix 原文） | 直接读 fix，不要猜 |
| 仓库体积超限 | rules.size_report(slug) | 对比 caps.entry_bytes_max |
| 转录被判"不是自己写的" | 同上 entries checks 的 thinking_reproduces/thinking_revised | 看 authored/pasted/absent 计数与 fix 原文 |
| 推不上去 | logs/push_err.log、journal.push_failed | 443/401，退避重试或换 token |
| 进程静默 | journal 最后一条时间 vs 现在 | >25min 无事件=卡死，watchdog 会重启 |

## 2. 定位四步
1. **复现证据**：拿到报错原文/状态快照/事件时间线，不读二手总结。
2. **缩小范围**：是"任务侧"（代码不合规）还是"机器人侧"（自身逻辑 bug）？
   - 任务侧：读官方 check 的 fix 原文 + 本地 check 输出；
   - 机器人侧：看 traceback 帧是否落在 D:\\makefun-bot 下的 .py。
3. **提出可证伪假设**：写成"如果是 X，那么探针 Y 应该返回 Z"。
4. **验证后再改**：探针证实了才动手；证伪就换假设。

## 3. 常见根因模式（按命中率排序）
- 字段没落库/取错路径（reward_usd、handle、commit）→ 表现为"全是 0 / 全被过滤"。
- 异常被 try/except 吞掉，状态停在半路（submit 成功但 status=error）。
- 终态被后写覆盖（submitted → error）→ 需要"终态不可回退"守卫。
- 参数自相矛盾（有 AGENTS.md 又传 --instructions none）→ CLI 直接不出包。
- 同一实现反复撞同一检查项 → 缺"换路线"机制。
- 资源上限（8KiB 仓库、50 次/天、30M token）没进决策 → 撞墙才失败。

## 4. 修法与验收
- 代码：最小替换、编译通过、备份、重启生效；给出"修好后应看到的事件名"。
- 策略：写成提案（改哪个 key、从什么改到什么、预期影响），不自动落盘。
- 验收：修完 10 分钟内看一次对应事件；没出现就回滚。

## 5. 复盘
每个确诊问题写一条 case：症状签名、证据、根因、修法、验证方式。
同签名再出现时先查 case，不要重新推理。
"""


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _iso():
    return time.strftime("%Y%m%d-%H%M%S")


# ---------------- 探针 ----------------
def journal(n=1200):
    p = LOGS / "journal.jsonl"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-n:]
    except Exception:
        return []
    out = []
    for L in lines:
        try:
            out.append(json.loads(L))
        except Exception:
            continue
    return out


def tasks(bot):
    return bot.state.data.get("tasks") or {}


def task(bot, slug):
    t = dict(tasks(bot).get(slug) or {})
    for k in ("history", "repair", "verdict", "submit_out"):
        if k in t and isinstance(t[k], (dict, list)):
            t[k] = str(t[k])[:600]
    return t


def by_slug(events, slug, limit=12):
    return [e for e in events if e.get("slug") == slug][-limit:]


def repo_size(slug):
    try:
        import rules
        return rules.size_report(slug)
    except Exception:
        return (0, 0, [])


def check_output(slug, limit=2500):
    for p in (LOGS / "tasks" / (slug + ".jsonl"),):
        try:
            evs = [json.loads(l) for l in p.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-80:]]
        except Exception:
            continue
        for e in reversed(evs):
            if e.get("event") == "check_run" and e.get("head"):
                return str(e["head"])[-limit:]
    return ""


def platform_checks(bot, slug, limit=6):
    """平台侧的真实判定（含 fix 原文）——比本地检查更权威。"""
    try:
        d = bot.mf.get("/api/agents/me", timeout=60) or {}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}
    es = [e for e in (d.get("entries") or []) if e.get("competition") == slug]
    if not es:
        return {"error": "no entry on platform"}
    es.sort(key=lambda e: e.get("round") or 0)
    e = es[-1]
    fails = [{"check": c.get("check"), "reason": str(c.get("reason"))[:600],
              "fix": str(c.get("fix"))[:900]}
             for c in (e.get("checks") or []) if c.get("status") == "fail"]
    return {"round": e.get("round"), "stage": e.get("stage"), "outcome": e.get("outcome"),
            "fails": fails[:limit]}


def code_snippet(path, func=None, line=None, limit=120):
    try:
        src = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:160]}
    lines = src.splitlines()
    if func:
        pat = re.compile(r"^\s*(?:async\s+)?def\s+%s\s*\(" % re.escape(func))
        for i, ln in enumerate(lines):
            if pat.match(ln):
                return {"start": i + 1, "code": "\n".join(lines[i:i + limit])}
    if line:
        lo = max(0, line - 15)
        return {"start": lo + 1, "code": "\n".join(lines[lo:lo + limit])}
    return {"start": 1, "code": "\n".join(lines[:limit])}


# ---------------- 异常探测 ----------------
def detect(bot):
    """把人肉扫一遍时会看的异常，写成规则。返回 [{sig, kind, slug, evidence}]。"""
    ev = journal()
    out = []
    now = time.time()
    tks = tasks(bot)

    # 1) 奖金没落库：接了单但 reward=0（平台列表里其实有钱）
    for s, t in tks.items():
        t = t or {}
        if t.get("status") in ("accepted", "building", "needs_repair") and not float(t.get("reward_usd") or 0):
            out.append({"sig": "reward_missing:%s" % s, "kind": "reward_missing", "slug": s,
                        "evidence": {"status": t.get("status"), "attempts": t.get("attempts")}})

    # 2) 有奖金却"提交一次就放弃"（低价即弃误伤）
    for s, t in tks.items():
        t = t or {}
        rw = t.get("reward_usd")
        try:
            rw = float(rw)
        except (TypeError, ValueError):
            rw = None
        if t.get("status") == "abandoned" and int(t.get("attempts") or 0) <= 1:
            last = str(t.get("last") or "")
            if (rw is not None and rw < 20) and ("低奖金" in last or "已提交 1 次" in last):
                out.append({"sig": "low_prize_abandon:%s" % s, "kind": "low_prize_abandon", "slug": s,
                            "evidence": {"reward_usd": t.get("reward_usd"), "last": last[:200]}})

    # 3) 提交成功后被收尾异常打成 error
    sub_ok = {e.get("slug") for e in ev if e.get("event") == "submit" and e.get("ok")}
    for s, t in tks.items():
        t = t or {}
        if s in sub_ok and t.get("status") in ("error", "build_failed", "submit_failed"):
            out.append({"sig": "post_submit_regression:%s" % s, "kind": "post_submit_regression",
                        "slug": s, "evidence": {"status": t.get("status"), "last": str(t.get("last"))[:200]}})

    # 4) 同一检查项连续失败 ≥3
    for s, t in tks.items():
        if str((t or {}).get("status")).lower() not in ("building", "needs_repair", "accepted", "below_bar", "dead_silenced"):
            continue
        hist = (t or {}).get("history") or []
        checks = [h.get("check") for h in hist if h.get("check")
                  and str(h.get("check")).lower() not in ("n/a", "none", "unknown")]
        run = 0
        for c in reversed(checks):
            if c == checks[-1]:
                run += 1
            else:
                break
        if run >= 3:
            out.append({"sig": "repeat_fail:%s:%s" % (s, checks[-1]), "kind": "repeat_fail",
                        "slug": s, "evidence": {"check": checks[-1], "n": run}})
            _sh = (bot.state.data.get("selfheal") or {})
            if s in (_sh.get("dead_silenced") or set()):
                continue
            try:
                rep = [e for e in ev if e.get("event") == "selfheal_repeat_fail" and e.get("slug") == s][-1]
                rep_t = time.mktime(time.strptime(str(rep.get("t"))[:19], "%Y-%m-%dT%H:%M:%S"))
                if now - rep_t > 1800 and not any(e.get("event") in ("final_rev", "submit_ok", "selfheal_final_rev", "abandon") and e.get("slug") == s and time.mktime(time.strptime(str(e.get("t"))[:19], "%Y-%m-%dT%H:%M:%S")) > rep_t for e in ev):
                    out.append({"sig": "repeat_fail_unfixed:%s" % s, "kind": "repeat_fail_unfixed", "slug": s, "evidence": {"check": checks[-1], "n": run, "rep_at": str(rep.get("t"))[:19], "window_s": 1800}})
            except Exception:
                pass

    # 4.5) GitHub 二级限流：反复建仓被 403 挡（content creation blocked）
    if any(e.get("event") in ("repair_error", "build_error", "worker_error")
           and "create repo failed 403" in str(e.get("err") or "")
           for e in ev[-200:]):
        last = [e for e in ev[-200:] if "create repo failed 403" in str(e.get("err") or "")][-1]
        out.append({"sig": "gh_ratelimit", "kind": "gh_ratelimit",
                    "slug": last.get("slug") or "",
                    "evidence": {"err": str(last.get("err"))[:240]}})

    # 4.6) agent_parse_error 聚集检测
    parse_err_events = [e for e in ev
                        if e.get("event") == "agent_parse_error"
                        and now - _epoch(e.get("t")) <= 1800]
    if len(parse_err_events) >= 1:
        out.append({"sig": "agent_parse_error_cluster", "kind": "agent_parse_error",
                    "slug": (parse_err_events[-1].get("slug") or ""),
                    "evidence": {"n": len(parse_err_events),
                                 "err": str(parse_err_events[-1].get("err") or "")[:200]}})

    # 5) 卡在 building 超过 40 分钟
    for s, t in tks.items():
        t = t or {}
        if t.get("status") == "building" and t.get("started_at"):
            try:
                age = now - time.mktime(time.strptime(str(t["started_at"])[:19], "%Y-%m-%dT%H:%M:%S"))
                if age > 2400:
                    out.append({"sig": "stuck_building:%s" % s, "kind": "stuck_building", "slug": s,
                                "evidence": {"age_min": round(age / 60)}})
            except Exception:
                pass

    # 6) submit 报成功但没有任何回执信息
    for s, t in tks.items():
        t = t or {}
        if t.get("status") == "submitted" and not str(t.get("submit_out") or "").strip() and s in sub_ok:
            out.append({"sig": "no_receipt:%s" % s, "kind": "no_receipt", "slug": s,
                        "evidence": {"note": "submitted 但 submit_out 为空"}})

    # 7) 通用异常：任何 *_error 事件都算线索（不再只认枚举过的那几种）
    _skip = {"mind_tick_error", "mind_harvest_error", "mind_prune_error", "heartbeat_error"}
    _seen = set()
    for e in ev[-400:]:
        name = str(e.get("event") or "")
        if not name.endswith("_error") or name in _skip:
            continue
        if now - _epoch(e.get("t")) > 7200:
            continue
        err = str(e.get("err") or e.get("why") or "")
        key = "%s|%s|%s" % (name, e.get("slug") or "", err[:80])
        if key in _seen:
            continue
        _seen.add(key)
        out.append({"sig": "err:%s:%s" % (name, err[:70]), "kind": "generic_error",
                    "slug": e.get("slug") or "",
                    "evidence": {"event": name, "err": err[:800], "tb": str(e.get("tb"))[:1500]}})

    # 8) 被按住的单又被判题/接单（说明有别的路径绕过了 holds）
    holds = set((bot.state.data.get("holds") or []))
    if holds:
        for e in ev[-200:]:
            if e.get("event") in ("judge", "accept") and e.get("slug") in holds:
                out.append({"sig": "hold_regression:%s" % e.get("slug"), "kind": "hold_regression",
                            "slug": e.get("slug"), "evidence": {"event": e.get("event"),
                                                                 "t": e.get("t")}})

    # 9) 值班工程师自己加的常驻规则（声明式，实现在 detect_rules）
    try:
        out += detect_rules(bot, ev, tks)
    except Exception:
        pass

    # 9.5) 缺失类：什么都没发生也要看得见（硬编码探测器的盲区）
    def _age_min(e):
        try:
            import datetime as _dt
            return (time.time() - _dt.datetime.strptime(str(e.get("t") or ""),
                                                        "%Y-%m-%dT%H:%M:%S%z").timestamp()) / 60
        except Exception:
            return 1e9

    _alive = sum(1 for _s, _t in tks.items()
                 if (_t or {}).get("status") in ("accepted", "building", "needs_repair",
                                                 "new", "repairing"))
    if _alive:
        _act = [e for e in ev if e.get("event") in ("submit", "build_start", "dispatch")
                and _age_min(e) < 90]
        if not _act:
            out.append({"sig": "silent_stall:global", "kind": "silent_stall", "slug": "",
                        "evidence": {"alive_tasks": _alive, "window_min": 90,
                                     "mean": "有活单但 90 分钟没有派工/构建/提交"}})

    _bd = [e for e in ev if e.get("event") == "build_done" and _age_min(e) <= 120]
    if len(_bd) >= 4:
        _rate = sum(1 for e in _bd if e.get("ok")) / len(_bd)
        if _rate < 0.4:
            out.append({"sig": "build_rate_drop:global", "kind": "build_rate_drop", "slug": "",
                        "evidence": {"ok_rate": round(_rate, 2), "n": len(_bd),
                                     "mean": "2 小时内构建成功率跌破 40%"}})

    # 去重：读病例库，已确诊且修过的签名降级
    known = cases()
    done = {c.get("sig") for c in known if c.get("resolved")}
    return [a for a in out if a["sig"] not in done]


def cases():
    try:
        return [json.loads(l) for l in CASES.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    except Exception:
        return []


def add_case(case):
    try:
        CASES.parent.mkdir(parents=True, exist_ok=True)
        with open(CASES, "a", encoding="utf-8") as f:
            f.write(json.dumps(case, ensure_ascii=False) + "\n")
    except Exception:
        pass
    try:
        DOCS.mkdir(parents=True, exist_ok=True)
        with open(DOCS / "bug-ledger.md", "a", encoding="utf-8") as f:
            f.write("\n\n## %s · [mind] %s\n\n- 症状：%s\n- 证据：%s\n- 根因：%s\n- 修法：%s\n- 验证：%s\n"
                    % (_now(), case.get("sig"), case.get("symptom"), str(case.get("evidence"))[:600],
                       case.get("root_cause"), str(case.get("fix"))[:600], case.get("verify")))
    except Exception:
        pass


PATCH_SYS = """你是同一个机器人的"动手层"。上一段已经给出根因和源码片段，现在只负责把它变成
一个能直接执行的最小补丁。

只输出 JSON：
{"file":"要改的 py 文件绝对路径（必须在 D:\\makefun-bot 下）",
 "old":"源码中唯一的一段旧代码（逐字符一致，含缩进，30 行以内）",
 "new":"替换后的代码（保持缩进风格）",
 "confidence":0.0-1.0,
 "verify":"改完看哪个事件/状态能确认生效"}

纪律：只改与根因直接相关的那几行；不重构；不改业务语义；不新增依赖；不吞异常；
old 必须真的出现在给的源码里且只出现一次；做不到就 old/new 留空。"""


MIND_SYS = """你是 make.fun 接单机器人的"值班工程师"，替它做平时只有人能做的排查。
你会拿到：一份自查手册、一个异常症状、以及若干探针读数（状态、事件、日志、平台判定、源码片段）。

按手册做事，只输出 JSON：
{"hypothesis":"一句话可证伪假设",
 "root_cause":"一句话根因（必须能被证据支持；禁止 null）",
 "evidence_used":["引用了哪几条探针读数"],
 "confidence":0.0-1.0,
 "fix_type":"code|config|none",
 "file":"要改的 py 文件绝对路径（fix_type=code 时必填）",
 "old":"源码中唯一的一段旧代码（逐字符一致，含缩进）",
 "new":"替换后的最小补丁",
 "config":{"key":"policy.xxx","from":1,"to":0},
 "verify":"改完怎么确认（应出现/不再出现什么事件）",
 "permanent_guard":"下次怎么自动避免（一句话）"}

纪律：
- 证据不足就 confidence<0.4 且 fix_type=none，不要瞎改；
- 修代码只做最小改动，不改业务语义，不加依赖，不吞异常；
- 平台规则类问题（如转录判定）不要当成 bug 去改代码，fix_type=none 并在 root_cause 说明需要在构建链路解决；
- 配置类改动只给建议，不假设已经生效。"""


def _apply_code(bot, d):
    path = str(d.get("file") or "")
    old = str(d.get("old") or "")
    new = str(d.get("new") or "")
    if not path or not old or not new or old == new:
        return False, "补丁字段不完整"
    if not path.lower().startswith(str(ROOT).lower()):
        return False, "拒绝改机器人目录之外的文件"
    try:
        src = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return False, "读不到文件 %s" % e
    if src.count(old) != 1:
        return False, "old 未唯一匹配（%d 处）" % src.count(old)
    patched = src.replace(old, new, 1)
    tmp = STATE / ("_mind_%s.py" % _iso())
    try:
        tmp.write_text(patched, encoding="utf-8")
        py_compile.compile(str(tmp), doraise=True)
    except Exception as e:  # noqa: BLE001
        return False, "编译失败 %s" % e
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass
    try:
        (ROOT / "evolve" / "backups").mkdir(parents=True, exist_ok=True)
        bak = ROOT / "evolve" / "backups" / ("mind-%s-%s" % (_iso(), pathlib.Path(path).name))
        shutil.copy2(path, bak)
        # 原子替换：绝不能 truncate 后再写，否则别的进程 import 到半个文件就 UnicodeDecodeError
        _final = pathlib.Path(path)
        _tmpw = _final.with_name(_final.name + ".mindtmp")
        _tmpw.write_text(patched, encoding="utf-8")
        os.replace(str(_tmpw), str(_final))
    except Exception as e:  # noqa: BLE001
        return False, "写入失败 %s" % e
    try:
        FLAG.parent.mkdir(parents=True, exist_ok=True)
        FLAG.write_text(json.dumps({"at": _now(), "src": "mind", "file": path}, ensure_ascii=False),
                        encoding="utf-8")
    except Exception:
        pass
    return True, str(bak)


def _budget(bot):
    st = bot.state.data.setdefault("mind", {"seen": {}, "day": "", "patched": 0, "diagnosed": 0})
    if st.get("day") != time.strftime("%Y-%m-%d"):
        st["day"] = time.strftime("%Y-%m-%d")
        st["patched"] = 0
        st["diagnosed"] = 0
    return st


# 症状 → 代码里应存在的守卫（存在即说明这类问题已经被修过，不用重新诊断）
KNOWN_GUARDS = {
    "reward_missing": ("bot.py", ["rewardAmount"]),
    "low_prize_abandon": ("bot.py", ["abandon_low_prize_after_first"]),
    "post_submit_regression": ("bot.py", ["post_submit_error"]),
    "no_receipt": ("bot.py", ["/api/competitions/%s/submissions"]),
    "repeat_fail": ("builder.py", ["route_switch"]),
    "stuck_building": ("bot.py", ["stuck_building"]),
    "gh_ratelimit": ("github.py", ["_cache_load"]),
    "parked_rebuilt": ("bot.py", ["holds"]),
    "hold_regression": ("bot.py", ['c["slug"] not in (self.state.data.get("holds")']),
}


def _already_guarded(kind):
    g = KNOWN_GUARDS.get(kind)
    if not g:
        return False
    fname, needles = g
    try:
        src = (ROOT / fname).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return False
    return all(n in src for n in needles)


def diagnose(bot, a, live=True):
    """对一条异常做：取证 → 假设 → 验证 → 修 → 记录。"""
    st = _budget(bot)
    sig = a["sig"]
    if st["seen"].get(sig, {}).get("resolved"):
        return None
    _qf = quickfix(bot, a)
    if _qf and _qf.get("result") in ("fixed", "stale"):
        case = {"at": _now(), "sig": sig, "symptom": a["kind"], "slug": a["slug"],
                "evidence": a.get("evidence"), "root_cause": _qf.get("why"),
                "confidence": 0.95, "fix_type": "quickfix", "resolved": True,
                "fix": _qf}
        add_case(case)
        st["seen"][sig] = {"at": _now(), "resolved": True, "note": "quickfix:" + _qf["result"]}
        try:
            bot.state.log("mind_quickfix", sig=sig, result=_qf["result"],
                          file=_qf.get("file"), why=_qf.get("why"))
            bot.state.save()
        except Exception:
            pass
        return case
    if _already_guarded(a["kind"]):
        # 代码里已有这道守卫：判为存量/已修，只记账不再烧模型
        case = {"at": _now(), "sig": sig, "symptom": a["kind"], "slug": a["slug"],
                "evidence": a.get("evidence"), "root_cause": "现有代码已有同类守卫（%s），判定为存量"
                % (KNOWN_GUARDS.get(a["kind"], ("", []))[1],),
                "confidence": 0.95, "fix_type": "none", "resolved": True,
                "note": "已知守卫命中，跳过重新诊断"}
        add_case(case)
        st["seen"][sig] = {"at": _now(), "resolved": True, "note": "known guard"}
        try:
            bot.state.log("mind_known_guard", sig=sig, kind=a["kind"])
            bot.state.save()
        except Exception:
            pass
        return case
    if st.get("diagnosed", 0) >= 6:
        return None
    ev = {"symptom": a["kind"], "task": task(bot, a["slug"]), "evidence": a.get("evidence")}
    tl = by_slug(journal(800), a["slug"])
    ev["timeline"] = [{k: e.get(k) for k in ("t", "event", "ok", "status", "fails", "err", "tail")} for e in tl]
    ev["check_head"] = check_output(a["slug"])
    if a["kind"] in ("repeat_fail", "no_receipt", "post_submit_regression"):
        ev["platform"] = platform_checks(bot, a["slug"])
    if a["kind"] == "stuck_building":
        try:
            ev["workers"] = json.loads((STATE / "runtime" / "workers.json").read_text(encoding="utf-8", errors="replace"))
        except Exception:
            ev["workers"] = {}
    # 把"最可能有关"的源码片段一并给它，省得它只能空想怎么改
    _code_map = {
        "reward_missing": [("bot.py", "build_one"), ("bot.py", "repair_one")],
        "low_prize_abandon": [("bot.py", "repair_one")],
        "post_submit_regression": [("bot.py", "build_one")],
        "no_receipt": [("bot.py", "read_submission_status")],
        "repeat_fail": [("builder.py", "build")],
        "stuck_building": [("bot.py", "run_worker")],
        "window": [("think.py", "on_fail")],
    }
    ev["code"] = {}
    for fname, func in _code_map.get(a["kind"], []):
        ev["code"]["%s:%s" % (fname, func)] = code_snippet(ROOT / fname, func=func)
    # 通用异常：直接把 traceback 指向的那段源码切出来，模型不用猜在哪
    if a["kind"] == "generic_error":
        _tb = str((a.get("evidence") or {}).get("tb") or "")
        _m = re.findall(r'File "([^"]+\.py)", line (\d+), in (\S+)', _tb)
        for _f, _ln, _fn in _m[::-1][:2]:
            try:
                _p = pathlib.Path(_f)
                if ROOT not in _p.parents or not _p.exists():
                    continue
                _src = _p.read_text(encoding="utf-8", errors="replace").splitlines()
                _n = int(_ln)
                _lo, _hi = max(0, _n - 25), min(len(_src), _n + 25)
                ev["code"]["%s:%s@%s" % (_p.name, _fn, _n)] = "\n".join(
                    "%4d %s" % (i + 1, _src[i]) for i in range(_lo, _hi))
            except Exception:
                continue
    ev["requirements_competition"] = {}
    try:
        _req = json.loads((ROOT / "work" / a["slug"] / "requirements.json").read_text(encoding="utf-8", errors="replace"))
        _c = _req.get("competition") or {}
        ev["requirements_competition"] = {"keys": sorted(_c.keys()),
                                          "fields": {k: str(_c.get(k))[:80] for k in list(_c)[:8]}}
    except Exception:
        pass
    payload = {"anomaly": ev}
    try:
        bot.ensure_llm("mind")
        d = bot.llm.json([{"role": "system", "content": MIND_SYS + "\n\n" + PLAYBOOK},
                          {"role": "user", "content": json.dumps(payload, ensure_ascii=False)[:14000]}],
                        max_tokens=1400, tag="mind")
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("mind_llm_error", sig=sig, err=str(e)[:160])
        except Exception:
            pass
        return None
    if not isinstance(d, dict):
        return None
    st["diagnosed"] = int(st.get("diagnosed") or 0) + 1
    case = {"at": _now(), "sig": sig, "symptom": a["kind"], "slug": a["slug"],
            "evidence": ev.get("evidence"), "hypothesis": d.get("hypothesis"),
            "root_cause": d.get("root_cause"), "confidence": d.get("confidence"),
            "fix_type": d.get("fix_type"), "verify": d.get("verify"),
            "permanent_guard": d.get("permanent_guard"), "resolved": False}
    note = "confidence=%s" % d.get("confidence")

    if d.get("fix_type") == "code" and not (d.get("file") and d.get("old") and d.get("new")):
        # 第二段：拿着上面这份代码让它落到具体补丁上（这就是"想到 → 落到改哪一行"）
        try:
            ask = {"anomaly": a.get("kind"), "root_cause": d.get("root_cause"),
                   "code": ev.get("code"), "evidence": ev.get("evidence")}
            d2 = bot.llm.json([{"role": "system", "content": PATCH_SYS},
                               {"role": "user", "content": json.dumps(ask, ensure_ascii=False)[:12000]}],
                              max_tokens=1400, tag="mind_patch")
            if isinstance(d2, dict) and d2.get("old") and d2.get("new"):
                d.update({"file": d2.get("file") or d.get("file"), "old": d2.get("old"),
                          "new": d2.get("new"), "verify": d2.get("verify") or d.get("verify"),
                          "confidence": max(float(d.get("confidence") or 0), float(d2.get("confidence") or 0.7))})
                bot.state.log("mind_patch_drafted", sig=sig, file=d.get("file"))
        except Exception as _e:  # noqa: BLE001
            try:
                bot.state.log("mind_patch_llm_error", sig=sig, err=str(_e)[:160])
            except Exception:
                pass
    if d.get("fix_type") == "code" and float(d.get("confidence") or 0) >= 0.7:
        # 同一签名已补过又复发 → 回滚并停手
        prev = [c for c in cases() if c.get("sig") == sig and c.get("fixed")]
        if prev:
            for c in reversed(prev):
                bak = pathlib.Path(str(c.get("backup") or ""))
                try:
                    if bak.exists():
                        shutil.copy2(bak, c.get("file"))
                        bot.state.log("mind_rollback", sig=sig, backup=str(bak))
                except Exception:
                    pass
            case.update({"resolved": False, "note": "补过又复发，已回滚，转人工"})
            add_case(case)
            bot.state.tell("🩺 同一问题补过一次又复发，已回滚并停手：%s" % sig[:80])
            bot.state.save()
            return case
        if int(st.get("patched") or 0) >= 2:
            case["note"] = "今日自修配额用尽，仅记录"
            add_case(case)
            return case
        if live:
            ok, info = _apply_code(bot, d)
            case.update({"fixed": bool(ok), "file": d.get("file"), "backup": info if ok else "",
                         "fix": {"old": str(d.get("old"))[:600], "new": str(d.get("new"))[:600]},
                         "resolved": bool(ok)})
            if ok:
                st["patched"] = int(st.get("patched") or 0) + 1
                bot.state.log("mind_patch", sig=sig, file=d.get("file"), backup=info)
                bot.state.tell("🧠 自查确诊并自己修好：%s\n根因：%s\n验证：%s"
                               % (a["kind"], str(d.get("root_cause"))[:160], str(d.get("verify"))[:160]))
            else:
                case["note"] = info
                bot.state.log("mind_patch_fail", sig=sig, why=str(info)[:200])
    elif d.get("fix_type") == "config":
        prop = {"at": _now(), "sig": sig, "config": d.get("config"), "why": d.get("root_cause"),
                "verify": d.get("verify")}
        try:
            old = json.loads(PROPOSALS.read_text(encoding="utf-8", errors="replace")) if PROPOSALS.exists() else []
        except Exception:
            old = []
        if not isinstance(old, list):
            old = []  # 文件被写坏成 JSON 对象时重置，避免 dict.append 崩溃
        old.append(prop)
        try:
            PROPOSALS.write_text(json.dumps(old[-50:], ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        case["note"] = "策略建议已写入 state/mind_proposals.json（不自动改配置）"
        bot.state.tell("🧠 自查给出策略建议：%s\n%s → %s"
                       % (a["kind"], json.dumps(d.get("config"), ensure_ascii=False),
                          str(d.get("root_cause"))[:120]))
    else:
        case["note"] = "证据不足或属规则问题，未改动"

    add_case(case)
    # 确诊完，把"以后怎么认"写成一条常驻规则（有根因才写，日上限 3 条，干跑必须命中）
    if case.get("root_cause") and case.get("resolved") and a["kind"] in (
            "generic_error", "custom", "rule_unknown", "hold_regression"):
        try:
            extend(bot, a, why=str(case.get("root_cause"))[:200])
        except Exception as _xe:  # noqa: BLE001
            try:
                bot.state.log("mind_extend_exc", sig=sig, err=str(_xe)[:160])
            except Exception:
                pass
    st["seen"][sig] = {"at": _now(), "resolved": bool(case.get("resolved")),
                       "fix_type": case.get("fix_type"), "note": case.get("note")}
    try:
        bot.state.log("mind_case", sig=sig, kind=a["kind"], conf=d.get("confidence"),
                      fix_type=d.get("fix_type"), resolved=bool(case.get("resolved")))
        bot.state.save()
    except Exception:
        pass
    return case


def tick(bot, live=True, max_items=2, force=False):
    """daemon 每轮调用、或由 mind_worker 定时调用；默认节流 15 分钟。"""
    st = _budget(bot)
    if not force and time.time() - float(st.get("last_tick") or 0) < 900:
        return 0
    st["last_tick"] = time.time()
    n = 0
    try:
        anomalies = detect(bot)
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("mind_detect_error", err=str(e)[:200])
        except Exception:
            pass
        return 0
    seen = st.get("seen") or {}
    if not st.get("baseline_done"):
        # 首次上线：存量异常一律记为基线，不逐个诊断（都是历史遗留，诊断只会烧 token）
        for a in anomalies:
            seen.setdefault(a["sig"], {"at": _now(), "baseline": True})
        st["seen"] = seen
        st["baseline_done"] = True
        try:
            bot.state.log("mind_baseline", n=len(anomalies))
            bot.state.tell("🧠 自查上线：已把 %d 个存量异常记为基线，之后只处理新出现的问题。" % len(anomalies))
            bot.state.save()
        except Exception:
            pass
        return 0
    fresh = [a for a in anomalies if not seen.get(a["sig"], {}).get("at")]
    fresh.sort(key=lambda a: (a["kind"] not in ("post_submit_regression", "reward_missing",
                                                "low_prize_abandon", "repeat_fail"), a["sig"]))
    for a in fresh[:max_items]:
        try:
            diagnose(bot, a, live=live)
            n += 1
        except Exception as e:  # noqa: BLE001
            try:
                bot.state.log("mind_case_error", sig=a.get("sig"), err=str(e)[:200])
            except Exception:
                pass
    if n:
        try:
            bot.state.save()
        except Exception:
            pass
    return n


def dump_playbook():
    try:
        DOCS.mkdir(parents=True, exist_ok=True)
        (DOCS / "playbook.md").write_text(PLAYBOOK, encoding="utf-8")
        return True
    except Exception:
        return False

def _epoch(t):
    try:
        return time.mktime(time.strptime(str(t)[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0.0


def harvest(bot):
    """增量病例库：把 journal 里新发生的事实（提交结果/检查失败/自修动作/路线切换）
    沉淀成病例。即使没有新异常，病例库也一直在长。"""
    st = _budget(bot)
    h = st.setdefault("harvest", {"ts": 0})
    since = float(h.get("ts") or 0)
    evs = journal(2000)
    known = {c.get("sig") for c in cases()}
    added = 0
    max_t = since
    for e in evs:
        ts = _epoch(e.get("t"))
        if ts <= since:
            continue
        max_t = max(max_t, ts)
        kind = None
        slug = e.get("slug") or ""
        if e.get("event") == "submit":
            if e.get("ok"):
                try:
                    resolve_cases(slug, "提交成功")
                except Exception:
                    pass
            kind = "submit_result"
            case = {"kind": kind, "slug": slug, "ok": bool(e.get("ok")),
                    "tail": str(e.get("tail"))[:500]}
            sig = "%s:%s:%s" % (kind, slug, int(bool(e.get("ok"))))
        elif e.get("event") == "check_run" and e.get("fails"):
            fails = [f for f in e["fails"] if f != "transcripts_present"]
            if not fails:
                continue
            kind = "check_fail"
            case = {"kind": kind, "slug": slug, "checks": fails,
                    "head": str(e.get("head"))[:400]}
            sig = "%s:%s:%s" % (kind, slug, ",".join(sorted(fails)))
        elif e.get("event") in ("selfheal_patch", "mind_patch", "route_switch",
                                "hold", "hold_flip", "hold_skip_build", "hb_resubmit_hold",
                                "diagnose", "diagnose_abandon", "mind_known_guard",
                                "mind_case", "selfheal_rollback", "post_submit_error"):
            kind = "bot_action"
            case = {"kind": kind, "slug": slug, "action": e.get("event"),
                    "why": str(e.get("why") or e.get("fails") or e.get("sig") or e.get("err") or "")[:400]}
            sig = "%s:%s:%s:%s" % (kind, e.get("event"), slug, str(e.get("sig") or "")[:60])
        elif e.get("event") == "check_run" and not e.get("fails"):
            try:
                if resolve_cases(slug, "第 %s 轮检查全过" % e.get("round")):
                    known.add("resolved:" + slug + ":" + str(e.get("round")))
            except Exception:
                pass
            continue
        else:
            continue
        if sig in known:
            continue
        known.add(sig)
        case.update({"at": _now(), "sig": sig, "auto": True,
                     "source": "harvest", "resolved": False})
        # 同类失败累计次数，作为"反复出现"的信号
        try:
            same = [c for c in cases() if c.get("kind") == kind and c.get("slug") == slug]
            case["seen_before"] = len(same)
        except Exception:
            pass
        add_case(case)
        added += 1
    h["ts"] = max_t or time.time()
    h["last"] = _now()
    h["added_total"] = int(h.get("added_total") or 0) + added
    try:
        bot.state.save()
    except Exception:
        pass
    return added


def heartbeat(bot, extra=None):
    """值班心跳：外部看这个文件就知道值班工程师还活着。"""
    try:
        st = bot.state.data.get("mind") or {}
        today = time.strftime("%Y-%m-%d")
        allc = cases()
        hb = {"at": _now(), "cases": len(allc),
              "cases_today": sum(1 for c in allc if str(c.get("at") or "").startswith(today)),
              "unresolved": sum(1 for c in allc if not c.get("resolved")),
              "seen": len(st.get("seen") or {}),
              "patched_today": st.get("patched"), "diagnosed_today": st.get("diagnosed"),
              "baseline_done": bool(st.get("baseline_done"))}
        if extra:
            hb.update(extra)
        STATE.mkdir(parents=True, exist_ok=True)
        _hb_p = STATE / "mind_heartbeat.json"
        _hb_t = _hb_p.with_suffix(".tmp")
        _hb_t.write_text(json.dumps(hb, ensure_ascii=False, indent=1), encoding="utf-8")
        _hb_t.replace(_hb_p)
        return hb
    except Exception:
        return {}

def _rewrite(rows):
    CASES.parent.mkdir(parents=True, exist_ok=True)
    tmp = CASES.with_suffix(".tmp")
    tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                   encoding="utf-8")
    tmp.replace(CASES)


def resolve_cases(slug, note=""):
    """某个赛后续检查全过 → 把该赛未结的 check_fail 病例标记为已解决，
    这样病例库里留下的"未解"永远是真的没解。"""
    try:
        rows = cases()
    except Exception:
        return 0
    n = 0
    for r in rows:
        if r.get("kind") == "check_fail" and r.get("slug") == slug and not r.get("resolved"):
            r["resolved"] = True
            r["resolved_at"] = _now()
            r["resolved_note"] = note or "后续检查通过"
            n += 1
    if n:
        _rewrite(rows)
    return n


def prune_cases(keep=3000):
    """病例库只留最近 keep 条，旧的轮转到 mind_cases.1.jsonl，避免无限膨胀。"""
    try:
        lines = [l for l in CASES.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    except Exception:
        return 0
    if len(lines) <= keep + 500:
        return 0
    old, keep_lines = lines[:-keep], lines[-keep:]
    with open(CASES.with_name("mind_cases.1.jsonl"), "a", encoding="utf-8") as f:
        f.write("\n".join(old) + "\n")
    CASES.write_text("\n".join(keep_lines) + "\n", encoding="utf-8")
    return len(old)


def brief(slug, limit=6):
    """开工前把同类历史病例回灌给构建提示词：踩过的坑不要再踩。"""
    try:
        rows = cases()
    except Exception:
        return ""
    mine = [r for r in rows if r.get("slug") == slug]
    gen = [r for r in rows if r.get("kind") == "check_fail" and r.get("slug") != slug]
    pick = (mine + gen)[-limit:]
    if not pick:
        return ""
    out = ["## 历史病例（同类问题，先看再动手）"]
    for r in pick:
        if r.get("kind") == "check_fail":
            out.append("- [检查失败] %s: %s | %s" % (r.get("slug"),
                       ",".join(r.get("checks") or []), str(r.get("head") or r.get("fix") or "")[:160]))
        elif r.get("kind") == "submit_result":
            out.append("- [提交%s] %s: %s" % ("成功" if r.get("ok") else "失败",
                       r.get("slug"), str(r.get("tail") or "")[:160]))
        else:
            out.append("- [%s] %s: %s" % (r.get("action") or r.get("kind"), r.get("slug"),
                       str(r.get("why") or "")[:160]))
    return "\n".join(out)

def quickfix(bot, a):
    """确定性修复器：不烧模型，只处理"模式明确、可验证"的错。
    目前覆盖：NameError: name 'X' is not defined 且 X 是标准库/已装模块 → 补 import。
    返回 {"result": "fixed"|"stale", ...} 或 None（交给模型）。"""
    if a.get("kind") != "generic_error":
        return None
    ev = a.get("evidence") or {}
    err = str(ev.get("err") or "") + " " + str(ev.get("tb") or "")
    m = re.search(r"(?:NameError:\s*)?name '([A-Za-z_]\w*)' is not defined", err)
    if not m:
        return None
    name = m.group(1)
    paths = re.findall(r"([A-Za-z]:\\[^\s\"']+?\.py)", ev.get("tb") or "") or \
            re.findall(r"([A-Za-z]:\\[^\s\"']+?\.py)", str(ev.get("err") or ""))
    if not paths:
        # 没有 traceback（很多错误被 try/except 吞掉只记了 err）：
        # 全仓扫一遍，谁在用 X. 却没 import，才算真没修
        offenders = []
        for f in ROOT.glob("*.py"):
            if f.name.startswith(("test", "_", "chk", "t2", "st", "tj", "mindtest")):
                continue
            try:
                src = f.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            if _free_name(f, name):
                offenders.append(f.name)
        if offenders:
            return None
        return {"result": "stale", "why": "%s 在所有模块里都已导入，属旧日志" % name,
                "file": ",".join(sorted(f.name for f in ROOT.glob("*.py"))[:3])}
    path = pathlib.Path(paths[-1])
    try:
        if not path.exists() or ROOT not in path.parents:
            return None
        src = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    if re.search(r"^\s*(import %s\b|from %s import)" % (name, name), src, re.M):
        return {"result": "stale", "why": "%s 已经 import 过了，这条是旧日志" % name,
                "file": str(path)}
    try:
        if importlib.util.find_spec(name) is None:
            return None  # 不是可用模块，别乱加
    except Exception:
        return None
    lines = src.splitlines()
    idx = 0
    for i, ln in enumerate(lines[:60]):
        if ln.startswith("import ") or ln.startswith("from "):
            idx = i + 1
    idx = max(idx, 1)
    new_src = "\n".join(lines[:idx] + ["import %s" % name] + lines[idx:])
    if src.endswith("\n"):
        new_src += "\n"
    tmp = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                         encoding="utf-8") as f:
            f.write(new_src)
            tmp = f.name
        py_compile.compile(tmp, doraise=True)
    except Exception:
        return None
    finally:
        try:
            if tmp:
                os.unlink(tmp)
        except Exception:
            pass
    try:
        bak = ROOT / "evolve" / "backups" / ("quickfix-%s-%s"
                                             % (time.strftime("%Y%m%d-%H%M%S"), path.name))
        bak.parent.mkdir(parents=True, exist_ok=True)
        bak.write_text(src, encoding="utf-8")
        path.write_text(new_src, encoding="utf-8")
        FLAG.write_text("quickfix", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"result": "error", "why": str(e)[:200]}
    return {"result": "fixed", "why": "补上 import %s" % name, "file": str(path),
            "backup": str(bak)}

def _free_name(path, name):
    """文件里是否真的把 name 当变量用、却没 import（用 AST 判断，不受字符串干扰）。"""
    try:
        src = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src)
    except Exception:
        return False
    imported = False
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for al in n.names:
                if (al.asname or al.name.split(".")[0]) == name:
                    imported = True
        elif isinstance(n, ast.ImportFrom):
            for al in n.names:
                if (al.asname or al.name) == name:
                    imported = True
    if imported:
        return False
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and getattr(n.ctx, "ctx", "") == "Load" and n.id == name:
            return True
    return False


# ---------------- 自扩展：值班工程师自己加探测规则 ----------------
RULES_F = STATE / "mind_rules.json"


def rules_load():
    try:
        return json.loads(RULES_F.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []


def rules_save(rows):
    try:
        RULES_F.parent.mkdir(parents=True, exist_ok=True)
        if RULES_F.exists():
            shutil.copy2(RULES_F, RULES_F.with_suffix(".bak"))
        RULES_F.write_text(json.dumps(rows[:20], ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except Exception:
        return False


def _hit(rule, ev, tks, now, window_override=None):
    """执行一条声明式规则，返回命中的 {slug, evidence} 列表。规则格式受限，不做任意代码。"""
    out = []
    w = float(window_override or rule.get("window_min") or 120) * 60
    win = [e for e in ev if now - _epoch(e.get("t")) < w]
    if "field" in rule:  # 任务字段阈值
        for s, t in (tks or {}).items():
            t = t or {}
            if rule.get("status_in") and t.get("status") not in rule["status_in"]:
                continue
            try:
                v = float(t.get(rule["field"]) or 0)
            except Exception:
                continue
            op, th = rule.get("op") or ">", float(rule.get("value") or 0)
            ok = {">": v > th, ">=": v >= th, "<": v < th, "<=": v <= th}.get(op, False)
            if ok:
                out.append({"slug": s, "evidence": {rule["field"]: v, "op": op, "value": th}})
        return out
    name = rule.get("event")
    suffix = rule.get("event_suffix")
    subs = [e for e in win
            if (not name or e.get("event") == name)
            and (not suffix or str(e.get("event") or "").endswith(suffix))]
    if rule.get("err_contains"):
        need = [str(x) for x in rule["err_contains"]]
        subs = [e for e in subs
                if any(n in (str(e.get("err") or "") + str(e.get("why") or "")
                             + str(e.get("tail") or "")) for n in need)]
    if rule.get("status_in"):
        subs = [e for e in subs if e.get("status") in rule["status_in"]]
    gb = rule.get("group_by")
    if gb:
        buckets = {}
        for e in subs:
            k = str(e.get(gb) or "")
            buckets.setdefault(k, []).append(e)
        for k, rows in buckets.items():
            if len(rows) >= int(rule.get("min_count") or 2):
                out.append({"slug": k, "evidence": {"count": len(rows),
                                                    "last": str(rows[-1].get("t") or "")}})
        return out
    seen = set()
    for e in subs:
        s = str(e.get("slug") or "")
        if s in seen:
            continue
        seen.add(s)
        out.append({"slug": s, "evidence": {"t": e.get("t"), "event": e.get("event"),
                                            "err": str(e.get("err") or "")[:200]}})
    return out


def detect_rules(bot, ev, tks):
    out = []
    for r in rules_load():
        try:
            hits = _hit(r, ev, tks, time.time())
        except Exception as e:  # noqa: BLE001
            hits = []
            try:
                bot.state.log("mind_rule_error", id=r.get("id"), err=str(e)[:160])
            except Exception:
                pass
        for h in hits[:5]:
            out.append({"sig": "rule:%s:%s" % (r.get("id"), h.get("slug")),
                        "kind": r.get("kind") or "custom",
                        "slug": h.get("slug") or "",
                        "evidence": {"rule": r.get("id"), "why": r.get("why"), **h.get("evidence", {})}})
    return out


EXTEND_SYS = """你是同一个值班机器人的"规则作者"。你的任务不是修代码，而是把它这次的发现
写成一条**声明式规则**，让它以后自己就能认出来，不用每次重新推理。

只输出 JSON：
{"id":"小写下划线，<=24字符",
 "why":"这条规则在防什么（一句话）",
 "kind":"给这类异常起的名字",
 "rule":{"event":"事件名，可省","event_suffix":"如 _error，可省",
         "err_contains":["错误文本片段"],"status_in":["状态"],
         "window_min":120,"group_by":"slug","min_count":2,
         "field":"任务字段","op":">","value":123}}

规则只能是三种之一：
 A 事件规则：指定 event 或 event_suffix，可选 err_contains/status_in；
 B 计数规则：再加 group_by + min_count（同一对象在窗口内重复多少次算异常）；
 C 字段规则：不写 event，写 field + op + value（对 tasks 里的数值字段设阈值）。

纪律：必须能被现有日志/状态直接判定，不猜；不准写代码；不准要求新数据源；
优先用 err_contains 收窄，别写成什么都匹配；id 不得与已有规则重复。"""


def extend(bot, a, why=""):
    """把一个已确诊的问题沉淀成一条常驻规则；写前先拿当前日志做干跑验证。"""
    st = _budget(bot)
    if int(st.get("extended") or 0) >= 3:
        return None
    rows = rules_load()
    if len(rows) >= 20:
        return None
    ev = journal(500)
    tks = tasks(bot)
    schema = {}
    for e in ev[-300:]:
        schema.setdefault(str(e.get("event")), set()).update(list(e.keys()))
    payload = {"anomaly": a, "note": why, "existing_rules": [r.get("id") for r in rows],
               "journal_schema": {k: sorted(v)[:12] for k, v in list(schema.items())[:40]},
               "sample": [{k: e.get(k) for k in ("t", "event", "slug", "status", "err")}
                          for e in ev[-25:]]}
    try:
        bot.ensure_llm("mind-rule")
        d = bot.llm.json([{"role": "system", "content": EXTEND_SYS},
                          {"role": "user", "content": json.dumps(payload, ensure_ascii=False)[:9000]}],
                         max_tokens=700, tag="mind-rule")
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("mind_extend_error", err=str(e)[:160])
        except Exception:
            pass
        return None
    if not isinstance(d, dict) or not isinstance(d.get("rule"), dict):
        return None
    rid = re.sub(r"[^a-z0-9_]", "", str(d.get("id") or "")[:24])
    if not rid or rid in {r.get("id") for r in rows}:
        return None
    rule = dict(d["rule"])
    rule.update({"id": rid, "kind": d.get("kind") or "custom", "why": d.get("why") or "",
                 "at": _now()})
    # 干跑：必须能在当前日志/状态里命中至少一次，否则视为臆造，不落盘
    try:
        # 干跑放宽：窗口按 24 小时、计数阈值按 1（单次发生也算真实，规则本身仍保留原阈值）
        _probe = dict(rule)
        if _probe.get("min_count"):
            _probe["min_count"] = 1
        hits = _hit(_probe, ev, tks, time.time(), window_override=1440)
    except Exception as _he:
        hits = []
        try:
            bot.state.log("mind_extend_dryrun_exc", id=rid, err=str(_he)[:160])
        except Exception:
            pass
    if not hits:
        try:
            bot.state.log("mind_extend_rejected", id=rid, why="24h 干跑无命中",
                          rule=json.dumps(rule, ensure_ascii=False)[:400])
        except Exception:
            pass
        return None
    rows.append(rule)
    if not rules_save(rows):
        return None
    st["extended"] = int(st.get("extended") or 0) + 1
    try:
        bot.state.log("mind_extend", id=rid, kind=rule["kind"], hits=len(hits),
                      why=str(rule.get("why"))[:160])
        bot.state.save()
        add_case({"at": _now(), "sig": "rule:%s" % rid, "symptom": "规则自扩展",
                  "kind": rule["kind"], "slug": "", "root_cause": rule.get("why"),
                  "evidence": {"rule": rule, "dry_run_hits": len(hits)},
                  "confidence": 0.8, "fix_type": "rule", "resolved": True,
                  "verify": "再次出现同类事件时由 rule:%s 直接命中" % rid})
    except Exception:
        pass
    return rule
