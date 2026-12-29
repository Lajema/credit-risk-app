"""
Action queue (page 3). Needs repayment history.

Buckets
  serious : on book and 30+ days past due (as of the date)
  late    : 1-29 days past due
  early   : on time today, but among the highest predicted risk of reaching 30+ days past due within 60 days

Early-warning model: LightGBM, with a logistic regression as the benchmark (the page reports both). Reasons come from
the model's own per-feature contributions (SHAP values via LightGBM's pred_contrib). Trained on monthly point-in-time
snapshots: for each past month-end the features only use what was known on that date; the label is whether the loan
is 30+ days past due 60 days later. Training only uses snapshots whose label window ended before the as-of date; the
backtest uses the most recent labelled months, with a 60-day gap so no training label overlaps a test snapshot.
Gender, refugee status and country are never features; they are used only to audit the flags.
"""
import threading

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .overview import WRITE_OFF_DPD, month_ends

HORIZON = pd.Timedelta(days=60)
EARLY_TOP_SHARE, EARLY_MIN_LIFT, TOP_N_CHECK = 0.08, 1.5, 50
NUM = ["dpd_now", "n_late_last3", "max_late_last3", "last_inst_late", "paid_ratio_last3",
       "term_progress", "cycle_num", "loan_amount", "term", "rate"]
CAT = ["sector", "loan_type"]
BUCKETS = {"serious": "Seriously late", "late": "Late now", "early": "Early warning"}
_LOCK = threading.Lock()


# ----------------------------------------------------------------------------- state
def prepare(tables):
    """Static loan attributes and a sorted repayment table (cached on the tables dict)."""
    if "_aq" in tables:
        return tables["_aq"]
    L = tables["loans"].set_index("loan_id")
    st = pd.DataFrame(index=L.index)
    st["client_id"] = L["client_id"] if "client_id" in L else ""
    for c in ("officer", "branch", "country", "sector"):
        st[c] = L[c]
    st["loan_amount"], st["term"] = L.loan_amount, L.term
    rate = L["annual_interest_rate"] if "annual_interest_rate" in L else pd.Series(np.nan, index=L.index)
    st["rate"] = rate.fillna(rate.median() if rate.notna().any() else 0.25)
    st["cycle_num"] = pd.to_numeric(L.loan_cycle, errors="coerce").fillna(1)
    st["loan_type"] = L["loan_type"].fillna("Unknown") if "loan_type" in L else "Unknown"
    st["disbursement_date"] = L.disbursement_date
    for c in ("gender", "refugee_flag"):
        if c in L:
            st[c] = L[c]
    R = tables["repay"].sort_values(["loan_id", "installment_no"]).reset_index(drop=True)
    tables["_aq"] = (st, R)
    return tables["_aq"]


def _inst_state(R, T):
    r = R[R.due_date <= T]
    settled = (r.paid_full & (r.paid_date <= T)).to_numpy()
    late = np.where(settled, r.days_late.clip(lower=0).to_numpy(), (T - r.due_date).dt.days.to_numpy())
    return r.assign(settled=settled, late_i=late, dpd_i=np.where(settled, 0, late))


def build_state(static, R, T):
    r = _inst_state(R, T)
    g = r.groupby("loan_id")
    st = pd.DataFrame({"n_due": g.size(), "n_settled": g.settled.sum(), "dpd_now": g.dpd_i.max(),
                       "last_inst_late": g.late_i.last()})
    l3 = r.groupby("loan_id").tail(3)
    l3 = l3.assign(lf=(l3.late_i > 0).astype(int), ds=l3.amount_due * l3.settled)
    g3 = l3.groupby("loan_id")
    st["n_late_last3"], st["max_late_last3"] = g3.lf.sum(), g3.late_i.max()
    st["paid_ratio_last3"] = g3.ds.sum() / g3.amount_due.sum()
    S = static[static.disbursement_date <= T].join(st)
    for c in ("n_due", "n_settled", "dpd_now", "last_inst_late", "n_late_last3", "max_late_last3"):
        S[c] = S[c].fillna(0)
    S["paid_ratio_last3"] = S.paid_ratio_last3.fillna(1.0)
    S["term_progress"] = (S.n_due / S.term).clip(0, 1)
    S["outstanding"] = S.loan_amount * ((S.term - S.n_settled) / S.term).clip(0, 1)
    S["on_book"] = (S.n_settled < S.term) & (S.dpd_now <= WRITE_OFF_DPD)
    return S, r


def _dpd_at(R, T):
    return _inst_state(R, T).groupby("loan_id").dpd_i.max()


# ----------------------------------------------------------------------------- panel + model
def get_panel(tables):
    with _LOCK:
        if "_panel" in tables:
            return tables["_panel"]
        static, R = prepare(tables)
        t_max = R.due_date.max()
        start = static.disbursement_date.min() + pd.DateOffset(months=9)
        frames = []
        for d in month_ends(start, t_max - HORIZON):
            S, _ = build_state(static, R, d)
            S = S[S.on_book & (S.dpd_now < 30)].copy()
            if len(S) < 200:
                continue
            dH = _dpd_at(R, d + HORIZON)
            S["y"] = (dH.reindex(S.index).fillna(0) >= 30).astype(int)
            S["date"] = d
            frames.append(S)
        tables["_panel"] = pd.concat(frames).rename_axis("loan_id").reset_index()  # unique row index
        return tables["_panel"]


def _cats(tables):
    static, _ = prepare(tables)
    return {c: sorted(static[c].astype(str).unique().tolist()) for c in CAT}


def _X(df, cats):
    X = df[NUM + CAT].copy()
    for c in CAT:
        X[c] = pd.Categorical(X[c].astype(str), categories=cats[c])
    return X


def _fit_gbm(X, y):
    return lgb.LGBMClassifier(n_estimators=250, learning_rate=0.04, num_leaves=15, min_child_samples=50, subsample=0.8,
                              subsample_freq=1, colsample_bytree=0.8, reg_lambda=2.0, random_state=42, verbose=-1).fit(X, y)


def _fit_lr(df, y):
    pre = ColumnTransformer([("num", StandardScaler(), NUM),
                             ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT)])
    return Pipeline([("p", pre), ("m", LogisticRegression(C=0.5, max_iter=3000))]).fit(df[NUM + CAT], y)


def _score(model, df):
    return model["gbm"].predict_proba(_X(df, model["cats"]))[:, 1]


def _policy_flags(df, p, base):
    """Early-warning policy: per snapshot date, flag the top share of on-time loans, if lift is high enough."""
    flag = pd.Series(False, index=df.index)
    for d, part in df[df.dpd_now == 0].groupby("date"):
        ps = p.loc[part.index]
        cut = max(ps.quantile(1 - EARLY_TOP_SHARE), base * EARLY_MIN_LIFT)
        flag.loc[part.index] = ps >= cut
    return flag


def _evaluate(test, p_lr, p_gb, base):  # p_gb = the model in use, p_lr = benchmark
    out = {"test_rows": int(len(test)), "test_months": int(test.date.nunique()),
           "auc": float(roc_auc_score(test.y, p_gb)), "auc_benchmark": float(roc_auc_score(test.y, p_lr))}
    flag = _policy_flags(test, p_gb, base)
    t0 = test[test.dpd_now == 0]
    f0 = flag.loc[t0.index]
    pos = int(t0.y.sum())
    out.update(on_time_rows=int(len(t0)), base_rate=float(t0.y.mean()), flagged=int(f0.sum()),
               precision=float(t0.y[f0].mean()) if f0.sum() else None,
               recall=float(t0.y[f0].sum() / pos) if pos else None)
    out["lift"] = (out["precision"] / out["base_rate"]) if out["precision"] and out["base_rate"] else None
    top = [part.assign(p=p_gb.loc[part.index]).nlargest(TOP_N_CHECK, "p").y.sum() for _, part in t0.groupby("date")]
    out["top50_hits_per_month"] = float(np.mean(top)) if top else None
    q = pd.qcut(p_gb.rank(method="first"), 10, labels=False)
    cal = pd.DataFrame({"p": p_gb, "y": test.y, "q": q}).groupby("q").agg(predicted=("p", "mean"), actual=("y", "mean"), n=("y", "size"))
    out["calibration"] = [{"decile": int(i) + 1, "predicted": float(r.predicted), "actual": float(r.actual), "n": int(r.n)} for i, r in cal.iterrows()]
    fair = []
    for col in ("gender", "refugee_flag", "country"):
        if col not in t0:
            continue
        for val, part in t0.groupby(col):
            if len(part) < 300:
                continue
            fp = f0.loc[part.index]
            ps = int(part.y.sum())
            fair.append({"attribute": col, "group": str(val), "rows": int(len(part)), "actual_rate": float(part.y.mean()),
                         "flag_rate": float(fp.mean()), "precision": float(part.y[fp].mean()) if fp.sum() else None,
                         "recall": float(part.y[fp].sum() / ps) if ps else None})
    out["fairness"] = fair
    return out


def get_model(tables, A):
    cache = tables.setdefault("_models", {})
    key = f"{A:%Y-%m-%d}"
    if key in cache:
        return cache[key]
    panel = get_panel(tables)
    labelled = [d for d in sorted(pd.to_datetime(panel.date.unique())) if d <= A - HORIZON]
    if len(labelled) < 12:
        cache[key] = None
        return None
    cats = _cats(tables)
    allrows = panel[panel.date.isin(labelled)]
    final = _fit_gbm(_X(allrows, cats), allrows.y)
    test_dates = labelled[-4:]
    train_dates = [d for d in labelled if d <= test_dates[0] - HORIZON]
    evaluation = None
    if len(train_dates) >= 6:
        tr, te = panel[panel.date.isin(train_dates)], panel[panel.date.isin(test_dates)]
        gb, lr = _fit_gbm(_X(tr, cats), tr.y), _fit_lr(tr, tr.y)
        p_gb = pd.Series(gb.predict_proba(_X(te, cats))[:, 1], index=te.index)
        p_lr = pd.Series(lr.predict_proba(te[NUM + CAT])[:, 1], index=te.index)
        evaluation = _evaluate(te, p_lr, p_gb, float(tr.y.mean()))
        evaluation.update(train_through=f"{train_dates[-1]:%b %Y}", test_from=f"{test_dates[0]:%b %Y}", test_to=f"{test_dates[-1]:%b %Y}")
    cache[key] = {"gbm": final, "cats": cats, "base_rate": float(allrows.y.mean()), "eval": evaluation, "as_of": key}
    return cache[key]


# ----------------------------------------------------------------------------- reasons + actions
def _reason(name, row):
    v = row.get(name)
    if name == "dpd_now":
        return f"{int(v)} days past due" if v > 0 else None
    if name == "n_late_last3":
        return (f"{int(v)} of the last 3 payments {'was' if v == 1 else 'were'} late") if v > 0 else None
    if name == "max_late_last3":
        return f"a recent payment was {int(v)} days late" if v > 0 else None
    if name == "last_inst_late":
        return f"last payment {int(v)} days late" if v > 0 else None
    if name == "paid_ratio_last3":
        return f"only {v:.0%} of recent installments fully paid" if v < 0.99 else None
    if name == "term_progress":
        return "still early in the loan term" if v < 0.4 else "late in the loan term"
    if name == "cycle_num":
        return "first-cycle loan" if v <= 1 else f"loan cycle {int(v)}"
    if name == "loan_amount":
        return f"larger loan (${v:,.0f})"
    if name == "term":
        return f"long term ({int(v)} months)"
    if name == "rate":
        return "higher interest rate"
    if name in CAT:
        return f"{name.replace('_', ' ')}: {row[name]}"
    return None


def reasons_for(model, rows, k=3):
    if rows.empty:
        return {}
    C = model["gbm"].predict(_X(rows, model["cats"]), pred_contrib=True)[:, :-1]
    names = NUM + CAT
    out = {}
    for i, (lid, row) in enumerate(rows.iterrows()):
        texts = []
        for j in np.argsort(-C[i]):
            if C[i][j] <= 0.1 or len(texts) >= k:
                break
            t = _reason(names[j], row)
            if t:
                texts.append(t)
        out[lid] = texts
    return out


def action_for(bucket, dpd, reasons):
    if bucket == "serious":
        if dpd >= 90:
            return "Escalate: restructure or recovery review this week"
        if dpd >= 60:
            return "Visit within 3 days; check restructure eligibility"
        return "Visit this week; agree a dated payment plan"
    if bucket == "late":
        return "Call within 2 days; confirm the cause and a payment date"
    if any("paid" in t or "payments" in t for t in reasons):
        return "Courtesy call before the next due date; ask about cash-flow"
    return "Courtesy call before the next due date"


# ----------------------------------------------------------------------------- queue
def action_queue(tables, filters, as_of, officer, bucket, capacity):
    static, R = prepare(tables)
    A = pd.Timestamp(as_of)
    S, r = build_state(static, R, A)
    book = S[S.on_book].copy()
    if book.empty:
        return {"empty": True}
    model = get_model(tables, A)
    book["p"] = np.where(book.dpd_now >= 30, 1.0, np.nan)
    if model is not None:
        live = book.dpd_now < 30
        book.loc[live, "p"] = _score(model, book.loc[live])
    book["bucket"] = np.select([book.dpd_now >= 30, book.dpd_now >= 1], ["serious", "late"], default="none")
    if model is not None:
        zero = book[(book.dpd_now == 0) & (book.outstanding >= 0.1 * book.loan_amount)]  # ignore nearly repaid loans
        if len(zero):
            cut = max(zero.p.quantile(1 - EARLY_TOP_SHARE), model["base_rate"] * EARLY_MIN_LIFT)
            book.loc[zero.index[zero.p >= cut], "bucket"] = "early"
    pool = book[book.bucket != "none"].copy()
    for col, vals in filters.items():
        if vals:
            pool = pool[pool[col].isin(vals)]
    officers = sorted(pool.officer.unique().tolist())
    if officer:
        pool = pool[pool.officer == officer]
    if bucket in BUCKETS:
        pool = pool[pool.bucket == bucket]
    if pool.empty:
        return {"empty": False, "rows": [], "officers": officers, "mode": "full", "model_ready": model is not None,
                "summary": _summary(pool, pool, 0), "as_of": f"{A:%Y-%m-%d}", "capacity": capacity,
                "rules": {"early_top_share": EARLY_TOP_SHARE, "early_min_lift": EARLY_MIN_LIFT, "horizon_days": 60}}
    d7 = _inst_state(R[R.loan_id.isin(pool.index)], A - pd.Timedelta(days=7)).groupby("loan_id").dpd_i.max()
    pool["dpd_7d"] = d7.reindex(pool.index).fillna(0)
    pool["expected"] = pool.p * pool.outstanding
    pool["brank"] = pool.bucket.map({"serious": 0, "late": 1, "early": 2})
    pool = pool.sort_values(["officer", "brank", "expected"], ascending=[True, True, False])
    chosen = pool.groupby("officer").head(capacity).sort_values(["brank", "expected"], ascending=[True, False])
    why = reasons_for(model, chosen[chosen.dpd_now < 30]) if model is not None else {}
    sub = r[r.loan_id.isin(chosen.index)].groupby("loan_id").tail(6)
    recent = sub.groupby("loan_id").late_i.apply(lambda s: [int(x) for x in s]).to_dict()
    rows = []
    for rank, (lid, x) in enumerate(chosen.iterrows(), 1):
        if x.dpd_now >= 30:
            rs = [f"{int(x.dpd_now)} days past due"] + ([f"{int(x.n_late_last3)} of the last 3 payments late"] if x.n_late_last3 else [])
        else:
            rs = why.get(lid, [])
            if x.dpd_now > 0:
                rs = [f"{int(x.dpd_now)} days past due"] + rs[:2]
        rows.append({"rank": rank, "loan_id": lid, "client_id": x.client_id, "officer": x.officer, "branch": x.branch,
                     "sector": x.sector, "bucket": x.bucket, "outstanding": float(x.outstanding), "dpd": int(x.dpd_now),
                     "dpd_change_7d": int(x.dpd_now - x.dpd_7d), "new_this_week": bool(x.dpd_7d == 0 and x.dpd_now > 0),
                     "risk": None if x.bucket == "serious" else float(x.p), "expected": float(x.expected),
                     "reasons": rs, "action": action_for(x.bucket, x.dpd_now, rs), "recent": recent.get(lid, [])})
    return {"empty": False, "mode": "full", "model_ready": model is not None, "as_of": f"{A:%Y-%m-%d}", "capacity": capacity,
            "officers": officers, "rows": rows, "summary": _summary(pool, chosen, int(((pool.dpd_7d == 0) & (pool.dpd_now > 0)).sum())),
            "rules": {"early_top_share": EARLY_TOP_SHARE, "early_min_lift": EARLY_MIN_LIFT, "horizon_days": 60}}


def _summary(pool, chosen, newly):
    def agg(df):
        return {k: {"loans": int((df.bucket == k).sum()), "exposure": float(df.loc[df.bucket == k, "outstanding"].sum())} for k in BUCKETS}
    return {"pool": agg(pool), "queue": agg(chosen), "queue_loans": int(len(chosen)), "pool_loans": int(len(pool)),
            "newly_late_this_week": newly}


# ----------------------------------------------------------------------------- detail + trust panel
def loan_detail(tables, as_of, loan_id):
    static, R = prepare(tables)
    A = pd.Timestamp(as_of)
    if loan_id not in static.index or static.loc[loan_id, "disbursement_date"] > A:
        return None
    S, r = build_state(static.loc[[loan_id]], R[R.loan_id == loan_id], A)
    x = S.iloc[0]
    model = get_model(tables, A)
    dpd = int(x.dpd_now)
    bucket = "serious" if dpd >= 30 else "late" if dpd >= 1 else "none"
    p, why = (1.0 if dpd >= 30 else None), []
    if dpd < 30 and model is not None:
        p = float(_score(model, S)[0])
        why = reasons_for(model, S).get(loan_id, [])
    inst, upcoming = [], 0
    for q in R[R.loan_id == loan_id].itertuples():
        if q.due_date > A:
            if upcoming >= 2:
                continue
            upcoming += 1
            inst.append({"no": int(q.installment_no), "due": f"{q.due_date:%Y-%m-%d}", "late": None, "state": "upcoming"})
            continue
        settled = bool(q.paid_full and q.paid_date <= A)
        late = int(max(q.days_late, 0)) if settled else int((A - q.due_date).days)
        state = ("paid on time" if late == 0 else f"paid {late} days late") if settled else f"unpaid, {late} days overdue"
        inst.append({"no": int(q.installment_no), "due": f"{q.due_date:%Y-%m-%d}", "late": late, "state": state})
    L = tables["loans"]
    cid = static.loc[loan_id, "client_id"]
    others = L[(L.client_id == cid) & (L.loan_id != loan_id)] if "client_id" in L else L.iloc[0:0]
    prev = [{"loan_id": o.loan_id, "cycle": str(o.loan_cycle), "amount": float(o.loan_amount), "disbursed": f"{o.disbursement_date:%Y-%m-%d}",
             "outcome": ("defaulted" if getattr(o, "default_90", 0) == 1 else "repaid" if o.maturity_date <= A else "active")}
            for o in others.sort_values("disbursement_date").itertuples()]
    act = action_for(bucket, dpd, why) if bucket != "none" else "No action needed right now"
    return {"loan_id": loan_id, "client_id": cid, "officer": x.officer, "branch": x.branch, "sector": x.sector,
            "amount": float(x.loan_amount), "outstanding": float(x.outstanding), "term": int(x.term), "cycle": int(x.cycle_num),
            "disbursed": f"{x.disbursement_date:%Y-%m-%d}", "dpd": dpd, "bucket": bucket, "risk": p, "reasons": why,
            "action": act, "installments": inst, "previous_loans": prev,
            "note": (f"Loan {loan_id} ({x.sector}, cycle {int(x.cycle_num)}): {dpd} days past due, ${x.outstanding:,.0f} outstanding. "
                     + (f"Flagged because: {'; '.join(why)}. " if why else "") + f"Suggested: {act}. Record what the client says "
                     "caused the delay and the date they agree to pay.")}


def model_report(tables, as_of):
    m = get_model(tables, pd.Timestamp(as_of))
    if m is None:
        return {"ready": False, "reason": "Not enough history before this date to train and test the model (needs about 14 months of snapshots)."}
    return {"ready": True, "base_rate": m["base_rate"], "eval": m["eval"], "horizon_days": 60,
            "policy": {"top_share": EARLY_TOP_SHARE, "min_lift": EARLY_MIN_LIFT}}
