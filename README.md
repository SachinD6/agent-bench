# agent-bench

agent-bench measures coding agents on real merged pull requests and grades each patch in Docker against the project's own fail-to-pass and pass-to-pass tests.

## Headline result

The completed v2 grid ran 31 tasks and 3 cheap models at seed 0. 27 of 93 runs passed (29.0 percent, 95 percent Wilson CI 20.8 to 38.9 percent). List cost was $0.4242, allowance consumed was $0.3248, and billed cost was $0.

| Model | Passed | Pass rate | 95 percent Wilson CI | List cost |
| --- | --- | --- | --- | --- |
| glm-5.3-flash | 13/31 | 41.9 percent | 26.4 to 59.2 percent | $0.1757 |
| deepseek-v4.1-flash | 9/31 | 29.0 percent | 16.1 to 46.6 percent | $0.2486 |
| muse-ember-1.1-free | 5/31 | 16.1 percent | 7.1 to 32.6 percent | $0.0000 |

The intervals overlap at 31 runs per model, so this is one recorded grid, not a settled ranking. A step-cap experiment and a seeded repeats experiment are in progress; neither is reported here. The v1 grid remains in the site appendix and `docs/results/v1/`.

## Key findings

- Grading continues at the step cap. A run that never submits still has its working-tree patch graded, so headline passes include unsubmitted patches. In v2, 10 of 27 passes stopped at `max_steps`; in v1, 25 of 32 did.
- The 18-step cap binds. In v2, 74 of 93 runs stopped at `max_steps` and 57 ended with reason `no_patch`; all 57 `no_patch` runs stopped at `max_steps`. That overlap is measured only, not a cause claim.
- FastAPI passed 0/18 in v2. The investigation in `results/analysis-v3/repo-investigation.md` records 324 steps with 0 edits, 32 of 38 `read_file` results capped at 12000 characters, and issue texts of 134 to 167 characters that carry little beyond the title. The report states a hypothesis for these counts and marks it untested.
- OpenAI Agents was mixed in v2: 26 `no_patch` runs with 0 edits, 2 genuine wrong fixes on the correct file, and 2 passes in 30 runs.
- Results varied by repo in v2: Rich 11/18, Celery 11/18, Prefect 3/9, OpenAI Agents 2/30, FastAPI 0/18. This is a measured pattern only.
- The paired comparison on the same v2 tasks counted 8 tasks where glm-5.3-flash passed and muse-ember-1.1-free failed, and 0 the other way (McNemar exact p=0.0078). This is one grid at one seed, not a settled ranking.

## How it works

![Flow diagram from mined pull requests through validation, task files, sandbox runs, grading, records, analysis, and the static site](docs/images/workflow.png)

Grading requires the fail-to-pass tests to pass while the pass-to-pass tests stay passing.

1. Mine merged pull requests with `gh` and keep candidates whose fail-to-pass and pass-to-pass groups validate in Docker against the real fix and the unfixed code.
2. Build one base-only image per task, so no fix objects from the host clone reach the agent.
3. Run the model in a fresh offline container with `read_file`, `edit_file`, `run_command`, and `submit`, one tool call per step.
4. Extract the working-tree patch however the run stops, including at the step cap.
5. Grade the patch in a fresh container with the task tests restored: every fail-to-pass test must pass and no pass-to-pass test may break.
6. Record runs, steps, and patches, then compute tables, Wilson intervals, and charts.
7. Publish the static site and track the summary snapshots under `docs/results/`.

## Results visuals

The charts and site preview below cover the completed v2 grid only.

![Bar chart of pass rate by model with 95 percent Wilson intervals](site/charts/pass_rate_by_model.png)

Pass rates were 41.9 percent for glm-5.3-flash (95 percent Wilson CI 26.4 to 59.2 percent), 29.0 percent for deepseek-v4.1-flash (16.1 to 46.6 percent), and 16.1 percent for muse-ember-1.1-free (7.1 to 32.6 percent).

![Bar chart of list cost per solved task by model](site/charts/cost_per_solved.png)

Cost per solved task was $0.0135 for glm-5.3-flash, $0.0276 for deepseek-v4.1-flash, and $0 for the free muse-ember-1.1-free model.

![Chart of steps used per model in completed runs](site/charts/steps_by_model.png)

Median steps were 18 for all three models; mean steps were 15.4 for glm-5.3-flash, 17.1 for deepseek-v4.1-flash, and 17.2 for muse-ember-1.1-free.

![Preview of the generated results site showing the v2 summary and model results table](docs/images/site-preview.png)

Preview of the generated results site, captured from the top of the page at 1280 by 900.

## Quick reproduce

The recorded grid used seed 0, concurrency 3, at most 18 steps per run, and a $20 list cost cap. Models ran on OpenCode Go through LiteLLM. Run these steps from the repo root in order.

1. Sync the locked dependencies.

```sh
uv sync
```

2. Source `.env`. Copy `.env.example` to `.env` first and fill in your key if `.env` is absent. The CLIs load the project `.env` themselves and let its values win over keys inherited from the shell. Source it here so direct probes use the same key.

```sh
set -a; source .env; set +a
```

3. Mine the v2 task set. This clones each repo into `.cache/<slug>`, builds one Docker image per accepted task, and validates each candidate against its real fix and the unfixed code. The report lands in `results/mining-report-v2.json`. Accepted tasks land in `tasks/` beside the v1 tasks.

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

4. Stage the 31 v2 tasks into a temp tasks dir by repo name prefix. `harness.run --limit-tasks` takes a count only and cannot select by repo, so the grid needs this staging step.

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

6. Regenerate the v2 analysis tables, charts, and headline. The v1 analysis stays at its default paths with a plain `uv run python -m analysis.analyze` run into `results/analysis/` from `results/runs.sqlite` and `results/runs/`.

```sh
uv run python -m analysis.analyze \
  --db results/runs-v2.sqlite --tasks-dir tasks \
  --runs-dir results/runs-v2 --out results/analysis-v2
```

7. Build the static results site. The v2 grid is the primary dataset and the v1 grid is the appendix.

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

The published site is https://sachind6.github.io/agent-bench/. The Pages workflow in `.github/workflows/pages.yml` deploys the tracked `site/` directory on pushes to `main` that touch `site/**`, and on manual dispatch.

Environment variables:

- `OPENCODE_API_KEY` holds the OpenCode Go API key.
- `OPENCODE_GO_BASE_URL` overrides the Go endpoint. The default is `https://opencode.ai/inference/go/openai/v1`.
- `AGENT_BENCH_BUDGET_USD` sets the default budget in USD. The default is `10.0`. An invalid value raises an error that names the variable.

Copy `.env.example` to `.env` and never commit `.env`. `call_model` takes a bare Go catalog id such as `deepseek-v4.1-flash`, prefixes it with `openai/` for LiteLLM, and tracks list cost, billed cost, and allowance consumed separately.

## Verifying results

### Tracked snapshots

`docs/results/v1/` and `docs/results/v2/` hold `headline.json`, summary CSVs, contamination and failure-label CSVs, and chart PNGs. The headline above comes from `docs/results/v2/headline.json`.

### Release archives

`uv run python -m analysis.export_results` writes `results/exports/agent-bench-<dataset>-results.zip` plus `SHA256SUMS`. Verify an export from the exports directory:

```sh
cd results/exports
sha256sum -c SHA256SUMS
```

The archives are gitignored. Attach verified archives to a GitHub Release. `docs/RELEASING.md` covers export, verification, restore, and release steps.

### Tests and lint

```sh
uv sync
uv run ruff check .
uv run pytest -q
```

The tests use a fake `litellm.acompletion` and make no live API calls.

## Limitations

- **Single seed in v1 and v2.** Both grids used seed 0 only. `call_model` takes no seed parameter, so a different recorded seed sends the same prompts with a different session id and is not an independent sample. The seeded repeats experiment is in progress.
- **Step cap.** Runs stopped at 18 steps. In v2, 74 of 93 completed runs stopped at `max_steps` and 57 ended with reason `no_patch`; all 57 `no_patch` runs stopped at `max_steps`. In v1, 109 of 120 completed runs stopped at `max_steps` and 76 ended with reason `no_patch`, of which 74 stopped at `max_steps`. That overlap is measured only.
- **Unreviewed failure labels.** The tracked v2 `failure_labels.csv` has 66 rows and the v1 file has 88 rows; every `manual_label` cell is empty at the 2026-12-12 snapshot. `suggested_label` values are unreviewed hints for hand labelling, not findings. `uv run python -m analysis.label` records hand labels.
- **Task mix and selection.** v1 has Click 19 tasks, Werkzeug 10, and Flask 1. v2 has OpenAI Agents 10, FastAPI 6, Rich 6, Celery 6, and Prefect 3. Mining accepted small pull requests whose fail-to-pass and pass-to-pass groups validated cleanly, so both sets favour small pull requests over larger changes.
- **Prefect sample is small.** Prefect contributes 3 tasks and 9 runs to the v2 grid, so its repo rates carry wide uncertainty.
- **Contamination split is partial.** All 30 v1 tasks merged in 2026, from 2026-05-21 to 2026-11-12. Measured cutoffs exist only for `deepseek-v4.1-flash` (2025-05) and `minimax-m3` (2025-01); `glm-5.3` and `qwen3.7-plus` stay `unknown_cutoff` in v1. Among the v2 models, only `deepseek-v4.1-flash` has a measured cutoff, so the v2 split stays partial too.
- **Ranking is uncertain.** Each v2 model has 31 runs and the Wilson intervals overlap. The table order and the McNemar result describe one recorded grid, not a settled ranking.
- **Cost accounting on Go.** The $20 cap counts list cost. The v2 grid spent $0.4242 in list cost, consumed $0.3248 of allowance, and billed $0. The v1 grid spent $5.8978 in list cost, consumed $3.4454 of allowance, and billed $0. List cost, billed cost, and allowance consumed stay in separate columns.
- **Free model cost.** muse-ember-1.1-free has a list cost of $0 because the model is free. Its cost per solved is not a cash comparison with the paid models, so read cost-per-solved rankings across free and paid models with that in mind.
- **Docker and network.** Image builds need network access for package installs. Graded containers run offline with network set to none.
- **Tracked snapshots and release archives.** Summary CSVs and charts under `docs/results/` are tracked snapshots. Release archives under `results/exports/` carry the full databases and logs; `docs/RELEASING.md` covers verification and restore. Rerunning models is still the only way to create new runs.
- **Plain generated HTML.** The site is one generated page with inline CSS and JavaScript. It uses no framework and loads no external assets. Task filtering runs in the browser only.

Build history is in [docs/BUILD_LOG.md](docs/BUILD_LOG.md). Method is in [docs/METHODOLOGY.md](docs/METHODOLOGY.md), the blog outline in [docs/BLOG_OUTLINE.md](docs/BLOG_OUTLINE.md), and release steps in [docs/RELEASING.md](docs/RELEASING.md).
