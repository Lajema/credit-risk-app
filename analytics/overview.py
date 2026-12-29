"""
Portfolio overview metrics (page 1).

As-of reconstruction (needs repayments): for a date T,
  * an installment due on or before T is SETTLED if it was paid in full on or before T
    (paid date = due date + days_late); otherwise it is overdue by (T - due date) days
  * loan days-past-due (DPD) = worst overdue installment
  * estimated outstanding = loan amount x share of installments not yet settled
    (interest ignored; there is no balance column in this dataset)
  * on book = disbursed by T, not fully settled, and DPD <= WRITE_OFF_DPD
    (assumed policy: loans more than 180 days past due leave the book as written off)
Loans-only mode falls back to the lifetime days-late column and loan amount, and says so.
"""
import numpy as np
import pandas as pd

WRITE_OFF_DPD = 180
MIN_BOOK_LOANS = 100

DEFINITIONS = {
    "book": "Estimated outstanding principal on loans disbursed by the as-of date, not fully repaid, and not "
            "more than 180 days past due (assumed write-off policy). Estimate = loan amount x share of "
            "installments still unsettled; interest is ignored.",
    "par30": "Share of estimated outstanding principal on loans at least 30 days past due as of the date. "
             "Days past due = age of the oldest unsettled installment.",
    "par90": "Same as PAR30 with a 90-day threshold.",
    "default": "Share of matured loans (maturity on or before the as-of date) flagged default_90 in the file "
               "(ever 90+ days late). The flag is taken as given, not re-derived for the as-of date.",
    "writeoff": "Share of matured loans flagged written_off in the file.",
    "collection": "Of installments that fell due in the 90 days before the as-of date, the share of amount "
                  "settled in full by that date. Installments due in the last few days count as unsettled.",
}


def _empty():
    return {"par30": None, "par90": None, "book": 0.0, "book_count": 0, "default_rate": None,
            "writeoff_rate": None, "collection_rate": None}


def snapshot(L, R, T):
    """KPIs and the on-book loan frame as of date T. L, R are already filtered."""
    T = pd.Timestamp(T)
    disb = L[L.disbursement_date <= T]
    out = _empty()
    if disb.empty:
        return out, disb.iloc[0:0].assign(dpd=0.0, outstanding=0.0)
    D = disb.set_index("loan_id").copy()

    if R is not None:
        r = R[R.due_date <= T]
        settled = (r.paid_full & (r.paid_date <= T)).to_numpy()
        dpd_inst = np.where(settled, 0, (T - r.due_date).dt.days.to_numpy())
        r = r.assign(dpd=dpd_inst, settled=settled)
        g = r.groupby("loan_id")
        D["dpd"] = g.dpd.max().reindex(D.index).fillna(0)
        n_paid = g.settled.sum().reindex(D.index).fillna(0)
        D["outstanding"] = D.loan_amount * ((D.term - n_paid) / D.term).clip(0, 1)
        closed = n_paid >= D.term
        book = D[~closed & (D.dpd <= WRITE_OFF_DPD)]
        w = r[(r.due_date > T - pd.Timedelta(days=90))]
        if w.amount_due.sum() > 0:
            out["collection_rate"] = float(w.loc[w.settled, "amount_due"].sum() / w.amount_due.sum())
    else:
        D["dpd"] = D["max_days_late"].fillna(0) if "max_days_late" in D else 0.0
        D["outstanding"] = D.loan_amount
        live = D.maturity_date > T
        recent_bad = (D.get("default_90", 0) == 1) & (D.maturity_date > T - pd.Timedelta(days=WRITE_OFF_DPD))
        book = D[live | recent_bad]

    tot = book.outstanding.sum()
    out["book"], out["book_count"] = float(tot), int(len(book))
    if tot > 0:
        out["par30"] = float(book.loc[book.dpd >= 30, "outstanding"].sum() / tot)
        out["par90"] = float(book.loc[book.dpd >= 90, "outstanding"].sum() / tot)
    M = D[D.maturity_date <= T]
    if len(M) >= 50:
        if "default_90" in M:
            out["default_rate"] = float(M.default_90.mean())
        if "written_off" in M:
            out["writeoff_rate"] = float(M.written_off.mean())
    return out, book


def month_ends(start, end):
    idx = pd.date_range(start, end, freq="ME")
    return [d for d in idx if d <= end]


def trend_series(L, R, T):
    """Monthly PAR30/PAR90 (full mode) or default rate by disbursement quarter (loans-only)."""
    if R is None:
        m = L[(L.maturity_date <= T)]
        if "default_90" not in m or m.empty:
            return {"kind": "none", "points": []}
        q = m.assign(q=m.disbursement_date.dt.to_period("Q").astype(str)).groupby("q").default_90.agg(["mean", "size"])
        q = q[q["size"] >= 50]
        return {"kind": "vintage_default",
                "note": "Without repayment history PAR cannot be rebuilt for past dates, so this shows default rate "
                        "by disbursement quarter instead.",
                "points": [{"label": i, "default_rate": float(r["mean"]), "loans": int(r["size"])} for i, r in q.iterrows()]}
    start = L.disbursement_date.min() + pd.DateOffset(months=3)
    dates = month_ends(start, T)
    if not dates or dates[-1] < T:
        dates.append(T)
    pts = []
    for d in dates:
        s, _ = snapshot(L, R, d)
        if s["book_count"] >= MIN_BOOK_LOANS and s["par30"] is not None:
            pts.append({"label": f"{d:%b %Y}", "par30": s["par30"], "par90": s["par90"], "book": s["book"]})
    return {"kind": "par", "points": pts}


def vintage_curves(L, R, T, max_k=12, min_loans=150):
    if R is None:
        return None
    r = R[R.due_date <= T].merge(L[["loan_id", "disbursement_date"]], on="loan_id")
    r = r.sort_values(["loan_id", "installment_no"])
    r["late30"] = (r.days_late >= 30).astype(int)
    r["ever"] = r.groupby("loan_id").late30.cummax()
    r["vintage"] = r.disbursement_date.dt.to_period("Q").astype(str)
    g = r.groupby(["vintage", "installment_no"]).ever.agg(["mean", "size"]).reset_index()
    g = g[(g["size"] >= min_loans) & (g.installment_no <= max_k)]
    series = []
    for v, part in g.groupby("vintage"):
        vals = {int(k): float(m) for k, m in zip(part.installment_no, part["mean"])}
        series.append({"vintage": v, "values": [vals.get(k) for k in range(1, max_k + 1)]})
    return {"x": list(range(1, max_k + 1)), "series": series}


def segment_risk(book, dims=("sector", "country", "branch", "loan_cycle"), min_loans=30):
    out = {}
    tot = book.outstanding.sum()
    par_amt = book.loc[book.dpd >= 30, "outstanding"].sum()
    for dim in dims:
        if dim not in book.columns or book[dim].nunique() < 2:
            continue
        rows = []
        for seg, part in book.groupby(dim):
            if len(part) < min_loans or part.outstanding.sum() <= 0:
                continue
            amt = part.outstanding.sum()
            p = part.loc[part.dpd >= 30, "outstanding"].sum()
            rows.append({"segment": str(seg), "loans": int(len(part)), "par30": float(p / amt),
                         "share_of_book": float(amt / tot),
                         "share_of_par30": float(p / par_amt) if par_amt > 0 else 0.0})
        if rows:
            out[dim] = sorted(rows, key=lambda r: -r["par30"])
    return out


def build_insights(cur, prev3, segs, vint, limits):
    notes = []
    add = lambda text, sev, chart: notes.append({"text": text, "severity": sev, "chart": chart})
    if cur["par30"] is None:
        return notes
    for key, lim in (("par30", limits["par30"]), ("par90", limits["par90"])):
        v = cur[key]
        if v is not None and v > lim:
            add(f"{key.upper()} is {v:.1%}, above your {lim:.0%} limit.", "high", "kpis")
    if prev3 and prev3.get("par30") is not None:
        d = (cur["par30"] - prev3["par30"]) * 100
        if abs(d) >= 0.5:
            word = "rose" if d > 0 else "fell"
            add(f"PAR30 {word} {abs(d):.1f} points in 3 months ({prev3['par30']:.1%} to {cur['par30']:.1%}).",
                "high" if d > 1.5 else ("medium" if d > 0 else "info"), "trend")
    cands = []
    for dim, rows in segs.items():
        for r in rows:
            if r["share_of_par30"] >= 0.15 and r["share_of_book"] > 0 and r["share_of_par30"] / r["share_of_book"] >= 1.3:
                cands.append((r["share_of_par30"] / r["share_of_book"], dim, r))
    for _, dim, r in sorted(cands, key=lambda x: -x[0])[:2]:
        label = dim.replace("_", " ")
        add(f"{label.title()} '{r['segment']}' holds {r['share_of_par30']:.0%} of 30+ day exposure but "
            f"{r['share_of_book']:.0%} of the book (its PAR30 is {r['par30']:.1%}).", "medium", "segments")
    if vint and len(vint["series"]) >= 2:
        k = 5  # index for installment 6
        usable = [(s["vintage"], s["values"][k]) for s in vint["series"] if s["values"][k] is not None]
        if len(usable) >= 2:
            (v_old, a), (v_new, b) = usable[0], usable[-1]
            if b > a * 1.25 and (b - a) >= 0.01:
                add(f"Loans disbursed {v_new} are worse than {v_old} at installment 6 "
                    f"({b:.1%} vs {a:.1%} ever 30+ days late).", "medium", "vintage")
            elif b < a * 0.8 and (a - b) >= 0.01:
                add(f"Loans disbursed {v_new} are performing better than {v_old} at installment 6 "
                    f"({b:.1%} vs {a:.1%}).", "info", "vintage")
    if prev3 and cur.get("collection_rate") is not None and prev3.get("collection_rate") is not None:
        d = (cur["collection_rate"] - prev3["collection_rate"]) * 100
        if d <= -2:
            add(f"Collection rate dropped {abs(d):.1f} points in 3 months to {cur['collection_rate']:.1%}.", "medium", "kpis")
    return notes


def _status(v, limit):
    if v is None:
        return None
    return "bad" if v > limit else ("warn" if v > 0.8 * limit else "ok")


def kpi_cards(cur, prev, limits, mode):
    proxy = mode != "full"
    def card(key, label, value, unit, prev_v, good, defn, status=None, proxy_note=None):
        delta = None if (value is None or prev_v is None) else value - prev_v
        return {"key": key, "label": label, "value": value, "unit": unit, "delta": delta, "good_direction": good,
                "status": status, "definition": defn, "proxy": proxy_note}
    pn = "Proxy: lifetime days late and full loan amount (no repayment history)." if proxy else None
    return [
        card("book", "Portfolio on book", cur["book"], "money", prev["book"], "up", DEFINITIONS["book"],
             proxy_note=("Proxy: full loan amount (no repayment history)." if proxy else None)),
        card("par30", "PAR30", cur["par30"], "pct", prev["par30"], "down", DEFINITIONS["par30"],
             _status(cur["par30"], limits["par30"]), pn),
        card("par90", "PAR90", cur["par90"], "pct", prev["par90"], "down", DEFINITIONS["par90"],
             _status(cur["par90"], limits["par90"]), pn),
        card("default", "Default rate (matured)", cur["default_rate"], "pct", prev["default_rate"], "down",
             DEFINITIONS["default"]),
        card("writeoff", "Write-off rate (matured)", cur["writeoff_rate"], "pct", prev["writeoff_rate"], "down",
             DEFINITIONS["writeoff"]),
        card("collection", "Collection rate (90 days)", cur["collection_rate"], "pct", prev["collection_rate"], "up",
             DEFINITIONS["collection"], proxy_note=("Needs repayment history." if proxy else None)),
    ]


def overview(tables, filters, as_of, limits):
    L, R = tables["loans"], tables["repay"]
    for col, vals in filters.items():
        if vals:
            L = L[L[col].isin(vals)]
    if R is not None:
        R = R[R.loan_id.isin(L.loan_id)]
    T = pd.Timestamp(as_of)
    if L.empty:
        return {"empty": True}
    cur, book = snapshot(L, R, T)
    prev, _ = snapshot(L, R, T - pd.DateOffset(months=1))
    prev3, _ = snapshot(L, R, T - pd.DateOffset(months=3))
    segs = segment_risk(book) if cur["book_count"] else {}
    vint = vintage_curves(L, R, T)
    return {"empty": False, "mode": tables["mode"], "as_of": f"{T:%Y-%m-%d}", "limits": limits,
            "kpis": kpi_cards(cur, prev, limits, tables["mode"]),
            "trend": trend_series(L, R, T), "vintage": vint, "segments": segs,
            "insights": build_insights(cur, prev3, segs, vint, limits),
            "loans_in_view": int(len(L)), "assumptions": {"write_off_dpd": WRITE_OFF_DPD}}
