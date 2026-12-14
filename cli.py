# -*- coding: utf-8 -*-
import sys, pathlib, re
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
B = pathlib.Path(r"D:\makefun-bot")
txt = (B/"logs"/"cli.log").read_text(encoding="utf-8", errors="replace")
blocks = txt.split("\n=== ")
for b in blocks:
    if "'bundle'" in b.split("\n")[0] or "bundle" in b.split("\n")[0] if b.strip() else False:
        pass
sel = [b for b in blocks if b.strip().startswith("2") and "bundle" in b.split("\n")[0]]
print("bundle calls:", len(sel))
for b in sel[-2:]:
    print("\n#### ", b.split("\n")[0][:160])
    body = "\n".join(b.split("\n")[1:])
    print(body[-1800:])
