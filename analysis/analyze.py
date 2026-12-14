import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from statsmodels.stats.proportion import proportion_confint

KNOWLEDGE_CUTOFFS = {
    "deepseek-v4.1-flash": "2025-05",
    "minimax-m3": "2025-01",
}

_BUCKETS = ("before_cutoff", "after_cutoff", "unknown_cutoff")

_MODEL_COLUMNS = [
    "model",
    "n",
    "passed",
    "pass_rate",
    "ci_low",
    "ci_high",
    "total_list_cost",
    "total_billed",
    "total_allowance",
    "cost_per_solved",
    "avg_steps",
    "median_steps",
    "avg_duration_seconds",
    "prompt_tokens",
    "completion_tokens",
]


def load_tasks(tasks_dir):
    tasks = {}
    for path in sorted(Path(tasks_dir).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        tasks[str(data["id"])] = data
    return tasks


def load_runs(db_path, tasks_dir):
    tasks = load_tasks(tasks_dir)
    conn = sqlite3.connect(str(db_path))
    try:
        df = pd.read_sql_query("SELECT * FROM runs", conn)
    finally:
        conn.close()
    if df.empty:
        return df
    df["passed"] = df["passed"].astype(bool)
    df["repo"] = df["task_id"].map(
        lambda task_id: tasks.get(str(task_id), {}).get("repo")
    )
    df["merged_at"] = df["task_id"].map(
        lambda task_id: tasks.get(str(task_id), {}).get("merged_at")
    )
    df["started_at"] = pd.to_datetime(
        df["started_at"], utc=True, errors="coerce"
    )
    df["finished_at"] = pd.to_datetime(
        df["finished_at"], utc=True, errors="coerce"
    )
    df["duration_seconds"] = (
        df["finished_at"] - df["started_at"]
    ).dt.total_seconds()
    return df


def wilson_ci(passed, n):
    if not n:
        return (0.0, 1.0)
    low, high = proportion_confint(
        int(passed), int(n), alpha=0.05, method="wilson"
    )
    return (float(low), float(high))


def _completed(df):
    if df.empty or "status" not in df.columns:
        return df
    # Provider-blocked rows are not model attempts.
    mask = df["status"] == "completed"
    if "stop_reason" in df.columns:
        stop = df["stop_reason"].fillna("").astype(str).str.strip()
        mask = mask & (stop != "error")
    return df[mask]


def _model_row(model, grp):
    passed = int(grp["passed"].sum())
    n = len(grp)
    low, high = wilson_ci(passed, n)
    total_list = float(grp["cost_usd"].sum())
    return {
        "model": model,
        "n": n,
        "passed": passed,
        "pass_rate": passed / n if n else 0.0,
        "ci_low": low,
        "ci_high": high,
        "total_list_cost": total_list,
        "total_billed": float(grp["billed_usd"].sum()),
        "total_allowance": float(grp["allowance_usd"].sum()),
        "cost_per_solved": total_list / passed if passed else float("nan"),
        "avg_steps": float(grp["steps"].mean()) if n else float("nan"),
        "median_steps": float(grp["steps"].median()) if n else float("nan"),
        "avg_duration_seconds": (
            float(grp["duration_seconds"].mean()) if n else float("nan")
        ),
        "prompt_tokens": int(grp["prompt_tokens"].sum()),
        "completion_tokens": int(grp["completion_tokens"].sum()),
    }


def summarize_by_model(df):
    comp = _completed(df)
    rows = [
        _model_row(str(model), grp)
        for model, grp in comp.groupby("model", sort=True)
    ]
    out = pd.DataFrame(rows, columns=_MODEL_COLUMNS)
    if out.empty:
        return out
    return (
        out.sort_values(
            ["pass_rate", "cost_per_solved", "model"],
            ascending=[False, True, True],
            na_position="last",
        )
        .reset_index(drop=True)
    )


def summarize_by_task(df):
    comp = _completed(df)
    rows = []
    for task_id, grp in comp.groupby("task_id", sort=True):
        passed = int(grp["passed"].sum())
        rows.append(
            {
                "task_id": str(task_id),
                "repo": _first(grp, "repo"),
                "merged_at": _first(grp, "merged_at"),
                "n_models": int(grp["model"].nunique()),
                "passed_count": passed,
                "pass_rate": passed / len(grp) if len(grp) else 0.0,
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "task_id",
            "repo",
            "merged_at",
            "n_models",
            "passed_count",
            "pass_rate",
        ],
    )


def _first(grp, column):
    if column not in grp.columns:
        return None
    values = grp[column].dropna()
    return values.iloc[0] if len(values) else None


def reason_breakdown(df):
    comp = _completed(df)
    if comp.empty:
        return pd.DataFrame(columns=["model", "reason_code", "count"])
    out = (
        comp.groupby(["model", "reason_code"])
        .size()
        .rename("count")
        .reset_index()
    )
    return out.sort_values(
        ["model", "count", "reason_code"],
        ascending=[True, False, True],
    ).reset_index(drop=True)


def _bucket(model, merged_at):
    cutoff = KNOWLEDGE_CUTOFFS.get(str(model))
    if cutoff is None or merged_at is None or pd.isna(merged_at):
        return "unknown_cutoff"
    month = str(merged_at)[:7]
    if len(month) != 7 or month[4] != "-":
        return "unknown_cutoff"
    return "before_cutoff" if month < cutoff else "after_cutoff"


def contamination_split(df):
    comp = _completed(df)
    rows = []
    for model, grp in sorted(comp.groupby("model", sort=True)):
        buckets = [
            _bucket(model, merged) for merged in grp["merged_at"]
        ]
        for bucket in _BUCKETS:
            mask = [name == bucket for name in buckets]
            sub = grp[mask] if mask else grp.iloc[[]]
            rows.append(
                {
                    "model": str(model),
                    "bucket": bucket,
                    "n": int(len(sub)),
                    "passed": int(sub["passed"].sum()) if len(sub) else 0,
                }
            )
    return pd.DataFrame(rows, columns=["model", "bucket", "n", "passed"])


def _best_model(by_model):
    if by_model is None or by_model.empty:
        return None
    ranked = by_model.sort_values(
        ["pass_rate", "cost_per_solved", "model"],
        ascending=[False, True, True],
        na_position="last",
    )
    return str(ranked.iloc[0]["model"])


def headline(df, by_model):
    comp = _completed(df)
    passed = int(comp["passed"].sum()) if len(comp) else 0
    low, high = wilson_ci(passed, len(comp))
    result = {
        "n_runs": int(len(comp)),
        "n_tasks": int(comp["task_id"].nunique()) if len(comp) else 0,
        "n_models": int(comp["model"].nunique()) if len(comp) else 0,
        "overall_passed": passed,
        "overall_pass_rate": passed / len(comp) if len(comp) else 0.0,
        "overall_ci_low": low,
        "overall_ci_high": high,
        "best_model": _best_model(by_model),
        "total_list_cost": (
            float(comp["cost_usd"].sum()) if len(comp) else 0.0
        ),
        "total_billed": (
            float(comp["billed_usd"].sum()) if len(comp) else 0.0
        ),
        "total_allowance": (
            float(comp["allowance_usd"].sum()) if len(comp) else 0.0
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    if not df.empty and "status" in df.columns:
        counts = df["status"].value_counts().to_dict()
        skipped = int(
            sum(
                count
                for status, count in counts.items()
                if str(status).startswith("skipped")
            )
        )
        errors = int(counts.get("error", 0))
        if skipped:
            result["n_skipped"] = skipped
        if errors:
            result["n_error"] = errors
    return result


def _finish(fig, ax, title, ylabel, path):
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    ax.tick_params(axis="x", rotation=30)
    for label in ax.get_xticklabels():
        label.set_ha("right")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def _chart_pass_rate(by_model, path):
    fig, ax = plt.subplots()
    if not by_model.empty:
        lower = (by_model["pass_rate"] - by_model["ci_low"]).clip(lower=0)
        upper = (by_model["ci_high"] - by_model["pass_rate"]).clip(lower=0)
        ax.bar(
            by_model["model"],
            by_model["pass_rate"],
            yerr=[lower, upper],
            capsize=4,
        )
        ax.set_ylim(0, 1)
    _finish(fig, ax, "Pass rate by model (95% Wilson CI)", "pass rate", path)


def _chart_cost_per_solved(by_model, path):
    fig, ax = plt.subplots()
    known = by_model.dropna(subset=["cost_per_solved"])
    if not known.empty:
        ax.bar(known["model"], known["cost_per_solved"])
    _finish(fig, ax, "List cost per solved task", "USD per solved", path)


def _chart_steps(df, by_model, path):
    fig, ax = plt.subplots()
    comp = _completed(df)
    models = [str(name) for name in by_model["model"]] if not by_model.empty else []
    data = [
        comp.loc[comp["model"] == model, "steps"].tolist()
        for model in models
    ]
    data = [values for values in data if values]
    labels = models[: len(data)]
    if data:
        ax.boxplot(data, tick_labels=labels)
    _finish(fig, ax, "Steps by model", "steps", path)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="analysis.analyze")
    parser.add_argument("--db", default="results/runs.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--runs-dir", default="results/runs")
    parser.add_argument("--out", default="results/analysis")
    args = parser.parse_args(argv)

    from analysis.label_failures import LABEL_COLUMNS, build_label_rows

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    df = load_runs(args.db, args.tasks_dir)
    by_model = summarize_by_model(df)
    by_model.to_csv(out / "summary_by_model.csv", index=False)
    summarize_by_task(df).to_csv(out / "summary_by_task.csv", index=False)
    reason_breakdown(df).to_csv(out / "reason_breakdown.csv", index=False)
    contamination_split(df).to_csv(out / "contamination.csv", index=False)

    label_rows = build_label_rows(args.db, args.tasks_dir, args.runs_dir)
    pd.DataFrame(label_rows, columns=list(LABEL_COLUMNS)).to_csv(
        out / "failure_labels.csv", index=False
    )

    _chart_pass_rate(by_model, out / "pass_rate_by_model.png")
    _chart_cost_per_solved(by_model, out / "cost_per_solved.png")
    _chart_steps(df, by_model, out / "steps_by_model.png")

    result = headline(df, by_model)
    text = json.dumps(result, indent=2)
    (out / "headline.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
