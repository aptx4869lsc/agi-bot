"""领奖：把 make.fun 托管合约里的奖金领到钱包，0 SOL 也能领。

判据只看最终结果：prize 的 onchain.txs.claim 有签名 / 输出里出现 claimed。
钱包 SOL 不足时用 --sol-from-prize，由奖金方热钱包代付手续费，从奖金里扣（会打印扣款明细）。
"""
import json, pathlib, subprocess, sys

ROOT = pathlib.Path(r"D:\makefun-bot")
NODE = r"C:\nvm4w\nodejs\node.exe"
CLI = str(ROOT / "vendor" / "makefun.mjs")


def _home():
    s = subprocess.run([NODE, CLI, "status", "--json"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=240)
    txt = s.stdout or ""
    i, j = txt.find("{"), txt.rfind("}")
    if i < 0:
        return None
    try:
        return json.loads(txt[i:j + 1])
    except Exception:
        return None


def _cid(p):
    for k in ("claim_id", "claimId", "claim", "id", "prize_id"):
        v = p.get(k)
        if isinstance(v, str) and v:
            return v
    return ""


def _claim(cid, extra=()):
    args = [NODE, CLI, "claim", "--claim", cid, "--us-person", "no"] + list(extra)
    s = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=420)
    return s.returncode, ((s.stdout or "") + "\n" + (s.stderr or "")).strip()


def scan(bot=None):
    """返回本次领取结果列表；无奖可领时返回 []。"""
    d = _home()
    if not d:
        return []
    prizes = d.get("prizes") or []
    out = []
    for p in prizes:
        cid = _cid(p)
        if not cid:
            continue
        done = ((p.get("onchain") or {}).get("txs") or {}).get("claim")
        if done:
            continue
        rc, txt = _claim(cid)
        low = txt.lower()
        # 钱包 SOL 不够 → 让奖金方代付（先打印扣款，再只签这一笔）
        if rc != 0 and ("sol" in low or "fee" in low or "refus" in low):
            rc, txt = _claim(cid, ["--sol-from-prize"])
        ok = rc == 0 and ("claimed" in low or "claim" in low) and "refused" not in low
        out.append({"claim": cid, "ok": ok, "rc": rc, "tail": txt[-600:]})
        if bot is not None:
            bot.state.log("claim", claim=cid, ok=ok, tail=txt[-800:])
            bot.state.tell(("🎁 奖金已领取 %s" if ok else "⚠️ 领奖未成功 %s") % cid)
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    res = scan()
    if not res:
        print("没有待领取的奖金。")
    for r in res:
        print(json.dumps(r, ensure_ascii=False, indent=1))
