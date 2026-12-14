import json

import pandas as pd
import pytest
from statsmodels.stats.contingency_tables import mcnemar

from analysis.repeats import (
    genuine,
    main as repeats_main,
    pass_at_k,
    pairwise_mcnemar,
    task_level_pass3,
)
from analysis.analyze import wilson_ci
from harness.run import init_db

_COLUMNS = ["task_id", "model", "seed", "passed", "status", "stop_reason"]


def _row(
    task_id,
    model,
    seed,
    passed,
    stop_reason="submitted",
    status="completed",
):
    return {
        "task_id": task_id,
        "model": model,
        "seed": seed,
        "passed": passed,
        "status": status,
        "stop_reason": stop_reason,
    }


def _frame(rows):
    return pd.DataFrame(rows, columns=_COLUMNS)


def test_genuine_drops_provider_blocked_rows():
    df = _frame(
        [
            _row("task-a", "model-a", 0, True),
            _row("task-a", "model-a", 1, True, stop_reason="error"),
            _row("task-b", "model-a", 0, False, status="error"),
        ]
    )
    assert genuine(df)["task_id"].tolist() == ["task-a"]


def test_pass_at_one_pools_genuine_attempts():
    df = _frame(
        [
            _row("task-a", "model-a", 0, True),
            _row("task-a", "model-a", 1, False),
            _row("task-a", "model-a", 2, True),
            _row("task-b", "model-a", 0, False),
            _row("task-b", "model-a", 1, True, stop_reason="error"),
        ]
    )
    summary = pass_at_k(df, 1).iloc[0]
    assert summary["n_units"] == 4
    assert summary["passed_units"] == 2
    assert summary["rate"] == pytest.approx(0.5)
    assert (summary["ci_low"], summary["ci_high"]) == wilson_ci(2, 4)
    assert summary["tasks_included"] == 2
    assert summary["tasks_excluded"] == 0


def test_pass_at_three_counts_tasks_with_any_pass():
    df = _frame(
        [
            _row("task-a", "model-a", 0, True),
            _row("task-a", "model-a", 1, False),
            _row("task-a", "model-a", 2, False),
            _row("task-b", "model-a", 0, False),
            _row("task-b", "model-a", 1, False),
            _row("task-b", "model-a", 2, False),
            _row("task-c", "model-a", 0, True),
            _row("task-c", "model-a", 1, True),
            _row("task-d", "model-a", 0, True),
            _row("task-d", "model-a", 1, True),
            _row("task-d", "model-a", 2, True, stop_reason="error"),
        ]
    )
    summary = pass_at_k(df, 3).iloc[0]
    assert summary["n_units"] == 2
    assert summary["passed_units"] == 1
    assert summary["rate"] == pytest.approx(0.5)
    assert (summary["ci_low"], summary["ci_high"]) == wilson_ci(1, 2)
    assert summary["tasks_included"] == 2
    assert summary["tasks_excluded"] == 2


def test_mcnemar_discordant_counts_match_statsmodels_exact():
    outcomes = {
        "t1": (True, False),
        "t2": (True, False),
        "t3": (False, True),
        "t4": (False, True),
        "t5": (False, True),
        "t6": (True, True),
        "t7": (False, False),
        "t8": (True, False),
    }
    rows = []
    for task_id, (a_pass, b_pass) in outcomes.items():
        rows.append(_row(task_id, "model-a", 0, a_pass))
        rows.append(_row(task_id, "model-b", 0, b_pass))
    rows.append(_row("t3", "model-a", 9, True))
    rows.append(
        _row("t3", "model-b", 9, False, stop_reason="error")
    )
    result = pairwise_mcnemar(_frame(rows)).iloc[0]
    assert result["n_pairs"] == 8
    assert result["a_pass_only"] == 3
    assert result["b_pass_only"] == 3
    assert result["exact"]
    assert result["risk_difference"] == pytest.approx(0.0)
    assert result["odds_ratio"] == pytest.approx(1.0)
    expected = mcnemar([[1, 3], [3, 1]], exact=True).pvalue
    assert result["p_value"] == pytest.approx(expected)


@pytest.mark.parametrize("discordant, exact", [(25, True), (26, False)])
def test_mcnemar_exact_threshold(discordant, exact):
    rows = []
    for index in range(discordant):
        rows.append(_row(f"t{index}", "model-a", 0, True))
        rows.append(_row(f"t{index}", "model-b", 0, False))
    result = pairwise_mcnemar(_frame(rows)).iloc[0]
    assert result["exact"] == exact
    expected = mcnemar([[0, discordant], [0, 0]], exact=exact).pvalue
    assert result["p_value"] == pytest.approx(expected)


def test_mcnemar_uses_asymptotic_test_above_25_discordant():
    rows = []
    for index in range(30):
        a_pass = index < 26
        rows.append(_row(f"t{index}", "model-a", 0, a_pass))
        rows.append(_row(f"t{index}", "model-b", 0, False))
    result = pairwise_mcnemar(_frame(rows)).iloc[0]
    assert result["n_pairs"] == 30
    assert result["a_pass_only"] == 26
    assert result["b_pass_only"] == 0
    assert not result["exact"]
    assert result["odds_ratio"] == float("inf")
    expected = mcnemar([[0, 26], [0, 4]], exact=False).pvalue
    assert result["p_value"] == pytest.approx(expected)


def test_task_level_pass3_requires_three_genuine_repeats():
    df = _frame(
        [
            _row("task-a", "model-a", 0, False),
            _row("task-a", "model-a", 1, True),
            _row("task-a", "model-a", 2, False),
            _row("task-b", "model-a", 0, False),
            _row("task-b", "model-a", 1, False),
            _row("task-b", "model-a", 2, True, stop_reason="error"),
        ]
    )
    out = task_level_pass3(df)
    assert out.to_dict("records") == [
        {"model": "model-a", "task_id": "task-a", "passed_any": True}
    ]


def _insert(db, run_id, task_id, model, seed, passed, stop_reason="submitted"):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, error, "
        "log_path, patch_path, started_at, finished_at) VALUES "
        "(?, ?, ?, ?, 'cfg', 'completed', ?, 'passed', ?, 5, 100, 20, "
        "0.1, 0.0, 0.05, NULL, ?, ?, "
        "'2026-06-01T00:00:00+00:00', '2026-06-01T00:01:00+00:00')",
        (
            run_id,
            task_id,
            model,
            seed,
            int(passed),
            stop_reason,
            f"{run_id}.jsonl",
            f"{run_id}.patch",
        ),
    )
    db.commit()


def test_cli_writes_summary_pairwise_and_chart(tmp_path, capsys):
    db_path = tmp_path / "runs.sqlite"
    db = init_db(db_path)
    for index in range(3):
        _insert(db, f"a{index}", "task-a", "model-a", index, index == 0)
        _insert(db, f"b{index}", "task-a", "model-b", index, False)
        _insert(db, f"c{index}", "task-b", "model-a", index, True)
        _insert(db, f"d{index}", "task-b", "model-b", index, False)
        _insert(db, f"e{index}", "task-c", "model-a", index, False)
        _insert(db, f"f{index}", "task-c", "model-b", index, False)
    _insert(db, "blocked", "task-a", "model-a", 3, True, "error")
    db.close()

    out = tmp_path / "out"
    result = repeats_main(
        [
            "--db",
            str(db_path),
            "--tasks-dir",
            str(tmp_path / "tasks"),
            "--out",
            str(out),
        ]
    )

    assert result == 0
    summary = pd.read_csv(out / "pass_at_k.csv")
    assert set(summary["k"]) == {1, 3}
    assert set(summary["model"]) == {"model-a", "model-b"}
    pairwise = pd.read_csv(out / "pairwise_mcnemar.csv")
    assert list(pairwise.columns) == [
        "model_a",
        "model_b",
        "n_pairs",
        "a_pass_only",
        "b_pass_only",
        "risk_difference",
        "odds_ratio",
        "p_value",
        "exact",
    ]
    assert len(pairwise) == 1
    assert pairwise.iloc[0]["n_pairs"] == 9
    chart = out / "pass_at_k.png"
    assert chart.is_file()
    assert chart.stat().st_size > 0
    printed = json.loads(capsys.readouterr().out)
    assert printed[0]["model_a"] == "model-a"
