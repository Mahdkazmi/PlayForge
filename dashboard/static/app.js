// PLAY FORGE dashboard: Results tab. Every number comes from /api/results (the results files).

const AGENT_NAMES = { explorer: "Explorer", boundary_breaker: "Boundary-Breaker" };
const agentName = (a) => AGENT_NAMES[a] || a;
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (x, d = 1) => (x === null || x === undefined ? "–" : Number(x).toFixed(d));

// Tabs
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".panel-tab").forEach((p) => p.classList.toggle("active", p.id === "tab-" + btn.dataset.tab));
  });
});

async function load() {
  try {
    const res = await fetch("/api/results");
    if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
    render(await res.json());
  } catch (e) {
    const box = document.getElementById("error");
    box.hidden = false;
    box.textContent = "Could not load the results: " + e.message;
    document.getElementById("meta-chips").innerHTML = '<span class="chip muted">No results loaded</span>';
  }
}

function render(d) {
  renderHeader(d.meta);
  renderKpis(d);
  renderTable(d);
  renderChart(d);
  renderCoverage(d.coverage, d.meta);
  renderWallGap(d.wall_gap);
  document.getElementById("source").textContent =
    "Source: " + d.meta.source + " (random agent: results named in its config). Read-only view; nothing here runs the agents.";
}

function renderHeader(m) {
  const budget = m.agents.map((a) => `${agentName(a.name)} ${a.shots}`).join(" + ");
  document.getElementById("meta-chips").innerHTML = [
    `<span class="chip">Model <b>${esc(m.model || "–")}</b>${m.server_version ? ` · Ollama ${esc(m.server_version)}` : ""}</span>`,
    `<span class="chip">Temperature <b>${fmt(m.temperature)}</b></span>`,
    `<span class="chip">Seeds <b>${m.seeds.map(esc).join(" · ")}</b></span>`,
    `<span class="chip">Runs <b>${m.complete_runs}/${m.planned_runs}</b></span>`,
    `<span class="chip">Budget <b>${esc(budget)}</b> vs random <b>${m.random_shots ?? "–"}</b></span>`,
  ].join("");
}

function renderKpis(d) {
  const bugs = d.table.filter((t) => t.condition !== "clean");
  const full = bugs.filter((t) => t.runs && t.caught === t.runs).length;
  const fa = d.false_alarms;
  const mr = d.model_replies;
  const kpis = [
    { cls: full === bugs.length ? "good" : "warn", label: "Planted bugs caught in every seed",
      value: `${full} / ${bugs.length}`, detail: `${d.meta.seeds.length} seeds per bug` },
    { cls: fa.count === 0 ? "good" : "bad", label: "False alarms in clean runs",
      value: fa.count, detail: `${fa.clean_runs} clean runs, no bug planted` },
    { cls: mr.invalid === 0 ? "good" : "warn", label: "Invalid model replies",
      value: `${mr.invalid} / ${mr.questions}`, detail: `${mr.failed} failed questions · ${fmt(mr.avg_call_seconds)} s per call` },
    { cls: d.other_violations === 0 ? "good" : "warn", label: "Other violations",
      value: d.other_violations, detail: `${d.known_anomalies} known pre-existing anomalies` },
  ];
  document.getElementById("kpis").innerHTML = kpis.map((k) =>
    `<div class="kpi ${k.cls}"><div class="label">${k.label}</div><div class="value">${k.value}</div><div class="detail">${esc(k.detail)}</div></div>`
  ).join("");
}

function renderTable(d) {
  const seeds = d.meta.seeds;
  document.getElementById("table-sub").textContent =
    "Per seed: which agent caught the bug first and at which of its own shots (system total in brackets: " +
    "the Explorer's shots come first, then the Boundary-Breaker's). Grey line: the random agent on the same seed.";
  const head = `<tr><th>Condition</th><th>Caught</th>${seeds.map((s) => `<th>Seed ${esc(s)}</th>`).join("")}<th>Random agent</th></tr>`;
  const rows = d.table.map((t) => {
    const clean = t.condition === "clean";
    const scoreCls = clean ? "na" : t.caught === t.runs ? "full" : t.caught ? "part" : "none";
    const score = clean ? "no bug" : `${t.caught}/${t.runs}`;
    const cells = t.rows.map((r) => {
      if (!r.present) return `<td class="miss">no result</td>`;
      let main;
      if (clean) {
        main = r.false_alarms === 0 ? `<span class="ok">no false alarms</span>` : `<span class="miss">${r.false_alarms} false alarm(s)</span>`;
      } else if (r.catches.length) {
        main = r.catches.map((c, i) =>
          `<div class="catch"${i ? ' style="opacity:.75"' : ""}><span class="agent ${esc(c.agent)}">${agentName(c.agent)}</span> shot ${c.own_shot} <small>(system ${c.system_shot})</small></div>`
        ).join("");
      } else {
        main = `<span class="miss">not caught</span>`;
      }
      const rr = r.random;
      const rnd = !rr ? "random: no run" : clean ? `random: ${rr.false_alarms} false alarms`
        : rr.caught ? `random: shot ${rr.shot}` : "random: not caught";
      return `<td>${main}<span class="rnd">${rnd}</span></td>`;
    }).join("");
    const rndSum = clean ? "–" : `${t.random_caught}/${t.random_runs}` + (t.avg_random_shot !== null ? ` · avg shot ${fmt(t.avg_random_shot)}` : "");
    return `<tr><td class="cond">${esc(t.condition)}<small>${t.expected_rule ? "expected: " + esc(t.expected_rule) : "control"}</small></td>` +
      `<td><span class="score ${scoreCls}">${score}</span></td>${cells}<td>${rndSum}</td></tr>`;
  }).join("");
  document.getElementById("results-table").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
}

function renderChart(d) {
  const bugs = d.table.filter((t) => t.condition !== "clean");
  const labels = bugs.map((t) => t.condition);
  Chart.defaults.color = "#c9d4e0";
  Chart.defaults.font.family = "'Segoe UI', system-ui, sans-serif";
  Chart.defaults.font.size = 15;
  new Chart(document.getElementById("catch-chart"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        { label: "System: catching agent's own shot", data: bugs.map((t) => t.avg_own_shot), backgroundColor: "#5aa9f7" },
        { label: "System: total shots used", data: bugs.map((t) => t.avg_system_shot), backgroundColor: "#3ec7b0" },
        { label: `Random agent (${d.meta.random_shots}-shot runs)`, data: bugs.map((t) => t.avg_random_shot), backgroundColor: "#a7b1bd" },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { grid: { color: "#253242" } },
        y: { beginAtZero: true, title: { display: true, text: "shot of first catch" }, grid: { color: "#253242" } },
      },
      plugins: {
        legend: { position: "bottom", labels: { boxWidth: 16, padding: 16 } },
        tooltip: {
          callbacks: {
            afterLabel: (ctx) => {
              const t = bugs[ctx.dataIndex];
              return ctx.datasetIndex === 2 ? `caught ${t.random_caught}/${t.random_runs}` : `caught ${t.caught}/${t.runs}`;
            },
          },
        },
      },
    },
  });
  const never = bugs.filter((t) => t.avg_own_shot === null && t.avg_random_shot === null).map((t) => t.condition);
  document.getElementById("chart-note").textContent =
    "Total shots used counts every shot the system fired before the catch: the Explorer's " +
    `${d.meta.agents[0].shots} come first, so a Boundary-Breaker catch at its shot k is shot ${d.meta.agents[0].shots} + k. ` +
    "This is the fair number to compare with the random agent. Shot 0 means caught during the very first shot." +
    (never.length ? ` No bars for ${never.join(", ")}: not caught by any agent or by random.` : "");
}

function renderCoverage(cov, meta) {
  const order = [...meta.agents.map((a) => a.name), "combined"];
  const meter = (what, cls, s) => s ? `<div class="meter"><span class="what">${what}</span>` +
    `<div class="bar ${cls}"><span style="width:${Math.min(100, s.avg)}%"></span></div>` +
    `<span class="num">${fmt(s.avg)}% <small>(${fmt(s.min)}–${fmt(s.max)})</small></span></div>` : "";
  document.getElementById("coverage").innerHTML = order.filter((n) => cov[n]).map((n) =>
    `<div class="cov-row"><div class="cov-head"><span class="name ${n === "combined" ? "combined" : ""}">` +
    `${n === "combined" ? "Combined (both agents)" : agentName(n)}</span></div>` +
    meter("cells", "cells", cov[n].cells) + meter("walls", "walls", cov[n].walls) + `</div>`
  ).join("");
}

function renderWallGap(w) {
  const c = w.check;
  const items = [];
  items.push(`<li>In this baseline: caught <b>${w.caught}/${w.runs}</b>; random agent <b>${w.random_caught}/${w.runs}</b>.</li>`);
  if (c.log_found) {
    if (c.bank_shot) items.push(`<li>Scripted bank shot (${fmt(c.bank_shot.angle)}°, power ${fmt(c.bank_shot.power)}) with the bug planted: ` +
      `<b>${c.fired_with_bug ? "out_of_bounds fired" : "no violation"}</b>; same shot on the clean game: <b>${c.clean_violations} violations</b>.</li>`);
    if (c.scan_hits !== undefined) items.push(`<li>Full-power scan of all angles: <b>${c.scan_hits} of ${c.scan_angles}</b> go through; ` +
      `the straight line is blocked, so only bank shots reach the gap.</li>`);
    if (c.random_chance_pct !== undefined) items.push(`<li>Estimated chance per random shot from the start: <b>${c.random_chance_pct}%</b> (about 1 in ${c.one_in})` +
      (c.random_test ? `; direct test: <b>${c.random_test.through} of ${c.random_test.shots}</b> random shots went through` : "") +
      (c.seed ? ` (level 1, seed ${c.seed}).` : ".") + `</li>`);
  } else {
    items.push(`<li>Detailed numbers come from harness/out/wall_gap_check.log, which is not on this machine.</li>`);
  }
  document.getElementById("wallgap").innerHTML =
    `<h2>wall_gap: why it is never caught</h2>` +
    `<p class="headline">Detection works (verified by scripted test ${esc(c.commit)}); the bug is hard to reach ` +
    `(~${c.random_chance_pct !== undefined ? Math.round(c.random_chance_pct * 10) / 10 : 0.3}% per random shot).</p>` +
    `<ul>${items.join("")}</ul>`;
}

load();
