"""Read a page the way a browser would: chrome --headless --dump-dom.

Only used when a board has no readable json on the wire. It renders the page,
then we look for embedded json or plain text in the rendered dom.
"""
import subprocess
from pathlib import Path

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def dom(url, wait_ms=9000, timeout=75):
    if not Path(CHROME).exists():
        return ""
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--mute-audio", "--virtual-time-budget=%d" % wait_ms,
           "--user-data-dir=%s" % str(Path.home() / ".makefun-render"),
           "--dump-dom", url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return (r.stdout or b"").decode("utf-8", "replace")
    except Exception:
        return ""
