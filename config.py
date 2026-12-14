"""Config loading for the make.fun auto-bounty bot."""
import json
import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent


def _expand(p: str) -> str:
    p = os.path.expanduser(os.path.expandvars(p))
    return p if os.path.isabs(p) else str(ROOT / p)


def load() -> dict:
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    # env overrides (key is never stored in the file by default)
    key = os.environ.get("TELEAI_API_KEY") or cfg["teleai"].get("api_key") or ""
    cfg["teleai"]["api_key"] = key.strip()
    for k in ("cli", "credentials", "keypair"):
        cfg["makefun"][k] = _expand(cfg["makefun"][k])
    return cfg


def save(cfg: dict) -> None:
    out = json.loads(json.dumps(cfg))
    if not os.environ.get("TELEAI_API_KEY"):
        # keep whatever key the user put in the file
        pass
    (ROOT / "config.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
