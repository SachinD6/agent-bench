# agent-bench

32 of 120 runs passed (26.7 percent, 95 percent Wilson CI 19.6 to 35.2 percent) at $5.8978 list cost, with $3.4454 allowance consumed and $0 billed.

| Model | Passed | Pass rate | 95 percent Wilson CI | List cost |
| --- | --- | --- | --- | --- |
| qwen3.7-plus | 12/30 | 40.0 percent | 24.6 to 57.7 percent | $0.8842 |
| deepseek-v4.1-flash | 10/30 | 33.3 percent | 19.2 to 51.2 percent | $0.2778 |
| glm-5.3 | 8/30 | 26.7 percent | 14.2 to 44.4 percent | $3.3447 |
| minimax-m3 | 2/30 | 6.7 percent | 1.8 to 21.3 percent | $1.3912 |

## Reproduce

The recorded grid used seed 0 only, concurrency 3, at most 18 steps per
run, and a $20 list cost budget cap. Models ran on OpenCode Go through
LiteLLM. Run these steps from the repo root in order.

1. Sync the locked dependencies.

```sh
uv sync
```

2. Source `.env`. Copy `.env.example` to `.env` first and fill in your
   key if `.env` is absent. The CLIs load the project `.env` file
   themselves and let its values win over keys inherited from the shell.
   Source it here so direct probes use the same key.

```sh
set -a; source .env; set +a
```

3. Mine the task set. This clones each repo into `.cache/<slug>`, builds
   one Docker image per accepted task, and validates each candidate
   against its real fix and the unfixed code.

```sh
uv run python -m harness.mine \
  --repo pallets/click --repo pallets/flask --repo pallets/werkzeug \
  --quota pallets/click=12 --quota pallets/flask=11 \
  --quota pallets/werkzeug=10 --max-prs 250 --command-timeout 180
```

4. Run the full grid over the mined tasks.

```sh
uv run python -m harness.run \
  --models glm-5.3,minimax-m3,qwen3.7-plus,deepseek-v4.1-flash \
  --seeds 0 --concurrency 3 --max-steps 18 --budget-usd 20
```

5. Regenerate the analysis tables, charts, and headline from the runs
   database.

```sh
uv run python -m analysis.analyze
```

6. Build the static results site from the analysis outputs and the runs
   database.

```sh
uv run python -m analysis.build_site
```

7. Serve the site and open it in a browser.

```sh
python3 -m http.server 8000 --directory site
```

## Limitations

- **Single seed.** The grid used seed 0 only. `call_model` takes no seed
  parameter, so a repeat with a different seed would send the same
  prompts with only a different session id. Repeats are not independent
  samples.
- **Step cap.** Runs stopped at 18 steps. In the recorded grid, 109 of
  120 completed runs stopped at `max_steps` and 76 ended with reason
  `no_patch`. Of those 76, 74 stopped at `max_steps`. That overlap is
  measured only. This README does not claim a cause for it.
- **Unreviewed failure labels.** `failure_labels.csv` has 88 rows and
  every `manual_label` cell is empty. The `suggested_label` values are
  unreviewed hints for hand labelling, not findings.
- **Task mix and selection.** Click contributes 19 tasks, Werkzeug 10,
  and Flask 1. Mining accepted small pull requests whose fail-to-pass
  and pass-to-pass groups validated cleanly, so the set favours small
  pull requests over larger changes.
- **Contamination split is partial.** All 30 tasks merged in 2026, from
  2026-05-21 to 2026-11-12. Measured cutoffs exist only for
  `deepseek-v4.1-flash` (2025-05) and `minimax-m3` (2025-01), and both
  models fall entirely after their cutoffs. No cutoff was measured for
  `glm-5.3` or `qwen3.7-plus`, so those rows stay `unknown_cutoff`.
- **Ranking is uncertain.** Each model has 30 runs. The Wilson intervals
  overlap for the leading models, so the order in the table above is not
  a settled ranking.
- **Cost accounting on Go.** The $20 cap counts list cost. The recorded
  grid spent $5.8978 in list cost, consumed $3.4454 of allowance, and
  billed $0. List cost, billed cost, and allowance consumed stay in
  separate columns.
- **Docker and network.** Image builds need network access for package
  installs. Graded containers run offline with network set to none.
- **Reruns are the source of truth.** The results database and run logs
  under `results/` are gitignored. A fresh checkout has no recorded
  numbers until you rerun the grid and the analysis. The generated
  files under `site/` are tracked snapshots of one recorded grid.
- **Plain generated HTML.** The site is one generated page with inline
  CSS and JavaScript. It uses no framework and loads no external assets.
  Task filtering runs in the browser only.

## Run tests and lint

Install uv, then sync the locked dependencies.

```sh
uv sync
uv run ruff check .
uv run pytest -q
```

The tests use a fake `litellm.acompletion`. They make no live API calls.

## Environment variables

Copy `.env.example` to `.env` and fill in your key. Never commit `.env`.

- `OPENCODE_API_KEY` holds the OpenCode Go API key.
- `OPENCODE_GO_BASE_URL` overrides the Go endpoint. The default is
  `https://opencode.ai/inference/go/openai/v1`.
- `AGENT_BENCH_BUDGET_USD` sets the default budget in USD. The default is
  `10.0`. An invalid value raises an error that names the variable.

## OpenCode Go note

`call_model` takes a bare Go catalog ID such as `deepseek-v4.1-flash`. It
prefixes the ID with `openai/` for LiteLLM and sends the Go base URL, the API
key, a session header, and a user agent header. Spend tracks list cost when
Go returns it. Billed cost and allowance consumed stay separate on the
response and on the tracker.

## Phase 2 sandbox grading

Phase 2 grades one task, `click__pr-3884` from `pallets/click`. The Docker
image is built from an exported snapshot of the base commit, so no fix
objects from the host clone leak into the image. The image installs git,
commits the snapshot at `/app`, sets `PYTHONPATH=/app/src`, and pins
`pytest==9.2.0`.

Clone the Click repo if it is absent, export the base snapshot, and build
the image.

```sh
test -d .cache/click || git clone https://github.com/pallets/click.git .cache/click
rm -rf .cache/click-base
mkdir -p .cache/click-base
git -C .cache/click archive bb695aaecdef95832d167fc1d508921745aa824e | tar -x -C .cache/click-base
docker build -f images/click/Dockerfile -t agent-bench-click:bb695aa .cache/click-base
```

Grade the real fix. This should print a JSON result with
`"passed": true` and `"reason_code": "passed"`, and exit 0.

```sh
uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --real-fix
```

Grade the unfixed repo. This should print `"reason_code":
"wrong_behaviour"`, and exit 1.

```sh
uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --unfixed
```

Each grading run above repeated twice with the same outcome set the task
`validated` flag to true.

## Phase 3 agent runs

Phase 3 adds `harness/agent.py`. The agent loop sends one system prompt,
the issue text, and a step budget note to the model. It exposes the same
four tools to every model: `read_file`, `edit_file`, `run_command`, and
`submit`. Each step allows one tool call. Tool results go back to the
model, step records append to a JSONL log, and the loop extracts a patch
with git after it stops. The `--run-budget-usd` flag defaults to 1.0 and
caps spend on top of the budget from the environment.

Run one Click task with a Go model.

```sh
set -a; source .env; set +a
uv run python -m harness.agent tasks/click__pr-3884.json --model deepseek-v4.1-flash --image agent-bench-click:bb695aa --repo-dir .cache/click
```

The run writes three files under `results/`. The `.jsonl` file holds one
step record per step. The `.patch` file holds the extracted diff. The
`-result.json` file holds the agent result and the grade. The command
prints a summary JSON without the long grade outputs. It exits 0 only
when the agent submits.

Live run on 2026-12-12 with `deepseek-v4.1-flash` used 25 steps and
stopped at `max_steps` without submitting. Its patch still passed
grading with `reason_code` `passed`. It used 217530 prompt tokens and
9770 completion tokens, for list cost 0.00876222 USD, billed cost 0.0
USD, and allowance 0.00525732 USD with the default 1.0 USD run budget
cap.

## Phase 4 task mining

Phase 4 adds `harness/mine.py`. It lists merged PRs with `gh`, clones each
repo into `.cache/<slug>`, derives fail-to-pass tests from AST changes
between the merge commit first parent and the merge commit, and picks
nearest unchanged tests as pass-to-pass. Each candidate gets a Docker image
built from its exact base snapshot at tag
`agent-bench-<slug>:<base first seven characters>`. A candidate is accepted
only when the unfixed code fails the fail-to-pass group and passes the
pass-to-pass group in three identical runs and the real fix passes. Accepted
tasks land in `tasks/<slug>__pr-<number>.json` with `validated` set to true.
The mining report lands in `results/mining-report.json`.

```sh
uv run python -m harness.mine \
  --repo pallets/click --repo pallets/flask --repo pallets/werkzeug \
  --quota pallets/click=12 --quota pallets/flask=11 \
  --quota pallets/werkzeug=10 --max-prs 250 --command-timeout 180
```

`images/flask/Dockerfile` pins blinker 1.9.0, click 8.1.8, itsdangerous
2.2.0, jinja2 3.1.6, markupsafe 3.0.3, werkzeug 3.1.3, and pytest 9.2.0.
`images/werkzeug/Dockerfile` pins markupsafe 3.0.3, ephemeral_port_reserve
1.1.4 (its test conftest imports it), and pytest 9.2.0. Both install runtime
dependencies before copying the snapshot and finish with an editable
install, so agent edits under `src/` take effect without a reinstall.

The Phase 4 run validated 30 tasks in total. Click has 19 tasks including
the Phase 2 task, Werkzeug has 10, and Flask has 1. The Flask quota of 11
proved unreachable in 600 scanned PRs, since most Flask PRs change no test
files and older bases fail pass-to-pass validation against the pinned
modern dependencies. Click ran past its quota of 12 to reach the 30 task
total.

## Phase 5 run grid

Phase 5 adds `harness/run.py`. It runs tasks times models times seeds
under one global budget cap and records every attempt in SQLite at
`results/runs.sqlite` by default. Step logs and patches land in
`results/runs/` by default. Tasks run one at a time per task across
models and seeds, and task order cycles through repos, so a budget stop
spreads across repos instead of draining one repo first. Every model
sees the same task prefix in the same order.

```sh
set -a; source .env; set +a
uv run python -m harness.run \
  --models glm-5.3,minimax-m3,qwen3.7-plus,deepseek-v4.1-flash \
  --seeds 0 --concurrency 3 --max-steps 18 --budget-usd 20
```

That command is the planned full grid. It was not run for Phase 5. The
budget is a list cost cap. Go billed cost stays 0 within allowance
limits, and billed and allowance spend are tracked in separate columns
instead of counting toward the cap.

The grid is resumable. A rerun with the same settings skips rows
already marked `completed` for that config hash and retries the rest.
Rows left in `running` by a dead process become `error` rows with
`interrupted` on startup and then retry. Changing max steps, timeouts,
or tool definitions changes the config hash and starts a fresh set of
rows beside the old ones. Once the seeded plus new spend reaches the
cap, later specs are written as `skipped_budget` rows without running
the agent. A rerun with a larger budget retries those rows.

Seed handling has a limit worth stating plainly. The seed is recorded
and forms part of each run id, but `call_model` takes no seed
parameter, so different seeds would send the same prompts with only a
different session id. The planned full grid therefore uses seed `0`
only. Treat different seeds as repeats, not as independent samples.

A bounded Phase 5 smoke run used `deepseek-v4.1-flash`, one task, three
steps, and a 180 second timeout into temporary paths. It completed with
`stop_reason` `max_steps` and grade `reason_code` `no_patch`, since
three steps produced no patch. The temporary database held exactly one
row after the run.

## Phase 6 analysis

Phase 6 adds `analysis/analyze.py`. It reads `results/runs.sqlite` and
`tasks/*.json`, joins task repo and merged date onto each run, and
regenerates every table, chart, and headline from the one command below.
Rates use completed runs only.

```sh
uv run python -m analysis.analyze
```

Outputs land in `results/analysis/`: `summary_by_model.csv`,
`summary_by_task.csv`, `reason_breakdown.csv`, `contamination.csv`,
`headline.json`, `failure_labels.csv`, `pass_rate_by_model.png`,
`cost_per_solved.png`, and `steps_by_model.png`. The pass rate chart
carries 95 percent Wilson error bars. The contamination split uses the
measured cutoffs for `deepseek-v4.1-flash` (2025-05) and `minimax-m3`
(2025-01) and reports `glm-5.3` and `qwen3.7-plus` as `unknown_cutoff`,
since no cutoff was measured for them. All 30 tasks merged in 2026-05 or
later, so both known-cutoff models fall entirely in `after_cutoff`.

On the completed grid of 120 runs over 30 tasks and 4 models, 32 runs
passed for an overall pass rate of 26.7 percent with a 95 percent Wilson
interval from 19.6 to 35.2 percent. Per model, `qwen3.7-plus` passed
12/30, `deepseek-v4.1-flash` 10/30, `glm-5.3` 8/30, and `minimax-m3`
2/30. Total list cost was about $5.898 with about $3.445 of allowance
consumed and $0 billed.

Most failures ended with no patch: 76 of 120 runs have reason
`no_patch`, and 74 of those stopped at `max_steps`, which accounts for
109 of all stop reasons. This section reports that measured overlap only
and does not claim a cause for it. `failure_labels.csv` carries a
`suggested_label` from simple deterministic rules next to an empty
`manual_label` column. The suggestions are unreviewed hints for hand
labelling, not findings, until a person fills in `manual_label`.

## Limitations at Phase 3

Phase 3 covers the model wrapper, task loading, sandbox grading, and
the agent loop for one Click task. Phase 4 mined tasks are validated
against their real fixes, and the Phase 5 grid later graded all of
them with agent patches. The loop allows one tool call per
step and defaults to 25 steps. The live run above fixed the task but
used all 25 steps without submitting. Usage parsing tolerates missing
fields, so a provider response without list cost, billed cost, or
allowance fields records zero cost instead of failing. Parallel
in-flight calls can overshoot the cap slightly because the check runs
before a call and the record runs after it.
