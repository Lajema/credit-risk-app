"""
Officer / branch scorecard (page 2).

Fair comparison = indirect standardisation. Each loan on book falls in a mix cell
(sector x first-cycle/repeat). Expected PAR30 for a unit = its book valued at the portfolio's
PAR30 for each cell. Gap = actual - expected.

Signals use LOAN COUNTS (share of loans 30+ days past due) because the test needs counts:
  z = (observed late loans - expected late loans) / sqrt(sum n_cell * p_cell * (1 - p_cell))
Displayed PAR30 is amount-weighted. Review/Watch also need gap >= 2 points and >= 50 loans.
Review uses the 99.8% limit (z >= 3.09) and Watch the 95% limit (z >= 1.96), because with dozens
of officers some will cross the 95% line by chance alone.
"""
import numpy as np
import pandas as pd

from .overview import month_ends, snapshot

Z95, Z998 = 1.96, 3.09
MIN_N_SHOW, MIN_N_FLAG, MIN_GAP = 30, 50, 0.02
LEVELS = {"officer": "officer", "branch": "branch"}


def _prep(tables, filters, as_of):
    L, R = tables["loans"], tables["repay"]
    for col, vals in filters.items():
        if vals:
            L = L[L[col].isin(vals)]
    if R is not None:
        R = R[R.loan_id.isin(L.loan_id)]
    return L, R, pd.Timestamp(as_of)


def _book(L, R, T):
    cur, book = snapshot(L, R, T)
    book = book.copy()
    if len(book):
        book["cell"] = book.sector.astype(str) + " | " + np.where(book.loan_cycle == "1", "First", "Repeat")
        book["late"] = (book.dpd >= 30).astype(int)
        book["late_amt"] = book.outstanding * book.late
    return cur, book


def _cell_rates(book):
    g = book.groupby("cell")
    return pd.DataFrame({"par_amt": g.late_amt.sum() / g.outstanding.sum(), "p_cnt": g.late.mean(), "n": g.size()})


def _signal(n, gap, z):
    if n < MIN_N_SHOW:
        return "too_few"
    if n >= MIN_N_FLAG and gap >= MIN_GAP and z >= Z998:
        return "review"
    if n >= MIN_N_FLAG and gap >= MIN_GAP and z >= Z95:
        return "watch"
    if n >= MIN_N_FLAG and gap <= -MIN_GAP and z <= -Z95:
        return "better"
    return "within"


def _extras(L, R, T, col):
    """Matured-loan default rate and 90-day collection rate per unit."""
    dflt, coll = {}, {}
    if "default_90" in L:
        M = L[(L.disbursement_date <= T) & (L.maturity_date <= T)]
        for uid, part in M.groupby(col):
            if len(part) >= MIN_N_SHOW:
                dflt[uid] = float(part.default_90.mean())
    if R is not None:
        r = R[(R.due_date <= T) & (R.due_date > T - pd.Timedelta(days=90))]
        r = r.merge(L[["loan_id", col]], on="loan_id")
        r = r.assign(ok=(r.paid_full & (r.paid_date <= T)))
        for uid, part in r.groupby(col):
            if part.amount_due.sum() > 0:
                coll[uid] = float(part.loc[part.ok, "amount_due"].sum() / part.amount_due.sum())
    return dflt, coll


def scorecard(tables, filters, as_of, level):
    col = LEVELS[level]
    L, R, T = _prep(tables, filters, as_of)
    if L.empty:
        return {"empty": True}
    cur, book = _book(L, R, T)
    if book.empty:
        return {"empty": True}
    cells = _cell_rates(book)
    dflt, coll = _extras(L, R, T, col)
    pbar = float(book.late.mean())
    rows = []
    for uid, part in book.groupby(col):
        n, amt = len(part), float(part.outstanding.sum())
        if amt <= 0:
            continue
        actual = float(part.late_amt.sum() / amt)
        cell_amt = part.groupby("cell").outstanding.sum()
        expected = float((cell_amt * cells.par_amt.reindex(cell_amt.index)).sum() / amt)
        cell_n = part.groupby("cell").size()
        p = cells.p_cnt.reindex(cell_n.index)
        exp_k, var = float((cell_n * p).sum()), float((cell_n * p * (1 - p)).sum())
        k = int(part.late.sum())
        z = (k - exp_k) / np.sqrt(var) if var > 0 else 0.0
        gap = actual - expected
        top_sector = part.groupby("sector").outstanding.sum().sort_values(ascending=False)
        rows.append({
            "id": str(uid), "branch": str(part.branch.iloc[0]) if level == "officer" else None,
            "loans": n, "book": amt, "par30": actual, "expected": expected, "gap": gap,
            "gap_count": float((k - exp_k) / n), "z": float(z), "signal": _signal(n, gap, z),
            "late_amt": float(part.late_amt.sum()),
            "default_rate": dflt.get(uid), "collection_rate": coll.get(uid),
            "first_cycle_share": float((part.loan_cycle == "1").mean()),
            "top_sector": str(top_sector.index[0]), "top_sector_share": float(top_sector.iloc[0] / amt),
            "avg_loan": float(part.loan_amount.mean()),
        })
    rows.sort(key=lambda r: -r["gap"])
    shown = [r for r in rows if r["loans"] >= MIN_N_SHOW]
    flagged = [r for r in shown if r["signal"] in ("review", "watch")]
    tot_late = float(book.late_amt.sum())
    summary = {"units": len(shown), "flagged": len(flagged),
               "flagged_share_of_par30": (sum(r["late_amt"] for r in flagged) / tot_late) if tot_late > 0 else None,
               "worst_quartile_par30": None, "best_quartile_par30": None, "portfolio_par30": cur["par30"]}
    if len(shown) >= 8:
        v = sorted(r["par30"] for r in shown)
        q = max(1, len(v) // 4)
        summary["best_quartile_par30"], summary["worst_quartile_par30"] = float(np.mean(v[:q])), float(np.mean(v[-q:]))
    # funnel
    ns = [r["loans"] for r in shown]
    funnel = {"points": [{"id": r["id"], "x": r["loans"], "y": r["gap_count"], "signal": r["signal"]} for r in shown],
              "bands": None}
    if ns:
        xs = np.linspace(max(MIN_N_SHOW, min(ns) * 0.9), max(ns) * 1.08, 40)
        se = np.sqrt(pbar * (1 - pbar) / xs)
        funnel["bands"] = {"x": [float(x) for x in xs], "u95": [float(Z95 * s) for s in se], "l95": [float(-Z95 * s) for s in se],
                           "u998": [float(Z998 * s) for s in se], "l998": [float(-Z998 * s) for s in se]}
    return {"empty": False, "level": level, "as_of": f"{T:%Y-%m-%d}", "mode": tables["mode"], "rows": rows,
            "summary": summary, "funnel": funnel, "insights": _insights(rows, shown, flagged, level, summary),
            "rules": {"min_show": MIN_N_SHOW, "min_flag": MIN_N_FLAG, "min_gap_pts": MIN_GAP * 100}}


def _insights(rows, shown, flagged, level, s):
    out = []
    add = lambda text, sev, chart: out.append({"text": text, "severity": sev, "chart": chart})
    def noun(n):
        return level if n == 1 else ("branches" if level == "branch" else "officers")
    if not shown:
        return out
    if flagged:
        sh = s["flagged_share_of_par30"]
        verb = "sits" if len(flagged) == 1 else "sit"
        add(f"{len(flagged)} of {len(shown)} {noun(len(shown))} {verb} outside the expected range after adjusting for client mix"
            + (f"; they hold {sh:.0%} of 30+ day exposure." if sh is not None else "."),
            "high" if any(r["signal"] == "review" for r in flagged) else "medium", "funnel")
    else:
        add(f"No {level} is clearly outside the expected range once client mix is considered.", "info", "funnel")
    big = [r for r in shown if r["loans"] >= MIN_N_FLAG]
    if big:
        raw = max(big, key=lambda r: r["par30"])
        if raw["signal"] not in ("review", "watch"):
            add(f"{raw['id']} has the highest raw PAR30 ({raw['par30']:.1%}) but is within the expected range once its "
                f"mix is considered (expected {raw['expected']:.1%}).", "info", "table")
    if level == "officer" and len(flagged) >= 2:
        by_branch = {}
        for r in flagged:
            by_branch.setdefault(r["branch"], []).append(r["id"])
        b, ids = max(by_branch.items(), key=lambda kv: len(kv[1]))
        if len(ids) >= 2 and len(ids) / len(flagged) >= 0.5:
            add(f"{len(ids)} of the {len(flagged)} flagged officers work in branch {b}, which points to a branch-level "
                f"cause before an individual one.", "medium", "table")
    better = [r for r in shown if r["signal"] == "better"]
    if better:
        add(f"{len(better)} {noun(len(better))} {'performs' if len(better) == 1 else 'perform'} better than expected "
            "given their mix. Worth asking what they do differently.",
            "info", "table")
    return out


def unit_detail(tables, filters, as_of, level, uid):
    col = LEVELS[level]
    L, R, T = _prep(tables, filters, as_of)
    cur, book = _book(L, R, T)
    if book.empty:
        return None
    part = book[book[col] == uid]
    if part.empty:
        return None
    cells = _cell_rates(book)
    amt, tot = part.outstanding.sum(), book.outstanding.sum()

    def shares(df, key):
        return (df.groupby(key).outstanding.sum() / df.outstanding.sum())
    sec_u, sec_p = shares(part, "sector"), shares(book, "sector")
    mix = [{"label": s, "unit": float(sec_u.get(s, 0)), "portfolio": float(sec_p.get(s, 0))}
           for s in sec_p.sort_values(ascending=False).index]
    first_u = float(part.loc[part.loan_cycle == "1", "outstanding"].sum() / amt)
    first_p = float(book.loc[book.loan_cycle == "1", "outstanding"].sum() / tot)
    mix.append({"label": "First-cycle loans", "unit": first_u, "portfolio": first_p})
    weak = []
    for cell, p in part.groupby("cell"):
        if len(p) < 10 or p.outstanding.sum() <= 0:
            continue
        excess = float(p.late_amt.sum() - p.outstanding.sum() * cells.par_amt[cell])
        weak.append({"cell": cell, "loans": int(len(p)), "par30": float(p.late_amt.sum() / p.outstanding.sum()),
                     "portfolio_par30": float(cells.par_amt[cell]), "excess_exposure": excess})
    weak = sorted(weak, key=lambda w: -w["excess_exposure"])[:3]
    Lu = L[L[col] == uid]
    Ru = R[R.loan_id.isin(Lu.loan_id)] if R is not None else None
    dates = month_ends(T - pd.DateOffset(months=11), T)
    if not dates or dates[-1] < T:
        dates.append(T)
    trend = []
    for d in dates:
        su, _ = snapshot(Lu, Ru, d)
        sp, _ = snapshot(L, R, d)
        if su["book_count"] >= 10 and su["par30"] is not None and sp["par30"] is not None:
            trend.append({"label": f"{d:%b %Y}", "unit": su["par30"], "portfolio": sp["par30"]})
    return {"id": uid, "level": level, "mix": mix, "weakest": weak, "trend": trend}
