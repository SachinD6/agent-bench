# Results site

Results site builds a static page from the v2 analysis outputs and the v2 runs database, with the v1 grid as an appendix. It shows the headline pass rate, per-model table, charts, failure patterns, and a searchable per-task browser for the primary dataset.

## Sub-features

- `site-build` generates `site/index.html`, `site/data.json`, and `site/charts/*.png` from analysis outputs. Only primary charts are copied. The appendix is table and headline text only.
- `site-headline` shows the v2 overall passed count, pass rate with Wilson interval, and cost totals on the served page.
- `site-task-browser` lists one section per primary task with a search box, an area filter, and an outcome filter.
- `site-charts` serves the three primary chart images under `/charts/`.
- `site-appendix` shows the v1 headline line and by-model table near the end of the page.

## How to get to it (user POV)

- Build the site with the command in the next section in a terminal.
- Pick a free port, start `python3 -m http.server <PORT> --directory site` in a tracked background shell you own, and record its exact PID.
- Open `http://127.0.0.1:<PORT>/` in a browser.
- Search tasks, filter by area, and filter by outcome on the served page.
- Never tell a user to start a server on a port your own check server still holds. Stop your check server first, or give the user a different free port.

## Driving it with the shell CLI

Preconditions:

- Dependencies are synced. Run `uv sync` once from the repo root.
- Analysis outputs exist under `results/analysis-v2/` for the primary dataset and under `results/analysis/` for the appendix, or the build regenerates each missing set from its matching database and tasks dir.
- The shell has set `VERIFY_RUN_ID` and created `/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/`.
- The shell has set `PORT` to a free port. Choose the port in the shell that runs the check. Do not assume port 8000 is free.

- **Build site.** Run `uv run python -m analysis.build_site --db results/runs-v2.sqlite --analysis-dir results/analysis-v2 --appendix-db results/runs.sqlite --appendix-analysis-dir results/analysis 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-build.log; echo exit=${PIPESTATUS[0]}`. Exit code is 0 and the log ends with a wrote line naming `site/index.html` and `site/data.json`.
- **Pick a port and serve site.** Confirm `$PORT` is free, then start `python3 -m http.server $PORT --directory site` in a tracked background shell you own. Record the exact server PID as `SERVER_PID` in that same shell and echo it to the log. Leave that shell running for the curl checks below. Do not use a shell you do not own.
- **Check headline.** Run `curl -s http://127.0.0.1:$PORT/ | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-index.html | grep "27 of 93 runs passed"`. The served page contains the v2 headline count. Run `grep glm-5.3-flash /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-index.html` to confirm the primary model table.
- **Check a task.** Run `curl -s http://127.0.0.1:$PORT/ | grep celery__pr-11146`. The output contains the task section for that v2 task.
- **Check the appendix.** Run `curl -s http://127.0.0.1:$PORT/ | grep qwen3.7-plus`. The output contains a v1 model name from the appendix table.
- **Check a chart.** Run `curl -s -I http://127.0.0.1:$PORT/charts/pass_rate_by_model.png | grep 200`. The header output contains a 200 status for the chart URL.
- **Check data.json.** Run `curl -s http://127.0.0.1:$PORT/data.json | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-data.json | grep '"primary"'`. Then run `grep '"appendix"' /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-data.json` and `grep glm-5.3-flash /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/site-data.json`. The saved file parses as JSON with primary and appendix keys.
- **Stop server.** Run `kill $SERVER_PID` in the shell that owns the server. Only the PID recorded at start stops. Then confirm the port answers no more with `curl -s --max-time 2 http://127.0.0.1:$PORT/ >/dev/null && echo still-up || echo port-free`.

## Gotchas

- Kill only the `SERVER_PID` recorded when you started the server. Never kill a server you did not start and never use a broad process match.
- Never tell a user to start a server on a port your own check server still holds. Stop your check server first, or give the user a different free port.
- If the chosen port already serves another process, pick another free port and record its PID. Do not kill the other process.
- The build reads existing outputs under `results/analysis-v2/` and `results/analysis/` when present and regenerates each set only when its headline or charts are missing. A stale analysis directory shows stale numbers.
- The results databases and run logs are gitignored. A fresh checkout must run analyze for each dataset before the page can show recorded numbers.
- Filtering runs in page JavaScript only. A curl check proves served HTML and charts. It does not prove filter behavior in a browser.
