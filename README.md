# Credit Risk Dashboard (synthetic data)

Flask REST API + a small React front end (no build step). Pages: 1) Portfolio overview, 2) Officer & branch scorecard, 3) Action queue.

## Run
    pip install -r requirements.txt
    python app.py            # then open http://127.0.0.1:5000  (front end lives in public/)

The page loads React and Chart.js from the jsDelivr CDN, so you need an internet connection.

## Data (./data)
- `loans.csv` (required): loan_id, loan_amount_usd, disbursement_date, term_months, branch, loan_officer.
  Optional: sector, country, loan_cycle, default_90, written_off, max_days_late, maturity_date.
- `repayments.csv` (recommended): loan_id, installment_no, due_date, amount_due_usd, amount_paid_usd, days_late.
  Unlocks true as-of PAR, trend, vintage curves and collection rate.
- `clients.csv` (optional): supplies sector and country when loans.csv lacks them.

Regenerate the synthetic data: `python generate_synthetic_loans.py --out data` (12,000 clients by default; two officers are
deliberately planted as weak performers so the scorecard has something to find).

## API
- `GET /api/meta`: filter options, as-of range, data mode, data-quality notes
- `GET /api/overview?as_of=&country=&branch=&sector=&par30=&par90=`: KPIs, trend, vintage, segments, insights
- `GET /api/scorecard?level=officer|branch&as_of=&country=&branch=&sector=`: mix-adjusted scorecard, funnel data, insights
- `GET /api/scorecard/detail?level=&id=&as_of=...`: one officer or branch (mix, 12-month trend, weakest segments)
- `GET /api/queue?as_of=&officer=&bucket=serious|late|early&capacity=10&country=&branch=&sector=`: this week's queue (needs repayments.csv)
- `GET /api/queue/loan?id=&as_of=`: one loan's payment timeline, reasons, action and call note
- `GET /api/queue/model?as_of=`: backtest, calibration and fairness check for the early-warning model

## Assumptions (also printed on the page)
No balance column, so outstanding principal is estimated from installments; loans more than 180 days past due
are treated as written off and leave the book; default and write-off rates use the file's flags on matured loans.

## Scorecard method
Expected PAR30 = an officer's/branch's book valued at the portfolio PAR30 for each sector x first/repeat-cycle cell.
Signals use loan counts (z-test vs the mix-adjusted expectation). Review: z >= 3.09; Watch: z >= 1.96; both also need a gap of
at least 2 points and 50+ loans. Under 30 loans is shown as too few.

## Action queue method
Buckets: seriously late (30+ days past due), late now (1-29), early warning (on time today but in the top 8% of predicted risk of
reaching 30+ days late within 60 days, at least 1.5x average risk). The model (LightGBM, with logistic regression as benchmark) is trained on monthly
point-in-time snapshots; the backtest uses the latest labelled months with a 60-day gap. Gender, refugee status and country are audit-only, never
features. The first request after start-up takes a few seconds while the training panel is built.

## Deploy (get a link people can click)

### Option A: Vercel (free Hobby plan, recommended)
1. Put this folder in a GitHub repo, with `app.py` at the repo root.
2. vercel.com > Add New > Project > import the repo. Vercel detects Flask on its own; leave the build command empty.
3. Deploy. Open `https://YOUR-PROJECT.vercel.app/healthz`: it should return `{"ok":true,"error":null}`. Then open the root URL.
   (CLI alternative: `npm i -g vercel`, then `vercel --prod` from this folder.)

Notes
- `public/` is served from Vercel's CDN; the `/api/*` routes run as one Python function (see `vercel.json`).
- The function is stateless. After a quiet period the first API call is slower (about 2 s), and the first Action queue
  load can take about 6 s while the early-warning model trains. Later requests on the same instance are fast.
- Dependencies are about 370 MB unpacked; Vercel's Python limit is 500 MB. If a build ever fails on size, drop scikit-learn.
- Only the bundled synthetic data is served. There is no upload feature, so no client data is handled.

### Option B: any host that runs containers (Render, Fly.io, Cloud Run, Railway, a VPS)
    docker build -t credit-risk .
    docker run -p 8080:8080 credit-risk      # http://localhost:8080
The container runs gunicorn with 1 worker and 4 threads (model and caches live in memory). Plan for at least ~1 GB RAM and a
real CPU share: Render's free instance (512 MB, 0.1 CPU) is too small and the queue page would be very slow.
"# credit-risk-app" 
