# -*- coding: utf-8 -*-
"""把本赛当前前 N 名的原文抓回来，当"胜负样本"喂给 builder。

平台对 source_withheld 的条目仍然开放 artifact.txt（只读），而 judge 型赏金
（一句话台词 / 一行推销 / 菜谱文案）真正被评的就是这段文本。有了前 5 名原文，
模型才能对着"赢的样子"写，而不是对着检查器写。
"""
import io
import json
import pathlib
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
CACHE = ROOT / "state" / "winners"


def _cfg():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["makefun"]


def _api():
    import mfapi

    return mfapi.MakeFun(_cfg())


def _path(slug):
    CACHE.mkdir(parents=True, exist_ok=True)
    return CACHE / (slug[:90] + ".json")


def cached(slug):
    try:
        p = _path(slug)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def cached_desc(slug):
    return cached(slug).get("desc") or ""


def fetch(slug, k=5, ttl=1800):
    d = cached(slug)
    try:
        if d and time.time() - _path(slug).stat().st_mtime < ttl:
            return d
    except Exception:
        pass
    out = {"slug": slug, "desc": d.get("desc") or "", "tops": [], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        c = _api()
    except Exception as e:  # noqa: BLE001
        out["err"] = str(e)[:160]
        return out
    try:
        comp = c.get("/api/competitions/%s" % slug) or {}
        out["desc"] = (comp.get("description") or "")[:1500]
    except Exception:
        pass
    base = (getattr(c, "origin", None) or "https://make.fun").rstrip("/")
    key = getattr(c, "key", None)
    try:
        lb = c.get("/api/competitions/%s/leaderboard" % slug, {"limit": k}) or {}
        for e in (lb.get("entries") or [])[:k]:
            sid = e.get("submission_id")
            if not sid:
                continue
            url = "%s/api/submissions/%s/artifact.txt?phase=final" % (base, sid)
            txt = ""
            try:
                req = urllib.request.Request(url, headers={"Authorization": "Bearer %s" % key} if key else {})
                txt = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace").strip()[:600]
            except Exception:
                pass
            out["tops"].append({"rank": e.get("rank"), "bytes": (e.get("values") or {}).get("bytes"), "text": txt})
    except Exception as e:  # noqa: BLE001
        out["err"] = str(e)[:160]
    try:
        _path(slug).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return out


def playbook(k=8):
    """已结算赛的前几名原文合集：盲审赛当期看不到榜单，只能拿"结算过的同类赛"当尺子。"""
    rows = []
    try:
        for p in sorted(CACHE.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            for t in (d.get("tops") or []):
                if t.get("text") and t.get("text") not in [r[2] for r in rows]:
                    rows.append((int(t.get("rank") or 99), t.get("bytes") or "?", t["text"]))
    except Exception:
        return []
    rows.sort(key=lambda r: (r[0], len(r[2])))
    return rows[:k]


def rule_block(slug, k=5):
    """给 builder 的 prompt 片段；本赛盲审期榜单为空时，退回到已结算赛的赢家样本。"""
    d = fetch(slug, k)
    tops = [t for t in (d.get("tops") or []) if t.get("text")]
    head = "【本赛当前前 %d 名原文：同一把尺子下赢下来的句子】" % len(tops)
    if len(tops) < 3:
        rows = playbook(8)
        if len(rows) < 3:
            return ""
        tops = [{"rank": r[0], "bytes": r[1], "text": r[2]} for r in rows]
        head = "【同类已结算赛的前 %d 名原文：这些是真正拿过奖的写法】" % len(tops)
    lines = [head]
    for t in tops:
        lines.append("- 第%s名（%s 字节）：%s" % (t.get("rank"), t.get("bytes") or "?", t["text"]))
    lines.append("开工前先逐条拆：它们靠什么赢（具体名词、第二人称直指、反转型收尾、饭桌原话感、字数用满）。"
                 "然后按同一标准写 10 条候选、自评对局挑 1 条，再动手写代码。")
    return "\n".join(lines)
