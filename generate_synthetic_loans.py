"""
Synthetic micro-enterprise loan portfolio generator.

SYNTHETIC DATA - not real clients, not Inkomoko data. Structure is inspired by
group/individual micro-lending in Rwanda, Kenya and Uganda.

Outputs (CSV, in ./data by default):
  clients.csv     one row per client (static attributes)
  loans.csv       one row per loan (origination info + officer/branch)
  repayments.csv  one row per installment (due date, days late, amount paid)

Design choices worth explaining in an interview:
  * Default is drawn from a latent risk score + noise, not hard rules,
    so models land at a believable AUC (~0.70-0.80), not 0.99.
  * Default is derived from repayments; deterioration starts after month 3 and ~40%
    of defaulters give no early warning, so an early-warning model has real limits.
  * Default (90+ days late) is DERIVED from repayments, not stored as a given.
  * Recent loans are right-censored: filter to matured loans before modelling
    (loans.is_matured == 1), or you will understate default rates.
  * Gender and refugee flag have NO direct causal effect on risk. Any gap you
    see comes from correlated features (e.g. revenue) - a good fairness-audit demo.
  * Revenue is missing for ~7% of clients; seasonality hits the agri sector.

Usage:  python generate_synthetic_loans.py [--out data] [--seed 42]
"""
import argparse
import os

import numpy as np
import pandas as pd

TARGET_DEFAULT_RATE = 0.10
DATA_CUTOFF = pd.Timestamp("2026-09-30")


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def build_clients(rng, n_clients):
    countries = rng.choice(["Rwanda", "Kenya", "Uganda"], n_clients, p=[0.40, 0.35, 0.25])
    sector = rng.choice(["Retail", "Agriculture", "Services", "Food & Beverage"], n_clients,
                        p=[0.38, 0.27, 0.20, 0.15])
    country_scale = pd.Series(countries).map({"Rwanda": 0.9, "Kenya": 1.2, "Uganda": 1.0}).values
    sector_scale = pd.Series(sector).map(
        {"Retail": 1.1, "Agriculture": 0.8, "Services": 1.0, "Food & Beverage": 0.95}).values
    true_revenue = np.round(rng.lognormal(mean=5.3, sigma=0.55, size=n_clients)
                            * country_scale * sector_scale, 0)  # monthly, USD
    observed_revenue = true_revenue.copy()
    observed_revenue[rng.random(n_clients) < 0.07] = np.nan

    refugee_p = pd.Series(countries).map({"Rwanda": 0.25, "Kenya": 0.15, "Uganda": 0.20}).values
    # branches (3 per country) and officers (4 per branch)
    branch_idx = rng.integers(1, 4, n_clients)
    branch = np.array([f"{c[:3].upper()}-B{b}" for c, b in zip(countries, branch_idx)])
    officer = np.array([f"{b}-O{o}" for b, o in zip(branch, rng.integers(1, 5, n_clients))])

    clients = pd.DataFrame({
        "client_id": [f"C{str(i).zfill(5)}" for i in range(1, n_clients + 1)],
        "age": np.clip(rng.normal(36, 10, n_clients), 18, 68).round().astype(int),
        "gender": rng.choice(["F", "M"], n_clients, p=[0.62, 0.38]),
        "country": countries,
        "sector": sector,
        "years_in_business": np.round(np.clip(rng.gamma(2.0, 2.0, n_clients), 0.5, 25), 1),
        "monthly_revenue_usd": observed_revenue,
        "household_size": np.clip(rng.poisson(4.5, n_clients), 1, 12),
        "refugee_flag": (rng.random(n_clients) < refugee_p).astype(int),
        "branch": branch,
        "loan_officer": officer,
    })
    return clients, true_revenue


def build_loans(rng, clients, true_revenue):
    rows = []
    for i, c in enumerate(clients.itertuples(index=False)):
        start = pd.Timestamp("2023-01-01") + pd.Timedelta(days=int(rng.integers(0, 1300)))
        n_cycles = 1
        while n_cycles < 4 and rng.random() < 0.55:
            n_cycles += 1
        next_start = start
        for cycle in range(1, n_cycles + 1):
            term = int(rng.choice([6, 9, 12, 18], p=[0.30, 0.25, 0.35, 0.10]))
            disb = next_start
            if disb > DATA_CUTOFF - pd.Timedelta(days=45):
                break
            ratio = rng.uniform(0.8, 4.0)
            amount = max(100, round(true_revenue[i] * ratio * (1 + 0.25 * (cycle - 1)) / 50) * 50)
            loan_type = "Group" if rng.random() < 0.40 else "Individual"
            collateral = int(loan_type == "Individual" and rng.random() < 0.45)
            rate = round(float(np.clip(0.30 - 0.025 * (cycle - 1) + rng.normal(0, 0.015), 0.16, 0.34)), 3)
            rows.append({
                "client_id": c.client_id, "loan_cycle": cycle,
                "disbursement_date": disb, "term_months": term,
                "loan_amount_usd": float(amount), "annual_interest_rate": rate,
                "loan_type": loan_type, "collateral_flag": collateral,
                "_true_revenue": true_revenue[i],
            })
            next_start = (disb + pd.DateOffset(months=term)
                          + pd.Timedelta(days=int(rng.integers(5, 60))))
    loans = pd.DataFrame(rows)
    loans = loans.merge(clients[["client_id", "sector", "years_in_business", "branch", "loan_officer"]],
                        on="client_id")
    loans.insert(0, "loan_id", [f"L{str(i).zfill(6)}" for i in range(1, len(loans) + 1)])
    return loans


def assign_latent_default(rng, loans):
    """Draw 'will_default' from a latent risk score; tune intercept to hit target rate."""
    lti = loans["loan_amount_usd"] / loans["_true_revenue"].clip(lower=50)
    lti_z = (lti - lti.mean()) / lti.std()
    yib_z = (loans["years_in_business"] - loans["years_in_business"].mean()) / loans["years_in_business"].std()

    officers = loans["loan_officer"].unique()
    officer_eff = dict(zip(officers, rng.normal(0, 0.30, len(officers))))
    for bad in rng.choice(officers, 2, replace=False):  # two clearly weak officers
        officer_eff[bad] += 1.3
    branch_eff = dict(zip(loans["branch"].unique(), rng.normal(0, 0.20, loans["branch"].nunique())))
    sector_eff = {"Agriculture": 0.20, "Retail": 0.0, "Services": 0.10, "Food & Beverage": 0.15}

    z = (0.9 * (loans["loan_cycle"] == 1)
         + 0.7 * lti_z
         - 0.25 * yib_z
         - 0.30 * (loans["loan_type"] == "Group")
         - 0.35 * loans["collateral_flag"]
         + loans["sector"].map(sector_eff)
         + loans["loan_officer"].map(officer_eff)
         + loans["branch"].map(branch_eff)
         + rng.normal(0, 1.0, len(loans)))  # irreducible noise

    lo, hi = -8.0, 4.0
    for _ in range(40):  # bisection on intercept
        mid = (lo + hi) / 2
        if sigmoid(z + mid).mean() > TARGET_DEFAULT_RATE:
            hi = mid
        else:
            lo = mid
    p = sigmoid(z + (lo + hi) / 2)
    return (rng.random(len(loans)) < p).astype(int)


def build_repayments(rng, loans):
    rows = []
    for L in loans.itertuples(index=False):
        n = L.term_months
        installment = round(L.loan_amount_usd * (1 + L.annual_interest_rate * n / 12) / n, 2)
        disb_period = L.disbursement_date.to_period("M")
        day = pd.Timedelta(days=min(L.disbursement_date.day, 28) - 1)
        # deterioration starts AFTER month 3, so a month-3 model predicts a FUTURE event
        onset = int(rng.integers(4, max(5, n - 1))) if L.will_default else None
        # 60% of defaulters show mild early warning signs; 40% are sudden shocks with none
        warns = bool(L.will_default) and rng.random() < 0.60
        early_late_p = 0.35 if warns else 0.10
        for k in range(1, n + 1):
            due = (disb_period + k).to_timestamp() + day
            if due > DATA_CUTOFF:
                break
            seasonal = L.sector == "Agriculture" and due.month in (1, 2, 3)
            if onset is not None and k >= onset:
                days_late = int(30 * (k - onset + 1) + rng.integers(0, 10))
                paid = 0.0 if rng.random() > 0.2 else round(installment * rng.uniform(0.2, 0.6), 2)
            else:
                p_late = early_late_p if k <= 3 else (0.20 if L.will_default else 0.08)
                if seasonal:
                    p_late += 0.12
                days_late = 0
                if rng.random() < p_late:
                    days_late = int(rng.integers(1, 15))
                    if rng.random() < (0.30 if L.will_default else 0.06):
                        days_late = int(rng.integers(15, 45))
                paid = installment
            rows.append((L.loan_id, k, due, installment, paid, max(days_late, 0)))
    return pd.DataFrame(rows, columns=["loan_id", "installment_no", "due_date",
                                       "amount_due_usd", "amount_paid_usd", "days_late"])


def finalize_loans(rng, loans, repay):
    g = repay.groupby("loan_id")
    max_late = g["days_late"].max().rename("max_days_late")
    n_inst = g.size().rename("installments_observed")
    loans = loans.merge(max_late, on="loan_id", how="left").merge(n_inst, on="loan_id", how="left")
    loans["maturity_date"] = [d + pd.DateOffset(months=t)
                              for d, t in zip(loans["disbursement_date"], loans["term_months"])]
    loans["is_matured"] = (loans["maturity_date"] <= DATA_CUTOFF).astype(int)
    loans["default_90"] = (loans["max_days_late"] >= 90).astype(int)  # target, derived
    loans["written_off"] = ((loans["max_days_late"] >= 180) & (rng.random(len(loans)) < 0.6)).astype(int)
    loans["status"] = np.select(
        [loans["written_off"] == 1, loans["default_90"] == 1, loans["is_matured"] == 1],
        ["Written off", "Defaulted", "Closed"], default="Active")
    return loans.drop(columns=["will_default", "_true_revenue", "sector", "years_in_business"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--clients", type=int, default=12000)
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    clients, true_revenue = build_clients(rng, args.clients)
    loans = build_loans(rng, clients, true_revenue)
    loans["will_default"] = assign_latent_default(rng, loans)
    repay = build_repayments(rng, loans)
    loans = finalize_loans(rng, loans, repay)

    os.makedirs(args.out, exist_ok=True)
    clients.to_csv(f"{args.out}/clients.csv", index=False)
    loans.to_csv(f"{args.out}/loans.csv", index=False)
    repay.to_csv(f"{args.out}/repayments.csv", index=False)

    m = loans[loans["is_matured"] == 1]
    print(f"clients={len(clients):,}  loans={len(loans):,}  installments={len(repay):,}")
    print(f"default_90 rate (matured loans): {m['default_90'].mean():.1%}")
    print(f"default_90 rate (all loans, censored): {loans['default_90'].mean():.1%}")
    print(loans["status"].value_counts().to_string())


if __name__ == "__main__":
    main()
