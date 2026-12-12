import argparse
import csv
import html
import json
import shutil
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

CHARTS = (
    (
        "pass_rate_by_model.png",
        "Pass rate by model",
        "Bar chart of pass rate by model with 95 percent Wilson "
        "confidence intervals",
    ),
    (
        "cost_per_solved.png",
        "List cost per solved task",
        "Bar chart of list cost per solved task by model",
    ),
    (
        "steps_by_model.png",
        "Steps by model",
        "Box plot of steps used per run by model",
    ),
)

_CSS = """
body { font-family: system-ui, sans-serif; margin: 0; color: #1a1a1a; }
main, header .inner, footer .inner { max-width: 960px; margin: 0 auto; padding: 1rem; }
table { border-collapse: collapse; width: 100%; margin: 0.5rem 0 1rem; }
caption { caption-side: top; text-align: left; font-weight: 700; padding: 0.5rem 0; }
th, td { border: 1px solid #bbb; padding: 0.35rem 0.5rem; text-align: left; }
thead th { background: #eee; }
figure { margin: 1rem 0; }
figure img { max-width: 100%; height: auto; }
figcaption { font-weight: 700; margin-top: 0.35rem; }
.controls {
  display: flex; flex-wrap: wrap; gap: 1rem;
  align-items: end; margin: 1rem 0;
}
.controls .field { display: flex; flex-direction: column; gap: 0.25rem; }
section.task { border-top: 1px solid #bbb; padding: 1rem 0; }
section.task[hidden] { display: none; }
.issue { white-space: pre-wrap; }
.chips { list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: 0.5rem; }
.chip { border: 1px solid #888; border-radius: 999px; padding: 0.2rem 0.6rem; }
.chip.passed { border-color: #1e7d32; background: #e8f5e9; }
.chip.failed { border-color: #b3261e; background: #fdecea; }
:focus-visible { outline: 3px solid #005fcc; outline-offset: 2px; }
dt { font-weight: 700; }
dd { margin: 0 0 0.5rem; }
dl.stats {
  display: grid; gap: 0.5rem;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
}
""".strip()

_JS = """
(function () {
  var search = document.getElementById("task-search");
  var repo = document.getElementById("task-repo-filter");
  var result = document.getElementById("task-result-filter");
  var count = document.getElementById("task-count");
  var sections = Array.prototype.slice.call(
    document.querySelectorAll("section.task")
  );
  function apply() {
    var q = search.value.trim().toLowerCase();
    var selectedRepo = repo.value;
    var selectedResult = result.value;
    var visible = 0;
    sections.forEach(function (section) {
      var matchesSearch =
        !q || section.textContent.toLowerCase().indexOf(q) !== -1;
      var matchesRepo =
        !selectedRepo || section.getAttribute("data-repo") === selectedRepo;
      var passedCount = parseInt(
        section.getAttribute("data-passed-count") || "0",
        10
      );
      var matchesResult =
        selectedResult === "all" ||
        (selectedResult === "passed-any" && passedCount > 0) ||
        (selectedResult === "failed-all" && passedCount === 0);
      var show = matchesSearch && matchesRepo && matchesResult;
      section.hidden = !show;
      if (show) {
        visible += 1;
      }
    });
    count.textContent = visible + " of " + sections.length + " tasks shown";
  }
  [search, repo, result].forEach(function (el) {
    el.addEventListener("input", apply);
    el.addEventListener("change", apply);
  });
  apply();
})();
""".strip()


def _esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def _pct(rate):
    value = _float_or_none(rate)
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _money(value):
    amount = _float_or_none(value)
    return "n/a" if amount is None else f"${amount:.4f}"


def _num(value, digits=1):
    number = _float_or_none(value)
    return "n/a" if number is None else f"{number:.{digits}f}"


def _float_or_none(raw):
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _int_or_none(raw):
    value = _float_or_none(raw)
    return None if value is None else int(value)


def _ensure_analysis(analysis_dir, db, tasks_dir):
    needed = ["headline.json", "summary_by_model.csv"]
    needed.extend(name for name, _, _ in CHARTS)
    if all((analysis_dir / name).is_file() for name in needed):
        return
    from analysis.analyze import main as analyze_main

    analyze_main(
        [
            "--db",
            str(db),
            "--tasks-dir",
            str(tasks_dir),
            "--out",
            str(analysis_dir),
        ]
    )


def _load_headline(analysis_dir):
    return json.loads((analysis_dir / "headline.json").read_text("utf-8"))


def _load_by_model(analysis_dir):
    path = analysis_dir / "summary_by_model.csv"
    rows = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows.append(
                {
                    "model": row.get("model", ""),
                    "n": _int_or_none(row.get("n")),
                    "passed": _int_or_none(row.get("passed")),
                    "pass_rate": _float_or_none(row.get("pass_rate")),
                    "ci_low": _float_or_none(row.get("ci_low")),
                    "ci_high": _float_or_none(row.get("ci_high")),
                    "total_list_cost": _float_or_none(
                        row.get("total_list_cost")
                    ),
                    "total_billed": _float_or_none(row.get("total_billed")),
                    "total_allowance": _float_or_none(
                        row.get("total_allowance")
                    ),
                    "cost_per_solved": _float_or_none(
                        row.get("cost_per_solved")
                    ),
                    "avg_steps": _float_or_none(row.get("avg_steps")),
                    "median_steps": _float_or_none(row.get("median_steps")),
                    "avg_duration_seconds": _float_or_none(
                        row.get("avg_duration_seconds")
                    ),
                    "prompt_tokens": _int_or_none(
                        row.get("prompt_tokens")
                    ),
                    "completion_tokens": _int_or_none(
                        row.get("completion_tokens")
                    ),
                }
            )
    return rows


def _load_tasks(tasks_dir):
    tasks = {}
    for path in sorted(Path(tasks_dir).glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        tasks[str(data.get("id") or path.stem)] = data
    return tasks


def _query_completed(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT task_id, model, passed, reason_code, stop_reason, "
            "steps, cost_usd FROM runs WHERE status = 'completed' "
            "ORDER BY task_id, model"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _by_task(rows, tasks):
    groups = {}
    for row in rows:
        result = {
            "model": str(row.get("model") or ""),
            "passed": bool(row.get("passed")),
            "reason_code": str(row.get("reason_code") or ""),
            "stop_reason": str(row.get("stop_reason") or ""),
            "steps": int(row.get("steps") or 0),
            "list_cost": float(row.get("cost_usd") or 0.0),
        }
        groups.setdefault(str(row.get("task_id") or ""), []).append(result)
    by_task = []
    for task_id in sorted(groups):
        task = tasks.get(task_id, {})
        results = sorted(groups[task_id], key=lambda item: item["model"])
        passed_count = sum(1 for item in results if item["passed"])
        by_task.append(
            {
                "task_id": task_id,
                "repo": str(task.get("repo") or ""),
                "merged_at": str(task.get("merged_at") or ""),
                "pr_url": str(task.get("pr_url") or ""),
                "issue_text": str(task.get("issue_text") or ""),
                "fail_to_pass_count": len(task.get("fail_to_pass") or []),
                "passed_count": passed_count,
                "n_models": len(results),
                "results": results,
            }
        )
    return by_task


def _failure_stats(rows):
    reasons = Counter(str(row.get("reason_code") or "") for row in rows)
    stops = Counter(str(row.get("stop_reason") or "") for row in rows)
    overlap = sum(
        1
        for row in rows
        if row.get("reason_code") == "no_patch"
        and row.get("stop_reason") == "max_steps"
    )
    failed = sum(1 for row in rows if not row.get("passed"))
    return {
        "reasons": reasons,
        "stops": stops,
        "overlap": overlap,
        "failed": failed,
        "n": len(rows),
    }


def _pending_labels(analysis_dir, failed_count):
    path = analysis_dir / "failure_labels.csv"
    if not path.is_file():
        return failed_count
    with path.open(newline="", encoding="utf-8") as handle:
        return sum(
            1
            for row in csv.DictReader(handle)
            if not str(row.get("manual_label") or "").strip()
        )


def _copy_charts(analysis_dir, out_dir):
    dest = out_dir / "charts"
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for name, _, _ in CHARTS:
        source = analysis_dir / name
        if source.is_file():
            shutil.copy2(source, dest / name)
            copied.append(name)
    return copied


def _headline_line(headline):
    passed = headline.get("overall_passed")
    runs = headline.get("n_runs")
    return (
        f"{_esc(passed)} of {_esc(runs)} runs passed "
        f"({_pct(headline.get('overall_pass_rate'))}, "
        f"95% Wilson CI {_pct(headline.get('overall_ci_low'))} to "
        f"{_pct(headline.get('overall_ci_high'))}) at "
        f"{_esc(_money(headline.get('total_list_cost')))} list cost."
    )


def _summary_section(headline):
    best = headline.get("best_model") or "none"
    stats = [
        ("Completed runs", headline.get("n_runs")),
        ("Tasks", headline.get("n_tasks")),
        ("Models", headline.get("n_models")),
        (
            "Overall pass rate",
            f"{_pct(headline.get('overall_pass_rate'))} "
            f"(95% Wilson CI {_pct(headline.get('overall_ci_low'))} to "
            f"{_pct(headline.get('overall_ci_high'))})",
        ),
        ("Best model", best),
        ("List cost", _money(headline.get("total_list_cost"))),
        ("Billed", _money(headline.get("total_billed"))),
        ("Allowance consumed", _money(headline.get("total_allowance"))),
    ]
    items = "".join(
        f"<div><dt>{_esc(label)}</dt><dd>{_esc(value)}</dd></div>"
        for label, value in stats
    )
    return (
        '<section id="summary" aria-labelledby="summary-heading">'
        '<h2 id="summary-heading">Summary</h2>'
        f'<dl class="stats">{items}</dl>'
        f"<p>Best model by pass rate is {_esc(best)}. "
        "Treat the ranking as uncertain. The Wilson intervals at this "
        "sample size overlap for the leading models.</p>"
        "</section>"
    )


def _model_table(by_model):
    rows = "".join(_model_row(row) for row in by_model)
    if not rows:
        rows = '<tr><td colspan="9">No completed runs.</td></tr>'
    return (
        '<section id="models" aria-labelledby="models-heading">'
        '<h2 id="models-heading">Model results</h2>'
        "<table>"
        "<caption>Completed runs by model</caption>"
        "<thead><tr>"
        '<th scope="col">Model</th>'
        '<th scope="col">Passed</th>'
        '<th scope="col">Pass rate</th>'
        '<th scope="col">95% Wilson CI</th>'
        '<th scope="col">List cost</th>'
        '<th scope="col">Cost per solved</th>'
        '<th scope="col">Allowance</th>'
        '<th scope="col">Avg steps</th>'
        '<th scope="col">Avg duration</th>'
        "</tr></thead>"
        f"<tbody>{rows}</tbody>"
        "</table></section>"
    )


def _model_row(row):
    passed_n = f"{row.get('passed')}/{row.get('n')}"
    ci = (
        f"{_pct(row.get('ci_low'))} to {_pct(row.get('ci_high'))}"
    )
    cells = [
        row.get("model", ""),
        passed_n,
        _pct(row.get("pass_rate")),
        ci,
        _money(row.get("total_list_cost")),
        _money(row.get("cost_per_solved")),
        _money(row.get("total_allowance")),
        _num(row.get("avg_steps")),
        f"{_num(row.get('avg_duration_seconds'))} s",
    ]
    body = "".join(f"<td>{_esc(cell)}</td>" for cell in cells)
    return f"<tr>{body}</tr>"


def _charts_section(copied):
    figures = []
    alt_by_name = {name: alt for name, _, alt in CHARTS}
    title_by_name = {name: title for name, title, _ in CHARTS}
    for name in copied:
        figures.append(
            "<figure>"
            f'<img src="charts/{_esc(name)}" alt="{_esc(alt_by_name[name])}">'
            f"<figcaption>{_esc(title_by_name[name])}</figcaption>"
            "</figure>"
        )
    body = "".join(figures) or "<p>No charts were copied.</p>"
    return (
        '<section id="charts" aria-labelledby="charts-heading">'
        '<h2 id="charts-heading">Charts</h2>'
        f"{body}</section>"
    )


def _count_table(caption, counter, header="Reason"):
    rows = "".join(
        f"<tr><td>{_esc(name)}</td><td>{count}</td></tr>"
        for name, count in sorted(
            counter.items(), key=lambda item: (-item[1], item[0])
        )
    )
    if not rows:
        rows = '<tr><td>n/a</td><td>0</td></tr>'
    return (
        f"<table><caption>{_esc(caption)}</caption>"
        f'<thead><tr><th scope="col">{_esc(header)}</th>'
        '<th scope="col">Runs</th></tr></thead>'
        f"<tbody>{rows}</tbody></table>"
    )


def _failures_section(stats, pending):
    reasons = stats["reasons"]
    stops = stats["stops"]
    overlap_text = (
        f"{stats['overlap']} of {reasons.get('no_patch', 0)} no_patch "
        f"runs stopped at max_steps, and max_steps accounts for "
        f"{stops.get('max_steps', 0)} of {stats['n']} completed runs. "
        "This section reports that overlap only and does not claim "
        "a cause for it."
    )
    return (
        '<section id="failures" aria-labelledby="failures-heading">'
        '<h2 id="failures-heading">Failure patterns</h2>'
        f"<p>{_esc(overlap_text)}</p>"
        + _count_table("Reason counts", reasons)
        + _count_table("Stop reason counts", stops, header="Stop reason")
        + f"<p>{pending} manual labels are pending. Suggested labels "
        "in failure_labels.csv are unreviewed hints, not findings.</p>"
        "</section>"
    )


def _chip(result):
    label = "passed" if result["passed"] else result["reason_code"] or "failed"
    css = "passed" if result["passed"] else "failed"
    text = (
        f"{result['model']}: {label}, {result['steps']} steps, "
        f"{_money(result['list_cost'])}"
    )
    return f'<li class="chip {_esc(css)}">{_esc(text)}</li>'


def _task_section(task, index):
    heading_id = f"task-heading-{index}"
    if task["pr_url"]:
        pr = (
            f'<a href="{_esc(task["pr_url"])}">Pull request</a>'
        )
    else:
        pr = "<span>Pull request unavailable</span>"
    chips = "".join(_chip(result) for result in task["results"])
    issue = task["issue_text"] or "No issue text recorded."
    return (
        '<section class="task" '
        f'data-repo="{_esc(task["repo"])}" '
        f'data-passed-count="{task["passed_count"]}" '
        f'aria-labelledby="{heading_id}">'
        f'<h3 id="{heading_id}">{_esc(task["task_id"])}</h3>'
        f"<p>Repository: {_esc(task['repo'])}. "
        f"Merged at: {_esc(task['merged_at'])}. "
        f"Fail-to-pass tests: {task['fail_to_pass_count']}. "
        f"Passed {task['passed_count']} of {task['n_models']} models. "
        f"{pr}</p>"
        "<details><summary>Issue text</summary>"
        f'<p class="issue">{_esc(issue)}</p></details>'
        f'<ul class="chips">{chips}</ul>'
        "</section>"
    )


def _task_browser(by_task):
    repos = sorted({task["repo"] for task in by_task if task["repo"]})
    repo_options = "".join(
        f'<option value="{_esc(repo)}">{_esc(repo)}</option>'
        for repo in repos
    )
    sections = "".join(
        _task_section(task, index) for index, task in enumerate(by_task)
    )
    return (
        '<section id="tasks" aria-labelledby="tasks-heading">'
        '<h2 id="tasks-heading">Tasks</h2>'
        '<div class="controls">'
        '<div class="field">'
        '<label for="task-search">Search tasks</label>'
        '<input type="search" id="task-search" name="q" '
        'autocomplete="off">'
        "</div>"
        '<div class="field">'
        '<label for="task-repo-filter">Repository</label>'
        '<select id="task-repo-filter" name="repo">'
        '<option value="">All repos</option>'
        f"{repo_options}</select>"
        "</div>"
        '<div class="field">'
        '<label for="task-result-filter">Result</label>'
        '<select id="task-result-filter" name="result">'
        '<option value="all">All tasks</option>'
        '<option value="passed-any">Passed by any model</option>'
        '<option value="failed-all">Failed by all models</option>'
        "</select>"
        "</div>"
        "</div>"
        f'<p id="task-count" aria-live="polite">'
        f"{len(by_task)} tasks</p>"
        f"{sections}"
        "</section>"
    )


def _methods_section():
    items = [
        "The recorded grid used seed 0 only, at most 18 steps per run, "
        "concurrency 3, and a $20.0000 list cost budget cap.",
        "Models ran through OpenCode Go via LiteLLM. List cost, billed "
        "cost, and allowance stay in separate columns. On Go the billed "
        "total was $0.0000 within allowance limits.",
        "Seed is recorded but call_model takes no seed parameter, so "
        "repeats are not independent samples.",
        "The 18 step cap binds. Most runs ended at max_steps with no "
        "patch. This page states that overlap without a causal claim.",
        "All tasks merged in 2026, from 2026-05-21 to 2026-11-12. "
        "Known cutoffs cover deepseek-v4.1-flash and minimax-m3 only. "
        "The contamination split is partial.",
        "Task mix is uneven, with 19 Click tasks, 10 Werkzeug tasks, "
        "and 1 Flask task. Mining favoured small pull requests that "
        "validated cleanly.",
        "Docker image builds need network access. Graded containers "
        "run with no network.",
        "The results database and run logs are gitignored. A rerun is "
        "the source of truth for numbers on this page.",
        "This site is plain generated HTML with inline CSS and "
        "JavaScript. It uses no framework and loads no external assets.",
    ]
    body = "".join(f"<li>{_esc(item)}</li>" for item in items)
    return (
        '<section id="methods" aria-labelledby="methods-heading">'
        '<h2 id="methods-heading">Methods and limitations</h2>'
        f"<ul>{body}</ul></section>"
    )


def _render_page(
    headline, by_model, by_task, stats, pending, copied, generated_at
):
    parts = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>agent-bench results</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        '<header><div class="inner">'
        "<h1>agent-bench</h1>"
        f"<p>{_headline_line(headline)}</p>"
        '<nav aria-label="Page sections"><ul>'
        '<li><a href="#summary">Summary</a></li>'
        '<li><a href="#models">Model results</a></li>'
        '<li><a href="#charts">Charts</a></li>'
        '<li><a href="#failures">Failure patterns</a></li>'
        '<li><a href="#tasks">Tasks</a></li>'
        '<li><a href="#methods">Methods and limitations</a></li>'
        "</ul></nav>"
        "</div></header>",
        "<main>",
        _summary_section(headline),
        _model_table(by_model),
        _charts_section(copied),
        _failures_section(stats, pending),
        _task_browser(by_task),
        _methods_section(),
        "</main>",
        '<footer><div class="inner">'
        f"<p>Generated at {_esc(generated_at)}.</p>"
        "<p>Regenerate with uv run python -m analysis.analyze and "
        "uv run python -m analysis.build_site. "
        "See README.md for the full reproduce steps.</p>"
        "</div></footer>",
        f"<script>{_JS}</script>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(parts)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="analysis.build_site")
    parser.add_argument("--db", default="results/runs.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--analysis-dir", default="results/analysis")
    parser.add_argument("--out", default="site")
    args = parser.parse_args(argv)

    analysis_dir = Path(args.analysis_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    _ensure_analysis(analysis_dir, args.db, args.tasks_dir)

    headline = _load_headline(analysis_dir)
    by_model = _load_by_model(analysis_dir)
    rows = _query_completed(args.db)
    by_task = _by_task(rows, _load_tasks(args.tasks_dir))
    stats = _failure_stats(rows)
    pending = _pending_labels(analysis_dir, stats["failed"])
    copied = _copy_charts(analysis_dir, out)
    generated_at = datetime.now(timezone.utc).isoformat()

    data = {
        "generated_at": generated_at,
        "headline": headline,
        "by_model": by_model,
        "by_task": by_task,
    }
    (out / "data.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )
    page = _render_page(
        headline, by_model, by_task, stats, pending, copied, generated_at
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    gitkeep = out / ".gitkeep"
    if gitkeep.is_file():
        gitkeep.unlink()
    print(f"wrote {out / 'index.html'} and {out / 'data.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
