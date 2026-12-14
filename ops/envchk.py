import os, shutil, sys, subprocess
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
cands = {
 "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"],
 "edge":   [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
 "firefox":[r"C:\Program Files\Mozilla Firefox\firefox.exe"],
}
for k, ps in cands.items():
    print(k, [p for p in ps if os.path.exists(p)] or "-")
for exe in ("git", "node", "python", "docker", "kaggle", "ffmpeg", "curl", "7z"):
    print(exe, shutil.which(exe) or "-")
try:
    import playwright; print("playwright: yes")
except Exception:
    print("playwright: no")
try:
    import selenium; print("selenium: yes")
except Exception:
    print("selenium: no")
import shutil as sh
t = sh.disk_usage("D:\\")
print("D free GB:", round(t.free/1e9, 1), "total", round(t.total/1e9, 1))
print("cpu:", os.cpu_count())
