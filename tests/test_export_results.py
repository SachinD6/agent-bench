import hashlib
import json
import sqlite3
import zipfile

import pytest

from analysis.export_results import main
from harness.run import init_db

_SUMMARY_FILES = {
    "summary_by_model.csv": "model,n\nmodel-a,2\n",
    "summary_by_task.csv": "task_id,n\ntask-a,2\n",
    "reason_breakdown.csv": "model,reason_code,count\nmodel-a,passed,1\n",
    "contamination.csv": "model,bucket,n\nmodel-a,after_cutoff,2\n",
    "failure_labels.csv": "run_id,manual_label\nrun-a,\n",
    "headline.json": '{"n_runs": 2}\n',
}


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _insert(db, run_id, status, stop_reason, config_hash):
    db.execute(
        "INSERT INTO runs (run_id, task_id, model, seed, config_hash, "
        "status, passed, reason_code, stop_reason, steps, prompt_tokens, "
        "completion_tokens, cost_usd, billed_usd, allowance_usd, error, "
        "log_path, patch_path, started_at, finished_at) VALUES "
        "(?, 'task-a', 'model-a', 0, ?, ?, 0, '', ?, 1, 1, 1, 0.0, 0.0, "
        "0.0, NULL, ?, ?, '2026-06-01T00:00:00+00:00', "
        "'2026-06-01T00:01:00+00:00')",
        (
            run_id,
            config_hash,
            status,
            stop_reason,
            f"{run_id}.jsonl",
            f"{run_id}.patch",
        ),
    )
    db.commit()


def _row_count(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    finally:
        conn.close()


@pytest.fixture
def v1_tree(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db_path = tmp_path / "results" / "runs.sqlite"
    db_path.parent.mkdir(parents=True)
    db = init_db(db_path)
    try:
        _insert(db, "run-a", "completed", "submitted", "cfg-one")
        _insert(db, "run-b", "completed", "max_steps", "cfg-one")
        _insert(db, "run-c", "error", "error", "cfg-two")
    finally:
        db.close()

    runs_dir = tmp_path / "results" / "runs"
    runs_dir.mkdir()
    (runs_dir / "run-a.jsonl").write_text('{"step": 1}\n')
    (runs_dir / "run-a.patch").write_text("diff --git a/x b/x\n")
    (runs_dir / "ignore.txt").write_text("not archived\n")

    analysis_dir = tmp_path / "results" / "analysis"
    analysis_dir.mkdir()
    for filename, content in _SUMMARY_FILES.items():
        (analysis_dir / filename).write_text(content)
    (analysis_dir / "pass_rate_by_model.png").write_bytes(b"fake-chart")
    (analysis_dir / "step_sensitivity.csv").write_text("step_cap,model\n")
    (analysis_dir / "notes.md").write_text("internal notes\n")
    return tmp_path


def test_export_writes_verifiable_archive_and_safe_summaries(
    v1_tree, tmp_path
):
    out_dir = tmp_path / "exports"
    summaries_dir = tmp_path / "docs" / "results"
    assert _row_count(tmp_path / "results" / "runs.sqlite") == 3

    exit_code = main(
        [
            "--out-dir",
            str(out_dir),
            "--summaries-dir",
            str(summaries_dir),
        ]
    )
    assert exit_code == 0
    # A rerun overwrites its own outputs and leaves the source alone.
    exit_code = main(
        [
            "--out-dir",
            str(out_dir),
            "--summaries-dir",
            str(summaries_dir),
        ]
    )
    assert exit_code == 0
    assert _row_count(tmp_path / "results" / "runs.sqlite") == 3

    archive_path = out_dir / "agent-bench-v1-results.zip"
    assert archive_path.is_file()
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        db_bytes = archive.read("runs.sqlite")
        assert archive.read("runs/run-a.jsonl") == b'{"step": 1}\n'
        assert archive.read("runs/run-a.patch") == (
            b"diff --git a/x b/x\n"
        )
        assert archive.read("analysis/notes.md") == b"internal notes\n"

    expected_names = {
        "runs.sqlite",
        "manifest.json",
        "runs/run-a.jsonl",
        "runs/run-a.patch",
        *(f"analysis/{name}" for name in _SUMMARY_FILES),
        "analysis/pass_rate_by_model.png",
        "analysis/step_sensitivity.csv",
        "analysis/notes.md",
    }
    assert set(names) == expected_names
    assert names == sorted(names)
    assert "runs/ignore.txt" not in names

    assert manifest["dataset"] == "v1"
    assert manifest["git_commit"] is None
    assert manifest["created_at"]
    assert manifest["counts"]["runs"] == {
        "total": 3,
        "by_status": {"completed": 2, "error": 1},
        "by_stop_reason": {"error": 1, "max_steps": 1, "submitted": 1},
        "config_hashes": ["cfg-one", "cfg-two"],
    }
    assert manifest["db"] == {"runs": 3, "tables": {"runs": 3}}

    file_entries = {entry["path"]: entry for entry in manifest["files"]}
    assert "manifest.json" not in file_entries
    assert file_entries["runs.sqlite"] == {
        "path": "runs.sqlite",
        "size": len(db_bytes),
        "sha256": _sha256(db_bytes),
    }
    assert file_entries["runs/run-a.jsonl"]["sha256"] == _sha256(
        b'{"step": 1}\n'
    )

    archived_db = tmp_path / "archived.sqlite"
    archived_db.write_bytes(db_bytes)
    assert _row_count(archived_db) == 3

    archive_sha256 = _sha256(archive_path.read_bytes())
    assert (out_dir / "SHA256SUMS").read_text() == (
        f"{archive_sha256}  agent-bench-v1-results.zip\n"
    )

    copied = {path.name for path in (summaries_dir / "v1").iterdir()}
    expected_copied = set(_SUMMARY_FILES) | {"pass_rate_by_model.png"}
    assert copied == expected_copied
    for name in expected_copied:
        assert (summaries_dir / "v1" / name).read_bytes() == (
            tmp_path / "results" / "analysis" / name
        ).read_bytes()
    assert not (summaries_dir / "v3").exists()


def test_export_reports_skipped_datasets_in_json_summary(
    v1_tree, tmp_path, capsys
):
    out_dir = tmp_path / "exports"
    exit_code = main(
        [
            "--out-dir",
            str(out_dir),
            "--summaries-dir",
            str(tmp_path / "docs" / "results"),
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["skipped"] == ["v2", "v3"]
    entry = payload["datasets"]["v1"]
    archive_path = out_dir / "agent-bench-v1-results.zip"
    assert entry["archive"] == str(archive_path)
    assert entry["archive_sha256"] == _sha256(archive_path.read_bytes())
    assert entry["db_rows"] == 3
    assert entry["summaries_copied"] == sorted(
        set(_SUMMARY_FILES) | {"pass_rate_by_model.png"}
    )
    with zipfile.ZipFile(archive_path) as archive:
        assert entry["file_count"] == len(archive.namelist())


def test_export_returns_two_when_no_dataset_found(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    exit_code = main(
        [
            "--datasets",
            "v3",
            "--out-dir",
            str(tmp_path / "exports"),
            "--summaries-dir",
            str(tmp_path / "docs" / "results"),
        ]
    )
    assert exit_code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"datasets": {}, "skipped": ["v3"]}
    assert not (tmp_path / "exports" / "agent-bench-v3-results.zip").exists()


def test_export_rejects_unknown_dataset(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        main(["--datasets", "v9"])
    assert excinfo.value.code == 2
    assert not (tmp_path / "exports").exists()
