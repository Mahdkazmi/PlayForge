// PLAY FORGE dashboard: Coordinator tab. One run of the Final-1 comparison, round by round.
// Everything comes from the run file (/api/run/...) and the level pictures (dashboard/make_level_images.py).
// Deep link: #coordinator/<after|before>/<system>/<condition>/<seed>
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const f1 = (x) => (x === null || x === undefined ? "–" : Number(x).toFixed(1));
  const ARMS = {
    boundary_breaker: { name: "Boundary-Breaker", tag: "BB", color: "#0891b2" },
    explorer_random: { name: "Explorer", tag: "E", color: "#4f46e5" },
    inspector: { name: "Vision inspector", tag: "VI", color: "#ca8a04" },
    random: { name: "Random agent", tag: "R", color: "#737373" },
  };
  const arm = (a) => ARMS[a] || { name: a, tag: a, color: "#737373" };
  const SYSTEMS = { ucb1: "UCB1", equal: "Equal turns", random: "Random" };
  const SETS = { after: "After the fix", before: "Before the fix" };
  const ORDER = ["clean", "hole_offset", "fast_wall_shot", "wall_gap", "sprite_offset", "ball_invisible"];
  const LEVEL = (l) => String(l).replace(/^level_0?(\d+)\.tscn$/, "Level $1");
  const RULE = { out_of_bounds: "#eb5757", impossible_speed: "#eb5757", hole_mismatch: "#eb5757" };
  const COLOR = { caught: "#eb5757", anomaly: "#f2c94c", unexplained: "#ffffff", model: "#e4f222" };
  const DEFAULT = { set: "after", system: "ucb1", condition: "fast_wall_shot", seed: 12347 };

  let index = null, levels = null, sel = null, chart = null, images = {};

  const vclass = (v) => (v.class === "caught" ? "caught" : String(v.class).startsWith("anomaly") ? "anomaly" : "unexplained");

  function fromHash() {
    const p = location.hash.replace(/^#/, "").split("/");
    if (p[0] !== "coordinator" || p.length < 5) return null;
    return { set: p[1], system: p[2], condition: p[3], seed: Number(p[4]) };
  }

  async function init() {
    try {
      const [ri, lv] = await Promise.all([fetch("/api/runs"), fetch("/static/levels/levels.json")]);
      if (!ri.ok) throw new Error("no runs found");
      index = await ri.json();
      levels = lv.ok ? await lv.json() : null;
      if (levels) await Promise.all(Object.entries(levels.levels).map(([k, m]) => new Promise((res) => {
        const img = new Image(); img.onload = () => { images[k] = img; res(); }; img.onerror = res; img.src = "/static/levels/" + m.image;
      })));
      const want = fromHash();
      sel = valid(want) ? want : { ...DEFAULT, set: index.after ? "after" : Object.keys(index)[0] };
      if (!valid(sel)) { const r = index[sel.set].runs[0]; sel = { set: sel.set, system: r.system, condition: r.condition, seed: r.seed }; }
      pickers();
      load();
    } catch (e) {
      $("co-error").hidden = false;
      $("co-error").textContent = "Could not load the runs: " + e.message;
    }
  }

  const valid = (s) => s && index[s.set] && index[s.set].runs.some((r) => r.system === s.system && r.condition === s.condition && r.seed === s.seed);

  function pickers() {
    const runs = index[sel.set].runs;
    const seg = (id, items, cur, key) => {
      $(id).innerHTML = items.map(([v, label]) => `<button class="seg-btn${String(v) === String(cur) ? " active" : ""}" data-v="${esc(v)}">${esc(label)}</button>`).join("");
      $(id).querySelectorAll("button").forEach((b) => b.addEventListener("click", () => change(key, key === "seed" ? Number(b.dataset.v) : b.dataset.v)));
    };
    seg("co-system", Object.keys(SYSTEMS).filter((s) => runs.some((r) => r.system === s)).map((s) => [s, SYSTEMS[s]]), sel.system, "system");
    seg("co-seed", [...new Set(runs.map((r) => r.seed))].sort().map((s) => [s, "seed " + s]), sel.seed, "seed");
    seg("co-set", Object.keys(index).map((k) => [k, SETS[k] || k]), sel.set, "set");
    const conds = [...new Set(runs.map((r) => r.condition))].sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
    $("co-condition").innerHTML = conds.map((c) => {
      const r = runs.find((x) => x.system === sel.system && x.condition === c && x.seed === sel.seed);
      const tail = c === "clean" ? "no bug" : r && r.caught_s != null ? `caught ${f1(r.caught_s)} s` : "not caught";
      return `<option value="${esc(c)}"${c === sel.condition ? " selected" : ""}>${esc(c)} · ${esc(tail)}</option>`;
    }).join("");
    $("co-condition").onchange = (e) => change("condition", e.target.value);
  }

  function change(key, v) {
    sel = { ...sel, [key]: v };
    if (!valid(sel)) { const r = index[sel.set].runs.find((x) => x.system === sel.system) || index[sel.set].runs[0]; sel = { ...sel, seed: valid({ ...sel, seed: r.seed }) ? r.seed : sel.seed }; }
    pickers();
    load();
  }

  async function load() {
    if (!valid(sel)) return;
    if (location.hash.startsWith("#coordinator"))  // only while this tab is showing; never move the user off another tab
      history.replaceState(null, "", `#coordinator/${sel.set}/${sel.system}/${sel.condition}/${sel.seed}`);
    const res = await fetch(`/api/run/${sel.set}/${sel.system}/${sel.condition}/${sel.seed}`);
    if (!res.ok) { $("co-error").hidden = false; $("co-error").textContent = "Could not load this run."; return; }
    $("co-error").hidden = true;
    const r = await res.json();
    renderStats(r);
    renderTimeline(r);
    renderScores(r);
    renderSplit(r);
    renderMap(r);
    renderRounds(r);
    $("co-source").innerHTML = `Source: <code>${esc(r.source)}</code> · ${esc(r.model || "")} · Godot ${esc(String(r.godot_version || "").split(".stable")[0])} · read-only view`;
  }

  function catchText(r) {
    const c = r.first_catch;
    if (!c) return null;
    const [kind, what, level] = c.finding;
    return `${kind === "rule" ? what : "visual: " + what.replace(/_/g, " ")} on ${LEVEL(level)}`;
  }

  function renderStats(r) {
    const shots = Object.values(r.agents).reduce((a, x) => a + (x.shots || 0), 0);
    const per = Object.entries(r.arms_used).map(([a, u]) => `${arm(a).tag} ${u.rounds}`).join(" · ");
    const nv = r.violations.length, ns = r.suspicions.length;
    const kinds = r.violations.reduce((o, v) => ((o[vclass(v)] = (o[vclass(v)] || 0) + 1), o), {});
    const stat = (state, label, value, detail) => `<div class="stat"><div class="label"><span class="dot ${state}"></span>${label}</div>` +
      `<div class="value">${value}</div><div class="detail">${esc(detail)}</div></div>`;
    const c = r.first_catch;
    $("co-stats").innerHTML = [
      r.condition === "clean"
        ? stat((r.false_alarms || []).length ? "bad" : "ok", "Clean game, no bug planted", `${(r.false_alarms || []).length}<small> false alarms</small>`, "control run: anything the monitor flags here would be a false alarm")
        : stat(c ? "ok" : "bad", `Planted bug · ${esc(r.condition)}`, c ? `${f1(c.seconds)}<small> s</small>` : "not caught",
          c ? `round ${c.round} · ${arm(c.arm).name} · ${catchText(r)}` : `in ${r.budget_seconds} s`),
      stat("mid", "Rounds", r.rounds.length, per),
      stat("mid", "Shots played", shots, `coverage ${f1(r.combined_coverage.cell_coverage)}% of cells, ${f1(r.combined_coverage.wall_coverage)}% of walls`),
      stat(nv + ns ? "mid" : "ok", "Findings", nv + ns,
        `${kinds.caught || 0} planted-bug violations · ${kinds.anomaly || 0} known anomaly · ${kinds.unexplained || 0} unexplained · ${ns} model suspicions`),
    ].join("");
  }

  function renderTimeline(r) {
    const end = Math.max(r.budget_seconds, ...r.rounds.map((x) => x.spent));
    const pct = (s) => (100 * s) / end;
    const blocks = r.rounds.map((x) => {
      const a = arm(x.arm), start = Math.max(0, x.spent - x.cost);
      const d = x.detail;
      const flag = (x.new && x.new.found) || (d && d.suspicion);
      const tip = `Round ${x.round} · ${a.name} · ${f1(start)}–${f1(x.spent)} s (${f1(x.cost)} s)\n` +
        (x.arm === "inspector" ? (d ? (d.suspicion ? `suspicion: ${d.suspicion.detail}` : `looked at a ${LEVEL(d.level)} frame: ball where expected (${f1(d.off_px)} px off)`) : "")
          : `new: ${x.new.cells} cells, ${x.new.walls} wall segments, ${x.new.holed} holed, ${x.new.found} new findings`) +
        `\nreward ${x.reward.toFixed(2)}`;
      return `<div class="tl-block${flag ? " flag" : ""}" data-round="${x.round}" title="${esc(tip)}" style="left:${pct(start)}%;width:${pct(x.cost)}%;--c:${a.color}">
        <span class="tl-fill" style="height:${Math.max(6, 100 * x.reward)}%"></span><span class="tl-n">${x.round}</span></div>`;
    }).join("");
    const c = r.first_catch;
    const mark = c ? `<div class="tl-catch" style="left:${pct(c.seconds)}%"><span>caught · ${f1(c.seconds)} s</span></div>` : "";
    const ticks = Array.from({ length: Math.floor(end / 30) + 1 }, (_, i) => i * 30)
      .map((s) => `<span class="tl-tick" style="left:${pct(s)}%">${s} s</span>`).join("");
    $("co-timeline").innerHTML = `<div class="tl-track">${blocks}${mark}</div><div class="tl-axis">${ticks}</div>`;
    $("co-timeline").querySelectorAll(".tl-block").forEach((b) => {
      b.addEventListener("mouseenter", () => hl(b.dataset.round, true));
      b.addEventListener("mouseleave", () => hl(b.dataset.round, false));
    });
    const used = [...new Set(r.rounds.map((x) => x.arm))];
    $("co-legend").innerHTML = used.map((a) => `<span class="lg"><span class="sw" style="background:${arm(a).color}"></span>${arm(a).name}</span>`).join("") +
      `<span class="lg dim">fill height = reward · ● new finding</span>`;
    $("co-policy-note").innerHTML = r.system === "ucb1"
      ? "<b>UCB1:</b> the Coordinator tries each agent once, then each round gives the next turn to the agent with the highest score: its average reward so far plus a bonus that shrinks the more often it has played (so no agent is starved). A playing agent gets 10 s; the inspector checks one screenshot."
      : r.system === "equal" ? "<b>Equal turns:</b> the same agents take turns in a fixed order, without learning. This is the control the Coordinator is compared against."
      : "<b>Random:</b> one agent firing random shots, no inspector. The baseline every system is compared against.";
  }

  function hl(round, on) {
    document.querySelectorAll(`#co-rounds tr[data-round="${round}"], #co-timeline .tl-block[data-round="${round}"]`).forEach((e) => e.classList.toggle("hl", on));
  }

  function renderScores(r) {
    if (chart) chart.destroy();
    Chart.defaults.color = "#404040";
    Chart.defaults.font.family = "'Inter Variable', Inter, system-ui, sans-serif";
    const arms = [...new Set(r.rounds.map((x) => x.arm))];
    const ucb = r.system === "ucb1" && r.rounds.some((x) => x.ucb && Object.keys(x.ucb).length);
    $("co-score-h").textContent = ucb ? "How it chose" : "Reward per round";
    $("co-score-hint").textContent = ucb ? "score of each agent before each choice · highest wins" : "equal turns ignores it; shown for comparison";
    const labels = r.rounds.map((x) => x.round);
    const datasets = ucb
      ? arms.filter((a) => a !== "random").map((a) => ({
          type: "line", label: arm(a).name, borderColor: arm(a).color, backgroundColor: arm(a).color, borderWidth: 2, tension: 0,
          pointRadius: r.rounds.map((x) => (x.arm === a && x.ucb && x.ucb[a] != null ? 5 : 0)), spanGaps: true,
          data: r.rounds.map((x) => (x.ucb && x.ucb[a] != null ? x.ucb[a] : null)),
        }))
      : [{ type: "bar", label: "reward", data: r.rounds.map((x) => x.reward), backgroundColor: r.rounds.map((x) => arm(x.arm).color), borderRadius: 2 }];
    chart = new Chart($("co-score"), {
      data: { labels, datasets },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { mode: "index", intersect: false },
        scales: {
          x: { title: { display: true, text: "round" }, grid: { display: false }, border: { color: "#d4d4d4" } },
          y: { beginAtZero: true, grid: { color: "#ececec" }, border: { display: false }, title: { display: true, text: ucb ? "UCB score" : "reward" } },
        },
        plugins: {
          legend: { display: ucb, position: "bottom", align: "start", labels: { boxWidth: 10, boxHeight: 10, padding: 14 } },
          tooltip: {
            backgroundColor: "#0a0a0a", borderColor: "#0a0a0a", borderWidth: 1, padding: 10, titleColor: "#ffffff", bodyColor: "#e5e5e5",
            callbacks: {
              title: (it) => { const x = r.rounds[it[0].dataIndex]; return `Round ${x.round}: ${arm(x.arm).name} played`; },
              label: (ctx) => (ucb ? `${ctx.dataset.label}: ${Number(ctx.parsed.y).toFixed(2)}` : `reward ${Number(ctx.parsed.y).toFixed(2)}`),
            },
          },
        },
      },
    });
  }

  function renderSplit(r) {
    const total = Object.values(r.arms_used).reduce((a, u) => a + u.seconds, 0) || 1;
    $("co-split").innerHTML = Object.entries(r.arms_used).map(([a, u]) => {
      const m = arm(a), p = (100 * u.seconds) / total;
      return `<div class="split-row"><div class="split-top"><span class="lg"><span class="sw" style="background:${m.color}"></span>${m.name}</span>
        <span class="num">${f1(u.seconds)} s <small>· ${Math.round(p)}%</small></span></div>
        <div class="track"><span style="width:${p}%;background:${m.color}"></span></div>
        <div class="split-sub">${u.rounds} round${u.rounds === 1 ? "" : "s"} · mean reward ${u.mean_reward.toFixed(2)}${a in r.agents ? ` · ${r.agents[a].shots} shots` : ""}</div></div>`;
    }).join("") + `<p class="note">${r.system === "ucb1" ? "Learned: the split follows the rewards above." : r.system === "equal" ? "Fixed: turns in order, whatever the rewards." : "One agent only."}</p>`;
  }

  // --- Shared suspicion map: findings at their exact game position on the level picture ---
  function regionRects(m) {
    const cols = [0, 1, 2].map((c) => { const is = [...Array(m.cols).keys()].filter((i) => Math.min(2, Math.floor((i * 3) / m.cols)) === c); return [is[0], is[is.length - 1] + 1]; });
    const rows = [0, 1, 2].map((c) => { const js = [...Array(m.rows).keys()].filter((j) => Math.min(2, Math.floor((j * 3) / m.rows)) === c); return [js[0], js[js.length - 1] + 1]; });
    const names = [["top-left", "top-centre", "top-right"], ["middle-left", "centre", "middle-right"], ["bottom-left", "bottom-centre", "bottom-right"]];
    const out = {};
    rows.forEach(([j0, j1], rj) => cols.forEach(([i0, i1], ci) => {
      out[names[rj][ci]] = [m.origin[0] + i0 * m.cell, m.origin[1] + j0 * m.cell, (i1 - i0) * m.cell, (j1 - j0) * m.cell];
    }));
    return out;
  }

  function renderMap(r) {
    $("co-map-legend").innerHTML = [
      ["caught", "planted-bug violation"], ["anomaly", "known anomaly"], ["unexplained", "unexplained violation"],
    ].map(([k, t]) => `<span class="lg"><span class="sw dot-sw" style="background:${COLOR[k]}"></span>${t}</span>`).join("") +
      `<span class="lg"><span class="sw ring-sw"></span>model suspicion (line: where the model saw the ball)</span>`;
    if (!levels) { $("co-map").innerHTML = `<p class="dim">Level pictures missing: run <code>python dashboard/make_level_images.py</code>.</p>`; return; }
    const names = Object.keys(levels.levels).sort();
    $("co-map").innerHTML = names.map((n) => {
      const nv = r.violations.filter((v) => v.level === n).length, ns = r.suspicions.filter((s) => s.level === n).length;
      return `<figure class="lvl"><canvas data-level="${esc(n)}" width="760" height="360"></canvas>
        <figcaption><b>${LEVEL(n)}</b><span class="dim">${nv + ns ? `${nv} violation${nv === 1 ? "" : "s"} · ${ns} suspicion${ns === 1 ? "" : "s"}` : "nothing found"}</span></figcaption></figure>`;
    }).join("");
    $("co-map").querySelectorAll("canvas").forEach((cv) => drawLevel(cv, cv.dataset.level, r));
  }

  function drawLevel(cv, name, r) {
    const m = levels.levels[name], img = images[name];
    const pad = 16, x0 = m.origin[0] - pad, y0 = m.origin[1] - pad, w = m.cols * m.cell + 2 * pad, h = m.rows * m.cell + 2 * pad;
    cv.height = Math.round((cv.width * h) / w);
    const k = cv.width / w, ctx = cv.getContext("2d");
    const P = (x, y) => [(x - x0) * k, (y - y0) * k];
    ctx.fillStyle = "#08090a"; ctx.fillRect(0, 0, cv.width, cv.height);
    if (img) { const s = img.width / levels.game_size[0]; ctx.drawImage(img, x0 * s, y0 * s, w * s, h * s, 0, 0, cv.width, cv.height); }
    ctx.fillStyle = "rgba(8,9,10,0.35)"; ctx.fillRect(0, 0, cv.width, cv.height);  // dim the picture so findings stand out
    // the Coordinator's 3x3 regions; shaded where its map counted findings
    const rects = regionRects(m), counts = (r.suspicion_map || {})[name] || {};
    Object.entries(rects).forEach(([reg, [x, y, rw, rh]]) => {
      const n = Object.values(counts[reg] || {}).reduce((a, b) => a + b, 0);
      const [px, py] = P(x, y);
      if (n) { ctx.fillStyle = `rgba(228,242,34,${Math.min(0.28, 0.1 + 0.04 * n)})`; ctx.fillRect(px, py, rw * k, rh * k); }
      ctx.strokeStyle = "rgba(255,255,255,0.10)"; ctx.lineWidth = 1; ctx.strokeRect(px + 0.5, py + 0.5, rw * k, rh * k);
      if (n) { ctx.fillStyle = "rgba(255,255,255,0.75)"; ctx.font = "600 12px Inter, system-ui, sans-serif"; ctx.fillText(`${n}`, px + 6, py + 16); }
    });
    // rule violations at their exact position
    r.violations.filter((v) => v.level === name && v.position).forEach((v) => {
      const [px, py] = P(v.position[0], v.position[1]);
      ctx.beginPath(); ctx.arc(px, py, 5, 0, 2 * Math.PI); ctx.fillStyle = COLOR[vclass(v)]; ctx.fill();
      ctx.lineWidth = 1.5; ctx.strokeStyle = "#08090a"; ctx.stroke();
    });
    // model suspicions: ring at the physics position, line to where the model saw the ball
    r.suspicions.filter((s) => s.level === name && s.ball).forEach((s) => {
      const [px, py] = P(s.ball[0], s.ball[1]);
      if (s.seen) {
        const [qx, qy] = P(s.seen[0], s.seen[1]);
        ctx.strokeStyle = COLOR.model; ctx.lineWidth = 1.5; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(qx, qy); ctx.stroke(); ctx.setLineDash([]);
        ctx.beginPath(); ctx.moveTo(qx - 4, qy - 4); ctx.lineTo(qx + 4, qy + 4); ctx.moveTo(qx + 4, qy - 4); ctx.lineTo(qx - 4, qy + 4); ctx.stroke();
      }
      ctx.beginPath(); ctx.arc(px, py, 8, 0, 2 * Math.PI); ctx.strokeStyle = COLOR.model; ctx.lineWidth = 2; ctx.stroke();
    });
  }

  function renderRounds(r) {
    const head = `<tr><th class="n">#</th><th>Agent</th><th class="n">From</th><th class="n">Took</th><th>What it added</th><th class="n">Reward</th>${r.system === "ucb1" ? "<th>Scores before the choice</th>" : ""}</tr>`;
    const c = r.first_catch;
    const rows = r.rounds.map((x) => {
      const a = arm(x.arm), d = x.detail;
      const what = x.arm === "inspector"
        ? (d ? (d.suspicion ? `<span class="warn">suspicion: ${esc(d.suspicion.type.replace(/_/g, " "))}</span> <span class="dim">${LEVEL(d.level)}</span>` : `<span class="dim">checked a ${LEVEL(d.level)} frame: ball where expected</span>`) : `<span class="dim">no new frame</span>`)
        : [x.new.cells && `${x.new.cells} cells`, x.new.walls && `${x.new.walls} walls`, x.new.holed && `${x.new.holed} holed`, x.new.found && `<b>${x.new.found} new finding${x.new.found > 1 ? "s" : ""}</b>`].filter(Boolean).join(" · ") || `<span class="dim">nothing new</span>`;
      const ucb = r.system === "ucb1" ? `<td class="dim">${x.ucb && Object.keys(x.ucb).length ? Object.entries(x.ucb).map(([k, v]) => `${arm(k).tag} ${v.toFixed(2)}`).join(" · ") : "trying each agent once"}</td>` : "";
      const caught = c && c.round === x.round ? ` <span class="badge ok">caught</span>` : "";
      return `<tr data-round="${x.round}"><td class="n">${x.round}</td><td><span class="lg"><span class="sw" style="background:${a.color}"></span>${a.name}</span>${caught}</td>` +
        `<td class="n">${f1(Math.max(0, x.spent - x.cost))} s</td><td class="n">${f1(x.cost)} s</td><td>${what}</td><td class="n">${x.reward.toFixed(2)}</td>${ucb}</tr>`;
    }).join("");
    $("co-rounds").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
    $("co-rounds").querySelectorAll("tr[data-round]").forEach((t) => {
      t.addEventListener("mouseenter", () => hl(t.dataset.round, true));
      t.addEventListener("mouseleave", () => hl(t.dataset.round, false));
    });
  }

  window.addEventListener("hashchange", () => { const h = fromHash(); if (h && index && valid(h) && JSON.stringify(h) !== JSON.stringify(sel)) { sel = h; pickers(); load(); } });
  init();
})();
