// PLAY FORGE dashboard: Live Run tab, Final-1 demo (harness/demo_final1.py --events).
// Live: the server runs the demo and streams its events (Server-Sent Events). Playback: a saved recording is
// played with its recorded timing. Both go through handle(event), so a playback looks exactly like the live run.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const f1 = (x) => (x === null || x === undefined ? "–" : Number(x).toFixed(1));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const LEVEL = (l) => String(l || "").replace(/^(res:\/\/scenes\/)?level_0?(\d+)(\.tscn)?$/, "Level $2");
  const ARMS = {
    boundary_breaker: { name: "Boundary-Breaker", color: "#6fd9e6", what: "rule-based: aims hard shots at walls and edges" },
    explorer_random: { name: "Explorer", color: "#a5a7f7", what: "plays towards unexplored parts of the course" },
    inspector: { name: "Vision inspector", color: "#e4f222", what: "the vision model checks a screenshot for visual bugs" },
  };
  const arm = (a) => ARMS[a] || { name: a, color: "#8a8f98", what: "" };
  // [part, kind, title, what]; a run's own plan (run_start.plan) replaces it, e.g. for the panel's choice
  const PLAN = [
    [1, "coord", "The Coordinator finds a rule bug", "UCB1 splits a 180 s budget between three agents; the Invariant Monitor catches hole_offset."],
    [2, "report", "The catch becomes a bug report", "Confirm, minimise to the fewest shots, 3 exact replays, a control without the bug, noise."],
    [3, "replay", "The report replayed in the game", "One window, real time: the monitor must fire on the report's exact tick."],
    [4, "coord", "The vision inspector finds a visual bug", "sprite_offset: the ball is drawn away from where the physics puts it. No rule can see it."],
    [5, "coord", "The clean game: no false alarms", "No bug planted: nothing should fire."],
  ];
  const RULE_OF = { hole_offset: "hole_mismatch", fast_wall_shot: "impossible_speed", wall_gap: "out_of_bounds" };

  const F = { mode: "idle", source: null, token: 0, status: null, recs: [], parts: {}, cur: null, view: null, P: {}, looking: null, timer: null,
    plan: PLAN, pick: null, evalRuns: null };

  // The evaluation's own result for a condition and seed (UCB1, the rerun of §6k), from /api/runs: shown next to a live run.
  async function loadEval() {
    try {
      const d = await (await fetch("/api/runs")).json();
      F.evalRuns = ((d.after || {}).runs || []).filter((r) => r.system === "ucb1");
    } catch (e) { F.evalRuns = []; }
    pickExpect();
    render();
  }
  function evalOf(bug, seed) {
    const rows = (F.evalRuns || []).filter((r) => r.condition === (bug || "clean"));
    return { one: rows.find((r) => r.seed === seed), rows };
  }
  function expectText(bug, seed, budget) {
    if (!F.evalRuns) return "";
    const { one, rows } = evalOf(bug, seed);
    if (!one) return "";
    if (!bug || bug === "clean") return `In the evaluation, the clean game had <b>0 rule false alarms</b> in all 15 runs.`;
    const caught = rows.filter((r) => r.caught_s !== null).map((r) => r.caught_s);
    const span = caught.length ? ` · caught in ${caught.length} of ${rows.length} seeds (${caught.length === 1 ? f1(caught[0]) : f1(Math.min(...caught)) + "–" + f1(Math.max(...caught))} s)` : ` · not caught in any of the ${rows.length} seeds`;
    return one.caught_s !== null ? `In the evaluation (UCB1, seed ${seed}): <b>caught at ${f1(one.caught_s)} s</b>${span}.`
      : `In the evaluation (UCB1, seed ${seed}): <b>not caught in ${f1(budget || 180)} s</b>${span}.`;
  }

  // ---- which demo (Final-1 default, Mid-1 behind the switch: #live/mid1) ----
  function showDemo(which, push = true) {
    if (which !== "mid1") which = "final1";
    document.querySelectorAll("#tab-live .seg-btn[data-demo]").forEach((b) => b.classList.toggle("active", b.dataset.demo === which));
    $("live-final1").hidden = which !== "final1";
    $("live-mid1").hidden = which !== "mid1";
    if (push && location.hash.startsWith("#live")) history.replaceState(null, "", which === "mid1" ? "#live/mid1" : "#live");
  }
  document.querySelectorAll("#tab-live .seg-btn[data-demo]").forEach((b) => b.addEventListener("click", () => {
    showDemo(b.dataset.demo);
    if (b.dataset.demo === "mid1") window.dispatchEvent(new Event("resize"));  // the Mid-1 court canvas sizes itself
  }));
  window.addEventListener("hashchange", () => location.hash.startsWith("#live") && showDemo(location.hash.startsWith("#live/mid1") ? "mid1" : "final1", false));
  showDemo(location.hash.startsWith("#live/mid1") ? "mid1" : "final1", false);

  // ---- status and controls ----
  function check(id, ok, text, warn = false) {
    $(id).textContent = text;
    $(id).parentElement.querySelector(".dot").className = "dot " + (ok ? "ok" : warn ? "mid" : "bad");
  }

  async function refresh() {
    try {
      const s = await (await fetch("/api/live/status")).json();
      F.status = s;
      check("f1-ollama", s.ollama.ok, s.ollama.ok ? `reachable · ${s.ollama.version}` : "not reachable: run ollama serve");
      check("f1-model", s.model.loaded, s.model.loaded ? `${s.model.name} warm` : `${s.model.name} cold: warm it up first`, true);
      check("f1-godot", s.godot.ok, s.godot.ok ? "found" : s.godot.source);
      F.recs = (await (await fetch("/api/live/recordings")).json()).filter((r) => r.demo === "final1");
      buttons();
      return s;
    } catch (e) {
      check("f1-ollama", false, "dashboard server not reachable");
      return null;
    }
  }

  function buttons() {
    const s = F.status;
    const busy = F.mode !== "idle" || (s && s.run && s.run.running);
    $("f1-start").disabled = busy || !s || !s.ollama.ok || !s.godot.ok;
    $("f1-pick-start").disabled = $("f1-start").disabled;
    $("f1-stop").disabled = !busy;
    $("f1-replay").disabled = busy || !F.recs.length;
    $("f1-warmup").disabled = !s || !s.ollama.ok;
    $("f1-replay").title = F.recs.length ? `Recorded ${F.recs[0].recorded}` : "No complete Final-1 run recorded yet";
  }

  function msg(text, bad = false) { $("f1-msg").textContent = text || ""; $("f1-msg").classList.toggle("bad", bad); }

  function setMode(mode, label) {
    // a run starting: bring the parts and the stage to the top of the screen (on a projector the controls are not needed)
    if (F.mode === "idle" && mode !== "idle" && !$("live-final1").hidden) $("f1-steps").scrollIntoView({ behavior: "smooth", block: "start" });
    F.mode = mode;
    const m = $("f1-mode");
    m.hidden = !label;
    m.className = "mode " + (mode === "idle" ? "ended" : mode);
    m.textContent = label || "";
    buttons();
  }

  $("f1-warmup").addEventListener("click", async () => {
    $("f1-warmup").disabled = true;
    msg("Loading the model into memory…");
    try {
      const r = await fetch("/api/live/warmup", { method: "POST" });
      const d = await r.json();
      msg(r.ok ? `Model warm (${d.seconds} s).` : d.detail, !r.ok);
    } catch (e) { msg("Warm-up failed: " + e.message, true); }
    refresh();
  });

  $("f1-start").addEventListener("click", async () => {
    const s = await refresh();
    if (s && !s.model.loaded) msg("Note: the model is cold, so the inspector's first look will take about 25 s. Warm it up first next time.");
    const r = await fetch("/api/live/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ demo: "final1", show_games: $("f1-show-games").checked }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { msg(d.detail || "Could not start", true); return; }
    if (s && s.model.loaded) msg("");
    connect(d.name);
  });

  function pickExpect() {
    const bug = $("f1-pick-bug").value, seed = Number($("f1-pick-seed").value);
    const t = expectText(bug, seed, 180), miss = bug !== "clean" && /not caught/.test(t.split("·")[0]);
    const after = bug === "clean" ? "60 s of play; nothing should fire." : RULE_OF[bug] ? "If it is caught, the bug report is made and replayed in the game right after."
      : "Visual bug: only the vision inspector can see it (a suspicion, never a confirmed bug).";
    $("f1-pick-expect").className = "pick-expect" + (miss ? " warn" : "");
    $("f1-pick-expect").innerHTML = (t ? t + " " : "") + after + (miss ? " A miss is shown as a miss." : "") +
      ` <span class="dim">Rounds are timed on the clock, so live catch times vary with the PC's load.</span>`;
  }
  $("f1-pick-bug").addEventListener("change", pickExpect);
  $("f1-pick-seed").addEventListener("change", pickExpect);

  $("f1-pick-start").addEventListener("click", async () => {
    const s = await refresh();
    if (s && !s.model.loaded) msg("Note: the model is cold, so the inspector's first look will take about 25 s.");
    const body = { demo: "pick", bug: $("f1-pick-bug").value, seed: Number($("f1-pick-seed").value), show_games: $("f1-show-games").checked };
    const r = await fetch("/api/live/start", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { msg(d.detail || "Could not start", true); return; }
    if (s && s.model.loaded) msg("");
    connect(d.name);
  });

  $("f1-stop").addEventListener("click", async () => {
    if (F.mode === "playback") { F.token++; setMode("idle", "Playback stopped"); return; }
    msg("Stopping: closing the game windows…");
    await fetch("/api/live/stop", { method: "POST" });
    msg("");
  });

  $("f1-replay").addEventListener("click", () => playLast());

  async function playLast(name) {
    // name: a given recording (#live/play/<name>, e.g. a run of the panel's choice); default: the last complete demo
    const rec = name ? { name, recorded: name.replace(/^(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)(\d\d)\.jsonl$/, "$1-$2-$3 $4:$5:$6") } : F.recs[0];
    if (!rec) return;
    const r = await fetch("/api/live/recordings/" + encodeURIComponent(rec.name));
    if (!r.ok) { msg(`No complete recording ${rec.name}`, true); return; }
    const events = await r.json();
    reset();
    const token = ++F.token;
    setMode("playback", `Playback · recorded ${rec.recorded}`);
    let t = 0;
    for (const ev of events) {
      const wait = Math.max(0, (ev.t - t) * 1000);
      t = ev.t;
      if (wait) await sleep(wait);
      if (token !== F.token) return;
      handle(ev);
    }
    if (token === F.token) setMode("idle", `Playback · recorded ${rec.recorded}`);
  }

  function connect(name) {
    reset();
    setMode("live", "Live");
    const es = (F.source = new EventSource("/api/live/stream?name=" + encodeURIComponent(name)));
    es.onmessage = (m) => handle(JSON.parse(m.data));
    es.addEventListener("end", (e) => {
      es.close();
      F.source = null;
      const st = JSON.parse(e.data || "{}");
      setMode("idle", st.status === "complete" ? "Finished" : st.status === "stopped" ? "Stopped" : "Ended: " + (st.status || "?"));
      stopLookTimer();
      refresh();
    });
  }

  // ---- state from events ----
  function reset() {
    F.parts = {};
    F.plan.forEach(([k, , title]) => (F.parts[k] = { title, state: "pending", result: "" }));
    F.cur = null;
    F.P = {};
    $("f1-feed").innerHTML = "";
    stopLookTimer();
    steps();
    render();
  }

  function feed(html, kind = "") {
    const li = document.createElement("li");
    if (kind) li.className = kind;
    li.innerHTML = html;
    const f = $("f1-feed");
    const empty = f.querySelector(".feed-empty");
    if (empty) empty.remove();
    f.prepend(li);
  }

  function handle(ev) {
    const k = ev.part;
    const P = k ? (F.P[k] = F.P[k] || { rounds: [] }) : null;
    switch (ev.type) {
      case "run_start":
        F.plan = ev.plan || PLAN;
        F.pick = ev.pick || null;
        reset();
        feed(`Demo started · ${esc(ev.recorded)}`, "dim");
        break;
      case "part_start":
        F.cur = k;
        F.view = null;  // follow the running part again
        F.parts[k].state = "active";
        Object.assign(P, { bug: ev.bug, seed: ev.seed, budget: ev.budget, t0: ev.t, kind: ev.role || kindOf(k) });
        feed(`<b>Part ${k}:</b> ${esc(ev.title)}`);
        break;
      case "coordinator_start":
        Object.assign(P, { coord: true, bug: ev.bug, seed: ev.seed, budget: ev.budget, expected: ev.expected, starting: true });
        feed(`Coordinator (UCB1) on <b>${esc(ev.bug)}</b>, seed ${ev.seed}: starting the games…`, "dim");
        break;
      case "round_start":
        P.starting = false;
        P.current = ev;
        feed(`Round ${ev.round}: <b style="color:${arm(ev.arm).color}">${esc(arm(ev.arm).name)}</b> gets the turn` +
          (Object.keys(ev.ucb || {}).length ? ` (highest score ${Math.max(...Object.values(ev.ucb)).toFixed(2)})` : " (trying each agent once)"));
        break;
      case "round_end":
        P.rounds.push({ ...P.current, ...ev });
        P.current = null;
        P.coverage = ev.coverage;
        P.spent = ev.spent;
        feed(`Round ${ev.round} done: ${f1(ev.cost)} s, reward ${ev.reward.toFixed(2)}` +
          (ev.new.found ? ` · <b>${ev.new.found} new finding${ev.new.found > 1 ? "s" : ""}</b>` : ""), "dim");
        break;
      case "look_start":
        P.looking = { t: ev.t, level: ev.level, agent: ev.agent };
        startLookTimer();
        feed(`The vision inspector looks at a screenshot from the ${esc(arm(ev.agent).name)}'s game (${LEVEL(ev.level)})…`, "dim");
        break;
      case "look":
        P.looking = null;
        stopLookTimer();
        P.look = ev;
        feed(ev.suspicion ? `Inspector: <b>${esc(ev.suspicion.type.replace(/_/g, " "))}</b> · ${esc(ev.suspicion.detail)}` :
          `Inspector: ball where expected (${f1(ev.off_px)} px off) · ${f1(ev.seconds)} s`, ev.suspicion ? "hit" : "dim");
        break;
      case "catch":
        P.catch = ev;
        F.parts[k].result = `caught at ${f1(ev.seconds)} s`;
        feed(`<b>Caught: ${esc(ev.finding[0] === "rule" ? ev.finding[1] : "visual: " + ev.finding[1].replace(/_/g, " "))}</b> on ${LEVEL(ev.finding[2])}` +
          ` · ${f1(ev.seconds)} s into the ${f1(P.budget)} s budget, round ${ev.round}`, "hit");
        break;
      case "part_skip":
        F.parts[k].state = "skipped";
        F.parts[k].result = "skipped: nothing caught";
        feed(`Part ${k} skipped: ${esc(ev.reason)}`, "dim");
        break;
      case "coordinator_end":
        P.end = ev;
        if (P.bug && P.bug !== "clean" && !ev.caught) {
          F.parts[k].result = `not caught in ${f1(ev.spent)} s`;
          feed(`Not caught: <b>${esc(P.bug)}</b> stayed hidden for the whole ${f1(ev.spent)} s budget`, "bad");
        }
        if (!P.bug || P.bug === "clean") {
          const nv = (ev.violations || []).length, ns = (ev.suspicions || []).length;
          F.parts[k].result = `${nv} violations · ${ns} suspicions`;
          feed(`Clean game: ${ev.rounds} rounds, <b>${nv} rule violations</b>, ${ns} model suspicions`, nv ? "bad" : "ok");
        }
        break;
      case "report_step":
        (P.steps = P.steps || []).push(ev.text);
        feed(esc(stepText(ev.text)), "dim");
        break;
      case "report_done":
        P.report = ev.report;
        P.folder = ev.folder;
        F.parts[k].result = `${ev.report.original.shots} shots → ${ev.report.minimal_shots}`;
        feed(`<b>Bug report written</b>: ${ev.report.original.shots} recorded shots cut to ${ev.report.minimal_shots}`, "hit");
        break;
      case "replay_start":
        Object.assign(P, { replay: ev, rlog: [] });
        feed(`Game window open: ${LEVEL(ev.level)}, seed ${ev.seed}, flag ${esc((ev.bugs || []).join(", ") || "none")}`, "dim");
        break;
      case "placed": (P.rlog = P.rlog || []).push(`Ball placed at (${ev.x.toFixed(0)}, ${ev.y.toFixed(0)})`); break;
      case "shot": (P.rlog = P.rlog || []).push(`Shot ${ev.n}: ${ev.angle.toFixed(1)}°, power ${(100 * ev.power).toFixed(0)}%`); break;
      case "violation":
        P.rviol = ev;
        feed(`Monitor: <b>${esc(ev.rule)}</b> on tick ${ev.tick}` + (ev.same_tick ? " · same tick as the report ✓" : ""), ev.expected ? "hit" : "dim");
        break;
      case "replay_end":
        P.rend = ev;
        F.parts[k].result = ev.fired ? (ev.same_tick ? `tick ${ev.tick}, as the report ✓` : `fired on tick ${ev.tick}`) : "did not fire";
        break;
      case "part_end":
        F.parts[k].state = "done";
        if (!F.parts[k].result) F.parts[k].result = "done";
        break;
      case "summary":
        feed(`Demo finished in ${f1(ev.seconds)} s`, "ok");
        break;
      case "run_end":
        if (ev.status === "stopped") feed("Stopped.", "dim");
        break;
      default:
        break;
    }
    steps();
    render();
  }

  function stepText(t) {
    let m;
    if ((m = t.match(/^(\w+) on (level_\d+), seed (\d+), bugs \[(.*)\]: (\d+) recorded shots/))) return `Evidence: ${m[1]} on ${LEVEL(m[2])}, ${m[5]} shots recorded during play`;
    if ((m = t.match(/^confirmed by exact replay \(tick (\d+)\)/))) return `Confirmed: the recorded shots, replayed in a fresh game, fire the rule (tick ${m[1]})`;
    if ((m = t.match(/^minimised \((.*)\): (\d+) -> (\d+) shots/))) return `Minimised: ${m[2]} shots → ${m[3]} (${m[1]})`;
    if ((m = t.match(/^exact replays of the minimal trace: rule on tick \[(.*)\] -> (\w+)/))) return `3 exact replays: tick ${m[1].split(",")[0]} every time (${m[2]})`;
    if ((m = t.match(/^control without \[(.*)\]: rule (.*)/))) return `Control, same input without ${m[1].replace(/'/g, "")}: ${m[2].startsWith("does not") ? "nothing fires → the planted code is the cause" : "the rule still fires"}`;
    if ((m = t.match(/^noise (\w+) on all shots \(\+-([\d.]+) deg, \+-(\d+)% power\): (\d+)\/(\d+)/))) return `Small input changes (±${m[2]}°, ±${m[3]}% power): still fires ${m[4]}/${m[5]}`;
    if (t.startsWith("report:")) return "Report written";
    return t;
  }

  // ---- drawing ----
  function steps() {
    $("f1-steps").className = "steps " + (F.plan.length === 5 ? "five" : "n" + Math.min(F.plan.length, 3));
    $("f1-steps").innerHTML = F.plan.map(([k, , title]) => {
      const p = F.parts[k] || { state: "pending", result: "" };
      const shown = (F.view ?? F.cur) === k;
      return `<li class="step ${p.state === "active" ? "active" : p.state === "done" ? "done " + (/not caught|did not fire/.test(p.result) ? "bad" : "ok") : p.state === "skipped" ? "skipped" : ""}${shown ? " shown" : ""}${F.P[k] ? " clickable" : ""}" data-k="${k}"` +
        `${F.P[k] ? ' title="Show this part"' : ""}><span class="n">Part ${k}</span>` +
        `<span class="t">${esc(title)}</span><span class="r">${esc(p.result || (p.state === "active" ? "running…" : ""))}</span></li>`;
    }).join("");
  }

  $("f1-steps").addEventListener("click", (e) => {
    const li = e.target.closest("li[data-k]");
    if (!li || !F.P[li.dataset.k]) return;
    F.view = Number(li.dataset.k) === F.cur ? null : Number(li.dataset.k);
    steps();
    render();
  });

  function render() {
    const k = F.view ?? F.cur;
    if (!k) {
      $("f1-stage").innerHTML = `<div class="f1-empty"><p class="f1-lead">Five parts, about four minutes, or your own choice of bug and seed (above). Parts 1, 4 and 5 run the Coordinator exactly as in the evaluation
        (the frozen code, the evaluation's seeds); each stops a few seconds after its catch, where the evaluation keeps playing for the full 180 s.</p>
        <ol class="f1-plan">${PLAN.map(([n, , t, d]) => `<li><span class="n">${n}</span><div><b>${esc(t)}</b><p>${esc(d)}</p></div></li>`).join("")}</ol></div>`;
      return;
    }
    const P = F.P[k] || {};
    let html = `<p class="eyebrow">${F.pick ? "Your choice · " : ""}Part ${k} of ${F.plan.length}${F.view && F.view !== F.cur ? ` · looking back${F.cur ? ` (part ${F.cur} is ${F.parts[F.cur].state === "active" ? "running" : "done"}; click it to follow)` : ""}` : ""}</p><h2 class="f1-h">${esc(F.parts[k].title)}</h2>`;
    const kind = P.kind || kindOf(k);
    if (P.coord) html += coordView(P, k);
    else if (kind === "report") html += reportView(P);
    else if (kind === "replay") html += replayView(P);
    $("f1-stage").innerHTML = html;
  }

  function kindOf(k) { return (F.plan.find((x) => x[0] === k) || [])[1]; }

  function coordView(P, k) {
    const exp = !P.expected ? "No bug planted: the monitor should flag nothing."
      : P.expected[0] === "rule" ? `Planted: <code>${esc(P.bug)}</code> · the Invariant Monitor's rule <code>${esc(P.expected[1])}</code> should fire.`
      : `Planted: <code>${esc(P.bug)}</code> · a drawing bug: only the vision inspector can see it.`;
    let h = `<p class="f1-sub">${exp} <span class="dim">UCB1 · seed ${P.seed} · budget ${f1(P.budget)} s</span></p>`;
    const ex = expectText(P.bug, P.seed, P.budget);
    if (ex) h += `<p class="f1-expect">${ex} <span class="dim">Live times differ a little: rounds are timed on the clock.</span></p>`;
    // timeline
    const end = Math.max(P.budget || 180, P.spent || 0);
    const pct = (s) => (100 * s) / end;
    const blocks = P.rounds.map((x) => `<div class="tl-block${x.new.found ? " flag" : ""}" title="Round ${x.round} · ${esc(arm(x.arm).name)} · ${f1(x.cost)} s · reward ${x.reward.toFixed(2)}"
      style="left:${pct(x.spent - x.cost)}%;width:${pct(x.cost)}%;--c:${arm(x.arm).color}"><span class="tl-fill" style="height:${Math.max(6, 100 * x.reward)}%"></span><span class="tl-n">${x.round}</span></div>`).join("");
    const cur = P.current ? `<div class="tl-block live" style="left:${pct(P.spent || 0)}%;width:${pct(P.current.arm === "inspector" ? 6 : 10)}%;--c:${arm(P.current.arm).color}"><span class="tl-n">${P.current.round}</span></div>` : "";
    const mark = P.catch ? `<div class="tl-catch" style="left:${pct(P.catch.seconds)}%"><span>caught · ${f1(P.catch.seconds)} s</span></div>` : "";
    const ticks = Array.from({ length: Math.floor(end / 30) + 1 }, (_, i) => i * 30).map((s) => `<span class="tl-tick" style="left:${pct(s)}%">${s} s</span>`).join("");
    h += `<div class="timeline"><div class="tl-track">${blocks}${cur}${mark}</div><div class="tl-axis">${ticks}</div></div>`;
    if (P.starting) h += `<p class="f1-wait"><span class="pulse"></span>Starting one game per playing agent…</p>`;
    // the decision
    const d = P.current || (P.rounds.length ? P.rounds[P.rounds.length - 1] : null);
    h += `<div class="f1-cols"><div>`;
    if (d) {
      const a = arm(d.arm);
      h += `<p class="sub-h">${P.current ? "Now" : "Last"} · round ${d.round}</p><p class="f1-now"><span class="sw" style="background:${a.color}"></span><b>${esc(a.name)}</b><span class="dim">${esc(a.what)}</span></p>`;
      const ucb = d.ucb || {};
      if (!Object.keys(ucb).length) h += `<p class="dim f1-why">UCB1 first tries every agent once${d.arm === "inspector" ? " (the inspector becomes available once a screenshot exists)" : ""}.</p>`;
      else {
        const max = Math.max(...Object.values(ucb), 0.01);
        h += `<p class="dim f1-why">Score = average reward so far + a bonus that shrinks the more an agent has played. The highest score gets the turn.</p>`;
        h += Object.entries(ucb).map(([n, v]) => {
          const mean = (d.mean || {})[n] ?? 0, bonus = Math.max(0, v - mean);
          return `<div class="ucb-row${n === d.arm ? " win" : ""}"><span class="who"><span class="sw" style="background:${arm(n).color}"></span>${esc(arm(n).name)}</span>
            <span class="ucb-bar"><span class="m" style="width:${(100 * mean) / max}%;background:${arm(n).color}"></span><span class="b" style="width:${(100 * bonus) / max}%;--c:${arm(n).color}"></span></span>
            <span class="num">${v.toFixed(2)}</span></div>`;
        }).join("") + `<p class="note">Solid: average reward · light: exploration bonus · played ${Object.entries(d.tried || {}).map(([n, c]) => `${arm(n).name} ${c}×`).join(", ")}</p>`;
      }
    }
    if (P.coverage) h += `<p class="sub-h">Covered so far</p>` +
      `<div class="meter"><span class="what">Cells</span><div class="track cells"><span style="width:${P.coverage.cell_coverage}%"></span></div><span class="num">${f1(P.coverage.cell_coverage)}%</span></div>` +
      `<div class="meter"><span class="what">Walls</span><div class="track walls"><span style="width:${P.coverage.wall_coverage}%"></span></div><span class="num">${f1(P.coverage.wall_coverage)}%</span></div>`;
    h += `</div><div>`;
    // the inspector
    if (P.looking) h += `<p class="sub-h">Vision inspector</p><div class="f1-look wait"><span class="pulse"></span>Looking at a screenshot from the ${esc(arm(P.looking.agent).name)}'s game, ${LEVEL(P.looking.level)} <span class="timer" id="f1-look-timer"></span></div>`;
    else if (P.look) h += lookView(P.look);
    else if (P.coord && !P.catch) h += `<p class="sub-h">Vision inspector</p><p class="dim">Waits for a screenshot of a ball at rest, then asks the model where the ball is.</p>`;
    h += `</div></div>`;
    // outcome
    if (P.catch) {
      const c = P.catch, rule = c.finding[0] === "rule";
      const v = (c.violations || []).filter((x) => rule && x.rule === c.finding[1]);
      h += `<div class="f1-catch"><p class="big">Caught: ${esc(rule ? c.finding[1] : String(c.finding[1]).replace(/_/g, " "))} <span>on ${LEVEL(c.finding[2])}</span></p>
        <p>${f1(c.seconds)} s into the ${f1(P.budget)} s budget · round ${c.round} · ${esc(arm((P.rounds.find((r) => r.round === c.round) || {}).arm).name)}</p>
        ${v.length ? `<p class="dim">${esc(v[0].explanation)}</p>` : ""}
        <p class="note">${rule ? "A confirmed bug: a deterministic rule fired." : "A suspicion: the vision model's finding, kept in its own list, never counted as a confirmed bug."}
        The demo ends the part here; the evaluation keeps playing for the full budget.</p></div>`;
    } else if (P.end && P.bug && P.bug !== "clean") {
      h += `<div class="f1-catch bad"><p class="big">Not caught in ${f1(P.end.spent)} s</p>
        <p>${P.end.rounds} rounds · ${f1((P.end.coverage || {}).cell_coverage)}% of cells covered · ${(P.end.violations || []).length} rule violations</p>
        <p class="note">The planted bug stayed hidden for this seed and budget. Misses are part of the results: the evaluation reports every seed.</p></div>`;
    } else if (P.end && (!P.bug || P.bug === "clean")) {
      const nv = (P.end.violations || []).length, ns = (P.end.suspicions || []).length;
      h += `<div class="f1-catch ${nv ? "bad" : "calm"}"><p class="big">${nv} rule violations · ${ns} model suspicions</p>
        <p>${P.end.rounds} rounds · ${f1(P.end.spent)} s of play · ${f1((P.end.coverage || {}).cell_coverage)}% of cells covered</p>
        <p class="note">Over the whole evaluation: 0 rule false alarms in 90 runs. The vision model wrongly flags about 5% of its looks; those
          stay in the separate suspected list.</p></div>`;
    }
    return h;
  }

  function lookView(L) {
    const mk = (p, cls) => (p ? `<span class="mk ${cls}" style="left:${100 * p[0]}%;top:${100 * p[1]}%"></span>` : "");
    const verdict = L.suspicion
      ? `<p class="f1-verdict bad"><b>${esc(L.suspicion.type.replace(/_/g, " "))}</b> · ${esc(L.suspicion.detail)}</p>`
      : `<p class="f1-verdict ok">Ball where the physics says (${f1(L.off_px)} px off): no suspicion</p>`;
    return `<p class="sub-h">What the vision model saw · ${LEVEL(L.level)} · ${f1(L.seconds)} s</p>
      <div class="f1-crop"><img src="${L.crop}" alt="The zoomed screenshot sent to the model">${mk(L.ball_xy, "phys")}${mk(L.seen_xy, "seen")}</div>
      <p class="note"><span class="lgd phys"></span> where the physics puts the ball · <span class="lgd seen"></span> where the model says it is</p>${verdict}`;
  }

  function reportView(P) {
    const steps = (P.steps || []).filter((t) => !t.startsWith("report:")).map((t) => `<li>${esc(stepText(t))}</li>`).join("");
    let h = `<p class="f1-sub">From the catch in part 1, made by <code>harness/bug_report.py</code> while you watch. Every step is a fresh game replayed under the monitor.</p>
      <ol class="f1-checks">${steps}${P.report ? "" : `<li class="wait"><span class="pulse"></span>working…</li>`}</ol>`;
    if (P.report) {
      const r = P.report;
      h += `<div class="f1-report"><img src="/api/live/demo-report/${encodeURIComponent(P.folder)}/evidence.png" alt="The moment of the bug" onerror="this.remove()">
        <div><p class="big">${r.original.shots} shots → ${r.minimal_shots}</p><p>${esc(r.explanation || r.original.explanation)}</p>
        <p class="dim">Deterministic: ${r.deterministic ? "same tick in 3 of 3 fresh games" : "no"} · control without the flag: ${r.control && !r.control.fired_without_flags ? "nothing fires" : "fires"}</p></div></div>`;
    }
    return h;
  }

  function replayView(P) {
    let h = `<p class="f1-sub">The report's minimal steps in a game window, in real time. The monitor watches every tick.</p>`;
    h += `<ol class="f1-checks">${(P.rlog || []).map((x) => `<li>${esc(x)}</li>`).join("")}${!P.rend ? `<li class="wait"><span class="pulse"></span>playing…</li>` : ""}</ol>`;
    if (P.rviol) h += `<div class="f1-catch"><p class="big">${esc(P.rviol.rule)} on tick ${P.rviol.tick}</p>
      <p>${P.rviol.same_tick ? "The same tick as in the bug report ✓ (the game is deterministic, so the report reproduces exactly)" : "The report said another tick"}</p></div>`;
    else if (P.rend && !P.rend.fired) h += `<div class="f1-catch bad"><p class="big">The rule did not fire</p></div>`;
    return h;
  }

  function startLookTimer() {
    stopLookTimer();
    const t0 = performance.now();
    F.timer = setInterval(() => { const el = $("f1-look-timer"); if (el) el.textContent = `${((performance.now() - t0) / 1000).toFixed(0)} s`; }, 250);
  }
  function stopLookTimer() { if (F.timer) clearInterval(F.timer); F.timer = null; }

  // ---- start ----
  reset();
  loadEval();
  refresh().then((s) => {
    if (s && s.run && s.run.running && s.run.kind === "final1") connect(s.run.name);
    else if (location.hash === "#live/play") playLast();  // fallback link: play the last complete recording, no game or model needed
    else if (location.hash.startsWith("#live/play/")) playLast(decodeURIComponent(location.hash.slice(11)));
  });
  setInterval(async () => {
    if (F.mode !== "idle" || document.hidden) return;
    const s = await refresh();  // a run started elsewhere (another tab, the command line via the API): follow it
    if (s && s.run && s.run.running && s.run.kind === "final1" && F.mode === "idle" && !$("live-final1").hidden) connect(s.run.name);
  }, 3000);
})();
