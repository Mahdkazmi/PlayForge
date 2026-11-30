// PLAY FORGE dashboard: Live Run tab.
// Live: the server runs harness/demo_mid1.py --events and streams its events here (Server-Sent Events).
// Replay: a saved recording is played back with its recorded timing; no game or model needed.
// Both go through handle(event), so a replay looks exactly like the live run did.

const LIVE = {
  mode: "idle",          // idle | live | replay
  source: null,          // EventSource while live
  replayToken: 0,        // bumping it cancels a replay
  status: null,
  recordings: [],
  parts: [],
  thinkingTimer: null,
  geo: null,             // current level geometry for the canvas
  path: [],              // ball positions of the current shot
  marks: [],             // violation positions on the current level
  hint: "",
  drawQueued: false,
};

const DEFAULT_PARTS = [
  { part: 1, title: "Boundary-Breaker finds power_overflow" },
  { part: 2, title: "Explorer finds hole_offset" },
  { part: 3, title: "Boundary-Breaker on the clean game" },
];
const AGENT_TAG = { "Boundary-Breaker": ["BB", "b"], Explorer: ["E", "e"] };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clock = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");
const stripPart = (t) => String(t || "").replace(/^Part \d+:\s*/, "");

// ---- status and controls ----------------------------------------------------

function setCheck(id, ok, text, warn = false) {
  const el = $(id);
  el.textContent = text;
  el.parentElement.querySelector(".dot").className = "dot " + (ok ? "ok" : warn ? "mid" : "bad");
}

async function refreshStatus() {
  try {
    const s = await (await fetch("/api/live/status")).json();
    LIVE.status = s;
    setCheck("chk-ollama", s.ollama.ok, s.ollama.ok ? `reachable · ${s.ollama.version}` : "not reachable — run: ollama serve");
    setCheck("chk-model", s.model.loaded, s.model.loaded ? `${s.model.name} loaded` : `${s.model.name} not loaded — warm it up`);
    setCheck("chk-godot", s.godot.ok, s.godot.ok ? `found (${s.godot.source})` : s.godot.source);
    const recs = await (await fetch("/api/live/recordings")).json();
    LIVE.recordings = recs.filter((r) => (r.demo || "mid1") === "mid1");  // Final-1 recordings are played in their own view
    $("btn-replay").title = recs.length ? `Recorded ${clock(recs[0].recorded)}` : "No completed run recorded yet";
    updateButtons();
    return s;
  } catch (e) {
    setCheck("chk-ollama", false, "dashboard server not reachable");
    return null;
  }
}

function updateButtons() {
  const s = LIVE.status;
  const busy = LIVE.mode !== "idle" || (s && s.run && s.run.running);
  $("btn-start").disabled = busy || !s || !s.ollama.ok || !s.godot.ok;
  $("btn-stop").disabled = !busy;
  $("btn-replay").disabled = busy || !LIVE.recordings.length;
  $("btn-warmup").disabled = !s || !s.ollama.ok;
}

function message(text, bad = false) {
  $("control-msg").textContent = text || "";
  $("control-msg").classList.toggle("bad", bad);
}

function setMode(mode, label) {
  LIVE.mode = mode;
  const m = $("mode");
  m.hidden = !label;
  m.className = "mode " + (mode === "idle" ? "ended" : mode);
  m.textContent = label || "";
  updateButtons();
}

$("btn-warmup").addEventListener("click", async () => {
  const b = $("btn-warmup");
  b.disabled = true;
  b.textContent = "Warming up…";
  message("Loading the model into memory; the first time this can take a minute or more.");
  try {
    const r = await fetch("/api/live/warmup", { method: "POST" });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || r.statusText);
    message(`Model ready (${d.model}, ${fmt(d.seconds)} s).`);
  } catch (e) {
    message("Warm-up failed: " + e.message, true);
  }
  b.textContent = "Warm up model";
  refreshStatus();
});

$("btn-start").addEventListener("click", async () => {
  message("Starting… the game window will open on this screen.");
  try {
    const r = await fetch("/api/live/start", { method: "POST" });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || r.statusText);
    connect(d.name);
  } catch (e) {
    message("Could not start: " + e.message, true);
    refreshStatus();
  }
});

$("btn-stop").addEventListener("click", async () => {
  if (LIVE.mode === "replay") {
    LIVE.replayToken++;
    finishReplay(true);
    return;
  }
  $("btn-stop").disabled = true;
  message("Stopping… closing the game.");
  try {
    const d = await (await fetch("/api/live/stop", { method: "POST" })).json();
    message(d.result === "killed" ? "Stopped (the game had to be closed forcibly)." : "Stopped.");
  } catch (e) {
    message("Stop failed: " + e.message, true);
  }
});

$("btn-replay").addEventListener("click", () => {
  if (LIVE.recordings.length) replay(LIVE.recordings[0]);
});

// ---- live and replay ---------------------------------------------------------

function connect(name) {
  resetView();
  setMode("live", "LIVE");
  message("");
  const es = new EventSource("/api/live/stream?name=" + encodeURIComponent(name));
  LIVE.source = es;
  es.onmessage = (e) => handle(JSON.parse(e.data));
  es.addEventListener("end", (e) => {
    es.close();
    LIVE.source = null;
    const st = JSON.parse(e.data);
    stopThinking();
    setMode("idle", st.status === "complete" ? "LIVE RUN COMPLETE" : st.status === "stopped" ? "STOPPED" : "RUN ENDED (" + st.status + ")");
    if (st.status === "failed") message("The demo ended without finishing; see dashboard/recordings/" + name.replace(".jsonl", ".log"), true);
    refreshStatus();
  });
  es.onerror = () => {
    if (es.readyState === EventSource.CLOSED || LIVE.source !== es) return;
    es.close(); // reconnect from the start of the file, on a clean view
    LIVE.source = null;
    setTimeout(async () => {
      const s = await refreshStatus();
      if (s && s.run.running && (s.run.kind || "demo") === "demo") connect(s.run.name);
      else setMode("idle", "");
    }, 1500);
  };
}

async function replay(rec) {
  let events;
  try {
    const r = await fetch("/api/live/recordings/" + encodeURIComponent(rec.name));
    events = await r.json();
    if (!r.ok) throw new Error(events.detail || r.statusText);
  } catch (e) {
    message("Could not load the recording: " + e.message, true);
    return;
  }
  const token = ++LIVE.replayToken;
  resetView();
  message("");
  setMode("replay", `REPLAY (recorded ${clock(rec.recorded)})`);
  const t0 = performance.now();
  for (const ev of events) {
    const wait = ev.t * 1000 - (performance.now() - t0);
    if (wait > 0) await sleep(wait);
    if (token !== LIVE.replayToken) return;
    handle(ev);
  }
  finishReplay(false, rec);
}

function finishReplay(cancelled, rec) {
  stopThinking();
  setMode("idle", cancelled ? "REPLAY STOPPED" : `REPLAY FINISHED (recorded ${clock(rec && rec.recorded)})`);
  updateButtons();
}

// ---- event handling ------------------------------------------------------------

function resetView() {
  stopThinking();
  LIVE.parts = DEFAULT_PARTS.map((p) => ({ ...p, state: "pending" }));
  renderSteps();
  $("feed").innerHTML = "";
  $("alert").hidden = true;
  $("summary").hidden = true;
  LIVE.geo = null;
  LIVE.path = [];
  LIVE.marks = [];
  LIVE.hint = "current shot";
  queueDraw();
}

function handle(ev) {
  switch (ev.type) {
    case "run_start":
      if (ev.parts && ev.parts.length) {
        LIVE.parts = ev.parts.map((p) => ({ part: p.part, title: stripPart(p.title), state: "pending" }));
        renderSteps();
      }
      break;
    case "part_start": {
      const p = LIVE.parts.find((x) => x.part === ev.part);
      if (p) { p.state = "active"; p.title = stripPart(ev.title) || p.title; }
      renderSteps();
      $("alert").hidden = true;
      LIVE.marks = [];
      feed(`<div class="divider">Part ${ev.part}<small>${esc(stripPart(ev.title))}</small></div>`, "plain");
      break;
    }
    case "level":
      LIVE.geo = ev;
      LIVE.path = [ev.ball];
      LIVE.marks = [];
      LIVE.hint = ev.level;
      feed(`<div class="level">→ ${esc(ev.level)}</div>`, "plain");
      queueDraw();
      break;
    case "ball":
      LIVE.path.push([ev.x, ev.y]);
      queueDraw();
      break;
    case "thinking_start":
      startThinking(ev);
      break;
    case "thinking_end":
      stopThinking();
      break;
    case "shot": {
      stopThinking();
      const [tag, cls] = AGENT_TAG[ev.agent] || [ev.agent, ""];
      const last = LIVE.path[LIVE.path.length - 1];
      LIVE.path = last ? [last] : [];
      LIVE.hint = `${ev.level} · shot ${ev.shot}`;
      const target = ev.follow_up ? "follow-up at the nearest wall" : ev.target;
      feed(`<div class="row"><span class="tag ${cls}" title="${esc(ev.agent)}">${tag}</span>` +
        `<span class="num">Shot ${ev.shot}</span>` +
        `<span class="meta-s">${esc(ev.level)} · ${fmt(ev.angle)}° · power ${fmt(ev.power, 2)}</span>` +
        (target ? `<span class="target">${esc(target)}</span>` : "") + `</div>` +
        (ev.reason ? `<p class="reason">“${esc(ev.reason)}”</p>` : ""));
      queueDraw();
      break;
    }
    case "violation":
      showAlert(ev);
      if (ev.position) LIVE.marks.push(ev.position);
      feed(`<div class="row vio"><b>${esc(ev.kind)}</b> ${esc(ev.invariant)} on shot ${ev.shot}</div>`);
      queueDraw();
      break;
    case "part_end": {
      const p = LIVE.parts.find((x) => x.part === ev.part);
      if (p) {
        p.state = "done";
        p.result = ev.result;
        p.ok = ev.expected ? ev.caught_at !== null && ev.caught_at !== undefined : ev.violations === 0;
      }
      renderSteps();
      if (!ev.expected && ev.violations === 0) showCalm(ev);
      break;
    }
    case "summary":
      showSummary(ev);
      break;
    case "run_end":
      stopThinking();
      if (ev.status === "stopped") feed(`<div class="level">Run stopped.</div>`, "plain");
      break;
  }
}

function feed(html, kind) {
  const list = $("feed");
  const empty = list.querySelector(".feed-empty");
  if (empty) empty.remove();
  const li = document.createElement("li");
  if (kind === "plain") li.className = "plain";
  li.innerHTML = html;
  list.prepend(li);
}

function renderSteps() {
  $("steps").innerHTML = LIVE.parts.map((p) =>
    `<li class="step ${p.state}${p.state === "done" ? (p.ok ? " ok" : " bad") : ""}">` +
    `<span class="n">${String(p.part).padStart(2, "0")} · ${p.state === "active" ? "running" : p.state === "done" ? "done" : "next"}</span>` +
    `<span class="t">${esc(p.title)}</span>` +
    (p.result ? `<span class="r">${esc(p.result)}</span>` : "") + `</li>`
  ).join("");
}

function startThinking(ev) {
  stopThinking();
  const t0 = performance.now();
  $("thinking-text").textContent = `The ${ev.agent || "agent"} is asking ${ev.model || "the model"} to choose a target`;
  $("thinking-timer").textContent = "0 s";
  $("thinking").hidden = false;
  LIVE.thinkingTimer = setInterval(() => {
    $("thinking-timer").textContent = `${Math.round((performance.now() - t0) / 1000)} s`;
  }, 250);
}

function stopThinking() {
  if (LIVE.thinkingTimer) clearInterval(LIVE.thinkingTimer);
  LIVE.thinkingTimer = null;
  $("thinking").hidden = true;
}

function showAlert(ev) {
  const caught = ev.kind === "BUG CAUGHT";
  const a = $("alert");
  a.className = "card alert";
  a.innerHTML =
    `<div class="kind">${esc(ev.kind)}</div>` +
    `<div class="big">${caught ? esc(ev.bug) + " caught" : esc(ev.invariant) + " fired"}</div>` +
    `<dl><dt>Bug</dt><dd>${esc(ev.bug)}</dd><dt>Invariant</dt><dd>${esc(ev.invariant)}</dd>` +
    `<dt>Shot</dt><dd>${ev.shot} · ${esc(ev.agent)} · ${esc(ev.level)}</dd></dl>` +
    `<p class="why">${esc(ev.explanation)}</p>`;
  a.hidden = false;
}

function showCalm(ev) {
  const a = $("alert");
  a.className = "card alert calm";
  a.innerHTML = `<div class="kind" style="color:#6fd38a">NO FALSE ALARMS</div>` +
    `<div class="big">${ev.shots} shots, 0 violations</div>` +
    `<p class="why">No bug was planted, and the invariant checks stayed quiet.</p>`;
  a.hidden = false;
}

function showSummary(ev) {
  const s = $("summary");
  s.innerHTML = `<h2>Summary</h2><ul>` +
    (ev.results || []).map((r) => `<li><span>Part ${r.part}</span>${esc(r.result)}</li>`).join("") +
    `</ul><p class="total">Finished in ${Math.round(ev.seconds)} s.</p>`;
  s.hidden = false;
}

// ---- ball-path canvas ------------------------------------------------------------

function queueDraw() {
  if (LIVE.drawQueued) return;
  LIVE.drawQueued = true;
  requestAnimationFrame(() => { LIVE.drawQueued = false; draw(); });
}

function draw() {
  const cv = $("court");
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth || 760, h = Math.round(w * 0.47);
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
    cv.style.height = h + "px";
  }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  $("path-hint").textContent = LIVE.hint;
  const g = LIVE.geo;
  if (!g) {
    ctx.fillStyle = "#62666d";
    ctx.font = "13px 'Inter Variable', Inter, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("The level appears here when a run starts", w / 2, h / 2);
    return;
  }
  const c = g.course, pad = 30;
  const sx = (w - 16) / (c.right - c.left + 2 * pad), sy = (h - 16) / (c.bottom - c.top + 2 * pad);
  const s = Math.min(sx, sy);
  const ox = (w - (c.right - c.left + 2 * pad) * s) / 2, oy = (h - (c.bottom - c.top + 2 * pad) * s) / 2;
  const X = (x) => ox + (x - c.left + pad) * s, Y = (y) => oy + (y - c.top + pad) * s;

  ctx.fillStyle = "#0f1011";
  ctx.fillRect(X(c.left), Y(c.top), (c.right - c.left) * s, (c.bottom - c.top) * s);
  ctx.strokeStyle = "#383b3f";
  ctx.lineWidth = 1.5;
  ctx.lineCap = "round";
  ctx.beginPath();
  for (const [a, b] of g.walls) { ctx.moveTo(X(a[0]), Y(a[1])); ctx.lineTo(X(b[0]), Y(b[1])); }
  ctx.stroke();

  const r = Math.max(3, (g.ball_radius || 10) * s);
  ctx.strokeStyle = "#d0d6e0";
  ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.arc(X(g.hole[0]), Y(g.hole[1]), r * 1.3, 0, Math.PI * 2); ctx.stroke();

  const p = LIVE.path.filter(Boolean);
  if (p.length > 1) {
    ctx.strokeStyle = "rgba(208, 214, 224, 0.55)";
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(X(p[0][0]), Y(p[0][1]));
    for (const q of p.slice(1)) ctx.lineTo(X(q[0]), Y(q[1]));
    ctx.stroke();
  }
  for (const m of LIVE.marks) {
    ctx.strokeStyle = "#eb5757";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(X(m[0]), Y(m[1]), r * 2.2, 0, Math.PI * 2); ctx.stroke();
  }
  if (p.length) {
    const b = p[p.length - 1];
    ctx.fillStyle = "#ffffff";
    ctx.beginPath(); ctx.arc(X(b[0]), Y(b[1]), r, 0, Math.PI * 2); ctx.fill();
  }
}

window.addEventListener("resize", queueDraw);

// ---- start-up ---------------------------------------------------------------------

resetView();
const autoReplay = location.hash === "#replay";   // direct link: open the Live Run tab and replay the last run
if (autoReplay) showTab("live");
refreshStatus().then((s) => {
  if (s && s.run && s.run.running && (s.run.kind || "demo") === "demo") connect(s.run.name);
  else if (autoReplay && LIVE.recordings.length) replay(LIVE.recordings[0]);
});
setInterval(() => { if (location.hash === "#live" && LIVE.mode === "idle") refreshStatus(); }, 5000);
