# Methodology

This document records how tasks are selected, how contamination is handled, how runs are graded, what stops cheating, and how pass rates are summarised. Numbers in this document come from README.md or from the code named in each section.

## Task selection rules

The miner lists merged pull requests with `gh pr list --state merged` in `harness/mine.py`. A candidate must change at least one source file and at least one test file. The code classifies a candidate with no source change or no test change as `no_source_or_test_change`.

Size caps reject candidates before validation grades run. A pull request may change at most 8 files in total. Changed source lines, counted as added plus deleted lines on source files, may not exceed 300. The candidate may not produce more than 10 fail-to-pass candidates. The sanitised issue text must hold at least 120 characters.

The base commit is the first parent of the merge commit. Fail-to-pass tests come from an AST comparison of test files at the base commit and at the fix commit. The miner parses each test file, dumps each top-level or class-level test function with `ast.dump`, and marks a function as fail-to-pass when the fix version is new or its dump differs from the base version. Each marked function becomes a pytest node id of the form `path::QualifiedName`.

Pass-to-pass tests are unchanged test functions. A function qualifies when the same qualified name exists at the base commit with the same AST dump and the function is not one of the changed fail-to-pass functions. The miner ranks qualifying functions by line distance to the nearest changed test and takes up to 6 of them.

Validation then grades the candidate in Docker. The unfixed code must fail the fail-to-pass group and pass the pass-to-pass group. The real fix diff must pass both groups. The unfixed grade then repeats two more times, for 3 identical unfixed results in total. A candidate fails validation when any repeat differs, when the real fix fails, or when a grade ends in timeout or error.

## Contamination handling

The contamination split uses measured knowledge cutoffs only. `analysis/analyze.py` holds measured cutoffs for `deepseek-v4.1-flash` at 2025-05 and `minimax-m3` at 2025-01. A model with no measured cutoff stays in the `unknown_cutoff` bucket. README.md records `glm-5.3` and `qwen3.7-plus` as `unknown_cutoff` in v1, and records that only `deepseek-v4.1-flash` has a measured cutoff among the v2 models.

Each run falls into a merge-month bucket. The code takes the first 7 characters of the task `merged_at` value as the merge month and compares that month string with the cutoff month. A month before the cutoff lands in `before_cutoff`, and a month at or after the cutoff lands in `after_cutoff`. A run lands in `unknown_cutoff` when the model has no measured cutoff or the task has no usable merged month.

README.md records that all 30 v1 tasks merged in 2026, from 2026-05-21 to 2026-11-12. The known-cutoff v1 models therefore fall entirely in `after_cutoff` for that grid.

## Grading rules

Each agent run gets a fresh container, and each grade gets a fresh container. `harness/agent.py` opens a `Sandbox` for a run, and `harness/grade.py` opens a new `Sandbox` inside `grade_task` for every grade. The sandbox removes its container with force when the context exits.

The agent patch comes from the working tree at any stop. After the agent loop ends, for a submit stop, a step-cap stop, or any other stop reason, the code extracts the diff with `git add -A && git diff --cached`. The v1 and v2 headlines grade that working-tree patch even when the agent never submits.

Grading applies the patch in the fresh container before it restores tests. The grader extracts each listed test file from the fix commit, applies the agent patch with `git apply`, copies the extracted test files over the patched tree, and then runs the fail-to-pass group and the pass-to-pass group. A pass requires every fail-to-pass test to pass and requires no pass-to-pass damage.

`harness/grade.py` reports one of these reason codes:

- `passed`. Every fail-to-pass test passed and every pass-to-pass test passed.
- `no_patch`. The diff text was empty, so grading stopped before any test ran.
- `patch_failed_to_apply`. The patch did not apply in the grading container.
- `timeout`. A fail-to-pass or pass-to-pass test command timed out.
- `wrong_behaviour`. The fail-to-pass group failed.
- `broke_other_tests`. The fail-to-pass group passed and the pass-to-pass group failed.
- `error`. The sandbox or a host-side file operation failed.

## Anti-cheating measures and residual risks

Images hold a base-only snapshot with no fix history. The miner exports the base commit with `git archive` and builds the task image from that snapshot directory, so fix objects from the host clone do not enter the image.

Graded containers run with network set to none. `SandboxConfig` defaults the network to `none`, caps the container at 2 CPUs, and caps memory at 1g.

Listed test files are restored after the patch applies. The grader copies each task test file from the fix commit into the container after `git apply`, so an agent edit to a listed test file does not decide the grade.

Residual risks remain, stated plainly:

- Only listed test files are restored. An unlisted conftest file or pytest config file in a patch is not restored, so such a file can affect collection or fixtures in the grading container.
- The agent shell is unrestricted inside the container. The `run_command` tool runs through `sh -lc` with no command allowlist in `harness/sandbox.py`.
- Temp files and background processes are bounded by teardown. Commands run under a timeout, and the sandbox removes its container with force when the context exits.

## Statistics

Pass rates carry 95 percent Wilson intervals. `analysis/analyze.py` computes each interval with a Wilson proportion interval at alpha 0.05. Rates use genuine completed runs only. README.md records that the Wilson intervals overlap at 31 runs per v2 model, so the order in the v2 headline table is not a settled ranking.

A completed genuine attempt is a completed row whose `stop_reason` is not `error`. The genuine filter in `analysis/step_sensitivity.py` requires status `completed` and `stop_reason` not equal to `error`. README.md states the same rule for Phase 9 counts. Passes count genuine attempts only.

The experiment itself is pending until the repeats grid completes, so no pass@1, pass@k, or McNemar result is recorded yet. The statistics are implemented in `analysis/repeats.py`.

pass@1 is the pooled pass rate over genuine attempts, with a 95 percent Wilson interval. pass@k counts a task as passed when at least one of its k repeats passed. It uses only tasks with exactly k genuine attempts and carries a 95 percent Wilson interval over those tasks. Tasks with any other repeat count are skipped and reported in the summary as included and excluded task counts.

Pairwise comparisons match outcomes on task id and seed. For each unordered model pair the code counts discordant cells, b for first model pass and second model fail, and c for first model fail and second model pass. McNemar's test uses the exact binomial form when b + c is 25 or less and the asymptotic chi-square form above 25. Effect sizes are the risk difference (the first model's paired pass rate minus the second's) and the odds ratio b/c. Provider-blocked rows are excluded from every statistic in this section.

Repeats also need care because `call_model` takes no seed parameter, so a repeat with a different recorded seed would send the same prompts with only a different session id and would not be an independent sample.
