# Results site

Results site builds a static page from the analysis outputs and the runs database, serves it locally, and shows the headline pass rate, per-model table, charts, failure patterns, and a searchable per-task browser.

## Sub-features

- `site-build` generates `site/index.html`, `site/data.json`, and `site/charts/*.png` from analysis outputs.
- `site-headline` shows the overall passed count, pass rate with Wilson interval, and cost totals on the served page.
- `site-task-browser` lists one section per task with a search box, a repository filter, and a result filter.
- `site-charts` serves the three chart images under `/charts/`.

## How to get to it (user POV)

- Build the site with `uv run python -m analysis.build_site` in a terminal.
- Serve the site with `python3 -m http.server 8000 --directory site` in a tracked background shell you own.
- Open `http://127.0.0.1:8000/` in a browser.
- Search tasks, filter by repository, and filter by result on the served page.

## Driving it with the shell CLI

Preconditions:

- Dependencies are synced. Run `uv sync` once from the repo root.
- Analysis outputs exist under `results/analysis/` or the build regenerates them from `results/runs.sqlite` and `tasks/`.
- The shell has set `VERIFY_RUN_ID` and created `/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/`.

- **Build site.** Run `uv run python -m analysis.build_site 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-build.log; echo exit=${PIPESTATUS[0]}`. Exit code is 0 and the log ends with a wrote line naming `site/index.html` and `site/data.json`.
- **Serve site.** Start `python3 -m http.server 8000 --directory site` in a tracked background shell you own and save its PID as `SERVER_PID`. Leave that shell running for the curl checks below. Do not use a shell you do not own.
- **Check headline.** Run `curl -s http://127.0.0.1:8000/ | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-index.html | grep 26.7 | grep 19.6`. On the recorded grid the served page contains the headline pass rate and the low end of its interval in one match each.
- **Check a task.** Run `curl -s http://127.0.0.1:8000/ | grep click__pr-3484`. The output contains the task section for that task from the recorded grid.
- **Check a chart.** Run `curl -s -I http://127.0.0.1:8000/charts/pass_rate_by_model.png | grep 200`. The header output contains a 200 status for the chart URL.
- **Stop server.** Run `kill $SERVER_PID` in the shell that owns the server. Only the PID saved at start stops.

## Gotchas

- Kill only the `SERVER_PID` saved when you started the server. Never kill a server you did not start and never use a broad process match.
- Port 8000 may already serve another process. If the start fails or curl answers from another server, stop and report. Do not kill the other process.
- The build reads existing outputs under `results/analysis/` when present and regenerates them only when the headline or charts are missing. A stale analysis directory shows stale numbers.
- The results database and run logs are gitignored. A fresh checkout must run analyze before the page can show recorded numbers.
- Filtering runs in page JavaScript only. A curl check proves served HTML and charts. It does not prove filter behavior in a browser.
