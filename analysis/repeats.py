import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from statsmodels.stats.contingency_tables import mcnemar

from analysis.analyze import load_runs, wilson_ci

PASS_COLUMNS = [
    "model",
    "k",
    "n_units",
    "passed_units",
    "rate",
    "ci_low",
    "ci_high",
    "tasks_included",
    "tasks_excluded",
]

MCNEMAR_COLUMNS = [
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


def genuine(df):
    # Provider-blocked rows are not model attempts.
    if df.empty:
        return df
    mask = pd.Series(True, index=df.index)
    if "status" in df.columns:
        mask = mask & (df["status"] == "completed")
    if "stop_reason" in df.columns:
        stop = df["stop_reason"].fillna("").astype(str).str.strip()
        mask = mask & (stop != "error")
    return df[mask]


def pass_at_k(df, k):
    if k < 1:
        raise ValueError("k must be at least 1")
    if df.empty:
        return pd.DataFrame(columns=PASS_COLUMNS)
    rows = []
    for model, model_rows in df.groupby("model", sort=True):
        counts = genuine(model_rows).groupby("task_id")["passed"].agg(
            ["size", "sum"]
        )
        if k == 1:
            n_units = int(counts["size"].sum())
            passed_units = int(counts["sum"].sum())
            tasks_included = int(len(counts))
        else:
            complete = counts[counts["size"] == k]
            n_units = int(len(complete))
            passed_units = int((complete["sum"] > 0).sum())
            tasks_included = n_units
        low, high = wilson_ci(passed_units, n_units)
        rows.append(
            {
                "model": str(model),
                "k": k,
                "n_units": n_units,
                "passed_units": passed_units,
                "rate": passed_units / n_units if n_units else 0.0,
                "ci_low": low,
                "ci_high": high,
                "tasks_included": tasks_included,
                "tasks_excluded": int(model_rows["task_id"].nunique())
                - tasks_included,
            }
        )
    return pd.DataFrame(rows, columns=PASS_COLUMNS)


def _outcomes(frame):
    return frame.groupby(["task_id", "seed"], sort=False)["passed"].any()


def _paired(comp, model_a, model_b):
    left = _outcomes(comp[comp["model"] == model_a])
    right = _outcomes(comp[comp["model"] == model_b])
    return pd.concat({"a": left, "b": right}, axis=1, join="inner")


def _odds_ratio(a_pass_only, b_pass_only):
    if b_pass_only == 0:
        return float("inf") if a_pass_only else float("nan")
    return a_pass_only / b_pass_only


def _mcnemar_row(model_a, model_b, paired):
    a_pass = paired["a"].astype(bool)
    b_pass = paired["b"].astype(bool)
    a_pass_only = int((a_pass & ~b_pass).sum())
    b_pass_only = int((~a_pass & b_pass).sum())
    exact = a_pass_only + b_pass_only <= 25
    if a_pass_only + b_pass_only == 0:
        p_value = 1.0
    else:
        table = [
            [int((a_pass & b_pass).sum()), a_pass_only],
            [b_pass_only, int((~a_pass & ~b_pass).sum())],
        ]
        p_value = float(mcnemar(table, exact=exact).pvalue)
    return {
        "model_a": str(model_a),
        "model_b": str(model_b),
        "n_pairs": int(len(paired)),
        "a_pass_only": a_pass_only,
        "b_pass_only": b_pass_only,
        "risk_difference": float(a_pass.mean() - b_pass.mean()),
        "odds_ratio": _odds_ratio(a_pass_only, b_pass_only),
        "p_value": p_value,
        "exact": bool(exact),
    }


def pairwise_mcnemar(df):
    comp = genuine(df)
    if comp.empty:
        return pd.DataFrame(columns=MCNEMAR_COLUMNS)
    models = sorted(comp["model"].unique())
    rows = []
    for index, model_a in enumerate(models):
        for model_b in models[index + 1 :]:
            paired = _paired(comp, model_a, model_b)
            if len(paired) < 2:
                continue
            rows.append(_mcnemar_row(model_a, model_b, paired))
    out = pd.DataFrame(rows, columns=MCNEMAR_COLUMNS)
    if out.empty:
        return out
    return out.sort_values(
        ["p_value", "model_a", "model_b"], na_position="last"
    ).reset_index(drop=True)


def task_level_pass3(df):
    columns = ["model", "task_id", "passed_any"]
    comp = genuine(df)
    if comp.empty:
        return pd.DataFrame(columns=columns)
    rows = []
    for (model, task_id), grp in comp.groupby(
        ["model", "task_id"], sort=True
    ):
        if len(grp) == 3:
            rows.append(
                {
                    "model": str(model),
                    "task_id": str(task_id),
                    "passed_any": bool(grp["passed"].any()),
                }
            )
    return pd.DataFrame(rows, columns=columns)


def chart_pass_at_k(summary, path):
    fig, ax = plt.subplots()
    ks = [k for k in (1, 3) if k in set(summary["k"])]
    models = sorted(summary["model"].unique()) if ks else []
    if models:
        width = 0.8 / len(ks)
        for offset, k in enumerate(ks):
            subset = summary[summary["k"] == k].set_index("model")
            subset = subset.reindex(models)
            x = np.arange(len(models)) + (offset - (len(ks) - 1) / 2) * width
            lower = (subset["rate"] - subset["ci_low"]).clip(lower=0)
            upper = (subset["ci_high"] - subset["rate"]).clip(lower=0)
            ax.bar(
                x,
                subset["rate"],
                width=width,
                yerr=[lower, upper],
                capsize=4,
                label=f"pass@{k}",
            )
        ax.set_xticks(np.arange(len(models)), models)
        ax.set_ylim(0, 1)
        ax.legend()
    title = " and ".join(f"pass@{k}" for k in ks) or "pass@k"
    ax.set_title(f"{title} by model (95% Wilson CI)")
    ax.set_ylabel("pass rate")
    ax.tick_params(axis="x", rotation=30)
    for label in ax.get_xticklabels():
        label.set_ha("right")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="analysis.repeats")
    parser.add_argument("--db", required=True)
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--out", default="results/analysis-repeats")
    parser.add_argument("--k", type=int, default=3)
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    df = load_runs(args.db, args.tasks_dir)
    summary = pd.concat(
        [pass_at_k(df, k) for k in sorted({1, args.k})],
        ignore_index=True,
    )
    summary.to_csv(out / "pass_at_k.csv", index=False)
    pairwise = pairwise_mcnemar(df)
    pairwise.to_csv(out / "pairwise_mcnemar.csv", index=False)
    chart_pass_at_k(summary, out / "pass_at_k.png")
    print(pairwise.to_json(orient="records", indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
