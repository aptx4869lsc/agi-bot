"""教练通道：把人类/助手的观察写进 evolve/coach.md，并叫醒进化去改。

用法（在 VPS 上）：
  python coach.py "观察：transcripts_present 在构建阶段必然失败，不该继续重试"
  python coach.py --show
"""
import pathlib, sys, time

ROOT = pathlib.Path(r"D:\makefun-bot")
COACH = ROOT / "evolve" / "coach.md"
FLAG = ROOT / "run" / "force_evolve"


def add(note):
    COACH.parent.mkdir(parents=True, exist_ok=True)
    with open(COACH, "a", encoding="utf-8") as f:
        f.write("\n## %s\n%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), note.strip()))
    FLAG.parent.mkdir(parents=True, exist_ok=True)
    FLAG.write_text(str(time.time()), encoding="utf-8")
    print("coach note queued (%d chars) + force_evolve set" % len(note))


def show():
    print(COACH.read_text(encoding="utf-8") if COACH.exists() else "(empty)")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] == "--show":
        show()
    elif args[0] == "--file":
        add(pathlib.Path(args[1]).read_text(encoding="utf-8"))
    else:
        add(" ".join(args))
