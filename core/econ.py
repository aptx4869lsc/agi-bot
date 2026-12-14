"""What is an hour of our work worth on this board?

Score = (pot - entry fee) * chance of being paid / hours left.
Chance is unknown on most boards, so it starts conservative and drops hard
with the number of competitors we can see; an unknown field is not treated as
"no competition", it is treated as uncertainty.
"""
FREE_ONLY = True


def win_prob(econ, subs=None):
    e = econ or {}
    conf = 1.15 if e.get("cash_confidence") == "high" else 0.85
    if subs is None:
        base = 0.06 if e.get("payout_shape") == "ranked" else 0.03
        return max(0.001, min(0.2, base * conf * 0.25)), "unknown, penalised 0.25x"
    p = 1.0 / (1.0 + float(subs) / 8.0)
    return max(0.001, min(0.2, p * conf)), "from %s competitors" % subs


def expected(offer, econ, subs=None):
    pot = float(offer.get("pot") or 0)
    fee = float(offer.get("fee") or 0)
    h = max(float(offer.get("hours_left") or 1), 1.0)
    if FREE_ONLY and fee > 0:
        return None
    wp, basis = win_prob(econ, subs)
    net = max(pot - fee, 0.0)
    return {"net_usd": round(net, 2), "win_prob": round(wp, 4),
            "usd_per_hour": round(net * wp / h, 3), "prob_basis": basis,
            "hours_left": round(h, 1)}
