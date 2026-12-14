"""Drop checklists that never once moved an outcome."""
import json, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"


def load(p, d):
    try:
        return json.loads((STATE / p).read_text(encoding="utf-8"))
    except Exception:
        return d


pb = load("playbooks.json", [])
st = load("playbook_stats.json", {})
keep, drop = [], []
for x in pb:
    s = st.get(x.get("id")) or {}
    if int(s.get("uses") or 0) >= 4 and int(s.get("good") or 0) == 0 and float(s.get("score") or 0) < 0.25:
        drop.append({"id": x.get("id"), "name": x.get("name"), "stats": s})
    else:
        keep.append(x)
keep.sort(key=lambda x: -float((st.get(x.get("id")) or {}).get("score") or 0))
keep = keep[:60]
(STATE / "playbooks.json").write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
with (STATE / "pruned_log.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kept": len(keep),
                        "dropped": len(drop), "names": [d["name"] for d in drop][:6]}, ensure_ascii=False) + "\n")
print(json.dumps({"kept": len(keep), "dropped": len(drop)}, ensure_ascii=False))
