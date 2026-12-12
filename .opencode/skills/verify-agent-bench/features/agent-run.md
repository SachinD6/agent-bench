# Run one agent task

Run one agent task sends an issue to a live Go model, lets it read and edit files and run commands inside a fresh container, extracts its patch, writes a step log, and grades the patch.

## Sub-features

- `agent-live-run` completes a bounded live run and writes log, patch, and result files.
- `agent-step-log` appends one JSON record per model step with tokens and costs.
- `agent-grade` grades the extracted patch and reports a reason code.
- `agent-budget` stops model calls when the run budget cap is reached.

## How to get to it (user POV)

- Run `uv run python -m harness.agent <task.json> --model <id> --image <tag> --repo-dir <clone>` in a terminal.
- Bound the run with `--max-steps`, `--run-budget-usd`, `--timeout-seconds`, and `--runs-dir`.

## Driving it with the shell CLI

Preconditions:

- Doctor passes from the verify-agent-bench skill.
- `.env` exists at the repo root with a valid `OPENCODE_API_KEY`. Never print it.
- The shell has sourced `.env` for this session.

- **Run one bounded task.** Run `set -a; source .env; set +a; uv run python -m harness.agent tasks/click__pr-3884.json --model deepseek-v4.1-flash --image agent-bench-click:bb695aa --repo-dir .cache/click --runs-dir /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/agent-runs --max-steps 3 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/agent-run.json; echo "exit=${PIPESTATUS[0]}"`. Stdout is summary JSON with `stop_reason` and a nested `grade` object. Exit code 0 means the agent submitted. Exit code 1 with `max_steps` on this bounded drive still proves the loop, log, extraction, and grading path.
- **Read the step log.** List the runs directory and read the `.jsonl` file. One JSON record exists per executed step, each with `tool_name`, token counts, and cost fields.
- **Read the result file.** The `-result.json` file contains the agent stop reason and the grade verdict. The `.patch` file sits beside it and may be empty when no edit happened within the step bound.

## Gotchas

- A `submitted` exit code is not required to prove the loop. `max_steps` with a graded empty or partial patch still proves logging, extraction, and grading. Report the stop reason honestly.
- Live runs spend Go allowance. Keep `--max-steps` small for verification drives.
- Project `.env` values win over inherited shell keys in this CLI. A stale inherited `OPENCODE_API_KEY` must not be trusted for direct Python probes. Source `.env` first.
- Model cost-map fetch warnings from LiteLLM go to stderr and do not invalidate the run.
