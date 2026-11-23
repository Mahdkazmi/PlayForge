"""PLAY FORGE dashboard: a local web view of the evaluation results and a live demo runner.

    python dashboard/app.py          # then open http://127.0.0.1:8000  (or /#replay)

Results tab: read-only, computed from the results files (below). Live Run tab: see live.py
(runs harness/demo_mid1.py --events as a subprocess and streams its events; replays saved runs).
Bug Reports tab: read-only, the folders harness/bug_report.py writes in harness/results/bug_reports/
(_superseded/ left out); /#reports/<folder> opens one report.

FastAPI serves one static page (dashboard/static/index.html, Chart.js bundled locally so
it works offline) and a small JSON API. Everything shown comes from files the harness
already wrote; the dashboard never runs the agents and never writes to the repo:

- harness/results/independent_baseline_temp0.7.json   the temperature-0.7 baseline (18 runs)
- the random agent's results, at the path the baseline config names (random_baseline)
- harness/out/wall_gap_check.log                       the wall_gap check, if it is present
  (out/ is git-ignored, so on another machine this part falls back to the commit note)

Shot counting: the design runs the agents in parallel on separate game instances with
equal budgets (the baseline executed them one after another, which does not change any
agent's own shots: separate processes, separate monitors, nothing shared). "Own shot" is
the shot within the catching agent's budget, as in the results file. "Parallel-equivalent
total" is own shot x number of agents (2 x own shot here; shot 0 stays 0): when the
catching agent is on its shot k, the whole system has fired about 2k shots, which is the
number to put next to the random agent's single 50-shot runs. When both agents catch a
bug, the one with the lower own shot is the first catch.
"""

import json
import re
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from statistics import mean

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live  # noqa: E402  Live Run tab: start/stream/stop the demo, recordings

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / "harness"
STATIC = Path(__file__).resolve().parent / "static"
RESULTS = HARNESS / "results" / "independent_baseline_temp0.7.json"
WALL_GAP_LOG = HARNESS / "out" / "wall_gap_check.log"
WALL_GAP_COMMIT = "f53c017"

@asynccontextmanager
async def lifespan(_app):
    yield
    live.shutdown()  # never leave a demo or game windows running after the dashboard stops


app = FastAPI(title="PLAY FORGE dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(live.router)


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(404, f"missing file: {path.relative_to(ROOT)}")
    except ValueError as e:
        raise HTTPException(500, f"cannot read {path.relative_to(ROOT)}: {e}")


def spread(values: list[float]) -> dict:
    return {"avg": round(mean(values), 1), "min": round(min(values), 1), "max": round(max(values), 1)} if values else None


def wall_gap_check() -> dict:
    """Numbers from the wall_gap check log, if it is on this machine."""
    out = {"commit": WALL_GAP_COMMIT, "log_found": WALL_GAP_LOG.exists()}
    if not WALL_GAP_LOG.exists():
        return out
    text = WALL_GAP_LOG.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"WITH wall_gap: angle ([\d.\-]+) deg, power ([\d.]+)", text)
    if m:
        out["bank_shot"] = {"angle": float(m[1]), "power": float(m[2])}
    out["fired_with_bug"] = bool(re.search(r"VIOLATION out_of_bounds", text))
    m = re.search(r"CLEAN game, same shot: (\d+) violation", text)
    if m:
        out["clean_violations"] = int(m[1])
    m = re.search(r"scan at full power: (\d+)/(\d+) angles went through", text)
    if m:
        out["scan_hits"], out["scan_angles"] = int(m[1]), int(m[2])
    m = re.search(r"estimated chance a random first shot from the start goes through: ([\d.]+)% \(about 1 in (\d+)\)", text)
    if m:
        out["random_chance_pct"], out["one_in"] = float(m[1]), int(m[2])
    m = re.search(r"random single shots from the level-1 start: (\d+)/(\d+) went through", text)
    if m:
        out["random_test"] = {"through": int(m[1]), "shots": int(m[2])}
    m = re.search(r"start \(seed (\d+)\)", text)
    if m:
        out["seed"] = int(m[1])
    return out


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# --- Bug Reports tab: the folders written by harness/bug_report.py (read-only) ---

REPORTS = HARNESS / "results" / "bug_reports"
REPORT_FILES = {"evidence.png", "minimal_trace.json", "full_trace.json", "report.md", "report.json"}


def report_dirs() -> list[Path]:
    """Current reports, newest first; superseded iterations (_superseded/) are left out."""
    if not REPORTS.exists():
        return []
    dirs = [d for d in REPORTS.iterdir() if d.is_dir() and not d.name.startswith("_") and (d / "report.json").exists()]
    return sorted(dirs, key=lambda d: d.name, reverse=True)


@app.get("/api/reports")
def reports():
    out = []
    for d in report_dirs():
        r = load_json(d / "report.json")
        r["id"] = d.name
        r["files"] = sorted(f.name for f in d.iterdir() if f.name in REPORT_FILES)
        r["path"] = str(d.relative_to(ROOT)).replace("\\", "/")
        out.append(r)
    return {"reports": out, "source": str(REPORTS.relative_to(ROOT)).replace("\\", "/")}


@app.get("/api/reports/{rid}/{name}")
def report_file(rid: str, name: str):
    d = next((d for d in report_dirs() if d.name == rid), None)  # only known report folders and files
    if d is None or name not in REPORT_FILES or not (d / name).exists():
        raise HTTPException(404, "no such report file")
    return FileResponse(d / name)


@app.get("/api/results")
def results():
    data = load_json(RESULTS)
    cfg = data["config"]
    runs = data["runs"]
    seeds, conditions = cfg["seeds"], cfg["conditions"]
    order = cfg.get("order") or [a["name"] for a in cfg["agents"]]
    budget = {a["name"]: a["shots"] for a in cfg["agents"]}
    factor = len(order)  # agents in parallel, equal budgets: a catch on an agent's shot k costs ~factor * k system shots

    rnd = load_json(ROOT / cfg["random_baseline"]) if cfg.get("random_baseline") else []
    rnd_by = {(r["bug"], r["seed"]): r for r in rnd}

    def run_of(c, s):
        return next((r for r in runs if r["condition"] == c and r["seed"] == s), None)

    table = []
    for c in conditions:
        rows, own, total, rnd_hits = [], [], [], []
        for s in seeds:
            r = run_of(c, s)
            rr = rnd_by.get((c, s))
            row = {"seed": s, "present": r is not None}
            if r:
                catches = [{"agent": a, "own_shot": k, "parallel_shot": factor * k}
                           for a, k in r["first_catch_shot"].items()]
                catches.sort(key=lambda x: (x["own_shot"], order.index(x["agent"])))  # first catch = fewest own shots
                row.update(caught=r["caught"], catches=catches, error=r["error"],
                           false_alarms=len(r.get("false_alarms") or []) if c == "clean" else None,
                           other_violations=len(r["unexplained"]), known_anomalies=len(r["known_anomalies"]))
                if catches:
                    own.append(catches[0]["own_shot"])
                    total.append(catches[0]["parallel_shot"])
            if rr is None:
                row["random"] = None
            elif c == "clean":
                row["random"] = {"false_alarms": sum(v["class"] == "unexplained" for v in rr["violations"])}
            else:
                hit = rr.get("first_caught")
                row["random"] = {"caught": hit is not None, "shot": hit["shots_into_run"] if hit else None}
                if hit:
                    rnd_hits.append(hit["shots_into_run"])
            rows.append(row)
        present = [x for x in rows if x["present"]]
        table.append({
            "condition": c, "expected_rule": next((r["expected_rule"] for r in runs if r["condition"] == c), None),
            "rows": rows,
            "caught": sum(1 for x in present if x.get("caught")), "runs": len(present),
            "random_caught": sum(1 for x in rows if x["random"] and x["random"].get("caught")),
            "random_runs": sum(1 for x in rows if x["random"] is not None),
            "avg_own_shot": round(mean(own), 1) if own else None,
            "avg_parallel_shot": round(mean(total), 1) if total else None,
            "avg_random_shot": round(mean(rnd_hits), 1) if rnd_hits else None,
        })

    agent_names = order
    coverage = {name: {"cells": spread([a["cell_coverage_overall"] for r in runs for a in r["agents"] if a["agent"] == name]),
                       "walls": spread([a["wall_coverage_overall"] for r in runs for a in r["agents"] if a["agent"] == name])}
                for name in agent_names}
    coverage["combined"] = {"cells": spread([r["combined_cell_coverage_overall"] for r in runs]),
                            "walls": spread([r["combined_wall_coverage_overall"] for r in runs])}

    clean = [r for r in runs if r["condition"] == "clean"]
    model_agents = [a for r in runs for a in r["agents"] if a.get("temperature") is not None]
    api = [a["api_avg_seconds"] for a in model_agents if a.get("api_avg_seconds")]
    return {
        "meta": {
            "project": "PLAY FORGE",
            "model": data.get("model"), "server_version": data.get("server_version"),
            "temperature": data.get("model_temperature"),
            "seeds": seeds, "conditions": conditions,
            "complete_runs": data.get("complete_runs", len(runs)), "planned_runs": data.get("planned_runs"),
            "agents": [{"name": n, "shots": budget[n],
                        "picker": next(a.get("picker") for a in cfg["agents"] if a["name"] == n)} for n in order],
            "total_shots": cfg.get("total_shots"),
            "parallel_factor": factor,
            "random_shots": max((r["shots"] for r in rnd), default=None),
            "source": str(RESULTS.relative_to(ROOT)).replace("\\", "/"),
            "updated": datetime.fromtimestamp(RESULTS.stat().st_mtime).isoformat(timespec="minutes"),
        },
        "table": table,
        "coverage": coverage,
        "false_alarms": {"clean_runs": len(clean), "count": sum(len(r.get("false_alarms") or []) for r in clean)},
        "other_violations": sum(len(r["unexplained"]) for r in runs if r["condition"] != "clean"),
        "known_anomalies": sum(len(r["known_anomalies"]) for r in runs),
        "model_replies": {"questions": sum(a.get("model_questions", 0) for a in model_agents),
                          "invalid": sum(a.get("invalid_replies", 0) for a in model_agents),
                          "failed": sum(a.get("failed_questions", 0) for a in model_agents),
                          "avg_call_seconds": round(mean(api), 1) if api else None},
        "wall_gap": {"caught": next((t["caught"] for t in table if t["condition"] == "wall_gap"), None),
                     "runs": next((t["runs"] for t in table if t["condition"] == "wall_gap"), None),
                     "random_caught": next((t["random_caught"] for t in table if t["condition"] == "wall_gap"), None),
                     "check": wall_gap_check()},
    }


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
