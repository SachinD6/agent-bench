import argparse
import json
import re
from collections import Counter
from pathlib import Path

import pandas as pd

from analysis.analyze import load_runs, load_tasks

LABEL_COLUMNS = (
    "run_id",
    "task_id",
    "model",
    "reason_code",
    "stop_reason",
    "steps",
    "suggested_label",
    "manual_label",
    "patch_files",
)

_DIFF_RE = re.compile(r"^diff --git a/(.*?) b/(.*?)\s*$", re.MULTILINE)


def patch_files(patch_path):
    path = Path(patch_path)
    if not path.is_file():
        return ()
    found = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for match in _DIFF_RE.finditer(text):
        name = match.group(1)
        if name not in found:
            found.append(name)
    return tuple(found)


def _get(row, key, default=None):
    getter = getattr(row, "get", None)
    if callable(getter):
        value = getter(key, default)
        return default if value is None else value
    return getattr(row, key, default)


def suggested_label(row, patch_files, tool_counts):
    counts = tool_counts or {}
    test_files = _get(row, "test_files", ()) or ()
    if set(patch_files) & set(test_files):
        return "edited_tests"
    reason = _get(row, "reason_code", "") or ""
    stop = _get(row, "stop_reason", "") or ""
    if reason == "broke_other_tests":
        return "broke_other_tests"
    if reason == "timeout":
        return "looped"
    if reason == "wrong_behaviour":
        return "right_file_wrong_fix"
    if reason in ("no_patch", "patch_failed_to_apply"):
        looped = stop == "max_steps" and (
            counts.get("edit_file", 0) == 0
            or counts.get("run_command", 0) >= 10
        )
        return "looped" if looped else "gave_up"
    if stop == "error":
        return "gave_up"
    return "right_file_wrong_fix"


def _tool_counts(log_path):
    path = Path(log_path)
    if not path.is_file():
        return {}
    counts = Counter()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        name = record.get("tool_name") if isinstance(record, dict) else None
        if name:
            counts[name] += 1
    return dict(counts)


def _existing(runs_dir, run_id, suffix, db_value):
    candidate = Path(runs_dir) / f"{run_id}{suffix}"
    if candidate.is_file():
        return candidate
    if db_value and Path(str(db_value)).is_file():
        return Path(str(db_value))
    return candidate


def build_label_rows(db_path, tasks_dir, runs_dir):
    df = load_runs(db_path, tasks_dir)
    tasks = load_tasks(tasks_dir)
    failed = df[(df["status"] == "completed") & (~df["passed"].astype(bool))]
    if "stop_reason" in failed.columns:
        # Provider-blocked rows are not model attempts.
        stop = failed["stop_reason"].fillna("").astype(str).str.strip()
        failed = failed[stop != "error"]
    if "run_id" in failed.columns:
        failed = failed.sort_values("run_id")
    rows = []
    for _, row in failed.iterrows():
        run_id = str(row["run_id"])
        task = tasks.get(str(row["task_id"]), {})
        files = patch_files(
            _existing(runs_dir, run_id, ".patch", row.get("patch_path"))
        )
        counts = _tool_counts(
            _existing(runs_dir, run_id, ".jsonl", row.get("log_path"))
        )
        hint_row = {
            "reason_code": row.get("reason_code", ""),
            "stop_reason": row.get("stop_reason", ""),
            "test_files": tuple(task.get("test_files", ()) or ()),
        }
        rows.append(
            {
                "run_id": run_id,
                "task_id": str(row["task_id"]),
                "model": str(row["model"]),
                "reason_code": str(row.get("reason_code", "") or ""),
                "stop_reason": str(row.get("stop_reason", "") or ""),
                "steps": int(row["steps"]) if pd.notna(row.get("steps")) else 0,
                "suggested_label": suggested_label(hint_row, files, counts),
                "manual_label": "",
                "patch_files": ";".join(files),
            }
        )
    return rows


def _print_grouped(rows, limit):
    groups = {}
    for row in rows:
        groups.setdefault(row["suggested_label"], []).append(row)
    for label in sorted(groups):
        group = groups[label]
        print(f"{label} ({len(group)})")
        for row in group[:limit]:
            print(
                f"  {row['run_id']} {row['task_id']} {row['model']} "
                f"{row['reason_code']} steps={row['steps']}"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="analysis.label_failures")
    parser.add_argument("--db", default="results/runs.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--runs-dir", default="results/runs")
    parser.add_argument(
        "--out", default="results/analysis/failure_labels.csv"
    )
    parser.add_argument(
        "--print", dest="print_labels", action="store_true"
    )
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args(argv)
    rows = build_label_rows(args.db, args.tasks_dir, args.runs_dir)
    if args.print_labels:
        _print_grouped(rows, args.limit)
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=list(LABEL_COLUMNS)).to_csv(
            out, index=False
        )
        print(f"wrote {len(rows)} rows to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
