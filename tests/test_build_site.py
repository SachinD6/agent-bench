import json

from analysis.build_site import main as build_site_main
from harness.run import init_db


def _write_task(tasks_dir, task_id, issue_text):
    tasks_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": task_id,
        "repo": "owner/repo",
        "pr_url": f"https://example.com/{task_id}",
        "merged_at": "2026-06-01T00:00:00Z",
        "issue_text": issue_text,
        "test_files": ["tests/test_a.py"],
        "fail_to_pass": ["tests/test_a.py::test_x"],
        "pass_to_pass": ["tests/test_a.py::test_y"],
        "validated": True,
    }
    (tasks_dir / f"{task_id}.json").write_text(json.dumps(payload))


def _insert(
    db, run_id, task_id, model, passed, reason, cost, stop_reason="submitted"
):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, error, "
        "log_path, patch_path, started_at, finished_at) VALUES "
        "(?, ?, ?, 0, 'cfg', 'completed', ?, ?, ?, 5, 100, 20, "
        "?, 0.0, ?, NULL, ?, ?, '2026-06-01T00:00:00+00:00', "
        "'2026-06-01T00:01:00+00:00')",
        (
            run_id,
            task_id,
            model,
            int(passed),
            reason,
            stop_reason,
            cost,
            cost / 2,
            f"{run_id}.jsonl",
            f"{run_id}.patch",
        ),
    )
    db.commit()


def test_build_site_writes_page_data_and_charts(tmp_path):
    tasks_dir = tmp_path / "tasks"
    _write_task(
        tasks_dir,
        "task-a",
        "<script>alert(1)</script> & <b>bold</b>",
    )
    _write_task(tasks_dir, "task-b", "Plain issue text")
    db_path = tmp_path / "runs.sqlite"
    db = init_db(db_path)
    _insert(db, "run-a1", "task-a", "model-a", True, "passed", 0.10)
    _insert(db, "run-a2", "task-a", "model-b", True, "passed", 0.20)
    _insert(db, "run-b1", "task-b", "model-a", True, "passed", 0.10)
    _insert(
        db, "run-b2", "task-b", "model-b", False, "wrong_behaviour", 0.30
    )
    _insert(
        db, "run-b3", "task-b", "model-c", True, "passed", 0.40,
        stop_reason="error",
    )
    db.close()

    appendix_db_path = tmp_path / "runs-appendix.sqlite"
    appendix_db = init_db(appendix_db_path)
    _insert(
        appendix_db,
        "run-old1",
        "task-a",
        "appendix-model-x",
        True,
        "passed",
        0.50,
    )
    appendix_db.close()

    out = tmp_path / "site"
    result = build_site_main(
        [
            "--db",
            str(db_path),
            "--tasks-dir",
            str(tasks_dir),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--analysis-dir",
            str(tmp_path / "analysis"),
            "--appendix-db",
            str(appendix_db_path),
            "--appendix-runs-dir",
            str(tmp_path / "runs-appendix"),
            "--appendix-analysis-dir",
            str(tmp_path / "analysis-appendix"),
            "--out",
            str(out),
        ]
    )

    assert result == 0
    assert (out / ".nojekyll").is_file()
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "3 of 4 runs passed" in page
    assert "model-c" not in page
    assert "Passed 1 of 2 models" in page
    assert "appendix-model-x" in page
    assert "V1 appendix" in page
    assert "task-a" in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>alert(1)</script>" not in page
    for control_id in (
        "task-search",
        "task-repo-filter",
        "task-result-filter",
        "task-count",
        "task-empty",
    ):
        assert f'id="{control_id}"' in page
    assert "All areas" in page
    assert "All outcomes" in page

    data = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert data["primary"]["headline"]["overall_passed"] == 3
    assert len(data["primary"]["by_model"]) == 2
    assert {row["task_id"] for row in data["primary"]["by_task"]} == {
        "task-a",
        "task-b",
    }
    task_a = next(
        row
        for row in data["primary"]["by_task"]
        if row["task_id"] == "task-a"
    )
    assert task_a["fail_to_pass_count"] == 1
    assert task_a["passed_count"] == 2
    assert task_a["results"][0]["list_cost"] == 0.10
    task_b = next(
        row
        for row in data["primary"]["by_task"]
        if row["task_id"] == "task-b"
    )
    assert task_b["n_models"] == 2
    assert task_b["passed_count"] == 1
    assert {item["model"] for item in task_b["results"]} == {
        "model-a",
        "model-b",
    }
    assert data["appendix"]["headline"]["overall_passed"] == 1
    assert data["appendix"]["by_model"][0]["model"] == "appendix-model-x"
    assert "by_task" in data["appendix"]

    for chart in (
        "pass_rate_by_model.png",
        "cost_per_solved.png",
        "steps_by_model.png",
    ):
        copied = out / "charts" / chart
        assert copied.is_file()
        assert copied.stat().st_size > 0
