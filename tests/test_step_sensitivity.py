import json

import pandas as pd
import pytest

from analysis.step_sensitivity import (
    load_cap_rows,
    main,
    no_patch_counts,
    summarize_caps,
)
from harness.run import default_config_hash, init_db

MODELS = ("model-a", "model-b")
LEGACY_HASH = default_config_hash(
    max_steps=18, timeout_seconds=600.0, command_timeout=120
)


def _dual_hash(cap):
    return default_config_hash(
        max_steps=cap,
        timeout_seconds=600.0,
        command_timeout=120,
        mode="dual",
    )


def _insert(
    db,
    run_id,
    task_id,
    model,
    passed,
    reason,
    stop,
    config_hash,
    *,
    status="completed",
    step_cap=None,
    submitted=0,
    graded_as=None,
    graded_at=None,
):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, "
        "started_at, finished_at, submitted, graded_as_submitted, "
        "graded_at_cap, step_cap) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, "
        "10, 100, 20, 0.01, 0.0, 0.01, 't0', 't1', ?, ?, ?, ?)",
        (
            run_id,
            task_id,
            model,
            config_hash,
            status,
            int(passed),
            reason,
            stop,
            int(submitted),
            graded_as,
            graded_at,
            step_cap,
        ),
    )
    db.commit()


def _make_v2(path):
    db = init_db(path)
    _insert(db, "l1", "task-a", "model-a", True, "passed", "submitted", LEGACY_HASH)
    _insert(db, "l2", "task-b", "model-a", True, "passed", "max_steps", LEGACY_HASH)
    _insert(db, "l3", "task-a", "model-b", False, "no_patch", "max_steps", LEGACY_HASH)
    _insert(
        db, "l4", "task-b", "model-b", False, "wrong_behaviour", "submitted",
        LEGACY_HASH,
    )
    _insert(db, "l5", "task-c", "model-a", True, "passed", "error", LEGACY_HASH)
    _insert(
        db, "l6", "task-c", "model-b", False, "no_patch", "max_steps",
        LEGACY_HASH, status="error",
    )
    _insert(db, "l7", "task-a", "model-z", True, "passed", "submitted", LEGACY_HASH)
    _insert(db, "l8", "task-d", "model-a", True, "passed", "submitted", "other-hash")
    db.close()
    return path


def _make_v3(path):
    db = init_db(path)
    _insert(
        db, "d1", "task-a", "model-a", True, "passed", "submitted",
        _dual_hash(30), step_cap=30, submitted=1, graded_as=1, graded_at=1,
    )
    _insert(
        db, "d2", "task-b", "model-a", True, "passed", "timeout",
        _dual_hash(30), step_cap=30, submitted=0, graded_as=0, graded_at=1,
    )
    _insert(
        db, "d3", "task-a", "model-b", False, "no_patch", "max_steps",
        _dual_hash(30), step_cap=30, submitted=0, graded_as=0, graded_at=0,
    )
    _insert(
        db, "d4", "task-b", "model-b", False, "wrong_behaviour", "submitted",
        _dual_hash(30), step_cap=30, submitted=1, graded_as=0, graded_at=0,
    )
    _insert(
        db, "d5", "task-a", "model-a", True, "passed", "max_steps",
        _dual_hash(50), step_cap=50, submitted=0,
    )
    _insert(
        db, "d6", "task-b", "model-a", False, "no_patch", "timeout",
        _dual_hash(50), step_cap=50, submitted=0,
    )
    _insert(
        db, "d7", "task-a", "model-b", True, "passed", "submitted",
        _dual_hash(50), step_cap=50, submitted=1,
    )
    _insert(
        db, "d8", "task-b", "model-b", True, "passed", "error",
        _dual_hash(50), step_cap=50, submitted=1, graded_as=1, graded_at=1,
    )
    _insert(
        db, "d9", "task-c", "model-z", True, "passed", "submitted",
        _dual_hash(50), step_cap=50, submitted=1, graded_as=1, graded_at=1,
    )
    db.close()
    return path


def _merged(tmp_path):
    return load_cap_rows(
        _make_v2(tmp_path / "runs-v2.sqlite"),
        _make_v3(tmp_path / "runs-v3.sqlite"),
        MODELS,
    )


def test_load_cap_rows_merges_caps_and_derives_cap18(tmp_path):
    df = _merged(tmp_path)
    assert set(df["step_cap"]) == {18, 30, 50}
    assert len(df) == 11
    assert set(df["status"]) == {"completed"}
    assert set(df["stop_reason"]) != {"error"}
    assert "error" not in set(df["stop_reason"])
    assert set(df["model"]) == {"model-a", "model-b"}

    cap18 = df[df["step_cap"] == 18].set_index("run_id")
    assert cap18.loc["l1", "graded_at_cap"] == 1
    assert cap18.loc["l1", "graded_as_submitted"] == 1
    assert cap18.loc["l2", "graded_at_cap"] == 1
    assert cap18.loc["l2", "graded_as_submitted"] == 0
    assert cap18.loc["l3", "graded_at_cap"] == 0

    by_run = df.set_index("run_id")
    assert by_run.loc["d2", "graded_at_cap"] == 1
    assert by_run.loc["d2", "graded_as_submitted"] == 0
    assert by_run.loc["d5", "graded_at_cap"] == 1
    assert by_run.loc["d5", "graded_as_submitted"] == 0
    assert by_run.loc["d7", "graded_at_cap"] == 1
    assert by_run.loc["d7", "graded_as_submitted"] == 1


def test_summarize_caps_and_no_patch_counts(tmp_path):
    df = _merged(tmp_path)
    summary = summarize_caps(df)
    assert list(summary.columns) == [
        "step_cap",
        "model",
        "metric",
        "n",
        "passed",
        "pass_rate",
        "ci_low",
        "ci_high",
    ]
    assert set(summary["metric"]) == {
        "graded_at_cap",
        "graded_as_submitted",
    }
    indexed = summary.set_index(["step_cap", "model", "metric"])
    row = indexed.loc[(18, "model-a", "graded_at_cap")]
    assert row["n"] == 2
    assert row["passed"] == 2
    assert row["pass_rate"] == 1.0
    row = indexed.loc[(18, "model-a", "graded_as_submitted")]
    assert row["passed"] == 1
    assert row["pass_rate"] == pytest.approx(0.5)
    assert row["ci_low"] <= row["pass_rate"] <= row["ci_high"]
    assert indexed.loc[(50, "model-a", "graded_at_cap"), "passed"] == 1
    assert indexed.loc[(50, "model-a", "graded_as_submitted"), "passed"] == 0
    assert indexed.loc[(50, "model-b", "graded_as_submitted"), "passed"] == 1

    counts = no_patch_counts(df)
    assert list(counts.columns) == [
        "step_cap",
        "model",
        "reason_code",
        "count",
    ]
    assert set(counts["reason_code"]) == {"no_patch"}
    got = {
        (int(row.step_cap), row.model, row.reason_code, int(row.count))
        for row in counts.itertuples()
    }
    assert got == {
        (18, "model-b", "no_patch", 1),
        (30, "model-b", "no_patch", 1),
        (50, "model-a", "no_patch", 1),
    }


def test_step_sensitivity_cli_writes_outputs_and_prints_json(
    tmp_path, capsys
):
    v2_db = _make_v2(tmp_path / "runs-v2.sqlite")
    v3_db = _make_v3(tmp_path / "runs-v3.sqlite")
    out = tmp_path / "analysis-v3"
    result = main(
        [
            "--v2-db",
            str(v2_db),
            "--v3-db",
            str(v3_db),
            "--tasks-dir",
            str(tmp_path / "tasks"),
            "--out",
            str(out),
            "--models",
            "model-a,model-b",
        ]
    )
    assert result == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["per_cap_overall"]["18"]["graded_at_cap"]["pass_rate"] == (
        pytest.approx(0.5)
    )
    assert payload["per_cap_overall"]["18"][
        "graded_as_submitted"
    ]["pass_rate"] == pytest.approx(0.25)
    assert payload["per_cap_overall"]["50"][
        "graded_as_submitted"
    ]["pass_rate"] == pytest.approx(1 / 3)

    sensitivity = pd.read_csv(out / "step_sensitivity.csv")
    assert set(sensitivity["step_cap"]) == {18, 30, 50}
    counts = pd.read_csv(out / "no_patch_counts.csv")
    assert len(counts) == 3
    chart = out / "step_cap_curve.png"
    assert chart.exists()
    assert chart.stat().st_size > 0


def test_missing_v3_db_still_emits_cap18_rows(tmp_path, capsys):
    v2_db = _make_v2(tmp_path / "runs-v2.sqlite")
    missing_v3 = tmp_path / "runs-v3.sqlite"
    df = load_cap_rows(v2_db, missing_v3, MODELS)
    assert set(df["step_cap"]) == {18}
    assert len(df) == 4

    out = tmp_path / "analysis-v3"
    result = main(
        [
            "--v2-db",
            str(v2_db),
            "--v3-db",
            str(missing_v3),
            "--out",
            str(out),
            "--models",
            "model-a,model-b",
        ]
    )
    assert result == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload["per_cap_overall"]) == {"18"}
    sensitivity = pd.read_csv(out / "step_sensitivity.csv")
    assert set(sensitivity["step_cap"]) == {18}
    assert (out / "step_cap_curve.png").exists()
    assert not missing_v3.exists()
