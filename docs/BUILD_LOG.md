# Build log

Phase-by-phase build history extracted from `README.md` at commit `fa7aa3a` on 2026-12-14. The original README has no Phase 1 or Phase 7 section. Measured numbers are copied as recorded, including rows that were in progress at the time.

## Index

- [Phase 2 sandbox grading](#phase-2-sandbox-grading)
- [Phase 3 agent runs](#phase-3-agent-runs)
- [Phase 3 limitations snapshot](#phase-3-limitations-snapshot)
- [Phase 4 task mining](#phase-4-task-mining)
- [Phase 5 run grid](#phase-5-run-grid)
- [Phase 6 analysis](#phase-6-analysis)
- [Phase 8 v2 grid and site](#phase-8-v2-grid-and-site)
- [Phase 9 in progress](#phase-9-in-progress)
- [Phase 10 step-cap sensitivity](#phase-10-step-cap-sensitivity)
- [Appendix: labelling failed runs by hand](#appendix-labelling-failed-runs-by-hand)

## Phase 2 sandbox grading

Phase 2 grades one task, `click__pr-3884` from `pallets/click`. The Docker image is built from an exported snapshot of the base commit, so no fix objects from the host clone leak into the image. The image installs git, commits the snapshot at `/app`, sets `PYTHONPATH=/app/src`, and pins `pytest==9.2.0`.

Clone the Click repo if it is absent, export the base snapshot, and build the image.

```sh
test -d .cache/click || git clone https://github.com/pallets/click.git .cache/click
rm -rf .cache/click-base
mkdir -p .cache/click-base
git -C .cache/click archive bb695aaecdef95832d167fc1d508921745aa824e | tar -x -C .cache/click-base
docker build -f images/click/Dockerfile -t agent-bench-click:bb695aa .cache/click-base
```

Grade the real fix. This should print a JSON result with `"passed": true` and `"reason_code": "passed"`, and exit 0.

```sh
uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --real-fix
```

Grade the unfixed repo. This should print `"reason_code": "wrong_behaviour"`, and exit 1.

```sh
uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --unfixed
```

Each grading run above repeated twice with the same outcome set the task `validated` flag to true.

## Phase 3 agent runs

Phase 3 adds `harness/agent.py`. The agent loop sends one system prompt, the issue text, and a step budget note to the model. It exposes the same four tools to every model: `read_file`, `edit_file`, `run_command`, and `submit`. Each step allows one tool call. Tool results go back to the model, step records append to a JSONL log, and the loop extracts a patch with git after it stops. The `--run-budget-usd` flag defaults to 1.0 and caps spend on top of the budget from the environment.

Run one Click task with a Go model.

```sh
set -a; source .env; set +a
uv run python -m harness.agent tasks/click__pr-3884.json --model deepseek-v4.1-flash --image agent-bench-click:bb695aa --repo-dir .cache/click
```

The run writes three files under `results/`. The `.jsonl` file holds one step record per step. The `.patch` file holds the extracted diff. The `-result.json` file holds the agent result and the grade. The command prints a summary JSON without the long grade outputs. It exits 0 only when the agent submits.

Live run on 2026-12-12 with `deepseek-v4.1-flash` used 25 steps and stopped at `max_steps` without submitting. Its patch still passed grading with `reason_code` `passed`. It used 217530 prompt tokens and 9770 completion tokens, for list cost 0.00876222 USD, billed cost 0.0 USD, and allowance 0.00525732 USD with the default 1.0 USD run budget cap.

## Phase 3 limitations snapshot

Phase 3 covers the model wrapper, task loading, sandbox grading, and the agent loop for one Click task. Phase 4 mined tasks are validated against their real fixes, and the Phase 5 grid later graded all of them with agent patches. The loop allows one tool call per step and defaults to 25 steps. The live run above fixed the task but used all 25 steps without submitting. Usage parsing tolerates missing fields, so a provider response without list cost, billed cost, or allowance fields records zero cost instead of failing. Parallel in-flight calls can overshoot the cap slightly because the check runs before a call and the record runs after it.

## Phase 4 task mining

Phase 4 adds `harness/mine.py`. It lists merged PRs with `gh`, clones each repo into `.cache/<slug>`, derives fail-to-pass tests from AST changes between the merge commit first parent and the merge commit, and picks nearest unchanged tests as pass-to-pass. Each candidate gets a Docker image built from its exact base snapshot at tag `agent-bench-<slug>:<base first seven characters>`. A candidate is accepted only when the unfixed code fails the fail-to-pass group and passes the pass-to-pass group in three identical runs and the real fix passes. Accepted tasks land in `tasks/<slug>__pr-<number>.json` with `validated` set to true. The mining report lands in `results/mining-report.json`.

```sh
uv run python -m harness.mine \
  --repo pallets/click --repo pallets/flask --repo pallets/werkzeug \
  --quota pallets/click=12 --quota pallets/flask=11 \
  --quota pallets/werkzeug=10 --max-prs 250 --command-timeout 180
```

`images/flask/Dockerfile` pins blinker 1.9.0, click 8.1.8, itsdangerous 2.2.0, jinja2 3.1.6, markupsafe 3.0.3, werkzeug 3.1.3, and pytest 9.2.0. `images/werkzeug/Dockerfile` pins markupsafe 3.0.3, ephemeral_port_reserve 1.1.4 (its test conftest imports it), and pytest 9.2.0. Both install runtime dependencies before copying the snapshot and finish with an editable install, so agent edits under `src/` take effect without a reinstall.

The Phase 4 run validated 30 tasks in total. Click has 19 tasks including the Phase 2 task, Werkzeug has 10, and Flask has 1. The Flask quota of 11 proved unreachable in 600 scanned PRs, since most Flask PRs change no test files and older bases fail pass-to-pass validation against the pinned modern dependencies. Click ran past its quota of 12 to reach the 30 task total.

## Phase 5 run grid

Phase 5 adds `harness/run.py`. It runs tasks times models times seeds under one global budget cap and records every attempt in SQLite at `results/runs.sqlite` by default. Step logs and patches land in `results/runs/` by default. Tasks run one at a time per task across models and seeds, and task order cycles through repos, so a budget stop spreads across repos instead of draining one repo first. Every model sees the same task prefix in the same order.

```sh
set -a; source .env; set +a
uv run python -m harness.run \
  --models glm-5.3,minimax-m3,qwen3.7-plus,deepseek-v4.1-flash \
  --seeds 0 --concurrency 3 --max-steps 18 --budget-usd 20
```

That command is the full v1 grid. Phase 6 records the completed grid from it; the bounded smoke run below is separate. The budget is a list cost cap. Go billed cost stays 0 within allowance limits, and billed and allowance spend are tracked in separate columns instead of counting toward the cap.

The grid is resumable. A rerun with the same settings skips rows already marked `completed` for that config hash and retries the rest. Rows left in `running` by a dead process become `error` rows with `interrupted` on startup and then retry. Changing max steps, timeouts, or tool definitions changes the config hash and starts a fresh set of rows beside the old ones. Once the seeded plus new spend reaches the cap, later specs are written as `skipped_budget` rows without running the agent. A rerun with a larger budget retries those rows.

Seed handling has a limit worth stating plainly. The seed is recorded and forms part of each run id, but `call_model` takes no seed parameter, so different seeds would send the same prompts with only a different session id. The full grid therefore used seed `0` only. Treat different seeds as repeats, not as independent samples.

A bounded Phase 5 smoke run used `deepseek-v4.1-flash`, one task, three steps, and a 180 second timeout into temporary paths. It completed with `stop_reason` `max_steps` and grade `reason_code` `no_patch`, since three steps produced no patch. The temporary database held exactly one row after the run.

## Phase 6 analysis

Phase 6 adds `analysis/analyze.py`. It reads `results/runs.sqlite` and `tasks/*.json`, joins task repo and merged date onto each run, and regenerates every table, chart, and headline from the one command below. Rates use completed runs only.

```sh
uv run python -m analysis.analyze
```

Outputs land in `results/analysis/`: `summary_by_model.csv`, `summary_by_task.csv`, `reason_breakdown.csv`, `contamination.csv`, `headline.json`, `failure_labels.csv`, `pass_rate_by_model.png`, `cost_per_solved.png`, and `steps_by_model.png`. The pass rate chart carries 95 percent Wilson error bars. The contamination split uses the measured cutoffs for `deepseek-v4.1-flash` (2025-05) and `minimax-m3` (2025-01) and reports `glm-5.3` and `qwen3.7-plus` as `unknown_cutoff`, since no cutoff was measured for them. All 30 tasks merged in 2026-05 or later, so both known-cutoff models fall entirely in `after_cutoff`.

On the completed grid of 120 runs over 30 tasks and 4 models, 32 runs passed for an overall pass rate of 26.7 percent with a 95 percent Wilson interval from 19.6 to 35.2 percent. Per model, `qwen3.7-plus` passed 12/30, `deepseek-v4.1-flash` 10/30, `glm-5.3` 8/30, and `minimax-m3` 2/30. Total list cost was about $5.898 with about $3.445 of allowance consumed and $0 billed.

Most failures ended with no patch: 76 of 120 runs have reason `no_patch`, and 74 of those stopped at `max_steps`, which accounts for 109 of all stop reasons. This section reports that measured overlap only and does not claim a cause for it. `failure_labels.csv` carries a `suggested_label` from simple deterministic rules next to an empty `manual_label` column. The suggestions are unreviewed hints for hand labelling, not findings, until a person fills in `manual_label`.

## Phase 8 v2 grid and site

Phase 8 closes out the v2 grid. Mining added 31 tasks in five areas to `tasks/`, and the grid staged those tasks by repo prefix into a temp tasks dir because `harness.run --limit-tasks` cannot select by repo. The run produced 93 completed runs over 31 tasks and 3 models at seed 0 in `results/runs-v2.sqlite`, with logs in `results/runs-v2/`. Analysis lands in `results/analysis-v2/` and keeps the same metric definitions as v1, including completed-only rates and Wilson intervals.

On that grid, 27 of 93 runs passed. `glm-5.3-flash` passed 13/31, `deepseek-v4.1-flash` passed 9/31, and `muse-ember-1.1-free` passed 5/31. Reason counts were `no_patch` 57, `passed` 27, and `wrong_behaviour` 9. Stop counts were `max_steps` 74 and `submitted` 19. List cost was $0.4242, allowance consumed was $0.3248, and billed cost was $0.

The site now shows v2 as the primary dataset. Charts and the task browser come from v2, and a muted appendix section near the end shows the v1 headline and by-model table from `results/analysis/` and `results/runs.sqlite`. Appendix charts are not copied into the site. `site/data.json` carries `primary` and `appendix` objects.

## Phase 9 in progress

Status as recorded at extraction. These rows were partial and stayed out of the headline until each model finished all 31 tasks.

Phase 9 adds glm-5.4, minimax-m4, and gemini-4-argon on the same 31 tasks. Genuine attempts count rows where `stop_reason` is not `error`. Passes count genuine attempts only.

| Model | Genuine attempts | Passes | Blocked error rows | Status |
| --- | --- | --- | --- | --- |
| glm-5.4 | 10 | 1 | 21 | in progress |
| minimax-m4 | 9 | 0 | 22 | in progress |
| gemini-4-argon | 9 | 2 | 22 | in progress |

The Go rolling and weekly allowance limits were exhausted, and the monthly limit was also largely used at the last measurement. Blocked rows retry at scheduled allowance resets, so these counts will change as runs finish. These rows are partial and stay out of the headline table until each model finishes all 31 tasks.

## Phase 10 step-cap sensitivity

The v1 and v2 headline passes grade the working-tree patch even when the agent never submits. Dual recording for v3 experiments stores both the as-submitted grade and the at-cap grade beside the step cap. Legacy mode stays the default so the recorded grids remain comparable.

No step-cap results were recorded in the README at extraction.

## Appendix: labelling failed runs by hand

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
