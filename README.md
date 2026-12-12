# agent-bench

Phase 1 adds the project foundation and one model wrapper. The wrapper calls
OpenCode Go through LiteLLM, parses the response, and records spend on a
budget tracker. Later phases will add tasks, runners, results, and analysis.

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

## Limitations

Phase 1 covers only the wrapper and its tests. Task loading, agent runs,
result storage, and reporting do not exist yet. The skeleton directories hold
only `.gitkeep` files until later phases fill them. Usage parsing tolerates
missing fields, so a provider response without list cost, billed cost, or
allowance fields records zero cost instead of failing. Parallel in-flight
calls can overshoot the cap slightly
because the check runs before a call and the record runs after it.
