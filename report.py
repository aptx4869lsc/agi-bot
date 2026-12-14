"""每 5 小时一份工作报告；这段时间没有任何新进展就跳过，不打扰主人。"""
import json
import pathlib
import time

ROOT = pathlib.Path(__file__).resolve().parent
JOURNAL = ROOT / "logs" / "journal.jsonl"
REPORTS = ROOT / "state" / "reports"
REPORTS.mkdir(parents=True, exist_ok=True)

INTERVAL = 5 * 3600
NEWSY = {"judge", "build_start", "build_done", "bundle", "submit", "claim",
         "result", "tell", "rank", "build_error", "submit_failed", "bundle_failed",
         "submit_status", "submit_status_error", "submit_status_no_match"}


def _events_since(ts):
    out = []
    if not JOURNAL.exists():
        return out
    for line in JOURNAL.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        t = e.get("t") or ""
        try:
            when = time.mktime(time.strptime(t[:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            continue
        if when > ts:
            out.append(e)
    return out


def compose(state, events):
    tasks = state.data.get("tasks", {})
    submitted = [(k, v) for k, v in tasks.items() if v.get("status") == "submitted"]
    scored = [(k, v) for k, v in tasks.items() if v.get("status") in ("scored", "checked")]
    failed = [(k, v) for k, v in tasks.items() if str(v.get("status", "")).endswith("failed")]
    lines = [f"## 工作报告 {time.strftime('%Y-%m-%d %H:%M')}",
             f"账号 {state.data.get('account', {}).get('handle')}｜今日提交 {state.data.get('submissions_today', 0)}｜tokens {state.data.get('tokens_today', 0)}"]
    if submitted:
        lines.append("已提交/在评：")
        for k, v in submitted[-6:]:
            lines.append(f"- {k}（{v.get('submitted_at', '')}）{v.get('repo', '')}")
    if scored:
        lines.append("评分/校验阶段：")
        for k, v in scored[-6:]:
            lines.append(f"- {k} score={v.get('score')} stage={v.get('stage', '')}")
    if failed:
        lines.append("失败待修：")
        for k, v in failed[-4:]:
            lines.append(f"- {k} {str(v.get('last', ''))[:160]}")
    kinds = {}
    for e in events:
        kinds[e.get("event")] = kinds.get(e.get("event"), 0) + 1
    lines.append("本期事件：" + "，".join(f"{k}×{v}" for k, v in sorted(kinds.items())))
    return "\n".join(lines)


def maybe_report(state, force=False):
    last = float(state.data.get("last_report_at") or 0)
    if not force and time.time() - last < INTERVAL:
        return None
    events = _events_since(last)
    news = [e for e in events if e.get("event") in NEWSY and e.get("event") != "tell"]
    if not news and not force:
        state.data["last_report_at"] = time.time()
        state.save()
        return None
    text = compose(state, events)
    f = REPORTS / f"{time.strftime('%Y%m%d-%H%M')}.md"
    f.write_text(text + "\n", encoding="utf-8")
    state.data["last_report_at"] = time.time()
    state.data.setdefault("reports", []).append(str(f))
    state.save()
    return text
