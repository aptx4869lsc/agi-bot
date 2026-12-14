# -*- coding: utf-8 -*-
"""skillbook.py —— 自动添加技能（L5 的第三块）。

技能不是靠人手写，而是从"做成了什么"里沉淀：高分方案、被裁判接受的结构、
一次修好的故障，都写成一张卡片（trigger / steps / evidence / score），
下次构建或排障时按关键词检索，把最相关的 3 张注入上下文。
卡片落 state/skills.jsonl，去重按 name+trigger。
"""
import json
import pathlib
import re
import time

ROOT = pathlib.Path(__file__).resolve().parent
STORE = ROOT / "state" / "skills.jsonl"


def _load():
    out = []
    if STORE.exists():
        for l in STORE.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(l))
            except Exception:
                continue
    return out


def add(name, trigger, steps, evidence="", score=None, tags=""):
    """写一张技能卡；同名同触发不重复写，只更新 evidence/score。"""
    rows = _load()
    key = (str(name), str(trigger))
    row = {"name": str(name), "trigger": str(trigger),
           "steps": steps if isinstance(steps, list) else [str(steps)],
           "evidence": str(evidence)[:400], "score": score, "tags": tags,
           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    for i, r in enumerate(rows):
        if (r.get("name"), r.get("trigger")) == key:
            rows[i] = row
            break
    else:
        rows.append(row)
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        STORE.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    except Exception:
        pass
    return row


def search(query, k=3):
    rows = _load()
    if not rows:
        return []
    words = [w for w in re.split(r"[^A-Za-z0-9\u4e00-\u9fff]+", str(query).lower()) if len(w) > 2]
    def sc(r):
        blob = (r.get("name", "") + r.get("trigger", "") + r.get("tags", "") + " ".join(r.get("steps") or [])).lower()
        hits = sum(1 for w in words if w in blob)
        return (hits, r.get("score") or 0)
    rows.sort(key=sc, reverse=True)
    return rows[:k]


def render_for(query, k=3):
    rows = search(query, k)
    if not rows:
        return ""
    lines = ["【可复用技能·自动沉淀】"]
    for r in rows:
        lines.append("- %s（触发：%s）" % (r.get("name"), r.get("trigger")))
        for s in (r.get("steps") or [])[:4]:
            lines.append("  · %s" % s)
    return "\n".join(lines)


def learn_from_design(slug, brief, score):
    """高分方案 → 技能卡：下次遇到同类赛题直接复用视觉/机制组合。"""
    if not score or float(score) < 70:
        return None
    m = re.search(r"方案 (D\d)｜视觉：([^（]+)（底色 (\S+)，主色 (\S+)", brief or "")
    style = m.group(2).strip() if m else "未记"
    return add("高分视觉配方:" + style,
               "浏览器游戏赛 / 需要第一眼冲击的构建",
               ["底色 %s + 主色 %s，主体占中心 40%% 以上" % (m.group(3), m.group(4)) if m else "按简报配色",
                "开局/进行/结算三态各出一张 1280x720 截图",
                "机制保持 3 键可玩，30 秒内可失败一次"],
               evidence="slug=%s score=%s" % (slug, score), score=score, tags="aesthetic,visual")
