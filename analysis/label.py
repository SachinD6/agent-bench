import argparse
import csv
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from analysis.analyze import load_runs, load_tasks
from analysis.label_failures import LABEL_COLUMNS, build_label_rows

LABELS = (
    "wrong_file",
    "right_file_wrong_fix",
    "broke_other_tests",
    "looped",
    "gave_up",
    "edited_tests",
    "ran_out_of_steps",
    "other",
)

_LABEL_SET = frozenset(LABELS)


def default_labels_csv(db_path):
    if "v2" in Path(db_path).name:
        return Path("results/analysis-v2/failure_labels.csv")
    return Path("results/analysis/failure_labels.csv")


def load_existing_labels(path):
    target = Path(path)
    if not target.is_file():
        return {}
    labels = {}
    with target.open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            if not raw:
                continue
            row = {
                key: ("" if value is None else value)
                for key, value in raw.items()
                if key is not None
            }
            run_id = str(row.get("run_id") or "")
            if run_id:
                labels[run_id] = row
    return labels


def _existing_row(existing):
    return {
        column: (existing.get(column) if existing.get(column) is not None else "")
        for column in LABEL_COLUMNS
    }


def merge_labels(candidates, existing):
    existing = existing or {}
    rows = []
    seen = set()
    for candidate in candidates:
        run_id = str(candidate.get("run_id") or "")
        seen.add(run_id)
        prior = existing.get(run_id)
        if prior is None:
            row = dict(candidate)
            for column in LABEL_COLUMNS:
                row.setdefault(column, "")
        else:
            row = _existing_row(prior)
            for key, value in candidate.items():
                if key not in row:
                    row[key] = value
        rows.append(row)
    for run_id, prior in existing.items():
        if run_id not in seen:
            rows.append(_existing_row(prior))
    return rows


def pending_rows(rows):
    return [
        row
        for row in rows
        if not str(row.get("manual_label") or "").strip()
    ]


def write_labels_atomic(path, rows):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(LABEL_COLUMNS)
            for row in rows:
                writer.writerow(
                    [
                        "" if row.get(column) is None else row.get(column, "")
                        for column in LABEL_COLUMNS
                    ]
                )
        os.replace(temp_path, target)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _optional(row, *keys):
    for key in keys:
        if key not in row:
            continue
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, float) and value != value:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _issue_text(task):
    if task is None:
        return ""
    if isinstance(task, str):
        return task
    if isinstance(task, dict):
        return str(task.get("issue_text") or "")
    return str(getattr(task, "issue_text", "") or "")


def _truncate_text(text, limit, note):
    text = str(text or "")
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... ({note}; {len(text)} chars total)"


def _snippet(text):
    return " ".join(str(text or "").split())[:240]


def _record_value(record, key, default=""):
    if isinstance(record, dict):
        value = record.get(key, default)
    else:
        value = getattr(record, key, default)
    return default if value is None else value


def _format_step(record):
    step = _record_value(record, "step", "?")
    tool = (
        _record_value(record, "tool_name")
        or _record_value(record, "tool")
        or "-"
    )
    args = _record_value(record, "tool_args") or _record_value(record, "args")
    result = (
        _record_value(record, "tool_result")
        or _record_value(record, "result")
        or _record_value(record, "error")
    )
    return f"step {step} {tool} {_snippet(args)} -> {_snippet(result)}"


def _header_lines(row):
    lines = [
        f"=== {row.get('run_id', '')} ===",
        f"task_id: {row.get('task_id', '')}",
        f"model: {row.get('model', '')}",
        f"reason_code: {row.get('reason_code', '')}",
        f"stop_reason: {row.get('stop_reason', '')}",
        f"steps: {row.get('steps', '')}",
    ]
    duration = _optional(row, "duration_seconds", "duration")
    if duration is not None:
        lines.append(f"duration_seconds: {duration}")
    prompt_tokens = _optional(row, "prompt_tokens")
    completion_tokens = _optional(row, "completion_tokens")
    token_parts = []
    if prompt_tokens is not None:
        token_parts.append(f"prompt_tokens={prompt_tokens}")
    if completion_tokens is not None:
        token_parts.append(f"completion_tokens={completion_tokens}")
    if token_parts:
        lines.append("tokens: " + " ".join(token_parts))
    cost = _optional(row, "cost_usd", "list_cost_usd", "list_cost")
    if cost is not None:
        lines.append(f"list_cost_usd: {cost}")
    suggested = row.get("suggested_label", "")
    if suggested:
        lines.append(f"suggested_label: {suggested} (hint only)")
    return lines


def _shown_steps(steps, last_n):
    records = list(steps or [])
    if last_n is None:
        return records
    if last_n > 0:
        return records[-last_n:]
    return []


def format_run(row, task, patch_text, steps, last_n):
    lines = _header_lines(row)
    lines.append("Issue:")
    lines.append(_truncate_text(_issue_text(task), 600, "issue truncated"))
    lines.append("Patch:")
    if patch_text and str(patch_text).strip():
        lines.append(
            _truncate_text(patch_text, 4000, "patch truncated")
        )
    else:
        lines.append("no patch")
    lines.append("Last steps:")
    shown = _shown_steps(steps, last_n)
    if shown:
        lines.extend(_format_step(record) for record in shown)
    else:
        lines.append("(no steps shown)")
    return "\n".join(lines)


def print_summary(rows, print_fn=print):
    counts = {}
    unlabelled = Counter()
    for row in rows:
        model = str(row.get("model") or "")
        per_model = counts.setdefault(model, Counter())
        label = str(row.get("manual_label") or "").strip()
        if label:
            per_model[label] += 1
        else:
            unlabelled[model] += 1
    print_fn("Manual labels by model:")
    if not counts:
        print_fn("(no rows)")
        return
    for model in sorted(counts):
        per_model = counts[model]
        ordered = [label for label in LABELS if per_model.get(label)]
        ordered.extend(
            sorted(label for label in per_model if label not in _LABEL_SET)
        )
        parts = ", ".join(
            f"{label}={per_model[label]}" for label in ordered
        )
        print_fn(f"{model}: {parts or 'none'}")
        print_fn(f"{model} unlabelled: {unlabelled.get(model, 0)}")


def _prompt_text():
    lines = ["Choose a manual label:"]
    lines.extend(
        f"{index}. {label}" for index, label in enumerate(LABELS, start=1)
    )
    lines.append("s. skip (or press Enter)")
    lines.append("q. quit")
    return "\n".join(lines)


def _resolve_choice(answer):
    text = str(answer or "").strip()
    lowered = text.lower()
    if not text or lowered in ("s", "skip"):
        return "skip"
    if lowered in ("q", "quit"):
        return "quit"
    if text.isdigit():
        index = int(text)
        if 1 <= index <= len(LABELS):
            return LABELS[index - 1]
        return None
    if lowered in _LABEL_SET:
        return lowered
    return None


def _unpack_context(context):
    if context is None:
        return {}, "", []
    if isinstance(context, dict):
        return (
            context.get("task", {}),
            context.get("patch_text", "") or "",
            context.get("steps") or [],
        )
    task, patch_text, steps = context
    return task, patch_text, steps


def _ask_label(row, *, load_context, input_fn, print_fn, last_n):
    context = load_context(row) if load_context is not None else None
    task, patch_text, steps = _unpack_context(context)
    print_fn(format_run(row, task, patch_text, steps, last_n))
    print_fn(_prompt_text())
    while True:
        try:
            answer = input_fn("Label (number, s, or q): ")
        except EOFError:
            return "quit", None
        choice = _resolve_choice(answer)
        if choice in ("skip", "quit"):
            return choice, None
        if choice is None:
            print_fn(
                "Invalid choice. Enter a number from "
                f"1 to {len(LABELS)}, s, or q."
            )
            print_fn(_prompt_text())
            continue
        return "label", choice


def walk(
    rows,
    *,
    load_context,
    input_fn=input,
    print_fn=print,
    labels_csv=None,
    last_n=8,
    persist=None,
    limit=None,
):
    labelled_now = 0
    skipped = 0
    quit_early = False
    pending = pending_rows(rows)
    if limit is not None and limit >= 0:
        pending = pending[:limit]

    def save():
        if persist is not None:
            persist(rows)
        elif labels_csv is not None:
            write_labels_atomic(labels_csv, rows)

    for row in pending:
        if str(row.get("manual_label") or "").strip():
            continue
        action, label = _ask_label(
            row,
            load_context=load_context,
            input_fn=input_fn,
            print_fn=print_fn,
            last_n=last_n,
        )
        if action == "quit":
            quit_early = True
            break
        if action == "skip":
            skipped += 1
            continue
        if str(row.get("manual_label") or "").strip():
            skipped += 1
            continue
        row["manual_label"] = label
        labelled_now += 1
        save()
    summary = {
        "labelled_now": labelled_now,
        "skipped": skipped,
        "remaining": len(pending_rows(rows)),
        "quit_early": quit_early,
    }
    print_summary(rows, print_fn=print_fn)
    return summary


def _extra_fields(record):
    extras = {}
    duration = record.get("duration_seconds")
    if duration is not None and not (
        isinstance(duration, float) and duration != duration
    ):
        try:
            extras["duration_seconds"] = float(duration)
        except (TypeError, ValueError):
            pass
    for key in ("prompt_tokens", "completion_tokens"):
        value = record.get(key)
        if value is None or (isinstance(value, float) and value != value):
            continue
        extras[key] = int(value)
    cost = record.get("cost_usd")
    if cost is not None and not (
        isinstance(cost, float) and cost != cost
    ):
        extras["cost_usd"] = float(cost)
    for key in ("log_path", "patch_path"):
        value = record.get(key)
        if value:
            extras[key] = str(value)
    return extras


def _run_extras(db_path, tasks_dir):
    frame = load_runs(db_path, tasks_dir)
    if frame.empty:
        return {}
    extras = {}
    for record in frame.to_dict("records"):
        extras[str(record.get("run_id") or "")] = _extra_fields(record)
    return extras


def build_candidate_rows(
    db_path, tasks_dir, runs_dir, *, include_errors=False
):
    rows = build_label_rows(db_path, tasks_dir, runs_dir)
    if not include_errors:
        rows = [
            row
            for row in rows
            if str(row.get("stop_reason") or "") != "error"
        ]
    rows.sort(
        key=lambda row: (
            str(row.get("task_id") or ""),
            str(row.get("model") or ""),
            str(row.get("run_id") or ""),
        )
    )
    # shortcut: extras re-read the runs table; upgrade if this load grows.
    extras = _run_extras(db_path, tasks_dir)
    for row in rows:
        row.update(extras.get(str(row.get("run_id") or ""), {}))
    return rows


def _existing_path(runs_dir, run_id, suffix, db_value):
    candidate = Path(runs_dir) / f"{run_id}{suffix}"
    if candidate.is_file():
        return candidate
    if db_value and Path(str(db_value)).is_file():
        return Path(str(db_value))
    return candidate


def _load_steps(path):
    target = Path(path)
    if not target.is_file():
        return []
    steps = []
    text = target.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            steps.append(record)
    return steps


def _context_loader(tasks_dir, runs_dir):
    tasks = load_tasks(tasks_dir)

    def load_context(row):
        task = tasks.get(str(row.get("task_id") or ""), {})
        run_id = str(row.get("run_id") or "")
        patch_path = _existing_path(
            runs_dir, run_id, ".patch", row.get("patch_path")
        )
        patch_text = ""
        if patch_path.is_file():
            patch_text = patch_path.read_text(
                encoding="utf-8", errors="replace"
            )
        log_path = _existing_path(
            runs_dir, run_id, ".jsonl", row.get("log_path")
        )
        return task, patch_text, _load_steps(log_path)

    return load_context


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="analysis.label",
        description="Interactively label failed runs.",
    )
    parser.add_argument("--db", default="results/runs-v2.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--runs-dir", default="results/runs-v2")
    parser.add_argument(
        "--labels-csv",
        default=None,
        help=(
            "Manual labels CSV. Defaults beside the DB: "
            "results/analysis-v2/failure_labels.csv for a v2 DB, "
            "else results/analysis/failure_labels.csv."
        ),
    )
    parser.add_argument("--last-n", type=int, default=8)
    parser.add_argument("--include-errors", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args(argv)

    labels_path = (
        Path(args.labels_csv)
        if args.labels_csv
        else default_labels_csv(args.db)
    )
    existed = labels_path.is_file()
    existing = load_existing_labels(labels_path)
    candidates = build_candidate_rows(
        args.db,
        args.tasks_dir,
        args.runs_dir,
        include_errors=args.include_errors,
    )
    rows = merge_labels(candidates, existing)
    if args.summary:
        print_summary(rows)
        return 0
    if not existed:
        write_labels_atomic(labels_path, rows)
    walk(
        rows,
        load_context=_context_loader(args.tasks_dir, args.runs_dir),
        labels_csv=labels_path,
        last_n=args.last_n,
        limit=args.limit,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
