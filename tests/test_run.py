import asyncio
import copy
import sqlite3
from types import SimpleNamespace

import pytest

import harness.run as run_module
from harness.models import BudgetTracker, Settings
from harness.run import (
    RunConfig,
    RunOutcome,
    RunSpec,
    _dual_grades,
    build_specs,
    default_config_hash,
    execute_grid,
    init_db,
    make_real_run_one,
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


def test_legacy_config_hash_still_matches_v2_grid():
    kwargs = {
        "max_steps": 18,
        "timeout_seconds": 600.0,
        "command_timeout": 120,
    }
    assert default_config_hash(**kwargs) == "a7fa3fdc4267"
    assert default_config_hash(mode="legacy", **kwargs) == "a7fa3fdc4267"
    config = RunConfig(
        models=("muse-ember-1.1-free",),
        seeds=(0,),
        timeout_seconds=600.0,
    )
    assert config.mode == "legacy"
    assert config.config_hash == "a7fa3fdc4267"


def test_dual_config_hash_differs_and_tracks_prompt_and_tools(
    monkeypatch,
):
    kwargs = {
        "max_steps": 18,
        "timeout_seconds": 600.0,
        "command_timeout": 120,
    }
    dual = default_config_hash(mode="dual", **kwargs)
    assert dual != default_config_hash(**kwargs)

    original_prompt = run_module.SYSTEM_PROMPT
    monkeypatch.setattr(
        run_module, "SYSTEM_PROMPT", original_prompt + "\nChanged prompt."
    )
    assert default_config_hash(mode="dual", **kwargs) != dual

    monkeypatch.setattr(run_module, "SYSTEM_PROMPT", original_prompt)
    tools = copy.deepcopy(run_module.TOOL_DEFINITIONS)
    tools[0]["function"]["description"] = "Changed description."
    monkeypatch.setattr(run_module, "TOOL_DEFINITIONS", tools)
    assert default_config_hash(mode="dual", **kwargs) != dual


def test_temperature_changes_dual_hash_but_never_legacy_hash():
    kwargs = {
        "max_steps": 18,
        "timeout_seconds": 600.0,
        "command_timeout": 120,
    }
    assert default_config_hash(**kwargs) == "a7fa3fdc4267"
    assert default_config_hash(temperature=0.1, **kwargs) == "a7fa3fdc4267"
    cool = default_config_hash(mode="dual", temperature=0.1, **kwargs)
    warm = default_config_hash(mode="dual", temperature=0.7, **kwargs)
    assert cool != warm
    config = RunConfig(
        models=("model-a",), seeds=(0,), mode="dual", timeout_seconds=600.0
    )
    assert config.config_hash == warm


class _FakeSandbox:
    def __init__(self, config):
        self.config = config

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_make_real_run_one_passes_temperature_and_seed(
    monkeypatch, tmp_path
):
    captured = {}

    async def fake_run_agent(
        task, *, sandbox, tracker, settings, config, log_sink
    ):
        captured["config"] = config
        return SimpleNamespace(
            diff="",
            submitted=False,
            stop_reason="max_steps",
            steps_used=0,
            model=config.model,
        )

    monkeypatch.setattr(run_module, "Sandbox", _FakeSandbox)
    monkeypatch.setattr(run_module, "run_agent", fake_run_agent)
    monkeypatch.setattr(
        run_module,
        "grade_task",
        lambda *args, **kwargs: SimpleNamespace(
            passed=False,
            reason_code="no_patch",
            fail_to_pass_passed=0,
            pass_to_pass_passed=0,
        ),
    )
    task = SimpleNamespace(
        id="task-1", repo="org/repo", base_commit="abcdef1234"
    )
    config = RunConfig(
        models=("model-a",),
        seeds=(4,),
        temperature=0.2,
        config_hash="cfg-seed",
    )
    run_one = make_real_run_one(
        {"task-1": task},
        settings=Settings(api_key="k"),
        config=config,
        runs_dir=tmp_path,
        tracker=BudgetTracker(cap_usd=1.0),
    )

    asyncio.run(
        run_one(RunSpec(task_id="task-1", model="model-a", seed=4))
    )

    assert captured["config"].temperature == 0.2
    assert captured["config"].seed == 4


@pytest.mark.parametrize(
    "submitted,passed,expected",
    [
        (False, False, (False, False)),
        (False, True, (False, True)),
        (True, False, (False, False)),
        (True, True, (True, True)),
    ],
)
def test_dual_grades_truth_table(submitted, passed, expected):
    assert _dual_grades(submitted, passed) == expected


def test_unknown_run_mode_is_rejected():
    with pytest.raises(ValueError):
        RunConfig(models=("model-a",), seeds=(0,), mode="bogus")
    with pytest.raises(ValueError):
        default_config_hash(
            max_steps=18,
            timeout_seconds=600.0,
            command_timeout=120,
            mode="bogus",
        )


def test_execute_grid_stores_dual_fields_and_step_cap(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    config = _config(
        concurrency=1,
        max_steps=30,
        mode="dual",
        config_hash="cfg-dual",
        temperature=0.3,
    )
    outcomes = {
        "task-0": _outcome(
            submitted=True,
            graded_as_submitted=True,
            graded_at_cap=True,
        ),
        "task-1": _outcome(
            passed=True,
            submitted=False,
            graded_as_submitted=False,
            graded_at_cap=True,
            stop_reason="max_steps",
        ),
        "task-2": _outcome(
            passed=False,
            reason_code="wrong_behaviour",
            submitted=True,
            graded_as_submitted=False,
            graded_at_cap=False,
        ),
    }
    running_rows = {}

    async def fake(spec):
        running = db.execute(
            "SELECT status, step_cap, temperature FROM runs WHERE run_id = ?",
            (spec.run_id,),
        ).fetchone()
        running_rows[spec.task_id] = (
            running["status"],
            running["step_cap"],
            running["temperature"],
        )
        return outcomes[spec.task_id]

    counts = _run(
        _specs(3),
        run_one=fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert counts["completed"] == 3
    assert set(running_rows.values()) == {("running", 30, 0.3)}
    rows = {row["task_id"]: row for row in _rows(db)}
    assert rows["task-0"]["submitted"] == 1
    assert rows["task-0"]["graded_as_submitted"] == 1
    assert rows["task-0"]["graded_at_cap"] == 1
    assert rows["task-0"]["passed"] == 1
    assert rows["task-1"]["submitted"] == 0
    assert rows["task-1"]["graded_as_submitted"] == 0
    assert rows["task-1"]["graded_at_cap"] == 1
    assert rows["task-1"]["passed"] == 1
    assert rows["task-2"]["submitted"] == 1
    assert rows["task-2"]["graded_as_submitted"] == 0
    assert rows["task-2"]["graded_at_cap"] == 0
    assert {row["step_cap"] for row in rows.values()} == {30}
    assert {row["temperature"] for row in rows.values()} == {0.3}
    db.close()


def test_execute_grid_skipped_budget_rows_carry_step_cap(tmp_path):
    db = init_db(tmp_path / "runs.sqlite")
    tracker = BudgetTracker(cap_usd=0.05)

    async def fake(spec):
        tracker.record(cost_usd=0.1)
        return _outcome(cost_usd=0.1, submitted=True)

    counts = _run(
        _specs(3),
        run_one=fake,
        tracker=tracker,
        db=db,
        config=_config(
            concurrency=1,
            max_steps=42,
            config_hash="cfg-skip",
        ),
    )
    assert counts["skipped_budget"] == 2
    rows = {row["task_id"]: row for row in _rows(db)}
    for task_id in ("task-1", "task-2"):
        assert rows[task_id]["status"] == "skipped_budget"
        assert rows[task_id]["step_cap"] == 42
        assert rows[task_id]["temperature"] == 0.7
        assert rows[task_id]["submitted"] == 0
        assert rows[task_id]["graded_as_submitted"] is None
        assert rows[task_id]["graded_at_cap"] is None
    db.close()


_OLD_SCHEMA = """
CREATE TABLE runs (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    model TEXT NOT NULL,
    seed INTEGER NOT NULL,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    reason_code TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    steps INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    billed_usd REAL NOT NULL DEFAULT 0,
    allowance_usd REAL NOT NULL DEFAULT 0,
    error TEXT,
    log_path TEXT,
    patch_path TEXT,
    started_at TEXT,
    finished_at TEXT,
    PRIMARY KEY (run_id, config_hash)
);
"""


def test_init_db_migrates_old_schema_and_preserves_legacy_row(tmp_path):
    db_path = tmp_path / "runs.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(_OLD_SCHEMA)
    conn.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, started_at, "
        "finished_at) VALUES (?, ?, ?, 0, 'a7fa3fdc4267', 'completed', "
        "1, 'passed', 'max_steps', 18, 't0', 't1')",
        ("legacy-run", "task-legacy", "model-a"),
    )
    conn.commit()
    conn.close()

    db = init_db(db_path)
    columns = [
        row[1] for row in db.execute("PRAGMA table_info('runs')").fetchall()
    ]
    for new_column in (
        "submitted",
        "graded_as_submitted",
        "graded_at_cap",
        "step_cap",
        "temperature",
        "source_config_hash",
    ):
        assert columns.count(new_column) == 1
    legacy = db.execute(
        "SELECT * FROM runs WHERE run_id = 'legacy-run'"
    ).fetchone()
    assert legacy["passed"] == 1
    assert legacy["stop_reason"] == "max_steps"
    assert legacy["submitted"] == 0
    assert legacy["graded_as_submitted"] is None
    assert legacy["graded_at_cap"] is None
    assert legacy["step_cap"] is None
    assert legacy["temperature"] is None
    assert legacy["source_config_hash"] is None

    config = RunConfig(
        models=("model-a",),
        seeds=(0,),
        concurrency=1,
        max_steps=30,
        timeout_seconds=600.0,
        mode="dual",
    )
    assert config.config_hash != "a7fa3fdc4267"

    async def fake(spec):
        return _outcome(
            submitted=True,
            graded_as_submitted=True,
            graded_at_cap=True,
        )

    counts = _run(
        [RunSpec(task_id="task-dual", model="model-a", seed=0)],
        run_one=fake,
        tracker=BudgetTracker(cap_usd=10.0),
        db=db,
        config=config,
    )
    assert counts["completed"] == 1
    dual = db.execute(
        "SELECT * FROM runs WHERE task_id = 'task-dual'"
    ).fetchone()
    assert dual["config_hash"] == config.config_hash
    assert dual["submitted"] == 1
    assert dual["graded_as_submitted"] == 1
    assert dual["graded_at_cap"] == 1
    assert dual["step_cap"] == 30
    assert dual["temperature"] == 0.7
    assert dual["source_config_hash"] is None
    db.close()

    db = init_db(db_path)
    assert len(_rows(db)) == 2
    columns = [
        row[1] for row in db.execute("PRAGMA table_info('runs')").fetchall()
    ]
    assert columns.count("graded_at_cap") == 1
    db.close()
