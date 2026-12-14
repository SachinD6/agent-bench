import argparse
import asyncio
import hashlib
import json
import re
import sqlite3
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from harness.agent import (
    SYSTEM_PROMPT,
    TOOL_DEFINITIONS,
    AgentConfig,
    _load_dotenv,
    run_agent,
    write_step_log,
)
from harness.grade import Task, grade_task, load_task
from harness.models import BudgetExceededError, BudgetTracker, Settings
from harness.sandbox import Sandbox, SandboxConfig

_COLUMNS = (
    "run_id",
    "task_id",
    "model",
    "seed",
    "config_hash",
    "status",
    "passed",
    "reason_code",
    "stop_reason",
    "steps",
    "prompt_tokens",
    "completion_tokens",
    "cost_usd",
    "billed_usd",
    "allowance_usd",
    "error",
    "log_path",
    "patch_path",
    "started_at",
    "finished_at",
    "submitted",
    "graded_as_submitted",
    "graded_at_cap",
    "step_cap",
    "temperature",
    "source_config_hash",
)

_NEW_COLUMNS = (
    ("submitted", "INTEGER NOT NULL DEFAULT 0"),
    ("graded_as_submitted", "INTEGER"),
    ("graded_at_cap", "INTEGER"),
    ("step_cap", "INTEGER"),
    ("temperature", "REAL"),
    ("source_config_hash", "TEXT"),
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    model TEXT NOT NULL,
    seed INTEGER NOT NULL,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    reason_code TEXT NOT NULL DEFAULT '',
    stop_reason TEXT NOT NULL DEFAULT '',
    steps INTEGER NOT NULL DEFAULT 0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    billed_usd REAL NOT NULL DEFAULT 0,
    allowance_usd REAL NOT NULL DEFAULT 0,
    error TEXT,
    log_path TEXT,
    patch_path TEXT,
    started_at TEXT,
    finished_at TEXT,
    submitted INTEGER NOT NULL DEFAULT 0,
    graded_as_submitted INTEGER,
    graded_at_cap INTEGER,
    step_cap INTEGER,
    temperature REAL,
    source_config_hash TEXT,
    PRIMARY KEY (run_id, config_hash)
);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs (status);
CREATE INDEX IF NOT EXISTS idx_runs_task_id ON runs (task_id);
"""


@dataclass(frozen=True)
class RunSpec:
    task_id: str
    model: str
    seed: int

    @property
    def run_id(self) -> str:
        model = re.sub(r"[^A-Za-z0-9_]", "-", self.model)
        return f"{self.task_id}--{model}--s{self.seed}"


@dataclass(frozen=True)
class RunOutcome:
    status: str
    passed: bool
    reason_code: str
    stop_reason: str
    steps: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    billed_usd: float
    allowance_usd: float
    error: str | None = None
    log_path: str | None = None
    patch_path: str | None = None
    submitted: bool = False
    graded_as_submitted: bool | None = None
    graded_at_cap: bool | None = None


def _dual_grades(
    submitted: bool, grade_passed: bool
) -> tuple[bool, bool]:
    return (grade_passed and submitted, grade_passed)


def default_config_hash(
    *,
    max_steps: int,
    timeout_seconds: float,
    command_timeout: int,
    tool_names: Iterable[str] | None = None,
    mode: str = "legacy",
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> str:
    if mode not in {"legacy", "dual"}:
        raise ValueError(f"unknown run mode: {mode!r}")
    if mode == "legacy":
        names = (
            [tool["function"]["name"] for tool in TOOL_DEFINITIONS]
            if tool_names is None
            else list(tool_names)
        )
        payload = {
            "command_timeout": command_timeout,
            "max_steps": max_steps,
            "timeout_seconds": timeout_seconds,
            "tool_names": names,
        }
    else:
        definitions = TOOL_DEFINITIONS
        names = (
            [tool["function"]["name"] for tool in definitions]
            if tool_names is None
            else list(tool_names)
        )
        prompt_digest = hashlib.sha256(
            SYSTEM_PROMPT.encode("utf-8")
        ).hexdigest()
        definitions_digest = hashlib.sha256(
            json.dumps(
                definitions,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        ).hexdigest()
        payload = {
            "command_timeout": command_timeout,
            "max_steps": max_steps,
            "max_tokens": max_tokens,
            "mode": mode,
            "system_prompt_hash": prompt_digest,
            "temperature": temperature,
            "timeout_seconds": timeout_seconds,
            "tool_definitions_hash": definitions_digest,
            "tool_names": names,
        }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class RunConfig:
    models: tuple[str, ...]
    seeds: tuple[int, ...]
    concurrency: int = 3
    max_steps: int = 18
    timeout_seconds: float = 600
    command_timeout: int = 120
    temperature: float = 0.7
    config_hash: str = ""
    mode: str = "legacy"

    def __post_init__(self) -> None:
        if self.mode not in {"legacy", "dual"}:
            raise ValueError(f"unknown run mode: {self.mode!r}")
        if not self.config_hash:
            object.__setattr__(
                self,
                "config_hash",
                default_config_hash(
                    max_steps=self.max_steps,
                    timeout_seconds=self.timeout_seconds,
                    command_timeout=self.command_timeout,
                    mode=self.mode,
                    temperature=self.temperature,
                ),
            )


def _task_id(task: Any) -> str:
    return task if isinstance(task, str) else str(task.id)


def _task_slug(task: Any) -> str:
    if isinstance(task, str):
        return task.split("__", 1)[0]
    return str(task.repo).split("/")[-1]


def build_specs(
    tasks: Iterable[Any], models: Iterable[str], seeds: Iterable[int]
) -> list[RunSpec]:
    groups: dict[str, list[str]] = {}
    for task in sorted(tasks, key=_task_id):
        groups.setdefault(_task_slug(task), []).append(_task_id(task))
    model_list = list(models)
    seed_list = list(seeds)
    ordered: list[str] = []
    positions = dict.fromkeys(groups, 0)
    while len(ordered) < sum(len(ids) for ids in groups.values()):
        for slug in sorted(groups):
            ids = groups[slug]
            index = positions[slug]
            if index < len(ids):
                ordered.append(ids[index])
                positions[slug] = index + 1
    specs: list[RunSpec] = []
    for task_id in ordered:
        for model in model_list:
            for seed in seed_list:
                specs.append(
                    RunSpec(task_id=task_id, model=model, seed=seed)
                )
    return specs


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db(path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    existing = {
        row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
    }
    for name, declaration in _NEW_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {declaration}")
    conn.execute(
        "UPDATE runs SET status = 'error', error = 'interrupted', "
        "finished_at = ? WHERE status = 'running'",
        (_now_iso(),),
    )
    conn.commit()
    return conn


def _insert_row(
    db: sqlite3.Connection,
    spec: RunSpec,
    config_hash: str,
    status: str,
    started_at: str | None,
    finished_at: str | None,
    *,
    passed: bool = False,
    reason_code: str = "",
    stop_reason: str = "",
    steps: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    billed_usd: float = 0.0,
    allowance_usd: float = 0.0,
    error: str | None = None,
    log_path: str | None = None,
    patch_path: str | None = None,
    submitted: bool = False,
    graded_as_submitted: bool | None = None,
    graded_at_cap: bool | None = None,
    step_cap: int | None = None,
    temperature: float | None = None,
    source_config_hash: str | None = None,
) -> None:
    placeholders = ", ".join("?" for _ in _COLUMNS)
    db.execute(
        f"INSERT OR REPLACE INTO runs ({', '.join(_COLUMNS)}) "
        f"VALUES ({placeholders})",
        (
            spec.run_id,
            spec.task_id,
            spec.model,
            spec.seed,
            config_hash,
            status,
            int(passed),
            reason_code,
            stop_reason,
            steps,
            prompt_tokens,
            completion_tokens,
            cost_usd,
            billed_usd,
            allowance_usd,
            error,
            log_path,
            patch_path,
            started_at,
            finished_at,
            int(submitted),
            None
            if graded_as_submitted is None
            else int(graded_as_submitted),
            None if graded_at_cap is None else int(graded_at_cap),
            step_cap,
            temperature,
            source_config_hash,
        ),
    )
    db.commit()


def seed_tracker_from_db(
    db: sqlite3.Connection, config_hash: str, tracker: BudgetTracker
) -> dict[str, float]:
    row = db.execute(
        "SELECT COALESCE(SUM(cost_usd), 0.0) AS cost_usd, "
        "COALESCE(SUM(billed_usd), 0.0) AS billed_usd, "
        "COALESCE(SUM(allowance_usd), 0.0) AS allowance_usd "
        "FROM runs WHERE config_hash = ?",
        (config_hash,),
    ).fetchone()
    sums = {
        "cost_usd": float(row["cost_usd"]),
        "billed_usd": float(row["billed_usd"]),
        "allowance_usd": float(row["allowance_usd"]),
    }
    seen = getattr(tracker, "_seeded_config_hashes", None)
    if seen is None:
        seen = set()
        try:
            tracker._seeded_config_hashes = seen  # type: ignore[attr-defined]
        except AttributeError:
            seen = None
    if seen is not None and config_hash in seen:
        return sums
    if seen is not None:
        seen.add(config_hash)
    if any(sums.values()):
        tracker.record(**sums)
    return sums


def _already_completed(
    db: sqlite3.Connection, spec: RunSpec, config_hash: str
) -> bool:
    row = db.execute(
        "SELECT status, stop_reason FROM runs "
        "WHERE run_id = ? AND config_hash = ?",
        (spec.run_id, config_hash),
    ).fetchone()
    # Error rows are retryable so a provider outage does not burn the grid.
    return (
        row is not None
        and row["status"] == "completed"
        and row["stop_reason"] != "error"
    )


RunOne = Callable[[RunSpec], Awaitable[RunOutcome]]


async def execute_grid(
    specs: Iterable[RunSpec],
    *,
    run_one: RunOne,
    tracker: BudgetTracker,
    db: sqlite3.Connection,
    config: RunConfig,
    now_fn: Callable[[], str] | None = None,
) -> dict[str, int]:
    now = _now_iso if now_fn is None else now_fn
    seed_tracker_from_db(db, config.config_hash, tracker)
    counts: dict[str, int] = {
        "completed": 0,
        "error": 0,
        "skipped_completed": 0,
        "skipped_budget": 0,
    }
    semaphore = asyncio.Semaphore(config.concurrency)
    lock = asyncio.Lock()

    def insert(spec, status, started_at, finished_at, **fields) -> None:
        _insert_row(
            db,
            spec,
            config.config_hash,
            status,
            started_at,
            finished_at,
            step_cap=config.max_steps,
            temperature=config.temperature,
            **fields,
        )

    async def worker(spec: RunSpec) -> None:
        async with semaphore:
            async with lock:
                if _already_completed(db, spec, config.config_hash):
                    counts["skipped_completed"] += 1
                    return
            try:
                tracker.ensure_available()
            except BudgetExceededError as exc:
                stamp = now()
                async with lock:
                    insert(
                        spec,
                        "skipped_budget",
                        stamp,
                        stamp,
                        stop_reason="budget_exceeded",
                        error=str(exc)[:500],
                    )
                counts["skipped_budget"] += 1
                return
            started_at = now()
            async with lock:
                insert(spec, "running", started_at, None)
            try:
                outcome = await run_one(spec)
            except Exception as exc:
                async with lock:
                    insert(
                        spec,
                        "error",
                        started_at,
                        now(),
                        stop_reason="error",
                        error=str(exc)[:500],
                    )
                counts["error"] += 1
                return
            async with lock:
                insert(
                    spec,
                    outcome.status,
                    started_at,
                    now(),
                    passed=outcome.passed,
                    reason_code=outcome.reason_code,
                    stop_reason=outcome.stop_reason,
                    steps=outcome.steps,
                    prompt_tokens=outcome.prompt_tokens,
                    completion_tokens=outcome.completion_tokens,
                    cost_usd=outcome.cost_usd,
                    billed_usd=outcome.billed_usd,
                    allowance_usd=outcome.allowance_usd,
                    error=outcome.error,
                    log_path=outcome.log_path,
                    patch_path=outcome.patch_path,
                    submitted=outcome.submitted,
                    graded_as_submitted=outcome.graded_as_submitted,
                    graded_at_cap=outcome.graded_at_cap,
                )
            counts[outcome.status] = counts.get(outcome.status, 0) + 1

    await asyncio.gather(*(worker(spec) for spec in specs))
    return counts


def _docker_run_id(run_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", run_id)


def make_real_run_one(
    tasks_by_id: dict[str, Task],
    *,
    settings: Settings,
    config: RunConfig,
    runs_dir,
    tracker: BudgetTracker,
    cache_dir=".cache",
) -> RunOne:
    runs_path = Path(runs_dir)
    runs_path.mkdir(parents=True, exist_ok=True)

    async def run_one(spec: RunSpec) -> RunOutcome:
        task = tasks_by_id[spec.task_id]
        slug = task.repo.split("/")[-1]
        image = f"agent-bench-{slug}:{task.base_commit[:7]}"
        repo_dir = Path(cache_dir) / slug
        log_path = runs_path / f"{spec.run_id}.jsonl"
        patch_path = runs_path / f"{spec.run_id}.patch"
        log_path.unlink(missing_ok=True)
        records: list = []

        def log_sink(record) -> None:
            records.append(record)
            write_step_log(log_path, record)

        agent_config = AgentConfig(
            model=spec.model,
            max_steps=config.max_steps,
            timeout_seconds=config.timeout_seconds,
            command_timeout=config.command_timeout,
            session_id=spec.run_id,
            temperature=config.temperature,
            seed=spec.seed,
        )
        sandbox_config = SandboxConfig(
            image=image,
            run_id=_docker_run_id(spec.run_id),
            command_timeout=config.command_timeout,
        )
        with Sandbox(sandbox_config) as sandbox:
            result = await run_agent(
                task,
                sandbox=sandbox,
                tracker=tracker,
                settings=settings,
                config=agent_config,
                log_sink=log_sink,
            )
        patch_path.write_text(result.diff, encoding="utf-8")
        grade = await asyncio.to_thread(
            grade_task,
            task,
            repo_dir,
            image=image,
            diff_text=result.diff,
            command_timeout=config.command_timeout,
        )
        graded_as, graded_at = _dual_grades(result.submitted, grade.passed)
        return RunOutcome(
            status="completed",
            passed=grade.passed,
            reason_code=grade.reason_code,
            stop_reason=result.stop_reason,
            steps=result.steps_used,
            prompt_tokens=sum(r.prompt_tokens for r in records),
            completion_tokens=sum(r.completion_tokens for r in records),
            cost_usd=sum(r.cost_usd for r in records),
            billed_usd=sum(r.billed_usd for r in records),
            allowance_usd=sum(r.allowance_usd for r in records),
            error=None,
            log_path=str(log_path),
            patch_path=str(patch_path),
            submitted=result.submitted,
            graded_as_submitted=graded_as,
            graded_at_cap=graded_at,
        )

    return run_one


def _csv_ints(raw: str) -> tuple[int, ...]:
    try:
        return tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer list: {raw!r}") from exc


def _load_tasks(tasks_dir) -> list[Task]:
    tasks: list[Task] = []
    for path in sorted(Path(tasks_dir).glob("*.json")):
        task = load_task(path)
        if task.validated:
            tasks.append(task)
    return tasks


async def _run_cli(args) -> dict[str, Any]:
    _load_dotenv()
    models = tuple(
        part.strip() for part in args.models.split(",") if part.strip()
    )
    if not models:
        raise ValueError("--models must name at least one model")
    seeds = tuple(args.seeds)
    settings = Settings.from_env()
    budget = settings.budget_usd if args.budget_usd is None else args.budget_usd
    tracker = BudgetTracker(cap_usd=budget)
    config = RunConfig(
        models=models,
        seeds=seeds,
        concurrency=args.concurrency,
        max_steps=args.max_steps,
        timeout_seconds=args.timeout_seconds,
        command_timeout=args.command_timeout,
        temperature=args.temperature,
        mode=args.mode,
    )
    tasks = _load_tasks(args.tasks_dir)
    if args.limit_tasks is not None:
        tasks = tasks[: args.limit_tasks]
    tasks_by_id = {task.id: task for task in tasks}
    specs = build_specs(tasks, models, seeds)
    db = init_db(args.db)
    try:
        run_one = make_real_run_one(
            tasks_by_id,
            settings=settings,
            config=config,
            runs_dir=args.runs_dir,
            tracker=tracker,
            cache_dir=args.cache_dir,
        )
        counts = await execute_grid(
            specs, run_one=run_one, tracker=tracker, db=db, config=config
        )
    finally:
        db.close()
    return {
        "counts": counts,
        "config_hash": config.config_hash,
        "mode": config.mode,
        "tracker": {
            "cap_usd": tracker.cap_usd,
            "spent_usd": tracker.spent_usd,
            "billed_usd": tracker.billed_usd,
            "allowance_usd": tracker.allowance_usd,
            "remaining_usd": tracker.remaining_usd,
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="harness.run")
    parser.add_argument("--models", required=True)
    parser.add_argument("--seeds", type=_csv_ints, default=(0,))
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--max-steps", type=int, default=18)
    parser.add_argument("--timeout-seconds", type=float, default=600)
    parser.add_argument("--command-timeout", type=int, default=120)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument(
        "--mode", choices=("legacy", "dual"), default="legacy"
    )
    parser.add_argument("--db", default="results/runs.sqlite")
    parser.add_argument("--runs-dir", default="results/runs")
    parser.add_argument("--tasks-dir", default="tasks")
    parser.add_argument("--cache-dir", default=".cache")
    parser.add_argument("--budget-usd", type=float, default=None)
    parser.add_argument("--limit-tasks", type=int, default=None)
    args = parser.parse_args(argv)
    summary = asyncio.run(_run_cli(args))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
