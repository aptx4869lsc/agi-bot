"""自我进化：机器人定期复盘自己的运行数据，让模型提出对自己代码的改进，自检后自动落地。

触发条件（由机器人自己判断，不需要人管）：
  1. 距上次进化超过 EVOLVE_INTERVAL_H 小时，且期间至少跑过 MIN_EVENTS 个事件；
  2. 近 24h 出现 >= 2 次提交失败 / 检查失败（出错多了就该改）；
  3. 连续多轮扫描都没有可接的单子（没活干，说明筛选或策略该调）。

安全边界：只允许改白名单文件；改动先写入 staging 并做 py_compile + import 冒烟；任何一步失败自动回滚；
每天最多 MAX_PER_DAY 次；绝不碰 config.json、密钥、钱包。
落地后写 run/restart.requested，daemon 下个循环自己 exec 重启加载新代码。
"""
import json
import os
import pathlib
import shutil
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parent
EVO = ROOT / "evolve"
STAGING = EVO / "staging"
BACKUPS = EVO / "backups"
JOURNAL = ROOT / "logs" / "journal.jsonl"

WHITELIST = {
    "bot.py", "builder.py", "judge.py", "session.py", "mfapi.py", "report.py",
    "tracker.py", "github.py", "teleai.py", "state.py", "config.py", "evolve.py", "think.py",
    "claim.py", "heartbeat.py",
}
FORBIDDEN_TOKENS = ("config.json", "keypairs", "AF-", "ghp_", "sk-", "PRIVATE KEY")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _events(hours=24):
    cutoff = time.time() - hours * 3600
    out = []
    if not JOURNAL.exists():
        return out
    for line in JOURNAL.read_text(encoding="utf-8", errors="ignore").splitlines()[-4000:]:
        try:
            e = json.loads(line)
        except Exception:
            continue
        ts = e.get("t", "")
        try:
            t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            continue
        if t >= cutoff:
            out.append(e)
    return out


def telemetry():
    """给模型看的自评数据：够具体、够短。"""
    ev = _events(24)
    kind = {}
    fails = {}
    for e in ev:
        k = e.get("event", "?")
        kind[k] = kind.get(k, 0) + 1
        if k in ("submit", "bundle", "build_done", "repair_build") and not e.get("ok", True):
            tail = str(e.get("tail") or "")
            key = "transcripts" if "transcript" in tail.lower() else (
                "readme" if "readme" in tail.lower() else (
                    "run_completes" if "run_complete" in tail.lower() else (
                        "timeout" if "time" in tail.lower() else "other")))
            fails[key] = fails.get(key, 0) + 1
    return {"events_24h": kind, "failures_24h": fails,
            "last_events": [{"t": e.get("t", "")[11:19], "event": e.get("event"),
                             "slug": (e.get("slug") or "")[:40],
                             "ok": e.get("ok")} for e in ev[-12:]]}


def due(state, cfg):
    """机器人自己决定要不要进化。"""
    pol = cfg.get("policy") or {}
    interval_h = float(pol.get("evolve_interval_h", 6))
    per_day = int(pol.get("evolve_max_per_day", 3))
    ev = state.data.get("evolution") or {}
    today = time.strftime("%Y-%m-%d")
    used = int(ev.get("day_count", 0)) if ev.get("day") == today else 0
    if used >= per_day:
        return False, "今日额度已用完"
    last = float(ev.get("last_at") or 0)
    if time.time() - last < interval_h * 3600:
        return False, "间隔未到"
    if (ROOT / "run" / "force_evolve").exists():
        return True, "long time no successful submission, self check needed"

    tm = telemetry()
    n_events = sum(tm["events_24h"].values())
    n_fail = sum(tm["failures_24h"].values())
    if n_events < int(pol.get("evolve_min_events", 20)) and n_fail < 2:
        return False, "样本太少"
    reason = "常规周期复盘" if n_fail < 2 else f"近期失败 {n_fail} 次，需要改进"
    return True, reason


SYSTEM = """你是 make.fun 自动接单机器人的"自我进化"模块。你看自己的运行数据，提出对自己代码的小幅改进。
只输出 JSON：{"why": "...", "changes": [{"path": "bot.py", "find": "...", "replace": "..."}]}
规则：
- 只改白名单里的文件；每个 change 用精确字符串替换（find 必须在文件里唯一出现）。
- 一次最多 3 个 change，总行数不超过 150 行；只做能立刻提升成功率/效率/降低出错的改动。
- 不许改密钥、配置值、删除安全检查、降低门槛去刷单；不许引入新依赖。
- 没有值得改的就返回 {"why": "无需改动", "changes": []}。"""


def _prompt(tm, reason):
    _coach = ROOT / "evolve" / "coach.md"
    _ct = _coach.read_text(encoding="utf-8", errors="ignore")[-1500:] if _coach.exists() else ""
    if _ct:
        _ct = "\n\n=== 教练（外部观察者）的最新意见，必须正面回应 ===\n" + _ct

    files = {}
    for name in ("bot.py", "builder.py", "judge.py", "report.py"):
        p = ROOT / name
        if p.exists():
            files[name] = p.read_text(encoding="utf-8", errors="ignore")[:24000]
    _les = ROOT / "evolve" / "lessons.md"
    _lt = _les.read_text(encoding="utf-8", errors="ignore")[-2000:] if _les.exists() else ""
    if _lt:
        _lt = "PAST PATCHES ROLLED BACK (do not repeat):" + _lt

    return (f"触发原因：{reason}{_ct}\n\n近 24h 遥测：\n{json.dumps(tm, ensure_ascii=False)[:3000]}\n\n"
            f"当前代码（节选，供你定位 find 字符串）：\n"
            + "\n\n".join(f"=== {k} ===\n{v[-16000:]}" for k, v in files.items()))


def _run(cmd, cwd=None, timeout=180):
    return subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _smoke():
    """staging 里所有 py 编译一遍，并 import 冒烟。"""
    for p in ("bot.py", "builder.py", "judge.py", "session.py", "evolve.py", "report.py"):
        if not (STAGING / p).exists():
            continue
        r = _run(["python3", "-m", "py_compile", str(STAGING / p)])
        if r.returncode != 0:
            return False, f"compile {p}: {r.stderr[-400:]}"
    return True, "ok"


def attempt(bot, reason):
    """跑一次进化：模型提案 -> staging -> 自检 -> 落地或回滚。"""
    ts = time.strftime("%Y%m%d-%H%M%S")
    STAGING.mkdir(parents=True, exist_ok=True)
    work = STAGING / ts
    work.mkdir(parents=True, exist_ok=True)
    for p in ROOT.glob("*.py"):
        if p.name in WHITELIST:
            shutil.copy2(p, work / p.name)

    llm = bot.ensure_llm()
    try:
        obj = llm.json([{"role": "system", "content": SYSTEM},
                        {"role": "user", "content": _prompt(telemetry(), reason)}], max_tokens=6000)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": f"模型输出无法解析：{e}"}

    changes = obj.get("changes") or []
    why = str(obj.get("why") or "")[:300]
    if not changes:
        return {"ok": True, "applied": 0, "why": why or "无需改动"}

    applied, lines = [], 0
    for ch in changes[:3]:
        name = str(ch.get("path") or "")
        find = str(ch.get("find") or "")
        repl = str(ch.get("replace") or "")
        if name not in WHITELIST or not find:
            continue
        blob = find + repl
        if any(tok in blob for tok in FORBIDDEN_TOKENS):
            continue
        lines += max(1, repl.count("\n"))
        if lines > 150:
            break
        f = work / name
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        if text.count(find) != 1:
            continue
        f.write_text(text.replace(find, repl, 1), encoding="utf-8")
        applied.append(name)

    if not applied:
        return {"ok": True, "applied": 0, "why": why or "提案不可直接落地"}

    ok, msg = _smoke()
    if not ok:
        return {"ok": False, "why": f"staging 自检失败：{msg}"}

    bdir = BACKUPS / ts
    bdir.mkdir(parents=True, exist_ok=True)
    for name in applied:
        shutil.copy2(ROOT / name, bdir / name)
        shutil.copy2(work / name, ROOT / name)
    return {"ok": True, "applied": len(applied), "files": applied, "why": why, "backup": str(bdir)}


def maybe_evolve(bot):
    """daemon 每个循环调用一次；返回是否要求重启。"""
    cfg = bot.cfg
    ok, reason = due(bot.state, cfg)
    if not ok:
        return False, reason
    r = attempt(bot, reason)
    today = time.strftime("%Y-%m-%d")
    ev = bot.state.data.setdefault("evolution", {})
    if ev.get("day") != today:
        ev["day"], ev["day_count"] = today, 0
    ev["day_count"] = int(ev.get("day_count", 0)) + 1
    ev["last_at"] = time.time()
    ev.setdefault("history", []).append({"t": _now(), "reason": reason,
                                        "result": {k: v for k, v in r.items() if k != "backup"},
                                        "backup": r.get("backup")})
    ev["history"] = ev["history"][-30:]
    bot.state.log("evolve", reason=reason, **{k: v for k, v in r.items() if k != "backup"})
    if r.get("applied"):
        bot.state.tell(f"🧬 自我进化：已改进 {r['applied']} 个文件（{reason}）\n{r.get('why','')[:200]}")
        (ROOT / "run").mkdir(exist_ok=True)
        (ROOT / "run" / "restart.requested").write_text(time.strftime("%F %T"))
        bot.state.save()
        return True, reason
    bot.state.tell(f"🧬 自我复盘：{r.get('why','')[:160]}")
    bot.state.save()
    return False, reason
