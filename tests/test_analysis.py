import json
import sqlite3

import pandas as pd
import pytest

from analysis.analyze import (
    contamination_split,
    headline,
    load_runs,
    reason_breakdown,
    summarize_by_model,
    wilson_ci,
)
from analysis.label_failures import (
    build_label_rows,
    patch_files,
    suggested_label,
)
from harness.run import init_db


def _write_task(tasks_dir, task_id, merged_at, test_files):
    tasks_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": task_id,
        "repo": "owner/repo",
        "merged_at": merged_at,
        "test_files": list(test_files),
    }
    (tasks_dir / f"{task_id}.json").write_text(json.dumps(payload))


def _insert(db, run_id, task_id, model, passed, reason, stop, cost):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, error, "
        "log_path, patch_path, started_at, finished_at) VALUES "
        "(?, ?, ?, 0, 'cfg', 'completed', ?, ?, ?, 10, 100, 20, ?, 0.0, ?, "
        "NULL, ?, ?, '2026-06-01T00:00:00+00:00', "
        "'2026-06-01T00:01:00+00:00')",
        (
            run_id,
            task_id,
            model,
            int(passed),
            reason,
            stop,
            cost,
            cost / 2,
            f"{run_id}.jsonl",
            f"{run_id}.patch",
        ),
    )
    db.commit()


@pytest.fixture
def grid(tmp_path):
    tasks_dir = tmp_path / "tasks"
    _write_task(tasks_dir, "task-a", "2026-06-01T00:00:00Z", ["tests/test_a.py"])
    _write_task(tasks_dir, "task-b", "2026-07-01T00:00:00Z", ["tests/test_b.py"])
    db_path = tmp_path / "runs.sqlite"
    db = init_db(db_path)
    _insert(
        db, "run-d1", "task-a", "deepseek-v4.1-flash",
        True, "passed", "submitted", 0.10,
    )
    _insert(
        db, "run-d2", "task-b", "deepseek-v4.1-flash",
        True, "passed", "submitted", 0.10,
    )
    _insert(
        db, "run-z1", "task-a", "model-z",
        False, "wrong_behaviour", "submitted", 0.30,
    )
    _insert(db, "run-z2", "task-b", "model-z", False, "no_patch", "max_steps", 0.30)
    db.close()
    return db_path, tasks_dir, tmp_path / "runs"


def test_wilson_ci_known_values():
    low, high = wilson_ci(12, 30)
    assert low == pytest.approx(0.248, abs=0.02)
    assert high == pytest.approx(0.565, abs=0.02)
    assert wilson_ci(0, 0) == (0.0, 1.0)


def test_load_runs_joins_tasks_and_computes_duration(grid):
    db_path, tasks_dir, _ = grid
    df = load_runs(db_path, tasks_dir)
    assert len(df) == 4
    assert set(df["repo"]) == {"owner/repo"}
    assert set(df["duration_seconds"]) == {60.0}
    assert df["passed"].dtype == bool


def test_summarize_by_model_handles_zero_pass_model(grid):
    db_path, tasks_dir, _ = grid
    by_model = summarize_by_model(load_runs(db_path, tasks_dir))
    by_name = by_model.set_index("model")
    assert by_name.loc["deepseek-v4.1-flash", "pass_rate"] == 1.0
    assert by_name.loc["deepseek-v4.1-flash", "cost_per_solved"] == pytest.approx(0.10)
    assert by_name.loc["model-z", "pass_rate"] == 0.0
    assert pd.isna(by_name.loc["model-z", "cost_per_solved"])
    assert by_model.iloc[0]["model"] == "deepseek-v4.1-flash"


def test_contamination_split_known_and_unknown_cutoffs(grid):
    db_path, tasks_dir, _ = grid
    split = contamination_split(load_runs(db_path, tasks_dir))
    indexed = split.set_index(["model", "bucket"])
    assert indexed.loc[("deepseek-v4.1-flash", "after_cutoff"), "n"] == 2
    assert indexed.loc[("deepseek-v4.1-flash", "after_cutoff"), "passed"] == 2
    assert indexed.loc[("model-z", "unknown_cutoff"), "n"] == 2


def test_suggested_label_rules():
    row = {
        "reason_code": "wrong_behaviour",
        "stop_reason": "submitted",
        "test_files": ("tests/test_a.py",),
    }
    assert (
        suggested_label(row, ("src/app.py", "tests/test_a.py"), {})
        == "edited_tests"
    )
    broke = {**row, "reason_code": "broke_other_tests"}
    assert suggested_label(broke, ("src/app.py",), {}) == "broke_other_tests"
    no_patch = {**row, "reason_code": "no_patch", "stop_reason": "max_steps"}
    assert suggested_label(no_patch, (), {}) == "looped"
    assert (
        suggested_label(no_patch, (), {"edit_file": 2, "run_command": 3})
        == "gave_up"
    )


def test_patch_files_parses_diff_headers(tmp_path):
    patch = tmp_path / "x.patch"
    patch.write_text(
        "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n"
        "+++ b/src/app.py\n@@ -1 +1 @@\n-old\n+new\n"
        "diff --git a/tests/test_a.py b/tests/test_a.py\n"
    )
    assert patch_files(patch) == ("src/app.py", "tests/test_a.py")
    assert patch_files(tmp_path / "missing.patch") == ()


def test_build_label_rows_flags_edited_tests_and_looped(grid):
    db_path, tasks_dir, runs_dir = grid
    runs_dir.mkdir(parents=True, exist_ok=True)
    (runs_dir / "run-z1.patch").write_text(
        "diff --git a/tests/test_a.py b/tests/test_a.py\n"
    )
    (runs_dir / "run-z1.jsonl").write_text(
        json.dumps({"tool_name": "edit_file"}) + "\n"
    )
    built = build_label_rows(db_path, tasks_dir, runs_dir)
    rows = {row["run_id"]: row for row in built}
    assert rows["run-z1"]["suggested_label"] == "edited_tests"
    assert rows["run-z1"]["patch_files"] == "tests/test_a.py"
    assert rows["run-z1"]["manual_label"] == ""
    assert rows["run-z2"]["suggested_label"] == "looped"
    assert "run-d1" not in rows


def test_headline_best_model_tie_breaks_on_cost():
    def row(model, passed, cost):
        return {
            "task_id": "task-a",
            "model": model,
            "status": "completed",
            "passed": passed,
            "cost_usd": cost,
            "billed_usd": 0.0,
            "allowance_usd": cost / 2,
            "steps": 5,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "duration_seconds": 30.0,
        }

    df = pd.DataFrame(
        [
            row("expensive", True, 4.0),
            row("cheap", True, 1.0),
            row("expensive", False, 0.0),
            row("cheap", False, 0.0),
        ]
    )
    by_model = summarize_by_model(df)
    result = headline(df, by_model)
    assert result["best_model"] == "cheap"
    assert result["n_runs"] == 4
    assert result["overall_passed"] == 2
    assert result["overall_pass_rate"] == 0.5
    assert result["generated_at"]


def test_blocked_rows_do_not_change_summary_headline_or_reasons(grid):
    db_path, tasks_dir, _ = grid
    df = load_runs(db_path, tasks_dir)
    base_model = summarize_by_model(df)
    base_headline = headline(df, base_model)
    base_reasons = reason_breakdown(df)

    db = sqlite3.connect(db_path)
    _insert(db, "run-x1", "task-a", "model-z", True, "passed", "error", 0.90)
    _insert(
        db, "run-x2", "task-b", "model-z", False,
        "wrong_behaviour", "error", 0.90,
    )
    db.close()

    with_blocked = load_runs(db_path, tasks_dir)
    assert summarize_by_model(with_blocked).equals(base_model)
    current = headline(with_blocked, summarize_by_model(with_blocked))
    assert {
        key: value
        for key, value in current.items()
        if key != "generated_at"
    } == {
        key: value
        for key, value in base_headline.items()
        if key != "generated_at"
    }
    assert reason_breakdown(with_blocked).equals(base_reasons)


def test_build_label_rows_skips_blocked_rows(grid):
    db_path, tasks_dir, runs_dir = grid
    db = sqlite3.connect(db_path)
    _insert(
        db, "run-x1", "task-a", "model-z", False, "no_patch", "error", 0.90
    )
    db.close()

    built = build_label_rows(db_path, tasks_dir, runs_dir)
    assert "run-x1" not in {row["run_id"] for row in built}
