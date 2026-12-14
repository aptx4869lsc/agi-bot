"""清单式通用适配器：换站点/换任务类型不用改代码，只写 tasks/<name>/task.json。

task.json 契约（全部命令用 shell，输出必须是 JSON）：
{
  "name": "any-site",
  "offers_cmd":  "<命令> -> [offer...] 或 {offers:[...]}",
  "feedback_cmd":"<命令> -> {entries:[...], budget:{...}}"   (可选)
  "build_cmd":   "<命令> {id} -> 任意 JSON"                   (写动作)
  "submit_cmd":  "<命令> {id} {workdir}"                      (可选)
  "workdir":     "相对任务目录的工作区"                        (可选)
}
offer 字段同 core/contract.py：id/title/pot_usd/places/entries/hours_left/fee_usd/kind
"""

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

from adapters.base import Adapter  # noqa: E402


def _run(cmd, cwd=None, timeout=180):
    cmd = str(cmd).replace("{py}", '"%s"' % sys.executable)  # 带引号：解释器路径里常有空格  # 跨机/跨平台：解释器路径不定死
    r = subprocess.run(cmd, shell=True, cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "")[-200:])
    return json.loads(r.stdout)


class ManifestAdapter(Adapter):
    def __init__(self, profile, mode="observe", task_dir=None):
        super().__init__(profile, mode)
        self.dir = pathlib.Path(task_dir)
        self.spec = json.loads((self.dir / "task.json").read_text(encoding="utf-8"))
        self.name = self.spec.get("name") or self.dir.name

    def observe(self):
        offers = _run(self.spec["offers_cmd"], cwd=self.dir)
        entries, budget = [], {}
        if self.spec.get("feedback_cmd"):
            try:
                fb = _run(self.spec["feedback_cmd"], cwd=self.dir)
                entries = fb.get("entries") or []
                budget = fb.get("budget") or {}
            except Exception as e:  # noqa: BLE001
                budget = {"error": str(e)[:100]}
        if isinstance(offers, dict):
            offers = offers.get("offers") or []
        return {"site": self.name, "offers": offers, "entries": entries,
                "budget": budget, "holds": [], "incidents": []}

    def execute(self, action, mode="observe"):
        k = action.get("kind")
        if mode == "observe":
            return {"ok": True, "skipped": "observe_mode", "kind": k}
        if k in ("observe", "idle"):
            return {"ok": True, "skipped": k}
        if k == "build_submit":
            if mode != "control":
                return {"ok": True, "skipped": "assist_mode_build_off"}
            if not self.spec.get("build_cmd"):
                return {"ok": False, "err": "no_build_cmd"}
            wid = action.get("id") or ""
            _run(self.spec["build_cmd"].format(id=wid, workdir=self.spec.get("workdir", "")), cwd=self.dir)
            if self.spec.get("submit_cmd"):
                _run(self.spec["submit_cmd"].format(id=wid, workdir=self.spec.get("workdir", "")), cwd=self.dir)
            return {"ok": True, "kind": k, "id": wid}
        if k == "sweep":
            if not self.spec.get("feedback_cmd"):
                return {"ok": True, "skipped": "no_feedback_cmd"}
            return {"ok": True, "data": _run(self.spec["feedback_cmd"], cwd=self.dir)}
        return {"ok": False, "err": "unsupported_action:%s" % k}
