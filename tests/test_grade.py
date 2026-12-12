import json
import subprocess
from pathlib import Path

import pytest

from harness import grade
from harness.grade import (
    GradeResult,
    Task,
    grade_task,
    load_task,
    real_fix_diff,
)
from harness.sandbox import CommandResult, SandboxError


def _git(repo, *args):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _ok(stdout="ok"):
    return CommandResult(0, stdout, "", False)


def _fail(stdout="bad"):
    return CommandResult(1, stdout, "", False)


class FakeSandbox:
    results = []
    patch_ok = True
    enter_error = None
    instances = []

    def __init__(self, config):
        self.config = config
        self.events = []
        self.commands = []
        self.copies = []
        self.patches = []
        FakeSandbox.instances.append(self)

    def __enter__(self):
        self.events.append(("enter",))
        if FakeSandbox.enter_error is not None:
            raise FakeSandbox.enter_error
        return self

    def __exit__(self, exc_type, exc, tb):
        self.events.append(("exit",))

    def run(self, command, timeout=None):
        self.events.append(("run", command))
        self.commands.append(command)
        if FakeSandbox.results:
            return FakeSandbox.results.pop(0)
        return _ok()

    def copy_in(self, host_path, container_path):
        content = Path(host_path).read_text()
        self.events.append(("copy", container_path, content))
        self.copies.append((container_path, content))

    def apply_patch(self, diff_text):
        self.events.append(("patch", diff_text))
        self.patches.append(diff_text)
        return FakeSandbox.patch_ok


@pytest.fixture
def fake_sandbox(monkeypatch):
    FakeSandbox.results = []
    FakeSandbox.patch_ok = True
    FakeSandbox.enter_error = None
    FakeSandbox.instances = []
    monkeypatch.setattr(grade, "Sandbox", FakeSandbox)
    return FakeSandbox


@pytest.fixture
def tiny_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "bench@localhost")
    _git(repo, "config", "user.name", "bench")
    (repo / "src").mkdir()
    (repo / "src" / "code.py").write_text("value = 1\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_x.py").write_text("# base tests\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "src" / "code.py").write_text("value = 2  # fixed-src\n")
    (repo / "tests" / "test_x.py").write_text("# fix tests\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "fix")
    fix = _git(repo, "rev-parse", "HEAD")
    return repo, base, fix


def _task(base, fix, **overrides):
    values = {
        "id": "demo__pr-1",
        "repo": "demo/repo",
        "pr_url": "https://example.invalid/pr/1",
        "base_commit": base,
        "fix_commit": fix,
        "merged_at": "2026-01-01T00:00:00Z",
        "issue_text": "demo issue",
        "test_files": ("tests/test_x.py",),
        "fail_to_pass": ("tests/test_x.py::test_new",),
        "pass_to_pass": ("tests/test_x.py::test_old",),
        "test_command": "python -m pytest -q",
        "difficulty_notes": "small",
        "validated": False,
    }
    values.update(overrides)
    return Task(**values)


def test_grade_passed_copies_fix_tests_before_running(
    tiny_repo, fake_sandbox
):
    repo, base, fix = tiny_repo
    fake_sandbox.results = [_ok("new pass"), _ok("old pass")]

    result = grade_task(
        _task(base, fix), repo, image="img:test",
        diff_text="diff --git a/src/code.py b/src/code.py\n",
    )

    assert result.passed
    assert result.reason_code == "passed"
    assert result.fail_to_pass_passed
    assert result.pass_to_pass_passed
    assert "new pass" in result.fail_to_pass_output
    box = fake_sandbox.instances[0]
    assert box.config.image == "img:test"
    assert box.patches == [
        "diff --git a/src/code.py b/src/code.py\n"
    ]
    assert box.copies == [("/app/tests/test_x.py", "# fix tests\n")]
    copy_at = next(
        i for i, event in enumerate(box.events)
        if event[0] == "copy"
    )
    run_at = next(
        i for i, event in enumerate(box.events)
        if event[0] == "run"
    )
    assert copy_at < run_at
    assert box.commands == [
        "python -m pytest -q tests/test_x.py::test_new",
        "python -m pytest -q tests/test_x.py::test_old",
    ]


def test_grade_wrong_behaviour(tiny_repo, fake_sandbox):
    repo, base, fix = tiny_repo
    fake_sandbox.results = [_fail("still broken"), _ok()]

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text="x"
    )

    assert not result.passed
    assert result.reason_code == "wrong_behaviour"
    assert not result.fail_to_pass_passed
    assert result.pass_to_pass_passed
    assert "still broken" in result.fail_to_pass_output


def test_grade_broke_other_tests(tiny_repo, fake_sandbox):
    repo, base, fix = tiny_repo
    fake_sandbox.results = [_ok(), _fail("regression")]

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text="x"
    )

    assert result.reason_code == "broke_other_tests"
    assert result.fail_to_pass_passed
    assert not result.pass_to_pass_passed


def test_grade_patch_failed_to_apply(tiny_repo, fake_sandbox):
    repo, base, fix = tiny_repo
    fake_sandbox.patch_ok = False

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text="bad"
    )

    assert result.reason_code == "patch_failed_to_apply"
    assert not result.passed
    assert fake_sandbox.instances[0].commands == []


def test_grade_timeout(tiny_repo, fake_sandbox):
    repo, base, fix = tiny_repo
    fake_sandbox.results = [CommandResult(None, "part", "", True)]

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text="x"
    )

    assert result.reason_code == "timeout"
    assert not result.passed
    assert result.fail_to_pass_output == "part"


def test_grade_no_patch_never_starts_sandbox(
    tiny_repo, fake_sandbox
):
    repo, base, fix = tiny_repo

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text=""
    )

    assert result.reason_code == "no_patch"
    assert fake_sandbox.instances == []


def test_grade_sandbox_error_maps_to_error(tiny_repo, fake_sandbox):
    repo, base, fix = tiny_repo
    fake_sandbox.enter_error = SandboxError("docker missing")

    result = grade_task(
        _task(base, fix), repo, image="img:test", diff_text="x"
    )

    assert result.reason_code == "error"
    assert "docker missing" in result.fail_to_pass_output


def test_grade_extraction_failure_maps_to_error(
    tiny_repo, fake_sandbox
):
    repo, base, fix = tiny_repo
    task = _task(base, "0" * 40)

    result = grade_task(task, repo, image="img:test", diff_text="x")

    assert result.reason_code == "error"
    assert fake_sandbox.instances == []


def test_real_fix_diff_excludes_test_files(tiny_repo):
    repo, base, fix = tiny_repo

    diff = real_fix_diff(_task(base, fix), repo)

    assert "fixed-src" in diff
    assert "tests/test_x.py" not in diff
    assert "fix tests" not in diff


def test_load_task_converts_lists_to_tuples(tmp_path):
    data = {
        "id": "demo__pr-1",
        "repo": "demo/repo",
        "pr_url": "https://example.invalid/pr/1",
        "base_commit": "b" * 40,
        "fix_commit": "f" * 40,
        "merged_at": "2026-01-01T00:00:00Z",
        "issue_text": "demo",
        "test_files": ["tests/test_x.py"],
        "fail_to_pass": ["tests/test_x.py::test_new"],
        "pass_to_pass": ["tests/test_x.py::test_old"],
        "test_command": "python -m pytest -q",
        "difficulty_notes": "small",
        "validated": True,
    }
    path = tmp_path / "task.json"
    path.write_text(json.dumps(data))

    task = load_task(path)

    assert task.test_files == ("tests/test_x.py",)
    assert task.fail_to_pass == ("tests/test_x.py::test_new",)
    assert task.validated is True


def test_load_task_missing_fields_names_them(tmp_path):
    path = tmp_path / "task.json"
    path.write_text(json.dumps({"id": "demo", "repo": "demo/repo"}))

    with pytest.raises(ValueError) as caught:
        load_task(path)

    message = str(caught.value)
    assert "pr_url" in message
    assert "validated" in message
    assert "fail_to_pass" in message


def test_grade_result_fields():
    result = GradeResult(True, "passed", True, True, "a", "b")
    assert result.passed
    assert result.reason_code == "passed"
