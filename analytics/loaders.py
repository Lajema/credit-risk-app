"""Load and validate the three tables, and give them canonical column names."""
from pathlib import Path

import pandas as pd

LOANS_REQUIRED = ["loan_id", "loan_amount_usd", "disbursement_date", "term_months", "branch", "loan_officer"]
REPAY_REQUIRED = ["loan_id", "installment_no", "due_date", "amount_due_usd", "amount_paid_usd", "days_late"]


class DataError(ValueError):
    pass


def load_tables(data_dir):
    d = Path(data_dir)
    if not (d / "loans.csv").exists():
        raise DataError("loans.csv not found. Run generate_synthetic_loans.py or add your own file.")
    loans = pd.read_csv(d / "loans.csv", parse_dates=["disbursement_date"])
    missing = [c for c in LOANS_REQUIRED if c not in loans.columns]
    if missing:
        raise DataError(f"loans.csv is missing required columns: {missing}")

    quality = []
    clients = pd.read_csv(d / "clients.csv") if (d / "clients.csv").exists() else None
    for col in ("sector", "country"):
        if col not in loans.columns and clients is not None and col in clients.columns and "client_id" in loans.columns:
            loans = loans.merge(clients[["client_id", col]], on="client_id", how="left")
        if col not in loans.columns:
            loans[col] = "Unknown"
        loans[col] = loans[col].fillna("Unknown")

    for col in ("gender", "refugee_flag"):  # audit-only attributes, never used as model features
        if col not in loans.columns and clients is not None and col in clients.columns and "client_id" in loans.columns:
            loans = loans.merge(clients[["client_id", col]], on="client_id", how="left")

    loans = loans.rename(columns={"loan_amount_usd": "loan_amount", "term_months": "term", "loan_officer": "officer"})
    if "loan_cycle" not in loans.columns:
        loans["loan_cycle"] = 1
    loans["loan_cycle"] = loans["loan_cycle"].astype(str)
    if "maturity_date" in loans.columns:
        loans["maturity_date"] = pd.to_datetime(loans["maturity_date"], errors="coerce")
    else:
        loans["maturity_date"] = [dt + pd.DateOffset(months=int(t)) if pd.notna(dt) else pd.NaT
                                  for dt, t in zip(loans.disbursement_date, loans.term)]
    for flag in ("default_90", "written_off"):
        if flag not in loans.columns:
            quality.append({"level": "warn", "text": f"No '{flag}' column: related KPIs are unavailable."})

    dup = int(loans.loan_id.duplicated().sum())
    if dup:
        quality.append({"level": "warn", "text": f"{dup:,} duplicate loan IDs (first occurrence kept)."})
        loans = loans.drop_duplicates("loan_id")
    nodate = int(loans.disbursement_date.isna().sum())
    if nodate:
        quality.append({"level": "warn", "text": f"{nodate:,} loans have no disbursement date and are excluded."})
        loans = loans[loans.disbursement_date.notna()]
    bad_amt = int((loans.loan_amount.isna() | (loans.loan_amount <= 0)).sum())
    if bad_amt:
        quality.append({"level": "warn", "text": f"{bad_amt:,} loans have a missing or non-positive amount and are excluded."})
        loans = loans[loans.loan_amount > 0]

    repay = None
    if (d / "repayments.csv").exists():
        repay = pd.read_csv(d / "repayments.csv", parse_dates=["due_date"])
        miss_r = [c for c in REPAY_REQUIRED if c not in repay.columns]
        if miss_r:
            raise DataError(f"repayments.csv is missing required columns: {miss_r}")
        repay = repay.rename(columns={"amount_due_usd": "amount_due", "amount_paid_usd": "amount_paid"})
        orphan = int((~repay.loan_id.isin(loans.loan_id)).sum())
        if orphan:
            quality.append({"level": "warn", "text": f"{orphan:,} installments refer to unknown loans and are ignored."})
            repay = repay[repay.loan_id.isin(loans.loan_id)]
        repay["paid_full"] = repay.amount_paid >= repay.amount_due * 0.999
        repay["paid_date"] = repay.due_date + pd.to_timedelta(repay.days_late.clip(lower=0), unit="D")
        no_rep = int((~loans.loan_id.isin(repay.loan_id)).sum())
        if no_rep > 0.05 * len(loans):
            quality.append({"level": "warn", "text": f"{no_rep:,} loans have no repayment rows (they count as having no arrears)."})
    return {"loans": loans.reset_index(drop=True), "repay": repay, "quality": quality,
            "mode": "full" if repay is not None else "loans_only"}
