---
name: verify-agent-bench
description: Verify agent-bench, a Python CLI benchmark harness for coding agents. Use it to prove grading, agent runs, the SQLite run grid, task mining, and harness tests by driving the real CLIs and capturing JSON, exit codes, logs, and DB rows.
---

# Verify agent-bench

agent-bench has no server. The user surface is a set of Python CLIs run with `uv` from the repo root, plus Docker containers they start. Verification means running those CLIs the way a user would and capturing their outputs.

Read `.opencode/skills/verify-agent-bench/features/README.md` first, then the matching feature file. Treat every command in the feature files as literal.

## Launch

No long-lived process exists. Launch means preparing the local state each feature needs.

1. Sync the environment once.

   ```sh
   uv sync
   ```

2. Confirm Docker is reachable.

   ```sh
   docker info --format '{{.ServerVersion}}'
   ```

3. Capture pre-existing benchmark containers. A production grid may be running. Never remove containers that existed before your run.

   ```sh
   mkdir -p /tmp/opencode/agent-bench-verification
   docker ps -a --filter name=agent-bench- --format '{{.Names}}' | sort > /tmp/opencode/agent-bench-verification/containers-baseline.txt
   ```

4. Prepare the feature prerequisites. The grade feature needs the Click clone and image.

   ```sh
   test -d .cache/click || git clone https://github.com/pallets/click.git .cache/click
   docker image inspect agent-bench-click:bb695aa >/dev/null 2>&1 || {
     rm -rf .cache/click-base && mkdir -p .cache/click-base
     git -C .cache/click archive bb695aaecdef95832d167fc1d508921745aa824e | tar -x -C .cache/click-base
     docker build -f images/click/Dockerfile -t agent-bench-click:bb695aa .cache/click-base
   }
   ```

5. Live model features need `.env` at the repo root with `OPENCODE_API_KEY`. The CLIs load that file and project values win over inherited shell values. Still source it in the shell for direct Python probes.

   ```sh
   set -a; source .env; set +a
   ```

Teardown is in the Cleanup section. Grading containers remove themselves on exit.

## Doctor

Run this read-only check first whenever anything looks off. It answers whether this checkout is worth driving.

```sh
uv --version && docker info --format '{{.ServerVersion}}' && docker image inspect agent-bench-click:bb695aa >/dev/null && test -d .cache/click && git -C .cache/click cat-file -e "8c73ff134480f436faa0d041bd19aaf949aac22c^{commit}" && echo doctor-ok
```

Expected: a uv version, a Docker server version, then `doctor-ok`. A missing image or clone is a failed doctor, not a failed feature. Fix prerequisites with the Launch steps, then rerun doctor.

## Drive

Pick one feature file and follow it exactly.

- Grade one task with a patch, the real fix, or no patch.
- Run one live agent task into a temp runs directory.
- Run a bounded grid into a temp SQLite DB and read rows back.
- Mine candidates into temp tasks, cache, and report paths.
- Run lint and the unit suite.

Use a fresh run id per verification session.

```sh
VERIFY_RUN_ID=$(date +%Y%m%d%H%M%S)
mkdir -p "/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID"
```

Never point verification grid or agent runs at the production `results/runs.sqlite` or `results/runs/` while real work may be in flight. Use temp paths from the feature files. Grade runs are safe to drive beside other work because container names are unique and removed on exit.

## Evidence

Store proof under `/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/`.

- Record the exact command, stdout, stderr, and exit code for every drive. Use `2>&1 | tee <artifact>` and `echo "exit=$?"` in the same shell block where the feature file shows it.
- JSON stdout from grade, agent, and run CLIs is primary evidence. Save it untruncated next to a small summary with the feature id and entry point.
- For DB-backed features, read rows back with a separate `python3` sqlite3 query and save that output. A CLI summary alone is not proof of stored state.
- For agent runs, keep the JSONL step log, the patch file, and the result JSON. Verify the patch file exists and is non-empty only when the stop reason implies edits.
- Proof means the real user path ran. Unit tests with fakes prove harness logic only. Say which path a run proved and which it skipped.

## Cleanup

Cleanup removes instances and scratch state. It never removes evidence.

1. List containers now and diff against the baseline captured at launch.

   ```sh
   docker ps -a --filter name=agent-bench- --format '{{.Names}}' | sort > /tmp/opencode/agent-bench-verification/containers-after.txt
   comm -13 /tmp/opencode/agent-bench-verification/containers-baseline.txt /tmp/opencode/agent-bench-verification/containers-after.txt
   ```

2. Remove only container names printed by that diff, and only when no other benchmark run is active. A running grid creates and destroys its own containers during your window, so its names can appear in the diff. Never kill by process name, and never remove containers that were in the baseline. Grading containers remove themselves on exit. A name left in the diff after your drive finishes and no other run is active came from your drive.

   ```sh
   docker rm -f <name-from-diff>
   ```

3. Delete temp databases, temp run logs, and temp mining dirs created for verification. Keep everything under `/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID/`.

4. Confirm evidence still exists after cleanup.

   ```sh
   ls -la "/tmp/opencode/agent-bench-verification/$VERIFY_RUN_ID"
   ```

## Helpers

This skill ships no helper script. Every drive is a shell command in the feature files, run exactly as written. There is no second harness to reverse engineer.
