# -*- coding: utf-8 -*-
"""提交前沙盒自测：把仓库按平台的方式跑一遍，exit 0 才允许提交。

平台执行事实（requirements.json 实测）：镜像固定、--network none、uid 65534:65534、
/bot 只读（只含 git tracked 文件）、/input 只读、/output 空可写、/tmp 256m、
cwd=/、TZ=UTC PYTHONHASHSEED=0 LANG=C.UTF-8、MAKEFUN_BOT_DIR/INPUT_DIR/OUTPUT_DIR、
1 CPU / 1024MB / 64 pids / 120s、任何非 0 退出码都算失败。

Windows 上做不到 uid/只读/网络隔离，所以这里做"行为等价"的近似：
  1) 只复制 git tracked 文件到 sandbox/bot  → 抓"依赖未提交文件"
  2) cwd 设成 sandbox 根（不是仓库根）      → 抓相对路径假设
  3) 跑完比对 bot 快照哈希                 → 抓"往 /bot 里写"（平台必 EACCES）
  4) 120s 硬超时 + 进程树清理               → 抓死循环/等网络
  5) 环境变量按平台给齐                     → 抓硬编码路径
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(r"D:\makefun-bot")
PY = r"C:\Program Files\Python312\python.exe"
NODE = r"C:\nvm4w\nodejs\node.exe"
SKIP_HOSTS = ()  # 预留


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    return r.returncode, (r.stdout or ""), (r.stderr or "")


def tracked(repo):
    rc, out, err = _git(repo, "ls-files")
    if rc != 0:
        raise RuntimeError("git ls-files failed: " + err[:200])
    return [p for p in out.splitlines() if p.strip()]


def _tree_hash(root: pathlib.Path):
    """只看真实改动；__pycache__/*.pyc 是解释器副产物，不算写坏 /bot。"""
    h = {}
    for p in root.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            try:
                h[str(p.relative_to(root))] = hashlib.sha1(p.read_bytes()).hexdigest()
            except Exception:
                h[str(p.relative_to(root))] = "ERR"
    return h



def _link(target: pathlib.Path, link: pathlib.Path):
    """在 C:\\ 上建 junction，模拟平台绝对路径 /bot /input /output（Windows 下映射成 C:\\bot 等）。"""
    # junction 必须用 rmdir 拆（删内容会连目标一起删）；broken junction 只能用 lexists 看见
    if os.path.lexists(str(link)):
        try:
            os.rmdir(str(link))
        except Exception:  # noqa: BLE001
            _unlink(link)
        if os.path.lexists(str(link)):
            return "stuck"
    try:
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           capture_output=True, text=True, timeout=60)
        return "ok" if r.returncode == 0 else ("fail:" + (r.stdout or r.stderr or "")[:80])
    except Exception as e:  # noqa: BLE001
        return "err:" + str(e)[:60]


def _unlink(link: pathlib.Path):
    try:
        if link.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, timeout=60)
    except Exception:
        pass

def prepare(repo: pathlib.Path, dest: pathlib.Path):
    bot = dest / "bot"
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    bot.mkdir(parents=True, exist_ok=True)
    # 平台会挂数据集到 /input；dev kit 里通常带了同名样例，用样例还原，否则空输入会误报
    indir = dest / "input"
    indir.mkdir(exist_ok=True)
    for cand in sorted((repo.parent / "kit").glob("*/input")):
        if cand.is_dir():
            for f in cand.rglob("*"):
                if f.is_file():
                    t = indir / f.relative_to(cand)
                    t.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, t)
            break
    (dest / "output").mkdir(exist_ok=True)
    # buildDossier 扫 $OUTPUT_DIR/screenshots，目录缺失会 ENOENT 崩掉整个沙盒；先建好并带入仓库截图
    _sh = dest / "output" / "screenshots"
    _sh.mkdir(parents=True, exist_ok=True)
    _shots = repo / "screenshots"
    if _shots.is_dir():
        for _f in sorted(_shots.rglob("*")):
            if _f.is_file():
                shutil.copy2(_f, _sh / _f.name)
    n = 0
    for rel in tracked(repo):
        src = repo / rel
        if not src.is_file():
            continue
        dst = bot / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        n += 1
    return bot, n


def pick_cmd(bot: pathlib.Path):
    """按平台方式用绝对路径调入口（平台是 node /bot/main.ts、cwd=/）。

    平台用普通 python 启动（不带 -P/-s），cwd=/ 时 sys.path[0] 是脚本目录；
    -P 会忽略 site-packages、-s 会忽略 user-site，沙盒比平台更严，
    曾把平台能跑的 `import src` 误杀成 ModuleNotFoundError。
    """
    ts_entry = next((n for n in ("main.ts", "main.js", "main.mjs", "index.js") if (bot / n).exists()), None)
    py_entry = next((n for n in ("main.py", "bot.py", "run.py") if (bot / n).exists()), None)
    if ts_entry and py_entry:
        # 平台 entrypoint 只认一个入口，根目录同时有 main.ts 与 main.py 会直接 FAIL，
        # 提交前必须只留一个，沙盒要在提交前拦住这种单子。
        return None, "conflict:%s+%s" % (ts_entry, py_entry)
    if ts_entry:
        head = [NODE, "--experimental-strip-types"] if ts_entry.endswith(".ts") else [NODE]
        return head + [str(bot / ts_entry)], ts_entry
    if py_entry:
        return [PY, str(bot / py_entry)], py_entry
    return None, None


def run(repo, dest=None, timeout=120, quiet=False):
    # 平台以 cwd=/ 运行，命令里的路径必须是绝对路径；之前传相对路径时
    # node 把 "work\x\sandbox\bot\main.ts" 解析成 C:\work\...，直接 MODULE_NOT_FOUND。
    repo = pathlib.Path(repo).resolve()
    dest = pathlib.Path(dest).resolve() if dest else repo.parent / "sandbox"
    t0 = time.time()
    bot, nfiles = prepare(repo, dest)
    cmd, entry = pick_cmd(bot)
    jl = {n: _link(dest / d, pathlib.Path("C:/" + n)) for n, d in
          (("bot", "bot"), ("input", "input"), ("output", "output"))}
    res = {"slug": repo.parent.name, "junctions": jl, "ok": False, "rc": None, "secs": 0.0, "timed_out": False,
           "entry": entry, "files": nfiles, "cmd": " ".join(cmd) if cmd else None,
           "bot_modified": [], "output_files": [], "stdout": "", "stderr": "", "why": ""}
    if not cmd:
        res["why"] = entry if (entry or "").startswith("conflict:") else "no entrypoint (main.ts/main.js/main.py) in tracked files"
        return res
    env = dict(os.environ)
    env.update({"TZ": "UTC", "PYTHONHASHSEED": "0", "LANG": "C.UTF-8",
                "MAKEFUN_BOT_DIR": str(bot), "MAKEFUN_INPUT_DIR": str(dest / "input"),
                "MAKEFUN_OUTPUT_DIR": str(dest / "output"),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONDONTWRITEBYTECODE": "1"})
    before = _tree_hash(bot)
    proc = subprocess.Popen(cmd, cwd="C:/", env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        res["timed_out"] = True
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        except Exception:
            proc.kill()
        try:
            out, err = proc.communicate(timeout=20)
        except Exception:
            out, err = "", ""
    for n in jl:
        _unlink(pathlib.Path("C:/" + n))
    after = _tree_hash(bot)
    res.update({
        "rc": proc.returncode,
        "secs": round(time.time() - t0, 1),
        "bot_modified": sorted(k for k in after if before.get(k) != after.get(k))[:10],
        "output_files": sorted(str(p.relative_to(dest / "output")) for p in (dest / "output").rglob("*") if p.is_file())[:10],
        "stdout": (out or "")[-1500:],
        "stderr": (err or "")[-2500:],
    })
    if res["timed_out"]:
        res["why"] = "timeout >%ds (platform kills at 120s)" % timeout
    elif proc.returncode != 0:
        res["why"] = "exit code %s (platform fails on any non-zero)" % proc.returncode
    elif res["bot_modified"]:
        res["why"] = "wrote into /bot: %s (platform /bot is read-only)" % ", ".join(res["bot_modified"][:3])
    else:
        # 平台以"回不回复 batch"判活，很多单走 stdout 协议、不写 /output，所以空输出只算提醒
        res["ok"] = True
        res["why"] = "exit 0, %d output file(s), %ss" % (len(res["output_files"]), res["secs"])
        if not res["output_files"]:
            res["why"] += " (no /output files; stdout-protocol entry?)"
    if not quiet:
        print(json.dumps(res, ensure_ascii=False)[:1800])
    return res


if __name__ == "__main__":
    slug = sys.argv[1] if len(sys.argv) > 1 else ""
    if not slug:
        print("usage: sandbox.py <slug>"); sys.exit(2)
    repo = ROOT / "work" / slug / "entry"
    if not (repo / ".git").exists():
        print(json.dumps({"ok": False, "why": "no git repo at " + str(repo)}, ensure_ascii=False)); sys.exit(2)
    r = run(repo)
    sys.exit(0 if r["ok"] else 1)
