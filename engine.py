"""engine.py —— 通用接单机器人入口（与站点解耦）。

用法：
  python engine.py selftest --profile makefun-competition
  python engine.py cycle    --profile makefun-competition --adapter makefun --mode observe
  python engine.py daemon   --profile makefun-competition --adapter makefun --mode control --interval 900

热插拔：
  - 已有站点：adapters/<name>_adapter.py 实现 Adapter 三个方法
  - 新站点/新任务类型：往 tasks/<name>/task.json 里写命令即可，不用改代码
"""

import argparse
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core import brain, contract, loop  # noqa: E402
import adapters  # noqa: E402


def load_profile(name):
    p = pathlib.Path(name)
    if p.suffix != ".json":
        p = ROOT / "profiles" / (name + ".json")
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    data["_path"] = str(p)
    return data


def _fixture():
    return {
        "site": "selftest",
        "offers": [
            {"id": "good-one", "pot_usd": 175, "places": 50, "entries": 3, "hours_left": 40, "fee_usd": 0, "kind": "program/v1"},
            {"id": "small-slots", "pot_usd": 100, "places": 5, "entries": 0, "hours_left": 30, "fee_usd": 0, "kind": "program/v1"},
            {"id": "paid-one", "pot_usd": 300, "places": 50, "entries": 2, "hours_left": 20, "fee_usd": 1.0, "kind": "program/v1"},
            {"id": "referral", "pot_usd": 175, "places": 50, "entries": 23, "hours_left": 52, "fee_usd": 0, "kind": "referral"},
            {"id": "deep-pit", "pot_usd": 1325, "places": 10, "entries": 72764, "hours_left": 102, "fee_usd": 0, "kind": "program/v1"},
        ],
        "entries": [
            {"id": "s1", "ref": "best-space-exploration-game", "valid": 1, "win_rate": 0.514, "rank": 1653},
            {"id": "s2", "ref": "best-soccer-game", "valid": 0, "win_rate": 0.0, "reasons": ["failed_tests"]},
        ],
        "budget": {"tokens_today": 1000, "tokens_left": 50000, "subs": 1},
        "holds": [],
        "incidents": [],
    }


def selftest(profile):
    ok, fail = 0, []

    def chk(name, cond, detail=""):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fail.append("%s %s" % (name, detail))

    f = contract.norm_facts(_fixture())
    chk("facts.offers", len(f["offers"]) == 5)

    rows = brain.rank_offers(f, profile)
    chk("rank.blocks_fee", any(r["blocked"] == "fee" for r in rows))
    chk("rank.blocks_places", any(r["blocked"] == "places_low" for r in rows))
    chk("rank.blocks_kind", any(r["blocked"] == "kind_blocked" for r in rows))
    top = [r for r in rows if r["blocked"] is None]
    chk("rank.has_qualified", bool(top), str([r["offer"]["id"] for r in rows]))

    acts = brain.heuristic_actions(f, profile, {"blacklist": {}})
    kinds = [a["kind"] for a in acts]
    chk("heuristic.builds", "build_submit" in kinds, kinds)
    chk("heuristic.sweep", "sweep" in kinds, kinds)
    chk("heuristic.repair_bad_entry", any(a["kind"] == "repair" for a in acts), kinds)
    chk("heuristic.no_deep_pit", all(a.get("id") != "deep-pit" for a in acts), kinds[:1])

    tmp = {"params": {}}
    ap, rj = brain.clamp_params(tmp, {"min_pot_usd": 9999, "evil_key": 1, "shots_repair": 9,
                                      "artifact_gate": "weird"})
    chk("clamp.min_pot_capped", ap.get("min_pot_usd") == 500.0, ap)
    chk("clamp.shots_capped", ap.get("shots_repair") == 3, ap)
    chk("clamp.reject_unknown", "evil_key" in rj)
    chk("clamp.reject_enum", "artifact_gate" in rj)

    bad = contract.norm_action({"kind": "rm -rf"}, set())
    chk("action.reject_unknown_kind", bad["kind"] == "idle", bad)
    bad2 = contract.norm_action({"kind": "build_submit", "id": "not-there"}, {"good-one"})
    chk("action.reject_unknown_id", bad2["kind"] == "idle", bad2)

    # 热插拔：清单式适配器真跑一遍
    try:
        ad = adapters.load("demo-echo", {"rules": {}, "params": {}}, "observe")
        if hasattr(ad, "observe"):
            obs = ad.observe()
            chk("manifest.observe", len(obs["offers"]) >= 1, obs)
            ex = ad.execute({"kind": "build_submit", "id": "x"}, mode="observe")
            chk("manifest.observe_mode_blocked", ex.get("skipped") == "observe_mode", ex)
    except Exception as e:  # noqa: BLE001
        fail.append("manifest.adapter %s" % str(e)[:120])

    print("SELFTEST %s  pass=%d fail=%d" % ("PASS" if not fail else "FAIL", ok, len(fail)))
    for x in fail:
        print("  ✗", x)
    return 0 if not fail else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "cycle", "daemon"])
    ap.add_argument("--profile", default="makefun-competition")
    ap.add_argument("--adapter", default="makefun")
    ap.add_argument("--mode", default="observe", choices=["observe", "assist", "control"])
    ap.add_argument("--interval", type=int, default=900)
    ap.add_argument("--memory", default=None)
    a = ap.parse_args()

    prof = load_profile(a.profile)
    if a.cmd == "selftest":
        return selftest(prof)

    ad = adapters.load(a.adapter, prof, a.mode)
    lp = loop.Loop(ad, prof, mode=a.mode, memory_name=a.memory or a.adapter)
    if a.cmd == "cycle":
        print(json.dumps(lp.cycle(), ensure_ascii=False))
        return 0
    lp.daemon(interval=a.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
