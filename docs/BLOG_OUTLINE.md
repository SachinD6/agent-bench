# Blog post outline

Outline only. Bracketed placeholders mark results that are not settled yet. Do not replace a placeholder with a guess.

## Headline result

Open with the completed v2 grid. The grid ran 31 tasks and 3 models at seed 0. It recorded 27 of 93 runs passed, a pass rate of 29.0 percent with a 95 percent Wilson interval from 20.8 to 38.9 percent. List cost was $0.4242, allowance consumed was $0.3248, and billed cost was $0.

Per model in that grid:

- `glm-5.3-flash` passed 13/31, 41.9 percent, 95 percent Wilson interval 26.4 to 59.2 percent, list cost $0.1757.
- `deepseek-v4.1-flash` passed 9/31, 29.0 percent, 95 percent Wilson interval 16.1 to 46.6 percent, list cost $0.2486.
- `muse-ember-1.1-free` passed 5/31, 16.1 percent, 95 percent Wilson interval 7.1 to 32.6 percent, list cost $0.0000.

[PENDING FINAL MULTI-MODEL RESULT: insert the settled headline once each added Phase 9 model finishes all 31 tasks. Partial Phase 9 rows stay out of the headline until then.]

Costs need one plain sentence in the post. List cost, allowance consumed, and billed cost stay in separate columns, and the $20 cap counts list cost.

## The step-cap curve

State the measured cap first. The v2 grid used at most 18 steps per run. In that grid, 74 of 93 completed runs stopped at `max_steps`, and 57 ended with reason `no_patch`. All 57 `no_patch` runs stopped at `max_steps`. That overlap is measured only.

Note the grading mode. V1 and v2 headlines grade the working-tree patch even when the agent never submits. Dual recording for v3 experiments stores both the as-submitted grade and the at-cap grade beside the step cap, with legacy mode as the default so the recorded grids stay comparable.

[PENDING: step-cap 30 grid result.]

[PENDING: step-cap 50 grid result.]

[PENDING: step-cap curve chart across caps 18, 30, and 50, with as-submitted and at-cap series kept separate.]

## Failure breakdown

Give the measured reason counts for v2 first. Reason counts were `no_patch` 57, `passed` 27, and `wrong_behaviour` 9.

Then mark the hand labelling work as pending:

[PENDING: maintainer hand labels. The v2 `failure_labels.csv` has 66 rows and every `manual_label` cell is empty. The v1 file has 88 rows and every `manual_label` cell is empty. Suggested labels are unreviewed hints for hand labelling, not findings.]

The labelling prompt choices are `wrong_file`, `right_file_wrong_fix`, `broke_other_tests`, `looped`, `gave_up`, `edited_tests`, `ran_out_of_steps`, and `other`. The draft plan is to chart manual labels by model and by repo only after a person fills in `manual_label`.

[PENDING: failure breakdown by manual label, once the maintainer labels are reviewed.]

## Surprises from the data

- Unsubmitted passes count in the v1 and v2 headlines. The headline grades the working-tree patch at any stop, so a run that reaches the step cap without submitting can still pass. In v2, 27 runs passed while only 19 runs stopped as `submitted`, so at least 8 passes did not end in a submit stop. The Phase 3 live Click run shows the same rule in miniature. It used 25 steps, stopped at `max_steps` without submitting, and its patch still passed grading.
- FastAPI v2 runs show a title-only task problem. FastAPI passed 0/18 runs over all models in v2. `results/analysis-v3/repo-investigation.md` records that all 18 FastAPI runs ended `no_patch` at `max_steps`, with 0 `edit_file` calls in 324 steps. FastAPI issue texts hold 134 to 167 characters. The example text is a title line, a blank line, and one sentence about AI help, with no behavioural description beyond the title.
- Truncation shaped exploration in the same investigation. `read_file` returns only the first 12000 characters and takes no offset. The FastAPI fix file `fastapi/dependencies/utils.py` holds 46685 to 56076 characters at base. In FastAPI logs, 32 of 38 `read_file` results hit the 12000 cap, capped results affected 13 of 18 runs, and 6 runs repeated a read of the same path and wasted 8 steps on identical head content. In OpenAI Agents logs, 110 of 525 tool results hit the cap, capped results affected 25 of 30 runs, and real fix files exceed the cap in 9 of 10 tasks.
- Keep the cause claim closed. The investigation states a hypothesis that title-only text, head-only truncation, and the 18 step budget combine to leave no steps for an edit. The same report marks that hypothesis untested, because no run varied the step budget, the read interface, or the issue text.
- Targeted grading still worked in that investigation. Each of the 16 FastAPI and OpenAI Agents tasks graded as `passed` with the real fix and as `wrong_behaviour` unfixed, for 32 matching grades and 0 mismatches.
- Results vary by area in v2. Rich passed 11/18 runs and Celery passed 11/18, Prefect passed 3/9, OpenAI Agents passed 2/30, and FastAPI passed 0/18. README.md records that pattern as measured only and claims no cause for it.

## Honest limitations

Mirror the README limitations section in the post. Cover each point in plain language:

- Single seed. The grids used seed 0 only. `call_model` takes no seed parameter, so repeats are not independent samples.
- Step cap. Runs stopped at 18 steps. V2 counts are 74 of 93 at `max_steps` and 57 `no_patch`, with all 57 at `max_steps`. The overlap is measured only.
- Unreviewed failure labels. Manual labels are empty in the v2 and v1 files, and suggested labels are hints, not findings.
- Prefect sample is small. Prefect contributes 3 tasks and 9 runs to the v2 grid, so its repo rates carry wide uncertainty.
- Task mix and selection. V1 has 19 Click tasks, 10 Werkzeug tasks, and 1 Flask task. V2 has 10 OpenAI Agents tasks, 6 FastAPI tasks, 6 Rich tasks, 6 Celery tasks, and 3 Prefect tasks. Mining accepted small pull requests whose fail-to-pass and pass-to-pass groups validated cleanly.
- Contamination split is partial. All 30 v1 tasks merged in 2026, from 2026-05-21 to 2026-11-12. Measured cutoffs exist only for `deepseek-v4.1-flash` at 2025-05 and `minimax-m3` at 2025-01. Other models stay `unknown_cutoff` where no cutoff was measured.
- Ranking is uncertain. Each v2 model has 31 runs and the Wilson intervals overlap at that size, so the table order is not a settled ranking.
- Free model cost. Muse Ember 1.1 Free has a list cost of $0 because the model is free, so its cost per solved is not a cash comparison with paid models.
- Docker and network. Image builds need network access for package installs. Graded containers run offline with network set to none.
- Exported results. Summary CSVs and charts under `docs/results/` are tracked snapshots. Rerunning models is still the only way to create new runs.
- Plain generated HTML. The site has inline CSS and JavaScript, uses no framework, and loads no external assets.

## Charts available to embed

- `site/charts/pass_rate_by_model.png`. Pass rate by model with 95 percent Wilson intervals, from the completed v2 grid.
- `site/charts/cost_per_solved.png`. List cost per solved task by model, from the completed v2 grid.
- `site/charts/steps_by_model.png`. Steps used per model in completed v2 runs.
- `docs/images/site-preview.png`. Preview of the generated results site.
- `docs/images/workflow.png`. Flow diagram from mined pull requests through validation, sandbox runs, grading, analysis, and the static site.
- [PENDING GENERATION: step-cap curve chart, expected at `results/analysis-v3/step_cap_curve.png` once the cap 30 and cap 50 grids exist.]
