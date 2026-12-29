# #248 設計：workflow run 清單完整性檢查

- Issue：FATESAIKOU/MyCodeQuality#248
- 作者：google/gemini-helium-medium
- 狀態：審查修正版（待複審／實作）；一個實作 PR（不升 schema）

## 1. 問題與範圍

現行 `fetch.py:723-730` 抓 `/repos/{owner}/{repo}/actions/runs?event=pull_request&branch={head_ref}`（`--paginate`）後以 `parse_paginated_json` 丟棄 `total_count`。範圍：(1) `total_count` 核對與有限重試；(2) 第二來源（GraphQL `checkSuites`）逐筆補抓；(3) 完整且無補抓／降級時輸出位元組與 stderr 不變、schema 不升版。不做：長時間等待、舊快照重掃、其他端點完整性、變更 `per_page`。

## 2. `total_count` 核對與重試規則

1. 改用 `parse_paginated_pages` 解析每頁（參考 `fetch_run_jobs`）。每頁須為物件且含 `workflow_runs` 陣列；`total_count` 若存在須為非負整數（排除布林）。形狀錯、壞 JSON、空回應或 `gh` 非 0 → `ToolError("incomplete_pagination")`。
2. 依整數 `id` 去重（保留首見順序），避免換頁新增 run 重複計數。
3. `RUN_LIST_CAP = 1000`：`max_total is None` 略過數量比對；`max_total > 1000` 且 `unique >= 1000` 不重試不失敗，印 `ci_runs_capped:` 繼續；`max_total > 1000` 且 `unique < 1000` 或 `max_total <= 1000` 且 `unique != max_total`，皆重試最多 **2 次**（共 3 次，退避 `[2, 5]` 秒，重用注入 `sleeper`），用盡仍不符拋 `incomplete_pagination`，不寫／不覆寫快照。

## 3. 第二來源 GraphQL 查詢與逐筆補抓

**查詢常數**（移除 `matchingPullRequests`；單頁節點上界 `100 × 50 = 5,000`，遠低於 GitHub 500,000 上限）：
```graphql
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      commits(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { commit { checkSuites(first: 50) {
          pageInfo { hasNextPage }
          nodes { workflowRun { databaseId event } }
        } } }
      }
    }
  }
}
```
- **評估摘要**：REST `commits/{sha}/check-suites`（+N 次）實測無 `workflow_run`/`databaseId`/`event`；REST `actions/runs?head_sha=`（+N 次）與主查詢同索引。採 GraphQL（+1 次/PR；`commits` 可續頁，`checkSuites` `first: 50` **不續頁**）。
- **`extract_check_suite_run_ids(data: dict) -> tuple[set[int], bool, str | None, bool]`**：回傳 `(run_ids, has_next_commits, end_cursor, suites_overflow)`；只收 `workflowRun.event == "pull_request"` 且 `positive_int(databaseId)` 之 ID；任一 commit `checkSuites.pageInfo.hasNextPage` 為真則 `suites_overflow = True`；缺 `data.repository.pullRequest` 或 `commits`/`checkSuites` 形狀不符回 `bad_shape`。
- **補抓與錯誤規則**（僅當 `max_total <= 1000` 或 `None`，且 `head_ref` 非空、`pr_head_repo_id` 為正整數時執行）：
  1. GraphQL 限流 → 照既有 `rate_limited` 路徑；其他失敗（非 0、`errors`、缺 `pullRequest`、形狀錯、`suites_overflow`）**不失敗**，印 `ci_runs_unverified: <output_pr_id>: <reason>`（`graphql_failed`/`graphql_errors`/`bad_shape`/`suites_overflow`），照主清單繼續（已取得之 ID 仍可補抓）。
  2. `missing = sorted(expected_ids - fetched_ids)` 非空時，**不重試主清單**，逐一 `GET /repos/{pr_repo}/actions/runs/{id}`（實測欄位與清單相容）。
  3. 共用 `ci_match.positive_int` 檢查 `event == "pull_request"`、`head_branch == head_ref`（區分大小寫）、`positive_int(head_repository.id) == pr_head_repo_id` → 加入 `raw_runs` 走原有配對與 attempt/jobs 流程，印 `ci_runs_backfilled: <output_pr_id> run <id>`。
  4. 分支／repo 不同（含疊 PR 共用 commit）、缺 `head_repository.id`、或 **404** → 靜默忽略；其他非 0 或壞 JSON → `gh_failed`，不寫快照。
  5. PR 無 `head.repo` 或 `head_ref` 為空時略過補抓；**fork PR 之 `pullRequest.commits → checkSuites` 尚未實查（未驗）**。

## 4. API 次數、stderr、週報影響與模組切割

- **API 次數**：一般完整 PR **+1** 次 GraphQL（>100 commits 續頁另計）；有缺漏才每筆 **+1** 次 `GET /actions/runs/{id}`。
- **stderr 三前綴**（完整且無補抓／降級時無新 stderr；同步更新 `docs/taskquality.md`）：
  1. `ci_runs_capped: <output_pr_id> total_count=<max_total> fetched=<unique> (cap=1000)`
  2. `ci_runs_backfilled: <output_pr_id> run <id>`
  3. `ci_runs_unverified: <output_pr_id>: <reason>`
- **週報影響**：`mcqweekly run` 之 `rate_limit_waits` 會包含筆數重試等待（同步補一句至 `docs/weekly-driver.md`）；`gh_api_calls` 會隨新 GraphQL 增加。`collect`／週報表不受影響。
- **模組切割**：`src/taskquality/runs_check.py`（匯入 `formats.ToolError` 與 `ci_match.positive_int`）承擔純解析／身分比對 **及** GraphQL 與補抓編排（透過參數收 `execute_with_retry`、`parse_single_json`、`parse_paginated_pages`、`runner`、`sleeper`、`time_func`），提供 `fetch_and_verify_workflow_runs(...)`。`fetch.py`（目前 908 行）僅替換單一呼叫（約 +20 行，總計 ~928 行）。
- **限制**：長時間異常下可補齊**目前 commits** 之 run；rebase/force-push 前舊 head 的 run 若同時被漏仍無法發現；`max_total > 1000` 且 `unique >= 1000` 時不執行補抓。

## 5. 契約與轉紅測試

| 編號 | 契約 | 轉紅測試 |
|---|---|---|
| C-1 | `total_count` 不符重試 2 次後失敗，不寫快照 | 每次回 `total_count: 3` 僅 2 筆不重複；斷言 3 次呼叫、sleep `[2, 5]`、拋 `incomplete_pagination` 且不寫／覆寫 `--out` |
| C-2 | 換頁重複 ID 或 `total_count` 漂移可重試恢復 | 第 1 次含重複 ID 且 `total_count` 2→3；第 2 次一致回 3 筆；斷言成功且無重複 |
| C-3 | 超 1,000 上限不永遠失敗，低於 1,000 仍失敗 | `1200/1000` → 不重試、成功、stderr `ci_runs_capped:`；`1200/900` → 重試後失敗 |
| C-4 | 壞頁形狀或無效 `total_count` 報錯不寫檔 | 非物件頁、缺 `workflow_runs`、`total_count` 負／布林／字串 → `incomplete_pagination` 且不寫檔 |
| C-5 | 第二來源漏筆逐筆補抓並走既有流程 | REST 1 筆且 `total_count: 1`，GraphQL 含額外 ID，單筆 run 身分相符 → 不重試主清單、補入快照、stderr `ci_runs_backfilled:` |
| C-6 | 疊 PR 共用 commit 不誤報，404 忽略、他錯失敗 | 單筆分支／repo 不同 → 靜默忽略；404 → 忽略；非 404／壞 JSON → `gh_failed` 不寫檔；無 `head.repo` → 略過 |
| C-7 | GraphQL 非限流失敗降級不阻擋，完整時位元組不變 | 非 0／`errors`／缺 `pullRequest`／`bad_shape`／`suites_overflow` → 印 `ci_runs_unverified:` 照主清單繼續；`rate_limited` 照舊拋錯；完整且無補抓時快照／報告位元組不變、無新 stderr、`schema_version == 1` |

## 6. PR 切分

一個實作 PR：新增 `runs_check.py`、串接 `fetch.py`、更新 `docs/taskquality.md` 與 `docs/weekly-driver.md`、更新既有假 runner（`tests/test_fetch.py` `_make_i247_runner` 等、`tests/test_weekly_run.py`），並補齊 C-1…C-7 測試。
