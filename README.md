# agent-bench

Phase 1 adds the project foundation and one model wrapper. The wrapper calls
OpenCode Go through LiteLLM, parses the response, and records spend on a
budget tracker. Later phases will add tasks, runners, results, and analysis.

Phase 2 adds sandbox grading for one Click task. The grader builds a Docker
image from the base commit snapshot, applies a patch inside the container,
copies in the test files from the fix commit, and runs the fail-to-pass and
pass-to-pass test groups. There is no agent loop and no model call in this
phase.

Phase 3 adds a minimal agent loop over the model wrapper and the sandbox.
The loop runs one Click task, logs each step, extracts a patch, and grades
the patch through Phase 2 grading.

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

## Limitations

Phase 3 covers the model wrapper, task loading, sandbox grading, and
the agent loop for one Click task. The loop allows one tool call per
step and defaults to 25 steps. The live run above fixed the task but
used all 25 steps without submitting. Usage parsing tolerates missing
fields, so a provider response without list cost, billed cost, or
allowance fields records zero cost instead of failing. Parallel
in-flight calls can overshoot the cap slightly because the check runs
before a call and the record runs after it.
