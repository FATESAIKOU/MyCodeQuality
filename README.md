# MyCodeQuality
Deterministic code-quality metrics (no LLM): a small CLI plus a reusable GitHub Actions workflow.

## Use it in another repo

Add a workflow that calls the reusable one. Pin `qmetrics-ref` to a tag or commit so the numbers stay reproducible.

```yaml
name: quality
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  quality:
    uses: FATESAIKOU/MyCodeQuality/.github/workflows/quality.yml@<ref>  # tag or full commit SHA, same as qmetrics-ref
    with:
      python-version: "3.12"   # pin: AST output can differ between minor versions
      src: src
      tests: tests
      qmetrics-ref: <full commit SHA>  # pin: "main" moves, so the same inputs can give different numbers
```

The workflow checks out the full history (`fetch-depth: 0`; a shallow clone is a tool error), runs `qmetrics diff`, writes a summary to the job summary and uploads `qmetrics.json`. It only reports: metric values never fail the job. It fails on tool errors (qmetrics exits non-zero) and infrastructure errors (checkout, pip install, file redirection, step summary, artifact upload). Python projects only for now.

## Task quality (`taskquality`)

`taskquality fetch` writes a ticket snapshot (including `ticket_labels`, the ticket's labeled/unlabeled events, no actors); `taskquality score` turns it into metrics. Config v2 adds two optional keys: `started_label` (start the cycle at the first `labeled` event of that label) and `ci_required` (`false` stops requiring CI for `clean`). A config with `schema_version: 1` that contains either key is rejected with `config_bad_shape`, by design. Review line parsing isolates post-merge verdicts and structure notes, and warns on unparsed verdict-like lines. Details: [docs/taskquality.md](docs/taskquality.md), [docs/review-lines.md](docs/review-lines.md).

### Release notes

#### 0.19.1

- `tool_version` is `0.19.1`. Downstream: pin to the `v0.19.1` tag, not a commit.

- Both reusable report workflows (`code-quality-report.yml`, `task-quality-report.yml`) default `retention-days` to 21, down from 90. Why 21: the weekly code collector reads two weeks when it is not given `--prev`, so it needs about 18 days, with 3 days spare. `collect-arch-delta` on the artifact path (no `--clones`) has no time limit on its two end artifacts, the first parent's and the merge commit's, so a PR may need artifacts of any age. Once either expires, the PR is `no_artifact` with a `null` delta, not `0`. This affects repos whose main branch had no push for about two weeks before a merge, and PRs merged long before their issue was closed. Two mitigations: use `--clones DIR --config FILE`, or have the caller in the measured repo set `retention-days: 90` until the collector uses `--clones`. The new default applies only to callers that move to this release; artifacts already uploaded keep their retention.

#### 0.19.0

- `tool_version` is `0.19.0`. Downstream: pin to the `v0.19.0` tag, not a commit.

- `collect-arch-delta --clones DIR --config FILE` (#262) measures each PR's Δ from local git clones instead of the code artifacts: no artifact is listed or downloaded, and only a one-parent PR calls the API (its commit list, for the rebase check). Config names are `owner/repo` and match PRs case-insensitively. On this path `source` is `git:<target names>` on both sides, for example `["git:a,b", "git:a,b"]`; it is `["none", "none"]` when no target was counted (for example `repo_not_configured` or `commit_missing`), while rows whose targets were counted but have no Δ, such as `src_failures` and `no_modules`, keep the `git:<target names>` value. A PR whose repo is not in the config is `repo_not_configured`; a merge commit the clone does not have is `commit_missing`, which exits 3 (run `git fetch` in that clone, then run again). Without the two flags the output is unchanged. See [the design](docs/design-notes/262-git-delta.md).

- `qmetrics daily` config strings (#262) must be non-empty, at most 4096 characters, and free of control, surrogate and line or paragraph separator characters (Unicode categories `Cc`, `Cs`, `Zl`, `Zp`); an ideographic space (U+3000) is accepted.

#### 0.18.0

- `tool_version` is `0.18.0`. Downstream: pin to the `v0.18.0` tag, not a commit.

- `qmetrics daily` (#261) measures each configured directory of each main branch on every JST day of a date window (legacy quality and arch score per day, plus a lines-weighted total), from local clones only. See [the design](docs/design-notes/261-daily-scores.md).

#### 0.17.0

- `tool_version` is `0.17.0`. Downstream: pin to the `v0.17.0` tag, not a commit.

- Merge compliance (#259) reads the rules repo’s optional `stats_exemption` and lists matching PRs in `exemptions.stats_exemption`; recollect snapshots to enable exemptions for older snapshots.

- Mark code-quality results with conservative measurement-scope flags (#256). Downstream sees optional `flags` on arch-delta `tickets[]` and on weekly-table `rows[].code_quality`, with values `out_of_scope` or `scope_unknown`; an older file without these flags is undetermined, not in scope. Scores, totals and ranks are unchanged. See [the design](docs/design-notes/256-out-of-scope.md).

- `collect-arch-delta` (#255) combines matching targets by their average module counts; mismatched target sets are incomplete. Multi-target `source` lists candidate names separated by commas, so external readers should check compatibility. See [the design](docs/design-notes/255-multi-target-delta.md).

#### 0.16.2

- `tool_version` is `0.16.2`. Downstream: pin to the `v0.16.2` tag, not a commit.

- #248: `taskquality fetch` now validates paginated workflow run counts against `total_count` (with bounded retries `[2, 5]` seconds) and cross-checks against GraphQL `pullRequest.commits -> checkSuites` to backfill missing `pull_request` runs per ID. Schema version is unchanged; clean complete runs keep byte-identical output and no extra stderr. See [docs/taskquality.md](docs/taskquality.md).

#### 0.16.1

- `tool_version` is `0.16.1`. Downstream: pin to the `v0.16.1` tag, not a commit.

- #247: `fetch` now includes `pull_request` runs from old heads prior to rebase/force-push. For PRs fetched after merge, `ci_first_green` may decrease and `ci_billable_minutes` may increase; existing snapshots require `--refetch`, and period-over-period comparisons should use the same version. See [docs/taskquality.md](docs/taskquality.md).

#### 0.16.0

- `tool_version` is `0.16.0`. Downstream: pin to the `v0.16.0` tag, not a commit.

- `mcq-weekly run --configs` (#241): optional per-repo `taskquality-config` JSON (`kind: "mcq-weekly-run-configs"`, `schema_version: 1`) so fallback runs can match `collect` scoring; omitted repos keep `DEFAULT_CONFIG`, and invalid files/repos/configs exit 2 before any `gh` call. See [weekly driver](docs/weekly-driver.md).

- Workflow artifacts have explicit retention: qmetrics 7 days; code and task reports default to 90 days.

- `mcq-report skill-effect` joins arch-delta rows by their validated full `id` when present, including cross-repository PRs; legacy rows retain the ticket-repo key. See [skill-effect](docs/skill-effect.md).

- Weekly tables optionally include ordered `merged_prs` identities; arch-delta PR entries include valid full `id` values. See [weekly table](docs/weekly-table.md) and [weekly driver](docs/weekly-driver.md).

- `mcq-weekly collect-arch-delta` (#229): when two points share `tool_version` and `schema_version` but their `arch_score.formula_version` differs or does not match the collector's, only `arch_delta` is `null` (`note: "formula_mismatch"`); `legacy_delta` is still computed and ticket-level `code_quality` counts the arch term as 0 when all PRs are structurally unavailable.

#### 0.15.0

- New `mcq-weekly merge-compliance` (#222): read-only weekly merge compliance report that reuses an external rules repo's official evaluator and historical `pmo/models.json` with pre-merge CI cutoff/attempt handling, per-repo bisection on the 1000-result search cap, snapshot replay (`--offline`), and atomic publishing to an independent `--work` directory. See [docs/weekly-driver.md](docs/weekly-driver.md) (`merge-compliance`).
- `tool_version` is `0.15.0`. Downstream: pin to the `v0.15.0` tag, not a commit.

#### 0.14.0

- Architecture score formula `arch-score-v2` (#118): `qmetrics-repo.json` `arch_score.formula_version` is `arch-score-v2` (was `arch-score-v1`). A method that uses `super`, `__class__` or an async comprehension no longer counts as an accessor, so a class with such a method is not exempt as an accessor-only class and its cohesion can change. See [docs/periodic.md](docs/periodic.md) §10 and [docs/design-notes/109-architecture-score.md](docs/design-notes/109-architecture-score.md).
- `mcq-weekly collect-arch-delta` (#118) marks a PR whose before or after point was scored with another formula version as `not_comparable` with `note: "formula_mismatch"`; both deltas are `null`. Upgrade order: the collector (`mcq-weekly`, v0.14.0) first or together with the `qmetrics-ref` pin of each caller. A caller that bumps before the collector gets deltas that the old collector labels as old-formula. A PR whose before or after artifact is still v1 stays `formula_mismatch`, so while a caller has not bumped, its PRs get no Δ, even when the collector is already v0.14.0. `formula_mismatch` does not make the run incomplete: the exit code stays 0 (only `fetch_failed` and `no_artifact` do), so check `note` in `arch-delta.json`. See [docs/weekly-driver.md](docs/weekly-driver.md) (`collect-arch-delta`).
- `collect-arch-delta`'s per-ticket values include only the merged PRs listed in that ticket's report (#211). A report that lists a PR as merged while the snapshot does not exits 2 `no_snapshot`; a report without a valid `prs` list exits 2 `no_run`; re-run `collect`. `code_quality_delta`, `arch_delta_sum` and `legacy_delta_sum` are not directly comparable with tables produced by earlier versions.
- `collect` and `collect-code` write an optional `list_errors` key to `run.json` when an artifact listing failed (#130): `{kind, exit_code, summary}` per repo, from closed vocabularies. Exit codes and every published file other than `run.json` are unchanged. See [docs/weekly-driver.md](docs/weekly-driver.md).
- `mcq-report table`'s duplicate-ticket check is now case-insensitive: two reports whose tickets differ only in case (for example `acme/widgets#201` and `Acme/widgets#201`) exit 2 `duplicate_ticket` (exit 0 in 0.13.0). The message no longer names the ticket.
- `mcq-report drift` (#187): a quoted value that contains a comma inside a flow mapping in a workflow is now kept as one value (0.13.0 split it). `mcq-weekly collect-callers` uses the same parser.
- New `mcq-report skill-effect` (#194; `--roster`, `--cutover`, `--pr-meta`, `--out`, and `--md` when given must live outside git worktrees, exit 2 `private_in_repo` otherwise). Output kind `mcq-skill-effect`, `schema_version` 2; `summary` has `duplicate_prs` and `unjoined_prs`, and `formula` has `config_digest_count`. A report without a non-empty `config_digest` exits 2 `config_mismatch`. See [docs/skill-effect.md](docs/skill-effect.md).
- New `mcq-weekly collect-pr-meta` (#194): reads the published run's reports and writes the private `pr-meta.json` (kind `mcq-task-pr-meta`, `schema_version` 2) into the work directory. It calls `gh api repos/{repo}/pulls/{number}` once per PR and needs `pull-requests: read` (see [docs/weekly-driver.md](docs/weekly-driver.md)). It exits 3 and writes a partial file when a PR fails; the reader rejects a partial population. See [docs/skill-effect.md](docs/skill-effect.md).
- `tool_version` is `0.14.0`. Downstream: pin to the `v0.14.0` tag, not a commit.

#### 0.13.0

- `mcq-report table --arch-delta` (#156) adds an optional `code_quality` per row, five summary keys, and a top-level `formula`. It reads the `arch-delta.json` that `mcq-weekly collect-arch-delta` writes, and its window must equal `--from`/`--to` (exit 2 `window_mismatch` otherwise, no file written). Without the flag the output is byte-identical; `schema_version` stays 2. `mcq-report compare` does not read the new keys. See [docs/weekly-table.md](docs/weekly-table.md) §1.
- New `mcq-weekly collect-arch-delta` (#156): per-ticket code-quality Δ from the merged PRs' before and after points, run on the same `--work` as `collect`. It needs `pull-requests: read` and `contents: read` in addition to the `collect` permissions; see [docs/weekly-driver.md](docs/weekly-driver.md).
- `mcq-report arch-weekly` (#174) is one row per `(repo, target)`: `repos[]` gains `target`, and the output `schema_version` goes 1→2. Summary keys become `total_repos` (distinct repos), `total_rows`, `scored_rows`, `null_rows`, and a new `dropped_targets`. A v1 `--prev` is still accepted and marks the week as a migration week (`migration` key and a Markdown line). Downstream readers should accept arch-weekly `schema_version` {1, 2} and key rows by `(repo, target)`. See [docs/periodic.md](docs/periodic.md) §10.1 「多 target」.
- `mcq-weekly collect-code` (#174) caps candidates per `(repo, target, ISO week)`, not per repo, and adds `--max-targets-per-repo` (default `8`). A repo over the target cap exits 3 and lists the skipped targets in `run.json` `targets_skipped`.
- Task-level code quality (#156): the frozen formula `code-quality-v1` combines the legacy ratios (`legacy-quality-v1`) and the architecture score (`arch-score-v1`) per merged PR (merge commit against its first parent), with weights `legacy 0.5` / `arch 0.5`, `k` 1, no clipping, and scales `max(frozen, floor)`. The frozen scales are `0` for both, so the effective scales are the floors `0.05` (legacy) and `0.10` (arch); the constants file for `collect-arch-delta --formula` is [docs/examples/weekly-driver/arch-delta-formula.json](docs/examples/weekly-driver/arch-delta-formula.json). `collect` now also saves the verified task snapshot under `<work>/snapshots/` so that `collect-arch-delta` can run on the same `--work` (#191).
- Known limits of the acceptance run (2 repositories, 4 weeks, 435 tickets, 1029 PRs): 63% of tickets get a legacy delta, but only 15% of PRs (154) have the architecture delta; 571 PRs are `no_modules` and 295 are `no_artifact` (one repository keeps artifacts for 1 day). `|ΔL|` and `|ΔA|` have median 0 (non-zero medians 0.0057 and 0.015), so ticket deltas are small. `collect-arch-delta` took about 147 minutes and 1,286 API answers; plan a run of at least 2.5 hours. Re-running on the same `--work` repeats the API calls (no resume). Better architecture coverage will come as a later formula version.
- `tool_version` is `0.13.0`. Downstream: pin to the `v0.13.0` tag, not a commit.

#### 0.12.0

- `mcq-report drift` and `mcq-weekly collect-callers` (#165): a `quality.yml` caller that passes `with.qmetrics-ref` is now kind `quality` and is checked against the quality reusable's inputs, `runs-on`, and permissions (no `legacy_entry`). `legacy` now means a `quality.yml` caller without `qmetrics-ref` that has not been migrated. The drift output `schema_version` goes 1→2; the snapshot and run record stay at 1. Downstream readers should accept drift `schema_version` {1, 2} and the kind values {code, task, legacy, quality}. Consumers outside this repository were not checked.
- `quality.yml` (the PR diff and gate entry) now follows the same rules as the report entries: `qmetrics-ref` is required with no default, `runs-on` and `allow-label` are inputs, third-party actions are pinned by full SHA, every `run` starts with `set -euo pipefail`, and the job token is read-only. A caller that passes `qmetrics-ref` must also bump `uses:` in the same change. The Gate step only passes `--allow-label` when the label is not the default, so callers on an older `qmetrics-ref` keep working.
- `tool_version` is `0.12.0`. Downstream: pin to the `v0.12.0` tag, not a commit.

#### 0.11.0

- `qmetrics gate --allow-label` (repeatable, exact match; default `quality:arch-ok`, so existing callers are unchanged). An empty or all-blank value exits 2 before the event is checked.
- Config `schema_version` 3 with four optional keys: `structure_note_markers`, `arch_role_prefixes`, `arch_role_suffix`, `arch_verdict_pattern`. They are not part of `DEFAULT_CONFIG`; without them, outputs, digests and the review-line vectors are byte-identical. Version 1/2 configs that carry a new key are rejected. A repo that uses config version 3 must upgrade its aggregator (`mcq-weekly`) first, or the artifact is refused.
- New `mcq-report drift` and `mcq-weekly collect-callers`: read-only detection of caller drift (pins, job shape, legacy entry, permissions, schedule, `runs-on`, `with`), built on a minimal workflow-YAML parser. Exit codes 0/2/3/4.
- `mcq-report compare` output `schema_version` 1→2; the 21 metrics are unchanged, but their names and order are now documented as the contract. v1 (18 metrics) is no longer produced. Downstream readers should accept exactly {1: 18 metrics, 2: 21 metrics}.
- `tool_version` is `0.11.0`. Downstream: pin to the `v0.11.0` tag, not a commit.

#### 0.10.0

- `qmetrics repo --json` gains an additive field `arch_score` (a composite of LCOM4 cohesion, cycles, fan-out coupling and a complexity guardrail; formula `arch-score-v1`), plus `worst_modules`; `--top-modules` sets how many are listed (default 5). `REPO_SCHEMA_VERSION` stays 1; readers that predate the field ignore it.
- New subcommand `mcq-report arch-weekly`: offline roll-up of each repo's `arch_score` into a weekly report, with `delta_vs_prev_week`, `worst_modules` and null reasons. Its Markdown sits next to the task-quality weekly table.
- New subcommand `mcq-weekly collect-code`: one step that gathers each repo's code artifact and runs `arch-weekly`. It is read-only and keeps at most 5 candidates per repo per week; it needs `actions:read` and `contents:read`.
- No `schema_version` is bumped: snapshot 1, report 2, table 2, compare 1, repo 1.
- `tool_version` is `0.10.0`. Downstream: pin the central scheduler to the `v0.10.0` tag, not a commit.
- CI and tests only (no user-visible behavior change): `tests/test_public_names.py` adds an incremental scan over the PR's changed range, which needs the full history checkout (`fetch-depth: 0`).

#### 0.9.0

- `taskquality-report` gains three `metrics` keys: `ci_runner_seconds` (integer seconds), `ci_billable_minutes` (each job rounded up to a whole minute, then summed) and `ci_jobs_incomplete` (integer; 0 means complete. An unfinished run, or one whose `event` is unknown, counts 1 by itself, and when `jobs_total_count` disagrees with the number of jobs the difference is counted, so unknown jobs are never silently dropped). `mcq-weekly-table` carries the same three keys in `rows` and `summary`, and its Markdown gains two trailing columns, `CI 秒` and `CI 計費分`.
- No `schema_version` is bumped: snapshot 1, report 2, table 2, compare 1. New and old tools read each other's files. An old snapshot or report without job data gives the three fields as `null` (the weekly table lists them under `_null_rows`), not 0.
- Cost definition: for every PR of the ticket, every attempt of every workflow with `event=pull_request` contributes each job's `completed_at − started_at`, with fractional seconds truncated to whole seconds first. `ci_workflows` only affects `ci_first_green`, not the cost. Unfinished jobs and jobs with a missing time are excluded and counted in `ci_jobs_incomplete`; treating a `completed` run with an empty `jobs` array as 0 is an explicit assumption, and a larger `jobs_total_count` counts the difference. `ci_billable_minutes` does not apply runner multipliers and is not a GitHub bill (it is an estimate).
- Jobs for each attempt are fetched once per `fetch` (no reuse across fetches), deduplicated across PRs (the same `run_id` in different repos is a different run, so it is not reused). The scheduled run does not fetch tickets that already have a final artifact; `prov` and artifact-less tickets are fetched again. `mcq-weekly collect` still makes zero API calls for jobs (it reuses the artifact snapshot).
- `mcq-report compare` adds three count rows. When an old weekly table lacks them, before/after/delta are `null` with a `delta_reason` of `before_evidence_missing` / `after_evidence_missing`, not a rejection; when the required evidence is present but the coverage is incomplete, the delta is `null` with the existing reason.
- `tool_version` is `0.9.0`. Downstream: pin this repo's weekly-table examples and vectors to the 0.9.0 tag instead of `main`, or the new columns show up immediately.

#### 0.8.0

- `taskquality-report` and `mcq-weekly-table` move to `schema_version` 2. The same input can produce different metric values under 0.7.1 and 0.8.0 (looser built-in grammar, verdict whitelist and its guard, architect/structure roles), so do not compare v1 and v2 numbers directly; `config_digest` changes as well.
- The verdict whitelist guard can only turn values into `null`: a merged PR with a pre-merge line that matches the pattern but whose conclusion is not in `pass_verdicts`/`fail_verdicts` gets `first_review_pass`, `fix_rounds`, `approved_head_stale` and `first_review_head_stale` as `null`, and the ticket's matching metrics, `first_review_head_stale_prs` and `clean` are `null` too. The loosened grammar also counts review lines that 0.7.1 could not read, so `clean`, `unreviewed_merged_prs`, `first_review_pass`, `fix_rounds` and the denominators may change. Architect/structure role lines only change `unparsed_verdict_lines`.
- `mcq-report table` only accepts reports with `schema_version: 2`; one v1 report in the directory fails the whole run with exit 2 `bad_schema_version`, and the message names the file and both versions.
- `mcq-report compare` requires the same `schema_version` on both sides (1/1 or 2/2). The first comparison of a v1 weekly table against a v2 one exits 2 `bad_schema_version`; wait until both sides are v2.
- Not collected in this release: review verdicts whose first line contains `結論：` but does not start with `…審查：` (the blind spot).
- `tool_version` is `0.8.0`. Downstream: re-run `mcq-weekly collect` to produce v2 tables, and pin the new 0.8.0 tag instead of `main`.

#### 0.7.1

- Collect reliability fixes only (no interface change): a population lookup that hits a rate limit never leaves that repo's artifact list in the manifest (now covered by tests); the manifest is replaced only after the table was published, so a failed publish leaves it unchanged; call spacing is measured on a monotonic clock.

#### 0.7.0

- `mcq-weekly collect` fetches each repo's existing task-quality artifacts, re-scores them offline with the current tool version, and takes optional cost inputs. It replaces central per-ticket fetching as the default path; `select` / `run` stay as a fallback for historical backfill and missing artifacts.
- `--min-interval` (default 3 s) and `--min-remaining` (default 2500) on `select`, `run`, and `collect`.
- The weekly table gains top-level `notes`, `provisional_tickets`, and `failed_tickets`. These are additive; `schema_version` is unchanged.
- Cost files are found as `<owner>__<repo>__<n>.json` or `<owner>__<repo>__<N>.taskquality-input.json`, matched case-insensitively. See [docs/weekly-driver.md](docs/weekly-driver.md).

#### 0.6.0

- `usage.by_role_model` is added, and usage gets weighted units (`weighted_micro_units`, `weighted_null_rows`). Input keys: `weighted_micro_units` and `agent`; `agent` never appears in the output.
- PR level: `first_review_head_stale` and `ci_runs`. Metric: `first_review_head_stale_prs`.
- `mcq-report table` prints the weekly table; see [docs/weekly-table.md](docs/weekly-table.md).
- `mcq-report compare` compares weekly tables before and after; see [docs/weekly-compare.md](docs/weekly-compare.md).
- `mcq-report skill-effect` reports PR quality with and without a skill (#194; reads private roster, cutover and pr-meta inputs that must live outside git worktrees); see [docs/skill-effect.md](docs/skill-effect.md).
- New driver `mcq-weekly` (select / run); see [docs/weekly-driver.md](docs/weekly-driver.md).

#### 0.5.0

- Built-in `verdict_pattern` now accepts one full-width parenthesised note after the model (whitespace allowed) and a `；`/`;` remark after the head. The built-in `config_digest` changes, so 0.4.x and 0.5.0 reports are not directly comparable.
- Merged PRs only count verdicts at or before `merged_at`. New keys `post_merge_verdicts`, `unparsed_verdict_lines`, `structure_note_verdicts` and `nonstandard_verdict_lines` appear at PR level and as merged-PR sums in metrics, together with the `unparsed_verdict_lines` warning.
- A verdict line whose note mentions 架構／結構 counts as a structure review (legacy form; use `結構審查：`).
- Custom configs keep their own pattern; it is not updated automatically.
- Grammar: [docs/review-lines.md](docs/review-lines.md). Vectors: [tests/vectors/review_lines.json](https://raw.githubusercontent.com/FATESAIKOU/MyCodeQuality/v0.5.0/tests/vectors/review_lines.json).

## Optional gate (Q1)

By default the workflow only reports. Set `fail-on: q1` to also fail **pull_request** runs (pushes stay report-only) when either of two events, whose baseline is 0, appears:

- `crossing_1000`: a file crosses 1000 lines;
- `ast_dup`: a new function has the same AST as an existing one.

If either count is `null` (undetermined, e.g. a syntax error under `src`), the gate fails too. A reviewer who has judged the change acceptable lets it through by adding the exact allow label to the PR. The default allow label is `quality:arch-ok` (case-sensitive, no near matches); the CLI's `--allow-label` (repeatable) changes it, and the gate then prints a notice instead of failing. Make the calling workflow also run on `labeled` and `unlabeled` so adding the label re-runs the check:

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, labeled, unlabeled]
jobs:
  quality:
    uses: FATESAIKOU/MyCodeQuality/.github/workflows/quality.yml@<ref>
    with:
      fail-on: q1
```

In the reusable workflow the same label is set with the `allow-label` input (default `quality:arch-ok`). A non-default value needs `qmetrics-ref` v0.11.0 or later, because older qmetrics does not accept `--allow-label`.

The decision is also a CLI: `qmetrics gate --file qmetrics.json --event <push|pull_request> --labels-json '["quality:arch-ok"]' [--allow-label=LABEL ...]` (the allow label defaults to `quality:arch-ok`; use the `=` form for a label that starts with `-`; a blank label is a tool error). Exit 0 = pass (or event not judged), 1 = gate failed, 2 = tool error (report file missing, not JSON, wrong shape, bad labels JSON; stderr has a code and a message). It reads only the given file: no network, same input gives the same output. `qmetrics diff` and its JSON schema are unchanged.

In this repo's own `ci.yml`, `qmetrics-ref` is the PR head SHA (or the pushed SHA): the repo measures itself with the version under test. Other repos should still pin a tag or commit.

## Measure whole repository (`qmetrics repo`)

Measure the static code quality of an entire repository at a single commit:

```bash
qmetrics repo [--repo PATH] [--rev REV] [--src src] [--tests tests] [--json]
```

- `--rev`: commit to measure (default: `HEAD`). It measures the committed tree at that revision; uncommitted changes in the working tree are ignored.
- Supports shallow repositories (does not require full history).
- Exit codes: 0 = success, 2 = tool error (stderr: `qmetrics: error <code>: <message>`).

### Output format

Without `--json`, prints a human-readable summary. With `--json`, prints a deterministic JSON object following design §3.4:

- `applicable`: boolean, `true` if any `.py` file exists under `src`, `false` otherwise.
- `totals`: `files` (.py count), `lines` (total line count), `functions` (function/method count), `tests` (count of `test_*` functions in `tests`), `cognitive_units` (scoring units: functions not nested in another function) and `cognitive` (sum of their cognitive complexity).
- `counts`: `long_files` (> 1000 lines), `long_functions` (> 50 lines), `deep_functions` (nesting depth >= 4), `ast_dup_functions` (AST-identical functions >= 5 lines, grouped: size - 1 summed), `dup_windows` (6-line duplicate code windows appearing across >= 2 files), `complex_functions` (cognitive complexity > 15 per scoring unit; not part of `smell_events`), `dup_lines` (distinct source rows that fall inside a `dup_windows` window; not part of `smell_events`), and `smell_events` (sum of the five categories).
- `ratios`: `{num, den}` ratios for `long_files` (den: `totals.files`), `long_functions`, `deep_functions`, and `ast_dup_functions` (den: `totals.functions`), `complex_functions` (den: `totals.cognitive_units`, which is not `totals.functions`), and `dup_lines` (den: `totals.lines`). If denominator is 0, the ratio is `null`. No floating-point numbers are output.
- `findings`: detail list for each detected issue (`long_file`, `long_function`, `deep_function`, `ast_dup_function`, `complex_function`, `dup_windows`, `import_cycle`: one entry per module in an import cycle, `value` = size of that cycle), sorted deterministically by `(kind, file, function, value)`.
- `arch`: module import graph under `src` (Python only, stdlib `ast`). `modules`, `edges`, `cycles` (strongly connected components of size >= 2), `modules_in_cycles`, `max_fan_in`, `max_fan_out`, `unresolved_internal_like` and `unresolved_self_prefix` (signs that the import root is wrong; they warn, they do not fix), `shadowed_files` (a `x.py` hidden by `x/__init__.py`), and `packages[]` with Martin's Ca, Ce and instability (`null` when Ca + Ce is 0). Imports inside functions and under `TYPE_CHECKING` count as dependencies; re-exports from a package's `__init__` back into its own children do not. Cycle counts are a trend, not a to-do list. `arch` is `null` when `src` fails to parse, and all zeros with empty `packages` when `src` has no `.py` files.

  Import root limits: module names are relative to the import root.
  When `--src` is a directory that has an `__init__.py`, names get that directory's name as a prefix
  (`acme/widgets.py` is `acme.widgets`); with `--src .` there is no prefix.
  A relative import that climbs above the import root (e.g. `from ...y import z` in a depth-1 package)
  is not an edge. `from ..y import z` in a depth-1 package resolves to the root-level module `y`;
  that is a known loose spot, kept on purpose.
  Known blind spot: a flat import (`import util` in a package under `--src` that has an `__init__.py`)
  resolves to nothing and silently counts as 0 edges, with no warning.
  `arch_import_root_suspect` means an unresolved import matches a module under `--src` at a deeper path
  (`--src` is probably too shallow) or starts with `--src`'s own directory name (the import root is
  probably its parent); the numbers are not changed, only the warning is set.
  `arch_module_shadowed` means two files give the same module name (`x.py` and `x/__init__.py`, or
  `a.b.py` and `a/b.py`); one of them is listed in `shadowed_files` and not analyzed.

- Cognitive complexity is a self-written approximation over Python's `ast` (not SonarQube's numbers: parenthesized boolean sequences, `match` guards, lambdas and recursion are counted differently or not at all). Unit keys are `(qualname, k)`: `k` numbers all definitions that share one full qualname, in source order, wherever they sit (directly in a scope or inside an `if`/`try`/`with`/`for`/`while`/`match` block, at any nesting level). So a top-level `def f` and an `def f` inside an `if` are `("f", 0)` and `("f", 1)`; two `class A` in an `if`/`else` that each have `m` give `("A.m", 0)` and `("A.m", 1)`; and every one of them counts (#31). This is also why `totals.functions`, long/deep function counts, `ast_dup_functions` and the cognitive totals can be higher than before on repos that define the same qualname more than once. Diff mode pairs functions by `(qualname, k)`, so a new definition with the same qualname inserted before an existing one renumbers `k`: the new one can then be paired with the old one and reported as a `changed_function` (for example, a new top-level `def f` in front of an `if X:` `def f` shows as `before: 5, after: 2` instead of an addition). This is a limit of the keys, not a bug in the count.
- `parse_failures`: files that failed to parse (`{file, scope}`). If any file in `src` fails to parse, `totals.functions`, `totals.cognitive_units`, `totals.cognitive`, `counts`, `ratios`, and `findings` are `null` (fail-closed); if in `tests`, `totals.tests` is `null`.
- `warnings`: sorted array of codes from the preflight checks (such as `alternates_present`, `replace_refs_present`) and from `arch` (`arch_import_root_suspect`, `arch_module_shadowed`).

## Daily scores (`qmetrics daily`)

Measure the main branch of one or more local clones day by day, in JST:

```bash
qmetrics daily --config FILE --clones DIR --start YYYY-MM-DD --end YYYY-MM-DD [--out FILE]
```

- `DIR/<dir>` is a local clone for each repo in the config. Use a full clone and fetch it yourself first. The command does not explicitly clone or fetch, or read the clock; Git may download missing objects when a partial clone is used.
- `--start` and `--end` are JST dates, both inclusive. A bad format, or `start` after `end`, is a tool error.
- For each JST day, the commit is the newest first-parent commit of `branch` whose committer time is before the next JST midnight. A day with no new commit keeps the previous commit and reports `changed: false`.
- Config (JSON, `kind` `qmetrics-daily-config`, `schema_version` 1):

  ```json
  {"kind": "qmetrics-daily-config", "schema_version": 1,
   "repos": [{"name": "acme/app", "dir": "app", "branch": "origin/main",
              "targets": [{"name": "core", "src": "src/acme", "tests": ["tests"]}]}]}
  ```

  - `branch` is resolved as given: a fetch-only clone needs `origin/main`, because `main` is the older local ref.
  - `src` is a normalized relative path (`"."` is the repo root). `tests` is a non-empty list of directories or `.py` files, excluded from the measurement; `src` must not be, or lie under, a `tests` item.
  - Unknown keys, a wrong `kind` or `schema_version`, duplicate names, or a rule above are tool errors.
- Output is JSON (`--out` writes a file; otherwise stdout), with `rows` (one per date × repo × target) and `totals` (one per date × repo, then one with `repo: null` for all repos). Each row has `rev`, `changed`, `quality_score`, `arch_score`, the `*_reason` fields, `lines` and `modules`. Each total has `quality_score`, `arch_score`, the `*_reason` fields, `lines`, `targets` (the counted targets) and `scope_changed` (the counted set differs from the day before). `repos[].unmeasured` lists the non-`.py` files of the last day's tree by extension (count and bytes only; file contents are not read).
- `quality_reason` and `arch_reason` are one of: `not_applicable` (no `.py` under `src` after the `tests` exclusion), `no_commit` (no commit yet on that day), `src_failures` (a file does not parse), `no_modules` (arch only). A null value means not computable, never zero.
- Totals are the `lines`-weighted mean of the counted rows, not a mean of repo totals. If any counted row is null for a dimension, that dimension's total is null with the reason of the first such row (sorted by repo and target).
- Exit codes: 0 = success, 2 = tool error (stderr: `qmetrics: error <code>: <message>`, no partial output). The history must be complete: a shallow clone is refused.

Limits:

- Only Python is measured. Other languages appear in `unmeasured` only.
- Tests are excluded from `src`, so imports of test modules from `src` count as unresolved; arch scores change accordingly.
- `analyze` warnings and preflight warnings are not part of the daily output.
- Commit times are committer times. A commit that reaches the branch later with an older committer time, or a clock skew, counts on the earlier day; a backfill may differ from the daily run.

## Limits

- The checks were validated on a small sample; the two Q1 events have no real positive example among real PRs yet (only synthetic cases).
- A copy that only renames variables has a different AST and is not detected.
- A docstring-only change counts as a code change (the comparison is on the literal AST).
- `null` means "undetermined" (for example a syntax error under `src`); Q1 treats it as a failure (fail-closed) until the label is added.
