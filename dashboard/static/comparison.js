// PLAY FORGE dashboard: Results tab, Final-1 comparison (CLAUDE.md §6f/§6g, rerun §6j/§6k).
// Every number comes from /api/comparison (the run files); every sentence is worded from those numbers.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const f1 = (x) => (x === null || x === undefined ? "–" : Number(x).toFixed(1));
  const SYS = {
    ucb1: { name: "UCB1", long: "UCB1 Coordinator", color: "#a5a7f7" },
    equal: { name: "Equal turns", long: "Equal turns", color: "#6fd9e6" },
    random: { name: "Random", long: "Random agent", color: "#8a8f98" },
  };
  const SET_NAMES = { after: "After the fix · 26 Nov", before: "Before the fix · 17 Nov" };
  const ALPHA = 0.05;  // §6f: "faster" only if p < 0.05
  let data = null, current = null, charts = [];

  // --- Final-1 / Mid-1 switch inside the Results tab (#results or #results/mid1) ---
  function showSub(sub, push = true) {
    if (sub !== "mid1") sub = "final1";
    document.querySelectorAll("#tab-results .seg-btn[data-sub]").forEach((b) => b.classList.toggle("active", b.dataset.sub === sub));
    $("res-final1").hidden = sub !== "final1";
    $("res-mid1").hidden = sub !== "mid1";
    if (push) history.replaceState(null, "", sub === "mid1" ? "#results/mid1" : "#results");
    if (sub === "mid1" && window.catchChart) window.catchChart.resize();
  }
  const subFromHash = () => (location.hash.startsWith("#results/mid1") ? "mid1" : "final1");
  document.querySelectorAll("#tab-results .seg-btn[data-sub]").forEach((b) => b.addEventListener("click", () => showSub(b.dataset.sub)));
  window.addEventListener("hashchange", () => location.hash.startsWith("#results") && showSub(subFromHash(), false));
  showSub(subFromHash(), false);

  async function load() {
    try {
      const res = await fetch("/api/comparison");
      if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
      data = await res.json();
      const keys = Object.keys(data.sets);
      $("cmp-set").innerHTML = keys.map((k) => `<button class="seg-btn" data-set="${k}">${esc(SET_NAMES[k] || data.sets[k].label)}</button>`).join("");
      $("cmp-set").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
        render(b.dataset.set);
        history.replaceState(null, "", b.dataset.set === "before" ? "#results/before" : "#results");
      }));
      const want = location.hash.startsWith("#results/before") ? "before" : "after";  // #results/before links to the first run
      render(keys.includes(want) ? want : keys[0]);
    } catch (e) {
      $("cmp-error").hidden = false;
      $("cmp-error").textContent = "Could not load the comparison: " + e.message;
      $("cmp-meta").innerHTML = "";
      $("cmp-stats").hidden = true;
    }
  }

  const bugRows = (d) => d.table.filter((r) => r.kind !== "control");
  const caughtAll = (d, s) => bugRows(d).filter((r) => r.systems[s].runs && r.systems[s].caught === r.systems[s].runs);
  const test = (d, a, b, g) => d.tests.find((t) => t.a === a && t.b === b && t.group === g);
  const caughtSecs = (r, s) => r.systems[s].seconds.filter((x) => x !== null);
  const avg = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

  function render(key) {
    current = key;
    const d = data.sets[key], before = key === "after" ? data.sets.before : null;
    $("cmp-set").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.set === key));
    renderMeta(d);
    renderStats(d);
    renderFindings(d, before, key);
    renderTable(d, before);
    renderTests(d);
    renderSystems(d, before);
    renderCurves(d);
    const when = new Date(d.updated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    $("cmp-source").innerHTML = `Source: <code>${esc(d.source)}</code> · ${d.runs} run files, last written ${esc(when)} · read-only view`;
  }

  function renderMeta(d) {
    const pill = (k, v) => `<span class="pill"><span class="k">${k}</span><span class="v">${v}</span></span>`;
    $("cmp-meta").innerHTML = [
      pill("Runs", `${d.runs}/${d.planned}`),
      pill("Seeds", d.seeds.map(esc).join(" · ")),
      pill("Budget", `${d.budget_seconds} s per run`),
      pill("Model", `${esc(d.model || "–")}${d.temperature != null ? ` · temp ${d.temperature}` : ""}`),
    ].join("");
  }

  function renderStats(d) {
    const n = bugRows(d).length;
    const ours = Math.max(caughtAll(d, "ucb1").length, caughtAll(d, "equal").length);
    const rnd = caughtAll(d, "random").length;
    const clean = d.table.find((r) => r.kind === "control");
    const ruleFA = clean ? Object.values(clean.systems).reduce((a, s) => a + s.rule_false_alarms, 0) : 0;
    const cleanRuns = clean ? Object.values(clean.systems).reduce((a, s) => a + s.runs, 0) : 0;
    const unexp = Object.values(d.per_system).reduce((a, s) => a + s.unexplained, 0);
    const mfa = Object.values(d.per_system).reduce((a, s) => a + s.model_false_alarms, 0);
    const looks = Object.values(d.per_system).reduce((a, s) => a + s.looks_without_visual_bug, 0);
    const ue = test(d, "ucb1", "equal", "all");
    const stat = (state, label, value, detail) =>
      `<div class="stat"><div class="label"><span class="dot ${state}"></span>${label}</div>` +
      `<div class="value">${value}</div><div class="detail">${esc(detail)}</div></div>`;
    $("cmp-stats").hidden = false;
    $("cmp-stats").innerHTML = [
      stat(ours === n ? "ok" : "mid", "Bugs caught in every seed", `${ours}<small> / ${n}</small>`, `our systems · random ${rnd} / ${n}`),
      stat(ruleFA === 0 ? "ok" : "bad", "Rule false alarms", ruleFA, `${cleanRuns} clean runs · ${unexp} unexplained violations in ${d.runs} runs`),
      stat("mid", "Model false alarms", `${mfa}<small> / ${looks}</small>`,
        `${looks ? f1((100 * mfa) / looks) : "–"}% of inspector looks · listed apart, never counted as bugs`),
      stat("mid", "UCB1 vs equal turns", `p ${ue.p.toFixed(2)}`, ue.p < ALPHA ? "a difference" : "no difference: learning the split does not help here"),
    ].join("");
  }

  function verdict(t) {
    if (t.p < ALPHA) return `${SYS[t.wins > t.losses ? t.a : t.b].name} faster`;
    return "no difference";
  }

  function renderFindings(d, before, key) {
    const bugs = bugRows(d);
    const items = [];
    const names = (rows) => rows.map((r) => `<b>${esc(r.condition)}</b>`).join(", ") || "none";
    const fullOurs = bugs.filter((r) => ["ucb1", "equal"].every((s) => r.systems[s].caught === r.systems[s].runs));
    const fullRnd = caughtAll(d, "random");
    const partial = bugs.filter((r) => !fullOurs.includes(r));
    items.push(`Caught in every seed by UCB1 and equal turns: ${names(fullOurs)}. By random: ${names(fullRnd)}.` +
      partial.map((r) => ` <b>${esc(r.condition)}</b>: ${["ucb1", "equal", "random"].map((s) => `${SYS[s].name} ${r.systems[s].caught}/${r.systems[s].runs}`).join(", ")}.`).join(""));

    // rule bugs against random: speed (planned test) and how often (counts only)
    const rule = bugs.filter((r) => r.kind === "rule");
    const tr = ["ucb1", "equal"].map((s) => test(d, s, "random", "rule"));
    const cnt = (s) => rule.reduce((a, r) => a + r.systems[s].caught, 0);
    const runs = rule.reduce((a, r) => a + r.systems.random.runs, 0);
    const speed = tr.every((t) => t.p >= ALPHA)
      ? `not faster than random (${tr.map((t) => `${SYS[t.a].name} ${t.wins}/${t.losses}/${t.ties}, p = ${t.p.toFixed(2)}`).join("; ")})`
      : tr.map((t) => `${SYS[t.a].name}: ${verdict(t)} (p = ${t.p.toFixed(3)})`).join("; ");
    const often = cnt("random") >= Math.max(cnt("ucb1"), cnt("equal"))
      ? `and random catches them just as often (${cnt("random")}/${runs} against ${cnt("ucb1")}/${runs} and ${cnt("equal")}/${runs})`
      : `but they catch them more often (${cnt("ucb1")}/${runs} and ${cnt("equal")}/${runs} against random's ${cnt("random")}/${runs}; counts only, too few seeds to test)`;
    items.push(`<b>Rule bugs:</b> our systems are ${speed}, ${often}. These bugs are reached by ordinary play, so the Invariant Monitor finds them whoever plays.`);

    // all bugs against random
    const ta = ["ucb1", "equal"].map((t) => test(d, t, "random", "all"));
    const visWins = bugs.filter((r) => r.kind === "visual").reduce((a, r) => a + r.systems.ucb1.caught, 0);
    items.push(`<b>All bugs:</b> ${ta.map((t) => `${SYS[t.a].name} vs random ${t.wins}/${t.losses}/${t.ties}, p = ${t.p.toFixed(3)}`).join("; ")}: ` +
      (ta.every((t) => t.p < ALPHA) ? "faster by our rule. " : ta.some((t) => t.p < ALPHA) ? "mixed against our rule (p < 0.05). " : "not faster by our rule (p < 0.05). ") +
      `${visWins} of the wins are visual bugs, which only the systems with the inspector can see.`);

    const ue = test(d, "ucb1", "equal", "all");
    items.push(`<b>UCB1 vs equal turns:</b> ${ue.wins}/${ue.losses}/${ue.ties}, p = ${ue.p.toFixed(2)}: ${ue.p < ALPHA ? verdict(ue) : "learning how to split the budget gives no gain over taking turns at this budget"}.`);

    // spread of catch times (descriptive)
    const spread = rule.map((r) => {
      const range = (s) => { const x = caughtSecs(r, s); return x.length >= 2 ? `${f1(Math.min(...x))}–${f1(Math.max(...x))} s` : null; };
      const ours = range("equal"), rnd = range("random");
      return ours && rnd ? `<b>${esc(r.condition)}</b> equal turns ${ours}, random ${rnd}` : null;
    }).filter(Boolean);
    if (spread.length) items.push(`Catch times over the seeds <span class="muted">(descriptive, not tested)</span>: ${spread.join("; ")}.`);

    if (before) {
      const ratio = (s) => d.per_system[s].shots / before.per_system[s].shots;
      const rs = Object.keys(SYS).map(ratio);
      let earlier = 0, total = 0;
      rule.forEach((r) => {
        const b = before.table.find((x) => x.condition === r.condition);
        Object.keys(SYS).forEach((s) => r.systems[s].seconds.forEach((x, i) => {
          const y = b && b.systems[s].seconds[i];
          if (x === null && (y === null || y === undefined)) return;
          total += 1;
          if (x !== null && (y === null || y - x > data.tie_seconds)) earlier += 1;
        }));
      });
      const rb = before.table.filter((r) => r.kind === "rule").reduce((a, r) => a + r.systems.random.caught, 0);
      items.push(`<b>Against the first run:</b> ${f1(Math.min(...rs))}–${f1(Math.max(...rs))}× the shots per run and earlier rule-bug catches in ${earlier} of ${total} paired runs. ` +
        `The first run lost about 10 s per level visit to a harness bug (fixed 2026-11-23)` +
        (cnt("random") > rb ? `; random's rule catches went from ${rb} to ${cnt("random")} of ${runs}, so its earlier misses came from that lost time.` : "."));
    } else if (key === "before") {
      items.unshift(`<b>Kept as the record.</b> In these runs every level visit lost about 10 s of the budget to a harness bug (the game took 10 s to close), fixed 2026-11-23. ` +
        `Fair between systems, but the catch times are pessimistic. The rerun is in “${esc(SET_NAMES.after)}”.`);
    }
    $("cmp-findings-list").innerHTML = items.map((s) => `<li><span>${s}</span></li>`).join("");
    $("cmp-findings").hidden = false;
  }

  function renderTable(d, before) {
    const head = `<tr><th>Bug</th>${Object.keys(SYS).map((s) => `<th>${SYS[s].name}</th>`).join("")}</tr>`;
    const rows = d.table.map((r) => {
      const label = `<td class="cond">${esc(r.condition)}<span class="rule">${r.kind === "control" ? "no bug · control" : esc(r.kind + " · " + (r.expected || "any suspicion"))}</span></td>`;
      const cells = Object.keys(SYS).map((s) => {
        const x = r.systems[s];
        if (r.kind === "control") {
          return `<td><span class="${x.rule_false_alarms ? "badge bad" : "hit"}">${x.rule_false_alarms} rule false alarms</span>` +
            `<span class="rnd">${s === "random" ? "no inspector" : `${x.model_suspicions} model suspicions`}</span></td>`;
        }
        const badge = `<span class="badge ${x.caught === x.runs ? "ok" : x.caught ? "" : "bad"}">${x.caught}/${x.runs}</span>`;
        const secs = x.seconds.map((v, i) => v === null ? `<span class="miss">–</span>`
          : `<span title="seed ${d.seeds[i]}, caught by ${esc(x.by_arm[i] || "")}">${f1(v)}</span>`).join("");
        const a = avg(caughtSecs(r, s));
        const b = before && before.table.find((y) => y.condition === r.condition);
        const ba = b ? avg(caughtSecs(b, s)) : null;
        const sub = a === null ? (s === "random" && r.kind === "visual" ? "cannot see visual bugs" : "never caught")
          : `avg ${f1(a)} s` + (b ? ` · before ${ba === null ? `${b.systems[s].caught}/${b.systems[s].runs}` : f1(ba) + " s"}` : "");
        return `<td><div class="cmp-cell">${badge}<span class="secs">${secs}</span></div><span class="rnd">${esc(sub)}</span></td>`;
      }).join("");
      return `<tr>${label}${cells}</tr>`;
    }).join("");
    $("cmp-table").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
  }

  function renderTests(d) {
    const head = `<tr><th>Pair</th><th class="n">Won</th><th class="n">Lost</th><th class="n">Tied</th><th class="n">p</th><th>Verdict</th></tr>`;
    const rows = d.tests.map((t) => `<tr><td>${SYS[t.a].name} vs ${SYS[t.b].name}<span class="rnd">${t.group === "all" ? "all 5 bugs" : "rule bugs only"}</span></td>` +
      `<td class="n">${t.wins}</td><td class="n">${t.losses}</td><td class="n">${t.ties}</td><td class="n">${t.p.toFixed(3)}</td>` +
      `<td><span class="badge ${t.p < ALPHA ? "ok" : ""}">${esc(verdict(t))}</span></td></tr>`).join("");
    $("cmp-tests").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
  }

  function renderSystems(d, before) {
    const metrics = [
      ["Shots", (x) => x.shots, (v) => f1(v)],
      ["Rounds", (x) => x.rounds, (v) => f1(v)],
      ["Cells covered", (x) => x.cells, (v) => f1(v) + "%"],
      ["Walls hit", (x) => x.walls, (v) => f1(v) + "%"],
      ["Seconds per inspector look", (x) => x.seconds_per_look, (v) => (v == null ? "–" : f1(v))],
      ["Model false alarms", (x) => x.looks_without_visual_bug ? `${x.model_false_alarms}/${x.looks_without_visual_bug}` : null, (v) => v ?? "–"],
    ];
    $("cmp-sys-hint").textContent = before ? "mean per run · first run in grey" : "mean per run";
    const head = `<tr><th></th>${Object.keys(SYS).map((s) => `<th class="n">${SYS[s].name}</th>`).join("")}</tr>`;
    const rows = metrics.map(([label, get, show]) => `<tr><td>${label}</td>${Object.keys(SYS).map((s) => {
      const v = get(d.per_system[s]);
      const b = before ? get(before.per_system[s]) : undefined;
      return `<td class="n">${esc(show(v))}${before && b != null ? `<span class="was">${esc(show(b))}</span>` : ""}</td>`;
    }).join("")}</tr>`).join("");
    $("cmp-sys").innerHTML = `<thead>${head}</thead><tbody>${rows}</tbody>`;
  }

  function curve(d, kind, s) {
    const rows = d.table.filter((r) => r.kind === kind);
    const total = rows.reduce((a, r) => a + r.systems[s].runs, 0);
    const t = rows.flatMap((r) => caughtSecs(r, s)).sort((a, b) => a - b);
    return { total, points: [{ x: 0, y: 0 }, ...t.map((x, i) => ({ x, y: i + 1 })), { x: d.budget_seconds, y: t.length }] };
  }

  function renderCurves(d) {
    charts.forEach((c) => c.destroy());
    charts = [];
    Chart.defaults.color = "#8a8f98";
    Chart.defaults.font.family = "'Inter Variable', Inter, system-ui, sans-serif";
    Chart.defaults.font.size = 13;
    [["rule", "curve-rule", "curve-rule-h", "Rule bugs"], ["visual", "curve-vis", "curve-vis-h", "Visual bugs"]].forEach(([kind, id, hid, title]) => {
      const curves = Object.keys(SYS).map((s) => ({ s, ...curve(d, kind, s) }));
      const total = Math.max(...curves.map((c) => c.total));
      const n = d.table.filter((r) => r.kind === kind).length;
      $(hid).textContent = `${title} · ${n} bugs × ${d.seeds.length} seeds = ${total} runs per system`;
      charts.push(new Chart($(id), {
        type: "line",
        data: {
          datasets: curves.map((c) => ({
            label: SYS[c.s].long + (c.s === "random" && kind === "visual" ? " (no inspector)" : ""),
            // Chart.js "before" = flat to the next point, then up: the count rises at the second of the catch
            data: c.points, stepped: "before", borderColor: SYS[c.s].color, backgroundColor: SYS[c.s].color,
            borderWidth: 2, pointRadius: 0, borderDash: c.s === "random" ? [5, 4] : [],
          })),
        },
        options: {
          responsive: true, maintainAspectRatio: false, animation: false,
          interaction: { mode: "nearest", axis: "x", intersect: false },
          scales: {
            x: { type: "linear", min: 0, max: d.budget_seconds, grid: { color: "#1a1c1f" }, border: { color: "#23252a" },
                 title: { display: true, text: "seconds of the budget" }, ticks: { stepSize: 30 } },
            y: { min: 0, max: total, grid: { color: "#1a1c1f" }, border: { display: false }, ticks: { precision: 0 },
                 title: { display: true, text: "runs caught" } },
          },
          plugins: {
            legend: { position: "bottom", align: "start", labels: { boxWidth: 10, boxHeight: 10, padding: 14 } },
            tooltip: {
              backgroundColor: "#161718", borderColor: "#23252a", borderWidth: 1, padding: 10, titleColor: "#ffffff", bodyColor: "#d0d6e0",
              callbacks: {
                title: (items) => `by ${f1(items[0].parsed.x)} s`,
                label: (ctx) => `${ctx.dataset.label}: ${ctx.parsed.y}/${total}`,
              },
            },
          },
        },
      }));
    });
  }

  load();
})();
