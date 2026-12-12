import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from harness.models import BudgetTracker
from harness.run import (
    RunConfig,
    RunOutcome,
    RunSpec,
    build_specs,
    execute_grid,
    init_db,
)


def _task(task_id, repo):
    return SimpleNamespace(id=task_id, repo=repo)


def _config(**overrides):
    values = {
        "models": ("model-a", "model-b"),
        "seeds": (0,),
        "config_hash": "cfg-test",
    }
    values.update(overrides)
    return RunConfig(**values)


def _outcome(**overrides):
    values = {
        "status": "completed",
        "passed": True,
        "reason_code": "passed",
        "stop_reason": "submitted",
        "steps": 2,
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "cost_usd": 0.01,
        "billed_usd": 0.0,
        "allowance_usd": 0.01,
        "error": None,
        "log_path": "x.jsonl",
        "patch_path": "x.patch",
    }
    values.update(overrides)
    return RunOutcome(**values)


def _specs(count):
    return [
        RunSpec(task_id=f"task-{index}", model="model-a", seed=0)
        for index in range(count)
    ]


def _rows(db):
    return db.execute("SELECT * FROM runs ORDER BY run_id").fetchall()


def _run(specs, *, run_one, tracker, db, config):
    return asyncio.run(
        execute_grid(
            specs, run_one=run_one, tracker=tracker, db=db, config=config
        )
    )


def test_run_id_sanitizes_model():
    spec = RunSpec(task_id="task-1", model="org/model x.y", seed=3)
    assert spec.run_id == "task-1--org-model-x-y--s3"


def test_build_specs_interleaves_repos_with_all_models_per_task():
    tasks = [
        _task("click__pr-2", "pallets/click"),
        _task("click__pr-1", "pallets/click"),
        _task("flask__pr-1", "pallets/flask"),
        _task("werkzeug__pr-2", "pallets/werkzeug"),
        _task("werkzeug__pr-1", "pallets/werkzeug"),
    ]
    specs = build_specs(tasks, ["model-a", "model-b"], [0, 1])
    assert [(s.task_id, s.model, s.seed) for s in specs[:4]] == [
        ("click__pr-1", "model-a", 0),
        ("click__pr-1", "model-a", 1),
        ("click__pr-1", "model-b", 0),
        ("click__pr-1", "model-b", 1),
    ]
    task_order = []
    for spec in specs:
        if spec.task_id not in task_order:
            task_order.append(spec.task_id)
    assert task_order == [
        "click__pr-1",
        "flask__pr-1",
        "werkzeug__pr-1",
        "click__pr-2",
        "werkzeug__pr-2",
    ]
    assert len(specs) == 20
    assert len({s.run_id for s in specs}) == 20


def test_execute_grid_happy_path_writes_completed_rows(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    tracker = BudgetTracker(cap_usd=10.0)
    state = {"current": 0, "max": 0}
    outcomes = {
        "task-0": _outcome(passed=True, reason_code="passed", cost_usd=0.01),
        "task-1": _outcome(
            passed=False, reason_code="wrong_behaviour", cost_usd=0.02
        ),
        "task-2": _outcome(passed=True, reason_code="passed", cost_usd=0.03),
        "task-3": _outcome(
            passed=False, reason_code="no_patch", cost_usd=0.04
        ),
    }

    async def fake(spec):
        state["current"] += 1
        state["max"] = max(state["max"], state["current"])
        await asyncio.sleep(0)
        state["current"] -= 1
        outcome = outcomes[spec.task_id]
        tracker.record(
            cost_usd=outcome.cost_usd,
            billed_usd=outcome.billed_usd,
            allowance_usd=outcome.allowance_usd,
        )
        return outcome

    counts = _run(
        _specs(4),
        run_one=fake,
        tracker=tracker,
        db=db,
        config=_config(concurrency=2),
    )

    assert counts["completed"] == 4
    assert state["max"] <= 2
    rows = {row["task_id"]: row for row in _rows(db)}
    assert rows["task-0"]["passed"] == 1
    assert rows["task-0"]["reason_code"] == "passed"
    assert rows["task-1"]["passed"] == 0
    assert rows["task-1"]["reason_code"] == "wrong_behaviour"
    assert rows["task-1"]["cost_usd"] == pytest.approx(0.02)
    assert rows["task-2"]["prompt_tokens"] == 100
    assert rows["task-3"]["status"] == "completed"
    db.close()


def test_execute_grid_exception_becomes_error_row_and_grid_continues(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    calls = []

    async def fake(spec):
        calls.append(spec.task_id)
        if spec.task_id == "task-1":
            raise RuntimeError("boom " + "x" * 600)
        return _outcome()

    counts = _run(
        _specs(3),
        run_one=fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=_config(concurrency=1),
    )

    assert counts["error"] == 1
    assert counts["completed"] == 2
    assert calls == ["task-0", "task-1", "task-2"]
    rows = {row["task_id"]: row for row in _rows(db)}
    assert rows["task-1"]["status"] == "error"
    assert rows["task-1"]["error"].startswith("boom ")
    assert len(rows["task-1"]["error"]) == 500
    assert rows["task-2"]["status"] == "completed"
    db.close()


def test_execute_grid_resume_skips_completed(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    config = _config(concurrency=2)
    specs = _specs(3)
    calls = []

    async def fake(spec):
        calls.append(spec.task_id)
        return _outcome()

    first = _run(
        specs,
        run_one=fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert first["completed"] == 3
    assert len(calls) == 3

    calls.clear()
    second = _run(
        specs,
        run_one=fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert calls == []
    assert second["skipped_completed"] == 3
    assert second["completed"] == 0
    assert len(_rows(db)) == 3
    db.close()


def test_execute_grid_retries_completed_error_rows(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    config = _config(concurrency=1)
    specs = _specs(1)
    calls = []

    async def flaky(spec):
        calls.append(spec.task_id)
        if len(calls) == 1:
            return _outcome(
                passed=False,
                reason_code="no_patch",
                stop_reason="error",
                steps=1,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                allowance_usd=0.0,
            )
        return _outcome()

    first = _run(
        specs,
        run_one=flaky,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert first["completed"] == 1

    second = _run(
        specs,
        run_one=flaky,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert len(calls) == 2
    assert second["completed"] == 1
    assert second["skipped_completed"] == 0
    assert _rows(db)[0]["stop_reason"] == "submitted"
    db.close()


def test_execute_grid_budget_cap_skips_remaining_specs(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    tracker = BudgetTracker(cap_usd=0.05)
    calls = []

    async def fake(spec):
        calls.append(spec.task_id)
        tracker.record(cost_usd=0.1)
        return _outcome(cost_usd=0.1)

    counts = _run(
        _specs(3),
        run_one=fake,
        tracker=tracker,
        db=db,
        config=_config(concurrency=1),
    )

    assert calls == ["task-0"]
    assert counts["completed"] == 1
    assert counts["skipped_budget"] == 2
    rows = {row["task_id"]: row for row in _rows(db)}
    assert rows["task-0"]["status"] == "completed"
    assert rows["task-1"]["status"] == "skipped_budget"
    assert rows["task-2"]["status"] == "skipped_budget"
    db.close()


def test_execute_grid_seeds_tracker_from_db_sums(tmp_path):
    db_path = tmp_path / "runs.sqlite"
    config = _config(concurrency=1)
    db = init_db(db_path)

    async def first_fake(spec):
        return _outcome(cost_usd=0.1, allowance_usd=0.1)

    _run(
        [RunSpec(task_id="task-done", model="model-a", seed=0)],
        run_one=first_fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    db.close()

    db = init_db(db_path)
    calls = []

    async def second_fake(spec):
        calls.append(spec.task_id)
        return _outcome()

    tracker = BudgetTracker(cap_usd=0.1)
    counts = _run(
        [RunSpec(task_id="task-new", model="model-a", seed=0)],
        run_one=second_fake,
        tracker=tracker,
        db=db,
        config=config,
    )
    assert calls == []
    assert counts["skipped_budget"] == 1
    assert tracker.spent_usd == pytest.approx(0.1)
    rows = {row["task_id"]: row for row in _rows(db)}
    assert rows["task-new"]["status"] == "skipped_budget"
    db.close()


def test_init_db_marks_stale_running_rows_interrupted(tmp_path):
    db_path = tmp_path / "runs.sqlite"
    db = init_db(db_path)
    spec = RunSpec(task_id="task-0", model="model-a", seed=0)
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, started_at) VALUES (?, ?, ?, ?, ?, 'running', ?)",
        (spec.run_id, spec.task_id, spec.model, spec.seed, "cfg-test", "t0"),
    )
    db.commit()
    db.close()

    db = init_db(db_path)
    row = db.execute("SELECT * FROM runs").fetchone()
    assert row["status"] == "error"
    assert row["error"] == "interrupted"
    assert row["finished_at"]
    db.close()


def test_init_db_schema_has_composite_primary_key(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    mode = db.execute("PRAGMA journal_mode").fetchone()[0]
    sqlite_indexes = {
        row[1] for row in db.execute("PRAGMA index_list('runs')").fetchall()
    }
    pk_rows = db.execute("PRAGMA table_info('runs')").fetchall()
    pk_columns = [row[1] for row in pk_rows if row[5] > 0]
    assert mode == "wal"
    assert pk_columns == ["run_id", "config_hash"]
    assert "idx_runs_status" in sqlite_indexes
    assert "idx_runs_task_id" in sqlite_indexes
    assert isinstance(db, sqlite3.Connection)
    db.close()
