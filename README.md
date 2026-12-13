# agent-bench

27 of 93 runs passed (29.0 percent, 95 percent Wilson CI 20.8 to 38.9 percent) at $0.4242 list cost, with $0.3248 allowance consumed and $0 billed. The headline grid ran 31 tasks and 3 models at seed 0. The previous grid appears in the site appendix.

| Model | Passed | Pass rate | 95 percent Wilson CI | List cost |
| --- | --- | --- | --- | --- |
| glm-5.3-flash | 13/31 | 41.9 percent | 26.4 to 59.2 percent | $0.1757 |
| deepseek-v4.1-flash | 9/31 | 29.0 percent | 16.1 to 46.6 percent | $0.2486 |
| muse-ember-1.1-free | 5/31 | 16.1 percent | 7.1 to 32.6 percent | $0.0000 |

## Results visuals

The charts and site preview below cover the completed v2 grid only. Phase 9 runs appear in the next section and stay out of these charts.

![Bar chart of pass rate by model with 95 percent Wilson intervals](site/charts/pass_rate_by_model.png)

Pass rates were 41.9 percent for glm-5.3-flash (95 percent Wilson CI 26.4 to 59.2 percent), 29.0 percent for deepseek-v4.1-flash (16.1 to 46.6 percent), and 16.1 percent for muse-ember-1.1-free (7.1 to 32.6 percent).

![Bar chart of list cost per solved task by model](site/charts/cost_per_solved.png)

Cost per solved task was $0.0135 for glm-5.3-flash, $0.0276 for deepseek-v4.1-flash, and $0 for the free muse-ember-1.1-free model.

![Chart of steps used per model in completed runs](site/charts/steps_by_model.png)

Median steps were 18 for all three models, and mean steps ranged from 15.4 for glm-5.3-flash to 17.2 for muse-ember-1.1-free.

![Preview of the generated results site showing the v2 summary and model results table](docs/images/site-preview.png)

Preview of the generated results site, captured from the top of the page at 1280 by 900.

![Flow diagram from mined pull requests through validation, task files, sandbox runs, grading, records, analysis, and the static site](docs/images/workflow.png)

Grading requires the fail-to-pass tests to pass while the pass-to-pass tests stay passing.

## Phase 9 in progress

Phase 9 adds glm-5.4, minimax-m4, and gemini-4-argon on the same 31 tasks. Genuine attempts count rows where `stop_reason` is not `error`. Passes count genuine attempts only.

| Model | Genuine attempts | Passes | Blocked error rows | Status |
| --- | --- | --- | --- | --- |
| glm-5.4 | 10 | 1 | 21 | in progress |
| minimax-m4 | 9 | 0 | 22 | in progress |
| gemini-4-argon | 9 | 2 | 22 | in progress |

The Go rolling and weekly allowance limits were exhausted, and the monthly limit was also largely used at the last measurement. Blocked rows retry at scheduled allowance resets, so these counts will change as runs finish. These rows are partial and stay out of the headline table above until each model finishes all 31 tasks.

### Labelling failed runs by hand

Run the interactive labelling CLI from the repo root.

```sh
uv run python -m analysis.label
```

The defaults read `results/runs-v2.sqlite`, load task text from `tasks/`, read patches and step logs from `results/runs-v2/`, and write labels to `results/analysis-v2/failure_labels.csv`. A v1 DB name such as `results/runs.sqlite` defaults to `results/analysis/failure_labels.csv` instead. Pass `--db`, `--tasks-dir`, `--runs-dir`, or `--labels-csv` to change any of these paths.

Each failed run shows its task issue text, patch, and last steps, with the suggested label marked as a hint only. The prompt choices in order are `wrong_file`, `right_file_wrong_fix`, `broke_other_tests`, `looped`, `gave_up`, `edited_tests`, `ran_out_of_steps`, and `other`. Enter a number, `s` to skip, or `q` to quit. Pressing Enter with no input also skips the run.

Every accepted label is written to the CSV before the next prompt, so quitting or closing the terminal loses no recorded label. Running the command again resumes at the first run with an empty `manual_label`. Existing `manual_label` values are never overwritten, and labelled rows are skipped during the walk. Rows already in the CSV stay in the file even when their run is no longer a candidate.

Useful flags include:

```sh
uv run python -m analysis.label --summary
uv run python -m analysis.label --limit 5
uv run python -m analysis.label --include-errors --last-n 12
```

`--summary` prints manual label counts by model and exits without prompting. `--limit` caps how many pending runs one session visits. `--include-errors` adds completed failed runs whose `stop_reason` is `error`, which the default run excludes. `--last-n` sets how many recent steps each run display shows.

## Phase 10 step-cap sensitivity

The v1 and v2 headline passes grade the working-tree patch even when the agent never submits. Dual recording for v3 experiments stores both the as-submitted grade and the at-cap grade beside the step cap. Legacy mode stays the default so the recorded grids remain comparable.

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

3. Mine the v2 task set. This clones each repo into `.cache/<slug>`,
   builds one Docker image per accepted task, and validates each
   candidate against its real fix and the unfixed code. The report
   lands in `results/mining-report-v2.json`. Accepted tasks land in
   `tasks/` beside the v1 tasks.

```sh
uv run python -m harness.mine \
  --repo fastapi/fastapi --repo openai/openai-agents-python \
  --repo PrefectHQ/prefect --repo Textualize/rich --repo celery/celery \
  --quota fastapi/fastapi=6 --quota openai/openai-agents-python=10 \
  --quota PrefectHQ/prefect=6 --quota Textualize/rich=6 \
  --quota celery/celery=6 \
  --max-prs 250 --command-timeout 180 \
  --report results/mining-report-v2.json
```

4. Stage the 31 v2 tasks into a temp tasks dir by repo name prefix.
   `harness.run --limit-tasks` takes a count only and cannot select by
   repo, so the grid needs this staging step.

```sh
mkdir -p /tmp/opencode/agent-bench-v2-tasks
cp tasks/fastapi__*.json tasks/openai-agents-python__*.json \
  tasks/prefect__*.json tasks/rich__*.json tasks/celery__*.json \
  /tmp/opencode/agent-bench-v2-tasks/
```

5. Run the v2 grid over the staged tasks.

```sh
uv run python -m harness.run \
  --tasks-dir /tmp/opencode/agent-bench-v2-tasks \
  --db results/runs-v2.sqlite --runs-dir results/runs-v2 \
  --models glm-5.3-flash,deepseek-v4.1-flash,muse-ember-1.1-free \
  --seeds 0 --concurrency 3 --max-steps 18 --budget-usd 20
```

6. Regenerate the v2 analysis tables, charts, and headline. The v1
   analysis stays at its default paths with a plain
   `uv run python -m analysis.analyze` run into `results/analysis/`
   from `results/runs.sqlite` and `results/runs/`.

```sh
uv run python -m analysis.analyze \
  --db results/runs-v2.sqlite --tasks-dir tasks \
  --runs-dir results/runs-v2 --out results/analysis-v2
```

7. Build the static results site. The v2 grid is the primary dataset
   and the v1 grid is the appendix.

```sh
uv run python -m analysis.build_site \
  --db results/runs-v2.sqlite --analysis-dir results/analysis-v2 \
  --appendix-db results/runs.sqlite \
  --appendix-analysis-dir results/analysis
```

8. Serve the site and open it in a browser.

```sh
python3 -m http.server 8000 --directory site
```

## Limitations

- **Single seed.** The grid used seed 0 only. `call_model` takes no seed
  parameter, so a repeat with a different seed would send the same
  prompts with only a different session id. Repeats are not independent
  samples.
- **Step cap.** Runs stopped at 18 steps. In the v2 grid, 74 of 93
  completed runs stopped at `max_steps` and 57 ended with reason
  `no_patch`. All 57 `no_patch` runs stopped at `max_steps`. That
  overlap is measured only. This README does not claim a cause for it.
  The v1 grid showed the same shape at its own counts. In v1, 109 of
  120 completed runs stopped at `max_steps` and 76 ended with reason
  `no_patch`, of which 74 stopped at `max_steps`.
- **Unreviewed failure labels.** The v2 `failure_labels.csv` in
  `results/analysis-v2/` has 66 rows and every `manual_label` cell is
  empty. The v1 file in `results/analysis/` has 88 rows, also with
  every `manual_label` cell empty. The `suggested_label` values are
  unreviewed hints for hand labelling, not findings.
- **Results vary by area in v2.** By repo over all models, Rich passed
  11/18 runs and Celery passed 11/18, Prefect passed 3/9, OpenAI
  Agents passed 2/30, and FastAPI passed 0/18. This is a measured
  pattern only. This README does not claim a cause for it.
- **Prefect sample is small.** Prefect contributes 3 tasks and 9 runs
  to the v2 grid, so its repo rates carry wide uncertainty.
- **Task mix and selection.** Click contributes 19 tasks, Werkzeug 10,
  and Flask 1 to the v1 grid. The v2 grid has 10 OpenAI Agents tasks,
  6 FastAPI tasks, 6 Rich tasks, 6 Celery tasks, and 3 Prefect tasks.
  Mining accepted small pull requests whose fail-to-pass and
  pass-to-pass groups validated cleanly, so both sets favour small
  pull requests over larger changes.
- **Contamination split is partial.** All 30 v1 tasks merged in 2026,
  from 2026-05-21 to 2026-11-12. Measured cutoffs exist only for
  `deepseek-v4.1-flash` (2025-05) and `minimax-m3` (2025-01), and both
  models fall entirely after their cutoffs in v1. No cutoff was
  measured for `glm-5.3` or `qwen3.7-plus`, so those rows stay
  `unknown_cutoff`. Among the v2 models, only `deepseek-v4.1-flash`
  has a measured cutoff, so the v2 split stays partial too.
- **Ranking is uncertain.** Each v2 model has 31 runs. The Wilson
  intervals overlap at n=31 per model, so the order in the table
  above is not a settled ranking.
- **Cost accounting on Go.** The $20 cap counts list cost. The v2
  grid spent $0.4242 in list cost, consumed $0.3248 of allowance, and
  billed $0. The v1 grid spent $5.8978 in list cost, consumed $3.4454
  of allowance, and billed $0. List cost, billed cost, and allowance
  consumed stay in separate columns.
- **Free model cost.** Muse Ember 1.1 Free has a list cost of $0
  because the model is free. Cost per solved for that model is $0 and
  is not a cash comparison with the paid models, so read
  cost-per-solved rankings across free and paid models with that in
  mind.
- **Docker and network.** Image builds need network access for package
  installs. Graded containers run offline with network set to none.
- **Exported results.** Summary CSVs and charts under `docs/results/`
  are tracked snapshots. The export script builds full database and log
  archives for GitHub Releases. Rerunning models is still the only way
  to create new runs. See `docs/RELEASING.md` for the export,
  verification, restore, and release steps.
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

That command was the planned full grid in Phase 5 and Phase 5 did not
run it. Phase 6 records the completed v1 grid from it. The budget is a
list cost cap. Go billed cost stays 0 within allowance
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
different session id. The full grid therefore used seed `0`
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

## Phase 8 v2 grid and site

Phase 8 closes out the v2 grid. Mining added 31 tasks in five areas
to `tasks/`, and the grid staged those tasks by repo prefix into a
temp tasks dir because `harness.run --limit-tasks` cannot select by
repo. The run produced 93 completed runs over 31 tasks and 3 models
at seed 0 in `results/runs-v2.sqlite`, with logs in
`results/runs-v2/`. Analysis lands in `results/analysis-v2/` and
keeps the same metric definitions as v1, including completed-only
rates and Wilson intervals.

On that grid, 27 of 93 runs passed. `glm-5.3-flash` passed 13/31,
`deepseek-v4.1-flash` passed 9/31, and `muse-ember-1.1-free` passed
5/31. Reason counts were `no_patch` 57, `passed` 27, and
`wrong_behaviour` 9. Stop counts were `max_steps` 74 and
`submitted` 19. List cost was $0.4242, allowance consumed was
$0.3248, and billed cost was $0.

The site now shows v2 as the primary dataset. Charts and the task
browser come from v2, and a muted appendix section near the end
shows the v1 headline and by-model table from `results/analysis/`
and `results/runs.sqlite`. Appendix charts are not copied into the
site. `site/data.json` carries `primary` and `appendix` objects.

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
