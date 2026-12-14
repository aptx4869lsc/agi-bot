"""make.fun 适配器：把现有 bot.py 的能力包成通用接口，不重写已有构建/提交链路。

只读动作（observe/sweep）在任何模式都允许；写动作（build_submit/repair/release_hold）
必须 mode=control 才真正执行，避免与 bot daemon 抢单。
"""

import datetime
import json
import pathlib
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]  # D:\makefun-bot

from adapters.base import Adapter  # noqa: E402


def _hours_left(dl):
    try:
        t = datetime.datetime.fromisoformat(str(dl).replace("Z", "+00:00")).timestamp()
        return max(0.0, (t - time.time()) / 3600.0)
    except Exception:  # noqa: BLE001
        return 0.0


def _kind_of(slug, harness):
    """把站点语义（靠 slug 关键词）翻译成通用任务类型。

    这是适配器的职责：核心大脑只认 referral/warmup/build，不再知道 make.fun 的命名习惯。
    """
    s = str(slug or "").lower()
    if any(k in s for k in ("bounty", "boost", "referral", "invite", "refer-a")):
        return "referral"
    if "warmup" in s or "demo-day" in s:
        return "warmup"
    if "social" in s or "post-" in s[:6]:
        return "social"
    return "build"


class MakeFunAdapter(Adapter):
    name = "makefun"

    def _bot(self):
        if not hasattr(self, "_b"):
            import sys
            sys.path.insert(0, str(ROOT))
            import bot as botmod
            self._b = botmod.Bot()
        return self._b

    def observe(self):
        import config
        import mfapi
        cfg = config.load()
        lim = int((self.profile.get("rules") or {}).get("scan_offers", 200))
        mf = mfapi.MakeFun(cfg["makefun"])
        try:
            comps = mf.competitions(limit=lim) or []
        except Exception as e:  # noqa: BLE001
            comps = []
            inc = ["scan_failed:%s" % str(e)[:80]]
        else:
            inc = []
        offers = []
        for c in comps:
            if str(c.get("status") or "") != "open":
                continue
            offers.append({
                "id": c.get("slug"),
                "title": c.get("title") or c.get("slug"),
                "pot_usd": float(c.get("potUsd") or 0),
                "places": int(c.get("paidPlaces") or 0),
                "entries": int(c.get("submissionCount") or 0),
                "hours_left": _hours_left(c.get("deadline")),
                "fee_usd": float(c.get("entryFeeUsd") or 0),
                "kind": _kind_of(c.get("slug") or "", c.get("harnessKind")),
                "raw": {"status": c.get("status")},
            })

        open_slugs = {o["id"] for o in offers}
        self._open = open_slugs

        # 我方判分记录（feedback 落盘的真数据）
        entries, seen = [], {}
        p = ROOT / "state" / "results.jsonl"
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]:
                try:
                    r = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                sid = r.get("sid") or ""
                seen.pop(sid, None)  # 同一场多次判分只留最后一次
                seen[sid] = r
            for sid, r in seen.items():
                entries.append({
                    "id": r.get("sid") or r.get("comp") or "",
                    "ref": r.get("comp") or "",
                    "valid": int(r.get("valid") or 0),
                    "win_rate": float(r.get("win_rate") or 0),
                    "rank": int(r.get("rank") or 0),
                    "reasons": r.get("reasons") or [],
                    "open": (r.get("comp") in open_slugs),
                })

        st = {}
        try:
            st = json.loads((ROOT / "state" / "state.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        pol = cfg.get("policy") or {}
        budget = {
            "tokens_today": int(st.get("tokens_today") or 0),
            "tokens_max": int(pol.get("max_tokens_per_day") or 30000000),
            "tokens_left": int(pol.get("max_tokens_per_day") or 30000000) - int(st.get("tokens_today") or 0),
            "subs": int(st.get("submissions_today") or 0),
            "subs_max": int(pol.get("max_submissions_per_day") or 0),
        }
        return {"site": self.name, "offers": offers, "entries": entries,
                "budget": budget, "holds": list(st.get("holds") or [])[:200],
                "incidents": inc}

    def _is_open(self, slug):
        if getattr(self, "_open", None) is not None:
            return slug in self._open
        try:
            for c in (self._bot().mf.competitions(limit=200) or []):
                if c.get("slug") == slug:
                    return str(c.get("status") or "") == "open"
        except Exception:  # noqa: BLE001
            return True  # 查不通就别拦，交给下游报错
        return False

    def execute(self, action, mode="observe"):
        k = action.get("kind")
        if mode == "observe":
            return {"ok": True, "skipped": "observe_mode", "kind": k}
        b = self._bot()
        if k == "sweep":
            b.sweep_scores()
            return {"ok": True, "kind": k}
        if k == "release_hold":
            slug = action.get("id") or ""
            try:
                b.state.data["holds"].remove(slug)
                t = b.state.task(slug)
                t["status"] = "needs_repair"
                b.state.save()
                return {"ok": True, "kind": k, "slug": slug}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "err": str(e)[:120]}
        if k == "repair":
            slug = action.get("id") or ""
            if not self._is_open(slug):
                return {"ok": False, "err": "competition_closed"}
            b.repair_one(slug)
            return {"ok": True, "kind": k, "slug": slug}
        if k == "build_submit":
            if mode != "control":
                return {"ok": True, "skipped": "assist_mode_build_off"}
            slug = action.get("id") or ""
            import judge as judge_mod
            mf = b.mf
            comps = [c for c in (mf.competitions(limit=200) or []) if c.get("slug") == slug]
            if not comps:
                return {"ok": False, "err": "slug_not_open"}
            req = mf.requirements(slug)
            s = judge_mod.summarize(comps[0], req)
            s["_req"] = req
            s["_gate"] = None
            b.build_one(s)
            return {"ok": True, "kind": k, "slug": slug}
        if k in ("observe", "idle"):
            return {"ok": True, "skipped": k}
        return {"ok": False, "err": "unknown_action:%s" % k}
