"""自愈层：机器人把自己代码里的 bug 也当成任务来做——自己抓 traceback、自己定位、
自己改、自己编译验证、自己重启；改错了会自动回滚。

触发点：
  1. bot.py 的 build_error / worker_error 捕获到异常时直接调 on_crash()
  2. daemon 每 10 分钟跑一次 sweep()：读 logs/crash.log、查"同一检查项反复失败"、汇总成 bug 记录

安全阀：
  - 只改 D:\\makefun-bot 下的 .py，且不碰 selfheal.py 自身
  - 每处改动必须唯一匹配 old、且新文件能 py_compile 通过，否则不落盘
  - 改前备份到 evolve/backups/selfheal-<ts>-<name>
  - 每天最多自动改 3 处；同一签名连改 3 次仍复现就停手，转人工
  - 同一文件 30 分钟内又崩出不同签名 → 自动回滚上一次自修
"""
import json
import pathlib
import py_compile
import re
import shutil
import time

ROOT = pathlib.Path(__file__).resolve().parent
LOGS = ROOT / "logs"
BACKUPS = ROOT / "evolve" / "backups"
LEDGER = ROOT / "docs" / "bug-ledger.md"
FLAG = ROOT / "state" / "restart.flag"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _today():
    return time.strftime("%Y-%m-%d")


FIX_SYS = """你是 make.fun 接单机器人的"自愈层"，现在要修**机器人自己的 Python 代码**。
给你：异常类型、报错信息、出错文件、出错行号与函数名、traceback 原文、以及该文件的源码。

只输出 JSON：
{"why":"一句话根因（是缺 import / 变量名写错 / 空值未判 / 键不存在 / 类型不对……）",
 "old":"源码里一段唯一的旧代码（必须逐字符与源码一致，含缩进）",
 "new":"替换后的代码（保持缩进与风格，只做最小修复）",
 "risk":"这次改动可能的副作用，没有就写无"}

纪律：
- 只做能修掉这个异常的最小改动，不许重构、不许改业务逻辑、不许加依赖；
- old 必须在源码中只出现一次，长度控制在 30 行以内；
- 不许吞异常（不要用 try/except: pass 糊过去），要修根因；
- 如果根因无法从给的源码判断，old/new 都留空字符串，并在 why 里写"信息不足"。"""


def parse_tb(text):
    """从 traceback 里挑出属于机器人目录的最后一帧。"""
    if not text:
        return {}
    frames = re.findall(r'File "([^"]+)", line (\d+), in ([^\r\n]+)', text)
    root = str(ROOT).lower().replace("\\", "/")
    pick = None
    for path, line, func in frames:
        p = path.lower().replace("\\", "/")
        if p.startswith(root) and not p.endswith("selfheal.py"):
            pick = (path, int(line), func.strip())
    if not pick:
        return {}
    m = None
    for m in re.finditer(r"^([A-Za-z_.]*(?:Error|Exception|Exit|Interrupt)):\s*(.*)$", text, re.M):
        pass
    return {"file": pick[0], "line": pick[1], "func": pick[2],
            "type": m.group(1) if m else "Error",
            "msg": (m.group(2) if m else text.strip().splitlines()[-1] if text.strip() else "")[:300]}


def _sig(info):
    name = pathlib.Path(info.get("file") or "").name
    return "%s|%s|%s|%s" % (name, info.get("func"), info.get("type"), (info.get("msg") or "")[:80])


def _fn_slice(src, func, line):
    """优先只把出事的函数发给模型，省 context 也更准。"""
    lines = src.splitlines(keepends=True)
    if not func or func == "<module>":
        lo, hi = max(0, line - 30), min(len(lines), line + 30)
        return "".join(lines[lo:hi]), lo + 1
    pat = re.compile(r"^(\s*)(?:async\s+)?def\s+%s\s*\(" % re.escape(func))
    start = None
    for i, ln in enumerate(lines):
        if pat.match(ln):
            start = i
            break
    if start is None or abs(start + 1 - line) > 400:
        lo, hi = max(0, line - 30), min(len(lines), line + 30)
        return "".join(lines[lo:hi]), lo + 1
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = len(lines)
    for j in range(start + 1, len(lines)):
        s = lines[j]
        if not s.strip():
            continue
        ind = len(s) - len(s.lstrip())
        if ind <= indent:
            end = j
            break
    return "".join(lines[start:end]), start + 1


def _backup(path):
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dst = BACKUPS / ("selfheal-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), pathlib.Path(path).name))
    shutil.copy2(path, dst)
    return dst


def _compiles(text):
    d = ROOT / "state"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    tmp = d / ("_selfheal_%d.py" % int(time.time() * 1000))
    try:
        tmp.write_text(text, encoding="utf-8")
        py_compile.compile(str(tmp), doraise=True)
        return True
    except Exception:
        return False
    finally:
        try:
            tmp.unlink()
        except Exception:
            pass


def _ledger(title, body):
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with open(LEDGER, "a", encoding="utf-8", errors="replace") as f:
            f.write("\n\n## %s · %s\n\n%s\n" % (_now(), title, body.strip()))
    except Exception:
        pass


def on_crash(bot, tb_text, where=""):
    """抓到一个自身异常：定位 → 让模型改 → 编译验证 → 落盘 → 标重启。"""
    info = parse_tb(tb_text)
    st = bot.state.data.setdefault("selfheal", {"seen": {}, "patches": []})
    if not info:
        try:
            bot.state.log("selfheal_noinfo", where=where, tb=(tb_text or "")[-300:])
        except Exception:
            pass
        return False
    sig = _sig(info)
    rec = st.setdefault("seen", {}).setdefault(sig, {"n": 0})
    rec["n"] = int(rec.get("n") or 0) + 1
    rec["last"] = _now()
    rec["where"] = where
    try:
        bot.state.log("selfheal_seen", sig=sig, n=rec["n"], where=where,
                      file=info["file"], line=info["line"])
    except Exception:
        pass
    if rec["n"] > 3:
        rec["state"] = "needs_human"
        try:
            bot.state.tell("🩺 同一个自身 bug 连修 %d 次仍复现，已停手等人看：%s" % (rec["n"], sig[:90]))
            bot.state.save()
        except Exception:
            pass
        return False

    # 回滚闸：同一文件刚自修过又崩（签名不同），先把上次那份改回去
    try:
        for p in reversed(st.get("patches") or []):
            if p.get("file") == info["file"] and not p.get("reverted") and \
                    (time.time() - float(p.get("ts") or 0)) < 1800 and p.get("sig") != sig:
                bak = pathlib.Path(p.get("backup") or "")
                if bak.exists():
                    shutil.copy2(bak, info["file"])
                    p["reverted"] = True
                    bot.state.log("selfheal_rollback", file=info["file"], backup=str(bak))
                    bot.state.tell("↩️ 上次自修让 %s 又崩了，已回滚。" % pathlib.Path(info["file"]).name)
                    bot.state.save()
                    break
    except Exception:
        pass

    cap = int((((bot.cfg or {}).get("policy") or {}).get("selfheal_max_per_day", 3)))
    if st.get("day") != _today():
        st["day"] = _today()
        st["today"] = 0
    if int(st.get("today") or 0) >= cap:
        try:
            bot.state.log("selfheal_capped", sig=sig, cap=cap)
        except Exception:
            pass
        return False

    src = ""
    try:
        src = pathlib.Path(info["file"]).read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("selfheal_read_fail", file=info["file"], err=str(e)[:200])
        except Exception:
            pass
        return False
    chunk, start_line = _fn_slice(src, info.get("func"), info["line"])
    payload = {"error_type": info["type"], "error_msg": info["msg"],
               "file": pathlib.Path(info["file"]).name, "line": info["line"],
               "func": info["func"], "traceback": (tb_text or "")[-3000:],
               "code": chunk, "code_starts_at_line": start_line}
    try:
        bot.ensure_llm("selfheal")
        obj = bot.llm.json([{"role": "system", "content": FIX_SYS},
                            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                           max_tokens=1600, tag="selfheal")
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("selfheal_llm_fail", sig=sig, err=str(e)[:200])
        except Exception:
            pass
        return False
    if not isinstance(obj, dict):
        return False
    old = str(obj.get("old") or "")
    new = str(obj.get("new") or "")
    why = str(obj.get("why") or "")[:400]
    if not old or not new or old == new:
        _ledger("自愈-信息不足 " + sig, "根因猜测：%s\n\n模型认为信息不足，未改动。" % why)
        try:
            bot.state.log("selfheal_nofix", sig=sig, why=why)
        except Exception:
            pass
        return False
    cnt = src.count(old)
    if cnt != 1:
        try:
            bot.state.log("selfheal_nomatch", sig=sig, count=cnt)
        except Exception:
            pass
        return False
    patched = src.replace(old, new, 1)
    if len(patched) > len(src) + 12000:
        return False
    if not _compiles(patched):
        rec["fails"] = int(rec.get("fails") or 0) + 1
        if rec["fails"] >= 2:
            rec["state"] = "needs_human"
        try:
            bot.state.log("selfheal_compile_fail", sig=sig, why=why, fails=rec["fails"])
        except Exception:
            pass
        return False
    try:
        bak = _backup(info["file"])
        pathlib.Path(info["file"]).write_text(patched, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("selfheal_write_fail", sig=sig, err=str(e)[:200])
        except Exception:
            pass
        return False
    st.setdefault("patches", []).append({"ts": time.time(), "sig": sig, "file": info["file"],
                                         "backup": str(bak), "why": why,
                                         "risk": str(obj.get("risk") or "")[:200]})
    st["patches"] = st["patches"][-30:]
    st["today"] = int(st.get("today") or 0) + 1
    rec["state"] = "patched"
    _ledger("自愈 " + sig,
            "- 文件：%s:%s（%s）\n- 根因：%s\n- 改动：\n```diff\n- %s\n+ %s\n```\n- 备份：%s\n- 风险：%s"
            % (pathlib.Path(info["file"]).name, info["line"], info["func"], why,
               old[:800], new[:800], bak, obj.get("risk") or "无"))
    try:
        bot.state.log("selfheal_patch", sig=sig, file=info["file"], backup=str(bak), why=why)
        bot.state.tell("🩺 自己修了一个自己的 bug：%s\n根因：%s\n改完已编译通过，准备重启生效。"
                       % (pathlib.Path(info["file"]).name, why[:160]))
        bot.state.save()
    except Exception:
        pass
    try:
        FLAG.parent.mkdir(parents=True, exist_ok=True)
        FLAG.write_text(json.dumps({"at": _now(), "sig": sig, "why": why}, ensure_ascii=False),
                        encoding="utf-8")
    except Exception:
        pass
    return True


def sweep(bot):
    """定期体检：读 crash.log、找同因反复失败、把新发现的自身 bug 送去自修。"""
    applied = 0
    # 1) crash.log 里的新崩溃
    try:
        p = LOGS / "crash.log"
        if p.exists() and p.stat().st_size:
            raw = p.read_text(encoding="utf-8", errors="replace")[-40000:]
            blocks = [b for b in raw.split("====") if "Traceback" in b][-4:]
            for b in blocks:
                info = parse_tb(b)
                if not info:
                    continue
                sig = _sig(info)
                rec = ((bot.state.data.get("selfheal") or {}).get("seen") or {}).get(sig) or {}
                if rec.get("state") == "patched":
                    continue
                if on_crash(bot, b, "crashlog"):
                    applied += 1
                    break
    except Exception as e:  # noqa: BLE001
        try:
            bot.state.log("selfheal_sweep_err", err=str(e)[:200])
        except Exception:
            pass

    # 2) 同一检查项在同一单上反复失败 → 记成"流程 bug"，并压一条纠偏提示
    try:
        st = bot.state.data.setdefault("selfheal", {"seen": {}, "patches": []})
        flagged = st.setdefault("stuck", {})
        for slug, t in (bot.state.data.get("tasks") or {}).items():
            if (t or {}).get("status") == "abandoned" or (t or {}).get("attempts", 0) >= 5:
                st.setdefault("dead_silenced", set()).add(slug)
                continue
            hist = (t or {}).get("history") or []
            checks = [h.get("check") for h in hist
                      if h.get("check") and str(h.get("check")).lower() not in ("n/a", "none", "unknown", "null")]
            if not checks:
                continue
            last = checks[-1]
            run = 0
            for c in reversed(checks):
                if c == last:
                    run += 1
                else:
                    break
            if run >= 3 and flagged.get(slug) != "%s:%d" % (last, run):
                flagged[slug] = "%s:%d" % (last, run)
                _ledger("同因反复失败 " + slug,
                        "- 检查项：%s 连续失败 %d 次\n- 结论：不是运气问题，是实现路线错了；"
                        "下一轮必须换路线（重写入口/换算法/删预计算表），禁止继续微调。\n" % (last, run))
                try:
                    bot.state.log("selfheal_repeat_fail", slug=slug, check=last, n=run)
                    t["hint"] = ("【路线纠偏】检查项 %s 已连续失败 %d 次，继续微调无效："
                                 "本轮必须换实现路线（重写入口文件、换算法、删掉预计算表）。"
                                 % (last, run))
                except Exception:
                    pass
                # thinking_revised/thinking_reproduces 类失败：平台要求入口文件内容
                # 来自 ≥2 条写/改消息。提交后失败时构建循环已结束，_final_rev 不会
                # 再跑——这里直接补一次真实修订（幂等），否则同一失败无限重复。
                if last not in ("n/a", "none", "unknown", "null"):
                    try:
                        import builder as _b
                        _w = getattr(_b, "Builder", None)
                        if _w is not None:
                            _inst = bot._builder_for(slug) if hasattr(bot, "_builder_for") else None
                            if _inst is None:
                                try:
                                    _inst = _w(bot, slug)
                                except Exception:
                                    _inst = None
                            if _inst is not None and not getattr(_inst, "_rev_done", False):
                                _inst._final_rev()
                                bot.state.log("selfheal_final_rev", slug=slug, check=last)
                    except Exception as _e:
                        try:
                            bot.state.log("selfheal_final_rev_fail", slug=slug, err=str(_e)[:200])
                        except Exception:
                            pass
        bot.state.save()
    except Exception:
        pass
    return applied


def restart_if_flagged(bot):
    """有自修落地且当前没有 worker 在跑 → 主动退出，让 watchdog 拉起新代码。"""
    try:
        if not FLAG.exists():
            return False
        running = []
        try:
            wp = ROOT / "state" / "runtime" / "workers.json"
            if wp.exists():
                running = (json.loads(wp.read_text(encoding="utf-8")) or {}).get("running") or []
        except Exception:
            running = []
        if running:
            try:
                bot.state.log("selfheal_restart_wait", running=len(running))
            except Exception:
                pass
            return False
        info = {}
        try:
            info = json.loads(FLAG.read_text(encoding="utf-8"))
        except Exception:
            pass
        try:
            FLAG.unlink()
        except Exception:
            pass
        try:
            bot.state.log("selfheal_restart", sig=info.get("sig"), why=info.get("why"))
            bot.state.tell("♻️ 自修已落地，重启加载新代码。")
            bot.state.save()
        except Exception:
            pass
        try:
            raise SystemExit(0)
        except SystemExit:
            import os
            os._exit(0)
    except Exception:
        return False
    return True
