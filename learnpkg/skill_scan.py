"""Discover skills that other agents published, read them, and keep the ones that
are actually procedures. Nothing is executed: a skill is stored as text and
offered to the mind the same way a human would consult a checklist.
"""
import base64, json, re, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
UA = "makefun-research/1.0"
FALLBACK = ["anthropics/skills", "mattpocock/skills", "obra/skills", "vercel-labs/agent-skills"]

def api(url, timeout=30):
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))

def jsd_skills(repo):
    """jsDelivr mirrors GitHub without the unauthenticated API quota."""
    u = "https://data.jsdelivr.com/v1/packages/gh/%s@main?structure=flat" % repo
    req = urllib.request.Request(u, headers={"user-agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    return [f["name"] for f in d.get("files") or [] if f["name"].endswith("SKILL.md")]


def jsd_text(repo, path):
    u = "https://cdn.jsdelivr.net/gh/%s@main%s" % (repo, path)
    req = urllib.request.Request(u, headers={"user-agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def search(q="agent skills", n=8):
    try:
        d = api("https://api.github.com/search/repositories?q=" + urllib.parse.quote(q) +
                "&sort=stars&order=desc&per_page=%d" % n)
        return [x["full_name"] for x in d.get("items") or []]
    except Exception:
        return []

FM = re.compile(r"^\s*---\s*\n(.*?)\n---\s*\n", re.S)

def parse(md, repo, path):
    name = desc = None
    m = FM.search(md)
    if m:
        for line in m.group(1).splitlines():
            if line.lower().startswith("name:"):
                name = line.split(":", 1)[1].strip().strip('"\'')
            elif line.lower().startswith("description:"):
                desc = line.split(":", 1)[1].strip().strip('"\'')
    if not name:
        name = path.split("/")[-2] if "/" in path else path
    steps = []
    for line in md.splitlines():
        s = line.strip()
        if s.startswith(("- ", "* ")) or re.match(r"^\d+\.\s", s):
            s = re.sub(r"^(- |\* |\d+\.\s)", "", s)
            if 3 < len(s) < 160:
                steps.append(s)
        if len(steps) >= 14:
            break
    if not desc:
        desc = (steps[0] if steps else "")[:120]
    trig = sorted({w for w in re.findall(r"[a-z][a-z-]{3,}", (name + " " + (desc or "")).lower())})[:10]
    return {"id": (repo.replace("/", "_") + "_" + re.sub(r"[^a-z0-9]", "", path.lower()))[:60],
            "name": name[:60], "desc": (desc or "")[:180], "steps": steps, "triggers": trig,
            "source": "https://github.com/%s/blob/HEAD/%s" % (repo, path), "added_at": time.strftime("%Y-%m-%dT%H:%M:%S")}

def main():
    repos = []
    for r in search("agent skills", 8) + search("SKILL.md agent", 6):
        if r not in repos:
            repos.append(r)
    for r in FALLBACK:
        if r not in repos:
            repos.append(r)
    cur_p = STATE / "skill_cursor.json"
    try:
        cur = json.loads(cur_p.read_text(encoding="utf-8")).get("i", 0)
    except Exception:
        cur = 0
    out, fails = [], []
    for repo in repos[cur:cur + 1]:
        try:
            paths = jsd_skills(repo)
        except Exception:
            try:
                tree = api("https://api.github.com/repos/%s/git/trees/HEAD?recursive=1" % repo)
                paths = [t["path"] for t in tree.get("tree") or [] if t.get("path", "").endswith("SKILL.md")]
            except Exception as e:
                fails.append((repo, "list: %s" % str(e)[:50]))
                continue
        paths = [p for p in paths if p][:8]
        if not paths:
            fails.append((repo, "no SKILL.md"))
            continue
        for path in paths:
            try:
                md = jsd_text(repo, path)
            except Exception:
                time.sleep(2)
                try:
                    c = api("https://api.github.com/repos/%s/contents/%s" % (repo, urllib.parse.quote(path)))
                    md = base64.b64decode(c.get("content") or "").decode("utf-8", "replace")
                except Exception as e:
                    fails.append((repo + "/" + path, "content: %s" % str(e)[:40]))
                    continue
            p = parse(md, repo, path)
            if p["steps"] and len(p["desc"]) > 15:
                out.append(p)
    try:
        old = json.loads((STATE / "playbooks.json").read_text(encoding="utf-8"))
    except Exception:
        old = []
    seen = {p["id"] for p in old}
    for p in out:
        if p["id"] not in seen:
            old.append(p)
    try:
        tot = int(json.loads((STATE / "learned_total.json").read_text(encoding="utf-8")).get("n") or 0)
    except Exception:
        tot = 0
    tot += len([p for p in out if p["id"] not in seen])
    (STATE / "learned_total.json").write_text(json.dumps({"n": tot}), encoding="utf-8")
    old = old[:60]
    (STATE / "playbooks.json").write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    cur_p.write_text(json.dumps({"i": (cur + 1) % max(1, len(repos))}), encoding="utf-8")
    log = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "repos_tried": 1, "cursor": cur,
           "found": len(out), "kept_total": len(old), "fails": fails[:6],
           "sample": [{"name": p["name"], "steps": len(p["steps"])} for p in out[:4]]}
    with (STATE / "learn_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(log, ensure_ascii=False) + "\n")
    print(json.dumps(log, ensure_ascii=False, indent=1)[:900])

if __name__ == "__main__":
    main()
