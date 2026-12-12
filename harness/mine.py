import argparse
import ast
import io
import json
import re
import shutil
import subprocess
import tarfile
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from harness.grade import Task, grade_task, real_fix_diff

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUOTA = 11
MAX_FILES = 8
MAX_SOURCE_LINES = 300
MAX_FAIL_TO_PASS = 10
MIN_ISSUE_CHARS = 120
PASS_TO_PASS_LIMIT = 6
BUILD_TIMEOUT = 1800

_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_BLANK_RUN = re.compile(r"\n{3,}")
_CHECKBOX_LINE = re.compile(r"\s*[-*+]\s+\[[ xX]\]")
_BOILERPLATE_LINE = re.compile(
    r"(?i)^\s*(please\s+(describe|provide|fill|complete|add)\b"
    r"|changelog(\s+entry)?\s*:?\s*"
    r"|(description|checklist|issue|problem|summary)\s*:?\s*)$"
)
_NON_BUGFIX_VERBS = (
    "add",
    "implement",
    "introduce",
    "drop",
    "remove",
    "bump",
    "release",
    "refactor",
    "rename",
)
_BROKEN_MARKERS = (
    "error",
    "exception",
    "traceback",
    "crash",
    "broken",
    "fail",
    "bug",
    "regression",
    "incorrect",
    "wrong",
    "invalid",
    "does not work",
    "doesn't work",
    "not working",
    "raises",
    "unexpected",
)
_DOCS_TITLE = re.compile(
    r"\b(docs?|documentation|changelog|typos?|typographical)\b", re.IGNORECASE
)
_FIRST_WORD = re.compile(r"[\s`\"']*([a-z]+)", re.IGNORECASE)
_NON_PACKAGE_DIRS = {"docs", "examples", "scripts", "tools"}


@dataclass(frozen=True)
class Candidate:
    repo: str
    pr_number: int
    title: str
    body: str
    url: str
    merged_at: str
    merge_commit: str
    base_commit: str
    test_files: tuple[str, ...]
    source_files: tuple[str, ...]


def sanitize_issue_text(body, title) -> str:
    text = _HTML_COMMENT.sub("", body or "")
    lines = [
        line.rstrip()
        for line in text.splitlines()
        if not _CHECKBOX_LINE.match(line) and not _BOILERPLATE_LINE.match(line)
    ]
    cleaned = _BLANK_RUN.sub("\n\n", "\n".join(lines)).strip()
    return cleaned if cleaned else (title or "").strip()


def _add_test_function(out, prefix, node) -> None:
    if not node.name.startswith("test"):
        return
    qualified = f"{prefix}.{node.name}" if prefix else node.name
    out[qualified] = (ast.dump(node, include_attributes=False), node.lineno)


def _test_functions(src) -> dict[str, tuple[str, int]]:
    try:
        tree = ast.parse(src or "")
    except SyntaxError:
        return {}
    out: dict[str, tuple[str, int]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _add_test_function(out, "", node)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    _add_test_function(out, node.name, item)
    return out


def changed_test_functions(base_src, fix_src) -> tuple[str, ...]:
    base = _test_functions(base_src)
    changed = []
    for qualified, (dump, _line) in _test_functions(fix_src).items():
        if qualified not in base or base[qualified][0] != dump:
            changed.append(qualified)
    return tuple(changed)


def _node_id(path, qualified) -> str:
    # pytest separates class and method with "::", not ".".
    return f"{path}::{qualified.replace('.', '::')}"


def select_pass_to_pass(base_srcs, fix_srcs, f2p_by_file, limit=6) -> tuple[str, ...]:
    scored = []
    for file_index, (path, fix_src) in enumerate(fix_srcs.items()):
        scored.extend(
            _pass_candidates(path, file_index, base_srcs, fix_src, f2p_by_file)
        )
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return tuple(item[3] for item in scored[:limit])


def _pass_candidates(path, file_index, base_srcs, fix_src, f2p_by_file):
    base = _test_functions(base_srcs.get(path, ""))
    fix = _test_functions(fix_src)
    changed = set(f2p_by_file.get(path, ()))
    changed_lines = [fix[name][1] for name in changed if name in fix]
    scored = []
    for qualified, (dump, line) in fix.items():
        if qualified in changed or qualified not in base:
            continue
        if base[qualified][0] != dump:
            continue
        distance = min((abs(line - other) for other in changed_lines), default=0)
        scored.append((distance, file_index, line, _node_id(path, qualified)))
    return scored


def is_test_file(path) -> bool:
    parts = PurePosixPath(path).parts
    if not parts:
        return False
    if "tests" in parts[:-1]:
        return True
    name = parts[-1]
    return name.endswith(".py") and (
        name.startswith("test_") or name.endswith("_test.py")
    )


def is_source_file(path) -> bool:
    parts = PurePosixPath(path).parts
    if not parts or not parts[-1].endswith(".py") or is_test_file(path):
        return False
    if "src" in parts[:-1] or "lib" in parts[:-1]:
        return True
    return (
        len(parts) >= 2
        and "." not in parts[0]
        and parts[0] not in _NON_PACKAGE_DIRS
    )


def _reports_broken(body) -> bool:
    text = (body or "").lower()
    return any(marker in text for marker in _BROKEN_MARKERS)


def classify_candidate(
    candidate: Candidate, *, total_files=None, changed_source_lines=None
) -> str | None:
    if _DOCS_TITLE.search(candidate.title):
        return "docs_only"
    match = _FIRST_WORD.match(candidate.title)
    first = match.group(1).lower() if match else ""
    if first in _NON_BUGFIX_VERBS and not _reports_broken(candidate.body):
        return "title_not_bugfix"
    if not candidate.source_files or not candidate.test_files:
        return "no_source_or_test_change"
    if len(sanitize_issue_text(candidate.body, candidate.title)) < MIN_ISSUE_CHARS:
        return "unclear_description"
    if total_files is not None and total_files > MAX_FILES:
        return "too_large"
    if changed_source_lines is not None and changed_source_lines > MAX_SOURCE_LINES:
        return "too_large"
    return None


def _run_text(args, timeout=300) -> str:
    done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip()[-500:]
        raise RuntimeError(f"command failed: {args[0]}: {detail}")
    return done.stdout


def _git_text(repo_dir, *args, timeout=300) -> str:
    return _run_text(
        ["git", "-C", str(repo_dir), *args], timeout=timeout
    ).strip()


def _show_file(repo_dir, commit, path) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo_dir), "show", f"{commit}:{path}"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return done.stdout if done.returncode == 0 else ""


def _clone_if_absent(cache_dir, repo, slug) -> Path:
    clone = Path(cache_dir) / slug
    if not clone.is_dir():
        _run_text(
            ["git", "clone", f"https://github.com/{repo}", str(clone)],
            timeout=BUILD_TIMEOUT,
        )
    return clone


def _ensure_commit(clone, sha) -> None:
    done = subprocess.run(
        ["git", "-C", str(clone), "cat-file", "-e", sha],
        capture_output=True,
        timeout=120,
    )
    if done.returncode != 0:
        _git_text(clone, "fetch", "origin", sha, timeout=BUILD_TIMEOUT)


def _base_commit(clone, merge_sha) -> str:
    try:
        parents = _git_text(clone, "show", "-s", "--format=%P", merge_sha)
    except (RuntimeError, subprocess.TimeoutExpired):
        return ""
    parts = parents.split()
    return parts[0] if parts else ""


def _numstat(clone, base, fix) -> tuple[int, int]:
    out = _git_text(clone, "diff", "--numstat", base, fix)
    total = 0
    source_lines = 0
    for line in out.splitlines():
        fields = line.split("\t")
        if len(fields) < 3:
            continue
        total += 1
        path = fields[-1].split(" => ")[-1]
        added = int(fields[0]) if fields[0].isdigit() else 0
        deleted = int(fields[1]) if fields[1].isdigit() else 0
        if is_source_file(path):
            source_lines += added + deleted
    return total, source_lines


def _image_exists(tag) -> bool:
    done = subprocess.run(
        ["docker", "image", "inspect", tag],
        capture_output=True,
        timeout=120,
    )
    return done.returncode == 0


def _extract_snapshot(clone, base, dest) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    done = subprocess.run(
        ["git", "-C", str(clone), "archive", base],
        capture_output=True,
        timeout=300,
    )
    if done.returncode != 0:
        raise RuntimeError("git archive failed for base snapshot")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        archive.extractall(dest, filter="data")


def _ensure_image(cache_dir, slug, clone, base) -> str:
    tag = f"agent-bench-{slug}:{base[:7]}"
    if _image_exists(tag):
        return tag
    dockerfile = ROOT / "images" / slug / "Dockerfile"
    if not dockerfile.is_file():
        raise RuntimeError(f"missing Dockerfile for {slug}")
    snapshot = Path(cache_dir) / f"{slug}-base"
    _extract_snapshot(clone, base, snapshot)
    _run_text(
        ["docker", "build", "-f", str(dockerfile), "-t", tag, str(snapshot)],
        timeout=BUILD_TIMEOUT,
    )
    return tag


def _list_prs(repo, limit) -> list[dict]:
    out = _run_text(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "merged",
            "--limit",
            str(limit),
            "--json",
            "number,title,body,mergedAt,url,mergeCommit,files,labels",
        ],
        timeout=600,
    )
    data = json.loads(out)
    return data if isinstance(data, list) else []


def _candidate_from_pr(repo, pr) -> Candidate:
    paths = [entry.get("path", "") for entry in pr.get("files") or []]
    merge = (pr.get("mergeCommit") or {}).get("oid", "")
    return Candidate(
        repo=repo,
        pr_number=int(pr.get("number") or 0),
        title=pr.get("title") or "",
        body=pr.get("body") or "",
        url=pr.get("url") or "",
        merged_at=pr.get("mergedAt") or "",
        merge_commit=merge,
        base_commit="",
        test_files=tuple(
            path for path in paths if path.endswith(".py") and is_test_file(path)
        ),
        source_files=tuple(path for path in paths if is_source_file(path)),
    )


def _existing_tasks(tasks_dir) -> tuple[set[str], dict[str, int]]:
    ids: set[str] = set()
    counts: dict[str, int] = {}
    for path in sorted(Path(tasks_dir).glob("*.json")):
        ids.add(path.stem)
        slug = path.stem.split("__")[0]
        counts[slug] = counts.get(slug, 0) + 1
    return ids, counts


def _grade_error(result) -> str | None:
    if result.reason_code == "timeout":
        return "timeout"
    if result.reason_code == "error":
        return "error"
    return None


def _validate(task, clone, image, command_timeout) -> str | None:
    try:
        diff = real_fix_diff(task, clone)
    except (RuntimeError, OSError):
        return "error"
    first = grade_task(
        task, clone, image=image, diff_text=None,
        command_timeout=command_timeout,
    )
    if (reason := _grade_error(first)) is not None:
        return reason
    signature = (first.fail_to_pass_passed, first.pass_to_pass_passed)
    if signature != (False, True):
        return "f2p_not_failing" if signature[0] else "p2p_not_passing"
    fixed = grade_task(
        task, clone, image=image, diff_text=diff,
        command_timeout=command_timeout,
    )
    if (reason := _grade_error(fixed)) is not None:
        return reason
    if not fixed.passed:
        return "real_fix_failed"
    return _repeat_unfixed(task, clone, image, command_timeout, signature)


def _repeat_unfixed(task, clone, image, command_timeout, signature) -> str | None:
    for _round in range(2):
        result = grade_task(
            task, clone, image=image, diff_text=None,
            command_timeout=command_timeout,
        )
        if (reason := _grade_error(result)) is not None:
            return reason
        current = (result.fail_to_pass_passed, result.pass_to_pass_passed)
        if current != signature:
            return "flaky"
    return None


def _write_task(task, tasks_dir) -> None:
    directory = Path(tasks_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{task.id}.json"
    path.write_text(json.dumps(asdict(task), indent=2) + "\n")


def _reject(repo, pr_number, reason) -> dict:
    return {"repo": repo, "pr_number": pr_number, "reason": reason}


def _prepare_task(candidate, clone):
    base_srcs = {}
    fix_srcs = {}
    changed_by_file = {}
    for path in candidate.test_files:
        base_srcs[path] = _show_file(clone, candidate.base_commit, path)
        fix_srcs[path] = _show_file(clone, candidate.merge_commit, path)
        changed_by_file[path] = changed_test_functions(
            base_srcs[path], fix_srcs[path]
        )
    return base_srcs, fix_srcs, changed_by_file


def _process_candidate(candidate, clone, cache_dir, slug, tasks_dir, timeout):
    reason = classify_candidate(candidate)
    if reason is not None:
        return "rejected", _reject(candidate.repo, candidate.pr_number, reason)
    candidate, reason = _with_base(candidate, clone)
    if reason is not None:
        return "rejected", _reject(candidate.repo, candidate.pr_number, reason)
    return _process_with_base(candidate, clone, cache_dir, slug, tasks_dir, timeout)


def _with_base(candidate, clone):
    try:
        _ensure_commit(clone, candidate.merge_commit)
        base = _base_commit(clone, candidate.merge_commit)
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return candidate, "error"
    if not base or base == candidate.merge_commit:
        return candidate, "no_base_commit"
    candidate = replace(candidate, base_commit=base)
    try:
        total_files, source_lines = _numstat(
            clone, candidate.base_commit, candidate.merge_commit
        )
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return candidate, "error"
    reason = classify_candidate(
        candidate, total_files=total_files, changed_source_lines=source_lines
    )
    return candidate, reason


def _process_with_base(candidate, clone, cache_dir, slug, tasks_dir, timeout):
    base_srcs, fix_srcs, changed_by_file = _prepare_task(candidate, clone)
    fail_q = [q for path in candidate.test_files for q in changed_by_file[path]]
    if not fail_q:
        return "rejected", _reject(
            candidate.repo, candidate.pr_number, "no_fail_to_pass_candidate"
        )
    if len(fail_q) > MAX_FAIL_TO_PASS:
        return "rejected", _reject(candidate.repo, candidate.pr_number, "too_broad")
    fail_to_pass = tuple(
        _node_id(path, q)
        for path in candidate.test_files
        for q in changed_by_file[path]
    )
    pass_to_pass = select_pass_to_pass(
        base_srcs, fix_srcs, changed_by_file, limit=PASS_TO_PASS_LIMIT
    )
    if not pass_to_pass:
        return "rejected", _reject(
            candidate.repo, candidate.pr_number, "no_pass_to_pass_candidate"
        )
    return _validate_and_write(
        candidate, clone, cache_dir, slug, tasks_dir, timeout,
        fail_to_pass, pass_to_pass,
    )


def _build_task(candidate, slug, fail_to_pass, pass_to_pass) -> Task:
    return Task(
        id=f"{slug}__pr-{candidate.pr_number}",
        repo=candidate.repo,
        pr_url=candidate.url,
        base_commit=candidate.base_commit,
        fix_commit=candidate.merge_commit,
        merged_at=candidate.merged_at,
        issue_text=sanitize_issue_text(candidate.body, candidate.title),
        test_files=candidate.test_files,
        fail_to_pass=fail_to_pass,
        pass_to_pass=pass_to_pass,
        test_command="python -m pytest -q",
        difficulty_notes=(
            f"Mined from PR {candidate.pr_number}: "
            f"{len(candidate.source_files)} source file(s), "
            f"{len(fail_to_pass)} fail-to-pass test(s)."
        ),
        validated=False,
    )


def _validate_and_write(
    candidate, clone, cache_dir, slug, tasks_dir, timeout, fail_to_pass, pass_to_pass
):
    task = _build_task(candidate, slug, fail_to_pass, pass_to_pass)
    try:
        image = _ensure_image(cache_dir, slug, clone, candidate.base_commit)
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return "rejected", _reject(
            candidate.repo, candidate.pr_number, "image_build_failed"
        )
    reason = _validate(task, clone, image, timeout)
    if reason is not None:
        return "rejected", _reject(candidate.repo, candidate.pr_number, reason)
    _write_task(replace(task, validated=True), tasks_dir)
    entry = {
        "task_id": task.id,
        "repo": candidate.repo,
        "pr_number": candidate.pr_number,
        "base_commit": candidate.base_commit,
        "fix_commit": candidate.merge_commit,
    }
    return "accepted", entry


def _write_report(
    path, quotas, accepted, rejected, existing, accepted_counts, rejected_counts
):
    summary = {}
    for repo, quota in quotas.items():
        slug = repo.split("/")[-1]
        done = existing.get(slug, 0) + accepted_counts.get(repo, 0)
        summary[repo] = {
            "quota": quota,
            "existing": existing.get(slug, 0),
            "accepted": accepted_counts.get(repo, 0),
            "rejected": rejected_counts.get(repo, 0),
            "total": done,
        }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "quotas": quotas,
        "accepted": accepted,
        "rejected": rejected,
        "summary": summary,
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n")
    return summary


def _mine_repo(repo, quota, *, args, existing_ids, existing, report_state):
    slug = repo.split("/")[-1]
    clone = _clone_if_absent(args.cache_dir, repo, slug)
    accepted_new = 0
    for pr in _list_prs(repo, args.max_prs):
        if existing.get(slug, 0) + accepted_new >= quota:
            break
        candidate = _candidate_from_pr(repo, pr)
        task_id = f"{slug}__pr-{candidate.pr_number}"
        if task_id in existing_ids:
            continue
        kind, entry = _process_candidate(
            candidate, clone, args.cache_dir, slug, args.tasks_dir,
            args.command_timeout,
        )
        _record(report_state, args, kind, entry)
        if kind == "accepted":
            accepted_new += 1
            existing_ids.add(task_id)
            print(f"accepted {task_id}", flush=True)
        else:
            print(
                f"rejected {repo}#{candidate.pr_number} {entry['reason']}",
                flush=True,
            )
    return accepted_new


def _record(state, args, kind, entry):
    if kind == "accepted":
        state["accepted"].append(entry)
        state["accepted_counts"][entry["repo"]] = (
            state["accepted_counts"].get(entry["repo"], 0) + 1
        )
    else:
        state["rejected"].append(entry)
        state["rejected_counts"][entry["repo"]] = (
            state["rejected_counts"].get(entry["repo"], 0) + 1
        )
    _write_report(
        args.report, state["quotas"], state["accepted"], state["rejected"],
        state["existing"], state["accepted_counts"], state["rejected_counts"],
    )


def _parse_quotas(items, repos) -> dict[str, int]:
    quotas = {repo: DEFAULT_QUOTA for repo in repos}
    for item in items or []:
        repo, separator, number = item.partition("=")
        if not separator or not repo.strip():
            raise ValueError(f"quota must look like owner/name=N: {item}")
        quotas[repo.strip()] = int(number)
    return quotas


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="harness.mine")
    parser.add_argument("--repo", action="append", required=True)
    parser.add_argument("--quota", action="append", default=[])
    parser.add_argument("--max-prs", type=int, default=250)
    parser.add_argument("--cache-dir", default=".cache")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--report", default="results/mining-report.json")
    parser.add_argument("--command-timeout", type=int, default=180)
    args = parser.parse_args(argv)
    quotas = _parse_quotas(args.quota, args.repo)
    existing_ids, existing = _existing_tasks(args.tasks_dir)
    state = {
        "quotas": quotas,
        "accepted": [],
        "rejected": [],
        "accepted_counts": {},
        "rejected_counts": {},
        "existing": existing,
    }
    summary = _write_report(
        args.report, quotas, [], [], existing, {}, {}
    )
    for repo in args.repo:
        _mine_repo(
            repo, quotas[repo], args=args, existing_ids=existing_ids,
            existing=existing, report_state=state,
        )
        summary = _write_report(
            args.report, quotas, state["accepted"], state["rejected"],
            existing, state["accepted_counts"], state["rejected_counts"],
        )
    for repo in args.repo:
        item = summary[repo]
        print(
            f"{repo}: total={item['total']}/{item['quota']} "
            f"accepted={item['accepted']} rejected={item['rejected']}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
