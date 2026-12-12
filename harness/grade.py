import argparse
import json
import shlex
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from harness.sandbox import Sandbox, SandboxConfig, SandboxError

TASK_FIELDS = (
    "id",
    "repo",
    "pr_url",
    "base_commit",
    "fix_commit",
    "merged_at",
    "issue_text",
    "test_files",
    "fail_to_pass",
    "pass_to_pass",
    "test_command",
    "difficulty_notes",
    "validated",
)

OUTPUT_TAIL = 4000


@dataclass(frozen=True)
class Task:
    id: str
    repo: str
    pr_url: str
    base_commit: str
    fix_commit: str
    merged_at: str
    issue_text: str
    test_files: tuple[str, ...]
    fail_to_pass: tuple[str, ...]
    pass_to_pass: tuple[str, ...]
    test_command: str
    difficulty_notes: str
    validated: bool


@dataclass(frozen=True)
class GradeResult:
    passed: bool
    reason_code: str
    fail_to_pass_passed: bool
    pass_to_pass_passed: bool
    fail_to_pass_output: str
    pass_to_pass_output: str


def load_task(path) -> Task:
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError("task file must contain a JSON object")
    missing = [name for name in TASK_FIELDS if name not in data]
    if missing:
        raise ValueError(
            "missing task fields: " + ", ".join(missing)
        )
    return Task(
        id=data["id"],
        repo=data["repo"],
        pr_url=data["pr_url"],
        base_commit=data["base_commit"],
        fix_commit=data["fix_commit"],
        merged_at=data["merged_at"],
        issue_text=data["issue_text"],
        test_files=tuple(data["test_files"]),
        fail_to_pass=tuple(data["fail_to_pass"]),
        pass_to_pass=tuple(data["pass_to_pass"]),
        test_command=data["test_command"],
        difficulty_notes=data["difficulty_notes"],
        validated=bool(data["validated"]),
    )


def _tail(text: str) -> str:
    return text[-OUTPUT_TAIL:] if len(text) > OUTPUT_TAIL else text


def _result(
    reason: str,
    fail_ok: bool,
    pass_ok: bool,
    fail_out: str = "",
    pass_out: str = "",
) -> GradeResult:
    return GradeResult(
        passed=reason == "passed",
        reason_code=reason,
        fail_to_pass_passed=fail_ok,
        pass_to_pass_passed=pass_ok,
        fail_to_pass_output=_tail(fail_out),
        pass_to_pass_output=_tail(pass_out),
    )


def _output(result) -> str:
    return (result.stdout or "") + (result.stderr or "")


def real_fix_diff(task: Task, repo_dir) -> str:
    args = [
        "git",
        "-C",
        str(repo_dir),
        "diff",
        task.base_commit,
        task.fix_commit,
        "--",
        ".",
    ]
    args += [f":(exclude){path}" for path in task.test_files]
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(
            f"git diff failed: {(done.stderr or '').strip()}"
        )
    return done.stdout


def _extract_test_files(
    task: Task, repo_dir, dest: Path
) -> dict[str, Path]:
    extracted: dict[str, Path] = {}
    for path in task.test_files:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(repo_dir),
                "show",
                f"{task.fix_commit}:{path}",
            ],
            capture_output=True,
            text=True,
        )
        if done.returncode != 0:
            raise RuntimeError(
                f"git show failed for {path}: "
                f"{(done.stderr or '').strip()}"
            )
        host_path = dest / path
        host_path.parent.mkdir(parents=True, exist_ok=True)
        host_path.write_text(done.stdout)
        extracted[path] = host_path
    return extracted


def _group_command(task: Task, ids: tuple[str, ...]) -> str:
    if not ids:
        return task.test_command
    quoted = " ".join(shlex.quote(item) for item in ids)
    return f"{task.test_command} {quoted}"


def _grade_in_sandbox(
    sandbox, task: Task, extracted: dict[str, Path], diff_text, timeout
) -> GradeResult:
    if diff_text:
        if not sandbox.apply_patch(diff_text):
            return _result("patch_failed_to_apply", False, False)
    for path, host_path in extracted.items():
        sandbox.copy_in(host_path, f"/app/{path}")
    fail = sandbox.run(_group_command(task, task.fail_to_pass), timeout)
    if fail.timed_out:
        return _result("timeout", False, False, _output(fail))
    passed = sandbox.run(_group_command(task, task.pass_to_pass), timeout)
    if passed.timed_out:
        return _result(
            "timeout", fail.ok, False, _output(fail), _output(passed)
        )
    if not fail.ok:
        return _result(
            "wrong_behaviour", False, passed.ok,
            _output(fail), _output(passed),
        )
    if not passed.ok:
        return _result(
            "broke_other_tests", True, False,
            _output(fail), _output(passed),
        )
    return _result("passed", True, True, _output(fail), _output(passed))


def grade_task(
    task: Task,
    repo_dir,
    *,
    image: str,
    diff_text: str | None = None,
    command_timeout: int = 300,
) -> GradeResult:
    if diff_text == "":
        return _result("no_patch", False, False)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            extracted = _extract_test_files(task, repo_dir, Path(tmp))
            config = SandboxConfig(
                image=image, command_timeout=command_timeout
            )
            with Sandbox(config) as sandbox:
                return _grade_in_sandbox(
                    sandbox, task, extracted, diff_text, command_timeout
                )
    except SandboxError as exc:
        return _result("error", False, False, str(exc))
    except (RuntimeError, OSError) as exc:
        return _result("error", False, False, str(exc))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="harness.grade")
    parser.add_argument("task")
    parser.add_argument("--repo-dir", required=True)
    parser.add_argument("--image", required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--diff-file")
    modes.add_argument("--real-fix", action="store_true")
    modes.add_argument("--unfixed", action="store_true")
    parser.add_argument("--command-timeout", type=int, default=300)
    args = parser.parse_args(argv)

    task = load_task(args.task)
    if args.real_fix:
        diff_text = real_fix_diff(task, args.repo_dir)
    elif args.diff_file:
        diff_text = Path(args.diff_file).read_text()
    else:
        diff_text = None
    result = grade_task(
        task,
        args.repo_dir,
        image=args.image,
        diff_text=diff_text,
        command_timeout=args.command_timeout,
    )
    print(json.dumps(asdict(result)))
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
