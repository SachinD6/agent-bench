import asyncio
import json
import os
from types import SimpleNamespace

from harness.agent import (
    TOOL_DEFINITIONS,
    AgentConfig,
    _load_dotenv,
    execute_tool,
    run_agent,
    write_step_log,
)
from harness.models import (
    BudgetExceededError,
    BudgetTracker,
    ModelResponse,
    ToolCall,
)
from harness.sandbox import CommandResult

def test_load_dotenv_project_file_wins_over_inherited_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("OPENCODE_API_KEY=project-key\n")
    monkeypatch.setenv("OPENCODE_API_KEY", "inherited-key")
    _load_dotenv(env_file)
    assert os.environ["OPENCODE_API_KEY"] == "project-key"


SYNTHETIC_DIFF = "diff --git a/hello.py b/hello.py\n-old\n+new\n"
LS_OUTPUT = "hello.py\n"


class FakeSandbox:
    def __init__(self, files=None):
        self.files = dict(files or {})
        self.commands = []

    def _key(self, container_path):
        return str(container_path).removeprefix("/app/")

    def read_text(self, container_path):
        key = self._key(container_path)
        if key not in self.files:
            raise FileNotFoundError(key)
        return self.files[key]

    def write_text(self, container_path, content):
        self.files[self._key(container_path)] = content

    def run(self, command, timeout=None):
        self.commands.append(command)
        if "git diff --cached" in command:
            return CommandResult(0, SYNTHETIC_DIFF, "", False)
        if command == "ls":
            return CommandResult(0, LS_OUTPUT, "", False)
        return CommandResult(0, f"ran: {command}\n", "", False)


def _response(call_id, name, args, *, prompt=10, completion=5, cost=0.01):
    arguments = args if isinstance(args, str) else json.dumps(args)
    return ModelResponse(
        model="fake-model",
        text="",
        tool_calls=(ToolCall(id=call_id, name=name, arguments=arguments),),
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost_usd=cost,
        billed_usd=cost / 5,
        allowance_usd=cost,
        latency_ms=12.5,
        finish_reason="tool_calls",
    )


class FakeModel:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.calls = []

    async def __call__(
        self,
        model,
        messages,
        *,
        tracker,
        settings,
        tools,
        session_id,
        temperature=None,
        seed=None,
    ):
        self.calls.append(
            {
                "model": model,
                "messages": list(messages),
                "tools": tools,
                "session_id": session_id,
                "temperature": temperature,
                "seed": seed,
            }
        )
        item = self.scripted.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _task():
    return SimpleNamespace(id="task-1", issue_text="Fix the greeting.")


def _config(**overrides):
    values = {"model": "fake-model", "session_id": "test-session"}
    values.update(overrides)
    return AgentConfig(**values)


def _tool_contents(model):
    contents = []
    for call in model.calls:
        for message in call["messages"]:
            if message.get("role") == "tool":
                contents.append(message["content"])
    return contents


def test_tool_definitions_have_four_tools_with_only_read_file_optionals():
    names = [tool["function"]["name"] for tool in TOOL_DEFINITIONS]
    assert names == ["read_file", "edit_file", "run_command", "submit"]
    for tool in TOOL_DEFINITIONS:
        assert tool["type"] == "function"
        params = tool["function"]["parameters"]
        assert params["type"] == "object"
        if tool["function"]["name"] == "read_file":
            assert params["required"] == ["path"]
            assert set(params["properties"]) == {"path", "offset", "limit"}
        else:
            assert params["required"] == list(params["properties"])


def test_run_agent_reads_edits_and_submits():
    sandbox = FakeSandbox({"hello.py": "print('old')\n"})
    model = FakeModel(
        [
            _response(
                "call_1", "run_command", {"command": "ls"}, prompt=10
            ),
            _response(
                "call_2",
                "edit_file",
                {
                    "path": "hello.py",
                    "old_text": "old",
                    "new_text": "new",
                },
                prompt=20,
                cost=0.02,
            ),
            _response(
                "call_3", "submit", {"summary": "done"}, prompt=30, cost=0.03
            ),
        ]
    )
    records = []

    result = asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
            log_sink=records.append,
        )
    )

    assert result.submitted is True
    assert result.stop_reason == "submitted"
    assert result.steps_used == 3
    assert result.diff == SYNTHETIC_DIFF
    assert sandbox.files["hello.py"] == "print('new')\n"
    contents = _tool_contents(model)
    assert any(LS_OUTPUT.strip() in content for content in contents)
    assert any("Edited hello.py" in content for content in contents)
    assert [record.tool_name for record in records] == [
        "run_command",
        "edit_file",
        "submit",
    ]
    assert [record.prompt_tokens for record in records] == [10, 20, 30]
    assert [record.cost_usd for record in records] == [0.01, 0.02, 0.03]
    second_call = model.calls[1]["messages"]
    assistant = [m for m in second_call if m["role"] == "assistant"][-1]
    assert assistant["tool_calls"][0]["function"]["name"] == "run_command"
    assert assistant["tool_calls"][0]["type"] == "function"
    assert model.calls[0]["tools"] == TOOL_DEFINITIONS
    assert model.calls[0]["session_id"] == "test-session"


def test_agent_passes_temperature_and_seed_to_model():
    model = FakeModel([_response("call_1", "submit", {"summary": "done"})])

    asyncio.run(
        run_agent(
            _task(),
            sandbox=FakeSandbox(),
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(temperature=0.2, seed=11),
            model_fn=model,
        )
    )

    assert model.calls[0]["temperature"] == 0.2
    assert model.calls[0]["seed"] == 11
    assert _config().temperature == 0.7
    assert _config().seed is None


def test_read_file_offset_and_limit_page_lines():
    content = "".join(f"line{index}\n" for index in range(1, 6))
    sandbox = FakeSandbox({"big.txt": content})
    model = FakeModel(
        [
            _response(
                "call_1",
                "read_file",
                {"path": "big.txt", "offset": 2, "limit": 2},
            ),
            _response("call_2", "submit", {"summary": "done"}),
        ]
    )

    asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
        )
    )

    assert _tool_contents(model) == [
        "line2\nline3\n[showing lines 2-3 of 5]"
    ]
    assert execute_tool(sandbox, "read_file", {"path": "big.txt"}) == content


class LongOutputSandbox(FakeSandbox):
    def __init__(self, output):
        super().__init__()
        self.output = output

    def run(self, command, timeout=None):
        if "git diff --cached" in command:
            return super().run(command, timeout)
        return CommandResult(0, self.output, "", False)


def test_run_command_truncation_keeps_head_and_tail():
    output = "HEAD" + "x" * 13000 + "TAIL"
    model = FakeModel(
        [
            _response("call_1", "run_command", {"command": "cat big"}),
            _response("call_2", "submit", {"summary": "done"}),
        ]
    )

    asyncio.run(
        run_agent(
            _task(),
            sandbox=LongOutputSandbox(output),
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
        )
    )

    result = _tool_contents(model)[0]
    assert result.startswith("HEAD")
    assert result.endswith("TAIL")
    assert "...[1008 characters truncated]..." in result
    assert len(result) > 12000


def test_read_file_truncation_keeps_head_only():
    sandbox = FakeSandbox({"huge.txt": "y" * 20000})

    result = execute_tool(sandbox, "read_file", {"path": "huge.txt"})

    assert result == "y" * 12000
    assert "truncated" not in result


def test_edit_missing_old_text_errors_without_writing():
    sandbox = FakeSandbox({"a.txt": "hello\n"})
    model = FakeModel(
        [
            _response(
                "call_1",
                "edit_file",
                {"path": "a.txt", "old_text": "missing", "new_text": "x"},
            ),
            _response("call_2", "submit", {"summary": "gave up"}),
        ]
    )
    records = []

    result = asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
            log_sink=records.append,
        )
    )

    assert result.submitted is True
    assert sandbox.files["a.txt"] == "hello\n"
    contents = _tool_contents(model)
    assert any("occurs 0 times" in content for content in contents)
    assert "occurs 0 times" in records[0].tool_result


def test_budget_exceeded_stops_without_tool_execution():
    sandbox = FakeSandbox({"a.txt": "hello\n"})
    model = FakeModel([BudgetExceededError("cap reached")])
    records = []

    result = asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
            log_sink=records.append,
        )
    )

    assert result.submitted is False
    assert result.stop_reason == "budget_exceeded"
    assert sandbox.files["a.txt"] == "hello\n"
    assert sandbox.commands == ["git add -A && git diff --cached"]
    assert len(records) == 1
    assert records[0].error == "cap reached"
    assert records[0].tool_name is None


def test_invalid_json_args_become_tool_error_and_loop_continues():
    sandbox = FakeSandbox({"a.txt": "hello\n"})
    model = FakeModel(
        [
            _response("call_1", "read_file", "{not json"),
            _response("call_2", "submit", {"summary": "done"}),
        ]
    )

    result = asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
        )
    )

    assert result.submitted is True
    assert any("invalid JSON" in content for content in _tool_contents(model))
    assert sandbox.files["a.txt"] == "hello\n"


def test_path_outside_app_is_rejected():
    sandbox = FakeSandbox({"a.txt": "hello\n"})
    model = FakeModel(
        [
            _response("call_1", "read_file", {"path": "../secret.txt"}),
            _response("call_2", "submit", {"summary": "done"}),
        ]
    )

    result = asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
        )
    )

    assert result.submitted is True
    assert any(".." in content for content in _tool_contents(model))


def test_write_step_log_appends_json_lines(tmp_path):
    sandbox = FakeSandbox({"a.txt": "hello\n"})
    model = FakeModel([_response("call_1", "submit", {"summary": "done"})])
    records = []
    asyncio.run(
        run_agent(
            _task(),
            sandbox=sandbox,
            tracker=BudgetTracker(cap_usd=10.0),
            config=_config(),
            model_fn=model,
            log_sink=records.append,
        )
    )
    path = tmp_path / "nested" / "steps.jsonl"
    write_step_log(path, records[0])
    write_step_log(path, records[0])

    lines = path.read_text().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["tool_name"] == "submit"
    assert first["prompt_tokens"] == 10
