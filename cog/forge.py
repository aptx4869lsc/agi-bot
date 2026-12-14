# -*- coding: utf-8 -*-
"""forge.py — build a capability it does not have yet, and prove it works before using it.

Input is a measured gap (the kinds transfer.py could not cover on the new domain).
The model writes the module, but the model does not get to say it works: the forge
compiles it, runs it against a good and several mutated fixtures, rejects anything
networked, mutating or oversized, and only then registers it with a contract.
Afterwards transfer is re-measured, so a capability that does not move the number
is not counted as a gain.
"""
import json
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os
os.chdir(str(ROOT))
STATE = ROOT / "state"
CAPS = ROOT / "capabilities"
PY = r"C:\Progra~1\Python312\python.exe"
BANNED = ("urllib.request", "requests.", "http://", "https://", "subprocess", "socket",
          "shutil.rmtree", "os.remove", "eval(", "exec(")
MAX_LINES = 260


def jread(p, d=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return d


def jwrite(p, o):
    p = pathlib.Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(o, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def registry():
    r = jread(STATE / "capabilities.json", None)
    return r if isinstance(r, dict) and "caps" in r else {"caps": []}


SPECS = {
    "schema": {
        "why": "the new competition takes one DESK.json whose exact shape the rules state; we had no validator",
        "contract": "def check(path) -> dict with keys ok (bool) and issues (list of short strings)",
        "fixtures": [
            ("good.json", '{"schema": "makefun/desk-entry/v1", "campaign": "spec-rego"}', True),
            ("wrong_schema.json", '{"schema": "makefun/desk-entry/v2", "campaign": "spec-rego"}', False),
            ("wrong_campaign.json", '{"schema": "makefun/desk-entry/v1", "campaign": "other"}', False),
            ("missing_campaign.json", '{"schema": "makefun/desk-entry/v1"}', False),
            ("not_an_object.json", '["makefun/desk-entry/v1"]', False),
        ],
    },
    "deps": {
        "why": "the rules forbid dependencies; nothing in the kit scanned our sources for imports",
        "contract": "def check(path) -> dict with keys ok (bool) and issues (list of short strings); path is a directory",
        "fixtures": [
            ("clean.js", 'import { x } from "./lib/x.js";\nimport fs from "node:fs";\n', True),
            ("borrowed.js", 'import _ from "lodash";\n', False),
            ("plain.py", 'import json\nimport os\n', True),
        ],
    },
    "sandbox": {
        "why": "the check runs with no network; we had no static scan for network calls in an entry",
        "contract": "def check(path) -> dict with keys ok (bool) and issues (list of short strings); path is a directory",
        "fixtures": [
            ("quiet.js", 'export function f(a){ return a + 1 }\n', True),
            ("talks.js", 'const r = await fetch("https://example.com/x")\n', False),
        ],
    },
}


def gaps(slug=None):
    files = sorted(STATE.glob("transfer_*.json"))
    if slug:
        files = [f for f in files if f.stem.endswith(slug.replace("/", "_"))] or files
    if not files:
        return []
    rep = jread(files[-1], {}) or {}
    reg = registry()
    have = {c.get("kind") for c in reg["caps"]}
    return [r["kind"] for r in (rep.get("rows") or []) if not r.get("covered_by") and r["kind"] not in have]


def generate(kind):
    spec = SPECS.get(kind)
    if not spec:
        return {"error": "no spec for gap %s (cannot fake one)" % kind}
    try:
        import config
        import teleai
        llm = teleai.TeleAI(config.load()["teleai"])
    except Exception as e:
        return {"error": "llm: " + str(e)[:120]}
    sys_p = ("Write one Python module for a checker. Standard library only, no network, no subprocess, "
             "no writing outside the path it is given, no execution of entry code. "
             "It must expose exactly: %s. Collect every problem it finds, do not raise. "
             "Keep it under 60 lines, no comments, no docstring, no extra helpers. "
             "Answer with the module source only, no fences, no commentary." % spec["contract"])
    user = "gap: %s\nwhy it matters: %s\n" % (kind, spec["why"])
    msgs = [{"role": "system", "content": sys_p}, {"role": "user", "content": user}]
    try:
        src = llm.chat(msgs, max_tokens=2600, temperature=0.2, tag="forge")
    except Exception as e:
        return {"error": "model: " + str(e)[:140]}
    if not isinstance(src, str) or "def check(" not in src:
        return {"error": "model did not return a module with def check()"}
    src = src.replace("```python", "").replace("```", "").strip() + "\n"
    return {"source": src, "spec": spec}


def gate(kind, src):
    if len(src.splitlines()) > MAX_LINES:
        return False, "too long: %d lines" % len(src.splitlines())
    hit = [b for b in BANNED if b in src]
    if hit:
        return False, "banned token: " + ", ".join(hit)
    CAPS.mkdir(parents=True, exist_ok=True)
    mod = CAPS / ("%s_check.py" % kind)
    mod.write_text(src, encoding="utf-8")
    r = subprocess.run([PY, "-c", "import py_compile,sys;py_compile.compile(sys.argv[1],doraise=True)", str(mod)],
                       capture_output=True, timeout=90)
    if r.returncode != 0:
        return False, "compile: " + ((r.stderr or b"").decode("utf-8", "replace")[-200:])
    fx = ROOT / "state" / ("fixtures_%s" % kind)
    fx.mkdir(parents=True, exist_ok=True)
    detail = []
    for name, body, want in SPECS[kind]["fixtures"]:
        if name.endswith(".js") or name.endswith(".py") and kind != "schema":
            (fx / name).write_text(body, encoding="utf-8")
        else:
            (fx / name).write_text(body, encoding="utf-8")
    runner = ROOT / "state" / ("run_%s.py" % kind)
    runner.write_text(
        "import json, sys\nsys.path.insert(0, r'%s')\nimport %s_check as m\n"
        "for name, want in %s:\n"
        "    p = r'%s' + '\\\\' + name\n"
        "    r = m.check(p)\n"
        "    ok = bool(r.get('ok'))\n"
        "    print(json.dumps({'file': name, 'want': want, 'got': ok, 'issues': r.get('issues')}))\n"
        "    if ok != want:\n"
        "        sys.exit(1)\n" % (str(CAPS), kind,
                               json.dumps([[n, w] for n, _, w in SPECS[kind]["fixtures"]]),
                               str(fx)), encoding="utf-8")
    rr = subprocess.run([PY, "-u", str(runner)], capture_output=True, timeout=120)
    out = (rr.stdout or b"").decode("utf-8", "replace")
    if rr.returncode != 0:
        return False, "fixtures failed:\n" + out[-500:]
    return True, out.strip()


def register(kind, src, evidence):
    reg = registry()
    reg["caps"] = [c for c in reg["caps"] if c.get("kind") != kind]
    reg["caps"].append({"kind": kind, "module": "capabilities/%s_check.py" % kind,
                        "contract": SPECS[kind]["contract"], "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "fixtures": len(SPECS[kind]["fixtures"]), "evidence": evidence[-160:],
                        "source": "forge"})
    jwrite(STATE / "capabilities.json", reg)
    return reg


def forge_one(kind=None):
    gaps_ = gaps()
    kind = kind or next((g for g in gaps_ if g in SPECS), None)
    if not kind:
        return {"forged": False, "why": "no measured gap left that the forge has a spec for", "gaps": gaps_}
    last = ""
    for attempt in range(2):
        g = generate(kind)
        if g.get("error"):
            return {"forged": False, "kind": kind, "why": g["error"]}
        ok, ev = gate(kind, g["source"])
        if ok:
            break
        last = ev
    if not ok:
        return {"forged": False, "kind": kind, "why": last, "attempts": 2}
    reg = register(kind, g["source"], ev)
    return {"forged": True, "kind": kind, "module": "capabilities/%s_check.py" % kind,
            "fixtures_passed": ev[-120:], "registry_size": len(reg["caps"]),
            "gap_left": gaps()}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "next"
    if cmd == "gaps":
        print(json.dumps({"gaps": gaps(), "caps": [c["kind"] for c in registry()["caps"]]}, ensure_ascii=False))
    else:
        k = sys.argv[2] if len(sys.argv) > 2 else None
        print(json.dumps(forge_one(k), ensure_ascii=False, indent=1)[:700])
