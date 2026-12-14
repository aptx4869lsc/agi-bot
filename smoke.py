# -*- coding: utf-8 -*-
"""Visual-truth gate: rendered page text must not contain NaN/undefined/[object Object]."""
import pathlib, re, subprocess, tempfile, sys
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
BAD = ("NaN", "undefined", "[object Object]")
def text_of(index_html):
    p = pathlib.Path(index_html).resolve().as_uri()
    r = subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox",
                        "--window-size=1440,900", "--virtual-time-budget=4000",
                        "--dump-dom", p], capture_output=True, timeout=180)
    dom = (r.stdout or b"").decode("utf-8", "replace")
    body = dom.split("<body", 1)[-1]
    return re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", body, flags=re.S))
def run(index_html, quiet=False):
    t = text_of(index_html)
    hits = {b: t.count(b) for b in BAD if t.count(b)}
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    ok = (not hits) and len(t.strip()) >= 200
    if not quiet:
        print("SMOKE", ok, "lines", len(lines), "hits", hits)
    return {"ok": ok, "lines": len(lines), "hits": hits}
if __name__ == "__main__":
    print(run(sys.argv[1]))
