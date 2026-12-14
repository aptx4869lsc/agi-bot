# -*- coding: utf-8 -*-
"""make.fun 站上额度读取（只读，不消耗提交次数）。

RULES 要求：提交前先读 GET /api/competitions/<slug>/quota（MCP get_entry_quota），
can_submit=false 或当日/总量额度为 0 时不要提交。
day: {cap,taken,refused,left,limit:{max,used,left}} total:{max,left} hard_limit:{max,left}
账号每日硬顶 50；被站方拒掉的记入 day.refused（仍占当日额度）；CLI 本地校验拒绝不计。
"""
import json, os, urllib.request

CRED = os.path.join(os.path.expanduser("~"), ".makefun", "credentials")


def _key():
    try:
        j = json.load(open(CRED, encoding="utf-8"))
    except Exception:
        return None
    for _origin, v in (j.get("keys") or {}).items():
        if isinstance(v, dict) and v.get("key"):
            return v["key"]
    return None


def read(slug, origin="https://make.fun", timeout=20):
    k = _key()
    if not k:
        return {"error": "no api key"}
    try:
        req = urllib.request.Request(origin + "/api/competitions/" + slug + "/quota",
                                     headers={"x-api-key": k, "User-Agent": "makefun-bot/1.0"})
        return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}


def can_submit(q):
    if not isinstance(q, dict) or q.get("error"):
        return None
    if q.get("can_submit") is False:
        return False
    if int(q.get("entries_left") or 0) <= 0:
        return False
    for blk, f in ((q.get("hard_limit") or {}, "left"), (q.get("total") or {}, "left"),
                   ((q.get("day") or {}).get("limit") or {}, "left")):
        if blk and int(blk.get(f) or 0) <= 0:
            return False
    return True


def summary(q):
    if not isinstance(q, dict):
        return ""
    if q.get("error"):
        return "quota_error:" + str(q["error"])[:80]
    day = q.get("day") or {}; lim = day.get("limit") or {}
    hl = q.get("hard_limit") or {}; tot = q.get("total") or {}
    return ("day %s/%s left %s | acct %s/%s | total %s | hard %s | can_submit %s" % (
        day.get("taken"), day.get("cap"), day.get("left"), lim.get("used"), lim.get("max"),
        tot.get("left"), hl.get("left"), q.get("can_submit")))
