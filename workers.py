# -*- coding: utf-8 -*-
"""并行构建 worker：每个单子在独立子进程里跑，daemon 是唯一的状态写者。

为什么这样切：
- 构建本身是在等 LLM 网络往返，本地只是间歇性跑 node 检查，所以"多开几单"主要吃内存不吃 CPU；
- 子进程各拿一份 state.json 快照（MF_STATE_PATH），跑完写 work/<slug>/result.json，
  daemon 再合并回主状态，避免多进程抢写同一个 state.json；
- 并发数不是硬编码：decide() 把内存余量/排队/预算/最近成功率喂给 TeleAI，
  由模型给出要开几个，外层只做物理安全钳制（内存不够就压回 0-1）。
"""
import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
RUNTIME = ROOT / "state" / "runtime"
PROC = ROOT / "state" / "proc"
REG_FILE = RUNTIME / "workers.json"
DEC_FILE = RUNTIME / "decision.json"
JOURNAL = ROOT / "logs" / "journal.jsonl"


def _pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _free_mb():
    try:
        import ctypes

        class _MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPhys / 1048576.0
    except Exception:
        return 4096.0


def load_reg():
    try:
        return json.loads(REG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_reg(reg):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    tmp = REG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(REG_FILE)


def running():
    """还活着的 worker 列表。"""
    reg = load_reg()
    out = []
    for slug, ent in reg.items():
        if _pid_alive((ent or {}).get("pid")):
            out.append({"slug": slug, **ent})
    return out


def history(limit=600):
    """最近构建的成功率与平均耗时，作为"该开几个"的依据之一。"""
    try:
        lines = JOURNAL.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except Exception:
        return 0.0, 0.0
    starts, done = {}, []
    for ln in lines:
        try:
            e = json.loads(ln)
        except Exception:
            continue
        ev, slug = e.get("event"), e.get("slug")
        if ev == "build_start" and slug:
            starts[slug] = time.mktime(time.strptime(e["t"][:19], "%Y-%m-%dT%H:%M:%S"))
        elif ev == "build_done" and slug:
            t0 = starts.pop(slug, None)
            done.append((bool(e.get("ok")), (time.mktime(time.strptime(e["t"][:19], "%Y-%m-%dT%H:%M:%S")) - t0) / 60 if t0 else None))
    done = done[-20:]
    if not done:
        return 0.0, 0.0
    ok_rate = sum(1 for ok, _ in done if ok) / len(done)
    mins = [d for _, d in done if d]
    return round(ok_rate, 2), round(sum(mins) / len(mins), 1) if mins else 0.0


def context(bot):
    st = bot.state.data
    pol = bot.cfg["policy"]
    tasks = st.get("tasks") or {}

    def cnt(*ss):
        return sum(1 for t in tasks.values() if (t or {}).get("status") in ss)

    ok_rate, avg_min = history()
    return {
        "free_mb": int(_free_mb()),
        "running": len(running()),
        "queue": cnt("accepted"),
        "repair_queue": sum(1 for t in tasks.values()
                            if (t or {}).get("status") in ("needs_repair", "bundle_failed", "rejected_run", "submit_failed")
                            and int((t or {}).get("attempts") or 0) < int(pol.get("max_repairs", 5))),
        "subs_left": max(0, int(pol["max_submissions_per_day"]) - int(st.get("submissions_today") or 0)),
        "tokens_left": max(0, int(pol["max_tokens_per_day"]) - int(st.get("tokens_today") or 0)),
        "avg_build_min": avg_min,
        "last20_ok_rate": ok_rate,
        "hour": int(time.strftime("%H")),
    }


DISPATCH_SYS = """你是 make.fun 接单机器人的调度器。你要决定"现在同时开几个构建进程"。

机器事实（实测）：4 核 / 4GB 内存，Windows；每个构建进程常驻约 100-150MB，
跑 kit 检查时 node 瞬时再吃 250MB 左右；构建时间大头是在等模型网络返回，CPU 不是瓶颈，
内存才是硬约束——必须给 sshd 和系统留至少 400MB，否则远程运维会连不上。
平台配额：每天 50 次提交。串行一单最长 90 分钟，太保守会吃不满配额；开太多会互相抢内存。

判断依据：可用内存、正在跑的数量、排队待做的单子、今日剩余提交数与 token、
最近 20 次构建的平均耗时和成功率、当前小时。成功率低说明构建本身在失败，多开只是多烧 token；
排队为 0 就没必要开；临近跨天可以放开一点。

注意：repair_queue（待修复的单）和 queue（新单）一样都是真活，都要靠构建进程去做；
只有 queue 和 repair_queue 都为 0 时才应该给 0，否则给 0 等于让机器人空转、白等一轮。
给 0 的唯一合法理由：没单、预算/提交额度用尽、内存不足、或刚把所有单判为不可做。

只输出 JSON：{"workers": 0到3的整数, "why": "不超过80字的中文理由"}"""


def _clamp(bot, w, c, hard):
    try:
        w = int(w)
    except Exception:
        w = 0
    w = max(0, min(hard, w))
    if c["subs_left"] <= 0 or c["tokens_left"] < 200000:
        return 0
    free = c["free_mb"]
    if free >= 1250:
        cap = hard
    elif free >= 850:
        cap = min(2, hard)
    elif free >= 500:
        cap = 1
    else:
        cap = 0
    w = min(w, cap)
    # 不需要比"排队 + 待修 + 在跑"更多的进程（只看 accepted 会把补打单卡死）
    w = min(w, c["queue"] + c.get("repair_queue", 0) + c["running"])
    return max(0, w)


def _rule(c, hard):
    free = c["free_mb"]
    if free >= 1250:
        w = min(3, hard)
    elif free >= 850:
        w = min(2, hard)
    elif free >= 500:
        w = 1
    else:
        w = 0
    if c["last20_ok_rate"] and c["last20_ok_rate"] < 0.34 and c["repair_queue"] >= 3:
        w = min(w, 1)
    return w


def decide(bot, force=False):
    cfg = bot.cfg
    pol = cfg.get("policy") or {}
    hard = int(pol.get("max_workers_hard", 3))
    c = context(bot)
    try:
        cached = json.loads(DEC_FILE.read_text(encoding="utf-8"))
    except Exception:
        cached = {}
    ttl = float((cfg.get("daemon") or {}).get("worker_decide_seconds", 240))
    age = time.time() - float(cached.get("ts") or 0)
    need = force or not cached or age > ttl
    if not need and int(cached.get("workers") or 0) == 0 and (c["queue"] or c["repair_queue"]):
        need = True
    if not need:
        return _clamp(bot, int(cached.get("workers") or 0), c, hard)

    raw, why = _rule(c, hard), "rule"
    try:
        llm = bot.ensure_llm("dispatch")
        msg = [{"role": "system", "content": DISPATCH_SYS},
               {"role": "user", "content": "当前情况：\n" + json.dumps(c, ensure_ascii=False)}]
        v = llm.json(msg, max_tokens=400)
        if isinstance(v, dict) and v.get("workers") is not None:
            raw = int(v.get("workers"))
            why = str(v.get("why") or "")[:200]
    except Exception as e:  # noqa: BLE001
        why = "LLM 不可用，走规则：" + str(e)[:120]

    w = _clamp(bot, raw, c, hard)
    # 硬保护：有单在等却决定 0 个进程 = 整条流水线停摆，压回 1（模型仍可决定 1-3）
    pending = int(c["queue"]) + int(c.get("repair_queue") or 0)
    if w == 0 and pending > 0 and int(raw) == 0:
        if c["free_mb"] >= 600 and c["subs_left"] > 0 and c["tokens_left"] >= 200000:
            w = 1
            why = (why + " | guard: 有 %d 单在等，强制开 1 个避免空转" % pending)[:200]
            try:
                bot.state.log("dispatch_guard", pending=pending, raw=raw)
            except Exception:
                pass
    try:
        DEC_FILE.parent.mkdir(parents=True, exist_ok=True)
        DEC_FILE.write_text(json.dumps({"ts": time.time(), "workers": w, "raw": raw,
                                        "why": why, "ctx": c}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    except Exception:
        pass
    try:
        bot.state.log("workers_decide", workers=w, raw=raw, why=why[:180],
                      free_mb=c["free_mb"], running=c["running"],
                      queue=c["queue"], repair=c["repair_queue"])
    except Exception:
        pass
    return w


def spawn(bot, slug):
    d = PROC / slug
    d.mkdir(parents=True, exist_ok=True)
    src = ROOT / "state" / "state.json"
    if src.exists():
        (d / "state.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    env = dict(os.environ)
    env.update({"MF_STATE_PATH": str(d / "state.json"),
                "MF_INBOX_PATH": str(d / "inbox.md"),
                "PYTHONIOENCODING": "utf-8"})
    logf = open(d / "worker.log", "a", encoding="utf-8", errors="replace")
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0
    p = subprocess.Popen([sys.executable, "-u", "bot.py", "worker", "--slug", slug], cwd=str(ROOT), env=env,
                         stdout=logf, stderr=subprocess.STDOUT, close_fds=True, creationflags=flags)
    reg = load_reg()
    reg[slug] = {"pid": p.pid, "started": time.time(),
                 "started_iso": time.strftime("%Y-%m-%dT%H:%M:%S")}
    save_reg(reg)
    try:
        bot.state.log("worker_spawn", slug=slug, pid=p.pid)
    except Exception:
        pass
    return p.pid


def collect(bot):
    """把跑完的 worker 结果合并回主状态；顺手清理死掉的 worker。"""
    reg = load_reg()
    if not reg:
        return 0
    applied = 0
    for slug, ent in list(reg.items()):
        d = PROC / slug
        res_p = ROOT / "work" / slug / "result.json"
        alive = _pid_alive((ent or {}).get("pid"))
        if res_p.exists():
            res = None
            try:
                res = json.loads(res_p.read_text(encoding="utf-8"))
            except Exception:
                res = None
            if res:
                t = bot.state.task(slug)
                for k, v in (res.get("task") or {}).items():
                    t[k] = v
                bot.state.data["tokens_today"] = int(bot.state.data.get("tokens_today") or 0) + int(res.get("tokens_delta") or 0)
                bot.state.data["submissions_today"] = int(bot.state.data.get("submissions_today") or 0) + int(res.get("subs_delta") or 0)
                applied += 1
                try:
                    bot.state.log("worker_done", slug=slug, status=t.get("status"),
                                  secs=res.get("secs"), tokens=res.get("tokens_delta"))
                except Exception:
                    pass
            inbox = d / "inbox.md"
            if inbox.exists():
                try:
                    txt = inbox.read_text(encoding="utf-8", errors="replace").strip()
                    if txt:
                        bot.state.tell("📬 并行 worker（%s）汇报：\n%s" % (slug[:36], txt[-1200:]))
                except Exception:
                    pass
            for p in (res_p, d / "inbox.md"):
                try:
                    p.unlink()
                except Exception:
                    pass
            reg.pop(slug, None)
        elif not alive:
            # worker 静默死掉最常见的原因就是 import 层语法错（改代码改坏了），
            # 它自己不可能报出来。把 worker.log 的尾巴读出来，让死亡原因进日志和通知。
            _tail = ""
            try:
                _wl = d / "worker.log"
                if _wl.exists():
                    _tail = _wl.read_text(encoding="utf-8", errors="replace")[-1200:]
            except Exception:
                _tail = ""
            t = bot.state.task(slug)
            if (t.get("status") or "") in ("accepted", "building"):
                t["status"] = "needs_repair"
                t["last"] = ("worker 进程异常退出：\n" + _tail[-800:]) if _tail else "worker 进程异常退出（无结果文件）"
            try:
                bot.state.log("worker_died", slug=slug, pid=(ent or {}).get("pid"), tail=_tail[-600:])
            except Exception:
                pass
            if _tail:
                try:
                    bot.state.tell("💀 worker 异常退出（%s）：\n%s" % (slug[:36], _tail[-500:]))
                except Exception:
                    pass
            reg.pop(slug, None)
        try:
            lk = ROOT / "run" / ("%s.lock" % slug)
            if lk.exists() and not _pid_alive((ent or {}).get("pid")):
                lk.unlink()
        except Exception:
            pass
    save_reg(reg)
    if applied:
        bot.state.save()
    return applied
