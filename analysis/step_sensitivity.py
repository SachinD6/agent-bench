import argparse
import json
import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from analysis.analyze import wilson_ci
from harness.run import default_config_hash

_METRICS = ("graded_at_cap", "graded_as_submitted")
_BASE_COLUMNS = [
    "run_id",
    "task_id",
    "model",
    "config_hash",
    "status",
    "passed",
    "reason_code",
    "stop_reason",
    "submitted",
    "graded_as_submitted",
    "graded_at_cap",
    "step_cap",
    "temperature",
    "source_config_hash",
]
_SUMMARY_COLUMNS = [
    "step_cap",
    "model",
    "metric",
    "n",
    "passed",
    "pass_rate",
    "ci_low",
    "ci_high",
]


def _model_list(models):
    if isinstance(models, str):
        return tuple(
            part.strip() for part in models.split(",") if part.strip()
        )
    return tuple(str(model) for model in models)


def _legacy_hash():
    return default_config_hash(
        max_steps=18, timeout_seconds=600.0, command_timeout=120
    )


def _read_runs(path):
    db_path = Path(path)
    if not db_path.exists():
        return pd.DataFrame(columns=_BASE_COLUMNS)
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT * FROM runs", conn)
    except sqlite3.Error:
        return pd.DataFrame(columns=_BASE_COLUMNS)
    finally:
        conn.close()


def _genuine(df):
    if df.empty:
        return df
    mask = pd.Series(True, index=df.index)
    if "status" in df.columns:
        mask = mask & (df["status"] == "completed")
    if "stop_reason" in df.columns:
        mask = mask & (df["stop_reason"] != "error")
    return df[mask]


def _ensure_columns(df):
    out = df.copy()
    for column in _BASE_COLUMNS:
        if column not in out.columns:
            out[column] = None
    return out


def _legacy_rows(df, models):
    if df.empty:
        return pd.DataFrame(columns=_BASE_COLUMNS)
    legacy_hash = _legacy_hash()
    genuine = _ensure_columns(_genuine(df))
    mask = genuine["config_hash"].eq(legacy_hash) & genuine["model"].isin(
        models
    )
    out = genuine[mask].copy()
    passed = out["passed"].fillna(0).astype(bool)
    out["step_cap"] = 18
    out["graded_at_cap"] = passed.astype(int)
    out["graded_as_submitted"] = (
        passed & out["stop_reason"].eq("submitted")
    ).astype(int)
    out["submitted"] = out["stop_reason"].eq("submitted").astype(int)
    return out


def _dual_rows(df, models):
    if df.empty:
        return pd.DataFrame(columns=_BASE_COLUMNS)
    out = _genuine(df)
    out = _ensure_columns(out[out["model"].isin(models)])
    out["step_cap"] = pd.to_numeric(out["step_cap"], errors="coerce")
    out = out[out["step_cap"].notna()].copy()
    if out.empty:
        return out
    out["step_cap"] = out["step_cap"].astype(int)
    passed = out["passed"].fillna(0).astype(bool)
    stored_submitted = (
        out["submitted"].fillna(0).astype(bool)
        | out["stop_reason"].eq("submitted")
    )
    out["submitted"] = stored_submitted.astype(int)
    for column, fallback in (
        ("graded_at_cap", passed.astype(int)),
        (
            "graded_as_submitted",
            (passed & stored_submitted).astype(int),
        ),
    ):
        stored = pd.to_numeric(out[column], errors="coerce")
        out[column] = stored.fillna(fallback).astype(int)
    return out


def load_cap_rows(v2_db, v3_db, models):
    model_tuple = _model_list(models)
    frames = [
        frame
        for frame in (
            _legacy_rows(_read_runs(v2_db), model_tuple),
            _dual_rows(_read_runs(v3_db), model_tuple),
        )
        if not frame.empty
    ]
    if not frames:
        return pd.DataFrame(columns=_BASE_COLUMNS)
    merged = pd.concat(frames, ignore_index=True, sort=False)
    merged = _ensure_columns(merged)
    merged["step_cap"] = pd.to_numeric(
        merged["step_cap"], errors="coerce"
    ).astype(int)
    sort_columns = [
        column
        for column in ("step_cap", "model", "task_id", "run_id")
        if column in merged.columns
    ]
    if sort_columns:
        merged = merged.sort_values(sort_columns, kind="mergesort")
    return merged.reset_index(drop=True)


def _metric_passed(grp, metric):
    values = pd.to_numeric(grp[metric], errors="coerce").fillna(0)
    return int(values.astype(bool).sum())


def summarize_caps(df):
    if df is None or df.empty:
        return pd.DataFrame(columns=_SUMMARY_COLUMNS)
    genuine = _genuine(df)
    rows = []
    for (cap, model), grp in genuine.groupby(
        ["step_cap", "model"], sort=True
    ):
        for metric in _METRICS:
            passed = _metric_passed(grp, metric)
            low, high = wilson_ci(passed, len(grp))
            rows.append(
                {
                    "step_cap": int(cap),
                    "model": str(model),
                    "metric": metric,
                    "n": int(len(grp)),
                    "passed": passed,
                    "pass_rate": passed / len(grp) if len(grp) else 0.0,
                    "ci_low": low,
                    "ci_high": high,
                }
            )
    out = pd.DataFrame(rows, columns=_SUMMARY_COLUMNS)
    if out.empty:
        return out
    return out.sort_values(
        ["step_cap", "model"], kind="mergesort"
    ).reset_index(drop=True)


def no_patch_counts(df):
    columns = ["step_cap", "model", "reason_code", "count"]
    if df is None or df.empty:
        return pd.DataFrame(columns=columns)
    genuine = _genuine(df)
    selected = genuine[genuine["reason_code"] == "no_patch"]
    if selected.empty:
        return pd.DataFrame(columns=columns)
    out = (
        selected.groupby(["step_cap", "model", "reason_code"], sort=True)
        .size()
        .rename("count")
        .reset_index()
    )
    out["step_cap"] = pd.to_numeric(
        out["step_cap"], errors="coerce"
    ).astype(int)
    return out[columns].reset_index(drop=True)


def _write_curve(summary, path):
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
    titles = {
        "graded_at_cap": "Graded at cap",
        "graded_as_submitted": "Graded as submitted",
    }
    models = (
        sorted(summary["model"].unique().tolist())
        if not summary.empty
        else []
    )
    for ax, metric in zip(axes, _METRICS, strict=True):
        ax.set_title(titles[metric])
        ax.set_xlabel("step cap")
        ax.set_ylim(0, 1)
        if summary.empty:
            continue
        subset = summary[summary["metric"] == metric]
        for model in models:
            rows = subset[subset["model"] == model].sort_values("step_cap")
            if rows.empty:
                continue
            lower = rows["pass_rate"] - rows["ci_low"]
            upper = rows["ci_high"] - rows["pass_rate"]
            ax.errorbar(
                rows["step_cap"],
                rows["pass_rate"],
                yerr=[lower, upper],
                marker="o",
                linestyle="-" if metric == "graded_at_cap" else "--",
                capsize=3,
                label=str(model),
            )
        ax.legend()
    axes[0].set_ylabel("pass rate")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def _per_cap_overall(df):
    result = {}
    if df is None or df.empty:
        return result
    for cap, grp in _genuine(df).groupby("step_cap", sort=True):
        entry = {}
        for metric in _METRICS:
            passed = _metric_passed(grp, metric)
            entry[metric] = {
                "n": int(len(grp)),
                "passed": passed,
                "pass_rate": passed / len(grp) if len(grp) else 0.0,
            }
        result[str(int(cap))] = entry
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="analysis.step_sensitivity")
    parser.add_argument("--v2-db", default="results/runs-v2.sqlite")
    parser.add_argument("--v3-db", default="results/runs-v3.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--out", default="results/analysis-v3")
    parser.add_argument(
        "--models",
        default=(
            "muse-ember-1.1-free,deepseek-v4.1-flash,glm-5.3-flash"
        ),
    )
    args = parser.parse_args(argv)

    models = _model_list(args.models)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    df = load_cap_rows(args.v2_db, args.v3_db, models)
    summary = summarize_caps(df)
    summary.to_csv(out / "step_sensitivity.csv", index=False)
    no_patch_counts(df).to_csv(out / "no_patch_counts.csv", index=False)
    _write_curve(summary, out / "step_cap_curve.png")
    payload = {
        "per_cap_overall": _per_cap_overall(df),
        "models": list(models),
        "n_rows": int(len(df)),
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
