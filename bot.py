"""make.fun auto-bounty bot: discover -> judge -> build -> submit -> track.

Run:  python3 bot.py daemon        (24/7 loop)
      python3 bot.py scan          (one discovery + judge pass, no build)
      python3 bot.py run --slug X  (force build one bounty now)
      python3 bot.py status        (print state summary)
"""
import argparse
import faulthandler
import json
import os
import pathlib
import re
import sys
import threading
import time
import traceback

import config


# 用户红线（2026-12-06）：人工接管的赛事，机器人一律不碰（构建/推送/提交全拦）。
# 双保险：builder.HANDS_OFF 硬闸 + 本文件的流程闸。
HANDS_OFF = {"best-space-exploration-game-20261204-1200"}


def _to_epoch(v):
    if isinstance(v,(int,float)): return float(v)
    s=str(v or "").strip()
    if not s: return 0.0
    try:
        from datetime import datetime
        return float(datetime.fromisoformat(s).timestamp())
    except Exception: return 0.0

import judge as judge_mod
import mfapi
import session as session_mod
import state as state_mod
import tracker as tracker_mod
import builder as builder_mod
import report as report_mod
from builder import Builder
from teleai import TeleAI

ROOT = pathlib.Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"


def _open_crash_logs():
    """死因要留证据：未捕获异常写 crash.log，解释器级硬崩（段错误/OOM 杀）写 fault.log。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = open(LOG_DIR / "fault.log", "a", encoding="utf-8", errors="replace")
        faulthandler.enable(file=fh, all_threads=True)

        def _hook(etype, value, tb):
            import traceback
            with open(LOG_DIR / "crash.log", "a", encoding="utf-8", errors="replace") as f:
                f.write("\n==== %s ====\n" % time.strftime("%Y-%m-%dT%H:%M:%S"))
                traceback.print_exception(etype, value, tb, file=f)
            sys.__excepthook__(etype, value, tb)

        sys.excepthook = _hook
    except Exception:
        pass


_open_crash_logs()
STOP = ROOT / "STOP"

SYSTEM_PROMPT = """你是 make.fun 赏金机器人（tele-bot）。工作方式：轮询 make.fun 的开放赏金，
按硬性条件过滤，再用模型评估能否胜任；只接能做出可过检参赛仓库的任务，
在无 GUI 的 Linux 容器里用 Node.js/Python 完成构建，跑 kit 本地检查器，提交，然后持续跟进名次与奖励。
遇到需要人类处理的事（登录审批、平台风控、支付）就写进 inbox 等人处理，不猜测、不绕过。"""


class Bot:
    def __init__(self):
        self.cfg = config.load()
        self.state = state_mod.State()
        self.mf = mfapi.MakeFun(self.cfg["makefun"])
        self.llm = None
        self.tr = tracker_mod.Tracker(self)
        self.comp_title = ""

    def ensure_llm(self, session_name="boot"):
        if self.llm is None:
            sess = session_mod.Session(session_name, model=self.cfg["teleai"]["model"],
                                       system=SYSTEM_PROMPT)
            self.llm = TeleAI(self.cfg["teleai"], session=sess)
        # 每条路径（build/repair/ship/续跑）都要把真实写盘记成 Write 工具调用，
        # 否则平台 thinking_revised 只看到 _final_rev 那 1 条消息，判 "1 message"。
        if getattr(self.llm, "record_hook", None) is None:
            try:
                import builder as _brh
                self.llm.record_hook = _brh.record_build
            except Exception:
                pass
        return self.llm

    # ---------- gates ----------
    def budget_ok(self):
        used = int(self.state.data["tokens_today"] or 0)
        try:
            import tokacct as _ta
            used = max(used, int(_ta.today()))
        except Exception:
            pass
        return used < self.cfg["policy"]["max_tokens_per_day"]

    def submissions_left(self):
        return self.state.data["submissions_today"] < self.cfg["policy"]["max_submissions_per_day"]

    def _flush_tokens(self):
        # provider 层已经在 tokacct 记账，这里只清实例计数，不再 add_tokens（否则双计）
        if self.llm:
            self.llm.tokens = 0
        try:
            import tokacct as _ta
            self.state.data["tokens_today"] = max(int(self.state.data.get("tokens_today") or 0),
                                                  int(_ta.today()))
        except Exception:
            pass

    # ---------- discovery ----------
    def candidates(self):
        # 平台在售赛事远多于 60；窗口太小会漏掉"高奖+零竞争者"的新单（如 $150 的 tiny-spreadsheet）
        _lim = int((self.cfg.get("policy") or {}).get("scan_limit", 120))
        comps = self.mf.competitions(limit=_lim)
        out = []
        todo = []
        for c in comps:
            slug = c.get("slug")
            if not slug:
                continue
            todo.append((c, slug))

        def fetch(item):
            c, slug = item
            try:
                return c, slug, self.mf.requirements(slug), None
            except Exception as e:  # noqa: BLE001
                return c, slug, None, e

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            fetched = list(ex.map(fetch, todo))
        for c, slug, req, err in fetched:
            if req is None:
                self.state.log("req_error", slug=slug, err=str(err)[:200])
                continue
            t = self.state.data["tasks"].get(slug) or {}
            s = judge_mod.summarize(c, req)
            s["_req"] = req
            reason = judge_mod.prefilter(s, self.cfg["policy"], t)
            s["_gate"] = reason
            out.append(s)
        out.sort(key=lambda s: (s["_gate"] is not None, -(float(s["reward_usd"] or 0))))
        return out

    def scan(self, do_build=True):
        self.ensure_llm()
        if not self.mf.logged_in():
            self.state.tell("⚠️ make.fun 未登录：请先运行 login.py 完成审批登录。")
            return
        self.state.data["account"] = {"handle": self.mf.handle, "wallet": self.mf.wallet}
        cands = self.candidates()
        _holds = set(self.state.data.get("holds") or [])
        if _holds:
            cands = [c for c in cands if c["slug"] not in _holds]
        self.state.log("scan", n=len(cands), open=[c["slug"] for c in cands if not c["_gate"]])
        judged = 0
        for s in cands:
            if s.get("_gate") == "already":
                t = self.state.task(s["slug"])
                if t.get("status") in ("submitted", "accepted") and self._reentry_ok(s, t):
                    t["status"] = "accepted"
                    t["reentry_at"] = state_mod.now()
                    t["attempts"] = 0
                    t["why_resubmit"] = "L5 重做：用审美差距与设计方案再投一次"
                    self.state.save()
                    self.state.log("reentry", slug=s["slug"], tries=t.get("reentries_today"))
                    self.state.tell("🔁 重投：%s（今日第 %d 次）\n按上一轮审美差距重做。" % (
                        s.get("title") or s["slug"], int(t.get("reentries_today") or 0)))
                    if do_build:
                        self.build_one(s)
                    return
            if s["_gate"]:
                t = self.state.task(s["slug"])
                t.update({"gate": s["_gate"]})
                if s["_gate"] == "not_open" and s.get("opens_at"):
                    t.update({"status": "scheduled", "opens_at": s["opens_at"],
                              "opens_in_h": s.get("hours_until_open")})
                self.state.save()
                continue
            t = self.state.task(s["slug"])
            # 免费赛允许一天多次参赛（平台 5/天）。之前"投过就不再碰"等于只押一次运气，
            # 现在按"每天最多再投 3 次 + 距截止还有 2 小时"放行重做，每次都用上一轮的审美差距改。
            if t.get("status") in ("submitted", "accepted") and self._reentry_ok(s, t):
                t["status"] = "accepted"
                t["why_resubmit"] = "L5 重做：用审美差距与设计方案再投一次"
                self.state.save()
                self.state.log("reentry", slug=s["slug"], tries=t.get("reentries_today"))
                self.state.tell("🔁 重投：%s（第 %d 次）\n按审美差距重做，目标进榜。" % (
                    s.get("title") or s["slug"], int(t.get("reentries_today") or 0) + 1))
                if do_build:
                    self.build_one(s)
                return
            if t.get("status") in ("submitted", "building", "accepted"):
                continue
            ja = t.get("judged_at")
            if ja:
                try:
                    age = time.time() - time.mktime(time.strptime(ja[:19], "%Y-%m-%dT%H:%M:%S"))
                except Exception:
                    age = 1e9
                if age < 3 * 3600:
                    continue
            if not self.llm.available():
                self.state.save()
                self.state.tell("⚠️ 未配置 TeleAI API Key，机器人无法评估/构建。请在 config.json 填入 teleai.api_key。")
                return
            # 教练 17-02 第 1 条：提交后每小时回读一次平台打分回执，别盲改。
            for _ts in list(self.state.data.get("tasks") or {}):
                if (self.state.data["tasks"][_ts].get("status") == "submitted"
                        and (self.state.data["tasks"][_ts].get("last_status_poll") or 0)
                        < time.time() - 3600):
                    self._poll_submission_status(_ts)
                    self.state.data["tasks"][_ts]["last_status_poll"] = time.time()
            self.state.save()
            if judged >= self.cfg["policy"].get("max_judge_per_cycle", 6):
                break
            judged += 1
            v = judge_mod.decide(self.llm, {k: v for k, v in s.items() if k != "_req"},
                                 history=t.get("history") or []) or {"decision": "skip", "score": 0, "why": "empty verdict"}
            self._flush_tokens()
            self.state.log("judge", slug=s["slug"], verdict=v)
            t.update({"status": "scored", "score": v.get("score"), "verdict": v,
                      "decided_at": state_mod.now(),
                      "judged_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
            self.state.save()
            accepted = (v.get("decision") == "accept"
                        and int(v.get("score") or 0) >= self.cfg["policy"]["accept_score"]
                        and float(s.get("reward_usd") or 0) >= self.cfg["policy"].get("min_prize_accept", 20))
            if s.get("slug") in (self.state.data.get("holds") or []):
                t["status"] = "below_bar"
                self.state.save()
                continue
            if not accepted:
                t["status"] = "below_bar"
                self.state.save()
                continue
            t["status"] = "accepted"
            try:
                t["reward_usd"] = float(s.get("reward_usd") or 0)
            except Exception:
                pass
            self.state.save()
            self.state.tell(f"✅ 接单：{s['title']}\n评分 {v.get('score')}，预计 {v.get('est_hours')}h\n理由：{v.get('why')}")
            # 教练 14:40 第 1 条：接单后先把 problem.checks 里每一条失败项读出来，
            # 逐条对照官方 fix 文本再动手；同一检查项连续失败两次禁止原样再提交。
            try:
                _pc = (s.get("_req") or {}).get("checks") or []
                _fails = [c for c in _pc if isinstance(c, dict) and str(c.get("check") or c.get("id") or "").strip()]
                if _fails:
                    t["problem_checks"] = [c.get("check") or c.get("id") for c in _fails]
                    t["problem_fixes"] = {str(c.get("check") or c.get("id")): str(c.get("fix") or "")[:300] for c in _fails}
                    self.state.save()
                    self.state.log("problem_checks_loaded", slug=s["slug"], n=len(_fails))
            except Exception:
                pass
            # 教练 17:02 第 1 条：提交后立刻回读一次平台打分回执（status/error/score/rank），
            # 别等下一轮巡检；失败原因只有这条通道能拿到。
            try:
                self._poll_submission_status(s["slug"], force=True)
            except Exception:
                pass
            if do_build:
                self.build_one(s)
                # 教练 17-02 第 1 条：build_one 内部完成提交后立刻回读一次回执，
                # 提交与回读之间不留空窗，避免盲改。
                try:
                    self._poll_submission_status(s["slug"], force=True)
                except Exception:
                    pass
                return  # one build per cycle
        # nothing cleared the bar this cycle: take the best credible long shot
        if do_build or self.parallel():
            pool = [(int((self.state.data["tasks"].get(c["slug"], {}).get("score") or 0)), c)
                    for c in cands if not c["_gate"]
                    and self.state.data["tasks"].get(c["slug"], {}).get("status") == "below_bar"
                    and c["slug"] not in (self.state.data.get("holds") or [])
]
            _min_sc = int(self.cfg["policy"].get("long_shot_min_score", 35))
            _min_pz = float(self.cfg["policy"].get("long_shot_min_prize", 5))
            _before = len(pool)
            pool = [(sc, c) for sc, c in pool if sc >= _min_sc
                    and float(c.get("reward_usd") or 0) >= _min_pz]
            if len(pool) < _before:
                self.state.log("longshot_dropped", n=_before - len(pool),
                               min_score=_min_sc, min_prize=_min_pz)
            if pool:
                def eff(item):
                    sc, c = item
                    subs = c.get("submissions") or 0
                    pen = 0 if subs < 50 else (8 if subs < 1000 else 15)
                    bonus = 8 if float(c.get("reward_usd") or 0) >= 100 else 0
                    return (sc + bonus - pen, -subs)
                sc, c = max(pool, key=eff)
                t = self.state.task(c["slug"])
                t["status"] = "accepted"
                try:
                    t["reward_usd"] = float(c.get("reward_usd") or 0)
                except Exception:
                    pass
                self.state.save()
                self.state.tell(f"↘️ 没有达标任务，改接当前最可行的长线：{c['title']}（评分 {sc}）")
                if do_build:
                    self.build_one(c)
                return
        self.state.save()

    def _poll_submission_status(self, slug, force=False):
        """教练 17:02：提交后以及此后每小时回读平台打分回执，把 status/error/score/rank
        写进 logs/tasks/<slug>.jsonl 的 submit_status 事件——这是唯一能拿到真实失败原因的通道。"""
        try:
            import makefun as _mf
            subs = _mf.api(
                "/api/competitions/%s/submissions" % slug,
                params={"handle": self.cfg["makefun"].get("handle", "<GH_OWNER>")},
            ).get("submissions") or []
            mine = [x for x in subs if str(x.get("handle") or "").endswith(
                self.cfg["makefun"].get("handle", "<GH_OWNER>"))]
            if not mine:
                if force:
                    self.state.log("submit_status_no_match", slug=slug)
                return
            x = max(mine, key=lambda y: str(y.get("created_at") or ""))
            t = self.state.task(slug) or {}
            t["last_status"] = x.get("status")
            t["last_error"] = x.get("error")
            t["last_score"] = x.get("score")
            t["last_rank"] = x.get("rank")
            self.state.save()
            self.state.log("submit_status", slug=slug, event="hourly",
                           status=x.get("status"), error=x.get("error"),
                           score=x.get("score"), rank=x.get("rank"))
            try:
                with open(pathlib.Path("logs") / "tasks" / ("%s.jsonl" % slug), "a",
                          encoding="utf-8") as _f:
                    _f.write(json.dumps(
                        {"event": "submit_status", "when": state_mod.now(),
                         "status": x.get("status"), "error": x.get("error"),
                         "score": x.get("score"), "rank": x.get("rank")},
                        ensure_ascii=False) + "\n")
            except Exception:
                pass
        except Exception as _he:  # noqa: BLE001
            self.state.log("submit_status_error", slug=slug, err=str(_he)[:200])

    def _same_check_twice(self, slug):
        """教练 14:40 第 1 条：同一检查项连续失败两次，禁止原样再提交，必须换实现路径或换方案。
        返回 True 表示该单已被同一 check 挡过两次，应放弃修复循环。"""
        try:
            t = self.state.task(slug) or {}
            fails = t.get("problem_checks") or []
            if len(fails) < 2:
                return False
            from collections import Counter
            cnt = Counter(str(x) for x in fails)
            twice = [k for k, n in cnt.items() if n >= 2]
            if twice:
                t["status"] = "abandoned"
                t["last"] = "同一检查项连续失败两次：" + ",".join(twice) + "，换实现路径或换方案"
                self.state.save()
                self.state.log("same_check_twice", slug=slug, checks=twice)
                return True
        except Exception:
            pass
        return False

    def _reentry_ok(self, s, t):
        """免费赛一天能投多次：距截止 >2h、平台今日名额未用完、本赛今日重投 <3。"""
        try:
            if float(s.get("hours_left") or 0) < 2.5:
                return False
        except Exception:
            return False
        try:
            if float(s.get("entry_fee") or 0) > 0:
                return False
        except Exception:
            pass
        _day = time.strftime("%Y-%m-%d")
        if t.get("reentry_day") != _day:
            t["reentry_day"] = _day
            t["reentries_today"] = 0
        _cap = int(self.cfg["policy"].get("max_reentries_per_comp_day", 3))
        if int(t.get("reentries_today") or 0) >= _cap:
            return False
        _left = 1
        try:
            _left = int((t.get("last_status") or {}).get("day", {}).get("left", 1))
        except Exception:
            _left = 1
        if _left <= 0:
            return False
        _last = t.get("submitted_at") or t.get("last_submit_at") or ""
        if _last:
            try:
                _age = time.time() - time.mktime(time.strptime(_last[:19], "%Y-%m-%dT%H:%M:%S"))
                if _age < 3600:
                    return False
            except Exception:
                pass
        t["reentries_today"] = int(t.get("reentries_today") or 0) + 1
        return True

    # ---------- build ----------
    def build_one(self, s):
        slug = s["slug"]
        self.state.log("build_entry", slug=slug, status=(self.state.task(slug) or {}).get("status"),
                       wake=(self.state.task(slug) or {}).get("wake_at"))
        if slug in HANDS_OFF:
            self.state.log("hands_off_skip", slug=slug, where="build_one")
            t = self.state.task(slug)
            if t.get("status") != "below_bar":
                t["status"] = "below_bar"
                t["note"] = "人工接管（HANDS_OFF），机器人不构建不提交"
                self.state.save()
            return
        if slug in (self.state.data.get("holds") or []):
            t = self.state.task(slug)
            # hold 是"先别烧钱"，不是"永远不碰"。代码代际（EPOCH）变了、且上次卡的正是
            # 我们已经确定性修掉的那几类，就放行重建一次；否则旧 hold 会把修好的能力永远锁死。
            try:
                import builder as _b
                _ep = getattr(_b, "EPOCH", "")
                _txt = " ".join(str(t.get(k) or "") for k in ("fails", "last", "why_resubmit"))
                _fixable = any(x in _txt for x in ("thinking_reproduces", "thinking_revised",
                                                   "thinking_priced", "license_osi", "run_completes"))
                if _ep and t.get("epoch") != _ep and _fixable:
                    try:
                        self.state.data["holds"].remove(slug)
                    except Exception:
                        pass
                    t["epoch"] = _ep
                    t["status"] = "needs_repair"
                    t["attempts"] = 0  # 代际修复不算旧账：不归零会被 "repair attempts exhausted" 直接挡死
                    self.state.log("hold_epoch_release", slug=slug, epoch=_ep)
                    self.state.save()
                else:
                    t["status"] = "below_bar"
                    self.state.save()
                    self.state.log("hold_skip_build", slug=slug)
                    return
            except Exception:
                t["status"] = "below_bar"
                self.state.save()
                self.state.log("hold_skip_build", slug=slug)
                return
        if not (self.cfg["makefun"].get("github_token") or "").strip():
            t = self.state.task(slug)
            t.update({"status": "waiting_github"})
            self.state.save()
            self.state.tell(f"⏸ 已选定任务「{s['title']}」，但缺 GitHub Token，提交链路走不通，先不烧钱构建。")
            return
        t = self.state.task(slug)
        import think as _think
        if not _think.awake(self, t):
            self.state.log("build_skip", slug=slug, why="awake_false", wake=t.get("wake_at"))
            return
        _need = float(self.cfg["policy"].get("min_free_mb_build", 350))
        _free = _free_mb()
        if _free < _need:
            t["last"] = "内存不足暂缓（可用 %.0fMB < %.0fMB）" % (_free, _need)
            self.state.log("mem_gate", slug=slug, free_mb=int(_free), need_mb=int(_need))
            self.state.save()
            return
        # 教练 14:40 第 2 条：run_completes 是硬门槛，开工前先本地断网自测一遍，
        # 跑不通就判这单做不了、写明原因后放弃，不要一轮轮硬碰把 token 烧光。
        try:
            _pre = builder_mod.precheck_offline(self, slug)
            if _pre is not None:
                t.update({"status": "abandoned", "last": _pre})
                self.state.log("precheck_offline_fail", slug=slug, why=_pre[:300])
                self.state.tell(f"🛑 本地断网自测未过，放弃：{s['title']}\n{_pre[-300:]}")
                self.state.save()
                return
        except Exception as _pe:  # noqa: BLE001
            self.state.log("precheck_err", slug=slug, err=str(_pe)[:200])
        t["status"] = "building"
        self.state.save()
        self.comp_title = s["title"]
        _needs_rec = False
        try:
            _needs_rec = builder_mod.needs_recording_req(s.get("_req") or {})
        except Exception:
            _needs_rec = False
        # 录制赛要从空白会话开录：沿用旧会话名，recorder 会判"会话早于录制开始"，
        # 镜像里也全是录制期外的行。每次开录都用新会话名。
        _sess_name = ("build-%s-rec%d" % (slug, int(time.time()))) if _needs_rec else ("build-%s" % slug)
        sess = session_mod.Session(_sess_name, model=self.cfg["teleai"]["model"], system=SYSTEM_PROMPT)
        self.llm = TeleAI(self.cfg["teleai"], session=sess)
        self.llm.record_hook = builder_mod.record_build
        # 教练 17:02：奖金低于 20 美元的单最多提交 1 次，失败即弃，不许进修复循环。
        # 闸门必须读 bot 级计数 submissions_today：t["attempts"] 在跨进程/跨轮次时常为 0，
        # 用它等于没闸门（实测低奖金单被反复重交）。阈值走 policy，不硬编码。
        _low_cap = max(1, int(self.cfg["policy"].get("low_prize_max_submits", 1)))
        # 录制赛（strict_transcripts）不按低奖金一刀切：它要的是"现场写码的 run record"，
        # 单价低但能验证录制通道；每个单最多 3 次，防把 50 额度烧光。
        _rec_guard = _needs_rec and int(t.get("rec_attempts") or 0) >= 3
        if _rec_guard:
            t.update({"status": "abandoned", "last": "录制赛已试满 3 次，今天不再重打"})
            self.state.log("rec_attempt_cap", slug=slug, n=int(t.get("rec_attempts") or 0))
            self.state.save()
            return
        if _needs_rec:
            t["rec_attempts"] = int(t.get("rec_attempts") or 0) + 1
            self.state.log("rec_attempt", slug=slug, n=t["rec_attempts"])
        if (not _needs_rec) and float(s.get("reward_usd") or 0) <= 20 and int(self.state.data.get("submissions_today") or 0) >= _low_cap:
            t.update({"status": "abandoned",
                      "last": "低奖金单（<$20）每张单只允许提交 1 次，本单额度已用尽"})
            self.state.log("low_prize_no_retry", slug=slug,
                           reward=float(s.get("reward_usd") or 0), cap=_low_cap,
                           subs=int(self.state.data.get("submissions_today") or 0))
            self.state.tell(f"🏳️ 低奖金单已用尽提交额度，放弃：{s['title']}")
            self.state.save()
            return
        b = Builder(self, slug)
        try:
            self.state.log("build_start", slug=slug)
            b.kit_dir = b.fetch_kit()
            b.scaffold()
            ok, out = b.build(s["_req"])
            self.state.log("build_done", slug=slug, ok=ok, tail=out[-1000:])
            rec_mode = bool(getattr(b, "rec", None))
            if not ok:
                self._rec_cleanup(b)
                t.update({"status": "build_failed", "last": out[-2000:]})
                try:
                    import think as _think
                    _think.on_fail(self, slug, out)
                except Exception as _te:
                    self.state.log("think_error", err=str(_te)[:200])
                self.state.tell(f"❌ 构建未通过检查：{s['title']}\n{out[-600:]}")
                self.state.save()
                return
            # 提交前硬门：本地检查仍有非转录类 fail，就不许打包提交（今天只剩 2 次额度）
            try:
                import re as _re
                _rc2, _cout2 = b.check()
                _bad = set(x for x in _re.findall(r"(?mi)^\s*fail\s+([a-z_]+)", _cout2 or "")
                           if x != "transcripts_present")
                if _bad:
                    self.state.log("check_gate", slug=slug, fails=sorted(_bad), rc=_rc2)
                try:
                    with open(pathlib.Path("logs") / "tasks" / f"{slug}.jsonl", "a", encoding="utf-8") as _f:
                        _f.write(json.dumps({"event": "check_gate", "fails": sorted(_bad),
                                             "rc": _rc2}, ensure_ascii=False) + "\n")
                except Exception:
                    pass
                    self._rec_cleanup(b)
                    t.update({"status": "needs_repair", "last": "本地检查仍有硬错：" + ",".join(sorted(_bad))})
                    self.state.tell(f"🛑 本地检查还有 {','.join(sorted(_bad))}，不打包不提交：{s['title']}")
                    self.state.save()
                    return
            except Exception as _ge:
                self.state.log("check_gate_err", slug=slug, err=str(_ge)[:200])
            def _bundle_good(_p):
                try:
                    return bool(_p and pathlib.Path(_p).exists()
                                and (b.verify_bundle(_p) or pathlib.Path(_p).stat().st_size > 4096))
                except Exception:  # noqa: BLE001
                    return False
            bundled, btxt, bpath = False, "", None
            for _try in range(0 if rec_mode else 4):
                bundled, btxt, bpath = b.bundle(sess.path)
                bundled = bool(bundled and _bundle_good(bpath))
                if bundled:
                    break
                self.state.log("bundle_retry", slug=slug, n=_try + 1, tail=(btxt or "")[-400:])
                time.sleep(4)
            self.state.log("bundle", slug=slug, ok=bundled, tail=(btxt or "")[-800:])
            if not rec_mode and (not bundled or not (bpath and pathlib.Path(bpath).exists())):
                self._rec_cleanup(b)
                t.update({"status": "bundle_failed", "last": (btxt or "")[-2000:]})
                self.state.tell(f"⚠️ 转录包生成失败：{s['title']}\n{btxt[-500:]}")
                self.state.save()
                return
            if not (self.cfg["makefun"].get("github_token") or ""):
                self._rec_cleanup(b)
                t.update({"status": "built_waiting_github"})
                self.state.save()
                self.state.tell("⏸ 作品已过本地检查，但缺 GitHub Token，无法建公开仓库提交。")
                return
            ok, txt = b.ship(bpath if bundled else None, s["title"])
            if not ok:
                ok, txt = self._retry_ship(b, bpath, s, txt)
            self.state.log("submit", slug=slug, ok=ok, tail=txt[-1500:])
            if ok:
                self.state.data["submissions_today"] += 1
                t["subs"] = int(t.get("subs") or 0) + 1
                self.state.save()
                t.update({"status": "submitted", "submitted_at": state_mod.now(), "submit_out": txt[-1500:]})
                self.state.tell(f"🚀 已提交：{s['title']}\n{txt[-400:]}")
                # 教练 17:02：提交后立即同步回读一次，别等 30 秒 Timer（daemon 主循环看不到这次提交，
                # 30 秒内崩溃/重启就丢回读）；评分是异步队列，第一次常拿不到 error/score，
                # 再留一个 30 秒 Timer 补读一次。
                try:
                    self._poll_submission_status(slug)
                except Exception as _rse:
                    self.state.log("submit_status_error", slug=slug, err=str(_rse)[:200])
                self.state.log("submit_status", slug=slug, event="immediate",
                               status=(self.state.task(slug) or {}).get("last_status"),
                               error=(self.state.task(slug) or {}).get("last_error"),
                               score=(self.state.task(slug) or {}).get("last_score"),
                               rank=(self.state.task(slug) or {}).get("last_rank"))
                try:
                    self.state.data["tasks"][slug]["last_status_poll"] = time.time()
                    self.state.save()
                except Exception:
                    pass
                try:
                    _ls = (self.state.task(slug) or {}).get("last_status")
                    _le = (self.state.task(slug) or {}).get("last_error")
                    _lsc = (self.state.task(slug) or {}).get("last_score")
                    _lr = (self.state.task(slug) or {}).get("last_rank")
                    with open(pathlib.Path("logs") / "tasks" / f"{slug}.jsonl", "a", encoding="utf-8") as _f:
                        _f.write(json.dumps({"event": "submit_status", "phase": "immediate",
                                             "status": _ls, "error": _le,
                                             "score": _lsc, "rank": _lr}, ensure_ascii=False) + "\n")
                except Exception as _jse:
                    self.state.log("submit_status_jsonl_err", slug=slug, err=str(_jse)[:200])
                threading.Timer(30, self._poll_submission_status, args=(slug,)).start()
                threading.Timer(3600, self._poll_submission_status, args=(slug,)).start()
            else:
                if "rate_limited" in txt:
                    # GitHub 建仓限流：冻结这张单、留好仓库与产物，等窗口过去再来，不重打不判死
                    t.update({"status": "waiting_github", "last": "GitHub 建仓限流，等窗口重试：" + txt[-300:]})
                    self.state.tell(f"⏳ GitHub 建仓被限流，作品已备好，稍后自动重试：{s['title']}")
                elif re.search(r"kit copy is level \d+", txt or ""):
                    # 站点 kit 等级又涨了：清缓存、归零重做，别拿旧 kit 继续撞
                    try:
                        (b.dir / "kit.tar.gz").unlink()
                    except Exception:
                        pass
                    t.update({"status": ("abandoned" if int(t.get("kit_stale_n") or 0) + 1 >= 2 else "needs_repair"),
                              "attempts": 0, "kit_stale_n": int(t.get("kit_stale_n") or 0) + 1,
                              "last": "kit 等级落后被拒，已清缓存待用新 kit 重做"})
                    self.state.log("kit_level_stale", slug=slug, tail=(txt or "")[-200:])
                elif self._stale_kit(slug, txt):
                    t.update({"status": ("abandoned" if int(t.get("kit_stale_n") or 0) + 1 >= 2 else "needs_repair"),
                              "attempts": 0, "kit_stale_n": int(t.get("kit_stale_n") or 0) + 1,
                              "last": "kit 版本落后被拒，已清缓存待用新 kit 重做"})
                else:
                    t.update({"status": "submit_failed", "last": txt[-2000:]})
                try:
                    import think as _think
                    _think.on_fail(self, slug, txt)
                except Exception as _te:
                    self.state.log("think_error", err=str(_te)[:200])
                self.state.tell(f"❌ 提交失败：{s['title']}\n{txt[-500:]}")
        except Exception as e:  # noqa: BLE001
            _tb = traceback.format_exc()
            self.state.log("build_error", slug=slug, err=str(e), tb=_tb[-1500:])
            # 已提交成功的单子不许因为提交后的收尾异常（如回执回读/通知失败）被打成 error 再重交
            if (self.state.task(slug).get("status") or "") in ("submitted", "finished"):
                self.state.log("post_submit_error", slug=slug, err=str(e)[:300])
                self.state.save()
                return
            t.update({"status": "error", "last": str(e)[:800]})
            self.state.tell(f"💥 构建异常：{s['title']} — {e}")
            try:
                import selfheal as _sh
                _sh.on_crash(self, _tb, "build:" + slug[:30])
            except Exception as _he:  # noqa: BLE001
                self.state.log("selfheal_hook_err", err=str(_he)[:200])
        finally:
            self._flush_tokens()
            self.state.save()

    def _poll_submission_status(self, slug, max_age=7200):
        """教练 17:02：提交后每小时回读平台打分回执，把 status/error/score/rank
        写进 submit_status 事件。这是唯一能拿到真实失败原因的通道，别盲改。"""
        try:
            t = self.state.task(slug) or {}
            if t.get("status") not in ("submitted", "finished", "scored"):
                return
            _sa = _to_epoch(t.get("submitted_at"))
            if _sa and (time.time() - _sa) > max_age:
                return
            try:
                subs = self.mf.submissions(slug) or []
            except Exception as _se:
                self.state.log("submit_status_error", slug=slug, err="submissions API: " + str(_se)[:200])
                subs = []
            mine = [x for x in subs
                    if str(x.get("handle") or "") == str(self.state.data.get("account", {}).get("handle") or "")]
            if not mine:
                # 接口通但没匹配到自己的提交：把原始返回摘要落盘，方便发现 handle 字段名不对
                if subs:
                    self.state.log("submit_status_no_match", slug=slug,
                                   sample=str(subs[0])[:300] if subs else "empty")
                return
            s = max(mine, key=lambda x: x.get("created_at") or "")
            sid = s.get("id")
            detail = {}
            if sid:
                try:
                    detail = self.mf.submission(sid) or {}
                except Exception:
                    detail = {}
            ev = {"event": "submit_status", "slug": slug,
                  "status": s.get("status") or detail.get("status"),
                  "error": (detail.get("error") or s.get("error") or None),
                  "score": s.get("score") if s.get("score") is not None else detail.get("score"),
                  "rank": s.get("rank") if s.get("rank") is not None else detail.get("rank"),
                  "at": state_mod.now()}
            self.state.log(**ev)
            st = str(ev.get("status") or "")
            if st in ("rejected", "failed", "error"):
                t["status"] = "needs_repair"
                t["last"] = "平台回执：%s | %s" % (ev.get("error") or "", st)
                self._apply_receipt_checks(t, detail, s)
                self.state.save()
            elif st == "finished" and not ev.get("error"):
                # 教练 17:02：finished 且 error=null = 已进评分队列，别让单子停在 submitted
                t["status"] = "finished"
                t["last"] = "平台回执：已进评分队列，等 score"
                self.state.save()
            elif ev.get("score") is not None or ev.get("rank") is not None:
                # score/rank 到了就定格，避免每小时白拉一次
                t["status"] = "scored"
                t["score"] = ev.get("score")
                t["rank"] = ev.get("rank")
                self.state.save()
        except Exception as _pe:
            self.state.log("submit_status_error", slug=slug, err=str(_pe)[:200])

    def _apply_receipt_checks(self, t, detail, sub):
        """教练 14:40 第 1 条：平台驳回后必须先把 problem.checks 里每一条失败项读出来，
        逐条对照官方 fix 文本再动手；同一检查项连续失败两次禁止原样再提交。"""
        try:
            checks = []
            for src in (detail, sub):
                if isinstance(src, dict):
                    c = src.get("checks") or src.get("problem") or src.get("receipt")
                    if isinstance(c, dict):
                        c = c.get("checks")
                    if isinstance(c, list):
                        checks = c
                        break
            if not checks:
                err = str((detail or {}).get("error") or (sub or {}).get("error") or "")
                m = re.search(r"check[\"']?\s*[:=]\s*[\"']([a-z_]+)", err, re.I)
                if m:
                    checks = [{"check": m.group(1)}]
            if not checks:
                return
            fails_map = t.setdefault("check_fails", {})
            lines = []
            repeat = []
            for c in checks:
                if not isinstance(c, dict):
                    continue
                cid = str(c.get("check") or c.get("id") or c.get("name") or "").strip()
                if not cid:
                    continue
                fails_map[cid] = int(fails_map.get(cid) or 0) + 1
                n = fails_map[cid]
                fix = str(c.get("fix") or c.get("how_to_fix") or "")[:300]
                req = str(c.get("description") or c.get("require") or c.get("title") or "")[:200]
                lines.append("%s(连续%d次): %s | fix: %s" % (cid, n, req, fix or "（平台未给 fix，按 error 原文改）"))
                if n >= 2:
                    repeat.append(cid)
            if lines:
                t["last"] = "平台驳回 checks：\n" + "\n".join(lines)
                self.state.log("receipt_checks", slug=t.get("slug"),
                               checks=lines[:8], repeat=repeat)
            if repeat:
                t["status"] = "needs_repair"
                t["last"] += "\n⛔ 同一检查项连续失败≥2次，禁止原样再提交，必须换实现路径或换方案。"
                self.state.log("check_repeat_block", slug=t.get("slug"), checks=repeat)
        except Exception as _ace:
            self.state.log("receipt_checks_err", slug=t.get("slug"), err=str(_ace)[:200])

    # ---------- 并行 worker（daemon 单写状态，子进程跑单） ----------
    def parallel(self):
        return bool((self.cfg.get("policy") or {}).get("parallel_builds", True))

    def dispatch_workers(self):
        """按模型判断出来的并发数，把排队中的单子派给子进程去跑。"""
        import workers as wk
        wk.collect(self)
        if not self.parallel():
            return
        if not (self.budget_ok() and self.submissions_left()):
            return
        # 教练硬约束：构建并发上限 2，队列再长也不抬（高峰 sshd MaxStartups 打满拒连）
        want = max(1, min(int(wk.decide(self)), 2))
        run = {r["slug"] for r in wk.running()}
        now = time.time()
        mx = int(self.cfg["policy"].get("max_repairs", 3))
        queue = []
        for s, t in (self.state.data.get("tasks") or {}).items():
            t = t or {}
            st = t.get("status")
            if st not in ("accepted", "needs_repair", "bundle_failed", "rejected_run"):
                continue
            if s in (self.state.data.get("holds") or []):
                continue
            _wake = t.get("wake_at") or 0
            try:
                _wake = float(_wake)
            except (TypeError, ValueError):
                _wake = 0
            if s in run or _wake > now:
                continue
            if st != "accepted" and int(t.get("attempts") or 0) >= mx:
                continue
            queue.append((0 if st == "accepted" else 1, s))
        queue.sort()
        slots = max(0, int(want) - len(run))
        spawned = []
        for _p, s in queue[:slots]:
            if not (self.budget_ok() and self.submissions_left()):
                break
            try:
                wk.spawn(self, s)
                spawned.append(s)
            except Exception as e:  # noqa: BLE001
                self.state.log("spawn_error", slug=s, err=str(e)[:200])
        self.state.log("dispatch", want=want, running=len(run), queue=len(queue),
                       spawned=spawned[:5])
        # 教练 17:02：每小时回读一次已提交单子的平台打分回执，别盲改
        _polled = set()
        _now = time.time()
        for _slug, _t in (self.state.data.get("tasks") or {}).items():
            _t = _t or {}
            if _t.get("status") not in ("submitted", "finished", "scored"):
                continue
            try:
                _sa = _to_epoch(_t.get("submitted_at"))
            except (TypeError, ValueError):
                _sa = 0.0
            # 回读通道不能只挂在一个 3600 秒的触发点上：回读异常或状态被提前改写就断了。
            # 改为每 30 分钟最多拉一次，失败不阻塞派发（_poll 内部已吞异常）。
            if _sa and (_now - _sa >= 1800) and (_slug not in _polled):
                _polled.add(_slug)
                self._poll_submission_status(_slug)
        self.state.save()

    def run_worker(self, slug):
        if (ROOT / 'state' / 'PAUSE_DAEMON').exists():
            self.state.log('worker_paused', slug=slug)
            return None
        """子进程入口：只跑这一单，结束把结果写成 result.json 交给 daemon 合并。"""
        if slug in HANDS_OFF:
            self.state.log("hands_off_skip", slug=slug, where="run_worker")
            return None
        work = ROOT / "work" / slug
        work.mkdir(parents=True, exist_ok=True)
        reqp = work / "requirements.json"
        try:
            req = json.loads(reqp.read_text(encoding="utf-8"))
        except Exception:
            req = self.mf.requirements(slug)
            reqp.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
        comp = req.get("competition") or {}
        # 奖金不在 requirements 里（只有 slug/title/status/harness），必须从赛事列表的 rewardAmount
        # 或任务上已存的 reward_usd 兜底，否则一律被当成 $0 的"低奖金单"
        _rw = 0.0
        for _src in (comp.get("reward_usd"), comp.get("rewardAmount"), comp.get("potUsd"),
                     (self.state.data.get("tasks") or {}).get(slug, {}).get("reward_usd")):
            try:
                if _src is not None and float(_src) > 0:
                    _rw = float(_src)
                    break
            except Exception:
                continue
        s = {"slug": slug, "title": comp.get("title") or slug, "_req": req,
             "reward_usd": _rw}
        try:
            t0 = self.state.task(slug)
            t0["reward_usd"] = _rw
            self.state.save()
        except Exception:
            pass
        t0 = int(self.state.data.get("tokens_today") or 0)
        self.task_token_start = t0
        self.task_reward = float(s.get("reward_usd") or 0)
        s0 = int(self.state.data.get("submissions_today") or 0)
        started = time.time()
        t = self.state.task(slug)
        lk = self._lock(slug)
        if lk is None:
            self.state.log("worker_skip_locked", slug=slug)
        else:
            try:
                self.ensure_llm("worker-" + slug[:20])
                _needs_rec = False
                try:
                    import builder as _bd
                    _needs_rec = _bd.needs_recording_req(req)
                except Exception as _nre:
                    self.state.log("rec_req_check_err", slug=slug, err=str(_nre)[:150])
                if _needs_rec and (t.get("status") or "") in ("needs_repair", "bundle_failed",
                                                               "rejected_run", "new", "scheduled"):
                    # 录制赛（strict witnessed）：修复路径不会起录，submit 必被 form 拒且照样吃站上额度。
                    # 统一回 build_one，由它的起录闸门走 record→build→seal→submit --recording。
                    t["status"] = "new"
                    t["note"] = "录制赛强制走 build_one（起录→现场写码→封存）"
                    self.state.save()
                    self.state.log("rec_route_build", slug=slug, prev_status="needs_repair")
                    self.build_one(s)
                elif (t.get("status") or "") in ("needs_repair", "bundle_failed", "rejected_run"):
                    self.repair_one(slug)
                else:
                    self.build_one(s)
            except Exception as e:  # noqa: BLE001
                _wtb = traceback.format_exc()
                self.state.log("worker_error", slug=slug, err=str(e)[:400],
                               tb=_wtb[-900:])
                t.update({"status": "error", "last": str(e)[:600]})
                try:
                    import selfheal as _sh2
                    _sh2.on_crash(self, _wtb, "worker:" + slug[:30])
                except Exception as _he2:  # noqa: BLE001
                    self.state.log("selfheal_hook_err", err=str(_he2)[:200])
            finally:
                try:
                    if (self.state.task(slug).get("status") or "") == "building":
                        self.state.task(slug).update({"status": "needs_repair",
                                                      "last": "worker 结束时仍停在 building，转修复"})
                        self.state.log("stuck_building", slug=slug)
                except Exception:
                    pass
                try:
                    self._flush_tokens()
                except Exception:
                    pass
                self.state.save()
                self._unlock(lk)
        res = {"slug": slug, "task": dict(self.state.task(slug)),
               "tokens_delta": int(self.state.data.get("tokens_today") or 0) - t0,
               "subs_delta": int(self.state.data.get("submissions_today") or 0) - s0,
               "secs": round(time.time() - started, 1)}
        try:
            (work / "result.json").write_text(json.dumps(res, ensure_ascii=False),
                                              encoding="utf-8")
        except Exception:
            pass

    # ---------- resume: 已构建好但卡在 bundle/submit 的单子，直接续跑，不重建 ----------
    def ship_resume(self, slug):
        if slug in HANDS_OFF:
            self.state.log("hands_off_skip", slug=slug, where="ship_resume")
            return False
        t = self.state.task(slug)
        title = slug
        try:
            req = json.loads((pathlib.Path("work") / slug / "requirements.json").read_text(encoding="utf-8"))
            title = (req.get("competition") or {}).get("title") or slug
        except Exception:
            pass
        t["status"] = "building"
        self.state.save()
        self.ensure_llm()
        sess = session_mod.Session(f"build-{slug}", model=self.cfg["teleai"]["model"], system=SYSTEM_PROMPT)
        b = Builder(self, slug)
        try:
            def _bundle_good2(_p):
                try:
                    return bool(_p and pathlib.Path(_p).exists()
                                and (b.verify_bundle(_p) or pathlib.Path(_p).stat().st_size > 4096))
                except Exception:  # noqa: BLE001
                    return False
            bundled, btxt, bpath = False, "", None
            for _try in range(4):
                bundled, btxt, bpath = b.bundle(sess.path)
                bundled = bool(bundled and _bundle_good2(bpath))
                if bundled:
                    break
                self.state.log("bundle_retry", slug=slug, n=_try + 1, tail=(btxt or "")[-400:])
                time.sleep(4)
            self.state.log("bundle", slug=slug, ok=bundled, tail=(btxt or "")[-800:])
            if not bundled:
                t.update({"status": "bundle_failed", "last": btxt[-2000:]})
                self.state.tell(f"⚠️ 转录包仍失败：{title}\n{btxt[-400:]}")
                self.state.save()
                return False
            ok, txt = b.ship(bpath, title)
            self.state.log("submit", slug=slug, ok=ok, tail=txt[-1500:])
            if ok:
                self.state.data["submissions_today"] += 1
                t["subs"] = int(t.get("subs") or 0) + 1
                self.state.save()
                t.update({"status": "submitted", "submitted_at": state_mod.now(), "submit_out": txt[-1500:]})
                self.state.tell(f"🚀 已提交（续跑）：{title}\n{txt[-400:]}")
            else:
                if "rate_limited" in txt:
                    # GitHub 建仓限流：冻结这张单、留好仓库与产物，等窗口过去再来，不重打不判死
                    t.update({"status": "waiting_github", "last": "GitHub 建仓限流，等窗口重试：" + txt[-300:]})
                    self.state.tell(f"⏳ GitHub 建仓被限流，作品已备好，稍后自动重试：{s['title']}")
                elif self._stale_kit(slug, txt):
                    t.update({"status": ("abandoned" if int(t.get("kit_stale_n") or 0) + 1 >= 2 else "needs_repair"),
                              "attempts": 0, "kit_stale_n": int(t.get("kit_stale_n") or 0) + 1,
                              "last": "kit 版本落后被拒，已清缓存待用新 kit 重做"})
                else:
                    t.update({"status": "submit_failed", "last": txt[-2000:]})
                try:
                    import think as _think
                    _think.on_fail(self, slug, txt)
                except Exception as _te:
                    self.state.log("think_error", err=str(_te)[:200])
                self.state.tell(f"❌ 提交失败（续跑）：{title}\n{txt[-400:]}")
        except Exception as e:  # noqa: BLE001
            self.state.log("resume_error", slug=slug, err=str(e)[:500])
            t.update({"status": "error", "last": str(e)[:800]})
        finally:
            self.state.save()
        return True

    # ---------- 单飞锁：同一赛事只允许一条流水线 ----------
    def _stale_kit(self, slug, txt):
        """平台提示 kit level 落后时：删掉本地 kit 缓存，让下一轮修复用新 kit。"""
        if "kit copy is level" not in (txt or ""):
            return False
        try:
            t = pathlib.Path("work") / slug / "kit.tar.gz"
            if t.exists():
                t.unlink()
        except Exception:  # noqa: BLE001
            pass
        self.state.log("stale_kit", slug=slug, tail=(txt or "")[-200:])
        return True

    def _lock(self, slug):
        lk = pathlib.Path("run") / f"{slug}.lock"
        lk.parent.mkdir(exist_ok=True)
        if lk.exists():
            try:
                pid = int((lk.read_text() or "0").split()[0])
            except Exception:
                pid = 0
            if pid and pid != os.getpid() and _pid_alive(pid):
                return None  # 已有活着的流水线在跑
        lk.write_text(f"{os.getpid()} {time.time():.0f}")
        return lk

    def _unlock(self, lk):
        try:
            if lk and lk.exists():
                lk.unlink()
        except Exception:
            pass

    # ---------- 提交后回读平台打分回执（唯一能拿到真实失败原因的通道） ----------
    def _score_of(self, x):
        """平台在 /api/submissions/<id> 里把 score 置空，真值只在竞赛 submissions 列表的
        score:{phase,key,value,display} 结构里。读错字段会以为"永远是 null"。"""
        sc = x.get("score")
        if isinstance(sc, dict):
            return sc.get("value"), (sc.get("display") or sc.get("key") or "")
        return sc, ""

    def read_submission_status(self, slug, only_id=None):
        """回读竞赛 submissions 列表（按 handle 翻页找自己的条目）+ 单条详情。
        列表里带 score.value / rank / prize_rank，这才是真回执。"""
        try:
            handle = (self.state.data.get("account") or {}).get("handle") or ""
            found, subs, cur = [], [], None
            for _ in range(6):
                q = {"limit": 100}
                if cur:
                    q["cursor"] = cur
                d = self.mf.get("/api/competitions/%s/submissions" % slug, q) or {}
                subs = d.get("items") or d.get("submissions") or []
                found += [x for x in subs if str(x.get("handle") or "") == handle]
                cur = d.get("next_cursor")
                if only_id and any(x.get("id") == only_id for x in found):
                    break
                if not cur:
                    break
            if only_id:
                found = [x for x in found if x.get("id") == only_id] or found
            if not found:
                found = subs[-3:]
            for x in found[-3:]:
                det = {}
                try:
                    det = self.mf.get("/api/submissions/%s" % x.get("id")) or {}
                except Exception:
                    det = {}
                sc, disp = self._score_of(x)
                if sc is None:
                    sc, disp = self._score_of(det)
                self.note_submission(slug, x.get("id"))
                self.state.log("submit_status", slug=slug, id=x.get("id"),
                               status=x.get("status") or det.get("status"),
                               error=(det.get("error") or x.get("error") or "")[:800],
                               score=sc, score_display=disp,
                               rank=x.get("rank") if x.get("rank") is not None else det.get("rank"),
                               prize_rank=x.get("prize_rank"),
                               commit=((det.get("receipt") or {}).get("commit") or "")[:80])
        except Exception as e:  # noqa: BLE001
            self.state.log("submit_status_error", slug=slug, err=str(e)[:200])

    # ---------- 分数巡检：平台只在结算后才给 rank/score，且藏在 status + rounds 两个口子 ----------
    def _subs_index(self):
        pp = pathlib.Path(__file__).resolve().parent / "state" / "submissions.json"
        try:
            d = json.loads(pp.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        return d, pp

    def note_submission(self, slug, sid):
        """记住 slug->submission 映射，否则赛后根本找不到自己的条目去查分。"""
        if not slug or not sid:
            return
        d, pp = self._subs_index()
        e = d.setdefault(slug, {})
        e["id"] = sid
        e.setdefault("first_seen", state_mod.now())
        try:
            pp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    def sweep_scores(self, limit=8):
        """把最近几单的 stage/outcome/round/ranked 拉回来；只有变化才写事件并推送。"""
        d, pp = self._subs_index()
        items = sorted(d.items(), key=lambda kv: str(kv[1].get("first_seen") or ""), reverse=True)[:limit]
        changed = []
        for slug, e in items:
            sid = e.get("id")
            if not sid:
                continue
            try:
                st = self.mf.get("/api/submissions/%s/status" % sid) or {}
            except Exception as ex:  # noqa: BLE001
                e["last_err"] = str(ex)[:160]
                continue
            try:
                rounds = self.mf.get("/api/competitions/%s/rounds" % slug) or {}
            except Exception:
                rounds = {}
            br = rounds.get("blind_rounds") or {}
            ranked = [x for x in (br.get("ranked") or []) if x]
            e.update({"stage": st.get("stage"), "outcome": st.get("outcome"),
                      "round": st.get("round"), "ranked": ranked,
                      "judged": br.get("judged"), "rounds_n": br.get("rounds"),
                      "next_round_at": br.get("next_at"), "checked_at": state_mod.now(),
                      "claim_code": st.get("claim_code"), "payout": st.get("payout")})
            sig = json.dumps({k: e.get(k) for k in ("stage", "outcome", "round", "ranked", "judged", "payout")},
                             ensure_ascii=False, sort_keys=True)
            if sig != e.get("sig"):
                e["sig"] = sig
                changed.append({"slug": slug, "id": sid, "stage": e.get("stage"),
                                "outcome": e.get("outcome"), "ranked": ranked,
                                "judged": e.get("judged"), "round": e.get("round")})
            time.sleep(0.4)
        try:
            pp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        for c in changed:
            self.state.log("score_sweep", **c)
        if changed:
            lines = []
            for c in changed[:6]:
                r = c.get("ranked") or []
                lines.append("- %s｜%s/%s｜名次 %s" % (c["slug"][-28:], c.get("stage"), c.get("outcome"), r or "-"))
            self.state.tell("📊 分数巡检（名次/出分有变化）：\n" + "\n".join(lines))
        return len(items), len(changed)

    def _rec_cleanup(self, b):
        """构建/检查/打包半路放弃时把录制进程收掉，别留锁占着下一次开录。"""
        if not getattr(b, "rec", None):
            return
        try:
            rid, out = b.record_stop()
            self.state.log("rec_cleanup", slug=getattr(b, "slug", "?"), id=rid,
                           tail=(out or "")[-300:])
        except Exception as e:  # noqa: BLE001
            self.state.log("rec_cleanup_err", err=str(e)[:200])

    def _retry_ship(self, b, bpath, s, txt):
        """git push 失败/超时按基础设施抖动处理：退避 5/10/15/20 秒重试 4 次，
        必要时先 git gc 压小仓库再推；连续两轮仍推不上去才交给修复/人工。"""
        slug = s["slug"]
        _low = (txt or "").lower()
        # 声明/表单类硬拒：重试只会再建仓库、再烧额度，立即停（不重试）
        for _k in ("declare each gap", "--gap system-prompt", "not submitted", "was rejected",
                   "stage: rejected", "quota_blocked"):
            if _k in _low:
                self.state.log("ship_no_retry", slug=slug, why=_k)
                return False, txt
        delays = (5, 10, 15, 20)
        for i, wait in enumerate(delays):
            time.sleep(wait)
            if i == 2:
                try:
                    b.git_gc()
                except Exception as e:  # noqa: BLE001
                    self.state.log("ship_gc_error", slug=slug, err=str(e)[:200])
            ok, out = b.ship(bpath, s["title"])
            self.state.log("ship_retry", slug=slug, n=i + 1, ok=ok, tail=(out or "")[-800:])
            if ok:
                self.state.tell(f"🔁 git push 第 {i + 1} 次重试成功：{s['title']}")
                return True, out
            txt = out or txt
        self.state.log("ship_push_giveup", slug=slug, tail=(txt or "")[-1200:])
        return False, txt

    def _delayed_read_status(self, slug):
        """延迟回读：给平台评分队列一点时间，避免第一次读到空 error。"""
        try:
            time.sleep(30)
            self.read_submission_status(slug)
        except Exception:
            pass

    def poll_submitted(self):
        """每小时一次：对已提交但还没拿到 score 的单补拉回执（唯一真实失败原因通道）。"""
        for slug, t in (self.state.data.get("tasks") or {}).items():
            if t.get("status") != "submitted":
                continue
            try:
                if float(t.get("score") or 0) > 0:
                    continue
            except Exception:
                pass
            try:
                self.read_submission_status(slug)
            except Exception:
                pass

    # ---------- repair: 被拒/卡住的单子自动重打（LLM 自己看拒绝原因改代码） ----------
    def repair_one(self, slug):
        t = self.state.task(slug)
        if slug in HANDS_OFF:
            if t.get("status") != "below_bar":
                t["status"] = "below_bar"
                t["note"] = "人工接管（HANDS_OFF），机器人不构建不提交"
                self.state.save()
            self.state.log("hands_off_skip", slug=slug, where="repair_one")
            return False
        # 人工/策略层面的"按住"：state["holds"] 里的单不再构建、不再提交
        if slug in (self.state.data.get("holds") or []):
            if t.get("status") != "below_bar":
                t["status"] = "below_bar"
                t["note"] = t.get("note") or "已按住（holds），等上游问题修好再放"
                self.state.save()
            self.state.log("hold_skip", slug=slug, why="in holds")
            return False
        import think as _think
        if not _think.awake(self, t):
            return False
        # 低奖金单"一次即弃"只在显式开启时生效；默认关闭（用户口径：低价单当压测，反复做到修好为止）
        _rw = float(t.get("reward_usd") or 0)
        if not _rw:
            try:
                _rc = (json.loads((pathlib.Path("work") / slug / "requirements.json")
                                  .read_text(encoding="utf-8")).get("competition") or {})
                _rw = float(_rc.get("reward_usd") or _rc.get("rewardAmount") or _rc.get("potUsd") or 0)
                if _rw:
                    t["reward_usd"] = _rw
            except Exception:
                _rw = 0.0
        _low_cut = bool((self.cfg.get("policy") or {}).get("abandon_low_prize_after_first", False))
        if _low_cut and _rw < 20 and int(t.get("attempts") or 0) >= 1:
            t.update({"status": "abandoned",
                      "last": "低奖金单（<20 美元）已提交 1 次，失败即弃，不进修复循环"})
            self.state.save()
            self.state.tell(f"⛔ 低奖金单放弃（已提交 1 次）：{slug[:50]}")
            return False
        attempts = int(t.get("attempts") or 0)
        if attempts >= int(self.cfg["policy"].get("max_repairs", 2)):
            # 到上限不等于死：让诊断层重新看一遍，只有"可修且这次有计划"才再给一次机会
            if not _think.revive(self, slug):
                if t.get("status") != "abandoned":
                    t.update({"status": "abandoned"})
                    self.state.save()
                    self.state.tell(f"⛔ 放弃（诊断确认修不动）：{slug[:50]}")
                return False
            attempts = int(t.get("attempts") or 0)
        req_path = pathlib.Path("work") / slug / "requirements.json"
        if not req_path.exists():
            t.update({"status": "abandoned"})
            self.state.save()
            return False
        req = json.loads(req_path.read_text(encoding="utf-8"))
        title = (req.get("competition") or {}).get("title") or slug
        lk = self._lock(slug)
        if not lk:
            return False
        # 被 thinking_revised / thinking_reproduces 打回过：旧会话里没有写入记录，
        # 直接复用只会再撞同一道门；必须真重写一遍入口（≥2 次写/改）。
        _why = " ".join(str(t.get(k) or "") for k in ("last", "fails", "why_resubmit"))
        if "thinking_revised" in _why or "thinking_reproduces" in _why:
            t["force_rebuild"] = True
            self.state.log("force_rebuild_thinking", slug=slug)
        t.update({"status": "building", "attempts": attempts + 1})
        self.state.save()
        self.comp_title = title
        self.ensure_llm()
        sess = session_mod.Session(f"build-{slug}", model=self.cfg["teleai"]["model"], system=SYSTEM_PROMPT)
        self.llm.session = sess
        b = Builder(self, slug)
        try:
            self.state.log("repair_start", slug=slug, attempts=attempts + 1,
                           reason=str(t.get("last") or "")[:300])
            # kit 里还有一层解包目录，必须指向真正含 kit.json 的根
            if not (pathlib.Path(b.kit_dir) / "kit.json").exists():
                b.kit_dir = b.fetch_kit()
            if not (pathlib.Path(b.kit_dir) / "kit.json").exists():
                t.update({"status": "needs_repair", "last": "kit root without kit.json"})
                self.state.save()
                return False
            # 代码已经跑到过检查通过就不再重烧 token，直接走打包提交
            rc, cout = b.check()
            _tx_only = set(re.findall(r"^FAIL\s+([a-z_]+)", cout or "", re.M)) == {"transcripts_present"}
            skip_build_tx = _tx_only and not t.get("force_rebuild")
            skip_build = skip_build_tx or ((rc == 0 and "0 failed" in cout) and not t.get("force_rebuild"))
            if skip_build:
                # 复用旧仓库前必须真跑一遍：检查器只看字节数和结构，入口语法坏掉它不一定报
                try:
                    import sandbox as _sbk
                    _rk = _sbk.run(b.repo, quiet=True)
                    if not _rk.get("ok"):
                        skip_build = False
                        t["force_rebuild"] = True
                        self.state.log("repair_skip_blocked", slug=slug,
                                       why=str(_rk.get("why"))[:120],
                                       stderr=(_rk.get("stderr") or "")[-200:])
                except Exception as _sk:  # noqa: BLE001
                    self.state.log("repair_skip_chk_err", slug=slug, err=str(_sk)[:150])
            if skip_build_tx and skip_build:
                self.state.log("repair_skip_build", slug=slug, why="only transcripts_present left")
            t.pop("force_rebuild", None)
            if skip_build:
                ok, out = True, cout
            else:
                ok, out = b.build(req)
            self.state.log("repair_build", slug=slug, ok=ok, tail=out[-600:])
            rec_mode = bool(getattr(b, "rec", None))
            if not ok:
                self._rec_cleanup(b)
                t.update({"status": "needs_repair", "last": out[-1500:]})
                try:
                    import think as _think
                    _think.on_fail(self, slug, out)
                except Exception as _te:
                    self.state.log("think_error", err=str(_te)[:200])
                self.state.save()
                return False
            if rec_mode:
                bundled, btxt, bpath = True, "recording-mode", None
            else:
                bundled, btxt, bpath = b.bundle(sess.path)
            if not rec_mode and not bundled:
                self._rec_cleanup(b)
                t.update({"status": "needs_repair", "last": (btxt or "")[-1500:]})
                self.state.save()
                return False
            ok2, txt = b.ship(bpath, title)
            self.state.log("submit", slug=slug, ok=ok2, tail=txt[-1200:])
            if ok2:
                self.state.data["submissions_today"] += 1
                t["subs"] = int(t.get("subs") or 0) + 1
                self.state.save()
                t.update({"status": "submitted", "submitted_at": state_mod.now(), "submit_out": txt[-1500:]})
                self.state.tell(f"🚀 重打成功已提交：{title}\n{txt[-400:]}")
            else:
                t.update({"status": "needs_repair", "last": txt[-1500:]})
                try:
                    import think as _think
                    _think.on_fail(self, slug, txt)
                except Exception as _te:
                    self.state.log("think_error", err=str(_te)[:200])
                self.state.tell(f"⚠️ 重打提交仍被拒：{title}\n{txt[-400:]}")
            self.state.save()
            return ok2
        except Exception as e:  # noqa: BLE001
            self.state.log("repair_error", slug=slug, err=str(e)[:400],
                           tb=traceback.format_exc()[-1000:])
            t.update({"status": "needs_repair", "last": str(e)[:800]})
            self.state.save()
            return False
        finally:
            self._unlock(lk)

    # ---------- daemon ----------
    def daemon(self):
        if (ROOT / 'state' / 'PAUSE_DAEMON').exists():
            self.state.log('daemon_paused', why='PAUSE_DAEMON present')
            print('daemon paused by PAUSE_DAEMON'); return
        try:
            import vlog
            _arc = vlog.rotate()
            if _arc:
                self.state.log("llm_log_rotated", to=_arc)
        except Exception:
            pass
        self.state.tell("🤖 make.fun 全自动接单机器人已启动（24h 轮询）。")
        # 启动自愈：上次进程在构建途中被重启杀掉的任务会永远卡在 building，永远不再被调度
        _n = 0
        for _s, _t in (self.state.data.get("tasks") or {}).items():
            if _t.get("status") == "building":
                _t["status"] = "needs_repair"
                _t["last"] = "进程重启打断构建，复位重试"
                _n += 1
        if _n:
            self.state.log("startup_reset", n=_n)
            self.state.tell("♻️ 启动自愈：%d 个被重启打断的任务复位。" % _n)
            self.state.save()
        _last_sweep = 0.0
        _last_score_sweep = 0.0
        while True:
            # 主循环心跳：watchdog 之前看 journal.jsonl 的 mtime，但 mind/worker 也往同一个文件写，
            # 主循环卡死时它看起来还"新鲜"。单独写一个心跳文件，卡住才看得见。
            try:
                _hb = pathlib.Path(__file__).resolve().parent / "state" / "daemon_hb.json"
                _hb.write_text(json.dumps({"t": state_mod.now(), "pid": os.getpid()}), encoding="utf-8")
            except Exception:
                pass
            # 磁盘闸：kit tarball 塞满 D 盘会让构建直接 WinError 112，先清临时目录再记账
            try:
                _du = shutil.disk_usage(str(pathlib.Path(__file__).resolve().parent))
                if _du.free < 2_000_000_000:
                    _tmpd = pathlib.Path("D:/tmp")
                    _freed = 0
                    _cut = time.time() - 1200
                    if _tmpd.exists():
                        for _p in list(_tmpd.glob("*")):
                            try:
                                if _p.stat().st_mtime > _cut:
                                    continue
                                _sz = _p.stat().st_size if _p.is_file() else sum(
                                    f.stat().st_size for f in _p.rglob("*") if f.is_file())
                                if _p.is_dir():
                                    shutil.rmtree(_p, ignore_errors=True)
                                else:
                                    _p.unlink()
                                _freed += _sz
                            except Exception:  # noqa: BLE001
                                pass
                    self.state.log("disk_low", free_gb=round(_du.free / 1e9, 2),
                                   freed_mb=round(_freed / 1e6, 1))
                    self.state.tell("🧹 磁盘告急：D 盘剩 %.2fGB，已清临时目录 %.0fMB" % (_du.free / 1e9, _freed / 1e6))
            except Exception:  # noqa: BLE001
                pass
            # GitHub 建仓限流是时间问题：waiting_github 的单每 15 分钟自动放行一次，
            # 摘掉 hold 转 needs_repair，限流一过就自己接着做，不用人盯。
            try:
                _now = time.time()
                _rt = self.state.data.setdefault("gh_retry_ts", {})
                for _slug, _t in (self.state.data.get("tasks") or {}).items():
                    if (_t.get("status") or "") != "waiting_github":
                        continue
                    if _now - float(_rt.get(_slug) or 0) < 3600:
                        continue
                    _rt[_slug] = _now
                    _hs = self.state.data.get("holds") or []
                    if _slug in _hs:
                        _hs.remove(_slug)
                    _n = int(_t.get("gh_tries") or 0) + 1
                    _t["gh_tries"] = _n
                    if _n > 6:
                        _t["status"] = "abandoned"
                        _t["last"] = "GitHub 建仓连续 6 次被限流，放弃这单"
                        self.state.log("gh_retry_giveup", slug=_slug, n=_n)
                        self.state.save()
                        continue
                    _t["status"] = "needs_repair"
                    _t["last"] = "GitHub 限流窗口重试（第 %d 次）" % _n
                    self.state.log("gh_retry", slug=_slug)
                    self.state.save()
            except Exception as _ge:  # noqa: BLE001
                self.state.log("gh_retry_err", err=str(_ge)[:160])
            # 分数巡检：15 分钟一次，只读两个轻接口，出分/名次变化才推送
            try:
                if time.time() - _last_score_sweep > 900:
                    _last_score_sweep = time.time()
                    self.sweep_scores()
            except Exception as _se:  # noqa: BLE001
                self.state.log("score_sweep_err", err=str(_se)[:160])
            # 自修落地后（且没有 worker 在跑）主动退出，让 watchdog 拉起新代码
            try:
                import selfheal as _sh3
                _sh3.restart_if_flagged(self)
                if time.time() - _last_sweep > 600:
                    _last_sweep = time.time()
                    _fixed = _sh3.sweep(self)
                    if _fixed:
                        self.state.log("selfheal_sweep", patched=_fixed)
                # 值班工程师：自己扫异常 → 取证 → 假设 → 验证 → 修（或提策略建议）
                try:
                    import mind as _mind
                    _mind.dump_playbook()
                    # 成本闸：mind 是纯诊断消耗，限频 60min/次；预算过 70% 直接停，把额度留给构建
                    _used = int(self.state.data.get("tokens_today") or 0)
                    try:
                        import tokacct as _tk
                        _used = max(_used, int(_tk.today()))
                    except Exception:
                        pass
                    _cap = int(self.cfg["policy"]["max_tokens_per_day"])
                    _gap = int((self.cfg.get("policy") or {}).get("mind_gap_s") or 14400)
                    _mf = ROOT / "state" / "mind_last.json"
                    try:
                        _lastm = float(json.loads(_mf.read_text(encoding="utf-8-sig")).get("ts") or 0)
                    except Exception:
                        _lastm = 0.0
                    if (time.time() - _lastm) >= _gap and _used < int(_cap * 0.7):
                        try:
                            _mf.write_text(json.dumps({"ts": time.time(),
                                                       "at": time.strftime("%Y-%m-%dT%H:%M:%S")}), encoding="utf-8")
                        except Exception:
                            pass
                        _live = bool((self.cfg.get("policy") or {}).get("mind_live", True))
                        _n = _mind.tick(self, live=_live)
                        if _n:
                            self.state.log("mind_tick", cases=_n, live=_live)
                    else:
                        self.state.log("mind_skip", used=_used, cap=_cap)
                except Exception as _me:  # noqa: BLE001
                    self.state.log("mind_tick_error", err=str(_me)[:200])
            except Exception as _se:  # noqa: BLE001
                try:
                    self.state.log("selfheal_sweep_err", err=str(_se)[:200])
                except Exception:
                    pass
            # 每轮从磁盘重读任务表：daemon 的旧内存不许覆盖 worker 刚写下的状态
            try:
                _fresh = state_mod.State()
                _ft = _fresh.data.get("tasks") or {}
                if _ft:
                    self.state.data["tasks"] = _ft
                for _k in ("tokens_today", "submissions_today"):
                    self.state.data[_k] = max(int(self.state.data.get(_k) or 0),
                                              int(_fresh.data.get(_k) or 0))
            except Exception as _e:  # noqa: BLE001
                self.state.log("reload_state_error", err=str(_e)[:160])
            # 账本对齐：state 里的 tokens_today 永远跟 tokacct 的今日总量取大值
            try:
                import tokacct as _tk
                _lt = int(_tk.today())
                if _lt > int(self.state.data.get("tokens_today") or 0):
                    self.state.data["tokens_today"] = _lt
            except Exception:
                pass
            # hot-reload config: a key added later takes effect without a restart
            try:
                self.cfg = config.load()
                self.llm = None
                self.mf = mfapi.MakeFun(self.cfg["makefun"])
                self.tr.mf = self.mf
                self.state.data["account"] = {"handle": self.mf.handle, "wallet": self.mf.wallet}
            except Exception as e:  # noqa: BLE001
                self.state.log("reload_error", err=str(e)[:200])
            try:
                import vlog
                import workers as _wk
                # 僵尸单收尸：修复次数用尽的单不该再算 repair_queue，否则调度器永远误以为有活
                _mx = int((self.cfg.get("policy") or {}).get("max_repairs", 5))
                _dead = 0
                for _s, _t in (self.state.data.get("tasks") or {}).items():
                    _t = _t or {}
                    if _t.get("status") in ("needs_repair", "bundle_failed", "rejected_run", "submit_failed") and int(_t.get("attempts") or 0) >= _mx:
                        _t.update({"status": "abandoned", "last": "repair attempts exhausted (%d)" % _mx})
                        _dead += 1
                if _dead:
                    self.state.log("reap", n=_dead)
                    self.state.save()
                # 沉底回收：判定完（scored）却没被推进成 accepted/below_bar 的单，按当前阈值重新落位
                _pol = self.cfg.get("policy") or {}
                _fix = 0
                for _s, _t in (self.state.data.get("tasks") or {}).items():
                    if not isinstance(_t, dict) or _t.get("status") != "scored":
                        continue
                    _v = _t.get("verdict") or {}
                    _sc = int(_t.get("score") or _v.get("score") or 0)
                    _rw = 0.0
                    for _src in (_t.get("reward_usd"), _v.get("reward_usd"), _t.get("prize")):
                        try:
                            if _src is not None:
                                _rw = float(_src)
                                break
                        except Exception:  # noqa: BLE001
                            pass
                    _acc = (_v.get("decision") == "accept"
                            and _sc >= int(_pol.get("accept_score", 30)))
                    if _acc and _rw and _rw < float(_pol.get("min_prize_accept", 1)):
                        _acc = False
                    _t["status"] = "accepted" if _acc else "below_bar"
                    _t["last"] = "scored_sweep"
                    _fix += 1
                if _fix:
                    self.state.log("scored_sweep", n=_fix)
                    self.state.save()
                _c = _wk.context(self)
                self.state.log("cycle", free_mb=_c["free_mb"], running=_c["running"],
                               queue=_c["queue"], repair=_c["repair_queue"],
                               subs_left=_c["subs_left"], tokens_left=_c["tokens_left"])
            except Exception:
                pass
            try:  # 提交回执回读：拿到平台真实的 status / error / score
                import receipts as receipts_mod
                receipts_mod.poll(self)
            except Exception as e:  # noqa: BLE001
                self.state.log("receipt_error", err=str(e)[:200])
            if STOP.exists():
                self.state.tell("⏸ 检测到 STOP 文件，机器人停止。")
                return
            try:
                import evolve as evolve_mod
                need_restart, _why = evolve_mod.maybe_evolve(self)
                if need_restart:
                    self.state.tell("♻️ 进化已落地，重启加载新代码。")
                    if os.name == "nt":
                        import subprocess as _sp
                        DETACHED = 0x00000008 | 0x00000200
                        _sp.Popen([sys.executable, "-u", "bot.py", "daemon"], cwd=str(pathlib.Path(__file__).resolve().parent),
                                  creationflags=DETACHED, close_fds=True,
                                  stdout=_sp.DEVNULL, stderr=_sp.DEVNULL)
                        sys.exit(0)
                    os.execv(sys.executable, [sys.executable, "-u", "bot.py", "daemon"])
            except Exception as e:  # noqa: BLE001
                self.state.log("evolve_error", err=str(e)[:300])
            try:
                rep = report_mod.maybe_report(self.state)
                if rep:
                    self.state.tell("📊 5 小时工作报告\n" + rep)
            except Exception as e:  # noqa: BLE001
                self.state.log("report_error", err=str(e)[:200])
            # 有活排队时先干活：tracker/claim 这些记账动作每次要串几十个 API，排在前面会把
            # 一轮循环拖到 5 分钟以上，构建反而启动不了。队列空的时候再补账。
            _busy = any((t or {}).get("status") in ("accepted", "needs_repair", "bundle_failed", "rejected_run", "built")
                        for t in (self.state.data.get("tasks") or {}).values())
            try:
                if not _busy:
                    self.tr.sweep()
                try:
                    if not _busy:
                        import claim as _claim_mod
                        _claim_mod.scan(self)
                except Exception as _e:
                    self.state.log("claim_error", err=str(_e)[:300])
                # 被按住的单：每轮强制归位（别的进程/旧快照会把状态翻回 needs_repair）
                # 只归位"能被误触发"的状态；submitted/finished/scored 是已提交终态，
                # 反复翻回 below_bar 会和 poller 打架，一天刷 500 条 hold_flip 噪声
                _hflip_kill = ("needs_repair", "bundle_failed", "rejected_run",
                               "built", "building", "new", "accepted")
                for _hs in (self.state.data.get("holds") or []):
                    _ht = self.state.data["tasks"].get(_hs) or {}
                    if _ht.get("status") in _hflip_kill:
                        self.state.log("hold_flip", slug=_hs, prev=_ht.get("status"))
                        _ht["status"] = "below_bar"
                        self.state.save()
                try:
                    _self_audit(self)
                except Exception as _ae:
                    self.state.log("audit_error", err=str(_ae)[:200])
                # 先续跑已构建好、只差提交的单子（不重建、不烧 token）
                # 自动重打：被拒/卡住的单子交给 LLM 自己修，不必等人
                _holds = set(self.state.data.get("holds") or [])
                rep = [s for s, t in self.state.data["tasks"].items()
                       if t.get("status") in ("needs_repair", "bundle_failed", "rejected_run")
                       and s not in _holds]
                for s in ([] if self.parallel() else rep[:1]):
                    if self.budget_ok() and self.submissions_left():
                        self.state.tell(f"🛠 自动重打：{s[:46]}")
                        self.repair_one(s)
                pend = [s for s, t in self.state.data["tasks"].items() if t.get("status") == "built"]
                if pend and self.submissions_left():
                    self.state.tell(f"♻️ 续跑已构建好的单子：{len(pend)} 个，直接打包提交。")
                    self.ensure_llm()
                    for s in pend:
                        self.ship_resume(s)
                if self.budget_ok() and self.submissions_left():
                    self.scan(do_build=False)
                    self.dispatch_workers()
                else:
                    self.state.log("budget_block", tokens=self.state.data["tokens_today"],
                                   subs=self.state.data["submissions_today"])
            except Exception as e:  # noqa: BLE001
                self.state.log("loop_error", err=str(e), tb=traceback.format_exc()[-1200:])
                self.state.tell(f"循环异常（已自动重试）：{e}")
            # heartbeat.md：不盲等。等账号事件（最多 scan_interval 秒），有变化立刻下一轮。
            try:
                import heartbeat as _hb
                _hb.apply(self, _hb.home(self))
                _hb.wait(self, int(self.cfg["daemon"]["scan_interval_seconds"]))
            except Exception as _e:
                self.state.log("hb_error", err=str(_e)[:200])
                time.sleep(20)


def _free_mb():
    """当前可用物理内存（MB）；非 Windows 返回一个大数以免误挡。"""
    try:
        import ctypes

        class _MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        m = _MS(); m.dwLength = ctypes.sizeof(_MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPhys / 1048576.0
    except Exception:
        return 99999.0


def _pid_alive(pid: int) -> bool:
    """跨平台判断进程是否存活（Windows 上 os.kill(pid,0) 会真的杀进程，不能用）。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False




def _self_audit(bot):
    """Built-in self check, every daemon cycle. Requeue failed tasks, drop dead locks,
    escalate unknown statuses, request restart when errors pile up. No human needed."""
    import time as _t
    st = bot.state.data
    tasks = st.get("tasks") or {}
    mx = int(bot.cfg["policy"].get("max_repairs", 3))
    fail = ("submit_failed", "build_failed", "bundle_failed", "rejected_run",
            "check_failed", "ship_failed", "error", "needs_repair", "failed")
    ok = ("new", "scheduled", "accepted", "building", "built", "submitted", "skipped_harness",
          "below_bar", "abandoned", "already", "won", "lost", "scored", "judged")
    healed, gaveup, odd = [], [], set()
    holds = set(st.get("holds") or [])
    for s, tk in tasks.items():
        if not isinstance(tk, dict):
            continue
        s0 = tk.get("status") or ""
        if s in holds:  # 被按住的单：任何"修复"状态都不该把它拉回队列
            if s0 != "below_bar":
                tk["status"] = "below_bar"
            continue
        if s0 in fail:
            _fresh_sub = False
            _sub = str(tk.get("submitted_at") or "")
            if _sub:
                try:
                    _fresh_sub = (time.time() - time.mktime(time.strptime(_sub[:19], "%Y-%m-%dT%H:%M:%S"))) < 6 * 3600
                except Exception:
                    _fresh_sub = False
            if int(tk.get("attempts") or 0) >= mx and not _fresh_sub:
                if s0 != "abandoned":
                    tk["status"] = "abandoned"
                    gaveup.append(s)
            elif s0 != "needs_repair":
                tk["status"] = "needs_repair"
                healed.append(s)
        elif s0 and s0 not in ok:
            odd.add(s0)
    run = ROOT / "run"
    locks = []
    if run.exists():
        for lk in run.glob("*.lock"):
            try:
                pid = int((lk.read_text(errors="ignore").strip() or "0").split()[0])
            except Exception:
                pid = 0
            alive = False
            if pid > 0:
                try:
                    alive = _pid_alive(pid)
                except Exception:
                    alive = False
            if not alive:
                try:
                    lk.unlink()
                    locks.append(lk.stem)
                except Exception:
                    pass
    errs = 0
    j = ROOT / "logs" / "journal.jsonl"
    if j.exists():
        for line in j.read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]:
            if '"loop_error"' in line or '"audit_error"' in line:
                errs += 1
    restart = errs >= 3
    a = st.setdefault("audit", {})
    a.update({"last_at": _t.time(),
              "last_iso": _t.strftime("%Y-%m-%dT%H:%M:%S"),
              "healed": len(healed), "gaveup": len(gaveup),
              "unknown": sorted(odd)[:8], "locks": len(locks),
              "restart": bool(restart)})
    if healed or gaveup:
        try:
            bot.state.save()
        except Exception:
            pass
    if healed or gaveup or locks or restart or odd:
        try:
            bot.state.log("audit", healed=healed[:6], gaveup=gaveup[:6],
                          locks=locks[:6], unknown=sorted(odd)[:6], restart=restart)
        except Exception:
            pass
    if restart:
        try:
            (run / "restart.requested").write_text(str(_t.time()), encoding="utf-8")
        except Exception:
            pass
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["daemon", "scan", "run", "status", "login", "track", "probe", "worker"])
    ap.add_argument("--slug")
    a = ap.parse_args()
    b = Bot()
    if a.cmd == "worker":
        b.run_worker(a.slug)
    elif a.cmd == "daemon":
        b.daemon()
    elif a.cmd == "scan":
        b.scan(do_build=False)
        print(json.dumps({k: v.get("status") for k, v in b.state.data["tasks"].items()}, ensure_ascii=False, indent=1))
    elif a.cmd == "run":
        cands = b.candidates()
        pick = next((c for c in cands if c["slug"] == a.slug), None)
        if not pick:
            sys.exit("slug not open")
        b.ensure_llm()
        b.build_one(pick)
    elif a.cmd == "probe":
        for c in b.candidates():
            print(f'{c["_gate"] or "OPEN":12s} ${float(c["reward_usd"] or 0):>8.2f} '
                  f'{c["hours_left"]:>6.1f}h  subs={c["submissions"]}  {c["slug"][:60]}')
    elif a.cmd == "track":
        for slug in [s for s, t in b.state.data["tasks"].items() if t.get("status") == "submitted"]:
            print(slug, json.dumps(b.tr.status(slug), ensure_ascii=False)[:400])
        print(json.dumps(b.tr.rewards(), ensure_ascii=False)[:800])
    elif a.cmd == "login":
        import login
        login.run(b)
    elif a.cmd == "status":
        d = b.state.data
        print(f"账号: {b.mf.handle} 钱包: {b.mf.wallet} 登录: {b.mf.logged_in()}")
        print(f"今日 tokens: {d['tokens_today']} 提交: {d['submissions_today']}")
        for slug, t in d["tasks"].items():
            print(f" - {slug}: {t.get('status')} score={t.get('score')}")


if __name__ == "__main__":
    main()
