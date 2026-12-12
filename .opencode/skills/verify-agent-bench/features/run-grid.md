# Run the grid

Run the grid executes task by model by seed combinations through the agent loop and grader, records every attempt in SQLite, respects one global budget cap, and resumes by skipping completed rows.

## Sub-features

- `grid-bounded-run` completes a small live grid into a temp database.
- `grid-sqlite-rows` stores status, grade, tokens, and costs per run.
- `grid-resume` skips completed rows on a repeat run with identical settings.
- `grid-budget-stop` writes `skipped_budget` rows once the cap is reached.

## How to get to it (user POV)

- Run `uv run python -m harness.run --models <csv> --seeds 0` in a terminal.
- Bound the run with `--limit-tasks`, `--db`, `--runs-dir`, `--concurrency`, `--max-steps`, and `--budget-usd`.

## Driving it with the shell CLI

Preconditions:

- Doctor passes from the verify-agent-bench skill.
- `.env` exists at the repo root. Never print its values.
- Every task image used exists locally. Missing images surface as error rows, not crashes.

- **Run one bounded grid.** Run `set -a; source .env; set +a; uv run python -m harness.run --models deepseek-v4.1-flash --limit-tasks 1 --max-steps 1 --timeout-seconds 120 --db /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grid.sqlite --runs-dir /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grid-runs --budget-usd 5 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grid-run.json; echo "exit=${PIPESTATUS[0]}"`. Exit code is 0 and the JSON counts show one `completed` row with positive token totals in the tracker when the model answered.
- **Read rows back.** Run `python3 -c "import sqlite3; c=sqlite3.connect('/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grid.sqlite'); print(c.execute('SELECT run_id,status,stop_reason,reason_code,prompt_tokens,completion_tokens,cost_usd FROM runs').fetchall())"`. One row exists with the run id, status, and token counts from the drive.
- **Prove resume.** Repeat the bounded grid command unchanged. The JSON counts show `skipped_completed` for the row and no new model spend for it. Rows whose `stop_reason` is `error` are the exception. They retry instead of skipping.

## Gotchas

- Never use `results/runs.sqlite` for a verification drive while real runs may be in flight. Always pass a temp `--db` and `--runs-dir`.
- Changing `--max-steps` or timeouts changes the config hash. A repeat run with different settings starts new rows instead of skipping.
- The tracker summary prints zeros when every first model call failed before usage came back. Read the DB rows and step logs before trusting the summary.
- Seeds are recorded but `call_model` takes no seed parameter. Treat seed variation as repeats, not independent samples.
