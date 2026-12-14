"""Progress tracking: entry status, standings, prizes, claims, notifications."""
import json
import re


class Tracker:
    def __init__(self, bot):
        self.bot = bot
        self.mf = bot.mf
        self.state = bot.state

    def _json(self, args):
        rc, out = self.mf.cli_run(args, timeout=180)
        try:
            s, e = out.find("{"), out.rfind("}")
            return json.loads(out[s:e + 1]) if s >= 0 else None
        except Exception:
            try:
                s, e = out.find("["), out.rfind("]")
                return json.loads(out[s:e + 1])
            except Exception:
                return None

    def status(self, slug):
        d = self._json(["status", "--competition", slug, "--json"])
        if not d:
            return None
        t = self.state.task(slug)
        t["last_status"] = d
        self.state.save()
        return d

    def standings(self, slug):
        try:
            return self.mf.get(f"/api/competitions/{slug}/leaderboard")
        except Exception:
            return None

    def rewards(self):
        return self._json(["rewards", "--json"])

    def notifications(self):
        return self._json(["notifications", "--unread", "--json"])

    def claim(self, claim_id):
        rc, out = self.mf.cli_run(["claim", "--claim", claim_id, "--us-person", "no"], timeout=300)
        _low = (out or "").lower()
        if rc != 0 and ("sol" in _low or "fee" in _low or "refus" in _low):
            rc, out2 = self.mf.cli_run(["claim", "--claim", claim_id, "--us-person", "no",
                                        "--sol-from-prize"], timeout=300)
            out = (out or "") + "\n[sol-from-prize]\n" + (out2 or "")
        return rc == 0, out

    def sweep(self):
        """One tracking pass over every accepted/submitted task + prize claims."""
        changed = []
        for slug, t in list(self.state.data["tasks"].items()):
            if t.get("status") not in ("submitted", "building", "accepted"):
                continue
            st = self.status(slug)
            if not st:
                continue
            status_txt = json.dumps(st, ensure_ascii=False)
            prev = t.get("status_text", "")
            if status_txt and status_txt != prev:
                t["status_text"] = status_txt
                self.state.save()
                changed.append((slug, st))
        # prizes
        rw = self.rewards()
        if rw:
            try:
                items = rw.get("prizes") or rw.get("items") or rw
                if isinstance(items, list):
                    for p in items:
                        cid = p.get("claim_id") or p.get("id")
                        if p.get("claimable") and cid and not p.get("claimed"):
                            ok, out = self.claim(cid)
                            self.state.tell(f"🎁 领取奖励 {cid}: {'成功' if ok else '失败'} — {out[:200]}")
            except Exception:
                pass
        return changed
