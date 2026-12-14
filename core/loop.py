"""通用闭环：感知 → 判断 → 决策 → 执行 → 回收。

站点无关。任何 adapter 实现 observe/execute/reflect 三个方法即可热插拔。
每次循环落一条 engine.jsonl，并把教训写进 memory，下一轮决策真的读它
（这是"假闭环"和"真闭环"的分界线：反馈必须改变下一轮的选择）。
"""

import json
import os
import pathlib
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
LOGS = ROOT / "logs"

from core import brain, contract  # noqa: E402


def _jpath():
    return LOGS / "engine.jsonl"


def elog(event, **kw):
    LOGS.mkdir(exist_ok=True)
    kw.update({"event": event, "t": contract.now()})
    with open(_jpath(), "a", encoding="utf-8") as f:
        f.write(json.dumps(kw, ensure_ascii=False) + "\n")


class Memory:
    """跨轮记忆：黑名单、参数漂移史、最近教训。落 state/engine_memory.json。"""

    def __init__(self, name):
        self.path = STATE / ("engine_memory_%s.json" % name)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except Exception:
            self.data = {}

    def get(self, k, d=None):
        return self.data.get(k, d)

    def save(self):
        STATE.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")

    def blacklist(self, key, why):
        # 带过期：瞬时故障不该把目标永久拉黑，24 小时后自动再给一次机会
        self.data.setdefault("blacklist", {})[key] = {"why": str(why)[:120],
                                                      "t": contract.now(), "exp": time.time() + 86400}
        self.save()

    def clean(self):
        now = time.time()
        bl = self.data.get("blacklist") or {}
        for k, v in list(bl.items()):
            if float(v.get("exp") or 0) < now:
                del bl[k]
        self.data["blacklist"] = bl
        self.save()

    def lesson(self, text):
        lst = self.data.setdefault("lessons", [])
        lst.append({"t": contract.now(), "note": str(text)[:200]})
        del lst[:-50]
        self.save()


class Loop:
    def __init__(self, adapter, profile, mode="observe", memory_name=None):
        self.ad = adapter
        self.p = profile
        self.mode = mode
        self.mem = Memory(memory_name or adapter.name)
        self.allow_control = mode == "control"
        self.allow_write = mode in ("assist", "control")

    # ---------------- 1 感知 ----------------
    def sense(self):
        f = contract.norm_facts(self.ad.observe())
        elog("sense", site=f["site"], offers=len(f["offers"]), entries=len(f["entries"]),
             holds=len(f["holds"]), budget=f["budget"])
        return f

    # ---------------- 2 判断 ----------------
    def judge(self, facts):
        rows = brain.rank_offers(facts, self.p)
        ok = [r for r in rows if r["blocked"] is None]
        health = "ok"
        if float(facts["budget"].get("tokens_left", 1)) <= 0:
            health = "budget_out"
        elif not ok:
            health = "no_offer"
        elog("judge", health=health, qualified=len(ok),
             best=(ok[0]["offer"]["id"][:44] if ok else None),
             best_score=(ok[0]["score"] if ok else None))
        return {"rows": rows, "qualified": ok, "health": health}

    # ---------------- 3 决策 ----------------
    def decide(self, facts, verdict):
        allow = self.allow_control
        if verdict["health"] == "budget_out":
            acts = [{"kind": "observe", "why": "budget_out"}]
            notes, ups = "", {}
        else:
            acts, notes, ups = brain.think(facts, self.p, self.mem.data, allow_control=allow)
        applied, rejected = ({}, {}) if not self.allow_write else brain.clamp_params(self.p, ups)
        if applied:
            self.save_profile()
            elog("param_update", applied=applied, rejected=rejected)
        elog("decide", mode=self.mode, actions=acts, notes=notes,
             applied=applied, rejected=rejected,
             disabled=(None if allow else "control_off"))
        return acts

    def save_profile(self):
        p = self.p.get("_path")
        if not p:
            return
        try:
            pathlib.Path(p).write_text(json.dumps(
                {k: v for k, v in self.p.items() if not k.startswith("_")},
                ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            elog("profile_save_error", err=str(e)[:160])

    # ---------------- 4 执行 ----------------
    def act(self, actions, facts):
        done = []
        for a in actions:
            if a["kind"] == "idle":
                continue
            try:
                r = self.ad.execute(a, mode=self.mode)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "err": str(e)[:180]}
                elog("act_error", action=a, err=r["err"])
            done.append({"action": a, "result": r})
            elog("act", kind=a["kind"], id=a.get("id"), ok=r.get("ok"), info=str(r)[:200])
        return done

    # ---------------- 5 回收 ----------------
    def reflect(self, before, done):
        after = contract.norm_facts(self.ad.observe())
        d_subs = int(after["budget"].get("subs", 0)) - int(before["budget"].get("subs", 0))
        d_tok = int(after["budget"].get("tokens_today", 0)) - int(before["budget"].get("tokens_today", 0))
        new_entries = [e for e in after["entries"] if e["id"] not in
                       set(x["id"] for x in before["entries"])]
        good = [e for e in new_entries if e["valid"] and e["win_rate"] >= 0.5]
        bad = [e for e in new_entries if (not e["valid"]) or e["win_rate"] < 0.2]

        # 回收必须改变下一轮：连续失败的动作目标进黑名单，成功则解禁
        fails = self.mem.get("fails", {})
        for d in done:
            if d["action"]["kind"] in ("build_submit", "repair"):
                key = d["action"].get("id") or ""
                if not key:
                    continue
                if not d["result"].get("ok"):
                    fails[key] = min(9, int(fails.get(key, 0)) + 1)
                    if fails[key] >= 2:
                        self.mem.blacklist(key, "execute_failed x%d" % fails[key])
                else:
                    fails.pop(key, None)
        if bad:
            self.mem.lesson("低分回收：%s" % json.dumps(
                [{"ref": e["ref"][:20], "win": e["win_rate"], "reasons": e["reasons"][:3]} for e in bad[:2]],
                ensure_ascii=False))
        if good:
            self.mem.lesson("有效胜出：%s" % json.dumps(
                [{"ref": e["ref"][:20], "win": e["win_rate"]} for e in good[:2]], ensure_ascii=False))
        self.mem.data["fails"] = fails
        self.mem.data["last_cycle"] = {"t": contract.now(), "subs_delta": d_subs,
                                       "tokens_delta": d_tok, "new_entries": len(new_entries)}
        self.mem.save()

        elog("reflect", subs_delta=d_subs, tokens_delta=d_tok, new_entries=len(new_entries),
             good=len(good), bad=len(bad),
             avg_win=(round(sum(e["win_rate"] for e in after["entries"])
                            / max(1, len(after["entries"]), ), 3)
                      if after["entries"] else None))
        return {"subs_delta": d_subs, "tokens_delta": d_tok, "new": len(new_entries)}

    # ---------------- 一轮 ----------------
    def cycle(self):
        self.mem.clean()
        facts = self.sense()
        verdict = self.judge(facts)
        acts = self.decide(facts, verdict)
        done = self.act(acts, facts)
        stats = self.reflect(facts, done)
        (STATE / "engine_hb.json").write_text(json.dumps(
            {"t": contract.now(), "mode": self.mode, "site": self.ad.name,
             "stats": stats}, ensure_ascii=False), encoding="utf-8")
        return stats

    def daemon(self, interval=900):
        elog("engine_boot", mode=self.mode, site=self.ad.name, interval=interval)
        while True:
            try:
                self.cycle()
            except Exception as e:  # noqa: BLE001
                elog("cycle_error", err=str(e)[:200])
            time.sleep(interval)
