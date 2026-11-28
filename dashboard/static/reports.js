// PLAY FORGE dashboard: Bug Reports tab. Everything comes from /api/reports (harness/results/bug_reports/).
(() => {
  const el = (id) => document.getElementById(id);
  const h = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // Plain-words titles for the monitor rules and the inspector's suspicion types.
  const TITLES = {
    out_of_bounds: "Ball passes through a wall",
    impossible_speed: "Ball gains impossible speed",
    hole_mismatch: "Holed ball is not where the hole is",
    never_rests: "Ball does not come to rest",
    stroke_mismatch: "Shot counter is wrong",
    invalid_state: "Ball's position or speed becomes invalid",
    ball_drawn_off: "Ball is drawn away from where it is",
    ball_not_visible: "Ball is not drawn",
  };
  const LEVEL = (l) => (l || "").replace("level_0", "Level ").replace("level_", "Level ");
  const isVisual = (r) => "suspicion" in r;
  const origin = (r) => (r.bugs && r.bugs.length ? { cls: "planted", text: "Planted: " + r.bugs.join(", ") }
                                                 : { cls: "original", text: "Found in the unmodified game" });
  const pct = (a, b) => (b ? Math.round((100 * a) / b) : 0);

  let reports = [], current = null;

  function shrink(r) {
    if (isVisual(r)) return r.start ? "ball placed, no shots" : r.minimal;
    const from = r.original ? r.original.shots : null;
    const to = r.minimal_shots;
    const shots = (n) => `${n} shot${n === 1 ? "" : "s"}`;
    if (r.start && !to) return `ball placed at (${r.start.x.toFixed(0)}, ${r.start.y.toFixed(0)}), no shot needed`;
    return (r.start ? "placed ball + " : "") + shots(to) + (from !== null && from !== to ? ` (from ${from})` : "");
  }

  function listItem(r, i) {
    const o = origin(r);
    const kind = isVisual(r) ? '<span class="kind vis">visual · suspected</span>' : '<span class="kind rule">rule</span>';
    return `<button class="rep-item${current === i ? " active" : ""}" data-i="${i}">
      <span class="rep-top">${kind}<span class="rep-level">${h(LEVEL(r.level))}</span></span>
      <span class="rep-title">${h(TITLES[isVisual(r) ? r.suspicion : r.rule] || r.rule || r.suspicion)}</span>
      <span class="rep-sub"><span class="origin ${o.cls}">${h(o.text)}</span> · ${h(shrink(r))}</span>
    </button>`;
  }

  function meter(label, fired, trials, invert = false) {
    const p = pct(fired, trials);
    return `<div class="meter rel"><span class="what">${h(label)}</span>
      <span class="track bar${invert ? " ctl" : ""}"><span style="width:${p}%"></span></span>
      <span class="num">${fired}/${trials}</span></div>`;
  }

  function steps(r) {
    const out = [];
    const st = r.start;
    if (st) {
      const moving = Math.abs(st.vx || 0) + Math.abs(st.vy || 0) > 0;
      out.push(`Place the ball at <b>(${st.x.toFixed(0)}, ${st.y.toFixed(0)})</b>` +
        (moving ? ` moving at <b>(${st.vx.toFixed(0)}, ${st.vy.toFixed(0)}) px/s</b>` : " at rest") +
        ' <span class="dim">(test command <code>place</code>)</span>');
    }
    (r.sequence || []).forEach((s, k) => {
      const when = s.when === "rest" ? "ball at rest" : s.when === "now" ? "immediately"
        : `${s.gap} ticks after shot ${k} (ball still moving)`;
      out.push(`Shoot at <b>${s.angle.toFixed(1)}°</b>, power <b>${(100 * s.power).toFixed(0)}%</b> <span class="dim">· ${h(when)}</span>`);
    });
    if (!out.length) out.push("Start the level.");
    if (!isVisual(r) && r.violation_tick != null)
      out.push(`The monitor flags <code>${h(r.rule)}</code> on tick ${r.violation_tick} <span class="dim">(${(r.violation_tick / 120).toFixed(2)} s)</span>`);
    if (isVisual(r)) out.push("Look at the ball.");
    return out.map((x) => `<li>${x}</li>`).join("");
  }

  function replayCmd(r) {
    const flags = (r.bugs || []).map((b) => ` --bug ${b}`).join("");
    return `python harness/monitor_trace.py ${r.path}/minimal_trace.json${flags}`;
  }

  function ruleReliability(r) {
    const rows = [];
    rows.push(`<div class="check-line"><span class="dot ${r.deterministic ? "ok" : "bad"}"></span>
      Exact replay: ${r.deterministic ? "same tick in 3 of 3 fresh games" : "ticks differ " + h(JSON.stringify(r.exact_replay_ticks))}</div>`);
    if (r.control) rows.push(`<div class="check-line"><span class="dot ${r.control.fired_without_flags ? "bad" : "ok"}"></span>
      Control without ${h(r.bugs.join(", "))}: ${r.control.fired_without_flags ? "the rule still fires (cause not the flag)" : "nothing fires, so the flagged code is the cause"}</div>`);
    else rows.push(`<div class="check-line"><span class="dot mid"></span>No build flag: this happens in the unmodified game</div>`);
    const noise = (r.robustness || []).map((x) => meter(
      x.start_px != null ? `start ±${x.start_px} px` : `${x.scope === "last shot only" ? "last shot" : "all shots"} ±${x.angle_deg}° ±${Math.round(x.power_pct)}%`,
      x.fired, x.trials));
    return rows.join("") + (noise.length ? `<p class="sub-h">Still triggers with small input changes</p>${noise.join("")}
      <p class="note">High = easy to hit in normal play; low = needs the exact input.</p>` : "");
  }

  function visualReliability(r) {
    const types = (o) => Object.entries(o || {}).map(([k, v]) => `${h(k)} ${v}`).join(", ");
    const t = r.suspicion_types || {};
    return `<div class="check-line"><span class="dot mid"></span>Suspected by the vision model; the physics rules see nothing wrong</div>
      ${meter("replayed frame", r.flagged_on_replayed_frame, r.looks)}
      ${meter("ball placed", r.flagged_with_placed_ball, r.looks)}
      ${r.control_flagged_without_flags != null ? meter("control, no flag", r.control_flagged_without_flags, r.looks, true) : ""}
      <p class="note">Looks that raised a suspicion. What the model called it: ${types(t["replayed frame"])}${t["placed ball"] ? "; placed: " + types(t["placed ball"]) : ""}.
      The control should stay at 0.</p>`;
  }

  function detail(i, push = true) {
    current = i;
    const r = reports[i];
    if (push) history.replaceState(null, "", "#reports/" + r.id);
    document.querySelectorAll(".rep-item").forEach((b) => b.classList.toggle("active", Number(b.dataset.i) === i));
    const o = origin(r);
    const title = TITLES[isVisual(r) ? r.suspicion : r.rule] || r.rule || r.suspicion;
    const what = isVisual(r) ? r.original_detail : r.explanation || (r.original && r.original.explanation);
    const img = r.files.includes("evidence.png")
      ? `<a href="/api/reports/${encodeURIComponent(r.id)}/evidence.png" target="_blank" rel="noopener">
           <img class="evidence" src="/api/reports/${encodeURIComponent(r.id)}/evidence.png" alt="The moment of the bug, ball ringed in red"></a>` : "";
    const files = r.files.filter((f) => f !== "evidence.png")
      .map((f) => `<a href="/api/reports/${encodeURIComponent(r.id)}/${f}" target="_blank" rel="noopener">${f}</a>`).join(" · ");
    el("rep-detail").innerHTML = `
      <div class="rep-head">
        <div><p class="eyebrow">${h(LEVEL(r.level))} · seed ${h(r.seed)} · <span class="origin ${o.cls}">${h(o.text)}</span></p>
        <h2 class="rep-h">${h(title)}</h2></div>
        <span class="badge ${isVisual(r) ? "" : "ok"}">${isVisual(r) ? "suspected" : r.confirmed ? "confirmed" : "not reproduced"}</span>
      </div>
      <p class="what">${h(what || "")}</p>
      ${r.original && r.original.placed_start ? `<p class="note">This evidence comes from a ball we placed with the test-only <code>place</code> command (a scan of start points), not from an agent's play.</p>` : ""}
      ${r.known_anomaly ? `<div class="verdict"><p class="sub-h">Our classification · ${h(r.known_anomaly.id)}</p><p>${h(r.known_anomaly.status)}</p></div>` : ""}
      <div class="watch">
        <div class="watch-row">
          <button class="primary" id="rw-go">▶ Replay in the game</button>
          <div class="seg small" id="rw-speed">${[[1, "1×"], [0.5, "½×"], [0.25, "¼×"]].map(([v, t]) =>
            `<button class="seg-btn${v === replaySpeed ? " active" : ""}" data-v="${v}">${t}</button>`).join("")}</div>
          <button class="ghost" id="rw-stop" hidden>Stop</button>
          <span class="dim watch-hint">${isVisual(r) ? "opens the game with the ball where the model flagged it" : "opens the game and replays the minimal steps; the monitor watches every tick"}</span>
        </div>
        <ol class="watch-log" id="rw-log" hidden></ol>
      </div>
      <div class="rep-cols">
        <div>
          ${img}
          <p class="note">Red ring: where the physics puts the ball.</p>
        </div>
        <div>
          <p class="sub-h">Steps to reproduce · ${h(shrink(r))}</p>
          <ol class="rep-steps">${steps(r)}</ol>
          <p class="sub-h">How reliable</p>
          ${isVisual(r) ? visualReliability(r) : ruleReliability(r)}
        </div>
      </div>
      ${isVisual(r) ? "" : `<p class="sub-h">Replay it</p><div class="cmd"><code id="rep-cmd">${h(replayCmd(r))}</code>
        <button class="ghost" id="rep-copy">Copy</button></div>`}
      <p class="note">Files: ${files} · <code>${h(r.path)}</code></p>`;
    const copy = el("rep-copy");
    if (copy) copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(el("rep-cmd").textContent); copy.textContent = "Copied"; }
      catch (e) { copy.textContent = "Select and copy"; }
    });
    el("rw-speed").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      replaySpeed = Number(b.dataset.v);
      el("rw-speed").querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
    }));
    el("rw-go").addEventListener("click", () => startReplay(r));
    el("rw-stop").addEventListener("click", () => fetch("/api/live/stop", { method: "POST" }));
  }

  // --- Replay in a game window (harness/replay_window.py via /api/live/replay; one game at a time) ---
  let replaySpeed = 1, replaySource = null;

  function logLine(html, cls = "") {
    const li = document.createElement("li");
    if (cls) li.className = cls;
    li.innerHTML = html;
    el("rw-log").appendChild(li);
  }

  async function startReplay(r) {
    const log = el("rw-log");
    log.hidden = false;
    log.innerHTML = "";
    el("rw-go").disabled = true;
    logLine("Opening the game…", "dim");
    let res;
    try {
      res = await fetch("/api/live/replay", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ report: r.id, speed: replaySpeed }) });
    } catch (e) { res = null; }
    if (!res || !res.ok) {
      const msg = res ? (await res.json().catch(() => ({}))).detail || res.statusText : "the dashboard is not reachable";
      logLine(`Could not start: ${h(msg)}`, "bad");
      el("rw-go").disabled = false;
      return;
    }
    const { name } = await res.json();
    el("rw-stop").hidden = false;
    if (replaySource) replaySource.close();
    const es = (replaySource = new EventSource("/api/live/stream?name=" + encodeURIComponent(name)));
    es.onmessage = (m) => {
      const e = JSON.parse(m.data);
      if (e.type === "replay_start") logLine(`Game open: ${h(LEVEL(e.level.replace(".tscn", "")))}, seed ${h(e.seed)}` +
        (e.bugs.length ? `, build flag <code>${h(e.bugs.join(", "))}</code>` : ", unmodified game") + ` · ${e.speed}× speed`);
      else if (e.type === "placed") logLine(`Ball placed at (${e.x.toFixed(0)}, ${e.y.toFixed(0)})` +
        (Math.abs(e.vx) + Math.abs(e.vy) > 0 ? ` moving at (${e.vx.toFixed(0)}, ${e.vy.toFixed(0)}) px/s` : " at rest"));
      else if (e.type === "shot") logLine(`Shot ${e.n}: ${e.angle.toFixed(1)}°, power ${(100 * e.power).toFixed(0)}%`);
      else if (e.type === "violation") logLine(`Monitor: <b>${h(e.rule)}</b> on tick ${e.tick}` +
        (e.same_tick === true ? ` · <span class="ok">same tick as the report ✓</span>` : e.same_tick === false && e.expected ? ` · <span class="bad">report said tick ${r.violation_tick}</span>` : "") +
        `<span class="dim"> · ${h(e.explanation)}</span>`, e.expected ? "hit" : "dim");
      else if (e.type === "at_rest") logLine("Ball at rest: look at the game window.");
      else if (e.type === "replay_end") logLine(e.status === "stopped" ? "Stopped." :
        r.rule ? (e.fired ? (e.same_tick ? "Done: reproduced exactly." : "Done: the rule fired.") : `Done: <span class="bad">${h(r.rule)} did not fire</span>.`) : "Done.",
        e.status === "stopped" ? "dim" : e.fired || !r.rule ? "ok" : "bad");
    };
    es.addEventListener("end", () => { es.close(); el("rw-go").disabled = false; el("rw-stop").hidden = true; });
    es.onerror = () => { if (es.readyState === EventSource.CLOSED) { el("rw-go").disabled = false; el("rw-stop").hidden = true; } };
  }

  function render(d) {
    reports = d.reports;
    const rule = reports.filter((r) => !isVisual(r)), vis = reports.filter(isVisual);
    const orig = reports.filter((r) => !(r.bugs && r.bugs.length));
    const det = rule.filter((r) => r.deterministic).length;
    const ctl = reports.filter((r) => (r.control && !r.control.fired_without_flags) || r.control_flagged_without_flags === 0).length;
    const withCtl = reports.filter((r) => r.control || r.control_flagged_without_flags != null).length;
    el("rep-meta").innerHTML = `<span class="pill"><span class="k">reports</span> <span class="v">${reports.length}</span></span>
      <span class="pill"><span class="k">game</span> <span class="v">2DGolf</span></span>`;
    el("rep-stats").hidden = false;
    el("rep-stats").innerHTML = [
      ["Rule-confirmed", rule.length, `${det} of ${rule.length} replay on the same tick every time`],
      ["Visual, suspected", vis.length, "vision model, checked with and without the flag"],
      ["Clean control", `${ctl}<small>/${withCtl}</small>`, "same input without the flag fires nothing"],
      ["Unmodified game", orig.length, "not planted by us"],
    ].map(([l, v, d2]) => `<div class="stat"><div class="label">${l}</div><div class="value">${v}</div><div class="detail">${d2}</div></div>`).join("");
    // planted bugs first by rule, then visual, then the original-game ones
    const order = (r) => (isVisual(r) ? 1 : 0) + (r.bugs && r.bugs.length ? 0 : 2);
    reports = reports.map((r, i) => [r, i]).sort((a, b) => order(a[0]) - order(b[0]) || a[1] - b[1]).map((x) => x[0]);
    el("rep-list").innerHTML = reports.map(listItem).join("") || '<p class="dim">No reports yet: run harness/bug_report.py.</p>';
    el("rep-list").querySelectorAll(".rep-item").forEach((b) => b.addEventListener("click", () => detail(Number(b.dataset.i))));
    el("rep-source").innerHTML = `Source: <code>${h(d.source)}</code>`;
    const want = location.hash.startsWith("#reports/") ? location.hash.slice(9) : null;
    const at = reports.findIndex((r) => r.id === want);
    if (reports.length) detail(at >= 0 ? at : 0, at >= 0);
  }

  document.addEventListener("keydown", (e) => {
    if (!document.getElementById("tab-reports").classList.contains("active") || !reports.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      detail(Math.max(0, Math.min(reports.length - 1, (current ?? 0) + (e.key === "ArrowDown" ? 1 : -1))));
    }
  });

  fetch("/api/reports")
    .then((res) => (res.ok ? res.json() : res.json().then((j) => Promise.reject(new Error(j.detail || res.statusText)))))
    .then(render)
    .catch((e) => { el("rep-error").hidden = false; el("rep-error").textContent = "Could not load the reports: " + e.message; el("rep-meta").innerHTML = ""; });
})();
