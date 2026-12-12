# Mine tasks

Mine tasks lists merged pull requests, filters candidates by source and test changes, derives fail-to-pass and pass-to-pass tests, validates each candidate three times unfixed and once with the real fix in Docker, and writes task JSON files plus a report.

## Sub-features

- `mine-scan` lists merged PRs for a repo through the `gh` CLI.
- `mine-validate` accepts only candidates whose unfixed code fails fail-to-pass three times and whose real fix passes.
- `mine-write-tasks` writes accepted tasks as JSON under the tasks directory.
- `mine-report` records accepted ids and rejection reasons per candidate.

## How to get to it (user POV)

- Run `uv run python -m harness.mine --repo <owner/name>` in a terminal.
- Bound the run with `--quota`, `--max-prs`, `--cache-dir`, `--tasks-dir`, `--report`, and `--command-timeout`.

## Driving it with the shell CLI

Preconditions:

- Doctor passes from the verify-agent-bench skill.
- `gh` is authenticated. Run `gh auth status` and require an active account.
- Docker can build images. Mining builds one image per candidate base commit.

- **Mine one bounded repo slice.** Run `uv run python -m harness.mine --repo pallets/click --quota pallets/click=1 --max-prs 20 --cache-dir /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/mine-cache --tasks-dir /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/mine-tasks --report /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/mining-report.json 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/mine-run.log; echo "exit=${PIPESTATUS[0]}"`. Exit code is 0. Stdout ends with per-repo accepted and rejected counts.
- **Read the outputs.** List the temp tasks directory for a `click__pr-<number>.json` file and read the report JSON. Accepted entries carry task ids. Rejected entries carry named reasons such as `docs_only`, `unclear_description`, `p2p_not_passing`, or `flaky`.
- **Confirm validation semantics.** An accepted task file shows `validated: true` only after the three identical unfixed runs and the passing real-fix run described in the report flow.

## Gotchas

- Mining is slow. It clones repos and builds a Docker image per candidate base. Keep `--max-prs` small for verification drives.
- Always pass temp `--cache-dir`, `--tasks-dir`, and `--report` paths. Defaults write into the repo `.cache`, `tasks`, and `results` trees.
- A quota miss after scanning every listed PR is a valid mined outcome. Report the rejection histogram instead of forcing accepts.
- Image builds need network for apt and pip. Graded containers themselves run with no network.
