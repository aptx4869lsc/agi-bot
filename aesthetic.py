# -*- coding: utf-8 -*-
"""aesthetic.py —— 审美评分与设计简报（L5 的第一块）。

闸门只保证"能过"，评审才决定"能不能拿钱"。这里把评审里可测的部分量化：
视觉冲击 / 玩法深度 / 完成度 / 原创度，四项各 25 分，出总分、等级和可执行的改法。
同时给构建期提供一份设计简报（由 diverge 发散生成），让 LLM 不是"照着 starter 抄"，而是照着方案做。
"""
import hashlib
import json
import pathlib
import re

W = {"visual": 25, "depth": 25, "complete": 25, "original": 25}
KEY_MECHANICS = ("score", "level", "spawn", "collision", "physics", "update", "input",
                 "state", "win", "lose", "timer", "combo", "goal", "enemy", "player")


def _md5(p):
    try:
        return hashlib.md5(p.read_bytes()).hexdigest()
    except Exception:
        return ""


def _shots(repo):
    sp = pathlib.Path(repo) / "screenshots"
    files = [p for p in sp.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")] if sp.is_dir() else []
    if not files:
        return {"n": 0, "distinct": 0, "sat": 0.0, "lum": 0.0}
    hs = {_md5(p) for p in files}
    sat, lum = 0.0, 0.0
    try:
        from PIL import Image, ImageStat
        for p in files[:4]:
            im = Image.open(p).convert("RGB").resize((160, 90))
            st = ImageStat.Stat(im)
            sat += sum(st.stddev) / 3.0
            g = im.convert("L")
            lo, hi = g.getextrema()
            lum += float(hi - lo)
        sat /= len(files[:4])
        lum /= len(files[:4])
    except Exception:
        pass
    return {"n": len(files), "distinct": len(hs), "sat": round(sat, 1), "lum": round(lum, 1)}


def _code(repo):
    g = pathlib.Path(repo) / "game"
    loc, txt = 0, []
    for p in g.rglob("*") if g.is_dir() else []:
        if p.suffix.lower() in (".js", ".mjs", ".ts", ".html"):
            try:
                t = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            loc += t.count("\n") + 1
            txt.append(t)
    body = "\n".join(txt)
    hit = [k for k in KEY_MECHANICS if re.search(r"\b" + k + r"\b", body, re.I)]
    return {"loc": loc, "mech": hit, "body": body}


def _complete(repo):
    g = pathlib.Path(repo) / "game"
    bad = []
    body = ""
    for p in g.rglob("*") if g.is_dir() else []:
        if p.suffix.lower() in (".js", ".mjs", ".ts", ".html"):
            try:
                body += p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                pass
    for kw in ("TODO", "FIXME", "lorem ipsum", "placeholder", "your code here"):
        if kw.lower() in body.lower():
            bad.append(kw)
    missing = []
    for m in re.finditer(r"""(?:src|href)\s*=\s*["']([^"'#]+)["']""", body):
        ref = m.group(1)
        if ref.startswith(("http", "//", "data:")):
            missing.append("remote:" + ref[:40])
            continue
        tgt = g / ref
        if not tgt.exists():
            missing.append("missing:" + ref[:40])
    return {"placeholders": bad, "missing": missing[:6]}


def _original(repo, starter):
    g = pathlib.Path(repo) / "game"
    if starter and not (pathlib.Path(starter) / "game").is_dir() and (pathlib.Path(starter) / "starter" / "game").is_dir():
        starter = pathlib.Path(starter) / "starter"
    if not starter or not (pathlib.Path(starter) / "game").is_dir():
        return {"diff": 0, "files": 0, "note": "no-starter"}
    sg = pathlib.Path(starter) / "game"
    mine = {p.name: _md5(p) for p in g.glob("*") if p.is_file()}
    theirs = {p.name: _md5(p) for p in sg.glob("*") if p.is_file()}
    diff = sum(1 for k, v in mine.items() if theirs.get(k) != v)
    new = sum(1 for k in mine if k not in theirs)
    return {"diff": diff + new, "files": len(mine), "note": "vs-starter"}


def _raw(repo, starter=None):
    repo = pathlib.Path(repo)
    sh, cd, cp, og = _shots(repo), _code(repo), _complete(repo), _original(repo, starter)
    gaps = []

    v = 0.0
    if sh["n"] >= 3 and sh["distinct"] >= 3:
        v += 10
    else:
        gaps.append("截图不足 3 张或不互不相同：裁判看 contact sheet，重复帧等于没证据")
    v += min(8.0, sh["sat"] / 6.0)          # 色彩层次 0-8
    v += min(7.0, sh["lum"] / 30.0)         # 明暗对比 0-7
    if sh["sat"] < 22:
        gaps.append("画面发灰：把主色块饱和度拉高、背景压暗，让主体一眼可辨")
    if sh["n"] < 3:
        gaps.append("补 3 张状态截图：开局 / 进行中 / 结算（shots.json 的 start/play/end）")

    d = 0.0
    d += min(12.0, cd["loc"] / 60.0)        # 代码体量 0-12（720 行封顶）
    d += min(13.0, len(cd["mech"]) * 1.3)   # 机制覆盖 0-13
    if len(cd["mech"]) < 6:
        gaps.append("玩法机制太少（命中 %d/%d）：至少要计分、失败态、随时间变化的难度" % (len(cd["mech"]), len(KEY_MECHANICS)))
    if cd["loc"] < 350:
        gaps.append("内容体量偏薄（%d 行）：加关卡/敌人/道具，别只做一个可动方块" % cd["loc"])

    c = 0.0
    c += 15 if not cp["placeholders"] else 4
    c += 10 if not cp["missing"] else 3
    if cp["placeholders"]:
        gaps.append("去掉占位文本：%s" % "、".join(cp["placeholders"][:3]))
    if cp["missing"]:
        gaps.append("有引用缺文件/外链：%s" % "、".join(cp["missing"][:3]))

    o = 0.0
    if og["note"] == "vs-starter" and og["files"]:
        o += min(20.0, 20.0 * og["diff"] / max(1, og["files"]))
        if og["diff"] == 0:
            gaps.append("和 starter 几乎一致：评审一眼看出是模板，必须换玩法与视觉")
    else:
        o += min(20.0, cd["loc"] / 40.0)
    o += 5 if len(cd["mech"]) >= 8 else 2

    subs = {"visual": round(min(W["visual"], v), 1), "depth": round(min(W["depth"], d), 1),
            "complete": round(min(W["complete"], c), 1), "original": round(min(W["original"], o), 1)}
    return {"raw": round(sum(subs.values()), 1), "subs": subs,
            "shots": sh, "loc": cd["loc"], "mech": cd["mech"], "gaps": gaps[:8]}


def score(repo, starter=None):
    """绝对分只说明"看起来像不像一个游戏"，真正要判的是"比模板多做了多少"。
    给了 starter 就用相对分：和 starter 一样 = 45 分（不及格），多做的部分才加分。
    这样模板抄不出 A，闸门才真的在筛人。"""
    base = _raw(repo, None)
    st = _raw(repo, starter) if starter else None
    if st:
        eff = 45.0 + (st["raw"] - base["raw"]) * 1.25
        subs = {k: round(max(0.0, min(25.0, 11.25 + (st["subs"][k] - base["subs"][k]) * 1.25)), 1)
                for k in base["subs"]}
    else:
        eff = base["raw"] * 0.9
        subs = base["subs"]
    total = round(max(0.0, min(100.0, eff)), 1)
    grade = "S" if total >= 85 else "A" if total >= 72 else "B" if total >= 58 else "C" if total >= 45 else "D"
    gaps = list(st["gaps"]) if st else list(base["gaps"])
    if st and st["raw"] - base["raw"] < 8:
        gaps.insert(0, "整体照抄模板（相对提升 %.1f 分）：换玩法、换视觉、加一个别人没有的记忆点" % (st["raw"] - base["raw"]))
    return {"total": total, "grade": grade, "subs": subs, "raw": st["raw"] if st else base["raw"],
            "shots": base["shots"], "loc": base["loc"], "mech": base["mech"], "gaps": gaps[:8]}


def brief_text(bot, slug, requirements=None):
    """给构建期用的设计简报：diverge 发散出的方案 + 评审硬规则 + 上一轮差距。"""
    try:
        import diverge as _dv
        brief = _dv.make_brief(slug, requirements, getattr(bot, "llm", None))
    except Exception:
        brief = ""
    rules = ("【评审口味·硬规则】\n"
             "1. 第一屏就要有画面：主体占画面中心 40% 以上，背景压暗，主色与背景亮度差 ≥ 40。\n"
             "2. 必须有开始/进行/结算三种可辨识状态，截图与状态一一对应。\n"
             "3. 玩法闭环：能得分、能失败、难度随时间上升；至少 6 个机制关键词落地。\n"
             "4. 不许留 TODO/占位文本；所有资源本地化（禁 http/https/协议相对路径）。\n"
             "5. 至少有一处“别人不会这么做”的记忆点（反常规则/双关/反差配色）。\n")
    last = ""
    try:
        st = bot.state.data.get("aesthetic", {}).get(slug) or {}
        if st.get("gaps"):
            last = "\n【上一轮审美差距·逐条修】\n- " + "\n- ".join(st["gaps"][:6]) + "\n"
    except Exception:
        pass
    return (rules + "\n【本轮设计方案】\n" + brief + last)
