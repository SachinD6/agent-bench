# Grade one task

Grade one task applies a patch inside a fresh no-network container, restores the original test files from the fix commit, runs the fail-to-pass and pass-to-pass groups, and prints a JSON verdict with a reason code.

## Sub-features

- `grade-real-fix` grades the upstream fix diff and exits 0.
- `grade-unfixed` grades the untouched base and exits 1 with `wrong_behaviour`.
- `grade-patch-file` grades any unified diff supplied by file path.
- `grade-reason-codes` reports `passed`, `wrong_behaviour`, `broke_other_tests`, `no_patch`, `patch_failed_to_apply`, `timeout`, or `error`.

## How to get to it (user POV)

- Run `uv run python -m harness.grade <task.json> --repo-dir <clone> --image <tag> --real-fix` in a terminal.
- Run the same command with `--unfixed` to grade the base repo with no patch.
- Run the same command with `--diff-file <patch>` to grade a supplied patch.

## Driving it with the shell CLI

Preconditions:

- Doctor passes from the verify-agent-bench skill.
- The repo clone at `.cache/click` contains both the base and fix commits.
- Image `agent-bench-click:bb695aa` exists locally.

- **Grade the real fix.** Run `uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --real-fix 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grade-real-fix.json; echo "exit=${PIPESTATUS[0]}"`. Exit code is 0 and the JSON shows `"passed": true` with `"reason_code": "passed"`.
- **Grade the unfixed base.** Run `uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --unfixed 2>&1 | tee /tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/grade-unfixed.json; echo "exit=${PIPESTATUS[0]}"`. Exit code is 1 and the JSON shows `"passed": false` with `"reason_code": "wrong_behaviour"`.
- **Grade a patch file.** Extract a patch first, then run `uv run python -m harness.grade tasks/click__pr-3884.json --repo-dir .cache/click --image agent-bench-click:bb695aa --diff-file <patch>`. The JSON verdict reflects that patch only.
- **Confirm test restore.** The unfixed run fails fail-to-pass tests even though the base tree contains older tests. That failure is the observable proof that fix-commit test files replaced the base versions.

## Gotchas

- Exit code 1 on the unfixed drive is the expected passing proof for `grade-unfixed`, not a verification failure.
- The image tag encodes the base commit short hash. A tag built from a different base grades the wrong tree.
- The clone must hold the fix commit object. A shallow clone without it fails test extraction with an `error` reason.
- LiteLLM writes progress warnings to stderr. Judge the drive by the JSON on stdout and the exit code.
