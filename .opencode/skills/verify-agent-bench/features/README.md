# agent-bench verification map

This directory is the maintained source for verifying the user-facing behavior of agent-bench. Read the index before driving the app, then use the matching feature file as the recipe.

## Baseline preconditions

- Work from the repo root. Sync once with `uv sync`.
- Docker must answer `docker info`. Task images are tagged `agent-bench-<repo slug>:<base commit first seven chars>`.
- Source clones live in `.cache/<slug>` for click, flask, and werkzeug.
- Live model drives need `.env` at the repo root. Never print its values.
- Capture baseline container names first (see the skill Launch section). Never remove containers that pre-date your run.
- Use temp paths for every DB, run log, and mining output a verification run creates.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say otherwise.
- Treat every command as literal. Keep flags and paths unchanged.
- Redirect output with `2>&1 | tee <evidence-file>` and record `exit=$?`.
- Exit code 0 or 1 is expected behavior for grade and agent CLIs. Read the JSON reason before judging.
- Restore nothing in the repo itself. Verification drives use fresh containers and temp outputs.
- Do not remove proof artifacts during cleanup.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final screen.
- CLI proof includes the command, stdout, stderr, and exit code.
- DB proof includes a read-only second query of the stored rows.
- Agent proof includes the step log, patch file, and result JSON paths.
- Record the feature ID and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with <harness>` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable handles, required state, commands, and observable proof.

## Features

- [Grade one task](./grade-task.md) covers real-fix, unfixed, and patch-file grading with reason codes and exit codes.
- [Run one agent task](./agent-run.md) covers a bounded live agent run with step logs, patch extraction, and grading.
- [Run the grid](./run-grid.md) covers a bounded SQLite grid run, resume skipping, and budget-stop rows.
- [Mine tasks](./mine-tasks.md) covers candidate mining into temp tasks and a report.
- [Run harness tests](./harness-tests.md) covers lint and the fake-boundary unit suite.
- [Results site](./results-site.md) covers building and serving the static results page and checking its headline, tasks, and charts.
