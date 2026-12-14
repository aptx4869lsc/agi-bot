"""Persistent state, budget counters, user inbox."""
import json
import os
import pathlib
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent
STATE = pathlib.Path(os.environ.get("MF_STATE_PATH") or (ROOT / "state" / "state.json"))
INBOX = pathlib.Path(os.environ.get("MF_INBOX_PATH") or (ROOT / "state" / "inbox.md"))
JOURNAL = ROOT / "logs" / "journal.jsonl"
_lock = threading.Lock()

try:
    import msvcrt as _msvcrt
except Exception:  # noqa: BLE001
    _msvcrt = None


class _FileLock:
    """跨进程互斥：daemon 与多个 worker 同时写 state.json 时不许互相覆盖。"""

    def __init__(self):
        self.path = STATE.with_suffix(".lock")
        self.f = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+b")
        for _ in range(600):
            try:
                if _msvcrt:
                    self.f.seek(0)
                    _msvcrt.locking(self.f.fileno(), _msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                time.sleep(0.02)
        return self

    def __exit__(self, *a):
        try:
            if _msvcrt:
                self.f.seek(0)
                _msvcrt.locking(self.f.fileno(), _msvcrt.LK_UNLCK, 1)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.f.close()
        except Exception:  # noqa: BLE001
            pass
        return False


_TERMINAL = ("submitted", "finished")


DEFAULT = {
    "created": None,
    "account": {},
    "day": "",
    "tokens_today": 0,
    "submissions_today": 0,
    "tasks": {},          # slug -> {status, score, decided_at, ...}
    "results": {},        # slug -> {rank, paid, prize}
    "cursor": {},
}


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def today():
    return time.strftime("%Y-%m-%d")


class State:
    def __init__(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        self.data = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else dict(DEFAULT)
        for k, v in DEFAULT.items():
            self.data.setdefault(k, v)
        if self.data["day"] != today():
            self.data["day"] = today()
            self.data["tokens_today"] = 0
            self.data["submissions_today"] = 0

    def _apply_control(self):
        """外部改状态的正规口子：写 state/control.json，由持锁进程在下次 save 时合并进来。
        直接改 state.json 会被内存副本覆盖回去——被覆盖过两次的教训。"""
        ctl = STATE.parent / "control.json"
        if not ctl.exists():
            return
        try:
            payload = json.loads(ctl.read_text(encoding="utf-8"))
        except Exception:
            try:
                ctl.unlink()
            except Exception:
                pass
            return
        for slug, patch in (payload.get("tasks") or {}).items():
            if not isinstance(patch, dict):
                continue
            t = self.data.setdefault("tasks", {}).setdefault(slug, {})
            t.update(patch)
            self.log("control_applied", slug=slug, keys=sorted(patch.keys()))
        for slug in (payload.get("hold") or []):
            try:
                hs = self.data.setdefault("holds", [])
                if slug not in hs:
                    hs.append(slug)
                self.log("control_hold", slug=slug)
            except Exception:
                pass
        for slug in (payload.get("unhold") or []):
            try:
                self.data.setdefault("holds", []).remove(slug)
                self.log("control_unhold", slug=slug)
            except Exception:
                pass
        for k in ("gh_retry_ts",):
            if k in payload:
                self.data[k] = payload[k]
        try:
            ctl.unlink()
        except Exception:
            pass

    def save(self):
        """带跨进程锁的合并写。

        关键约束：必须保留 self.data 里已有 dict 的对象身份——调用方经常先
        `t = state.task(slug)` 再 `t.update(...)`，如果这里把 tasks 换成从磁盘
        新解析出来的 dict，调用方手里的 t 就成了孤儿，后续所有状态更新全丢。
        所以策略是：磁盘只读进来做"合并源"，真正写的永远是 self.data。
        """
        with _FileLock():
            self._apply_control()
            try:
                disk = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
            except Exception:  # noqa: BLE001
                disk = {}
            dt = self.data.setdefault("tasks", {})
            for slug, cur in (disk.get("tasks") or {}).items():
                mine = dt.get(slug)
                if not isinstance(mine, dict):
                    dt[slug] = cur
                    continue
                if not isinstance(cur, dict):
                    continue
                # 别的进程已经提交/结单：就地补上终态，绝不回退成排队
                _re = mine.get("reentry_at") or ""
                _keep = bool(_re) and _re >= str(cur.get("submitted_at") or cur.get("submit_at") or "")
                if cur.get("status") in _TERMINAL and mine.get("status") not in _TERMINAL and not _keep:
                    mine["status"] = cur.get("status")
                    for _k in ("submitted_at", "submit_out", "score", "rank", "paid"):
                        if cur.get(_k) is not None and mine.get(_k) is None:
                            mine[_k] = cur.get(_k)
                # 磁盘上更新的字段（比如平台回执）补进来，但不覆盖本进程改过的状态
                for _k, _v in cur.items():
                    if _k not in mine:
                        mine[_k] = _v
            for k in ("tokens_today", "submissions_today"):
                self.data[k] = max(int(self.data.get(k) or 0), int(disk.get(k) or 0))
            for slug, rec in (disk.get("results") or {}).items():
                self.data.setdefault("results", {})[slug] = rec
            tmp = STATE.with_suffix(".tmp")
            payload = json.dumps(self.data, ensure_ascii=False, indent=1, default=str)
            # Windows 上另一个进程正握着 state.json 时 os.replace 会 WinError 5；
            # 直接重试几次 + 退化直写，别让一次文件锁把整个 daemon 循环打断。
            _last = None
            for _i in range(6):
                try:
                    tmp.write_text(payload, encoding="utf-8")
                    tmp.replace(STATE)
                    _last = None
                    break
                except Exception as _e:  # noqa: BLE001
                    _last = _e
                    time.sleep(0.15 + 0.1 * _i)
            if _last is not None:
                try:
                    STATE.write_text(payload, encoding="utf-8")
                except Exception:
                    raise _last

    def task(self, slug):
        return self.data["tasks"].setdefault(slug, {"status": "new", "created": now()})

    def log(self, event, **kw):
        rec = {"t": now(), "event": event, **kw}
        JOURNAL.parent.mkdir(exist_ok=True)
        with _lock, open(JOURNAL, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        # 单任务时间线：给自进化/复盘用，agent 每次都要能从一条日志还原一单的全部经过
        _slug = kw.get("slug")
        if _slug:
            try:
                import vlog
                vlog.task(_slug, rec)
            except Exception:
                pass

    def tell(self, text):
        """A message for the human owner, also written to state/inbox.md."""
        INBOX.parent.mkdir(exist_ok=True)
        with open(INBOX, "a", encoding="utf-8") as f:
            f.write(f"\n## {now()}\n{text}\n")
        self.log("tell", text=text)

    def add_tokens(self, n):
        self.data["tokens_today"] += int(n or 0)
