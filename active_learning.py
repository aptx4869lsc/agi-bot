"""active_learning.py — 把 muse-active-learning 的纯提示词规约改成可审计的机器实现。

与提示词版的区别：
1. 记忆不是 Markdown 手写，而是 state/methods.json 台账，计数由脚本递增。
2. 检索前强制脱敏（scrub），密钥/路径/IP/邮箱只留占位符。
3. 升级闸门用可测数字：uses>=5 且 improvements>=2 且 gain>=0.02，并要 approved。
4. 失效检测：last_verified 超过 90 天的方法标记为 stale，不直接复用。
5. 死路单独记 dead_ends，避免重复踩坑。

CLI:
  python active_learning.py record --id x --name 名 --problem 问题 --source 源 --usage 用法 --limits 限制
  python active_learning.py reuse  --id x
  python active_learning.py verify --id x --check "命令/指标" --ok
  python active_learning.py improve --id x --note "改了什么" --gain 0.031
  python active_learning.py promote --id x [--approve]
  python active_learning.py scrub  --text "..."
  python active_learning.py show
"""
import argparse, json, pathlib, re, sys, time

STALE_DAYS = 90
PROMOTE_USES = 5
PROMOTE_IMPROVEMENTS = 2
PROMOTE_GAIN = 0.02

PATTERNS = [
    (r"ghp_[A-Za-z0-9]{20,}", "<GH_TOKEN>"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "<GH_TOKEN>"),
    (r"sk-[A-Za-z0-9]{16,}", "<API_KEY>"),
    (r"AKIA[0-9A-Z]{12,}", "<AWS_KEY>"),
    (r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}", "<JWT>"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "<PRIVATE_KEY>"),
    (r"\b[A-Za-z]:\\[^\s\"']+", "<WIN_PATH>"),
    (r"/(?:home|Users|root)/[^\s\"']+", "<UNIX_PATH>"),
    (r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<IP>"),
    (r"[\w.+-]+@[\w-]+\.[\w.]+", "<EMAIL>"),
    (r"\b1[3-9]\d{9}\b", "<PHONE>"),
]
INTERNAL = [("makefun-bot", "makefun-bot"), ("token-radar", "token-radar")]


def scrub(text):
    out = str(text)
    for pat, rep in PATTERNS:
        out = re.sub(pat, rep, out)
    for word, rep in INTERNAL:
        out = out.replace(word, rep)
    return out


def ledger(root):
    return pathlib.Path(root) / "state" / "methods.json"


def load(root):
    p = ledger(root)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"methods": [], "dead_ends": [], "updated": ""}


def save(root, d):
    p = ledger(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    d["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def find(d, mid):
    for m in d["methods"]:
        if m["id"] == mid:
            return m
    return None


def cmd_record(root, a):
    d = load(root)
    m = find(d, a.id)
    if m is None:
        m = {"id": a.id, "name": a.name, "problem": a.problem, "source": a.source,
             "usage": a.usage, "limits": a.limits, "uses": 0, "improvements": 0,
             "verified": False, "last_verified": "", "gain_last": 0.0, "approved": False}
        d["methods"].append(m)
    m["uses"] += 1
    m["last_used"] = time.strftime("%Y-%m-%d")
    save(root, d)
    return "RECORD %s uses=%d (verified=%s)" % (m["id"], m["uses"], m["verified"])


def cmd_reuse(root, a):
    d = load(root)
    m = find(d, a.id)
    if not m:
        return "MISS %s — 方法库没有这条，去检索（记得先 scrub）" % a.id
    try:
        age = (time.time() - time.mktime(time.strptime(m["last_verified"], "%Y-%m-%d"))) / 86400
    except Exception:
        age = 1e9
    if not m["verified"]:
        return "STALE %s — 从未验收，不许直接复用" % a.id
    if age > STALE_DAYS:
        return "STALE %s — 上次验收 %.0f 天前，先重新验收" % (a.id, age)
    m["uses"] += 1
    m["last_used"] = time.strftime("%Y-%m-%d")
    save(root, d)
    return "REUSE %s uses=%d (verified %.0f 天前)" % (a.id, m["uses"], age)


def cmd_verify(root, a):
    d = load(root)
    m = find(d, a.id)
    if not m:
        return "MISS %s" % a.id
    m["verified"] = bool(a.ok)
    m["last_verified"] = time.strftime("%Y-%m-%d")
    m["verify_check"] = a.check
    save(root, d)
    return "VERIFY %s ok=%s check=%s" % (a.id, bool(a.ok), a.check)


def cmd_improve(root, a):
    d = load(root)
    m = find(d, a.id)
    if not m:
        return "MISS %s" % a.id
    if not m["verified"]:
        return "REFUSE %s — 改进没验收通过就不能计数" % a.id
    m["improvements"] += 1
    m["gain_last"] = round(float(a.gain), 4)
    m.setdefault("improve_notes", []).append(
        {"date": time.strftime("%Y-%m-%d"), "note": a.note, "gain": round(float(a.gain), 4)})
    save(root, d)
    return "IMPROVE %s improvements=%d gain=%.3f" % (a.id, m["improvements"], m["gain_last"])


def cmd_promote(root, a):
    d = load(root)
    m = find(d, a.id)
    if not m:
        return "MISS %s" % a.id
    if a.approve:
        m["approved"] = True
        save(root, d)
        return "APPROVED %s — 可安装，但必须核验 skill 名与路由" % a.id
    gaps = []
    if m["uses"] < PROMOTE_USES:
        gaps.append("uses %d/%d" % (m["uses"], PROMOTE_USES))
    if m["improvements"] < PROMOTE_IMPROVEMENTS:
        gaps.append("improvements %d/%d" % (m["improvements"], PROMOTE_IMPROVEMENTS))
    if m["gain_last"] < PROMOTE_GAIN:
        gaps.append("gain %.3f/%.3f" % (m["gain_last"], PROMOTE_GAIN))
    if not m["verified"]:
        gaps.append("not verified")
    if gaps:
        return "HOLD %s — %s" % (a.id, "; ".join(gaps))
    if not m["approved"]:
        return "PROPOSE %s — 三项达标，等用户批准（promote --approve）" % a.id
    return "READY %s — 三项达标且已批准" % a.id


def cmd_scrub(root, a):
    return "SCRUB " + scrub(a.text)


def cmd_show(root, a):
    d = load(root)
    lines = ["methods=%d dead_ends=%d" % (len(d["methods"]), len(d["dead_ends"]))]
    for m in d["methods"]:
        lines.append("%-22s uses=%d imp=%d ver=%s gain=%.3f appr=%s" % (
            m["id"], m["uses"], m["improvements"], m["verified"], m["gain_last"], m["approved"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=r"D:\makefun-bot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("record"); p.add_argument("--id", required=True); p.add_argument("--name", default="")
    p.add_argument("--problem", default=""); p.add_argument("--source", default="")
    p.add_argument("--usage", default=""); p.add_argument("--limits", default="")
    p = sub.add_parser("reuse"); p.add_argument("--id", required=True)
    p = sub.add_parser("verify"); p.add_argument("--id", required=True)
    p.add_argument("--check", default=""); p.add_argument("--ok", action="store_true")
    p = sub.add_parser("improve"); p.add_argument("--id", required=True)
    p.add_argument("--note", default=""); p.add_argument("--gain", type=float, default=0.0)
    p = sub.add_parser("promote"); p.add_argument("--id", required=True); p.add_argument("--approve", action="store_true")
    p = sub.add_parser("scrub"); p.add_argument("--text", required=True)
    sub.add_parser("show")
    a = ap.parse_args(argv)
    fn = {"record": cmd_record, "reuse": cmd_reuse, "verify": cmd_verify, "improve": cmd_improve,
          "promote": cmd_promote, "scrub": cmd_scrub, "show": cmd_show}[a.cmd]
    print(fn(a.root, a))
    return 0


if __name__ == "__main__":
    sys.exit(main())
