# Releasing results

The export script packages each recorded dataset into a zip archive with a
manifest and checksums. The tracked files under `docs/results/` carry the
summary tables for the repository. The archives carry the full databases and
run logs for a GitHub Release.

## What an archive contains

Run the exporter from the repo root.

```sh
uv run python -m analysis.export_results
```

The defaults write `results/exports/agent-bench-<dataset>-results.zip` for
each dataset (`v1`, `v2`, `v3`) whose database exists, plus
`results/exports/SHA256SUMS`. Pass `--datasets v1,v2` to limit the run, and
`--out-dir` or `--summaries-dir` to change either output location.

Each archive holds:

- `runs.sqlite`. A snapshot of the dataset database taken through the
  SQLite backup API from a read-only connection. The live database stays
  untouched, including any WAL content.
- `manifest.json`. The dataset name, the export time in UTC, the git commit
  at export time when available, run counts by status and by stop reason,
  the config hashes present, per table row counts, and a path, size, and
  SHA-256 entry for every other file in the archive.
- `runs/*.jsonl` and `runs/*.patch`. Every step log and patch from the
  dataset runs directory.
- `analysis/`. Every file from the dataset analysis directory, when present.

The script also copies the commit-safe summaries into
`docs/results/<dataset>/`. That copy holds `summary_by_model.csv`,
`summary_by_task.csv`, `reason_breakdown.csv`, `contamination.csv`,
`headline.json`, and `failure_labels.csv` when present, chart PNG files when
present, and for `v3` the `step_sensitivity.csv` and `no_patch_counts.csv`
files when present. It never copies step logs, patches, or databases into
`docs/results/`.

## What stays out of git

Databases, step logs, patches, analysis directories, and the export archives
stay under `results/`, which `.gitignore` excludes. Step logs hold tool
results and command output from inside the task repositories, so they can
contain repo code and other file contents. Review an archive before you
publish it. Check the step logs and patches for secrets or content that
should not become public, and attach only archives that pass that review to
a release. The summary CSVs, the headline JSON, and the charts under
`docs/results/` are the tracked snapshots.

An archive is a snapshot at export time. A later resume that writes
`results/runs-v2.sqlite` changes the live database after the export. Run the
exporter again before a release so the archive matches the database you
intend to publish.

## Verify an export

Move into the exports directory and check the archives against
`SHA256SUMS`.

```sh
cd results/exports
sha256sum -c SHA256SUMS
```

Each line names one archive. The command reports `OK` when the archive on
disk matches the recorded hash.

## Restore a dataset offline

Start from a fresh checkout with the tracked task files, then sync the
locked dependencies.

```sh
uv sync
```

Unzip one archive and place its contents at the matching paths under
`results/`. Remove any stale `runs.sqlite-wal` or `runs.sqlite-shm` beside
the target database first, since those sidecar files belong to the copy you
are replacing.

```sh
mkdir -p results/runs
unzip results/exports/agent-bench-v1-results.zip -d /tmp/opencode/agent-bench-v1
cp /tmp/opencode/agent-bench-v1/runs.sqlite results/runs.sqlite
cp -a /tmp/opencode/agent-bench-v1/runs/. results/runs/
```

The database name depends on the dataset. The `v1` archive restores to
`results/runs.sqlite` with logs in `results/runs/`. The `v2` archive
restores to `results/runs-v2.sqlite` with logs in `results/runs-v2/`. The
`v3` archive restores to `results/runs-v3.sqlite` with logs in
`results/runs-v3/`.

Rerun analysis only. No model reruns are needed, because the restored
database and logs hold the recorded runs.

Regenerate the v1 tables into `results/analysis/`.

```sh
uv run python -m analysis.analyze \
  --db results/runs.sqlite --tasks-dir tasks \
  --runs-dir results/runs --out results/analysis
```

Regenerate the v2 tables into `results/analysis-v2/`.

```sh
uv run python -m analysis.analyze \
  --db results/runs-v2.sqlite --tasks-dir tasks \
  --runs-dir results/runs-v2 --out results/analysis-v2
```

Regenerate the v3 step sensitivity outputs into `results/analysis-v3/`.

```sh
uv run python -m analysis.step_sensitivity \
  --v2-db results/runs-v2.sqlite --v3-db results/runs-v3.sqlite \
  --tasks-dir tasks --out results/analysis-v3
```

Rebuild the static site with v2 as the primary dataset and v1 as the
appendix.

```sh
uv run python -m analysis.build_site \
  --db results/runs-v2.sqlite --analysis-dir results/analysis-v2 \
  --appendix-db results/runs.sqlite \
  --appendix-analysis-dir results/analysis
```

## Attach archives to a GitHub Release

Pick a tag, review the archives, verify the checksums, and create the
release with every exported archive attached.

```sh
cd results/exports
sha256sum -c SHA256SUMS
cd ../..
gh release create <release-tag> --title "<release-title>" \
  results/exports/agent-bench-v1-results.zip \
  results/exports/agent-bench-v2-results.zip \
  results/exports/agent-bench-v3-results.zip \
  results/exports/SHA256SUMS
```

Replace `<release-tag>` with the tag you choose and `<release-title>` with
the release name. Attach only the archives that the exporter wrote and that
`SHA256SUMS` lists. Omit a dataset that the exporter skipped because its
database was missing.
