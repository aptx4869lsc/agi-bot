"""看一眼：给助手/人类用的体检报告（只读，不改任何东西）。"""
import json, pathlib, sys, time
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(r"D:\makefun-bot")
J = ROOT / "logs" / "journal.jsonl"
ST = ROOT / "state" / "state.json"


def rows(n=800):
    if not J.exists():
        return []
    out = []
    for line in J.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]:
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def ts(s):
    from datetime import datetime
    try:
        return datetime.strptime(s[:24], "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except Exception:
        return 0


ev = rows()
now = time.time()
st = json.loads(ST.read_text(encoding="utf-8")) if ST.exists() else {}
tasks = st.get("tasks") or {}

print("== 进程/预算 ==")
print("tokens_today=%s  subs_today=%s  day=%s" % (st.get("tokens_today"), st.get("submissions_today"), st.get("day")))
aq = st.get("audit") or {}
print("audit: last=%s healed=%s locks=%s" % (aq.get("last_iso"), aq.get("healed"), aq.get("locks")))

print("\n== 近 24h 事件 ==")
c = {}
for r in ev:
    if now - ts(r.get("t", "")) < 86400:
        c[r.get("event")] = c.get(r.get("event"), 0) + 1
print({k: v for k, v in sorted(c.items(), key=lambda x: -x[1])[:14]})

print("\n== 最近结果 ==")
res = [r for r in ev if r.get("event") in ("build_done", "submit")]
for r in res[-4:]:
    print("%s %s %s ok=%s" % (r["t"][11:19], r["event"], (r.get("slug") or "")[:38], r.get("ok")))
    for line in (r.get("tail") or "").splitlines():
        if any(k in line for k in ("not ready", "fix ", "failed,", "rejected")):
            print("    |", line[:140])

print("\n== 思考层 ==")
tri = [r for r in ev if r.get("event") in ("triage", "window_defer", "window_stale")]
for r in tri[-5:]:
    print("%s %s %s %s %s" % (r["t"][11:19], r.get("event"), (r.get("slug") or "")[:30],
                              r.get("kind"), r.get("action")))
if not tri:
    print("(还没有触发过)")

print("\n== 任务卡点 ==")
grp = {}
for s, t in tasks.items():
    stt = (t or {}).get("status")
    grp[stt] = grp.get(stt, 0) + 1
print(grp)
stuck = [(s, t) for s, t in tasks.items() if (t or {}).get("status") in ("needs_repair", "build_failed", "submit_failed")]
for s, t in stuck[:6]:
    tr = t.get("triage") or {}
    print(" - %s [%s] attempts=%s triage=%s" % (s[:44], t.get("status"), t.get("attempts"), tr.get("kind")))

print("\n== 进化 ==")
EV = ROOT / "evolve"
for v in sorted(EV.glob("*.verdict.json"))[-3:]:
    d = json.loads(v.read_text(encoding="utf-8"))
    print(" %s status=%s bp=%s bd=%s submit=%s why=%s" % (d.get("patch"), d.get("status"), d.get("bp"), d.get("bd"), d.get("submit"), (d.get("why") or "")[:40]))
c2 = (EV / "coach.md")
print(" coach.md:", "有 %d 条" % c2.read_text(encoding="utf-8").count("##") if c2.exists() else "空")
