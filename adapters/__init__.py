"""适配器注册表：内置站点 + tasks/ 下的清单式任务，统一按名字加载。"""

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def load(name, profile, mode="observe"):
    if name == "makefun":
        from adapters.makefun_adapter import MakeFunAdapter
        return MakeFunAdapter(profile, mode)
    task_dir = ROOT / "tasks" / name
    if (task_dir / "task.json").exists():
        from adapters.manifest_adapter import ManifestAdapter
        return ManifestAdapter(profile, mode, task_dir=task_dir)
    raise ValueError("未知适配器：%s（可选：makefun / tasks/<name>/task.json）" % name)
