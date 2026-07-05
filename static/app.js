/* Showtime — Prop Probability Lab (vanilla JS + SVG, no dependencies) */
"use strict";

const $ = (s) => document.querySelector(s);
const state = {
  sport: "nfl",
  player: null,       // {id, name, position, team}
  markets: [],
  market: null,
  side: "over",
  nextGame: null,
  teams: [],
  lastResult: null,
};

const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const fmtPct = (x) => (x == null ? "—" : `${Math.round(x * 100)}%`);
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

/* ---------- tooltip ---------- */
const tip = $("#tooltip");
function showTip(html, x, y) {
  tip.innerHTML = html;
  tip.style.display = "block";
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.min(x + 14, window.innerWidth - w - 8) + "px";
  tip.style.top = Math.max(8, Math.min(y - h - 10, window.innerHeight - h - 8)) + "px";
}
function hideTip() { tip.style.display = "none"; }

/* ---------- boot ---------- */
async function boot() {
  const meta = await api("/api/meta");
  $("#disclaimer-text").innerHTML =
    `<strong>Important:</strong> ${esc(meta.disclaimer)} ` +
    (meta.sample_data ? "All names, teams, and statistics shown are <strong>synthetic sample data</strong> for product demonstration." : "");
  const newest = meta.freshness.reduce((a, b) => (a.last_updated_at > b.last_updated_at ? a : b), meta.freshness[0]);
  if (newest) {
    const ts = /Z$|[+-]\d\d:\d\d$/.test(newest.last_updated_at) ? newest.last_updated_at : newest.last_updated_at + "Z";
    const age = Math.round((Date.now() - new Date(ts)) / 60000);
    $("#freshness").textContent = `Data: updated ${age < 90 ? age + "m" : Math.round(age / 60) + "h"} ago`;
    $("#freshness").title = meta.freshness.map((f) => `${f.source}: ${f.last_updated_at} UTC`).join("\n");
  }
  await loadTeams();
}

async function loadTeams() {
  state.teams = await api(`/api/teams?sport=${state.sport}`);
  const sel = $("#ctx-opponent");
  sel.innerHTML = `<option value="">—</option>` +
    state.teams.map((t) => `<option value="${t.id}">${esc(t.abbr)}</option>`).join("");
}

/* ---------- selection flow ---------- */
$("#sport-seg").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  document.querySelectorAll("#sport-seg button").forEach((x) => x.classList.toggle("active", x === b));
  state.sport = b.dataset.sport;
  state.player = null; state.market = null;
  $("#player-search").value = "";
  $("#market").innerHTML = "<option>Pick a player first</option>"; $("#market").disabled = true;
  $("#line").value = ""; $("#line").disabled = true;
  $("#evaluate").disabled = true;
  $("#ctx-venue-field").classList.toggle("hidden", state.sport === "nba");
  $("#ctx-wind-field").classList.toggle("hidden", state.sport === "nba");
  $("#ctx-note").textContent = "";
  await loadTeams();
});

$("#side-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  document.querySelectorAll("#side-seg button").forEach((x) => x.classList.toggle("active", x === b));
  state.side = b.dataset.side;
});

const searchInput = $("#player-search"), searchList = $("#player-list");
let searchTimer;
searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = searchInput.value.trim();
    const players = await api(`/api/players?sport=${state.sport}&q=${encodeURIComponent(q)}`);
    searchList.innerHTML = players.slice(0, 12).map((p) =>
      `<div data-id="${p.id}">${esc(p.name)}<span class="meta">${esc(p.position)} · ${esc(p.team)}</span></div>`).join("") ||
      `<div class="meta" style="padding:8px 12px">No matches</div>`;
    searchList.classList.remove("hidden");
    searchList.querySelectorAll("div[data-id]").forEach((el) => {
      el.addEventListener("click", () => selectPlayer(players.find((p) => p.id == el.dataset.id)));
    });
  }, 150);
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-wrap")) searchList.classList.add("hidden");
});

async function selectPlayer(p) {
  state.player = p;
  searchInput.value = `${p.name} (${p.position} · ${p.team})`;
  searchList.classList.add("hidden");
  const [mk, ng] = await Promise.all([
    api(`/api/players/${p.id}/markets`),
    api(`/api/players/${p.id}/next_game`),
  ]);
  state.markets = mk.markets;
  state.nextGame = ng.game;
  const sel = $("#market");
  sel.disabled = false;
  sel.innerHTML = state.markets.map((m) =>
    `<option value="${m.key}">${esc(m.label)}${m.recent_avg != null && !m.binary ? ` (avg ${m.recent_avg})` : ""}</option>`).join("");
  applyContextDefaults();
  onMarketChange();
}

function applyContextDefaults() {
  const g = state.nextGame;
  if (g) {
    $("#ctx-opponent").value = g.opponent_team_id;
    $("#ctx-homeaway").value = g.home_away;
    $("#ctx-dome").value = g.is_dome ? "dome" : "outdoor";
    $("#ctx-wind").value = g.wind_mph ?? "";
    $("#ctx-rest").value = g.rest_days ?? "";
    $("#ctx-note").textContent =
      `Auto-filled from next scheduled sample game: ${g.home_away === "home" ? "vs" : "at"} ${g.opponent} on ${g.date}` +
      (g.wind_mph != null ? `, forecast wind ${g.wind_mph} mph` : "") + ". Edit any field to test a scenario.";
  } else {
    $("#ctx-note").textContent = "No scheduled game found — set the context manually.";
  }
}

function onMarketChange() {
  const key = $("#market").value;
  state.market = state.markets.find((m) => m.key === key);
  const lineEl = $("#line");
  lineEl.disabled = state.market.binary;
  if (state.market.binary) { lineEl.value = 0.5; }
  else {
    const posted = state.nextGame?.posted_lines?.find((l) => l.market === key);
    lineEl.value = posted ? posted.line :
      (state.market.recent_avg != null ? Math.round(state.market.recent_avg * 2) / 2 + 0.5 : "");
  }
  $("#evaluate").disabled = false;
}
$("#market").addEventListener("change", onMarketChange);

/* ---------- evaluate ---------- */
$("#evaluate").addEventListener("click", async () => {
  const body = {
    player_id: state.player.id,
    market: state.market.key,
    line: parseFloat($("#line").value),
    side: state.side,
    opponent_team_id: $("#ctx-opponent").value ? +$("#ctx-opponent").value : null,
    home_away: $("#ctx-homeaway").value || null,
    is_dome: state.sport === "nba" ? true : ($("#ctx-dome").value ? $("#ctx-dome").value === "dome" : null),
    wind_mph: $("#ctx-wind").value !== "" && state.sport === "nfl" ? +$("#ctx-wind").value : null,
    rest_days: $("#ctx-rest").value !== "" ? +$("#ctx-rest").value : null,
    game_id: state.nextGame?.game_id ?? null,
    season: state.nextGame?.season ?? null,
    log: true,
  };
  if (Number.isNaN(body.line)) return;
  $("#loading").classList.remove("hidden");
  try {
    const res = await api("/api/evaluate", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    state.lastResult = res;
    renderResults(res);
  } finally {
    $("#loading").classList.add("hidden");
  }
});

/* ---------- rendering ---------- */
function renderResults(r) {
  $("#results").classList.remove("hidden");
  renderSummary(r);
  renderFactors(r);
  renderTrend(r);
  renderWindows(r);
  renderDistribution(r);
  $("#results").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderSummary(r) {
  const conf = { high: "●", medium: "◐", low: "○" }[r.confidence];
  const oddsTxt = r.fair_odds > 0 ? `+${r.fair_odds}` : r.fair_odds;
  const lineTxt = state.market.binary ? "" : ` ${r.line}`;
  $("#summary-card").innerHTML = `
    <div class="hero-label">${esc(state.player.name)} · ${esc(r.market_label)} — <strong>${r.side.toUpperCase()}${lineTxt}</strong></div>
    <div class="hero-num">${r.probability_pct}%</div>
    <div class="hero-sub">estimated probability · fair odds ${oddsTxt} (no vig)</div>
    <div class="hero-sub">baseline ${fmtPct(r.baseline.shrunk_baseline)} from ${r.baseline.games_in_log} games
      (${r.baseline.effective_n} effective after recency weighting)</div>
    <span class="chip ${r.confidence}">${conf} ${r.confidence.toUpperCase()} CONFIDENCE</span>
    <ul class="reasons">${r.confidence_reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
    ${r.flags.length ? `<div class="flagline">⚠ ${r.flags.map((f) => esc(f.replace("_", ": "))).join(" · ")}</div>` : ""}
  `;
}

function renderFactors(r) {
  const maxAbs = Math.max(2, ...r.factors.map((f) => Math.abs(f.delta_pp)));
  const rows = r.factors.map((f) => {
    const w = Math.abs(f.delta_pp) / maxAbs * 50; // % of half-track
    const pos = f.delta_pp >= 0;
    const bar = f.informational ? "" :
      `<div class="bar" style="${pos ? `left:50%;` : `right:50%;`}width:${w}%;background:${pos ? "var(--div-pos)" : "var(--div-neg)"};
        border-radius:${pos ? "0 4px 4px 0" : "4px 0 0 4px"}"></div>`;
    return `
      <div class="factor-row">
        <div class="factor-name">${esc(f.label)}${f.informational ? `<span class="info">context only — not weighted</span>` : ""}</div>
        <div class="fbar"><div class="mid"></div>${bar}</div>
        <div class="factor-val" style="color:${f.informational ? "var(--muted)" : "var(--text-primary)"}">
          ${f.informational ? "·" : (f.delta_pp > 0 ? "+" : "") + f.delta_pp + "pp"}</div>
        <div class="factor-evidence">${esc(f.evidence)}${f.flags.includes("small_sample") ? `<span class="small-flag">SMALL SAMPLE</span>` : ""}</div>
      </div>`;
  }).join("");
  $("#factors").innerHTML = rows || `<div class="loading">No contextual factors available — set opponent/venue above.</div>`;
}

/* Trend chart: game log values vs the line, hit/miss encoded on the dots. */
function renderTrend(r) {
  const games = r.game_log;
  $("#trend-title").textContent = `Last ${games.length} games vs line ${r.line} (${state.market.label})`;
  if (!games.length) { $("#trend-chart").innerHTML = ""; return; }
  const W = 720, H = 240, padL = 44, padR = 16, padT = 14, padB = 30;
  const vals = games.map((g) => g.value);
  const yMax = Math.max(...vals, r.line) * 1.12 || 1;
  const yMin = Math.min(0, Math.min(...vals));
  const x = (i) => padL + (games.length === 1 ? 0.5 : i / (games.length - 1)) * (W - padL - padR);
  const y = (v) => padT + (1 - (v - yMin) / (yMax - yMin)) * (H - padT - padB);

  const over = cssVar("--div-pos"), under = cssVar("--div-neg"), surface = cssVar("--surface-1");
  const ticks = niceTicks(yMin, yMax, 4);
  const grid = ticks.map((t) =>
    `<line x1="${padL}" x2="${W - padR}" y1="${y(t)}" y2="${y(t)}" stroke="${cssVar("--grid")}" stroke-width="1"/>
     <text x="${padL - 8}" y="${y(t) + 4}" text-anchor="end" font-size="11" fill="${cssVar("--muted")}" style="font-variant-numeric:tabular-nums">${t}</text>`).join("");
  const path = games.map((g, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(g.value).toFixed(1)}`).join("");
  const dots = games.map((g, i) => {
    const hit = g.value > r.line;
    return `<circle data-i="${i}" cx="${x(i).toFixed(1)}" cy="${y(g.value).toFixed(1)}" r="4.5"
      fill="${hit ? over : under}" stroke="${surface}" stroke-width="2"/>`;
  }).join("");
  const lineY = y(r.line);
  const xIdx = games.length > 1 ? [0, Math.floor((games.length - 1) / 2), games.length - 1] : [];
  const xLabels = xIdx.map((i, k) =>
    `<text x="${x(i)}" y="${H - 8}" text-anchor="${k === 0 ? "start" : k === xIdx.length - 1 ? "end" : "middle"}"
       font-size="11" fill="${cssVar("--muted")}">${games[i].date}</text>`).join("");

  $("#trend-chart").innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Game log versus the selected line">
      ${grid}
      <line x1="${padL}" x2="${W - padR}" y1="${lineY}" y2="${lineY}" stroke="${cssVar("--text-secondary")}" stroke-width="1.5"/>
      <text x="${W - padR}" y="${lineY - 6}" text-anchor="end" font-size="11" font-weight="600" fill="${cssVar("--text-secondary")}">line ${r.line}</text>
      <path d="${path}" fill="none" stroke="${cssVar("--series-1")}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" opacity="0.55"/>
      ${dots}
      <line id="crosshair" y1="${padT}" y2="${H - padB}" stroke="${cssVar("--baseline")}" stroke-width="1" visibility="hidden"/>
      ${xLabels}
    </svg>`;
  $("#trend-legend").innerHTML = `
    <span class="key"><span class="swatch" style="background:${over}"></span>over the line</span>
    <span class="key"><span class="swatch" style="background:${under}"></span>under the line</span>
    <span class="key"><span class="line-key" style="border-color:${cssVar("--text-secondary")}"></span>selected line ${r.line}</span>`;

  // crosshair + tooltip
  const svg = $("#trend-chart svg"), cross = svg.querySelector("#crosshair");
  svg.addEventListener("mousemove", (e) => {
    const rect = svg.getBoundingClientRect();
    const px = (e.clientX - rect.left) / rect.width * W;
    let best = 0, bd = 1e9;
    games.forEach((g, i) => { const d = Math.abs(x(i) - px); if (d < bd) { bd = d; best = i; } });
    const g = games[best];
    cross.setAttribute("x1", x(best)); cross.setAttribute("x2", x(best));
    cross.setAttribute("visibility", "visible");
    showTip(`
      <div class="t-title">${g.date} · ${g.home_away === "home" ? "vs" : "at"} ${esc(g.opponent)}</div>
      <div>${g.value} ${esc(state.market.unit)} — <strong style="color:${g.value > r.line ? over : under}">${g.value > r.line ? "OVER" : g.value < r.line ? "UNDER" : "PUSH"}</strong> ${r.line}</div>
      <div class="t-sub">${g.is_dome ? "dome" : (g.wind_mph != null ? `wind ${g.wind_mph} mph` : "outdoor")}
        · rest ${g.rest_days ?? "—"}d · opp def rank ${g.opp_def_rank ?? "—"}</div>`,
      e.clientX, e.clientY);
  });
  svg.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });

  // accessible table view
  $("#trend-table").innerHTML = `
    <table class="data">
      <thead><tr><th>Date</th><th>Opp</th><th>H/A</th><th class="num">${esc(state.market.unit)}</th><th>Result</th><th class="num">Wind</th><th class="num">Rest</th><th class="num">Opp def rank</th></tr></thead>
      <tbody>${games.map((g) => `<tr><td>${g.date}</td><td>${esc(g.opponent)}</td><td>${g.home_away}</td>
        <td class="num">${g.value}</td><td>${g.value > r.line ? "over" : g.value < r.line ? "under" : "push"}</td>
        <td class="num">${g.wind_mph ?? "—"}</td><td class="num">${g.rest_days ?? "—"}</td><td class="num">${g.opp_def_rank ?? "—"}</td></tr>`).join("")}
      </tbody></table>`;
}
$("#trend-table-btn").addEventListener("click", () => {
  const t = $("#trend-table");
  t.classList.toggle("hidden");
  $("#trend-table-btn").textContent = t.classList.contains("hidden") ? "Show data table" : "Hide data table";
});

function renderWindows(r) {
  $("#windows").innerHTML = `
    <table class="data">
      <thead><tr><th>Window</th><th class="num">Hits</th><th class="num">Games</th><th class="num">Hit rate</th><th></th></tr></thead>
      <tbody>${r.windows.map((w) => {
        const pct = w.rate == null ? null : Math.round(w.rate * 100);
        return `<tr><td>${esc(w.window.replace(/_/g, " "))}${w.small_sample ? `<span class="small-flag">SMALL SAMPLE</span>` : ""}</td>
          <td class="num">${w.hits}</td><td class="num">${w.n}</td><td class="num">${pct == null ? "—" : pct + "%"}</td>
          <td style="width:34%"><div style="height:12px;position:relative;background:var(--div-mid);border-radius:4px">
            ${pct == null ? "" : `<div style="position:absolute;left:0;top:0;bottom:0;width:${pct}%;background:var(--series-1);border-radius:4px 4px 4px 4px"></div>`}
            <div style="position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:var(--baseline)"></div>
          </div></td></tr>`;
      }).join("")}</tbody></table>
    <div class="ctx-note">Vertical mark = 50%. Pushes are excluded from hit rates.</div>`;
}

/* Distribution histogram: where the line sits inside the player's range. */
function renderDistribution(r) {
  const vals = r.game_log.map((g) => g.value);
  $("#dist-title").textContent = `Distribution of ${state.market.label.toLowerCase()} vs line ${r.line}`;
  if (vals.length < 3 || state.market.binary) {
    $("#dist-chart").innerHTML = `<div class="loading">${state.market.binary ? "Distribution view is not meaningful for yes/no props." : "Not enough games."}</div>`;
    return;
  }
  const nb = Math.min(10, Math.max(5, Math.round(Math.sqrt(vals.length) * 1.5)));
  const lo = Math.min(...vals, r.line), hi = Math.max(...vals, r.line) + 1e-9;
  const step = (hi - lo) / nb;
  const bins = Array.from({ length: nb }, (_, i) => ({ lo: lo + i * step, hi: lo + (i + 1) * step, n: 0 }));
  vals.forEach((v) => { bins[Math.min(nb - 1, Math.floor((v - lo) / step))].n++; });
  const W = 460, H = 200, padL = 30, padR = 12, padT = 12, padB = 26;
  const maxN = Math.max(...bins.map((b) => b.n));
  const bw = (W - padL - padR) / nb;
  const barW = Math.min(24, bw - 2); // 2px surface gap between bars
  const xPos = (v) => padL + (v - lo) / (hi - lo) * (W - padL - padR);
  const bars = bins.map((b, i) => {
    const h = b.n / maxN * (H - padT - padB);
    const bx = padL + i * bw + (bw - barW) / 2;
    const by = H - padB - h;
    return `<path data-b="${i}" d="${roundedTopRect(bx, by, barW, h, 4)}" fill="${cssVar("--series-1")}"/>`;
  }).join("");
  const lineX = xPos(r.line);
  $("#dist-chart").innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Histogram of stat values with the selected line marked">
      <line x1="${padL}" x2="${W - padR}" y1="${H - padB}" y2="${H - padB}" stroke="${cssVar("--baseline")}" stroke-width="1"/>
      ${bars}
      <line x1="${lineX}" x2="${lineX}" y1="${padT}" y2="${H - padB}" stroke="${cssVar("--text-secondary")}" stroke-width="1.5"/>
      <text x="${Math.min(lineX + 4, W - 70)}" y="${padT + 10}" font-size="11" font-weight="600" fill="${cssVar("--text-secondary")}">line ${r.line}</text>
      <text x="${padL}" y="${H - 8}" font-size="11" fill="${cssVar("--muted")}">${Math.round(lo)}</text>
      <text x="${W - padR}" y="${H - 8}" text-anchor="end" font-size="11" fill="${cssVar("--muted")}">${Math.round(hi)}</text>
    </svg>`;
  $("#dist-chart").querySelectorAll("path[data-b]").forEach((el) => {
    el.addEventListener("mousemove", (e) => {
      const b = bins[+el.dataset.b];
      showTip(`<div class="t-title">${Math.round(b.lo)}–${Math.round(b.hi)} ${esc(state.market.unit)}</div><div>${b.n} game${b.n === 1 ? "" : "s"}</div>`, e.clientX, e.clientY);
    });
    el.addEventListener("mouseleave", hideTip);
  });
}

function roundedTopRect(x, y, w, h, r) {
  if (h <= r) return `M${x},${y + h}h${w}v${-h}h${-w}z`;
  return `M${x},${y + h} v${-(h - r)} q0,${-r} ${r},${-r} h${w - 2 * r} q${r},0 ${r},${r} v${h - r} z`;
}

function niceTicks(lo, hi, n) {
  const span = hi - lo, step = Math.pow(10, Math.floor(Math.log10(span / n)));
  const err = span / n / step;
  const mult = err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1;
  const s = mult * step, out = [];
  for (let v = Math.ceil(lo / s) * s; v <= hi; v += s) out.push(Math.round(v * 100) / 100);
  return out;
}

/* ---------- calibration ---------- */
$("#calib-btn").addEventListener("click", async () => {
  $("#calibration").innerHTML = `<div class="loading">Replaying historical lines walk-forward — this scores the model only on data it could have known at the time…</div>`;
  const rep = await api(`/api/calibration?sport=${state.sport}&limit=500`);
  const b = rep.backtest;
  if (!b.n) { $("#calibration").innerHTML = `<div class="loading">Not enough resolved lines to backtest.</div>`; return; }
  const predC = cssVar("--series-1"), actC = "#1baf7a"; // categorical slots 1 & 2
  $("#calibration").innerHTML = `
    <div class="stat-tiles">
      <div class="tile"><div class="t-label">Lines scored (${state.sport.toUpperCase()}, over)</div><div class="t-value">${b.n}</div><div class="t-note">walk-forward, no leakage</div></div>
      <div class="tile"><div class="t-label">Brier score</div><div class="t-value">${b.brier}</div><div class="t-note">coin flip = ${b.brier_coin_flip}; lower is better</div></div>
      <div class="tile"><div class="t-label">Log loss</div><div class="t-value">${b.log_loss}</div><div class="t-note">coin flip ≈ 0.693</div></div>
      <div class="tile"><div class="t-label">Live predictions pending</div><div class="t-value">${rep.live.pending}</div><div class="t-note">${rep.live.n} resolved so far</div></div>
    </div>
    <div class="legend">
      <span class="key"><span class="swatch" style="background:${predC}"></span>predicted</span>
      <span class="key"><span class="swatch" style="background:${actC}"></span>actual hit rate</span>
    </div>
    <table class="data">
      <thead><tr><th>Predicted bucket</th><th class="num">n</th><th class="num">Predicted</th><th class="num">Actual</th><th style="width:38%"></th></tr></thead>
      <tbody>${b.bins.map((bin) => `
        <tr><td>${bin.bucket}</td><td class="num">${bin.n}${bin.n < 20 ? `<span class="small-flag">SMALL</span>` : ""}</td>
        <td class="num">${fmtPct(bin.predicted_avg)}</td><td class="num">${fmtPct(bin.actual_rate)}</td>
        <td><div style="position:relative;height:18px">
          <div style="position:absolute;top:1px;height:7px;width:${bin.predicted_avg * 100}%;background:${predC};border-radius:0 3.5px 3.5px 0"></div>
          <div style="position:absolute;top:10px;height:7px;width:${bin.actual_rate * 100}%;background:${actC};border-radius:0 3.5px 3.5px 0"></div>
        </div></td></tr>`).join("")}
      </tbody></table>
    <div class="ctx-note">A calibrated model's actual rate tracks its predicted bucket. Buckets with few lines are flagged — disagreement there is mostly noise.</div>`;
});

/* re-render charts when the OS theme flips so the dark palette is applied */
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if (state.lastResult) renderResults(state.lastResult);
});

boot();
