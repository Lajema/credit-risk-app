"""
Credit risk dashboard: Flask REST API + static React front end.
Run:  python app.py   then open http://127.0.0.1:5000
Data: put loans.csv (required), repayments.csv and clients.csv in ./data
      (python generate_synthetic_loans.py creates synthetic ones).
"""
import os
from functools import lru_cache
from pathlib import Path

import pandas as pd
from flask import Flask, jsonify, request

from analytics.loaders import DataError, load_tables
from analytics.actionqueue import BUCKETS, action_queue, loan_detail, model_report
from analytics.overview import overview
from analytics.scorecard import LEVELS, scorecard, unit_detail

BASE = Path(__file__).parent
app = Flask(__name__, static_folder="public", static_url_path="")  # Vercel serves public/ from its CDN; Flask serves it locally
FILTER_FIELDS = ("country", "branch", "sector")
DEFAULT_LIMITS = {"par30": 0.10, "par90": 0.05}

try:
    TABLES, LOAD_ERROR = load_tables(BASE / "data"), None
except DataError as e:
    TABLES, LOAD_ERROR = None, str(e)


def _warm():
    """Train the early-warning model in the background so the first queue request is fast."""
    try:
        from analytics.actionqueue import get_model
        get_model(TABLES, TABLES["repay"].due_date.max())
    except Exception as e:  # never block start-up
        print("queue warm-up skipped:", e)


if TABLES is not None and TABLES["repay"] is not None and not os.environ.get("VERCEL"):
    import threading
    threading.Thread(target=_warm, daemon=True).start()


def _as_of_bounds():
    L, R = TABLES["loans"], TABLES["repay"]
    hi = R.due_date.max() if R is not None else L.disbursement_date.max()
    return L.disbursement_date.min(), hi


@app.get("/healthz")
def healthz():
    return jsonify({"ok": TABLES is not None, "error": LOAD_ERROR})


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/meta")
def meta():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    lo, hi = _as_of_bounds()
    L = TABLES["loans"]
    return jsonify({
        "mode": TABLES["mode"],
        "tables": {"loans": True, "repayments": TABLES["repay"] is not None},
        "queue_available": TABLES["repay"] is not None,
        "filters": {f: sorted(L[f].dropna().unique().tolist()) for f in FILTER_FIELDS},
        "as_of": {"min": f"{lo + pd.DateOffset(months=6):%Y-%m-%d}", "max": f"{hi:%Y-%m-%d}"},
        "default_limits": DEFAULT_LIMITS,
        "data_quality": TABLES["quality"],
        "synthetic": True,
    })


@lru_cache(maxsize=64)
def _cached(filters_key, as_of, par30, par90):
    filters = {k: list(v) for k, v in filters_key}
    return overview(TABLES, filters, as_of, {"par30": par30, "par90": par90})


def _common_args():
    """Validate as_of and filters shared by every endpoint. Returns (as_of, filters_key, error_response)."""
    lo, hi = _as_of_bounds()
    try:
        as_of = request.args.get("as_of") or f"{hi:%Y-%m-%d}"
        as_of_ts = pd.Timestamp(as_of)
    except (ValueError, TypeError):
        return None, None, (jsonify({"error": "Invalid as_of date."}), 400)
    if not (lo <= as_of_ts <= hi):
        return None, None, (jsonify({"error": f"as_of must be between {lo:%Y-%m-%d} and {hi:%Y-%m-%d}."}), 400)
    key = tuple((f, tuple(sorted(v for v in request.args.get(f, "").split(",") if v))) for f in FILTER_FIELDS)
    return as_of, key, None


@app.get("/api/overview")
def api_overview():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    as_of, key, err = _common_args()
    if err:
        return err
    try:
        par30 = float(request.args.get("par30", DEFAULT_LIMITS["par30"]))
        par90 = float(request.args.get("par90", DEFAULT_LIMITS["par90"]))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid PAR limit."}), 400
    if not (0 < par30 < 1 and 0 < par90 < 1):
        return jsonify({"error": "PAR limits must be between 0 and 1."}), 400
    return jsonify(_cached(key, as_of, par30, par90))


@lru_cache(maxsize=64)
def _cached_scorecard(filters_key, as_of, level):
    return scorecard(TABLES, {k: list(v) for k, v in filters_key}, as_of, level)


@app.get("/api/scorecard")
def api_scorecard():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    as_of, key, err = _common_args()
    if err:
        return err
    level = request.args.get("level", "officer")
    if level not in LEVELS:
        return jsonify({"error": "level must be 'officer' or 'branch'."}), 400
    return jsonify(_cached_scorecard(key, as_of, level))


@app.get("/api/scorecard/detail")
def api_scorecard_detail():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    as_of, key, err = _common_args()
    if err:
        return err
    level, uid = request.args.get("level", "officer"), request.args.get("id", "")
    if level not in LEVELS or not uid:
        return jsonify({"error": "level and id are required."}), 400
    out = unit_detail(TABLES, {k: list(v) for k, v in key}, as_of, level, uid)
    if out is None:
        return jsonify({"error": "No loans on book for that unit at this date."}), 404
    return jsonify(out)


LOCKED = {"locked": True, "message": "The action queue needs repayment history. Add repayments.csv (loan_id, installment_no, due_date, "
          "amount_due_usd, amount_paid_usd, days_late) to the data folder to unlock it."}


@app.get("/api/queue")
def api_queue():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    if TABLES["repay"] is None:
        return jsonify(LOCKED)
    as_of, key, err = _common_args()
    if err:
        return err
    bucket = request.args.get("bucket", "")
    if bucket and bucket not in BUCKETS:
        return jsonify({"error": "bucket must be one of " + ", ".join(BUCKETS)}), 400
    try:
        capacity = int(request.args.get("capacity", 10))
    except ValueError:
        return jsonify({"error": "capacity must be a whole number."}), 400
    if not 1 <= capacity <= 50:
        return jsonify({"error": "capacity must be between 1 and 50."}), 400
    return jsonify(action_queue(TABLES, {k: list(v) for k, v in key}, as_of, request.args.get("officer", ""), bucket, capacity))


@app.get("/api/queue/loan")
def api_queue_loan():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    if TABLES["repay"] is None:
        return jsonify(LOCKED)
    as_of, key, err = _common_args()
    if err:
        return err
    out = loan_detail(TABLES, as_of, request.args.get("id", ""))
    if out is None:
        return jsonify({"error": "Loan not found at this date."}), 404
    return jsonify(out)


@app.get("/api/queue/model")
def api_queue_model():
    if TABLES is None:
        return jsonify({"error": LOAD_ERROR}), 503
    if TABLES["repay"] is None:
        return jsonify(LOCKED)
    as_of, key, err = _common_args()
    if err:
        return err
    return jsonify(model_report(TABLES, as_of))


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            debug=os.environ.get("FLASK_DEBUG") == "1")
