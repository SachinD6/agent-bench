# Run harness tests

Run harness tests checks lint and the unit suite. Tests drive the model wrapper, sandbox, grader, agent loop, miner helpers, and runner against fakes at the Docker and model boundaries, with real temp git repos where grading logic needs them.

## Sub-features

- `tests-lint` runs Ruff including the cyclomatic complexity rule.
- `tests-unit` runs the full pytest suite with no live model calls.
- `tests-boundary` proves Docker and provider behavior through recorded fake calls.

## How to get to it (user POV)

- Run `uv run ruff check .` in a terminal.
- Run `uv run pytest -q` in a terminal.

## Driving it with the shell CLI

Preconditions:

- Dependencies are synced. Run `uv sync` once from the repo root.

- **Lint.** Run `uv run ruff check . 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/ruff.log; echo "exit=${PIPESTATUS[0]}"`. Exit code is 0 and the output ends with `All checks passed!`.
- **Unit suite.** Run `uv run pytest -q 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/pytest.log; echo "exit=${PIPESTATUS[0]}"`. Exit code is 0 and the summary reports every test passed. The exact count grows as features land. Assert the exit code and the absence of failures, not a frozen count.
- **Boundary proof.** The grade and sandbox tests assert the Docker arguments, copied fix-test content, and reason codes a user observes through CLI JSON. Treat a green suite plus one live grade drive as stronger proof than the suite alone.

## Gotchas

- Unit tests must never make live model calls. A test that needs the network or a key is miswritten for this feature.
- `uv run` may print LiteLLM cost-map fetch warnings on stderr during collection in some environments. Judge by exit code and the pytest summary.
- A green suite does not prove Docker grading works on this machine. Pair it with the grade-task feature for end-to-end proof.
