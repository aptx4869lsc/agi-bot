import pathlib, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = pathlib.Path(r"D:\makefun-bot\judge.py")
print(p.read_text(encoding="utf-8", errors="replace")[:3000])
