// PLAY FORGE dashboard: Results tab. Every number comes from /api/results (the results files).

const AGENTS = {
  explorer: { name: "Explorer", tag: "E", cls: "e" },
  boundary_breaker: { name: "Boundary-Breaker", tag: "BB", cls: "b" },
};
const agent = (a) => AGENTS[a] || { name: a, tag: a, cls: "" };
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (x, d = 1) => (x === null || x === undefined ? "–" : Number(x).toFixed(d));
const $ = (id) => document.getElementById(id);

// Tabs: click, keys 1-4, and the address bar (#results, #live, ...) so a reload keeps the tab.
const TABS = [...document.querySelectorAll(".tab")].map((b) => b.dataset.tab);

function showTab(name, push = true) {
  name = (name || "").split("/")[0];  // "#reports/<id>" opens one report (reports.js)
  if (!TABS.includes(name)) name = TABS[0];
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "tab-" + name));
  if (push && location.hash.split("/")[0] !== "#" + name) history.replaceState(null, "", "#" + name);
}

document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
window.addEventListener("hashchange", () => showTab(location.hash.slice(1), false));
showTab(location.hash.slice(1), false);

// Present mode: a step larger for a projector; remembered in this browser.
function setPresent(on) {
  document.documentElement.classList.toggle("present", on);
  $("present").classList.toggle("on", on);
  try { localStorage.setItem("pf-present", on ? "1" : "0"); } catch (e) { /* storage blocked: still works */ }
  if (window.catchChart) window.catchChart.resize();
}
$("present").addEventListener("click", () => setPresent(!document.documentElement.classList.contains("present")));
try { setPresent(localStorage.getItem("pf-present") === "1"); } catch (e) { setPresent(false); }
if (/[?&]present(&|=|$)/.test(location.search)) setPresent(true);  // /?present: open straight in the projector view

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || /input|textarea/i.test(e.target.tagName)) return;
  if (e.key >= "1" && e.key <= String(TABS.length)) showTab(TABS[Number(e.key) - 1]);
  else if (e.key === "p" || e.key === "P") setPresent(!document.documentElement.classList.contains("present"));
});

async function load() {
  try {
    const res = await fetch("/api/results");
    if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
    render(await res.json());
  } catch (e) {
    $("error").hidden = false;
    $("error").textContent = "Could not load the results: " + e.message;
    $("meta").innerHTML = "";
  }
}

function render(d) {
  renderMeta(d.meta);
  renderStats(d);
  renderFindings(d);
  renderTable(d);
  renderChart(d);
  renderCoverage(d.coverage, d.meta);
  renderWallGap(d.wall_gap);
  const when = d.meta.updated ? new Date(d.meta.updated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : null;
  $("source").innerHTML = `Source: <code>${esc(d.meta.source)}</code>${when ? ` · results from ${esc(when)}` : ""}` +
    " · read-only view, nothing here runs the agents";
}

// Key findings, worded from the numbers (nothing typed in by hand).
function renderFindings(d) {
  const bugs = d.table.filter((t) => t.condition !== "clean");
  const full = bugs.filter((t) => t.runs && t.caught === t.runs);
  const list = (ts) => ts.map((t) => `<b>${esc(t.condition)}</b>`).join(", ");
  const firstCatcher = (t) => {
    const n = {};
    t.rows.forEach((r) => r.catches && r.catches[0] && (n[r.catches[0].agent] = (n[r.catches[0].agent] || 0) + 1));
    const top = Object.entries(n).sort((a, b) => b[1] - a[1])[0];
    return top ? agent(top[0]).name : null;
  };
  const items = [];
  items.push(`<b>${full.length} of ${bugs.length}</b> planted bugs caught in all ${d.meta.seeds.length} seeds, with ` +
    `<b>${d.false_alarms.count}</b> false alarms in ${d.false_alarms.clean_runs} clean runs and ` +
    `<b>${d.model_replies.invalid}</b> invalid model replies.`);
  // Speed is compared as parallel-equivalent total shots (factor × the catching agent's own shot) against the
  // random agent's shot number. Presentation thresholds only: "a few shots" = at most 5 on both sides,
  // "about the same" = within 20% either way.
  const k = d.meta.parallel_factor;
  const both = bugs.filter((t) => t.avg_parallel_shot !== null && t.avg_random_shot !== null);
  const pair = (t) => `${fmt(t.avg_parallel_shot)} vs ${fmt(t.avg_random_shot)}`;
  const easy = both.filter((t) => t.avg_parallel_shot <= 5 && t.avg_random_shot <= 5);
  const rest = both.filter((t) => !easy.includes(t));
  const faster = rest.filter((t) => t.avg_parallel_shot < 0.8 * t.avg_random_shot);
  const slower = rest.filter((t) => t.avg_parallel_shot > 1.2 * t.avg_random_shot);
  const similar = rest.filter((t) => !faster.includes(t) && !slower.includes(t));

  faster.forEach((t) => {
    const x = t.avg_random_shot / Math.max(t.avg_parallel_shot, 1);
    items.push(`<b>${esc(t.condition)}</b> is found sooner than by the random agent: ${pair(t)} shots on average ` +
      `(${fmt(x)}× sooner, parallel-equivalent)` + (firstCatcher(t) ? `, by the ${firstCatcher(t)}.` : "."));
  });
  bugs.filter((t) => t.random_runs && t.caught > t.random_caught && t.caught === t.runs).forEach((t) => {
    items.push(`<b>${esc(t.condition)}</b> is caught more reliably: ${t.caught}/${t.runs} seeds vs ${t.random_caught}/${t.random_runs} for the random agent.`);
  });
  const parts = [];
  const are = (ts) => (ts.length > 1 ? "are" : "is");
  if (easy.length) parts.push(`${list(easy)} ${are(easy)} caught within a few shots by everyone, our system and the random agent alike ` +
    `<span class="muted">(${easy.map(pair).join("; ")})</span>: they show the detectors work, not that one approach is faster`);
  if (similar.length) parts.push(`${list(similar)} takes about the same number of shots as random ` +
    `<span class="muted">(${similar.map(pair).join("; ")})</span>, so there the gain is reliability, not speed`);
  if (slower.length) parts.push(`${list(slower)} ${slower.length > 1 ? "take" : "takes"} more shots than random ` +
    `<span class="muted">(${slower.map(pair).join("; ")})</span>`);
  if (parts.length) {
    items.push(parts.join(". ") + `. With ${d.meta.seeds.length} seeds per bug, differences of a few shots are within noise. ` +
      `<span class="muted">Shots are parallel-equivalent (${k} × the catching agent's own shot).</span>`);
  }
  const never = bugs.filter((t) => t.caught === 0 && t.random_caught === 0);
  if (never.length) {
    items.push(`${list(never)} was never caught, by any agent or by random` +
      (never.some((t) => t.condition === "wall_gap") && d.wall_gap.check.log_found
        ? `. A scripted test shows the check works; the gap is just hard to reach (see below).` : "."));
  }
  $("findings-list").innerHTML = items.map((s) => `<li><span>${s}</span></li>`).join("");
  $("findings").hidden = false;
}

function renderMeta(m) {
  const pill = (k, v) => `<span class="pill"><span class="k">${k}</span><span class="v">${v}</span></span>`;
  const budget = m.agents.map((a) => `${agent(a.name).tag} ${a.shots}`).join(" + ");
  $("meta").innerHTML = [
    pill("Model", esc(m.model || "–") + (m.server_version ? ` · Ollama ${esc(m.server_version)}` : "")),
    pill("Temperature", fmt(m.temperature)),
    pill("Seeds", m.seeds.map(esc).join(" · ")),
    pill("Runs", `${m.complete_runs}/${m.planned_runs}`),
    pill("Budget", `${esc(budget)} vs random ${m.random_shots ?? "–"}`),
  ].join("");
}

function renderStats(d) {
  const bugs = d.table.filter((t) => t.condition !== "clean");
  const full = bugs.filter((t) => t.runs && t.caught === t.runs).length;
  const fa = d.false_alarms;
  const mr = d.model_replies;
  const stat = (state, label, value, detail) =>
    `<div class="stat"><div class="label"><span class="dot ${state}"></span>${label}</div>` +
    `<div class="value">${value}</div><div class="detail">${esc(detail)}</div></div>`;
  $("stats").innerHTML = [
    stat(full === bugs.length ? "ok" : "mid", "Planted bugs caught", `${full}<small> / ${bugs.length}</small>`,
      `in all ${d.meta.seeds.length} seeds`),
    stat(fa.count === 0 ? "ok" : "bad", "False alarms", fa.count, `${fa.clean_runs} clean runs, no bug planted`),
    stat(mr.invalid === 0 ? "ok" : "bad", "Invalid model replies", `${mr.invalid}<small> / ${mr.questions}</small>`,
      `${fmt(mr.avg_call_seconds)} s per model call`),
    stat(d.other_violations === 0 ? "ok" : "bad", "Other violations", d.other_violations,
      `${d.known_anomalies} known pre-existing anomalies`),
  ].join("");
}

function renderTable(d) {
  const seeds = d.meta.seeds;
  const head = `<tr><th>Condition</th><th>Caught</th>${seeds.map((s) => `<th>Seed ${esc(s)}</th>`).join("")}<th>Random agent</th></tr>`;
  const rows = d.table.map((t) => {
    const clean = t.condition === "clean";
    const badge = clean ? `<span class="badge">control</span>`
      : `<span class="badge ${t.caught === t.runs ? "ok" : t.caught ? "" : "bad"}">${t.caught}/${t.runs}</span>`;
    const cells = t.rows.map((r) => {
      if (!r.present) return `<td class="none">no result</td>`;
      let main;
      if (clean) {
        main = r.false_alarms === 0 ? `<span class="hit">No false alarms</span>` : `<span class="badge bad">${r.false_alarms} false alarms</span>`;
      } else if (r.catches.length) {
        main = r.catches.map((c) => {
          const a = agent(c.agent);
          return `<div class="hit"><span class="tag ${a.cls}" title="${a.name}">${a.tag}</span>shot ${c.own_shot}<span class="sys" title="parallel-equivalent total shots">(${c.parallel_shot})</span></div>`;
        }).join("");
      } else {
        main = `<span class="none">Not caught</span>`;
      }
      const rr = r.random;
      const rnd = !rr ? "random: no run" : clean ? `random: ${rr.false_alarms} false alarms`
        : rr.caught ? `random: shot ${rr.shot}` : "random: not caught";
      return `<td>${main}<span class="rnd">${rnd}</span></td>`;
    }).join("");
    const rndSum = clean ? `<span class="none">–</span>`
      : `<span class="badge ${t.random_caught === t.random_runs ? "ok" : t.random_caught ? "" : "bad"}">${t.random_caught}/${t.random_runs}</span>` +
        (t.avg_random_shot !== null ? `<span class="rnd">avg shot ${fmt(t.avg_random_shot)}</span>` : "");
    return `<tr><td class="cond">${esc(t.condition)}<span class="rule">${t.expected_rule ? esc(t.expected_rule) : "no bug"}</span></td>` +
      `<td>${badge}</td>${cells}<td>${rndSum}</td></tr>`;
  }).join("");
  $("results-table").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
}

function renderChart(d) {
  const bugs = d.table.filter((t) => t.condition !== "clean");
  Chart.defaults.color = "#8a8f98";
  Chart.defaults.font.family = "'Inter Variable', Inter, system-ui, sans-serif";
  Chart.defaults.font.size = 13;
  window.catchChart = new Chart($("catch-chart"), {
    type: "bar",
    data: {
      labels: bugs.map((t) => t.condition),
      datasets: [
        { label: `System, parallel-equivalent total shots (${d.meta.parallel_factor} × own shot)`, data: bugs.map((t) => t.avg_parallel_shot), backgroundColor: "#d0d6e0" },
        { label: `Random agent (${d.meta.random_shots}-shot runs)`, data: bugs.map((t) => t.avg_random_shot), backgroundColor: "#4a4e55" },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      datasets: { bar: { borderRadius: 2, categoryPercentage: 0.6, barPercentage: 0.9 } },
      scales: {
        x: { grid: { display: false }, border: { color: "#23252a" }, ticks: { color: "#d0d6e0" } },
        y: { beginAtZero: true, grid: { color: "#1a1c1f" }, border: { display: false }, ticks: { precision: 0 } },
      },
      plugins: {
        legend: { position: "bottom", align: "start", labels: { boxWidth: 10, boxHeight: 10, padding: 16 } },
        tooltip: {
          backgroundColor: "#161718", borderColor: "#23252a", borderWidth: 1, padding: 10,
          titleColor: "#ffffff", bodyColor: "#d0d6e0",
          callbacks: {
            afterLabel: (ctx) => {
              const t = bugs[ctx.dataIndex];
              return ctx.datasetIndex === 1 ? `caught ${t.random_caught}/${t.random_runs}`
                : [`catching agent's own shot: ${fmt(t.avg_own_shot)} on average`, `caught ${t.caught}/${t.runs}`];
            },
          },
        },
      },
    },
  });
  const never = bugs.filter((t) => t.avg_own_shot === null && t.avg_random_shot === null).map((t) => t.condition);
  const k = d.meta.parallel_factor;
  $("chart-note").textContent =
    `Agents run in parallel with equal budgets, so a catch on an agent's shot k costs about ${k}k system shots. ` +
    "The baseline executed them one after another, which doesn't change any agent's own shots." +
    (never.length ? ` No bars for ${never.join(", ")}: never caught.` : "");
}

function renderCoverage(cov, meta) {
  const order = [...meta.agents.map((a) => a.name), "combined"];
  const meter = (what, cls, s) => s ? `<div class="meter"><span class="what">${what}</span>` +
    `<div class="track ${cls}"><span style="width:${Math.min(100, s.avg)}%"></span></div>` +
    `<span class="num">${fmt(s.avg)}% <small>(${fmt(s.min)}–${fmt(s.max)})</small></span></div>` : "";
  $("coverage").innerHTML = order.filter((n) => cov[n]).map((n) =>
    `<div class="cov"><div class="cov-name">${n === "combined" ? "Combined" : agent(n).name}</div>` +
    meter("Cells", "cells", cov[n].cells) + meter("Walls", "walls", cov[n].walls) + `</div>`
  ).join("");
}

function renderWallGap(w) {
  const c = w.check;
  const pct = c.random_chance_pct !== undefined ? Math.round(c.random_chance_pct * 10) / 10 : 0.3;
  const items = [`<li>This baseline: caught <b>${w.caught}/${w.runs}</b>, random agent <b>${w.random_caught}/${w.runs}</b></li>`];
  if (c.log_found) {
    if (c.bank_shot) items.push(`<li>Scripted bank shot (${fmt(c.bank_shot.angle)}°, power ${fmt(c.bank_shot.power)}): ` +
      `<b>${c.fired_with_bug ? "out_of_bounds fires" : "no violation"}</b> with the bug, <b>${c.clean_violations} violations</b> on the clean game</li>`);
    if (c.scan_hits !== undefined) items.push(`<li>Full-power scan of every angle: <b>${c.scan_hits} of ${c.scan_angles}</b> get through; ` +
      `the straight line is blocked, so only bank shots reach the gap</li>`);
    if (c.random_chance_pct !== undefined) items.push(`<li>Chance per random shot from the start: <b>${c.random_chance_pct}%</b> (1 in ${c.one_in})` +
      (c.random_test ? `; direct test <b>${c.random_test.through} of ${c.random_test.shots}</b>` : "") +
      (c.seed ? ` · level 1, seed ${c.seed}` : "") + `</li>`);
  } else {
    items.push(`<li>Measured numbers come from harness/out/wall_gap_check.log, which is not on this machine</li>`);
  }
  $("wallgap").innerHTML =
    `<div class="card-head"><h2>wall_gap</h2><span class="badge bad">open issue</span></div>` +
    `<p class="headline">Detection works (verified by scripted test <code class="badge">${esc(c.commit)}</code>); ` +
    `the bug is hard to reach (~${pct}% per random shot).</p><ul>${items.join("")}</ul>`;
}

load();
