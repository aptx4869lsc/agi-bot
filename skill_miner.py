# -*- coding: utf-8 -*-
"""Mine the run logs for failure families and turn them into skill cards automatically."""
import pathlib, re, sys
sys.path.insert(0, r"D:\makefun-bot")
import skillbook

LOG = pathlib.Path(r"D:\makefun-bot\logs\ship_det.log")
RULES = {
    "AUDIT_BLOCK": ("official-seven-row-audit", "提交前 audit 七行不过",
                    ["读 audit 行失败项，先修 board/data 源，再重渲染", "别改 audit 断言来迁就产物", "确认 data.js 就是 board.json 本身"]),
    "FRESH_BLOCK": ("screenshot-freshness", "截图与输入不一致",
                    ["跑 build_all.sync 重建树并重渲染", "确认 render-manifest.json 记录的是本次输入指纹", "旧图直接删，不保留"]),
    "SMOKE_BLOCK": ("rendered-text-smoke", "页面渲染出 NaN/undefined/对象串",
                    ["定位 app.js 拼接处的悬空运算符", "先 grep '\\\\+\\\\n\\\\s*\\\\+' 再重建", "渲染后必跑 smoke.py"]),
    "CHECK_BLOCK": ("official-check-gate", "官方预检 check 有 fail",
                    ["读 checks 里 status=fail 的项", "按 RULES.txt 原文口径修，不猜", "修完重跑全链，别跳过 bundle"]),
    "quota_blocked": ("quota-utc-day", "额度 day 5/5 用尽",
                      ["quota_clock 等到 UTC 00:02 再试", "等待期间不空转提交", "每次提交前先跑全闸，别白烧额度"]),
}


def mine():
    txt = LOG.read_text(encoding="utf-8", errors="replace")[-20000:]
    made = []
    for tag, (name, trigger, steps) in RULES.items():
        n = len(re.findall(tag, txt))
        if n:
            skillbook.add(name, trigger, steps, evidence="日志出现 %d 次 %s" % (n, tag), score=86, tags="auto")
            made.append(name)
    for cls in set(re.findall(r"([A-Za-z]+Error):", txt)):
        skillbook.add("incident-" + cls.lower(), "出现未归类的 %s" % cls,
                      ["先复现最小路径，别直接改上游", "把该异常加入 smoke/audit 的断言", "修完写进 lessons.md 规则编号"],
                      evidence="日志捕获 %s" % cls, score=82, tags="auto")
        made.append("incident-" + cls.lower())
    return made


if __name__ == "__main__":
    print("MINED", mine())
    print("TOTAL", len([l for l in pathlib.Path(r"D:\makefun-bot\state\skills.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]))
