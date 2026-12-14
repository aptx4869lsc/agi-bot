import pathlib, py_compile, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = pathlib.Path(r"D:\makefun-bot")
nl = "\r\n"

# 1) bot.daemon: 盲睡 -> 事件等待
b = ROOT / "bot.py"
t = b.read_text(encoding="utf-8")
old = "            time.sleep(self.cfg[\"daemon\"][\"scan_interval_seconds\"])"
if "import heartbeat" not in t:
    assert old in t, "sleep anchor missing"
    new = nl.join([
        "            # heartbeat.md：不盲等。等账号事件（最多 scan_interval 秒），有变化立刻下一轮。",
        "            try:",
        "                import heartbeat as _hb",
        "                _hb.apply(self, _hb.home(self))",
        "                _hb.wait(self, int(self.cfg[\"daemon\"][\"scan_interval_seconds\"]))",
        "            except Exception as _e:",
        "                self.state.log(\"hb_error\", err=str(_e)[:200])",
        "                time.sleep(20)",
    ])
    t = t.replace(old, new, 1)
    b.write_bytes(t.encode("utf-8"))
    py_compile.compile(str(b), doraise=True)
    print("daemon: event-driven wait OK")
else:
    print("daemon already event-driven")

# 2) tracker.claim: 0 SOL 也能领
tr = ROOT / "tracker.py"
tt = tr.read_text(encoding="utf-8")
old2 = 'rc, out = self.mf.cli_run(["claim", "--claim", claim_id, "--us-person", "no"], timeout=300)'
if "--sol-from-prize" not in tt:
    assert old2 in tt, "claim anchor missing"
    new2 = nl.join([
        'rc, out = self.mf.cli_run(["claim", "--claim", claim_id, "--us-person", "no"], timeout=300)',
        '        _low = (out or "").lower()',
        '        if rc != 0 and ("sol" in _low or "fee" in _low or "refus" in _low):',
        '            rc, out2 = self.mf.cli_run(["claim", "--claim", claim_id, "--us-person", "no",',
        '                                        "--sol-from-prize"], timeout=300)',
        '            out = (out or "") + "\\n[sol-from-prize]\\n" + (out2 or "")',
    ])
    tt = tt.replace(old2, new2, 1)
    tr.write_bytes(tt.encode("utf-8"))
    py_compile.compile(str(tr), doraise=True)
    print("tracker.claim: --sol-from-prize fallback OK")
else:
    print("tracker.claim already handles 0 SOL")

# 3) judge.prefilter: 平台前置条件挡住做不了的赏金
j = ROOT / "judge.py"
jt = j.read_text(encoding="utf-8")
if "needs_platform" not in jt:
    old3 = '    plats = (s.get("prerequisites") or {}).get("platforms") or []'
    assert old3 in jt
    new3 = nl.join([
        '    _pre = s.get("prerequisites") or {}',
        '    plats = _pre.get("platforms") or []',
        '    _pl = [str(p).lower() for p in plats]',
        '    _sum = (_pre.get("summary") or "").lower()',
        '    # skill.md：前置条件不满足就别报名、别构建。这台机器没有 GUI/浏览器/X 账号/Linked GitHub/GPU。',
        '    _blocked_plat = {"x", "twitter", "browser", "chrome", "firefox", "windows", "macos", "gpu"}',
        '    if any(p in _blocked_plat for p in _pl):',
        '        return "needs_platform"',
        '    _blocked_txt = ("x account", "desktop browser", "public x", "linked github", "lean 4", "gpu")',
        '    if any(k in _sum for k in _blocked_txt):',
        '        return "needs_platform"',
    ])
    jt = jt.replace(old3, new3, 1)
    j.write_bytes(jt.encode("utf-8"))
    py_compile.compile(str(j), doraise=True)
    print("judge.prefilter: prereq gate OK")
else:
    print("judge.prefilter already gated")
