"""Build the read-only online copy of the dashboard (deployed to GitHub Pages by the CD pipeline).

    python dashboard/export_static.py [--out site]

Calls the dashboard's own read-only routes (dashboard/app.py, dashboard/live.py) and saves each answer as a file,
so the online copy shows exactly what the local dashboard shows for the committed results: Overview, Results,
Coordinator, Bug Reports, and the committed recordings (Live Run, "Play last recording"). Starting a live run needs
the game and a GPU for the vision model, so the online copy says that instead of starting one.

The page's absolute paths (/api/..., /static/...) are made relative so it works under a sub-path
(https://<user>.github.io/<repo>/), and a small script maps each GET to its saved file. The dashboard's source files
are not changed.
"""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from fastapi.encoders import jsonable_encoder  # noqa: E402

import app as dash  # noqa: E402
import live  # noqa: E402

SHIM = """<script>
/* Online copy (built by dashboard/export_static.py): every GET of the API reads a saved file; nothing runs here. */
window.PF_STATIC = true;
(() => {
  const real = window.fetch.bind(window);
  const MSG = "This is the online copy of the dashboard (read-only). Live runs need the game and a GPU for the " +
              "vision model: run the dashboard locally (see README).";
  window.fetch = (url, opts = {}) => {
    let u = typeof url === "string" ? url : url.url;
    if (/^api\\//.test(u)) {
      if ((opts.method || "GET").toUpperCase() !== "GET")
        return Promise.resolve(new Response(JSON.stringify({ detail: MSG }), { status: 503, headers: { "Content-Type": "application/json" } }));
      const [path] = u.split("?");
      const last = path.split("/").pop();
      if (!last.includes(".")) u = path + ".json";
    }
    return real(u, opts);
  };
  addEventListener("DOMContentLoaded", () => {
    const n = document.createElement("div");
    n.textContent = "Online copy, read-only: results, Coordinator runs and bug reports from the repository. Live runs need the game and a GPU: run it locally.";
    n.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:6px 14px;font:12px/1.4 system-ui,sans-serif;" +
                      "background:#fafafa;color:#404040;border-top:1px solid #e5e5e5;text-align:center";
    document.body.appendChild(n);
  });
})();
</script>
"""


def save(out: Path, rel: str, data) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(jsonable_encoder(data), separators=(",", ":")), encoding="utf-8")


def relative_paths(text: str) -> str:
    return re.sub(r"""(["'`(])/(api|static)/""", r"\1\2/", text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("site"))
    out = ap.parse_args().out.resolve()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(dash.STATIC, out / "static")
    for f in (out / "static").rglob("*"):
        if f.suffix in (".js", ".css", ".html"):
            f.write_text(relative_paths(f.read_text(encoding="utf-8")), encoding="utf-8")
    html = relative_paths((dash.STATIC / "index.html").read_text(encoding="utf-8"))
    (out / "index.html").write_text(html.replace("</head>", SHIM + "</head>", 1), encoding="utf-8")
    (out / ".nojekyll").write_text("")  # serve folders and files as they are

    counts = {}
    save(out, "api/results.json", dash.results())
    save(out, "api/comparison.json", dash.comparison())
    runs = dash.runs_index()
    save(out, "api/runs.json", runs)
    n = 0
    for set_key, s in runs.items():
        for r in s["runs"]:
            save(out, f"api/run/{set_key}/{r['system']}/{r['condition']}/{r['seed']}.json",
                 dash.run_detail(set_key, r["system"], r["condition"], r["seed"]))
            n += 1
    counts["runs"] = n
    reps = dash.reports()
    save(out, "api/reports.json", reps)
    for r in reps["reports"]:
        for name in r["files"]:
            dst = out / "api" / "reports" / r["id"] / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dash.REPORTS / r["id"] / name, dst)
    counts["reports"] = len(reps["reports"])
    recs = live.recordings()
    save(out, "api/live/recordings.json", recs)
    for r in recs:
        save(out, f"api/live/recordings/{r['name']}", live.recording(r["name"]))
    counts["recordings"] = len(recs)
    note = "online copy"
    save(out, "api/live/status.json", {"ollama": {"ok": False, "error": note}, "model": {"name": live.model_name(), "loaded": False},
                                        "run": {"running": False}, "godot": {"ok": False, "path": None, "source": note}})
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 1e6
    print(f"static site in {out}: {counts['runs']} runs, {counts['reports']} reports, {counts['recordings']} recordings, {size:.1f} MB")


if __name__ == "__main__":
    main()
