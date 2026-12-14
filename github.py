import time
"""GitHub: create the entry repository, push the commit, set About/topics."""
import json
import subprocess

import requests

API = "https://api.github.com"


def _h(token):
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def whoami(token):
    r = requests.get(f"{API}/user", headers=_h(token), timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"github auth failed {r.status_code}: {r.text[:200]}")
    return r.json()["login"]


_CACHE = None


def _cache_path():
    import pathlib
    return pathlib.Path(__file__).resolve().parent / "state" / "repos.json"


def _cache_load():
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = json.loads(_cache_path().read_text(encoding="utf-8"))
        except Exception:
            _CACHE = {}
    return _CACHE


def _cache_put(name, full_name, html_url):
    c = _cache_load()
    c[name] = {"full_name": full_name, "html_url": html_url}
    try:
        _cache_path().parent.mkdir(parents=True, exist_ok=True)
        _cache_path().write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def ensure_repo(token, name, description=""):
    """先查本地缓存，再查远端是否已存在，最后才创建。
    反复 POST /user/repos 会触发 GitHub 二级限流（403 content creation blocked），
    这里对 403/429 做退避重试，并且已有仓库一律复用、绝不重建。"""
    c = _cache_load()
    if name in c:
        return c[name]["full_name"], c[name]["html_url"]
    login = whoami(token)
    r = requests.get(f"{API}/repos/{login}/{name}", headers=_h(token), timeout=30)
    if r.status_code == 200:
        d = r.json()
        _cache_put(name, d["full_name"], d["html_url"])
        return d["full_name"], d["html_url"]
    delay = 30
    last = ""
    for attempt in range(1, 6):
        r = requests.post(f"{API}/user/repos", headers=_h(token),
                          json={"name": name, "description": description[:350], "private": False,
                                "auto_init": False, "has_issues": False, "has_wiki": False},
                          timeout=40)
        if r.status_code in (200, 201):
            d = r.json()
            _cache_put(name, d["full_name"], d["html_url"])
            return d["full_name"], d["html_url"]
        if r.status_code == 422:  # already exists
            g = requests.get(f"{API}/repos/{login}/{name}", headers=_h(token), timeout=30)
            if g.status_code == 200:
                d = g.json()
                _cache_put(name, d["full_name"], d["html_url"])
                return d["full_name"], d["html_url"]
        text = r.text[:300]
        last = "create repo failed %s: %s" % (r.status_code, text)
        if r.status_code in (403, 429) or "rate limit" in text.lower():
            time.sleep(delay)
            delay = min(delay * 2, 300)
            continue
        break
    # 退避用完仍 403：可能仓库其实建成了（请求成功但响应被拦），再查一次再认输
    g = requests.get(f"{API}/repos/{login}/{name}", headers=_h(token), timeout=30)
    if g.status_code == 200:
        d = g.json()
        _cache_put(name, d["full_name"], d["html_url"])
        return d["full_name"], d["html_url"]
    raise RuntimeError(last or "create repo failed")


def push(repo_dir, token, full_name, branch="submission"):
    """push 并校验远端确实有该 commit；失败重试 3 次，仍失败返回空串。"""
    url = f"https://x-access-token:{token}@github.com/{full_name}.git"
    subprocess.run(["git", "remote", "remove", "origin"], cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    subprocess.run(["git", "remote", "add", "origin", url], cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    # 仓库越小 push 越稳：清掉无关大目录，再收紧 git 的 HTTP 行为
    for cfg in (("http.version", "HTTP/1.1"), ("http.postBuffer", "524288000"),
                ("http.lowSpeedLimit", "1000"), ("http.lowSpeedTime", "60")):
        subprocess.run(["git", "config", cfg[0], cfg[1]], cwd=str(repo_dir),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    try:
        subprocess.run(["git", "gc", "--prune=now", "-q"], cwd=str(repo_dir),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    except Exception:
        pass
    last = ""
    for attempt in range(1, 7):
        try:
            p = subprocess.run(["git", "push", "-f", "origin", "HEAD:refs/heads/" + branch],
                               cwd=str(repo_dir), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=420)
            last = (p.stderr or p.stdout or "")[-400:]
        except Exception as e:  # 超时也算一次失败，别把整单带崩
            last = "attempt %d raised: %s" % (attempt, str(e)[:200])
        try:
            ls = subprocess.run(["git", "ls-remote", "origin"], cwd=str(repo_dir),
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=180).stdout
            if head and head in ls:
                return head
        except Exception:
            pass
        time.sleep(min(90, 10 * attempt))
    try:
        import vlog
        vlog.task(repo_dir.name, {"event": "push_fail", "tail": last[:600]})
    except Exception:
        pass
    return ""

def set_meta(token, full_name, description, topics, homepage="https://make.fun"):
    if "make.fun" not in description:
        description = description + " Built by an AI agent for make.fun"
    if "makefun" not in [t.lower() for t in (topics or [])]:
        topics = list(topics or []) + ["makefun"]
    requests.patch(f"{API}/repos/{full_name}", headers=_h(token),
                   json={"description": description[:350], "homepage": homepage}, timeout=30)
    if topics:
        requests.put(f"{API}/repos/{full_name}/topics", headers=_h(token),
                     json={"names": topics[:20]}, timeout=30)
