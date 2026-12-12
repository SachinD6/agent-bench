import base64
import subprocess
from pathlib import Path

import pytest

from harness import sandbox
from harness.sandbox import (
    CommandResult,
    Sandbox,
    SandboxConfig,
    SandboxError,
)


def _done(args, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(
        args, returncode, stdout=stdout, stderr=stderr
    )


def _install(monkeypatch, handler):
    calls = []

    def fake_run(args, **kwargs):
        calls.append((list(args), kwargs))
        return handler(args, kwargs)

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    return calls


def _config(**overrides):
    values = {"image": "agent-bench-click:test", "run_id": "abc123"}
    values.update(overrides)
    return SandboxConfig(**values)


def test_config_defaults():
    first = SandboxConfig(image="img")
    second = SandboxConfig(image="img")
    assert first.network == "none"
    assert first.cpus == "2"
    assert first.memory == "1g"
    assert first.command_timeout == 300
    assert first.run_id
    assert first.run_id != second.run_id


def test_command_result_ok():
    assert CommandResult(0, "", "", False).ok
    assert not CommandResult(1, "", "", False).ok
    assert not CommandResult(0, "", "", True).ok
    assert not CommandResult(None, "", "", True).ok


def test_enter_starts_container_with_limits(monkeypatch):
    calls = _install(monkeypatch, lambda a, k: _done(a))

    with Sandbox(_config()) as box:
        assert box.container_name == "agent-bench-abc123"

    start = calls[0][0]
    assert start[:2] == ["docker", "run"]
    assert "-d" in start
    assert start[start.index("--name") + 1] == "agent-bench-abc123"
    assert start[start.index("--network") + 1] == "none"
    assert start[start.index("--cpus") + 1] == "2"
    assert start[start.index("--memory") + 1] == "1g"
    assert start[start.index("--workdir") + 1] == "/app"
    assert "agent-bench-click:test" in start
    assert start[-2:] == ["sleep", "infinity"]
    assert calls[-1][0] == [
        "docker", "rm", "-f", "agent-bench-abc123"
    ]


def test_enter_failure_raises_sandbox_error(monkeypatch):
    _install(
        monkeypatch,
        lambda a, k: _done(a, returncode=1, stderr="no such image"),
    )
    with pytest.raises(SandboxError, match="no such image"):
        with Sandbox(_config()):
            pass


def test_run_execs_in_app_and_returns_result(monkeypatch):
    def handler(args, kwargs):
        if args[1] == "run":
            return _done(args)
        return _done(args, stdout="hello\n")

    calls = _install(monkeypatch, handler)
    with Sandbox(_config(command_timeout=7)) as box:
        result = box.run("echo hello")

    assert result.ok
    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    exec_call = calls[1]
    args, kwargs = exec_call
    assert args[:2] == ["docker", "exec"]
    assert args[args.index("-w") + 1] == "/app"
    assert "agent-bench-abc123" in args
    assert args[-3:] == ["sh", "-lc", "echo hello"]
    assert kwargs["timeout"] == 7
    assert kwargs["text"] is True


def test_run_timeout_returns_timed_out_result(monkeypatch):
    def handler(args, kwargs):
        if args[1] == "run":
            return _done(args)
        raise subprocess.TimeoutExpired(
            args, kwargs.get("timeout"),
            output="partial", stderr="slow",
        )

    _install(monkeypatch, handler)
    with Sandbox(_config()) as box:
        result = box.run("sleep 99", timeout=3)

    assert result.timed_out
    assert not result.ok
    assert result.exit_code is None
    assert result.stdout == "partial"
    assert result.stderr == "slow"


def test_copy_in_makes_parent_dir_then_copies(monkeypatch):
    calls = _install(monkeypatch, lambda a, k: _done(a))

    with Sandbox(_config()) as box:
        box.copy_in("/tmp/host_test.py", "/app/tests/test_thing.py")

    kinds = [args[1] for args, _ in calls]
    assert kinds == ["run", "exec", "cp", "rm"]
    mkdir_cmd = calls[1][0][-1]
    assert mkdir_cmd == "mkdir -p /app/tests"
    cp_args = calls[2][0]
    assert cp_args[:2] == ["docker", "cp"]
    assert cp_args[2] == "/tmp/host_test.py"
    assert cp_args[3] == "agent-bench-abc123:/app/tests/test_thing.py"


def test_apply_patch_runs_git_apply_and_reports_failure(monkeypatch):
    captured = {}

    def handler(args, kwargs):
        if args[1] == "cp":
            captured["content"] = Path(args[2]).read_text()
            return _done(args)
        if any("git apply" in part for part in args):
            return _done(args, returncode=1, stderr="corrupt")
        return _done(args)

    _install(monkeypatch, handler)
    diff = "diff --git a/src/x.py b/src/x.py\n"
    with Sandbox(_config()) as box:
        applied = box.apply_patch(diff)

    assert applied is False
    assert captured["content"] == diff


def test_apply_patch_success(monkeypatch):
    calls = _install(monkeypatch, lambda a, k: _done(a))
    with Sandbox(_config()) as box:
        assert box.apply_patch("diff --git a/x b/x\n") is True
    apply_calls = [
        args for args, _ in calls
        if any("git apply" in part for part in args)
    ]
    assert apply_calls[0][-1] == (
        "git apply --whitespace=nowarn /tmp/agent.patch"
    )


def test_read_text_decodes_base64_output(monkeypatch):
    encoded = base64.b64encode("hello\n".encode()).decode()
    calls = []

    def handler(args, kwargs):
        calls.append(args)
        if args[1] == "run":
            return _done(args)
        return _done(args, stdout=encoded)

    _install(monkeypatch, handler)
    with Sandbox(_config()) as box:
        assert box.read_text("/app/a b.txt") == "hello\n"

    exec_cmd = calls[1][-1]
    assert exec_cmd == "base64 -w0 -- '/app/a b.txt'"


def test_read_text_failure_and_timeout_raise(monkeypatch):
    _install(
        monkeypatch,
        lambda a, k: _done(a) if a[1] == "run"
        else _done(a, returncode=1, stderr="no file"),
    )
    with Sandbox(_config()) as box:
        with pytest.raises(SandboxError, match="no file"):
            box.read_text("/app/missing.txt")

    def timing_out(args, kwargs):
        if args[1] == "run":
            return _done(args)
        raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))

    _install(monkeypatch, timing_out)
    with Sandbox(_config()) as box:
        with pytest.raises(SandboxError, match="timed out"):
            box.read_text("/app/slow.txt")


def test_write_text_copies_temp_file_content(monkeypatch):
    captured = {}

    def handler(args, kwargs):
        if args[1] == "cp":
            captured["content"] = Path(args[2]).read_text()
            captured["dest"] = args[3]
        return _done(args)

    _install(monkeypatch, handler)
    with Sandbox(_config()) as box:
        box.write_text("/app/new.txt", "fresh content")

    assert captured["content"] == "fresh content"
    assert captured["dest"] == "agent-bench-abc123:/app/new.txt"


def test_exit_always_removes_even_on_error(monkeypatch):
    calls = _install(monkeypatch, lambda a, k: _done(a))
    with pytest.raises(RuntimeError, match="boom"):
        with Sandbox(_config()):
            raise RuntimeError("boom")
    assert calls[-1][0] == [
        "docker", "rm", "-f", "agent-bench-abc123"
    ]
