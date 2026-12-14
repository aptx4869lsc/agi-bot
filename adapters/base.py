"""站点适配器基类：热插拔的唯一接口。

新站点/新任务类型 = 写一个 Adapter 子类（或在 tasks/<name>/task.json 里写命令），
核心循环、大脑、规则、记忆全都不用动。
"""


class Adapter:
    name = "base"

    def __init__(self, profile, mode="observe"):
        self.profile = profile or {}
        self.mode = mode
        self.cfg = {}

    # 感知：返回 dict(offers/entries/budget/holds/incidents)
    def observe(self):
        raise NotImplementedError

    # 执行：action = {"kind":...,"id":...}；mode=observe 时只允许只读动作
    def execute(self, action, mode="observe"):
        raise NotImplementedError

    # 回收补充（可选）：闭环主体已在 core/loop.reflect 里做
    def reflect(self, before, after):
        return {}

    def writable(self):
        return self.mode in ("assist", "control")
