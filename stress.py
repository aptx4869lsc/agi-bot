# -*- coding: utf-8 -*-
"""Adversarial tests for the entry gates. Each case mutates a copy of the built
output and asserts whether the local seven-row audit should accept or refuse it."""
import copy, glob, hashlib, json, pathlib, shutil, sys
sys.path.insert(0, r"D:\makefun-bot")
import audit

BUILD = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\audit_out")
SNAP = sorted(glob.glob(r"D:\makefun-bot\kit191\**\snapshot.json", recursive=True))[0]
TMP = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\stress_tmp")


def load_rows(d):
    b = d / "board.json"
    data = json.loads(b.read_text(encoding="utf-8"))
    return data, (data["rows"] if isinstance(data, dict) else data)


def save_rows(d, data, rows):
    b = d / "board.json"
    if isinstance(data, dict):
        data = dict(data); data["rows"] = rows
    else:
        data = rows
    b.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def fresh_copy():
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.copytree(BUILD, TMP)
    return TMP


CASES = []


def case(name, expect_ok, mutate):
    CASES.append((name, expect_ok, mutate))


def m_drop_watch(d):
    data, rows = load_rows(d)
    snap = json.loads(pathlib.Path(SNAP).read_text(encoding="utf-8"))
    wl = set(snap["watchlist"])
    keep = [r for r in rows if r["slug"] not in wl] + [r for r in rows if r["slug"] in wl][:-1]
    save_rows(d, data, keep)


def m_dup_rank(d):
    data, rows = load_rows(d)
    rows[1] = dict(rows[1]); rows[1]["rank"] = rows[0]["rank"]
    save_rows(d, data, rows)


def m_all_equal(d):
    data, rows = load_rows(d)
    v = rows[0]["implied_value_usd"]
    save_rows(d, data, [dict(r, implied_value_usd=v) for r in rows])


def m_farm2(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["farm_steps"] = rows[0]["farm_steps"][:2]
    save_rows(d, data, rows)


def m_farm13(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["farm_steps"] = (rows[0]["farm_steps"] * 3)[:13]
    save_rows(d, data, rows)


def m_name_empty(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["name"] = ""
    save_rows(d, data, rows)


def m_bad_slug(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["slug"] = "slug-not-in-snapshot-xyz"
    save_rows(d, data, rows)


def m_rows99(d):
    data, rows = load_rows(d)
    save_rows(d, data, rows[:99])


def m_rows4001(d):
    data, rows = load_rows(d)
    big = []
    for i in range(4001):
        r = dict(rows[i % len(rows)]); r["rank"] = i + 1
        r["implied_value_usd"] = max(1, 10 ** 13 - i)
        big.append(r)
    save_rows(d, data, big)


def m_float(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["implied_value_usd"] = 12.5
    save_rows(d, data, rows)


def m_toobig(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["implied_value_usd"] = 10 ** 15
    save_rows(d, data, rows)


def m_http(d):
    p = d / "dashboard" / "app.css"
    p.write_text(p.read_text(encoding="utf-8") + "\n@import url(https://evil.example/x.css);\n", encoding="utf-8")


def m_two_shots(d):
    for p in sorted((d / "screenshots").glob("*.png"))[2:]:
        p.unlink()


def m_five_shots(d):
    src = sorted((d / "screenshots").glob("*.png"))[0]
    shutil.copy(src, d / "screenshots" / "5-extra.png")


def m_heavy_shot(d):
    p = sorted((d / "screenshots").glob("*.png"))[0]
    p.write_bytes(p.read_bytes() + b"\0" * (600 * 1024))


def m_small_shot(d):
    import struct, zlib
    p = sorted((d / "screenshots").glob("*.png"))[0]
    w, h = 1200, 700
    raw = b"\0" + b"\x20\x30\x40" * w
    data = b"\x89PNG\r\n\x1a\n"
    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xffffffff)
    data += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(raw * h)) + chunk(b"IEND", b"")
    p.write_bytes(data)


def m_unicode_name(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["name"] = "🚀 Rocket 协议 <b>x</b>"
    save_rows(d, data, rows)


def m_cap_break(d):
    data, rows = load_rows(d)
    rows[0] = dict(rows[0]); rows[0]["implied_value_usd"] = int(rows[0]["tvl_usd"] * 3.5)
    save_rows(d, data, rows)


case("baseline", True, lambda d: None)
case("watchlist-cover-loss", False, m_drop_watch)
case("duplicate-rank", False, m_dup_rank)
case("all-equal-value", False, m_all_equal)
case("farm-steps-2", False, m_farm2)
case("farm-steps-13", False, m_farm13)
case("empty-name", False, m_name_empty)
case("slug-not-in-snapshot", False, m_bad_slug)
case("rows-99", False, m_rows99)
case("rows-4001", False, m_rows4001)
case("float-value", False, m_float)
case("value-1e15", False, m_toobig)
case("dashboard-http-link", False, m_http)
case("two-screenshots", False, m_two_shots)
case("five-screenshots", False, m_five_shots)
case("shot-over-512k", False, m_heavy_shot)
case("shot-under-800px", False, m_small_shot)
case("unicode-name", True, m_unicode_name)
case("value-3.5x-tvl", False, m_cap_break)


def run_all():
    rows_out = []
    for name, expect, mutate in CASES:
        d = fresh_copy()
        try:
            mutate(d)
        except Exception as e:
            rows_out.append((name, expect, "MUTATE_ERR %s" % str(e)[:60]))
            continue
        res = audit.audit(d, SNAP)
        got = bool(res.get("ok"))
        bad = [r for r in res.get("rows", []) if r[1] != "ok"]
        verdict = "n/a" if expect is None else ("PASS" if got == expect else "FAIL")
        rows_out.append((name, expect, got, verdict, bad[:2]))
    return rows_out


def determinism():
    a = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\det_a")
    b = pathlib.Path(r"D:\makefun-bot\work\token-radar-01\det_b")
    audit.build(BUILD.parent / "entry", SNAP, a)
    audit.build(BUILD.parent / "entry", SNAP, b)
    out = {}
    for f in ("board.json", "data.js", "dossier.json"):
        ha = hashlib.sha256((a / f).read_bytes()).hexdigest()
        hb = hashlib.sha256((b / f).read_bytes()).hexdigest()
        out[f] = ha == hb
    return out


if __name__ == "__main__":
    for r in run_all():
        print(r)
    print("DETERMINISM", determinism())
