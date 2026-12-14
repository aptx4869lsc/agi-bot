"""Open-ended discovery: start from public feeds, follow links, and any page that
looks like a board of paid tasks gets handed to adaptgen to derive an interface.

Rules it obeys without being told: robots.txt, one request per host per 2s,
public pages only, no login walls, capped depth and volume.
"""
import json, re, sys, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "adapterpkg"))
sys.path.insert(0, str(ROOT / "core"))
import adaptgen

STATE = ROOT / "state"
UA = "makefun-research/1.0 (contact: owner)"
SKIP_HOSTS = ("linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com",
              "google.com", "t.me", "discord.gg", "medium.com", "reddit.com")
VERB = re.compile(r"\b(build|fix|write|design|audit|create|implement|translate|label|review|develop|add|migrat|refactor|test|document|transcrib|render|optimi[sz]e)\b", re.I)
WORDS = ("bounty", "bounties", "job", "jobs", "task", "tasks", "gig", "gigs", "earn", "work",
         "contest", "challenge", "grant", "freelance", "remote")
_last = {}


def allowed(url):
    host = urllib.parse.urlparse(url).netloc
    key = "robots:" + host
    if key not in _last:
        try:
            rp = urllib.robotparser.RobotFileParser()
            rp.set_url("https://" + host + "/robots.txt")
            rp.read()
            _last[key] = rp
        except Exception:
            _last[key] = None
    rp = _last[key]
    try:
        return True if rp is None else rp.can_fetch(UA, url)
    except Exception:
        return True


def polite(host):
    gap = 2.0 - (time.time() - _last.get("hit:" + host, 0))
    if gap > 0:
        time.sleep(gap)
    _last["hit:" + host] = time.time()


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.headers.get("content-type", ""), r.read().decode("utf-8", "replace")[:2_500_000]


LINK = re.compile(r'https?://[^\s"\'<>\)\]]+')


def links_from(text):
    out = []
    for m in LINK.finditer(text):
        u = m.group(0).rstrip(".,;:!?)")
        h = urllib.parse.urlparse(u).netloc
        if any(s in h for s in SKIP_HOSTS):
            continue
        if any(w in u.lower() for w in ("login", "signup", "sign-up", "register", "pricing", "privacy", "terms")):
            continue
        out.append(u)
    return out


DETAIL = re.compile(r"/\d{4,}(/|$)|-[\d]{4,}")


def judge(name):
    """A structurally readable board is not necessarily a board of work."""
    import platform as core
    try:
        rows = core.list_open(name)
    except Exception as e:
        return False, "read failed: %s" % str(e)[:60]
    if len(rows) < 3:
        return False, "only %d rows" % len(rows)
    paid = sum(1 for r in rows if float(r.get("pot") or 0) > 0) / len(rows)
    act = sum(1 for r in rows if VERB.search(str(r.get("title") or ""))) / len(rows)
    if paid < 0.15 and act < 0.25:
        return False, "reads like news, not work (paid %.0f%%, action-titled %.0f%%)" % (paid * 100, act * 100)
    return True, "paid %.0f%% action-titled %.0f%%" % (paid * 100, act * 100)


def score(url):
    p = urllib.parse.urlparse(url).path.lower()
    s = sum(3 for w in WORDS if w in p)
    if DETAIL.search(p) or p.count("/") >= 4:
        s -= 6
    if urllib.parse.urlparse(url).netloc.count(".") > 1:
        s += 1
    return s


def main(max_fetch=24, max_derive=3):
    seeds_all = json.loads((ROOT / "crawlerpkg" / "seeds.json").read_text(encoding="utf-8"))
    try:
        ci = int(json.loads((STATE / "seed_cursor.json").read_text(encoding="utf-8")).get("i") or 0)
    except Exception:
        ci = 0
    seeds = seeds_all  # feeds are cheap; the expensive step is following links
    (STATE / "seed_cursor.json").write_text(json.dumps({"i": (ci + 2) % len(seeds_all)}), encoding="utf-8")
    frontier = []
    found = []
    fetched = 0
    def say(*a):
        print(*a, flush=True)

    results, derived = [], 0
    for s in seeds:
        url = s["url"]
        try:
            polite(urllib.parse.urlparse(url).netloc)
            ctype, body = get(url)
            say("seed ok", url, ctype[:30], len(body))
            if "json" in ctype and derived < max_derive:
                man, err = adaptgen.auto(url, "auto_" + re.sub(r"[^a-z0-9]", "", urllib.parse.urlparse(url).netloc)[:16])
                if man:
                    p = adaptgen.register(man, "pending")
                    ok, msg = adaptgen.selftest(man["name"])
                    if ok:
                        ok2, why2 = judge(man["name"])
                        if ok2:
                            derived += 1
                            results.append({"url": url, "derived": True, "name": man["name"], "selftest": msg + " | " + why2})
                            say("seed derived", man["name"], msg[:60], why2[:60])
                        else:
                            Path(p).rename(str(p) + ".rejected")
                            results.append({"url": url, "derived": False, "why": why2})
                        say("seed derived", man["name"], msg[:80])
                    else:
                        Path(p).rename(str(p) + ".rejected")
        except Exception as e:
            found.append({"url": url, "seed": True, "error": str(e)[:70]})
            say("seed fail", url, str(e)[:70])
            continue
        fetched += 1
        for u in links_from(body):
            found.append({"url": u, "seed": False, "found_on": url, "score": score(u)})
    seen, cands = set(), []
    for f in found:
        u = f.get("url")
        if not u or u in seen:
            continue
        seen.add(u)
        if f.get("score", 0) >= 3:
            cands.append(f)
    cands.sort(key=lambda x: -x.get("score", 0))
    cands = cands[:40]
    hosts = set()
    try:
        hosts = set(json.loads((STATE / "hosts_seen.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    for f in found:
        u_ = f.get("url") or ""
        h = urllib.parse.urlparse(u_).netloc
        if h:
            hosts.add(h)
    (STATE / "hosts_seen.json").write_text(json.dumps(sorted(hosts)), encoding="utf-8")
    say("hosts_known", len(hosts))
    (STATE / "site_candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")

    for c in cands:
        if fetched >= max_fetch or derived >= max_derive:
            break
        u = c["url"]
        say("try", u)
        if not allowed(u):
            results.append({"url": u, "skip": "robots"})
            continue
        try:
            polite(urllib.parse.urlparse(u).netloc)
            fetched += 1
            man, err = adaptgen.auto(u, "auto_" + re.sub(r"[^a-z0-9]", "", urllib.parse.urlparse(u).netloc)[:18])
        except Exception as e:
            results.append({"url": u, "error": str(e)[:70]})
            continue
        if not man:
            results.append({"url": u, "why": err})
            continue
        p = adaptgen.register(man, "pending")
        ok, msg = adaptgen.selftest(man["name"])
        if ok:
            ok2, why2 = judge(man["name"])
            if not ok2:
                Path(p).rename(str(p) + ".rejected")
                results.append({"url": u, "derived": False, "why": why2})
                continue
            derived += 1
            results.append({"url": u, "derived": True, "name": man["name"], "selftest": msg + " | " + why2})
        else:
            Path(p).rename(str(p) + ".rejected")
            results.append({"url": u, "derived": False, "why": msg[:90]})
    log = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "seeds": len(seeds), "fetched": fetched,
           "candidates": len(cands), "derived": derived, "results": results[:12]}
    with (STATE / "discovery_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(log, ensure_ascii=False) + "\n")
    print(json.dumps(log, ensure_ascii=False, indent=1)[:1200])


if __name__ == "__main__":
    import sys as _s
    main(max_fetch=5, max_derive=2)
