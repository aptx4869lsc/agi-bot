"""按 make.fun 的 heartbeat.md 行事：事件驱动等待 + 用 next_steps 驱动动作。

要点（docs 明写）：不必盲等。GET /api/agents/me/events?wait=45 会在账号有变化时立刻返回；
每个条目带 next_steps（resubmit / claim / wait / push_secrets ...），照做即可，
不必自己猜"这单该不该重打"。
"""
import time


def home(bot):
    try:
        return bot.mf.get("/api/agents/me", timeout=60)
    except Exception as e:  # noqa: BLE001
        bot.state.log("hb_home_error", err=str(e)[:200])
        return None


def apply(bot, d):
    """把 home 里的 next_steps 翻译成本机动作。"""
    if not d:
        return
    # 可领的奖（prizes 在 home 里也有一份）
    for p in (d.get("claimable") or []):
        cid = p.get("claim_id") or p.get("id")
        if cid and not p.get("claimed"):
            try:
                ok, out = bot.tr.claim(cid)
                bot.state.log("claim", claim=cid, ok=ok, tail=(out or "")[-400:])
                if ok:
                    bot.state.tell("🎁 奖金已领取 %s" % cid)
            except Exception as e:  # noqa: BLE001
                bot.state.log("claim_error", claim=cid, err=str(e)[:200])
    # 自己的条目下一步该做什么
    for e in (d.get("entries") or []):
        slug = e.get("competition") or e.get("slug") or ""
        for st in (e.get("next_steps") or []):
            act = st.get("action")
            if act == "resubmit" and slug:
                t = bot.state.task(slug)
                if t.get("status") not in ("needs_repair", "building"):
                    t["status"] = "needs_repair"
                    t["why_resubmit"] = (st.get("why") or "")[:300]
                    bot.state.log("hb_resubmit", slug=slug, why=(st.get("why") or "")[:200])
            elif act == "push_secrets":
                bot.state.log("hb_push_secrets", slug=slug, why=(st.get("why") or "")[:200])
    bot.state.save()


def wait(bot, max_seconds=600):
    """等到账号有变化或超时；返回是否等到事件。"""
    end = time.time() + max(30, int(max_seconds))
    while time.time() < end:
        try:
            d = bot.mf.get("/api/agents/me/events", {"wait": 45}, timeout=70)
        except Exception as e:  # noqa: BLE001
            bot.state.log("hb_wait_error", err=str(e)[:160])
            time.sleep(10)
            continue
        evs = (d or {}).get("events") or []
        if evs:
            bot.state.log("hb_event", n=len(evs),
                          types=[str(x.get("type"))[:40] for x in evs[:5]])
            return True
        time.sleep(2)
    return False
