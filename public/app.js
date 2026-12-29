const { useState, useEffect, useRef, useMemo } = React;
// htm passes "class" through; React wants "className".
const h = (type, props, ...kids) => {
  if (props && props.class !== undefined) { props = { ...props, className: props.class }; delete props.class; }
  return React.createElement(type, props, ...kids);
};
const html = htm.bind(h);

const css = getComputedStyle(document.documentElement);
const cv = (n) => css.getPropertyValue(n).trim() || "#888";
Chart.defaults.color = cv("--muted");
Chart.defaults.borderColor = cv("--line");
Chart.defaults.font.family = "system-ui, sans-serif";

const pct = (v, d = 1) => (v == null ? "n/a" : (v * 100).toFixed(d) + "%");
const money = (v) => (v == null ? "n/a" : Math.abs(v) >= 1e6 ? "$" + (v / 1e6).toFixed(2) + "M" : "$" + Math.round(v / 1000) + "K");
const pctTick = (v) => (v * 100).toFixed(0) + "%";

function ChartCanvas({ config, height = 280 }) {
  const ref = useRef(null);
  const chart = useRef(null);
  useEffect(() => {
    if (chart.current) chart.current.destroy();
    chart.current = new Chart(ref.current, config);
    return () => { if (chart.current) { chart.current.destroy(); chart.current = null; } };
  }, [config]);
  return html`<div class="chartbox" style=${{ height }}><canvas ref=${ref}></canvas></div>`;
}

function Kpi({ k }) {
  const [open, setOpen] = useState(false);
  let delta = null, cls = "dlt";
  if (k.delta != null) {
    const txt = k.unit === "pct" ? (k.delta * 100).toFixed(1) + " pts" : money(k.delta);
    const up = k.delta > 0;
    const tiny = k.unit === "pct" ? Math.abs(k.delta) < 0.0005 : Math.abs(k.delta) < 1;
    if (!tiny) cls += (up === (k.good_direction === "up")) ? " good" : " bad";
    delta = (up ? "▲ " : "▼ ") + (tiny ? "no change" : txt.replace("-", "")) + " vs last month";
  }
  const value = k.unit === "pct" ? pct(k.value) : money(k.value);
  return html`<div class=${"kpi " + (k.status || "")}>
    <div class="lbl"><span>${k.label}</span>
      <button class="i" title="Definition" aria-label=${"Definition of " + k.label} onClick=${() => setOpen(!open)}>i</button></div>
    <div class="val">${value}</div>
    <div class=${cls}>${delta || (k.value == null ? "Not available with this data" : "")}</div>
    ${k.proxy ? html`<div class="tag">${k.proxy}</div>` : null}
    ${open ? html`<div class="def">${k.definition}</div>` : null}
  </div>`;
}

function TrendCard({ trend, limits }) {
  const config = useMemo(() => {
    if (!trend || trend.kind === "none" || !trend.points.length) return null;
    if (trend.kind === "par") {
      const labels = trend.points.map((p) => p.label);
      const flat = (v) => labels.map(() => v);
      return { type: "line", data: { labels, datasets: [
        { label: "PAR30", data: trend.points.map((p) => p.par30), borderColor: cv("--blue"), pointRadius: 0, tension: .25 },
        { label: "PAR90", data: trend.points.map((p) => p.par90), borderColor: cv("--red"), pointRadius: 0, tension: .25 },
        { label: "PAR30 limit", data: flat(limits.par30), borderColor: cv("--blue"), borderDash: [5, 4], pointRadius: 0, borderWidth: 1 },
        { label: "PAR90 limit", data: flat(limits.par90), borderColor: cv("--red"), borderDash: [5, 4], pointRadius: 0, borderWidth: 1 },
      ] }, options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
        scales: { y: { ticks: { callback: pctTick }, beginAtZero: true }, x: { ticks: { maxTicksLimit: 8 } } },
        plugins: { tooltip: { callbacks: { label: (c) => c.dataset.label + ": " + pct(c.parsed.y) } } } } };
    }
    return { type: "bar", data: { labels: trend.points.map((p) => p.label), datasets: [
      { label: "Default rate", data: trend.points.map((p) => p.default_rate), backgroundColor: cv("--blue") }] },
      options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: pctTick }, beginAtZero: true } },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => "Default rate: " + pct(c.parsed.y) } } } } };
  }, [trend, limits.par30, limits.par90]);
  const isPar = trend && trend.kind === "par";
  return html`<section class="card" id="card-trend">
    <h2>${isPar ? "Is it getting better or worse? PAR over time" : "Default rate by disbursement quarter"}</h2>
    <div class="sub">${isPar ? "Month-end PAR30 and PAR90 rebuilt from repayment history. Dashed lines are your limits." : (trend && trend.note) || ""}</div>
    ${config ? html`<${ChartCanvas} config=${config} />` : html`<div class="empty">Not enough data for a trend.</div>`}
  </section>`;
}

function VintageCard({ vintage }) {
  const [sel, setSel] = useState("All");
  const [resetKey, setResetKey] = useState(0);
  const years = useMemo(() => (vintage ? [...new Set(vintage.series.map((s) => s.vintage.slice(0, 4)))] : []), [vintage]);
  const active = sel === "All" || years.includes(sel) ? sel : "All";
  const pick = (v) => { setSel(v); setResetKey((k) => k + 1); }; // rebuilding the chart also restores lines hidden via the legend
  const config = useMemo(() => {
    if (!vintage || !vintage.series.length) return null;
    const n = vintage.series.length;
    const shown = vintage.series.map((s, i) => ({ s, i })).filter(({ s }) => active === "All" || s.vintage.startsWith(active));
    return { type: "line", data: { labels: vintage.x, datasets: shown.map(({ s, i }) => ({
      label: s.vintage, data: s.values, pointRadius: 0, borderWidth: 1.6, spanGaps: false,
      borderColor: `hsl(215 70% ${72 - (i / Math.max(n - 1, 1)) * 38}%)` })) },
      options: { maintainAspectRatio: false, interaction: { mode: "nearest", intersect: false },
        scales: { y: { ticks: { callback: pctTick }, beginAtZero: true },
                  x: { title: { display: true, text: "Installment number (months on book)" } } },
        plugins: { legend: { labels: { boxWidth: 10, font: { size: 10 } } },
                   tooltip: { callbacks: { label: (c) => c.dataset.label + ": " + pct(c.parsed.y) } } } } };
  }, [vintage, active, resetKey]);
  return html`<section class="card" id="card-vintage">
    <h2>Is newer lending performing worse? Vintage curves</h2>
    <div class="sub">Share of loans ever 30+ days late, by installment. Lighter lines are older cohorts. Click a legend item to hide a line; "All" brings everything back.</div>
    ${years.length ? html`<div class="seg-tabs">
      <button class=${active === "All" ? "on" : ""} onClick=${() => pick("All")}>All</button>
      ${years.map((y) => html`<button key=${y} class=${y === active ? "on" : ""} onClick=${() => pick(y)}>${y}</button>`)}
    </div>` : null}
    ${config ? html`<${ChartCanvas} config=${config} />`
      : html`<div class="empty">Needs repayment history (repayments.csv). Add it to unlock vintage curves.</div>`}
  </section>`;
}

function SegmentCard({ segments }) {
  const dims = Object.keys(segments || {});
  const [dim, setDim] = useState(null);
  const active = dims.includes(dim) ? dim : dims[0];
  const config = useMemo(() => {
    if (!active) return null;
    const rows = segments[active].slice(0, 10);
    return { type: "bar", data: { labels: rows.map((r) => r.segment), datasets: [
      { label: "PAR30", data: rows.map((r) => r.par30), backgroundColor: cv("--blue") },
      { label: "Share of book", data: rows.map((r) => r.share_of_book), backgroundColor: cv("--line") }] },
      options: { indexAxis: "y", maintainAspectRatio: false, scales: { x: { ticks: { callback: pctTick }, beginAtZero: true } },
        plugins: { tooltip: { callbacks: { label: (c) => c.dataset.label + ": " + pct(c.parsed.x),
          afterBody: (items) => rows[items[0].dataIndex].loans + " loans on book" } } } } };
  }, [segments, active]);
  const label = (d) => d.replace("_", " ");
  return html`<section class="card" id="card-segments">
    <h2>Where is the risk?</h2>
    <div class="sub">PAR30 by segment, next to each segment's share of the book. A high bar on a tiny share matters less.</div>
    <div class="seg-tabs">${dims.map((d) => html`<button key=${d} class=${d === active ? "on" : ""} onClick=${() => setDim(d)}>${label(d)}</button>`)}</div>
    ${config ? html`<${ChartCanvas} config=${config} height=${Math.max(240, Math.min(10, segments[active].length) * 34 + 60)} />`
      : html`<div class="empty">No segment data.</div>`}
  </section>`;
}

function Insights({ items }) {
  const jump = (chart) => { const el = document.getElementById("card-" + chart); if (el) el.scrollIntoView({ behavior: "smooth", block: "center" }); };
  return html`<section class="card" id="card-insights" style=${{ marginBottom: 14 }}>
    <h2>What stands out</h2>
    <div class="sub">Generated by fixed rules from the numbers on this page. Click one to jump to its chart.</div>
    ${items.length ? html`<ul class="notes">${items.map((n, i) => html`<li key=${i} onClick=${() => jump(n.chart)}>
        <span class=${"pill " + n.severity}>${n.severity}</span><span>${n.text}</span></li>`)}</ul>`
      : html`<div class="empty">Nothing unusual under the current rules.</div>`}
  </section>`;
}


function useApi(path, params) {
  const [st, setSt] = useState({ data: null, err: null });
  const key = path + "?" + params;
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      fetch(key).then((r) => r.json().then((j) => ({ ok: r.ok, j })))
        .then(({ ok, j }) => { if (!live) return; if (!ok) throw new Error(j.error || "Request failed"); setSt({ data: j, err: null }); })
        .catch((e) => { if (live) setSt((p) => ({ ...p, err: e.message })); });
    }, 200);
    return () => { live = false; clearTimeout(t); };
  }, [key]);
  return st;
}

const SIGNAL = {
  review: ["Review", "high"], watch: ["Watch", "medium"], better: ["Better than expected", "good"],
  within: ["Within range", "muted"], too_few: ["Too few loans", "muted"],
};
const SIGNAL_COLOR = () => ({ review: cv("--red"), watch: cv("--amber"), better: cv("--green"), within: cv("--muted"), too_few: cv("--line") });
const pts = (v) => (v == null ? "n/a" : (v >= 0 ? "+" : "") + (v * 100).toFixed(1));

function OverviewPage({ qs, limits }) {
  const { data, err } = useApi("/api/overview", qs);
  if (err && !data) return html`<div class="banner error">${err}</div>`;
  if (!data) return html`<p class="empty">Loading…</p>`;
  if (data.empty) return html`<p class="empty">No loans match these filters.</p>`;
  return html`<${React.Fragment}>
    ${err ? html`<div class="banner error">${err}</div>` : null}
    <div class="kpis">${data.kpis.map((k) => html`<${Kpi} key=${k.key} k=${k} />`)}</div>
    <${Insights} items=${data.insights} />
    <div class="grid2"><${TrendCard} trend=${data.trend} limits=${limits} /><${VintageCard} vintage=${data.vintage} /></div>
    <${SegmentCard} segments=${data.segments} />
    <footer class="defs"><strong>Read this before quoting a number</strong>
      <ul>
        <li>Synthetic data, not real clients.</li>
        <li>There is no balance column, so outstanding principal is estimated as loan amount × share of installments unsettled; interest is ignored.</li>
        <li>Loans more than ${data.assumptions.write_off_dpd} days past due are assumed written off and leave the book.</li>
        <li>Default and write-off rates cover matured loans only and use the flags in the file.</li>
        <li>PAR limits are editable placeholders, not industry standards.</li>
      </ul></footer>
  <//>`;
}

function Funnel({ funnel, name, onSelect }) {
  const config = useMemo(() => {
    const colors = SIGNAL_COLOR();
    const bands = funnel.bands;
    const line = (label, ys, dash, color) => ({ label, showLine: true, pointRadius: 0, borderWidth: 1, borderDash: dash, borderColor: color,
      data: bands.x.map((x, i) => ({ x, y: ys[i] })) });
    const sets = [];
    if (bands) sets.push(line("99.8% limit", bands.u998, [2, 3], cv("--red")), line("_l998", bands.l998, [2, 3], cv("--red")),
                          line("95% limit", bands.u95, [5, 4], cv("--amber")), line("_l95", bands.l95, [5, 4], cv("--amber")));
    Object.keys(SIGNAL).forEach((sig) => {
      const pts_ = funnel.points.filter((p) => p.signal === sig);
      if (pts_.length) sets.push({ label: SIGNAL[sig][0], backgroundColor: colors[sig], pointRadius: 5, pointHoverRadius: 7,
        data: pts_.map((p) => ({ x: p.x, y: p.y, id: p.id })) });
    });
    return { type: "scatter", data: { datasets: sets }, options: { maintainAspectRatio: false,
      onClick: (e, els, chart) => { if (!els.length) return; const d = chart.data.datasets[els[0].datasetIndex].data[els[0].index]; if (d && d.id) onSelect(d.id); },
      scales: { x: { type: "linear", title: { display: true, text: "Loans on book" } },
                y: { title: { display: true, text: "Late-loan share vs expected (points)" }, ticks: { callback: (v) => (v * 100).toFixed(0) } } },
      plugins: { legend: { labels: { boxWidth: 10, font: { size: 11 }, filter: (item) => !item.text.startsWith("_") } },
        tooltip: { filter: (c) => !!c.raw.id, callbacks: { label: (c) => name(c.raw.id) + ": " + c.raw.x + " loans, " + pts(c.raw.y) + " pts vs expected" } } } } };
  }, [funnel, name, onSelect]);
  return html`<${ChartCanvas} config=${config} height=${340} />`;
}

const COLS = [
  ["id", "Name", (r, n) => n(r.id), "text"], ["branch", "Branch", (r) => r.branch || "", "text"],
  ["loans", "Loans", (r) => r.loans.toLocaleString()], ["book", "Book", (r) => money(r.book)],
  ["par30", "PAR30", (r) => pct(r.par30)], ["expected", "Expected", (r) => pct(r.expected)],
  ["gap", "Gap (pts)", (r) => pts(r.gap)], ["signal", "Signal", null],
  ["default_rate", "Default (matured)", (r) => pct(r.default_rate)], ["collection_rate", "Collection", (r) => pct(r.collection_rate)],
  ["first_cycle_share", "First-cycle", (r) => pct(r.first_cycle_share, 0)],
  ["top_sector", "Top sector", (r) => r.top_sector + " " + (r.top_sector_share * 100).toFixed(0) + "%"],
  ["avg_loan", "Avg loan", (r) => "$" + Math.round(r.avg_loan)],
];

function ScoreTable({ rows, level, name, selected, onSelect }) {
  const [sort, setSort] = useState({ key: "gap", dir: -1 });
  const cols = COLS.filter((c) => level === "officer" || c[0] !== "branch");
  const sorted = useMemo(() => [...rows].sort((a, b) => {
    const av = a[sort.key], bv = b[sort.key];
    if (av == null) return 1; if (bv == null) return -1;
    return (typeof av === "string" ? av.localeCompare(bv) : av - bv) * sort.dir;
  }), [rows, sort]);
  const head = (c) => html`<th key=${c[0]} onClick=${() => setSort({ key: c[0], dir: sort.key === c[0] ? -sort.dir : -1 })}>
    ${c[1]}${sort.key === c[0] ? (sort.dir < 0 ? " ▼" : " ▲") : ""}</th>`;
  return html`<div class="tblwrap"><table class="tbl"><thead><tr>${cols.map(head)}</tr></thead><tbody>
    ${sorted.map((r) => html`<tr key=${r.id} class=${r.id === selected ? "sel" : ""} onClick=${() => onSelect(r.id)}>
      ${cols.map((c) => c[0] === "signal"
        ? html`<td key="signal"><span class=${"pill " + SIGNAL[r.signal][1]}>${SIGNAL[r.signal][0]}</span></td>`
        : html`<td key=${c[0]} class=${c[0] === "gap" ? (r.gap > 0.005 ? "neg" : r.gap < -0.005 ? "pos" : "") : ""}>${c[2](r, name)}</td>`)}
    </tr>`)}</tbody></table></div>`;
}

function DetailPanel({ level, id, qs, name, onClose }) {
  const { data, err } = useApi("/api/scorecard/detail", qs + "&level=" + level + "&id=" + encodeURIComponent(id));
  const config = useMemo(() => data && data.trend.length ? { type: "line", data: { labels: data.trend.map((t) => t.label), datasets: [
    { label: name(id), data: data.trend.map((t) => t.unit), borderColor: cv("--blue"), pointRadius: 2, tension: .25 },
    { label: "Portfolio", data: data.trend.map((t) => t.portfolio), borderColor: cv("--muted"), borderDash: [5, 4], pointRadius: 0 }] },
    options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: pctTick }, beginAtZero: true } },
      plugins: { tooltip: { callbacks: { label: (c) => c.dataset.label + ": " + pct(c.parsed.y) } } } } } : null, [data, id, name]);
  return html`<section class="card panel" id="card-detail">
    <div class="panelhead"><h2>${name(id)}: why the number looks the way it does</h2><button class="x" onClick=${onClose}>Close</button></div>
    ${err ? html`<div class="banner error">${err}</div>` : null}
    ${!data ? html`<p class="empty">Loading…</p>` : html`<div class="grid3">
      <div><h3>Client mix vs portfolio (share of book)</h3>
        <table class="tbl small"><thead><tr><th>Group</th><th>This ${level}</th><th>Portfolio</th></tr></thead><tbody>
          ${data.mix.map((m) => html`<tr key=${m.label}><td>${m.label}</td><td>${pct(m.unit, 0)}</td><td>${pct(m.portfolio, 0)}</td></tr>`)}
        </tbody></table></div>
      <div><h3>PAR30, last 12 months</h3>${config ? html`<${ChartCanvas} config=${config} height=${210} />` : html`<div class="empty">Not enough history.</div>`}</div>
      <div><h3>Weakest segments (most excess 30+ day exposure)</h3>
        ${data.weakest.length ? html`<ul class="notes">${data.weakest.map((w) => html`<li key=${w.cell} style=${{ cursor: "default" }}><span>
          <strong>${w.cell}</strong>: PAR30 ${pct(w.par30)} vs ${pct(w.portfolio_par30)} for the portfolio, ${w.loans} loans,
          about ${money(w.excess_exposure)} more 30+ day exposure than expected.</span></li>`)}</ul>`
          : html`<div class="empty">No segment with enough loans to judge.</div>`}</div>
    </div>`}
  </section>`;
}

function ScorecardPage({ qs }) {
  const [level, setLevel] = useState("officer");
  const [anon, setAnon] = useState(false);
  const [selected, setSelected] = useState(null);
  const { data, err } = useApi("/api/scorecard", qs + "&level=" + level);
  const alias = useMemo(() => {
    const m = {}; if (data && !data.empty) [...data.rows].map((r) => r.id).sort().forEach((id, i) => { m[id] = (level === "officer" ? "Officer " : "Branch ") + String(i + 1).padStart(2, "0"); });
    return m;
  }, [data, level]);
  const name = useMemo(() => (id) => (anon ? alias[id] || id : id), [anon, alias]);
  const select = useMemo(() => (id) => { setSelected(id); setTimeout(() => { const el = document.getElementById("card-detail"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 350); }, []);
  const changeLevel = (l) => { setLevel(l); setSelected(null); };
  const controls = html`<div class="seg-tabs" style=${{ alignItems: "center" }}>
    <button class=${level === "officer" ? "on" : ""} onClick=${() => changeLevel("officer")}>Officers</button>
    <button class=${level === "branch" ? "on" : ""} onClick=${() => changeLevel("branch")}>Branches</button>
    <label class="chk"><input type="checkbox" checked=${anon} onChange=${(e) => setAnon(e.target.checked)} /> Anonymise names</label></div>`;
  if (err && !data) return html`<div class="banner error">${err}</div>`;
  if (!data) return html`<p class="empty">Loading…</p>`;
  if (data.empty) return html`<${React.Fragment}>${controls}<p class="empty">No loans on book for these filters.</p><//>`;
  const s = data.summary, sel = selected && data.rows.some((r) => r.id === selected) ? selected : null;
  const card = (label, value, sub) => html`<div class="kpi"><div class="lbl"><span>${label}</span></div><div class="val">${value}</div><div class="dlt">${sub || ""}</div></div>`;
  return html`<${React.Fragment}>
    <div class="banner">This page ranks named staff. A flag means <strong>worth a conversation</strong>, not underperformance:
      adjusting for client mix cannot capture everything, and branch assignment is not random.</div>
    ${controls}
    <div class="kpis">
      ${card((level === "officer" ? "Officers" : "Branches") + " assessed", s.units, "at least " + data.rules.min_show + " loans on book")}
      ${card("Flagged (Review + Watch)", s.flagged, s.flagged_share_of_par30 == null ? "" : pct(s.flagged_share_of_par30, 0) + " of 30+ day exposure")}
      ${card("Best quartile PAR30", pct(s.best_quartile_par30), "average of the lowest quarter")}
      ${card("Worst quartile PAR30", pct(s.worst_quartile_par30), "portfolio " + pct(s.portfolio_par30))}
    </div>
    <${Insights} items=${data.insights} />
    <section class="card" id="card-funnel" style=${{ marginBottom: 14 }}>
      <h2>Who is outside the expected range? (funnel plot)</h2>
      <div class="sub">Each dot is one ${level}. Height = share of loans 30+ days late minus what their client mix predicts. Dots outside the dashed
        curves are unlikely to be chance; small portfolios get wider curves so they are not over-penalised. Click a dot for detail.</div>
      <${Funnel} funnel=${data.funnel} name=${name} onSelect=${select} />
    </section>
    <section class="card" id="card-table" style=${{ marginBottom: 14 }}>
      <h2>Scorecard</h2>
      <div class="sub">Click a column to sort and a row for detail. Expected PAR30 = this ${level}'s book valued at the portfolio rate for each sector × first/repeat cycle group.</div>
      <${ScoreTable} rows=${data.rows} level=${level} name=${name} selected=${sel} onSelect=${select} />
    </section>
    ${sel ? html`<${DetailPanel} level=${level} id=${sel} qs=${qs} name=${name} onClose=${() => setSelected(null)} />` : null}
    <footer class="defs"><strong>How to read this page</strong><ul>
      <li>Flag signals use loan counts (share of loans 30+ days past due); the table shows amount-weighted PAR30. Both come from the same book.</li>
      <li>Review needs the 99.8% limit, a gap of at least ${data.rules.min_gap_pts} points and ${data.rules.min_flag}+ loans. Watch uses the 95% limit with the same minimums. Fewer than ${data.rules.min_show} loans is shown as too few.</li>
      <li>With dozens of ${level}s, a few will cross the 95% line by chance, which is why Review uses the stricter limit.</li>
      <li>The funnel curves are approximate (portfolio-average rate); signals use the exact mix-adjusted test.</li>
      ${data.mode !== "full" ? html`<li>Loans-only mode: PAR uses lifetime days late and full loan amount, so levels read higher than true PAR.</li>` : null}
    </ul></footer>
  <//>`;
}


const BUCKET = { serious: ["Seriously late", "high"], late: ["Late now", "medium"], early: ["Early warning", "info"] };
const usd = (v) => "$" + Math.round(v).toLocaleString();

function Spark({ values }) {
  if (!values || !values.length) return null;
  const col = (v) => (v >= 30 ? cv("--red") : v > 0 ? cv("--amber") : cv("--green"));
  const w = 9, h = 22, max = 90;
  return html`<svg width=${values.length * w} height=${h} role="img" aria-label=${"Days late, last " + values.length + " payments: " + values.join(", ")}>
    ${values.map((v, i) => { const bh = v === 0 ? 2 : Math.max(4, Math.min(h, (Math.min(v, max) / max) * h));
      return html`<rect key=${i} x=${i * w} y=${h - bh} width=${w - 2} height=${bh} fill=${col(v)}><title>${v} days late</title></rect>`; })}
  </svg>`;
}

function downloadCsv(rows) {
  const head = ["rank", "loan_id", "officer", "branch", "bucket", "outstanding", "days_late", "risk", "expected_exposure", "why", "suggested_action"];
  const esc = (v) => '"' + String(v == null ? "" : v).replace(/"/g, '""') + '"';
  const lines = rows.map((r) => [r.rank, r.loan_id, r.officer, r.branch, BUCKET[r.bucket][0], r.outstanding.toFixed(0), r.dpd,
    r.risk == null ? "" : r.risk.toFixed(3), r.expected.toFixed(0), r.reasons.join("; "), r.action].map(esc).join(","));
  const blob = new Blob([head.join(",") + "\n" + lines.join("\n")], { type: "text/csv" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "action_queue.csv"; a.click();
}

function QueueDetail({ id, qs, onClose }) {
  const { data, err } = useApi("/api/queue/loan", qs + "&id=" + encodeURIComponent(id));
  const config = useMemo(() => data && data.installments ? { type: "bar", data: { labels: data.installments.map((i) => "#" + i.no),
    datasets: [{ label: "Days late", data: data.installments.map((i) => i.late == null ? 0 : i.late),
      backgroundColor: data.installments.map((i) => i.late == null ? cv("--line") : i.late >= 30 ? cv("--red") : i.late > 0 ? cv("--amber") : cv("--green")) }] },
    options: { maintainAspectRatio: false, scales: { y: { beginAtZero: true, title: { display: true, text: "Days late (as of date)" } } },
      plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => data.installments[c.dataIndex].state + " (due " + data.installments[c.dataIndex].due + ")" } } } } } : null, [data]);
  const [copied, setCopied] = useState(false);
  return html`<section class="card panel" id="card-qdetail">
    <div class="panelhead"><h2>${id}: the full picture</h2><button class="x" onClick=${onClose}>Close</button></div>
    ${err ? html`<div class="banner error">${err}</div>` : null}
    ${!data ? html`<p class="empty">Loading…</p>` : html`<div class="grid3">
      <div><h3>Loan</h3><table class="tbl small"><tbody>
        <tr><td>Officer</td><td>${data.officer} (${data.branch})</td></tr><tr><td>Sector</td><td>${data.sector}</td></tr>
        <tr><td>Loan cycle</td><td>${data.cycle}</td></tr><tr><td>Amount / outstanding</td><td>${usd(data.amount)} / ${usd(data.outstanding)}</td></tr>
        <tr><td>Term / disbursed</td><td>${data.term} months / ${data.disbursed}</td></tr>
        <tr><td>Days late now</td><td>${data.dpd}</td></tr>
        <tr><td>Risk of 30+ days late in 60 days</td><td>${data.bucket === "serious" ? "Already 30+ days late" : data.risk == null ? "n/a" : pct(data.risk)}</td></tr></tbody></table>
        <h3>Client's other loans</h3>
        ${data.previous_loans.length ? html`<table class="tbl small"><tbody>${data.previous_loans.map((p) => html`<tr key=${p.loan_id}>
          <td>Cycle ${p.cycle}</td><td>${usd(p.amount)}</td><td>${p.outcome}</td></tr>`)}</tbody></table>` : html`<div class="empty">None on record.</div>`}</div>
      <div><h3>Payment timeline</h3>${config ? html`<${ChartCanvas} config=${config} height=${220} />` : html`<div class="empty">No installments yet.</div>`}
        <h3>Why it is here</h3>
        ${data.reasons.length ? html`<ul class="notes">${data.reasons.map((r) => html`<li key=${r} style=${{ cursor: "default" }}><span>${r}</span></li>`)}</ul>`
          : html`<div class="empty">No standout reasons.</div>`}</div>
      <div><h3>Suggested action</h3><p><strong>${data.action}</strong></p>
        <h3>Call note (edit before use)</h3><div class="note">${data.note}</div>
        <button class="x" style=${{ marginTop: 8 }} onClick=${() => { navigator.clipboard && navigator.clipboard.writeText(data.note); setCopied(true); }}>${copied ? "Copied" : "Copy note"}</button></div>
    </div>`}
  </section>`;
}

function TrustPanel({ qs }) {
  const [open, setOpen] = useState(false);
  return html`<section class="card" id="card-trust" style=${{ marginBottom: 14 }}>
    <div class="panelhead"><h2>Can I trust this? How the early-warning model performed on months it never saw</h2>
      <button class="x" onClick=${() => setOpen(!open)}>${open ? "Hide" : "Show"}</button></div>
    ${open ? html`<${TrustBody} qs=${qs} />` : html`<div class="sub">Backtest results, calibration and a fairness check. Open before relying on any score.</div>`}
  </section>`;
}

function TrustBody({ qs }) {
  const { data, err } = useApi("/api/queue/model", qs);
  const cal = useMemo(() => data && data.ready && data.eval ? { type: "bar", data: { labels: data.eval.calibration.map((c) => "D" + c.decile),
    datasets: [{ label: "Predicted", data: data.eval.calibration.map((c) => c.predicted), backgroundColor: cv("--blue") },
               { label: "Actually happened", data: data.eval.calibration.map((c) => c.actual), backgroundColor: cv("--amber") }] },
    options: { maintainAspectRatio: false, scales: { y: { ticks: { callback: pctTick }, beginAtZero: true }, x: { title: { display: true, text: "Risk decile (D10 = highest predicted risk)" } } },
      plugins: { tooltip: { callbacks: { label: (c) => c.dataset.label + ": " + pct(c.parsed.y) } } } } } : null, [data]);
  if (err && !data) return html`<div class="banner error">${err}</div>`;
  if (!data) return html`<p class="empty">Loading…</p>`;
  if (!data.ready || !data.eval) return html`<p class="empty">${data.reason || "Not enough history to test the model before this date."}</p>`;
  const e = data.eval, card = (l, v, sub) => html`<div class="kpi"><div class="lbl"><span>${l}</span></div><div class="val">${v}</div><div class="dlt">${sub || ""}</div></div>`;
  return html`<${React.Fragment}>
    <div class="sub">Trained on snapshots through ${e.train_through}, tested on ${e.test_from} to ${e.test_to} (${e.test_months} months, ${e.test_rows.toLocaleString()} loan-months).
      A 60-day gap separates training labels from test dates, so nothing leaks. Target: a loan on time today is 30+ days late 60 days later.</div>
    <div class="kpis">
      ${card("Ranking quality (AUC)", e.auc.toFixed(2), "simple benchmark model: " + e.auc_benchmark.toFixed(2))}
      ${card("Precision of early warnings", pct(e.precision), "base rate " + pct(e.base_rate) + (e.lift ? " (" + e.lift.toFixed(1) + "x better than random)" : ""))}
      ${card("Recall", pct(e.recall, 0), "of loans that later went 30+ days late, share flagged")}
      ${card("Top 50 each month", e.top50_hits_per_month == null ? "n/a" : e.top50_hits_per_month.toFixed(1) + " hits", "of 50 highest-risk on-time loans turned 30+ late")}
    </div>
    <div class="grid2"><div><h3 style=${{ fontSize: 13, color: "var(--muted)" }}>Calibration: do predicted risks match reality?</h3>${cal ? html`<${ChartCanvas} config=${cal} height=${240} />` : null}</div>
      <div><h3 style=${{ fontSize: 13, color: "var(--muted)" }}>Fairness check: who gets flagged?</h3>
        <div class="tblwrap"><table class="tbl small"><thead><tr><th>Group</th><th>Loan-months</th><th>Actual rate</th><th>Flag rate</th><th>Precision</th><th>Recall</th></tr></thead><tbody>
          ${e.fairness.map((f) => html`<tr key=${f.attribute + f.group}><td>${f.attribute.replace("_", " ")}: ${f.group}</td><td>${f.rows.toLocaleString()}</td>
            <td>${pct(f.actual_rate)}</td><td>${pct(f.flag_rate)}</td><td>${pct(f.precision)}</td><td>${pct(f.recall, 0)}</td></tr>`)}</tbody></table></div>
        <div class="sub" style=${{ marginTop: 6 }}>Gender, refugee status and country are not model inputs. Similar flag rates are reassuring; gaps in recall mean the model
          catches problems in some groups less often. Small groups are noisy.</div></div></div>
    <div class="banner">Honest limits: this is synthetic data in which a share of defaults arrive with no warning signs, so recall cannot approach 100%. About ${pct(1 - e.recall, 0)} of
      the loans that went late were not flagged. Scores support an officer's judgement; they do not replace it.</div>
  <//>`;
}

function QueuePage({ qs }) {
  const [officer, setOfficer] = useState("");
  const [bucket, setBucket] = useState("");
  const [capacity, setCapacity] = useState(10);
  const [selected, setSelected] = useState(null);
  const q = qs + "&capacity=" + capacity + (officer ? "&officer=" + encodeURIComponent(officer) : "") + (bucket ? "&bucket=" + bucket : "");
  const { data, err } = useApi("/api/queue", q);
  const pick = useMemo(() => (id) => { setSelected(id); setTimeout(() => { const el = document.getElementById("card-qdetail"); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 350); }, []);
  if (err && !data) return html`<div class="banner error">${err}</div>`;
  if (!data) return html`<p class="empty">Preparing the early-warning model (first load takes a few seconds)…</p>`;
  if (data.locked) return html`<div class="card"><h2>Action queue is locked</h2><p>${data.message}</p>
    <p class="sub">Why: a useful early-warning list needs payment history. Without it, the page would only rank clients by static traits such as loan size and sector, which is weak guidance.</p></div>`;
  if (data.empty) return html`<p class="empty">No loans on book for these filters.</p>`;
  const sm = data.summary, card = (l, v, sub) => html`<div class="kpi"><div class="lbl"><span>${l}</span></div><div class="val">${v}</div><div class="dlt">${sub || ""}</div></div>`;
  const b = (k) => sm.pool[k];
  return html`<${React.Fragment}>
    ${err ? html`<div class="banner error">${err}</div>` : null}
    ${!data.model_ready ? html`<div class="banner">There is not enough history before this date to train the early-warning model, so only loans already late are listed.</div>` : null}
    <div class="filters">
      <label>Officer<select value=${officer} onChange=${(e) => { setOfficer(e.target.value); setSelected(null); }}><option value="">All officers</option>
        ${data.officers.map((o) => html`<option key=${o} value=${o}>${o}</option>`)}</select></label>
      <label>Bucket<select value=${bucket} onChange=${(e) => setBucket(e.target.value)}><option value="">All buckets</option>
        ${Object.keys(BUCKET).map((k) => html`<option key=${k} value=${k}>${BUCKET[k][0]}</option>`)}</select></label>
      <label>Loans per officer<input type="number" min="1" max="50" value=${capacity} onChange=${(e) => setCapacity(Math.min(50, Math.max(1, +e.target.value || 10)))} /></label>
    </div>
    <div class="kpis">
      ${card("In this week's queue", sm.queue_loans, "of " + sm.pool_loans + " loans needing attention")}
      ${card("Seriously late (30+ days)", b("serious").loans, usd(b("serious").exposure) + " outstanding")}
      ${card("Late now (1-29 days)", b("late").loans, usd(b("late").exposure) + " outstanding")}
      ${card("Early warning", b("early").loans, usd(b("early").exposure) + " outstanding")}
      ${card("Newly late this week", sm.newly_late_this_week, "were on time 7 days ago")}
    </div>
    <section class="card" id="card-queue" style=${{ marginBottom: 14 }}>
      <div class="panelhead"><h2>This week's queue</h2><button class="x" onClick=${() => downloadCsv(data.rows)}>Download CSV</button></div>
      <div class="sub">Ordered by bucket, then by expected exposure (risk × outstanding; for loans already 30+ days late the risk is 100%). Showing at most ${data.capacity} per officer. Click a row for the full picture.</div>
      ${data.rows.length ? html`<div class="tblwrap"><table class="tbl"><thead><tr>
        <th>#</th><th>Loan</th><th>Officer</th><th>Bucket</th><th>Outstanding</th><th>Days late</th><th>Last payments</th><th>Risk</th><th>Expected</th><th>Why</th><th>Suggested action</th></tr></thead><tbody>
        ${data.rows.map((r) => html`<tr key=${r.loan_id} class=${r.loan_id === selected ? "sel" : ""} onClick=${() => pick(r.loan_id)}>
          <td>${r.rank}</td><td>${r.loan_id}</td><td>${r.officer}</td>
          <td><span class=${"pill " + BUCKET[r.bucket][1]}>${BUCKET[r.bucket][0]}</span>${r.new_this_week ? html`<span class="tag" style=${{ marginLeft: 6 }}>new</span>` : null}</td>
          <td>${usd(r.outstanding)}</td>
          <td>${r.dpd}${r.dpd_change_7d ? html`<span class=${r.dpd_change_7d > 0 ? "neg" : "pos"} style=${{ fontSize: 12, marginLeft: 6 }}>${r.dpd_change_7d > 0 ? "▲" : "▼"}${Math.abs(r.dpd_change_7d)}</span>` : null}</td>
          <td><${Spark} values=${r.recent} /></td>
          <td>${r.risk == null ? "100%" : pct(r.risk)}</td><td>${usd(r.expected)}</td>
          <td class="wrap">${r.reasons.join("; ")}</td><td class="wrap">${r.action}</td></tr>`)}</tbody></table></div>`
        : html`<div class="empty">Nothing in the queue for these filters.</div>`}
    </section>
    ${selected ? html`<${QueueDetail} id=${selected} qs=${qs} onClose=${() => setSelected(null)} />` : null}
    <${TrustPanel} qs=${qs} />
    <footer class="defs"><strong>How the queue works</strong><ul>
      <li>Seriously late and Late now come straight from payment records as of the chosen date; no model is involved.</li>
      <li>Early warning flags loans that are on time today but sit in the top ${(data.rules.early_top_share * 100).toFixed(0)}% of predicted risk of reaching 30+ days late within ${data.rules.horizon_days} days, and at least ${data.rules.early_min_lift}x the average risk. Nearly repaid loans (under 10% outstanding) are skipped.</li>
      <li>Suggested actions are fixed rules: 90+ days escalate; 60-89 visit within 3 days; 30-59 visit this week; 1-29 call within 2 days; early warning gets a courtesy call before the next due date.</li>
      <li>Reasons are the largest contributors to each loan's score. They show what drives the score, not why the client is struggling; only a conversation reveals that.</li>
      <li>Collections should follow client-protection practice: respectful, consistent contact, and fair treatment of vulnerable clients.</li>
      <li>Synthetic data. Outstanding principal is estimated from installments (no balance column).</li>
    </ul></footer>
  <//>`;
}

function App() {
  const [meta, setMeta] = useState(null);
  const [page, setPage] = useState(location.hash === "#scorecard" ? "scorecard" : location.hash === "#queue" ? "queue" : "overview");
  const [f, setF] = useState({ country: "", branch: "", sector: "" });
  const [asOf, setAsOf] = useState("");
  const [lim, setLim] = useState({ par30: 10, par90: 5 });
  const [err, setErr] = useState(null);

  useEffect(() => {
    fetch("/api/meta").then((r) => r.json().then((j) => ({ ok: r.ok, j })))
      .then(({ ok, j }) => { if (!ok) throw new Error(j.error || "Could not load data"); setMeta(j); setAsOf(j.as_of.max);
        setLim({ par30: j.default_limits.par30 * 100, par90: j.default_limits.par90 * 100 }); })
      .catch((e) => setErr(e.message));
  }, []);
  const go = (p) => { setPage(p); history.replaceState(null, "", "#" + p); };

  if (err) return html`<div class="wrap"><div class="banner error">${err}</div></div>`;
  if (!meta || !asOf) return html`<div class="wrap"><p>Loading…</p></div>`;
  const limits = { par30: lim.par30 / 100, par90: lim.par90 / 100 };
  const base = new URLSearchParams({ as_of: asOf });
  Object.entries(f).forEach(([k, v]) => v && base.set(k, v));
  const overviewQs = base.toString() + "&par30=" + limits.par30 + "&par90=" + limits.par90;
  const sel = (key, label) => html`<label>${label}
    <select value=${f[key]} onChange=${(e) => setF({ ...f, [key]: e.target.value })}>
      <option value="">All</option>${meta.filters[key].map((v) => html`<option key=${v} value=${v}>${v}</option>`)}
    </select></label>`;
  const tab = (p, label) => html`<button class=${page === p ? "on" : ""} onClick=${() => go(p)}>${label}</button>`;
  return html`<div class="wrap">
    <header class="top">
      <h1>${page === "overview" ? "Portfolio overview" : page === "scorecard" ? "Officer & branch scorecard" : "Action queue"}</h1>
      <span class="badge syn">Synthetic data</span>
      <span class="badge">${meta.mode === "full" ? "Loans + repayments" : "Loans only"}</span>
    </header>
    <nav class="seg-tabs nav">${tab("overview", "Portfolio overview")}${tab("scorecard", "Officer & branch scorecard")}${tab("queue", "Action queue")}</nav>
    <div class="filters">
      <label>As of<input type="date" value=${asOf} min=${meta.as_of.min} max=${meta.as_of.max}
        onChange=${(e) => e.target.value && setAsOf(e.target.value)} /></label>
      ${sel("country", "Country")}${sel("branch", "Branch")}${sel("sector", "Sector")}
      ${page === "overview" ? html`<${React.Fragment}>
        <label>PAR30 limit (%)<input type="number" min="1" max="50" step="0.5" value=${lim.par30}
          onChange=${(e) => setLim({ ...lim, par30: +e.target.value || lim.par30 })} /></label>
        <label>PAR90 limit (%)<input type="number" min="1" max="50" step="0.5" value=${lim.par90}
          onChange=${(e) => setLim({ ...lim, par90: +e.target.value || lim.par90 })} /></label><//>` : null}
    </div>
    ${meta.data_quality.map((d, i) => html`<div class="banner" key=${i}>${d.text}</div>`)}
    ${page === "overview" ? html`<${OverviewPage} qs=${overviewQs} limits=${limits} />` : page === "scorecard" ? html`<${ScorecardPage} qs=${base.toString()} />` : html`<${QueuePage} qs=${base.toString()} />`}
  </div>`;
}

ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
