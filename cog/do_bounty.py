"""One bounty, end to end, from the loop: build_one(slug) inside bot.py.
Usage: python cog/do_bounty.py [slug]   --dry prints the target without building.
The target comes from state/plan.json when no slug is given; every money gate
inside bot.py still applies (free competitions only)."""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
STATE = os.path.join(ROOT, "state")

def target():
    try:
        plan = json.load(open(os.path.join(STATE, "plan.json"), encoding="utf-8"))
        return (plan.get("target") or "").strip()
    except Exception:
        return ""

def main():
    args = [a for a in sys.argv[1:]]
    dry = "--dry" in args
    slug = next((a for a in args if not a.startswith("--")), "") or target()
    if not slug:
        print("NO_TARGET: state/plan.json carries no target")
        return 1
    if dry:
        print("TARGET " + slug)
        return 0
    from bot import Bot
    bt = Bot()
    bt.ensure_llm()
    out = bt.build_one(slug)
    ok = None
    if isinstance(out, tuple):
        ok = out[0]
        msg = out[1] if len(out) > 1 else ""
    else:
        msg = str(out)
    print("BUILD %s %s" % (slug, "ok" if ok else "not-shipped"))
    print(str(msg)[-500:])
    return 0 if ok else 2

if __name__ == "__main__":
    sys.exit(main())
