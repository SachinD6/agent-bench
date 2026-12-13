import csv
import io
import json
import sys
from pathlib import Path

from analysis.label import (
    LABELS,
    build_candidate_rows,
    default_labels_csv,
    format_run,
    load_existing_labels,
    main,
    merge_labels,
    pending_rows,
    print_summary,
    walk,
    write_labels_atomic,
)
from analysis.label_failures import LABEL_COLUMNS
from harness.run import init_db


def _row(run_id, model="model-a", task_id="task-a", manual="", steps=3):
    return {
        "run_id": run_id,
        "task_id": task_id,
        "model": model,
        "reason_code": "wrong_behaviour",
        "stop_reason": "submitted",
        "steps": steps,
        "suggested_label": "wrong_file",
        "manual_label": manual,
        "patch_files": "src/app.py",
    }


def _write_csv(path, lists):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(LABEL_COLUMNS)
        writer.writerows(lists)


def _read_dicts(text):
    return list(csv.DictReader(io.StringIO(text)))


def _manual_by_run(rows):
    return {row["run_id"]: row["manual_label"] for row in rows}


def _fake_context(row):
    task = {"issue_text": f"Issue for {row['run_id']}"}
    patch = "diff --git a/src/app.py b/src/app.py\n+fix\n"
    steps = [
        {
            "step": 1,
            "tool_name": "read_file",
            "tool_args": '{"path": "src/app.py"}',
            "tool_result": "code",
        },
        {
            "step": 2,
            "tool_name": "edit_file",
            "tool_args": '{"path": "src/app.py"}',
            "tool_result": "done",
        },
    ]
    return task, patch, steps


def _scripted(inputs, csv_path=None, snapshots=None, eof_at_call=None):
    values = iter(inputs)
    calls = []

    def fake_input(prompt=""):
        calls.append(prompt)
        if snapshots is not None and csv_path is not None:
            target = Path(csv_path)
            snapshots.append(
                target.read_text(encoding="utf-8") if target.is_file() else ""
            )
        if eof_at_call is not None and len(calls) - 1 == eof_at_call:
            raise EOFError
        return next(values)

    fake_input.calls = calls
    return fake_input


def test_pending_skips_labelled_and_preserves_rows_verbatim(tmp_path):
    labelled = [
        "run-a", "task-a", "model-a", "wrong_behaviour", "submitted",
        "3", "right_file_wrong_fix", "gave_up", "src/app.py",
    ]
    orphan = [
        "run-old", "task-z", "model-b", "no_patch", "max_steps",
        "18", "looped", "looped", "",
    ]
    pending = [
        "run-b", "task-a", "model-a", "no_patch", "max_steps",
        "18", "looped", "", "",
    ]
    source = tmp_path / "failure_labels.csv"
    _write_csv(source, [labelled, orphan, pending])

    candidates = [_row("run-a"), _row("run-b")]
    merged = merge_labels(candidates, load_existing_labels(source))

    assert [row["run_id"] for row in pending_rows(merged)] == ["run-b"]
    by_run = {row["run_id"]: row for row in merged}
    assert by_run["run-a"]["manual_label"] == "gave_up"
    assert by_run["run-a"]["suggested_label"] == "right_file_wrong_fix"

    write_labels_atomic(source, merged)
    lines = source.read_text(encoding="utf-8").splitlines()
    assert ",".join(labelled) in lines
    assert ",".join(orphan) in lines
    assert _manual_by_run(_read_dicts(source.read_text())) == {
        "run-a": "gave_up",
        "run-b": "",
        "run-old": "looped",
    }


def test_load_existing_labels_missing_file_returns_empty(tmp_path):
    assert load_existing_labels(tmp_path / "absent.csv") == {}


def test_walk_labels_persists_each_label_and_resumes(tmp_path):
    rows = [_row(f"run-{index}") for index in range(1, 6)]
    labels_csv = tmp_path / "failure_labels.csv"
    write_labels_atomic(labels_csv, rows)
    snapshots = []
    fake_input = _scripted(
        ["1", "", "bogus", "2", "q"],
        csv_path=labels_csv,
        snapshots=snapshots,
    )
    printed = []

    summary = walk(
        rows,
        load_context=_fake_context,
        input_fn=fake_input,
        print_fn=printed.append,
        labels_csv=labels_csv,
    )

    assert summary == {
        "labelled_now": 2,
        "skipped": 1,
        "remaining": 3,
        "quit_early": True,
    }
    assert _manual_by_run(rows) == {
        "run-1": LABELS[0],
        "run-2": "",
        "run-3": LABELS[1],
        "run-4": "",
        "run-5": "",
    }
    at_second_prompt = _manual_by_run(_read_dicts(snapshots[1]))
    assert at_second_prompt["run-1"] == LABELS[0]
    assert "\n".join(printed).count("=== run-3 ===") == 1
    on_disk = _read_dicts(labels_csv.read_text(encoding="utf-8"))
    assert _manual_by_run(on_disk) == _manual_by_run(rows)

    resumed = _read_dicts(labels_csv.read_text(encoding="utf-8"))
    printed_again = []
    fake_again = _scripted(["s", "s", "s"])
    summary_again = walk(
        resumed,
        load_context=_fake_context,
        input_fn=fake_again,
        print_fn=printed_again.append,
        labels_csv=labels_csv,
    )
    joined = "\n".join(printed_again)
    assert summary_again["labelled_now"] == 0
    assert summary_again["skipped"] == 3
    assert len(fake_again.calls) == 3
    assert "=== run-1 ===" not in joined
    assert "=== run-3 ===" not in joined
    assert joined.index("=== run-2 ===") < joined.index("=== run-4 ===")
    assert joined.index("=== run-4 ===") < joined.index("=== run-5 ===")


def test_walk_eof_saves_prior_labels_and_quits(tmp_path):
    rows = [_row(f"run-{index}") for index in range(1, 4)]
    labels_csv = tmp_path / "failure_labels.csv"
    write_labels_atomic(labels_csv, rows)
    fake_input = _scripted(["1"], eof_at_call=1)

    summary = walk(
        rows,
        load_context=_fake_context,
        input_fn=fake_input,
        print_fn=lambda text: None,
        labels_csv=labels_csv,
    )

    assert summary == {
        "labelled_now": 1,
        "skipped": 0,
        "remaining": 2,
        "quit_early": True,
    }
    on_disk = _read_dicts(labels_csv.read_text(encoding="utf-8"))
    assert _manual_by_run(on_disk)["run-1"] == LABELS[0]


def test_format_run_no_patch_truncation_and_header():
    row = _row("run-long")
    row["suggested_label"] = "looped"
    row.update(
        duration_seconds=60.0,
        prompt_tokens=100,
        completion_tokens=20,
        cost_usd=0.01,
    )
    task = {"issue_text": "x" * 1000}
    steps = [
        {
            "step": 1,
            "tool_name": "read_file",
            "tool_args": "a" * 300,
            "tool_result": "b" * 300,
        },
        {
            "step": 2,
            "tool_name": "edit_file",
            "tool_args": '{"path": "src/app.py"}',
            "tool_result": "done",
        },
    ]

    shown = format_run(row, task, "y" * 5000, steps, last_n=1)
    assert "=== run-long ===" in shown
    assert "duration_seconds: 60.0" in shown
    assert "prompt_tokens=100" in shown
    assert "list_cost_usd: 0.01" in shown
    assert "suggested_label: looped (hint only)" in shown
    assert "issue truncated" in shown
    assert "x" * 601 not in shown
    assert "patch truncated" in shown
    assert "y" * 4001 not in shown
    assert "step 1 " not in shown
    assert "step 2 edit_file" in shown

    full = format_run(row, task, "patch", steps, last_n=8)
    assert "a" * 241 not in full
    assert "b" * 241 not in full

    empty = format_run(row, task, "", [], last_n=8)
    assert "no patch" in empty.splitlines()


def test_print_summary_counts_by_model():
    rows = [
        _row("r1", manual="wrong_file"),
        _row("r2", manual="looped"),
        _row("r3"),
        _row("r4", model="model-b", manual="wrong_file"),
        _row("r5", model="model-b"),
        _row("r6", model="model-b"),
    ]
    printed = []

    print_summary(rows, print_fn=printed.append)

    joined = "\n".join(printed)
    assert "model-a: wrong_file=1, looped=1" in joined
    assert "model-a unlabelled: 1" in joined
    assert "model-b: wrong_file=1" in joined
    assert "model-b unlabelled: 2" in joined


def test_default_labels_csv_maps_v2_and_v1_db_names():
    assert default_labels_csv("results/runs-v2.sqlite") == Path(
        "results/analysis-v2/failure_labels.csv"
    )
    assert default_labels_csv(Path("results/runs.sqlite")) == Path(
        "results/analysis/failure_labels.csv"
    )
    assert default_labels_csv("/tmp/v2/runs.sqlite") == Path(
        "results/analysis/failure_labels.csv"
    )


def _write_task(tasks_dir, task_id):
    tasks_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": task_id,
        "repo": "owner/repo",
        "merged_at": "2026-06-01T00:00:00Z",
        "issue_text": "Fix it.",
        "test_files": ["tests/test_a.py"],
    }
    (tasks_dir / f"{task_id}.json").write_text(json.dumps(payload))


def _insert(db, run_id, task_id, model, stop="submitted", status="completed",
            passed=False):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, error, "
        "log_path, patch_path, started_at, finished_at) VALUES "
        "(?, ?, ?, 0, 'cfg', ?, ?, 'wrong_behaviour', ?, 10, 100, 20, "
        "0.01, 0.0, 0.005, NULL, ?, ?, "
        "'2026-06-01T00:00:00+00:00', '2026-06-01T00:01:00+00:00')",
        (
            run_id,
            task_id,
            model,
            status,
            int(passed),
            stop,
            f"{run_id}.jsonl",
            f"{run_id}.patch",
        ),
    )
    db.commit()


def _make_grid(tmp_path):
    tasks_dir = tmp_path / "tasks"
    _write_task(tasks_dir, "task-a")
    _write_task(tasks_dir, "task-b")
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "runs-v2.sqlite"
    db = init_db(db_path)
    _insert(db, "run-pass", "task-a", "model-a", passed=True)
    _insert(db, "run-fail-b", "task-b", "model-a")
    _insert(db, "run-fail-a2", "task-a", "model-b")
    _insert(db, "run-fail-a1", "task-a", "model-a")
    _insert(db, "run-error", "task-a", "model-a", stop="error")
    _insert(db, "run-running", "task-a", "model-a", status="running")
    db.close()
    return db_path, tasks_dir, runs_dir


def test_include_errors_off_excludes_error_rows_and_sorts(tmp_path):
    db_path, tasks_dir, runs_dir = _make_grid(tmp_path)

    rows = build_candidate_rows(db_path, tasks_dir, runs_dir)
    assert [row["run_id"] for row in rows] == [
        "run-fail-a1",
        "run-fail-a2",
        "run-fail-b",
    ]
    assert rows[0]["duration_seconds"] == 60.0
    assert rows[0]["prompt_tokens"] == 100

    with_errors = build_candidate_rows(
        db_path, tasks_dir, runs_dir, include_errors=True
    )
    assert [row["run_id"] for row in with_errors] == [
        "run-error",
        "run-fail-a1",
        "run-fail-a2",
        "run-fail-b",
    ]


def test_main_summary_prints_without_prompting_or_writing(tmp_path, capsys):
    db_path, tasks_dir, runs_dir = _make_grid(tmp_path)
    labels_csv = tmp_path / "failure_labels.csv"
    _write_csv(
        labels_csv,
        [
            [
                "run-fail-a1", "task-a", "model-a", "wrong_behaviour",
                "submitted", "10", "wrong_file", "gave_up", "",
            ]
        ],
    )
    before = labels_csv.read_text(encoding="utf-8")

    result = main(
        [
            "--db", str(db_path),
            "--tasks-dir", str(tasks_dir),
            "--runs-dir", str(runs_dir),
            "--labels-csv", str(labels_csv),
            "--summary",
        ]
    )

    out = capsys.readouterr().out
    assert result == 0
    assert "model-a: gave_up=1" in out
    assert labels_csv.read_text(encoding="utf-8") == before


def test_main_walk_creates_csv_then_resumes_without_reprompt(
    tmp_path, monkeypatch, capsys
):
    db_path, tasks_dir, runs_dir = _make_grid(tmp_path)
    only_db = tmp_path / "only.sqlite"
    db = init_db(only_db)
    _insert(db, "run-fail-a1", "task-a", "model-a")
    db.close()
    (runs_dir / "run-fail-a1.patch").write_text(
        "diff --git a/src/app.py b/src/app.py\n+fix\n"
    )
    step = {
        "step": 1,
        "tool_name": "read_file",
        "tool_args": '{"path": "src/app.py"}',
        "tool_result": "code",
    }
    (runs_dir / "run-fail-a1.jsonl").write_text(json.dumps(step) + "\n")
    labels_csv = tmp_path / "failure_labels.csv"
    argv = [
        "--db", str(only_db),
        "--tasks-dir", str(tasks_dir),
        "--runs-dir", str(runs_dir),
        "--labels-csv", str(labels_csv),
    ]

    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n"))
    assert main(argv) == 0
    first_out = capsys.readouterr().out
    assert "Fix it." in first_out
    assert "step 1 read_file" in first_out
    on_disk = _read_dicts(labels_csv.read_text(encoding="utf-8"))
    assert _manual_by_run(on_disk) == {"run-fail-a1": LABELS[0]}

    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert main(argv) == 0
    second_out = capsys.readouterr().out
    assert "=== run-fail-a1 ===" not in second_out
    assert "model-a: wrong_file=1" in second_out
