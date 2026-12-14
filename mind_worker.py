# -*- coding: utf-8 -*-
"""mind_worker.py —— 值班工程师的独立班次。

不依赖 daemon 是否卡住：由计划任务每 10 分钟拉起一次，每次只干很短的事：
  1) 扫异常 → 诊断（新问题才烧模型）
  2) 增量沉淀病例库 harvest()
  3) 写心跳 state/mind_heartbeat.json
有锁防止重叠；跑完即退。
"""
import json
import os
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.chdir(str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

LOCK = ROOT / "state" / "mind.lock"
LOG = ROOT / "logs" / "mind.log"


def _log(msg):
    try:
        with open(LOG, "a", encoding="utf-8", errors="replace") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def main():
    # 与 daemon 共用同一道成本闸：4h 一次 + 预算过 70% 直接停
    try:
        import config as _cfg
        _pol = (_cfg.load().get("policy") or {})
        _gap = int(_pol.get("mind_gap_s") or 14400)
        _cap = int(_pol.get("max_tokens_per_day") or 30000000)
        _gate = ROOT / "state" / "mind_last.json"
        _last = float(json.loads(_gate.read_text(encoding="utf-8-sig")).get("ts") or 0) if _gate.exists() else 0.0
        try:
            import tokacct as _ta
            _used = int(_ta.today())
        except Exception:
            _used = 0
        _trg = ROOT / "state" / "mind_trigger.json"
        _trg_ts = 0.0
        try:
            if _trg.exists():
                _trg_ts = float(json.loads(_trg.read_text(encoding="utf-8-sig")).get("ts") or 0)
        except Exception:
            _trg_ts = 0.0
        _forced = _trg_ts > _last
        if (not _forced) and ((time.time() - _last) < _gap or _used >= int(_cap * 0.7)):
            _log("skip: gate gap=%ds used=%d last=%.0f" % (_gap, _used, _last))
            return
        if _forced:
            _log("event-triggered run (trigger %.0f vs last %.0f)" % (_trg_ts, _last))
        _gate.write_text(json.dumps({"ts": time.time(),
                                     "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "by": "mind_worker"}), encoding="utf-8")
    except Exception as _ge:  # noqa: BLE001
        _log("gate err: %s" % _ge)
    try:
        if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 540:
            _log("skip: previous run still active")
            return
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        LOCK.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    import config
    import mfapi
    import state as state_mod
    import teleai
    try:
        import mind
    except Exception as _im:
        _log("import mind failed: %s" % str(_im)[:200])
        try:
            (ROOT / "state" / "mind_heartbeat.json").write_text(
                __import__("json").dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                          "error": "import mind: " + str(_im)[:160]},
                                         ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
        return

    class Shim:
        pass

    bot = Shim()
    bot.cfg = config.load()
    bot.mf = mfapi.MakeFun(bot.cfg["makefun"])
    bot.state = state_mod.State()
    bot.llm = None

    def ensure_llm(name=""):
        if bot.llm is None:
            bot.llm = teleai.TeleAI(bot.cfg["teleai"])
        return bot.llm

    bot.ensure_llm = ensure_llm
    live = bool((bot.cfg.get("policy") or {}).get("mind_live", True))
    stats = {"live": live}
    try:
        mind.dump_playbook()
    except Exception as e:  # noqa: BLE001
        _log("playbook: %s" % e)
    try:
        stats["tick"] = mind.tick(bot, live=live, max_items=2, force=True)
    except Exception as e:  # noqa: BLE001
        stats["tick_error"] = str(e)[:200]
        _log("tick: %s" % e)
    try:
        stats["harvest"] = mind.harvest(bot)
    except Exception as e:  # noqa: BLE001
        stats["harvest_error"] = str(e)[:200]
        _log("harvest: %s" % e)
    # 验证闭环：先看上一轮改的有没有真的生效
    try:
        import closer
        stats["closer"] = closer.sweep()
    except Exception as e:  # noqa: BLE001
        stats["closer_error"] = str(e)[:160]
        _log("closer: %s" % e)

    # 自由值班：异常一出现就上，不攒到一个小时；同一签名 45 分钟内不重复跑
    try:
        _st = bot.state.data.setdefault("mind", {})
        _on = bool((bot.cfg.get("policy") or {}).get("agent_patrol", True))
        _sigs = _st.get("agent_sigs") or {}
        _now = time.time()
        _re = (_st.get("agent_reopen") or [])
        _an = []
        try:
            _an = mind.detect(bot)
        except Exception:
            _an = []
        _goal = None
        if _re:
            _r0 = _re.pop(0)
            _goal = ("你上次的修复 %s 没生效：%s%s 从 %s 变成 %s，目标是 %s；原判断：%s。"
                     "复盘为什么没生效，继续修，修完重新注册 watch。" % (
                         _r0.get("id"), _r0.get("metric"),
                         ("/" + _r0["check"]) if _r0.get("check") else "",
                         _r0.get("baseline"), _r0.get("now"),
                         _r0.get("target"), str(_r0.get("why"))[:120]))
        elif _on:
            for _x in _an:
                _sig = "%s:%s" % (_x.get("kind"), _x.get("slug"))
                _last = float(_sigs.get(_sig) or 0)
                if _now - _last > 2700:  # 45 分钟内处理过的不重复开一轮
                    _goal = ("机器人自己报的异常：kind=%s slug=%s evidence=%s。查根因，"
                             "能修就修并验证，修完注册 watch。" % (
                                 _x.get("kind"), _x.get("slug"),
                                 json.dumps(_x.get("evidence"), ensure_ascii=False)[:400]))
                    _sigs[_sig] = _now
                    break
        if _goal is None and _on and _now - float(_st.get("agent_last") or 0) > 7200:
            _goal = ("巡检：看最近 2 小时日志、任务状态与平台判定，判断是否在正常接单/构建/提交；"
                     "有卡点查根因并处理，没问题说明理由。")
        _tk = float(bot.state.data.get("tokens_today") or 0)
        _cap = float((bot.cfg.get("max_tokens_per_day") or 30000000))
        if _goal and _tk > _cap * 0.85:  # token 见底就只留构建，别让值班把预算吃光
            _log("agent_skip_budget: %s/%s" % (int(_tk), int(_cap)))
            _goal = None
        if _goal:
            import agent as _agent
            _r = _agent.run(_goal, max_steps=16)
            _st["agent_last"] = time.time()
            _st["agent_sigs"] = {k: v for k, v in _sigs.items() if _now - float(v) < 86400}
            stats["agent"] = str((_r.get("final") or {}).get("summary"))[:120]
            bot.state.save()
    except Exception as e:  # noqa: BLE001
        stats["agent_error"] = str(e)[:160]
        _log("agent: %s" % e)
    try:
        stats["pruned"] = mind.prune_cases()
    except Exception as e:  # noqa: BLE001
        _log("prune: %s" % e)
    try:
        hb = mind.heartbeat(bot, extra=stats)
        bot.state.log("mind_hb", **{k: v for k, v in (hb or {}).items() if k != "at"})
        bot.state.save()
    except Exception as e:  # noqa: BLE001
        _log("heartbeat: %s" % e)
    _log("done %s" % json.dumps(stats, ensure_ascii=False))
    try:
        LOCK.unlink()
    except Exception:
        pass


if __name__ == "__main__":
    main()
