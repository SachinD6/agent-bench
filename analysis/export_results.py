import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

DATASETS = {
    "v1": {
        "db": Path("results/runs.sqlite"),
        "runs_dir": Path("results/runs"),
        "analysis_dir": Path("results/analysis"),
    },
    "v2": {
        "db": Path("results/runs-v2.sqlite"),
        "runs_dir": Path("results/runs-v2"),
        "analysis_dir": Path("results/analysis-v2"),
    },
    "v3": {
        "db": Path("results/runs-v3.sqlite"),
        "runs_dir": Path("results/runs-v3"),
        "analysis_dir": Path("results/analysis-v3"),
    },
}

_SUMMARY_FILES = (
    "summary_by_model.csv",
    "summary_by_task.csv",
    "reason_breakdown.csv",
    "contamination.csv",
    "headline.json",
    "failure_labels.csv",
)

_V3_SUMMARY_FILES = (
    "step_sensitivity.csv",
    "no_patch_counts.csv",
)


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit():
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _ro_connect(path):
    uri = f"{Path(path).resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _snapshot_db(db_path, snapshot_path):
    # Snapshot through the backup API so a live WAL database is captured
    # without ever opening the source read write.
    source = _ro_connect(db_path)
    try:
        dest = sqlite3.connect(snapshot_path)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()


def _columns(conn, table):
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row[1] for row in rows]


def _group_counts(conn, column):
    query = f"SELECT {column}, COUNT(*) FROM runs GROUP BY {column} ORDER BY {column}"
    return {str(key): int(count) for key, count in conn.execute(query)}


def _db_counts(snapshot_path):
    conn = _ro_connect(snapshot_path)
    try:
        names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        tables = {
            name: int(
                conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            )
            for name in names
        }
        columns = _columns(conn, "runs") if "runs" in tables else []
        runs = {
            "total": tables.get("runs", 0),
            "by_status": (
                _group_counts(conn, "status") if "status" in columns else {}
            ),
            "config_hashes": (
                sorted(
                    {
                        str(row[0])
                        for row in conn.execute(
                            "SELECT DISTINCT config_hash FROM runs"
                        )
                    }
                )
                if "config_hash" in columns
                else []
            ),
        }
        if "stop_reason" in columns:
            runs["by_stop_reason"] = _group_counts(conn, "stop_reason")
        return runs, {"runs": tables.get("runs", 0), "tables": tables}
    finally:
        conn.close()


def _collect_entries(spec, snapshot_path):
    entries = [("runs.sqlite", Path(snapshot_path))]
    runs_dir = spec["runs_dir"]
    if runs_dir.is_dir():
        run_files = list(runs_dir.glob("*.jsonl")) + list(
            runs_dir.glob("*.patch")
        )
        entries.extend(
            (f"runs/{path.name}", path)
            for path in sorted(run_files, key=lambda item: item.name)
        )
    analysis_dir = spec["analysis_dir"]
    if analysis_dir.is_dir():
        files = [path for path in analysis_dir.rglob("*") if path.is_file()]
        files.sort(
            key=lambda item: item.relative_to(analysis_dir).as_posix()
        )
        entries.extend(
            (
                f"analysis/{path.relative_to(analysis_dir).as_posix()}",
                path,
            )
            for path in files
        )
    return entries


def _file_record(archive_path, source_path):
    return {
        "path": archive_path,
        "size": source_path.stat().st_size,
        "sha256": _sha256_file(source_path),
    }


def _summary_names(name, spec):
    names = list(_SUMMARY_FILES)
    if name == "v3":
        names.extend(_V3_SUMMARY_FILES)
    analysis_dir = spec["analysis_dir"]
    present = [
        filename for filename in names if (analysis_dir / filename).is_file()
    ]
    if analysis_dir.is_dir():
        present.extend(
            path.name for path in sorted(analysis_dir.glob("*.png"))
        )
    return present


def _copy_summaries(name, spec, summaries_dir):
    analysis_dir = spec["analysis_dir"]
    names = _summary_names(name, spec)
    if not names:
        return []
    dest_dir = Path(summaries_dir) / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    for filename in names:
        shutil.copy2(analysis_dir / filename, dest_dir / filename)
    return sorted(names)


def _parse_datasets(raw):
    names = tuple(
        part.strip() for part in str(raw).split(",") if part.strip()
    )
    if not names:
        raise argparse.ArgumentTypeError(
            "--datasets must name at least one dataset"
        )
    unknown = [name for name in names if name not in DATASETS]
    if unknown:
        raise argparse.ArgumentTypeError(
            f"unknown dataset(s): {', '.join(unknown)} "
            "(choose from v1, v2, v3)"
        )
    return tuple(dict.fromkeys(names))


def _export_dataset(name, spec, out_dir, summaries_dir):
    with tempfile.TemporaryDirectory(prefix="agent-bench-export-") as tmp:
        snapshot_path = Path(tmp) / "runs.sqlite"
        _snapshot_db(spec["db"], snapshot_path)
        runs_counts, db_info = _db_counts(snapshot_path)
        entries = _collect_entries(spec, snapshot_path)
        records = [
            _file_record(archive_path, source_path)
            for archive_path, source_path in sorted(entries)
        ]
        manifest = {
            "dataset": name,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "git_commit": _git_commit(),
            "counts": {"runs": runs_counts},
            "db": db_info,
            "files": records,
        }
        manifest_bytes = (
            json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
        archive_path = Path(out_dir) / f"agent-bench-{name}-results.zip"
        items = [(arc, src, None) for arc, src in entries]
        items.append(("manifest.json", None, manifest_bytes))
        items.sort(key=lambda item: item[0])
        with zipfile.ZipFile(
            archive_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for archive_name, source_path, data in items:
                if data is not None:
                    archive.writestr(archive_name, data)
                else:
                    archive.write(source_path, archive_name)
        archive_sha256 = _sha256_file(archive_path)
    summaries_copied = _copy_summaries(name, spec, summaries_dir)
    return {
        "archive": str(archive_path),
        "archive_sha256": archive_sha256,
        "file_count": len(records) + 1,
        "db_rows": db_info["runs"],
        "summaries_copied": summaries_copied,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="analysis.export_results")
    parser.add_argument("--out-dir", default="results/exports")
    parser.add_argument("--summaries-dir", default="docs/results")
    parser.add_argument(
        "--datasets", type=_parse_datasets, default=("v1", "v2", "v3")
    )
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    exported = {}
    skipped = []
    checksums = []
    for name in args.datasets:
        spec = DATASETS[name]
        if not spec["db"].is_file():
            skipped.append(name)
            continue
        result = _export_dataset(
            name, spec, out_dir, Path(args.summaries_dir)
        )
        exported[name] = result
        checksums.append(
            (Path(result["archive"]).name, result["archive_sha256"])
        )
    if checksums:
        lines = "".join(
            f"{sha256}  {filename}\n"
            for filename, sha256 in sorted(checksums)
        )
        (out_dir / "SHA256SUMS").write_text(lines, encoding="utf-8")
    print(
        json.dumps(
            {"datasets": exported, "skipped": skipped},
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if exported else 2


if __name__ == "__main__":
    raise SystemExit(main())
