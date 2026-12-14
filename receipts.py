# -*- coding: utf-8 -*-
"""提交回执回读：把平台给的真实结果（status / error / score / rank）写回任务时间线。

此前机器人提交完从不看结果，"为什么被拒"只能靠猜。平台实测接口：
  GET /api/competitions/<slug>/submissions?limit=200[&cursor=...]  按时间倒序的作品列表
  GET /api/submissions/<id>                                       单条详情（status/error/score/rank）
列表分页用 next_cursor，热门的单我方条目可能在千条之外，所以按 cursor 往后翻有限页。
"""
import time

PAGE = 200
MAX_PAGES = 6


def _find_mine(bot, slug, me):
    base = "/api/competitions/%s/submissions" % slug
    cur = None
    for i in range(MAX_PAGES):
        q = {"limit": PAGE}
        if cur:
            q["cursor"] = cur
        d = bot.mf.get(base, params=q, timeout=30) or {}
        items = d.get("items") or []
        mine = [x for x in items if (x.get("handle") or "") == me]
        if mine:
            return max(mine, key=lambda x: str(x.get("created_at") or "")), i
        cur = d.get("next_cursor")
        if not cur or not items:
            break
    return None, MAX_PAGES


def poll(bot, every=1800, max_slugs=5):
    st = bot.state.data
    if time.time() - float(st.get("receipt_poll_at") or 0) < every:
        return 0
    tasks = st.get("tasks") or {}
    slugs = [s for s, t in tasks.items()
             if (t or {}).get("status") in ("submitted", "finished", "graded", "rejected_run")][-max_slugs:]
    me = getattr(bot.mf, "handle", "") or ""
    changed = 0
    for slug in slugs:
        try:
            m, pages = _find_mine(bot, slug, me)
            if not m:
                bot.state.log("receipt", slug=slug, mine=0, pages=pages)
                continue
            det = {}
            if m.get("id"):
                try:
                    det = bot.mf.get("/api/submissions/%s" % m["id"], timeout=30) or {}
                except Exception:
                    det = {}
            runs = det.get("runs") or []
            run = runs[0] if runs else {}
            rec = {"slug": slug, "id": m.get("id"), "status": det.get("status") or m.get("status"),
                   "score": det.get("score", m.get("score")), "rank": det.get("rank", m.get("rank")),
                   "error": det.get("error"), "commit": (m.get("commit_sha") or "")[:12],
                   "run_status": run.get("status"), "run_error": run.get("error"),
                   "wall_ms": run.get("wall_ms"), "harness": str(run.get("harness_version") or "")[:34],
                   "image": str(run.get("image_digest") or "")[7:19],
                   "phase_status": ((det.get("scores") or [{}])[0]).get("status")}
            bot.state.log("receipt", **rec)
            t = tasks.get(slug) or {}
            prev = t.get("receipt") or {}
            if (rec["status"] or "") != (prev.get("status") or "") or rec["error"] != prev.get("error"):
                t["receipt"] = rec
                bot.state.tell("🧾 回执 %s\n%s / run=%s %sms\n%s" % (
                    slug[:42], rec["status"] or "?", rec["run_status"] or "?",
                    rec["wall_ms"] if rec["wall_ms"] is not None else "-",
                    str(rec["error"] or rec["run_error"] or "")[:220]))
                changed += 1
        except Exception as e:  # noqa: BLE001
            bot.state.log("receipt_error", slug=slug, err=str(e)[:150])
    st["receipt_poll_at"] = time.time()
    if changed:
        bot.state.save()
    return changed
