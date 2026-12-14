# V4 scaffold

This document lists what v4 changes against v3. V4 is a new experiment. Its scores do not compare row by row with v1, v2, or v3.

## Sampling

- `call_model` forwards `temperature` and `seed` to LiteLLM. `seed` is sent only when it is not None. Provider support for seed varies, so two providers can treat the same seed differently.
- The temperature default is 0.7 at every layer: `AgentConfig`, `RunConfig`, and the `harness.run` CLI. `--temperature` overrides it.
- Each repeat passes its own `RunSpec.seed` into `AgentConfig`, so seed follows the repeat.
- The `temperature` column is written on every row, including running, completed, error, and skipped_budget rows.

## Read tool

- `read_file` takes optional `offset` (1-based start line) and `limit` (max lines, default 400, capped at 2000).
- A windowed read ends with `[showing lines {start}-{end} of {total}]`. A read that covers the whole file is unchanged.
- The 12000 character cap still applies after slicing, as a backstop. Read results stay head only.

## Command truncation

- `run_command` output over 12000 characters keeps the first 6000 characters, a marker line `...[N characters truncated]...`, and the last 6000 characters. Failure summaries at the end of pytest output survive.
- `read_file`, `edit_file`, `submit`, and parse errors keep head-only truncation.

## Unchanged

- Tools are still `read_file`, `edit_file`, `run_command`, and `submit`. `edit_file` still requires exactly one existing match and has no create-file mode.
- The system prompt changes on one line, the `read_file` signature note. Nothing else in it changes.
- The default step cap stays 18.
- Legacy mode config hashes are byte-identical to v3. Dual mode hashes change because the prompt digest, the tool definition digest, and the temperature value all feed the payload.

## Reading results

Dual-mode rows from v4 carry a new `config_hash`. Query v4 rows by their own hash. Do not merge them with v3 rows under one hash, and do not treat a v4 pass rate as a continuation of a v3 series.
