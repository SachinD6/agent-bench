import argparse
import asyncio
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from harness.grade import Task, grade_task, load_task
from harness.models import (
    BudgetExceededError,
    BudgetTracker,
    ModelResponse,
    Settings,
    ToolCall,
    call_model,
)
from harness.sandbox import Sandbox, SandboxConfig

MAX_TOOL_RESULT_CHARS = 12000
DEFAULT_READ_LIMIT = 400
MAX_READ_LIMIT = 2000
DIFF_COMMAND = "git add -A && git diff --cached"

SYSTEM_PROMPT = """You are a coding agent working in a repository at /app.
There is no network access. All file paths are relative to /app
unless they start with /app/.

Tools:
- read_file(path, offset, limit): read a text file. offset is a
  1-based start line and limit is the max lines shown (default
  400, max 2000).
- edit_file(path, old_text, new_text): replace old_text with
  new_text. old_text must occur exactly once in the file, and
  the match is exact.
- run_command(command): run a shell command in /app to explore
  the repo and run tests.
- submit(summary): finish the task with a summary of the change.

Run commands to explore and to test your change. Do not edit
test files, because grading restores them. Submit when done."""


@dataclass(frozen=True)
class AgentConfig:
    model: str
    max_steps: int = 25
    timeout_seconds: float = 900
    command_timeout: int = 120
    session_id: str = "agent-bench"
    temperature: float = 0.7
    seed: int | None = None


@dataclass(frozen=True)
class StepRecord:
    step: int
    model: str
    tool_name: str | None
    tool_args: str
    tool_result: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    billed_usd: float
    allowance_usd: float
    latency_ms: float
    finish_reason: str | None
    error: str | None


@dataclass(frozen=True)
class AgentResult:
    diff: str
    submitted: bool
    stop_reason: str
    steps_used: int
    model: str


def _tool(name, description, properties, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": (
                    list(properties) if required is None else list(required)
                ),
            },
        },
    }


TOOL_DEFINITIONS = [
    _tool(
        "read_file",
        "Read a text file in /app. Offset and limit page long files.",
        {
            "path": {"type": "string", "description": "File path"},
            "offset": {
                "type": "integer",
                "description": "1-based first line, default 1",
            },
            "limit": {
                "type": "integer",
                "description": "Max lines, default 400, max 2000",
            },
        },
        required=("path",),
    ),
    _tool(
        "edit_file",
        "Replace exactly one occurrence of old_text in a file.",
        {
            "path": {"type": "string", "description": "File path"},
            "old_text": {
                "type": "string",
                "description": "Exact text to replace, occurring once",
            },
            "new_text": {
                "type": "string",
                "description": "Replacement text",
            },
        },
    ),
    _tool(
        "run_command",
        "Run a shell command in /app.",
        {"command": {"type": "string", "description": "Shell command"}},
    ),
    _tool(
        "submit",
        "Finish the task with a summary.",
        {"summary": {"type": "string", "description": "Summary"}},
    ),
]


def write_step_log(path, record: StepRecord) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(record)) + "\n")


def _truncate(text: str, *, tail_aware: bool = False) -> str:
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    if not tail_aware:
        return text[:MAX_TOOL_RESULT_CHARS]
    # Command output carries the failure summary at the end, so keep both ends.
    half = MAX_TOOL_RESULT_CHARS // 2
    skipped = len(text) - 2 * half
    return (
        f"{text[:half]}"
        f"\n...[{skipped} characters truncated]...\n"
        f"{text[-half:]}"
    )


def _normalize_path(raw: Any) -> str:
    if not isinstance(raw, str) or not raw:
        raise ValueError("path must be a non-empty string")
    path = raw
    if path.startswith("/app/"):
        path = path[len("/app/") :]
    elif path.startswith("/"):
        raise ValueError(f"path {raw!r} is outside /app")
    while path.startswith("./"):
        path = path[2:]
    if not path or path == ".":
        raise ValueError(f"path {raw!r} is not a file in /app")
    if ".." in PurePosixPath(path).parts:
        raise ValueError(f"path {raw!r} must not contain '..'")
    return path


def _read_file(sandbox, args: Mapping[str, Any]) -> str:
    try:
        path = _normalize_path(args.get("path"))
    except ValueError as exc:
        return f"Error: {exc}"
    offset = args.get("offset", 1)
    limit = args.get("limit", DEFAULT_READ_LIMIT)
    for name, value in (("offset", offset), ("limit", limit)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return f"Error: read_file {name} must be a positive integer."
    limit = min(limit, MAX_READ_LIMIT)
    try:
        text = sandbox.read_text(f"/app/{path}")
    except Exception as exc:
        return f"Error reading {path}: {exc}"
    lines = text.splitlines(keepends=True)
    total = len(lines)
    start = offset - 1
    end = min(start + limit, total)
    chunk = "".join(lines[start:end])
    if start > 0 or end < total:
        if chunk and not chunk.endswith("\n"):
            chunk += "\n"
        chunk += f"[showing lines {offset}-{end} of {total}]"
    return _truncate(chunk)


def _edit_file(sandbox, args: Mapping[str, Any]) -> str:
    try:
        path = _normalize_path(args.get("path"))
    except ValueError as exc:
        return f"Error: {exc}"
    old_text = args.get("old_text")
    new_text = args.get("new_text")
    if not isinstance(old_text, str) or not isinstance(new_text, str):
        return "Error: edit_file requires string old_text and new_text."
    try:
        text = sandbox.read_text(f"/app/{path}")
    except Exception as exc:
        return f"Error reading {path}: {exc}"
    count = text.count(old_text)
    if count != 1:
        return (
            f"Error: old_text occurs {count} times in {path}, "
            "expected exactly once. No changes made."
        )
    try:
        sandbox.write_text(f"/app/{path}", text.replace(old_text, new_text, 1))
    except Exception as exc:
        return f"Error writing {path}: {exc}"
    return f"Edited {path}."


def _run_command(sandbox, args: Mapping[str, Any], timeout: int) -> str:
    command = args.get("command")
    if not isinstance(command, str) or not command:
        return "Error: run_command requires a non-empty command string."
    try:
        result = sandbox.run(command, timeout=timeout)
    except Exception as exc:
        return f"Error running command: {exc}"
    if result.timed_out:
        return f"Error: command timed out after {timeout} seconds."
    return f"{result.stdout}{result.stderr}"


def execute_tool(
    sandbox,
    tool_name: str,
    args: Mapping[str, Any],
    *,
    command_timeout: int = 120,
) -> str:
    if tool_name == "read_file":
        return _read_file(sandbox, args)
    if tool_name == "edit_file":
        return _edit_file(sandbox, args)
    if tool_name == "run_command":
        return _run_command(sandbox, args, command_timeout)
    return f"Error: unknown tool {tool_name!r}"


def _record(
    step: int,
    config: AgentConfig,
    *,
    response: ModelResponse | None = None,
    tool_name: str | None = None,
    tool_args: str = "",
    tool_result: str = "",
    error: str | None = None,
) -> StepRecord:
    return StepRecord(
        step=step,
        model=response.model if response else config.model,
        tool_name=tool_name,
        tool_args=tool_args,
        tool_result=tool_result,
        prompt_tokens=response.prompt_tokens if response else 0,
        completion_tokens=response.completion_tokens if response else 0,
        cost_usd=response.cost_usd if response else 0.0,
        billed_usd=response.billed_usd if response else 0.0,
        allowance_usd=response.allowance_usd if response else 0.0,
        latency_ms=response.latency_ms if response else 0.0,
        finish_reason=response.finish_reason if response else None,
        error=error,
    )


def _log(log_sink, record: StepRecord) -> None:
    if log_sink is not None:
        log_sink(record)


def _assistant_message(response: ModelResponse, tool_call: ToolCall | None):
    message: dict[str, Any] = {"role": "assistant", "content": response.text}
    if tool_call is not None:
        message["tool_calls"] = [
            {
                "id": tool_call.id,
                "type": "function",
                "function": {
                    "name": tool_call.name,
                    "arguments": tool_call.arguments,
                },
            }
        ]
    return message


def _tool_message(tool_call: ToolCall, content: str):
    return {
        "role": "tool",
        "tool_call_id": tool_call.id,
        "content": content,
    }


def _parse_tool_args(tool_call: ToolCall):
    try:
        parsed = json.loads(tool_call.arguments)
    except (TypeError, ValueError) as exc:
        error = (
            f"Error: invalid JSON arguments for "
            f"{tool_call.name}: {exc}"
        )
        return None, error
    if not isinstance(parsed, dict):
        return None, (
            f"Error: arguments for {tool_call.name} "
            "must be a JSON object."
        )
    return parsed, None


def _submit_summary(args: Mapping[str, Any]) -> str:
    summary = args.get("summary", "")
    return summary if isinstance(summary, str) else str(summary)


async def _execute(sandbox, tool_name: str, args, timeout: int) -> str:
    try:
        return await asyncio.to_thread(
            execute_tool,
            sandbox,
            tool_name,
            args,
            command_timeout=timeout,
        )
    except Exception as exc:
        return f"Error executing {tool_name}: {exc}"


def _command_timeout(config: AgentConfig, started: float) -> int:
    remaining = config.timeout_seconds - (time.monotonic() - started)
    return min(config.command_timeout, max(1, int(remaining)))


def _extract_diff(sandbox) -> str:
    try:
        result = sandbox.run(DIFF_COMMAND)
    except Exception:
        return ""
    if result.timed_out or not result.ok:
        return ""
    return result.stdout


async def run_agent(
    task: Task,
    *,
    sandbox: Sandbox,
    tracker: BudgetTracker,
    settings: Settings | None = None,
    config: AgentConfig,
    model_fn=call_model,
    log_sink: Callable[[StepRecord], None] | None = None,
) -> AgentResult:
    started = time.monotonic()
    user_message = (
        f"{task.issue_text}\n\n"
        f"Step budget: {config.max_steps} steps."
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]
    steps_used = 0
    submitted = False
    stop_reason = "max_steps"
    for step in range(1, config.max_steps + 1):
        if time.monotonic() - started > config.timeout_seconds:
            stop_reason = "timeout"
            break
        try:
            response = await model_fn(
                config.model,
                messages,
                tracker=tracker,
                settings=settings,
                tools=TOOL_DEFINITIONS,
                session_id=config.session_id,
                temperature=config.temperature,
                seed=config.seed,
            )
        except BudgetExceededError as exc:
            _log(log_sink, _record(step, config, error=str(exc)))
            steps_used = step
            stop_reason = "budget_exceeded"
            break
        except Exception as exc:
            _log(log_sink, _record(step, config, error=str(exc)))
            steps_used = step
            stop_reason = "error"
            break
        tool_call = response.tool_calls[0] if response.tool_calls else None
        messages.append(_assistant_message(response, tool_call))
        if tool_call is None:
            _log(log_sink, _record(step, config, response=response))
            steps_used = step
            stop_reason = "no_tool_call"
            break
        parsed, parse_error = _parse_tool_args(tool_call)
        if parse_error is not None:
            tool_result = _truncate(parse_error)
            messages.append(_tool_message(tool_call, tool_result))
            _log(
                log_sink,
                _record(
                    step,
                    config,
                    response=response,
                    tool_name=tool_call.name,
                    tool_args=tool_call.arguments,
                    tool_result=tool_result,
                ),
            )
            steps_used = step
            continue
        if tool_call.name == "submit":
            tool_result = _truncate(_submit_summary(parsed))
            _log(
                log_sink,
                _record(
                    step,
                    config,
                    response=response,
                    tool_name=tool_call.name,
                    tool_args=tool_call.arguments,
                    tool_result=tool_result,
                ),
            )
            steps_used = step
            submitted = True
            stop_reason = "submitted"
            break
        raw_result = await _execute(
            sandbox,
            tool_call.name,
            parsed,
            _command_timeout(config, started),
        )
        tool_result = _truncate(
            raw_result, tail_aware=tool_call.name == "run_command"
        )
        messages.append(_tool_message(tool_call, tool_result))
        _log(
            log_sink,
            _record(
                step,
                config,
                response=response,
                tool_name=tool_call.name,
                tool_args=tool_call.arguments,
                tool_result=tool_result,
            ),
        )
        steps_used = step
    diff = await asyncio.to_thread(_extract_diff, sandbox)
    return AgentResult(
        diff=diff,
        submitted=submitted,
        stop_reason=stop_reason,
        steps_used=steps_used,
        model=config.model,
    )


def _load_dotenv(path=Path(".env")) -> None:
    env_path = Path(path)
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        stripped = stripped.removeprefix("export ")
        if "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        # Project .env wins over inherited shell keys. A same-named inherited
        # key from another workspace would silently bill the wrong account.
        os.environ[key.strip()] = value


def _sanitize_model(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", model)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="harness.agent")
    parser.add_argument("task")
    parser.add_argument("--model", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--repo-dir", required=True)
    parser.add_argument("--runs-dir", default="results")
    parser.add_argument("--max-steps", type=int, default=25)
    parser.add_argument("--run-budget-usd", type=float, default=1.0)
    parser.add_argument("--timeout-seconds", type=float, default=900)
    parser.add_argument("--command-timeout", type=int, default=120)
    args = parser.parse_args(argv)

    _load_dotenv()
    task = load_task(args.task)
    settings = Settings.from_env()
    tracker = BudgetTracker(
        cap_usd=min(settings.budget_usd, args.run_budget_usd)
    )
    run_id = (
        f"{task.id}--{_sanitize_model(args.model)}"
        f"--{uuid.uuid4().hex[:8]}"
    )
    runs_dir = Path(args.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    log_path = runs_dir / f"{run_id}.jsonl"
    records: list[StepRecord] = []

    def log_sink(record: StepRecord) -> None:
        records.append(record)
        write_step_log(log_path, record)

    config = AgentConfig(
        model=args.model,
        max_steps=args.max_steps,
        timeout_seconds=args.timeout_seconds,
        command_timeout=args.command_timeout,
        session_id=run_id,
    )
    sandbox_config = SandboxConfig(
        image=args.image, command_timeout=args.command_timeout
    )
    with Sandbox(sandbox_config) as sandbox:
        result = asyncio.run(
            run_agent(
                task,
                sandbox=sandbox,
                tracker=tracker,
                settings=settings,
                config=config,
                log_sink=log_sink,
            )
        )
    patch_path = runs_dir / f"{run_id}.patch"
    patch_path.write_text(result.diff, encoding="utf-8")
    grade = grade_task(
        task, args.repo_dir, image=args.image, diff_text=result.diff
    )
    result_path = runs_dir / f"{run_id}-result.json"
    payload = {
        "submitted": result.submitted,
        "stop_reason": result.stop_reason,
        "steps_used": result.steps_used,
        "model": result.model,
        "grade": asdict(grade),
    }
    result_path.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "run_id": run_id,
        "model": result.model,
        "submitted": result.submitted,
        "stop_reason": result.stop_reason,
        "steps_used": result.steps_used,
        "prompt_tokens": sum(r.prompt_tokens for r in records),
        "completion_tokens": sum(r.completion_tokens for r in records),
        "cost_usd": sum(r.cost_usd for r in records),
        "billed_usd": sum(r.billed_usd for r in records),
        "allowance_usd": sum(r.allowance_usd for r in records),
        "grade": {
            "passed": grade.passed,
            "reason_code": grade.reason_code,
            "fail_to_pass_passed": grade.fail_to_pass_passed,
            "pass_to_pass_passed": grade.pass_to_pass_passed,
        },
        "log_file": str(log_path),
        "patch_file": str(patch_path),
        "result_file": str(result_path),
    }
    print(json.dumps(summary))
    return 0 if result.submitted else 1


if __name__ == "__main__":
    raise SystemExit(main())
