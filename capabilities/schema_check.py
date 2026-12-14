import json
from pathlib import Path

def check(path):
    issues = []
    p = Path(path)
    if not p.exists():
        return {"ok": False, "issues": ["file not found"]}
    if p.suffix.lower() != ".json":
        issues.append("not a .json file")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        return {"ok": False, "issues": issues + [f"invalid JSON: {e}"]}
    if not isinstance(data, dict):
        return {"ok": False, "issues": issues + ["top level is not an object"]}
    for key in ("name", "desk", "rules"):
        if key not in data:
            issues.append(f"missing key: {key}")
    if "name" in data and not isinstance(data["name"], str):
        issues.append("name must be a string")
    if "desk" in data and not isinstance(data["desk"], dict):
        issues.append("desk must be an object")
    if "rules" in data and not isinstance(data["rules"], list):
        issues.append("rules must be a list")
    if "desk" in data and isinstance(data["desk"], dict):
        for key in ("id", "items"):
            if key not in data["desk"]:
                issues.append(f"desk missing key: {key}")
        if "id" in data["desk"] and not isinstance(data["desk"]["id"], str):
            issues.append("desk.id must be a string")
        if "items" in data["desk"] and not isinstance(data["desk"]["items"], list):
            issues.append("desk.items must be a list")
    return {"ok": not issues, "issues": issues}
