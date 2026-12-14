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
:root {
  --bg: #f7f8fa; --surface: #ffffff; --text: #17202a; --muted: #46536a;
  --border: #c3cad4; --accent: #2456c8; --accent-2: #7c3aed;
  --track: #dde3ec; --pass-bg: #e3f4e7; --pass-text: #14532d;
  --pass-border: #2e7d46; --fail-text: #9b2226; --focus: #005fcc;
  --hero-text: #ffffff;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #11151c; --surface: #1b212c; --text: #eef2f8; --muted: #b7c2d4;
    --border: #3d4759; --accent: #7aa5ff; --accent-2: #b79bff;
    --track: #2b3446; --pass-bg: #173626; --pass-text: #a7e8bd;
    --pass-border: #4cc27a; --fail-text: #ffabae; --focus: #9ec1ff;
  }
}
body {
  font-family: system-ui, sans-serif; margin: 0;
  background: var(--bg); color: var(--text);
}
main, header .inner, footer .inner, nav .inner {
  max-width: 1080px; margin: 0 auto; padding: 1rem;
}
.skip-link {
  position: absolute; left: -9999px; top: 0.5rem; z-index: 10;
  background: var(--surface); color: var(--text);
  padding: 0.5rem 0.75rem; border: 1px solid var(--border);
}
.skip-link:focus-visible { left: 0.5rem; }
header.hero {
  background: linear-gradient(120deg, var(--accent), var(--accent-2));
  color: var(--hero-text);
}
header.hero p { max-width: 44rem; }
nav.topnav {
  position: sticky; top: 0; z-index: 5;
  background: var(--surface); border-bottom: 1px solid var(--border);
}
nav.topnav .inner { padding-top: 0.5rem; padding-bottom: 0.5rem; }
nav.topnav ul {
  list-style: none; margin: 0; padding: 0;
  display: flex; flex-wrap: wrap; gap: 0.25rem 1rem;
}
nav.topnav a { color: var(--accent); font-weight: 600; }
section { margin: 2rem 0; scroll-margin-top: 4.5rem; }
table { border-collapse: collapse; width: 100%; margin: 0.5rem 0 1rem; }
caption { caption-side: top; text-align: left; font-weight: 700; padding: 0.5rem 0; }
th, td { border: 1px solid var(--border); padding: 0.35rem 0.5rem; text-align: left; }
thead th { background: var(--track); }
.table-wrap { overflow-x: auto; }
.bar {
  display: block; height: 0.5rem; min-width: 6rem; margin-top: 0.25rem;
  background: var(--track); border-radius: 999px; overflow: hidden;
}
.bar-fill { display: block; height: 100%; background: var(--accent); }
figure { margin: 1rem 0; }
figure img { max-width: 100%; height: auto; background: var(--surface); }
figcaption { font-weight: 700; margin-top: 0.35rem; }
.controls {
  display: flex; flex-wrap: wrap; gap: 1rem;
  align-items: end; margin: 1rem 0;
}
.controls .field { display: flex; flex-direction: column; gap: 0.25rem; }
.controls input, .controls select {
  background: var(--surface); color: var(--text);
  border: 1px solid var(--border); padding: 0.4rem;
}
section.task { border-top: 1px solid var(--border); padding: 1rem 0; }
section.task[hidden] { display: none; }
.issue { white-space: pre-wrap; }
.chips, .stat-chips {
  list-style: none; padding: 0; display: flex; flex-wrap: wrap; gap: 0.5rem;
}
.chip, .stat-chip {
  border: 1px solid var(--border); border-radius: 999px;
  padding: 0.2rem 0.6rem; background: var(--surface);
}
.chip.passed {
  border-color: var(--pass-border); background: var(--pass-bg);
  color: var(--pass-text);
}
.chip.failed { color: var(--fail-text); }
:focus-visible { outline: 3px solid var(--focus); outline-offset: 2px; }
dt { font-weight: 700; color: var(--muted); }
dd { margin: 0.25rem 0 0; font-size: 1.1rem; }
dl.stats {
  display: grid; gap: 0.75rem; padding: 0;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
}
dl.stats > div {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 0.5rem; padding: 0.75rem;
}
section.appendix {
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 0.5rem; padding: 1rem; color: var(--muted);
}
section.appendix h2 { color: var(--text); }
footer { border-top: 1px solid var(--border); color: var(--muted); }
@media (prefers-reduced-motion: no-preference) {
  html { scroll-behavior: smooth; }
}
""".strip()

_JS = """
(function () {
  var search = document.getElementById("task-search");
  var repo = document.getElementById("task-repo-filter");
  var result = document.getElementById("task-result-filter");
  var count = document.getElementById("task-count");
  var empty = document.getElementById("task-empty");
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
    if (empty) {
      empty.hidden = visible !== 0;
    }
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


def _ensure_analysis(analysis_dir, db, tasks_dir, runs_dir):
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
            "--runs-dir",
            str(runs_dir),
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
        # Provider-blocked rows are not model attempts.
        rows = conn.execute(
            "SELECT task_id, model, passed, reason_code, stop_reason, "
            "steps, cost_usd FROM runs WHERE status = 'completed' "
            "AND COALESCE(stop_reason, '') != 'error' "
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


def _dataset(db_path, tasks, analysis_dir):
    headline = _load_headline(analysis_dir)
    return {
        "generated_at": headline.get("generated_at"),
        "headline": headline,
        "by_model": _load_by_model(analysis_dir),
        "by_task": _by_task(_query_completed(db_path), tasks),
    }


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


def _pass_bar(rate):
    value = _float_or_none(rate)
    width = 0 if value is None else max(0, min(100, round(value * 100)))
    return (
        f'<span class="bar" aria-hidden="true">'
        f'<span class="bar-fill" style="width:{width}%"></span></span>'
    )


def _model_row(row):
    passed_n = f"{row.get('passed')}/{row.get('n')}"
    ci = f"{_pct(row.get('ci_low'))} to {_pct(row.get('ci_high'))}"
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
    body = "".join(f"<td>{_esc(cell)}</td>" for cell in cells[:2])
    body += f"<td>{_esc(cells[2])}{_pass_bar(row.get('pass_rate'))}</td>"
    body += "".join(f"<td>{_esc(cell)}</td>" for cell in cells[3:])
    return f"<tr>{body}</tr>"


def _model_table(by_model):
    rows = "".join(_model_row(row) for row in by_model)
    if not rows:
        rows = '<tr><td colspan="9">No completed runs.</td></tr>'
    return (
        '<section id="models" aria-labelledby="models-heading">'
        '<h2 id="models-heading">Model results</h2>'
        '<div class="table-wrap"><table>'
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
        "</table></div></section>"
    )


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


def _stat_chips(counter):
    items = "".join(
        f'<li class="stat-chip">{_esc(name)}: {count}</li>'
        for name, count in sorted(
            counter.items(), key=lambda item: (-item[1], item[0])
        )
    )
    return f'<ul class="stat-chips">{items or "<li>n/a: 0</li>"}</ul>'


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
        "<h3>Reasons</h3>"
        + _stat_chips(reasons)
        + "<h3>Stop reasons</h3>"
        + _stat_chips(stops)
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
        pr = f'<a href="{_esc(task["pr_url"])}">Pull request</a>'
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
        '<label for="task-repo-filter">Area</label>'
        '<select id="task-repo-filter" name="repo">'
        '<option value="">All areas</option>'
        f"{repo_options}</select>"
        "</div>"
        '<div class="field">'
        '<label for="task-result-filter">Outcome</label>'
        '<select id="task-result-filter" name="result">'
        '<option value="all">All outcomes</option>'
        '<option value="passed-any">Passed by any model</option>'
        '<option value="failed-all">Failed by all</option>'
        "</select>"
        "</div>"
        "</div>"
        f'<p id="task-count" aria-live="polite">'
        f"{len(by_task)} tasks</p>"
        '<p id="task-empty" hidden>No tasks match the current filters.</p>'
        f"{sections}"
        "</section>"
    )


def _appendix_section(headline, by_model):
    rows = ""
    for row in by_model:
        ci = f"{_pct(row.get('ci_low'))} to {_pct(row.get('ci_high'))}"
        cells = [
            row.get("model", ""),
            f"{row.get('passed')}/{row.get('n')}",
            _pct(row.get("pass_rate")),
            ci,
            _money(row.get("total_list_cost")),
        ]
        rows += "<tr>" + "".join(
            f"<td>{_esc(cell)}</td>" for cell in cells
        ) + "</tr>"
    if not rows:
        rows = '<tr><td colspan="5">No completed runs.</td></tr>'
    return (
        '<section id="appendix" class="appendix" '
        'aria-labelledby="appendix-heading">'
        '<h2 id="appendix-heading">V1 appendix: previous grid</h2>'
        f"<p>{_headline_line(headline)}</p>"
        "<p>This table records the previous grid. It is kept for "
        "reference and is not part of the v2 headline.</p>"
        '<div class="table-wrap"><table>'
        "<caption>Previous grid results by model</caption>"
        "<thead><tr>"
        '<th scope="col">Model</th>'
        '<th scope="col">Passed</th>'
        '<th scope="col">Pass rate</th>'
        '<th scope="col">95% Wilson CI</th>'
        '<th scope="col">List cost</th>'
        "</tr></thead>"
        f"<tbody>{rows}</tbody>"
        "</table></div></section>"
    )


def _methods_section():
    items = [
        "The v2 grid used seed 0 only, at most 18 steps per run, "
        "concurrency 3, and a $20.0000 list cost budget cap.",
        "Models ran through OpenCode Go via LiteLLM. List cost, billed "
        "cost, and allowance stay in separate columns. On Go the billed "
        "total was $0.0000 within allowance limits.",
        "Seed is recorded but call_model takes no seed parameter, so "
        "repeats are not independent samples.",
        "The 18 step cap binds. In v2, 57 runs ended with reason "
        "no_patch and all 57 stopped at max_steps, which accounts for "
        "74 of 93 completed runs. This page states that overlap "
        "without a causal claim.",
        "Muse Ember 1.1 Free has a list cost of $0.0000 because the "
        "model is free, so cost per solved for that model is not a "
        "cash comparison with the paid models.",
        "Task mix is uneven. OpenAI Agents contributes 10 tasks, "
        "FastAPI 6, Rich 6, Celery 6, and Prefect 3. Mining favoured "
        "small pull requests that validated cleanly.",
        "Known cutoffs cover deepseek-v4.1-flash only among the v2 "
        "models. The contamination split is partial.",
        "Docker image builds need network access. Graded containers "
        "run with no network.",
        "The results databases and run logs are gitignored. A rerun is "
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
    primary,
    stats,
    pending,
    copied,
    generated_at,
    appendix_headline,
    appendix_by_model,
):
    headline = primary["headline"]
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
        '<a class="skip-link" href="#main">Skip to main content</a>',
        '<header class="hero"><div class="inner">'
        "<h1>agent-bench</h1>"
        f"<p>{_headline_line(headline)}</p>"
        "<p>Results for the v2 grid, with the v1 grid in the appendix.</p>"
        "</div></header>",
        '<nav class="topnav" aria-label="Page sections"><div class="inner"><ul>'
        '<li><a href="#summary">Summary</a></li>'
        '<li><a href="#models">Models</a></li>'
        '<li><a href="#charts">Charts</a></li>'
        '<li><a href="#failures">Failures</a></li>'
        '<li><a href="#tasks">Tasks</a></li>'
        '<li><a href="#appendix">V1 appendix</a></li>'
        '<li><a href="#methods">Methods</a></li>'
        "</ul></div></nav>",
        '<main id="main">',
        _summary_section(headline),
        _model_table(primary["by_model"]),
        _charts_section(copied),
        _failures_section(stats, pending),
        _task_browser(primary["by_task"]),
        _appendix_section(appendix_headline, appendix_by_model),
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
    parser.add_argument("--db", default="results/runs-v2.sqlite")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--runs-dir", default="results/runs-v2")
    parser.add_argument("--analysis-dir", default="results/analysis-v2")
    parser.add_argument("--appendix-db", default="results/runs.sqlite")
    parser.add_argument("--appendix-runs-dir", default="results/runs")
    parser.add_argument("--appendix-analysis-dir", default="results/analysis")
    parser.add_argument("--out", default="site")
    args = parser.parse_args(argv)

    analysis_dir = Path(args.analysis_dir)
    appendix_dir = Path(args.appendix_analysis_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    _ensure_analysis(analysis_dir, args.db, args.tasks_dir, args.runs_dir)
    _ensure_analysis(
        appendix_dir,
        args.appendix_db,
        args.tasks_dir,
        args.appendix_runs_dir,
    )

    tasks = _load_tasks(args.tasks_dir)
    primary = _dataset(args.db, tasks, analysis_dir)
    appendix = _dataset(args.appendix_db, tasks, appendix_dir)
    rows = [
        result for task in primary["by_task"] for result in task["results"]
    ]
    stats = _failure_stats(rows)
    pending = _pending_labels(analysis_dir, stats["failed"])
    copied = _copy_charts(analysis_dir, out)
    generated_at = datetime.now(timezone.utc).isoformat()

    data = {
        "generated_at": generated_at,
        "primary": primary,
        "appendix": appendix,
    }
    (out / "data.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )
    page = _render_page(
        primary,
        stats,
        pending,
        copied,
        generated_at,
        appendix["headline"],
        appendix["by_model"],
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    gitkeep = out / ".gitkeep"
    if gitkeep.is_file():
        gitkeep.unlink()
    print(f"wrote {out / 'index.html'} and {out / 'data.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
