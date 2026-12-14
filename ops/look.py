import pathlib, sys, difflib
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
b = ROOT / "builder.py"
t = b.read_text(encoding="utf-8", errors="replace").splitlines()
for i, l in enumerate(t, 1):
    if any(k in l for k in ("if files or", "transcripts_present", "def ready", "COMMIT_MIN", "turns[0] += 1", "max_llm", "for _ in range")):
        print("%4d %s" % (i, l.rstrip()[:110]))
bk = ROOT / "evolve" / "backups" / "20261201-013619" / "builder.py"
if bk.exists():
    print("\n-- diff backup(01:36:19 之前) -> 现在 --")
    d = list(difflib.unified_diff(bk.read_text(encoding="utf-8", errors="replace").splitlines(),
                                  b.read_text(encoding="utf-8", errors="replace").splitlines(), lineterm="", n=1))
    print("\n".join(d[:40]) or "(same)")
