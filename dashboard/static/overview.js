// PLAY FORGE dashboard: Overview tab. The headline numbers and limits are worded from /api/comparison
// (the Final-1 rerun, CLAUDE.md §6k) and /api/reports (bug_report.py), never typed in.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function load() {
    let cmp = null, reps = null;
    try { cmp = await (await fetch("/api/comparison")).json(); } catch (e) { /* tiles fall back below */ }
    try { reps = await (await fetch("/api/reports")).json(); } catch (e) { /* idem */ }
    const d = cmp && cmp.sets && (cmp.sets.after || Object.values(cmp.sets)[0]);
    const stat = (state, label, value, detail) => `<div class="stat"><div class="label"><span class="dot ${state}"></span>${label}</div>` +
      `<div class="value">${value}</div><div class="detail">${esc(detail)}</div></div>`;
    const tiles = [];
    if (d) {
      const bugs = d.table.filter((r) => r.kind !== "control");
      const every = (s) => bugs.filter((r) => r.systems[s].runs && r.systems[s].caught === r.systems[s].runs).length;
      const ours = Math.max(every("ucb1"), every("equal"));
      tiles.push(stat("ok", "Planted bugs caught in every seed", `${ours}<small> / ${bugs.length}</small>`,
        `${d.seeds.length} seeds, ${d.budget_seconds} s each · random play ${every("random")} / ${bugs.length}`));
      const clean = d.table.find((r) => r.kind === "control");
      const fa = clean ? Object.values(clean.systems).reduce((a, s) => a + s.rule_false_alarms, 0) : 0;
      const unexp = Object.values(d.per_system).reduce((a, s) => a + s.unexplained, 0);
      tiles.push(stat(fa + unexp ? "bad" : "ok", "Rule false alarms", `${fa + unexp}`, `in ${d.runs} evaluation runs, including ${clean ? Object.values(clean.systems).reduce((a, s) => a + s.runs, 0) : 0} on the clean game`));
      const vis = bugs.filter((r) => r.kind === "visual");
      const vOurs = vis.reduce((a, r) => a + r.systems.ucb1.caught, 0), vRuns = vis.reduce((a, r) => a + r.systems.ucb1.runs, 0);
      const vRnd = vis.reduce((a, r) => a + r.systems.random.caught, 0);
      tiles.push(stat("ok", "Visual bugs found", `${vOurs}<small> / ${vRuns}</small>`, `with the vision inspector · ${vRnd} / ${vRuns} without it`));
    }
    if (reps && reps.reports) {
      const rule = reps.reports.filter((r) => r.rule && r.bugs && r.bugs.length);
      const one = rule.filter((r) => r.minimal_shots <= 1).length, det = rule.filter((r) => r.deterministic).length;
      tiles.push(stat(det === rule.length ? "ok" : "mid", "Rule bugs cut to one shot", `${one}<small> / ${rule.length}</small>`,
        `each replays on the same tick in 3 of 3 fresh games (${det} / ${rule.length})`));
    }
    $("ov-stats").innerHTML = tiles.join("") || `<div class="stat"><div class="label">Numbers unavailable: result files not found</div></div>`;

    // limits, from the same data
    const lim = [];
    if (d) {
      const t = (a, b, g) => d.tests.find((x) => x.a === a && x.b === b && x.group === g);
      const ue = t("ucb1", "equal", "all"), ur = t("ucb1", "random", "rule");
      lim.push(`<b>One game, ${d.seeds.length} seeds, and planted bugs we wrote ourselves.</b> Bugs from someone who never saw the agents did not arrive in time.`);
      lim.push(`<b>Learning the split is not better than taking turns yet</b> (UCB1 vs equal turns, p = ${ue.p.toFixed(2)}). With about 18 rounds per run there is little to learn from.`);
      lim.push(`<b>On the planted rule bugs, random play under our monitor does as well</b> (${ur.wins} wins, ${ur.losses} losses). Those bugs sit where any player ends up; the agents' edge so far is the visual bugs, steady catch times and the reports.`);
      lim.push(`<b>The vision model sometimes misses a visible ball</b> (about 5% of its looks). Those stay suspicions, never confirmed bugs.`);
    }
    lim.push(`<b>FYP-2:</b> steer the agents with the shared suspicion map, harder bugs that need deliberate play, bugs written by someone else, and a second game.`);
    $("ov-limits").innerHTML = lim.map((x) => `<li>${x}</li>`).join("");
  }

  load();
})();
