# mcq-weekly：每週驅動（#63）

把一段時間內關閉的合格單做成週表。**預設路徑是 `collect`（#80）**：取回各 repo 的 workflow 已經發佈的 task artifact，驗證後離線重算、出週表。`select`＋`run` 是備援（見下節）。只用標準函式庫；table 步驟呼叫 `mcqreport.table`（#62）。

## 用法

```
mcq-weekly collect --repos <repos.json> --from <UTC> --to <UTC> --work <目錄> [--costs <目錄>] [--offline] [--no-missing-check] [--min-interval 3] [--min-remaining 2500]
mcq-weekly select --repos <repos.json> --from <UTC> --to <UTC> --as-of <UTC> --out <population.json> [--max-tickets N] [--min-interval 3] [--min-remaining 2500]
mcq-weekly run --population <population.json> --work <目錄> [--costs <目錄>] [--configs <configs.json>] [--refetch | --offline] [--min-interval 3] [--min-remaining 2500]
```

執行方式二選一：`PYTHONPATH=<clone>/src python3 -m mcqweekly ...`，或安裝後使用 `mcq-weekly`。

- `--repos`：`{"kind":"mcq-weekly-repos","schema_version":1,"repos":["owner/name", ...]}`。repo 規則同 taskquality 的 OWNER/REPO；大小寫不分的重複、空清單 → exit 2。檔案放使用方的私有目錄。
- `--from` 含、`--to` 不含（UTC `YYYY-MM-DDTHH:MM:SSZ`，from < to）。程式不讀時鐘。
- `--as-of`：呼叫者標記的資料截點，只寫進母體，見下節。
- `--max-tickets`：每個 repo 最多保留幾張（1～5000，預設 500）；依 closed_at、ticket 取前 N，超過的 repo 標 `truncated`。
- `--costs`：成本匯出目錄，檔名 `<owner>__<repo>__<n>.json`（小寫）或 `<owner>__<repo>__<N>.taskquality-input.json`（C-17，見 collect 一節），內容是 taskquality-input。沒有檔的單成本欄為「—」。
- `--configs`（`run` 專用，#241）：選填 JSON 檔（`kind: "mcq-weekly-run-configs"`、`schema_version: 1`、`configs: {"owner/repo": <taskquality-config>}`），指定各 repo 計分用的 `taskquality-config`（支援 v1／v2／v3）。repo 名大小寫不分；大小寫重複鍵、多餘頂層鍵、無效 `OWNER/REPO`、含不在 `population.repos` 的 repo（`unknown_config_repo`）、或任一 config 未過 `validate_config`（`config_bad_shape`／`bad_pattern`）皆在發出任何 `gh` 呼叫前 exit 2，且不寫出 `runs/` 與 `out.json`。未列出的 repo 照舊用 `DEFAULT_CONFIG`；此檔不受 `private_location` 限制。
- `--min-interval`（秒，有限非負數，預設 3）、`--min-remaining`（非負整數，預設 2500）：見 collect 一節的額度說明。非法 → exit 2，不呼叫 gh。
- `--refetch`：重抓快照（失敗就是失敗，不退回舊檔）。`--offline`：不呼叫 gh，缺快照的單記 failed。兩者互斥。

## collect（預設路徑，#80）

每個 repo：列出 artifact（REST，每 repo 一次分頁列表）→ 每張單取一份（名稱只用來篩：`mcq-task--<owner>.<repo>--i<N>--<YYYYMMDD>--<final|prov>--<8 碼>`，`YYYYMMDD` 是關單的 UTC 日，必須落在窗內；`final` 優先，同層級取 `created_at` 最新，平手取較大的 `id`）→ 下載 zip 到 `<work>/artifacts/<id>/` → 驗證 → 用 artifact 內的 snapshot 與 config **離線重算**（不讀舊版 report 的數字，不連網）→ 缺漏檢查 → 發佈。

- **窗**：`--from`、`--to` 必須是 UTC 日界 `YYYY-MM-DDT00:00:00Z`，from < to，否則 exit 2（artifact 名稱的日期就是 UTC 日）。窗含起、不含迄。
- **版號**：index 自己的 `schema_version` 是 1；`files[]` 的 `taskquality-report` 接受 1 與 2（舊 artifact 1、新 artifact 2；collect 不讀報告內容，用 snapshot／config 重算，所以產出的週表是 2）；snapshot 仍只 1、config 1／2。注意：standalone `mcq-report table` 只收報告版號 2，collect 不受它的閘門影響。
- **只相信 `index.json`**：`kind: mcq-report-index`、`schema_version: 1`、`report: "task"`；`repo`（大小寫無關）與 `ticket` 必須同時吻合請求的 repo 與名稱上的 `#N`；`files[]` 必含 snapshot 與 config，每個 name 都要存在、`sha256` 吻合、不能有清單外的檔；snapshot 的 `ticket` 要等於 index 的 `ticket`；`validate_snapshot`、`validate_config` 必須通過。任一不符 → 該單 `failed(stage=verify)`，其餘照跑。
- **zip 安全**：只收扁平的檔名（`[A-Za-z0-9._-]+`）；拒絕 `..`、絕對路徑、反斜線、子目錄、symlink、重複名、超過大小上限（單檔 16 MiB、總量 32 MiB、zip 本身 32 MiB）→ `failed(stage=download)`，什麼都不寫入。解壓先寫到 `<work>/artifacts/<id>.tmp`，成功後才原子更名；中途失敗會清掉，不留半成品。
- **快取**：`<work>/artifacts/<id>/`，目錄 0700、檔案 0600；命中快取仍跑完整驗證；快取的目錄或檔案若是 symlink → exit 2。驗證失敗的快取會被刪掉重抓（`--offline` 下則記 failed）。
- **成本**：`--costs` 目錄裡每張單的成本檔可以是 `<owner>__<repo>__<n>.json` 或外部成本匯出工具可能輸出的長檔名 `<owner>__<repo>__<N>.taskquality-input.json`（長名只是相容候選，短名優先，不綁定任何特定產出者）。檔名以小寫比對目錄列舉（大小寫不分，`select`／`run`／`collect` 共用同一個查找）；同一張單有多個候選時：精確的小寫短名優先，其次其他大小寫的短名，最後長名，同組內依名稱排序取最小；都沒有 → 那張單的成本欄為「—」。壞檔只讓那一張單 `failed(stage=cost_input)`。
- **快照發佈**：同一張單驗證（重算）通過後，collect 把快照寫回 `<work>/snapshots/<ticket>.json`（目錄 0700、檔案 0600；先寫 `<name>.tmp` 再原子更名），供 `collect-arch-delta` 讀回。該路徑已存在且是 symlink → 不跟隨、不寫穿、也不更名覆蓋連結，記 `failed(stage=write, code=unsafe_path)`，那一張單不進表；其他寫入失敗（`write_failed`、`chmod_failed`）同樣是 `failed(stage=write)`。單一單的寫入失敗不影響其餘單，exit 3。`run` 的即時抓取在 fetch 時就寫快照，不經過這個階段。
- **缺漏檢查**（預設開）：每個 repo 一次 `gh issue list`，規則與 `select` 相同（COMPLETED、層級 c／d、closedAt 在窗內，含前後寬限一日再嚴格過濾，上限 1000 筆）。關單但沒有可用 artifact → `incomplete_reasons` 加 `{"ticket", "reason": "no_artifact"}`；只有過期 artifact → `expired`（不重複記 `no_artifact`）；只有 `prov` → 不算不完整，計入 `provisional_tickets`。`--no-missing-check` 不呼叫 `gh issue list`，`closed_at` 全為 `null`。`--offline` 略過缺漏檢查（run.json 的 `missing_check` 記 `skipped`）。
- **母體（開缺漏檢查時）**：與 `select` 同一份資格（COMPLETED、層級 c／d、closedAt 在窗內）。有 artifact 但不在母體的單不下載、不進表，計入頂層 `notes`（`N tickets with artifacts were outside the c/d population and skipped`）。issue list 失敗或被截斷（1000 筆）的 repo，母體不明，該 repo 的 artifact 一律不採用（repo 記 `list_failed` 或 `truncated`）。`--no-missing-check` 無法判層級：全收，`notes` 加 `level filter not applied (--no-missing-check)`。`--offline` 套用 manifest 內的母體（見「離線」），只有 manifest 沒有母體資訊時才全收並加 `level filter not applied (--offline)`。
- **離線**：`--offline` 零 gh 呼叫，只讀 `<work>/manifests/<key>.json` 與 `<work>/artifacts/`。manifest 是上次線上執行時，成功列出的 artifact 清單（key 由窗與 repos 算出）；沒有 manifest → exit 2 `no_manifest`；某 repo 沒有記錄 → 該 repo `list_failed`。列表成功的 repo 才更新（下載階段才中斷時，該 repo 的完整清單仍會寫入）。母體查詢（issue list）被 rate limit 擋下的 repo 不寫入清單（沒有母體資訊）：離線記 `list_failed`，但同窗較早一次線上執行留下的記錄保留。manifest 在**發佈成功之後**才換成新的：發佈失敗（exit 2）時 manifest 與 `out.json` 都與執行前位元組相同。**離線重算套用線上執行時的母體**：每個 repo 的 `population`（小寫 repo 名為鍵；`status` 為 `ok` 時含 `closed`＝母體單號與 `closed_at`、`skipped_outside`＝母體外 artifact 數；否則為 `list_failed`／`truncated`）與線上相同處理，`notes` 也相同；離線重算的 `skipped_outside` 與 manifest 不符 → exit 2 `bad_manifest`。manifest 沒有母體資訊（舊版，或線上用 `--no-missing-check`）→ 全收，`notes` 加 `level filter not applied (--offline)`。

### 各子命令所需最小權限（唯讀）

以下是每個子命令實際呼叫的 gh／GitHub API（已逐一 grep 核對 `src/mcqweekly/` 與 `src/taskquality/fetch.py`），權限以 GitHub Actions 權限名表示，皆為 read：

| 子命令 | 呼叫的 gh／GitHub API | 所需權限 |
|---|---|---|
| `collect`（線上） | `gh api --paginate repos/{repo}/actions/artifacts?per_page=100`（列 artifact）；`gh api repos/{repo}/actions/artifacts/{id}/zip`（下載）；母體檢查（未加 `--no-missing-check`、非 `--offline` 時）經 `load_population` 呼叫 `gh issue list -R {repo} --state closed …` | actions:read、issues:read |
| `collect-code` | `gh api --paginate repos/{repo}/actions/artifacts?per_page=100`（列）；`gh api repos/{repo}/actions/artifacts/{id}/zip`（下載）；`gh api repos/{repo}/commits/{rev}`（解 commit 日期，快取未命中時） | actions:read、contents:read |
| `collect-arch-delta`（#156） | `gh api --paginate repos/{repo}/actions/artifacts?per_page=100`（列）；`gh api repos/{repo}/actions/artifacts/{id}/zip`（下載）；`gh api repos/{repo}/pulls/{n}/commits?per_page=51`（rebase 判定）；`gh api repos/{repo}/commits/{sha}`（合併 commit 與其第一親的鏈，逐步）。`--offline` 零呼叫。git 模式（`--clones`＋`--config`）：不列 artifact、不下載；僅 1 parent 的 PR 打 `pulls/{n}/commits?per_page=51`，其餘 API 不呼叫 | actions:read、contents:read、pull-requests:read |
| `collect-callers` | `gh api repos/{repo}/contents/.github/workflows`（列目錄；404 時再以 `gh api repos/{repo} --jq .full_name` 確認）；`gh api -H "Accept: application/vnd.github.raw+json" repos/{repo}/contents/{path}`（取檔）；MCQ 公開 repo 的 `gh api repos/{mcq}/commits/{ref}`（解析 `--latest-ref`，非 SHA 時）、範本三檔、`gh api repos/{mcq}/compare/{pin}...{latest}`（每個不同 pin 一次） | 各專案 repo：contents:read；MCQ 公開 repo：唯讀 |
| `collect-pr-meta`（#194） | `gh api repos/{repo}/pulls/{number}`（每張 merged PR 一次；讀已發佈 run 的 report，不列 artifact；`--offline` 零呼叫） | pull-requests:read |
| `select` | `gh issue list -R {repo} --state closed --search … --json …`（只有這一種呼叫，不列 artifact） | issues:read |
| `run`（備援） | `gh api graphql`（issue 的 labeled／unlabeled 事件與 connected／cross-referenced 時間線）；`gh api /repos/{r}/pulls/{n}`、`…/pulls/{n}/reviews`、`…/pulls/{n}/commits`、`…/issues/{n}/comments`；`gh api --paginate /repos/{r}/actions/runs?event=pull_request`、`…/actions/runs/{id}/attempts/{k}`、`…/attempts/{k}/jobs` | issues:read、pull-requests:read、actions:read |

- `gh api rate_limit` 是額度查詢（`pacing.py`），各子命令都會用到，不需要任何額外權限。
- `run` 的 `fetch` 沒有直接呼叫 `contents` 端點，所以表中沒有 contents:read；`collect-code` 才需要（`commits/{rev}`）。
- `collect-callers` 只需要各專案 repo 的 `contents: read`（不需要 `actions`、`issues`、`pull-requests`、`workflows` 寫入權限）。目前彙總身分（`collect`、`collect-code` 用）只有 `actions: read`／`issues: read`（`collect-code` 另有 `contents: read`），沒有 `pull-requests: read`，要跑 `collect-callers` 需營運面另外授權。`collect-arch-delta` 另需 `pull-requests: read`（`pulls/{n}/commits`）與 `contents: read`；`collect-pr-meta` 另需 `pull-requests: read`。這些讀取權限是新增的彙總身分需求，**要營運面另外確認**，本文件不代為決定。
- 以上皆只讀，MCQ 不寫入或觸發任何東西。跨 repo 讀取身分（GitHub App 或 PAT）由營運面決定；token 只應出現在需要它的步驟的環境變數裡，不寫進檔案或 log。

### 額度與預算

- 所有 gh 呼叫（`gh api rate_limit` 除外）之間至少相隔 `--min-interval` 秒（預設 3，約 ≤20 次／分）。間隔以單調時鐘（`time.monotonic`）計，系統時間被調整不會縮短或拉長間隔；額度的 reset 是 epoch 秒，睡眠時間仍以牆鐘計算。
- 每個 repo 列表之前、每次下載之前，查 core remaining；低於 `--min-remaining`（預設 2500）就睡到 reset 再查，最多暫停 3 次。`rate_limit` 查詢本身不計入 gh_calls，也不受間隔限制。
- **rate limit**（429、含 rate limit 的 403、GraphQL RATE_LIMITED）→ 立即中止、不重試；尚未完成的 repo 記 `{"repo", "reason": "rate_limited"}`；下載途中被擋時，該 repo 還沒處理的單（含正在下載的那一張）各記 `{"ticket", "reason": "rate_limited"}`。已有的結果照常發佈，exit 3。一般的 403（權限不足）只讓該 repo 記 `list_failed`，其餘照跑。
- 一週估計：6～7 次列表＋約 400 次下載＋7 次 issue list，約 420 次 REST，在 `--min-interval 3` 下約 21 分鐘；全部命中快取時下載為 0 次。
- run.json 記 `gh_calls`、`gh_api_calls`、`downloads`、`cache_hits`、`rate_limit_waits`（額度暫停次數）、`rate_limit_stop`（中止原因或 `null`）、`quota_checks`、`min_interval`、`min_remaining`、`missing_check`、`artifacts`；`list_errors`（選填，僅列表失敗時，見下一節）。

### `list_failed` 的診斷欄位（#130）

`run.json` 的 artifact 列表失敗不再只有一個字串：`collect` 與 `collect-code` 在**至少一個 repo 的列表失敗**時，於 `run.json` 加一個選填的頂層鍵 `list_errors`：

    "list_errors": {"acme/widgets": {"kind": "exit_nonzero", "exit_code": 1, "summary": "HTTP 403"}}

- 鍵是 repo 的原樣拼法（與 `--repos` 清單的拼法相同），每鍵恰一筆；沒有失敗時整個鍵不出現。
- `kind`：`runner_error`（gh 執行不起來）、`exit_nonzero`（gh 結束碼非 0）、`bad_output`（回傳不是可解析的 artifact 分頁）。
- `exit_code`：只有 `exit_nonzero` 有值（gh 的結束碼），其餘為 `null`。
- `summary`：封閉詞彙，不搬 stderr 原文——`HTTP <nnn>`／`network`／`auth`／`other`（`exit_nonzero`）、`gh_unavailable`／`gh_failed`（`runner_error`）、`bad_json`／`bad_shape`／`bad_time`／`bad_output`（`bad_output`）；判定只讀 stderr，不看 stdout。
- 只影響診斷：`repo_reasons`、`incomplete_reasons`、`failed`、manifest、`table.*`、`out.json`、`artifacts.json`、`arch-weekly.*` 都不含此欄，exit code 不變。`--offline` 零 gh，`list_errors` 不出現；`collect-arch-delta` 沒有此欄。
- 母體（`gh issue list`）失敗仍記 `list_failed` 但不產生條目：線上的 `collect` 中，`table.json` 的 `incomplete_reasons` 有 `list_failed` 而 `list_errors` 沒有＝母體查詢失敗；`--offline` 一律無 `list_errors`。
- `summary` 是給人看的；機器判斷請用 `kind` 與 `exit_code`。

### run 和 collect 的差別

`run` 是**備援**：只用於歷史補算（沒有 artifact 的舊單）與缺 artifact 的補跑，照 `--min-interval 3`、`--min-remaining 2500` 節流。預設不用。`collect` 使用各 repo 打包在 artifact 內的 `taskquality-config` 計分；`run` 未帶 `--configs` 時一律以內建 `DEFAULT_CONFIG` 計分，帶 `--configs` 後可指定各 repo 的 `taskquality-config` 使備援分數與 `collect` 一致（#241）。`run` 在每張**需要即時抓取**的單之前查一次 core remaining（重用快照的單不發任何 gh 呼叫，也不查額度）；額度查詢被 rate limit 擋下時，該單記 `failed(stage=fetch, code=rate_limited)`，其餘單照跑，exit 3。`select` 在每個 repo 列表之前查一次；被擋下的 repo 記 `list_failed`。

### 運作上的限制

- collect 只讀，不寫 GitHub；它讀的是 artifact，不是 PR 原文。跨 repo 的 PR 不收，表會低估這種情況（週表的 `notes` 會寫明）。
- 排程、憑證與跨 repo 讀取身分由營運面決定（見 DESIGN-collect 的追加 2），不在本指令內；`--work`、`--costs` 必須在 git 工作樹之外（排程的 `$RUNNER_TEMP`）。
- 過渡期的人工執行與排程上線日，由 PM 定。

## 母體（population）怎麼選

`select` 查的是**查詢當下**的狀態（`gh issue list --state closed`），條件為：

- 當下 closed，且 stateReason = COMPLETED；
- 最後一次 closedAt 落在 [from, to)；
- 當下 label 含 `層級:c` 或 `層級:d`；兩個都有 → level `c`（c 比 d 大，PM 追加 2 裁定）。

**慣例：層級 label**。母體的資格條件含 `層級:c`／`層級:d` 兩個 label 名，寫死在程式（`select.py` 的 `LEVEL_LABELS`）；它們也是 population 輸出契約的一部分（`rules` 欄位值 `closed-completed-cd-v1`）。參數化會改變規則輸出，所以目前不提供旗標；團隊的 label 命名不同時，需另開單設計（`rules` 值要隨之升版）。

已知限制（**不是歷史快照**）：

- 窗內關閉後又 reopen、現在仍開著的單會漏掉；窗外又關閉過的單會以最後關閉時間判斷。
- 事後改 label 或改名，會改變該單是否入選。
- `as_of` 只是呼叫者標記的截點，gh 查的永遠是查詢當下的狀態；不要把任意回填的時間當成歷史快照。
- 因此母體要**凍結保存**，基準與各週都用凍結的母體重跑。完成事件版本（抓關閉事件）不在本單範圍。

母體的 `repos[].status`：`ok`、`truncated`（gh 回 1000 筆以上，或超過 `--max-tickets`，依保守原則把 1000 筆本身也算截斷）、`list_failed`（gh 非零結束、JSON 壞、或欄位形狀不符；整個 repo 不採用部分清單）。任一非 `ok` → `select` exit 3，母體照寫。

## 快照與 PR 範圍

- 快照存在 `<work>/snapshots/`，預設重用；重用前驗證 kind、schema、ticket 與內容，不符或壞檔即視為不存在（線上重抓，`--offline` 記 failed）。
- 跨 repo PR：`search_repos` 是母體的整個 repo 清單。**清單外 repo 的 PR 不收**，表會低估這種情況；ticket 的引用規則照 taskquality。

## 目錄結構（`--work`，整個目錄視為私有）

```
<work>/
  snapshots/<owner>__<repo>__<n>.json      快取，可跨 run
  runs/<NNN>/                              每次 run 一個，不覆寫
    population.json                        母體的正規化副本
    reports/<owner>__<repo>__<n>.json      只含這次成功產出的報告
    table.json                             週表：incomplete、incomplete_reasons 由 #62 的 build_table 參數帶入；failed_tickets 是驅動加的頂層鍵
    table.md                               人看的表；不完整時結尾附一行註記（由本層加在 render_md 之後，不是 #62 的輸出）
    run.json                               診斷（不在決定性範圍內）
  out.json                                 指標：{"current":"runs/<NNN>"}，原子切換
```

發佈協定：全部寫進新的 `runs/<NNN>/`（每個檔寫完 fsync，目錄 fsync），再寫 `out.json.tmp`、fsync、`os.replace` 成 `out.json`、fsync `<work>`。任何寫入或 table 步驟失敗 → exit 2，`out.json` 不動，舊的結果仍可讀。

權限：目錄 0700、檔案 0600（建立時設定，重用的既有檔案也會收緊）；chmod 失敗 → exit 2。

## 決定性契約

同一份母體＋快照＋成本匯出＋tool_version → `reports/*`、`table.json`、`table.md` 位元組相同。`run.json` 是診斷，不在契約內（它記 fetched／reused、gh 命令數、`gh_api_calls`、`rate_limit_waits`、耗時以外的計數）。所有 JSON 以 `sort_keys`、縮排 2、UTF-8、結尾一個換行序列化；排序：repo 依小寫名稱，ticket 依 (repo 小寫, 號碼)，failed 依 (ticket, stage, code)，`incomplete_reasons` 依 (repo 項先、ticket 項後, 小寫名稱, reason)，完全相同的項目去重（由 `mcqreport.table.build_table` 執行）。

## 版本

`tool_version` 取 `mcqweekly.__version__`（目前 `0.19.1`，與其他套件同值），發版時與其他套件一起升。

## 退出碼

- `0`：全部成功、母體完整。
- `3`：有 failed 單、或母體有 truncated／list_failed 的 repo（輸出照寫，`out.json` 已切換）。
- `2`：用法或設定錯（repos 壞、窗壞、母體壞、costs 目錄不存在、`--offline` 與 `--refetch` 同用）、隱私檢查失敗、發佈或 table 步驟失敗、未預期例外。stderr 一行：`mcq-weekly: error <code>: <msg>`。
- 單一快照、成本檔、快照寫入或 score 的失敗是 exit 3，不是 exit 2。

## 隱私

- `--work`、`--costs`、`--out` 解析 realpath 後，若位於任何 git 工作樹內（往上找到 `.git`）→ exit 2。
- 快照與報告含私有 PR 文字；整個 `--work` 視為私有，不做內容過濾。
- stderr 只印代碼與計數，不印 PR 標題或內文。
- 「agent 名不進輸出」只保證 cost input 的 agent 欄位（由 taskquality／mcqreport 的 usage 聚合保證）；PR 自由文字不在此保證範圍。
- 不讀憑證；gh 的登入由 gh 自己處理。

## table 介面（#62）

`src/mcqweekly/_table.py` 直接使用 `mcqreport.table`：`build_table(reports, window, closed_at=None, incomplete_reasons=None) -> dict` 與 `render_md(table) -> str`。`incomplete_reasons` 由驅動傳入，`incomplete`／`incomplete_reasons` 由 `build_table` 產生，驅動不事後覆寫。`failed_tickets` 是驅動加的頂層鍵（單與 stage、code 的失敗清單，依 (ticket, stage, code) 排序）。table.md 不完整時，結尾的註記是驅動加在 `render_md` 之後的一行。測試以 `table_api` 參數注入假函式。

## 效能紀錄

`run.json` 記 `gh_calls`（run 階段所有 gh 呼叫）、`gh_api_calls`（其中 `gh api` 的呼叫次數；`select` 的 `gh issue list` 不計入）、`api_pages`（一律 `null`）、`rate_limit_waits`（taskquality 的重試等待次數，包含 workflow run 筆數核對的重試等待，加上額度暫停次數）、`quota_checks`（額度查詢次數，不計入 gh_calls）、`min_interval`、`min_remaining`、`tickets`、`prs`、`exit_code`。 `api_pages` 記 null 的原因：taskquality 的 fetch 對 comments、reviews、commits、actions runs 使用 `gh api --paginate`，一次呼叫可能發出多頁請求，而 gh 不回報頁數，所以拿不到真實頁數。端到端時間由呼叫端量測。10 分鐘是試跑的量測目標，不是保證。

---

## `mcq-weekly collect-code`（跨 Repo 架構週報）

一站式收集各 repo 的 `mcq-code--...` artifact、驗證 `index.json` 與 `qmetrics-repo.json`、組裝 `artifacts.json` 並呼叫 `mcqreport.arch_weekly` 產出週報 JSON 與 Markdown。

### 用法

```text
mcq-weekly collect-code \
  --repos <repos.json> \
  --week <YYYY-Www> \
  --work <目錄> \
  [--prev <prev-arch-weekly.json>] \
  [--task-table <mcq-weekly-table.json>] \
  [--collect-only] \
  [--offline] \
  [--max-candidates-per-week 5] \
  [--max-targets-per-repo 8] \
  [--min-interval 3] \
  [--min-remaining 2500]
```

- 未傳 `--prev` 時，收集窗口自動擴展為 `[prev_week.from, curr_week.to)`（涵蓋前一週與本週），以便在無狀態 CI 環境計算 `delta_vs_prev_week`。
- `--collect-only` 只組裝 `runs/<NNN>/artifacts/artifacts.json`，不執行 `arch-weekly` 出表、不切換 `out.json`。
- `--offline` 零 `gh` 呼叫，僅使用已儲存的 `manifests/code-<key>.json`、`<work>/artifacts/<id>/` 與 `<work>/commits/`（不重新截斷）。
- `--max-candidates-per-week K`（整數 `1`–`50`，預設 `5`；非法 → exit 2 `bad_arguments`）：先依 `artifact_name` 去重，再依 `(repo, target, 名稱日期所屬 ISO 週)` 分組，每組只保留 `created_at` 最新的 `K` 份（同分時 `artifact_name` 升冪）；其餘不下載、不查 commits，計入 `run.json` 的 `candidates_skipped`（每 repo 一個計數，為該 repo 所有 target 被丟份數之和）。注意：上限依 `created_at` 截斷，而 arch-weekly 依 `committed_at` 選取；兩者順序不一致，且同一 (repo, target, ISO 週) 的候選數超過上限時，`committed_at` 最新者可能不在收集結果中。
- `--max-targets-per-repo N`（整數 `1`–`50`，預設 `8`；非法 → exit 2 `bad_arguments`）：每 repo 最多收集 N 個 target（依名稱字典序）；超出者不收集，列入 `run.json` 的 `targets_skipped`（`{repo: [target…]}`，只含非空者）並使 exit 為 3，stderr 每個 repo 印一行 `warning:`。`--offline` 不重新截斷，不計 `targets_skipped`。單 target 或 target 數不超過 N 的 repo 行為與輸出不變。
- `run.json` 的 `list_errors`（選填）與 `collect` 同形狀，見「`list_failed` 的診斷欄位（#130）」。
- `collect` 與 `collect-code` 各自使用獨立的 `--work` 目錄。

### `--work` 佈局

```text
<work>/
  artifacts/<id>/                  # 共用快取（0700/0600，禁止 symlink）
  commits/<repo_slug>__<rev>.json  # committed_at 快取
  manifests/code-<key>.json        # 離線清單
  runs/<NNN>/
    artifacts/
      artifacts.json               # kind: "mcq-code-artifacts", schema_version: 1
      <id>/                        # 已驗證檔案副本（禁止 symlink）
    arch-weekly.json               # mcq-arch-weekly v2，每列一個 (repo, target)（--collect-only 省略）
    arch-weekly.md                 # Markdown 週報（--collect-only 省略）
    run.json                       # 診斷統計
  out.json                         # {"current": "runs/<NNN>"}（--collect-only 不切換）
```

### Exit Code

- `0`：全部 repo 成功（含 `not_applicable` / `no_modules`）。
- `2`：參數錯誤、`--work`/`--prev`/`--task-table` 位於 git 工作樹內、快取含 symlink、`--offline` 缺 manifest 或寫檔失敗。
- `3`：任一 repo `list_failed`、全過期 `expired`、artifact 失敗、`rate_limited` / `quota_unknown`（限流立即中止優先於盡量收：中止後不再發任何 `gh` 呼叫，所有有候選但未寫入 manifest 的 repo 皆記 `rate_limited` / `quota_unknown`，已完成並寫入 manifest 的 repo 照常發佈），或 `arch-weekly` 逐 repo 結果為 `missing_artifact` / `invalid_artifact` / `src_failures`。

### 額度估計與排程身分

- 以 10 個 repo、每週每 repo 去重＋截斷後候選數 $M \le K$（預設 $K=5$；兩週無 `--prev` 時每 repo 最多 $2K$ 份）計：冷快取為 $10$ 次列表 + 每保留候選 $2$ 次 REST（1 次 zip 下載 + 1 次 `commits/{rev}`），上限約 $10 + 40K$ 次 REST（$K=5$ 上限約 210 次 REST，在 `--min-interval 3` 下約 10.5 分鐘；實際常見 $M \le 5$ 時更低）；暖快取重跑約 10 次 REST。
- 截斷取捨：若舊 commit 在同一週內被重跑超過 `K` 次且 `created_at` 比最新 commit 還新，可能漏掉真正最新 commit 的 artifact。
- 排程所需跨 repo 讀取身分由營運面決定。

## `mcq-weekly collect-arch-delta`（任務 Δ，#156）

讀 `mcq-weekly collect` 在同一個 `--work` 發佈的那一輪（`out.json` → `runs/<n>`）與任務快照，對每張票的已合併 PR（見下）取合併前後兩個點的 `qmetrics-repo.json`（只用 artifact：取不到的點記 `no_artifact`，不補算），算出逐票的程式碼品質 Δ，寫入該輪的 `arch-delta.json`。唯一做 gh 呼叫的步驟；不跑 git，不補算。公式常數來自 `--formula`（kind `mcq-arch-delta-formula`），本命令不內建任何數字；常數要在驗收時實算後凍結，見 `docs/design-notes/156-task-score-arch.md` §4.2。

```
mcq-weekly collect --work <work> ...                      # 先跑，同一個 --work
mcq-weekly collect-arch-delta --work <work> --formula <formula.json> [--offline] [--min-interval 3] [--min-remaining 2500]
mcq-report table --reports <reports> --from <UTC> --to <UTC> --arch-delta <work>/runs/<n>/arch-delta.json --out <table.json> [--md <table.md>]
```

- #255 多 target：同一 PR 前後候選集合須相同；否則不下載且兩維為 `no_artifact`，週表票列為 `partial`。集合相同時按前後 `arch.modules` 平均作權重合併每個 target 的 Δ，先合併再捨入；tool/schema 版本須全相同。`source` 是各邊以逗號連接、排序的候選名稱（空邊 `none`），外部讀者須確認相容性。無快取時 T 個 target 最多下載 2T 份；假設目錄互斥且清單完整，不能偵測兩邊同缺或重疊，分數為近似值。詳見 [設計](design-notes/255-multi-target-delta.md)。
- **必須與 `collect` 同一個 `--work`**：讀不到已發佈的那一輪 → exit 2 `no_run`（不靜默輸出空檔）。`collect-arch-delta` 與 `collect-code` 各自的 `--work` 不共用，但兩者都可獨立排程，只要都早於成本週報（`docs/design-notes/156-task-score-arch.md` §7）。
- 票的 PR＝本輪該票 report 中 `state` 為 `merged` 的 PR（合併 commit 取自同一份任務快照）。report 以 `no_ticket_ref` 排除的 PR 不查、不算。沒有任何這種 PR → 該票 `no_merged_pr`。report 列的 PR 在快照中不是已合併 → exit 2 `no_snapshot`，重跑 `collect`。exit 2 不寫也不刪 `arch-delta.json`：該輪若留有先前產的檔，不要拿它餵 `table`。
- `tickets[].prs[].id`（#234）：合法的完整快照識別 `owner/repo#n` 原樣輸出，包含 `fetch_failed` 等狀態；舊快照中編號有前導零、為 0、超過 9 位或名稱不合法的識別照舊計算但省略 `id`。`pr` 整數仍保留。同一輪報告產出的週表若有 `merged_prs`，其集合等於該票 arch-delta 的 `id` 集合；不同輪不能假定相同。快照後續出現重複時 arch-delta 仍會重複列出及計算，讀取端須自行檢查。
- 回補舊週的前提是快照與所有收集及 arch API／artifact 快取齊全。`collect --offline` 會發布新輪並切換 `out.json`；不想改目前輪次時，先將整個 `--work` 複製到另一個私有目錄。以原參數在複本執行 `collect --offline`，再對相同 `--work` 與 `--formula` 執行 `collect-arch-delta --offline`。檢查每步退出碼：缺快取可能 exit 3 並寫 `fetch_failed`；exit 2 時不可使用殘留檔。新輪 `table.json` 含 `merged_prs` 但不含 `code_quality`；要有架構欄位，對新輪 `reports` 與 `arch-delta.json` 以原 window 和原 population 執行上述 `mcq-report table`，輸出到新的私有路徑，勿覆蓋輪次檔。比對新表刪除 `merged_prs`、頂層 `tool_version` 後與原帶架構欄位表相同，且新 arch-delta 刪除 `id` 後與原檔相同；否則不能視為同一資料。單獨合成的表沒有 `failed_tickets`、`provisional_tickets`、`notes`，`incomplete` 為 false、`incomplete_reasons` 為空，Markdown 沒有不完整附註；未給 population 時 `closed_at` 為 null。完整性應看同一輪 collect 表，兩份一起保存。
- `--offline`：零 `gh` 呼叫，只重放已存的 GitHub 回應與快取的 artifact；快取不在就 `offline_missing`，該 PR 記 `fetch_failed`（票 `partial`）。
- 額度與限流與 `collect-code` 相同（`--min-interval`、`--min-remaining`；限流立即中止，之後每個 PR 記 `fetch_failed`，exit 3）。
- rebase 判定（§2.1）：單親且 N > 1 的 PR 要逐步走第一親鏈（最多 N 步）；N > 50 不檢查，標 `rebase_unchecked`（Δ 照算，票加 `flags`）。
- 退出碼：`0` 全部可算；`2` 用法、輸入或隱私錯（含 `--formula` 格式錯）；`3` 不完整（有 PR 缺資料，或限流中止）。
- `--clones` 路徑（#262）：PR 的 repo 不在 `--config` 內 → 該 PR `repo_not_configured`；合併 commit 不在該 clone 裡 → `commit_missing`，結束碼 `3`，到該 clone 執行 `git fetch` 後重跑。沒有任何目錄計入的列，`source` 是 `["none", "none"]`；`src_failures`、`no_modules` 的列仍是 `git:<目錄名,…>`。
- **額度估計（推論，未測）**：假設一週約 520 個已合併 PR、約 156 個多 commit 的 PR（平均 N＝3、全當單親）。判定 N（`pulls/{n}/commits`）520 次＋取 base（`commits/{merge_sha}`）520 次＋鏈的其餘步 312 次，約 1,352 次；`--min-interval 3` 下約 68 分鐘。artifact 下載約 700 次，約 35 分鐘。兩者相加約 103 分鐘。理論上限（每個多 commit PR 都到 `N_max`）約 8,684 次、約 434 分鐘，由 `--min-remaining` 與限流中止擋住，**不是預期值**。以上數字都未實測，列為 §10.3 的驗收項目。
- 輸出 `arch-delta.json` 位元組相同（無時間戳、鍵排序、縮排 2）；`formula` 區塊記下全部常數，讀的人不需要看程式。
- **公式版本與升級順序（#118；#229 修訂）**：點的 `arch_score.formula_version` 彼此不同或不等於本命令的版本時（且兩點 `tool_version`、`schema_version` 相同），只將 `arch_delta` 設為 `null`（`note: "formula_mismatch"`），`legacy_delta` 仍照常計算；若 `tool_version` 或 `schema_version` 不同則兩個 Δ 皆 `null`。升公式版本時，收集端要先於或同時於呼叫端的 `qmetrics_ref` 升級（舊版收集端會把兩點同為新版的 Δ 標成舊版）。呼叫端升版前產生的 artifact 會持續是 `formula_mismatch`。

## `mcq-weekly collect-callers`（呼叫端漂移讀取層，#139）

讀取各專案 repo 的 `.github/workflows/` 下、指向 MCQ 入口的呼叫端檔，連同 MCQ 最新版範本與一份政策，組成快照目錄，再交給 `mcq-report drift` 的引擎比對。一站式，**唯讀**：不開 issue、不 comment、不寫任何 repo。

### 用法

```text
mcq-weekly collect-callers \
  --repos <repos.json> \
  --policy <policy.json> \
  --latest-ref <tag 或 40 碼 SHA> \
  --work <目錄> \
  [--collect-only] \
  [--fail-on warn|error] \
  [--max-files-per-repo 20] \
  [--max-bytes 262144] \
  [--min-interval 3] \
  [--min-remaining 2500]
```

- `--latest-ref` 必填：由呼叫端傳入（例如發佈流程的 tag）；讀取層不猜「最新」。非 40 碼 SHA 時先解析成 commit。
- `--policy` 的 `mcq_repo` 必填；政策的 `repos` 鍵必須都在 `--repos` 清單內，否則 exit 2 `bad_policy`。政策內容見 `docs/design-notes/139-caller-drift.md` §4.2。
- **版號與 kind（#165）**：`mcq-caller-drift` 輸出的 `schema_version` 為 1 或 2（2 起）；快照與 `mcq-caller-run` 記錄仍為 1。下游讀取輸出時須接受 {1, 2}，`jobs[].kind` 值域為 {`code`,`task`,`legacy`,`quality`}；`legacy` 指缺 `with.qmetrics-ref` 的舊形狀，`quality` 為已遷移的形狀。
- `--max-files-per-repo`（1–50）：一個 repo 的 `.yml`／`.yaml` 檔超過時該 repo 記 `read_failed`（`too_many_files`），不截斷。
- `--max-bytes`（1024–262144）：實際讀到的位元組超過者標 `too_large`，不納入判讀。
- `--collect-only`：只發佈 `runs/<NNN>/snapshot/` 與 `run.json`，不比對、不切換 `out.json`；可把快照交給 `mcq-report drift --snapshot`。

### 讀取的範圍與限制

- 只讀各 repo **預設分支**的 workflow；不在預設分支的呼叫端看不到。
- 列目錄 404 時會再確認 repo 是否存在可讀：確認不了＝`not_found_or_no_access`，不會被當成「沒有 workflow」。
- v1 看不到以 `git clone --branch <tag>`、`git+https://…@<ref>`、`pip install …@<ref>` 取用 MCQ 的 workflow。
- 目前一次執行處理的是 N 個專案 repo；落後數以 `gh api compare` 取得，每個不同 pin 一次，最多 30 個（超過者記 `unavailable`）。

### `--work` 佈局

```text
<work>/
  runs/<NNN>/
    snapshot/                      # snapshot.json、template/、files/<owner>__<repo>/<name>（0600）
    drift.json  drift.md           # --collect-only 省略
    run.json                       # gh 次數、各 repo 狀態與代碼、丟棄的檔名數（無時間戳）
  out.json                         # {"current": "runs/<NNN>"}（--collect-only 不切換）
```

寫入先到 `runs/<NNN>.partial/`，全部完成才更名為 `runs/<NNN>`；寫入途中失敗時 `.partial` 盡力移除，`out.json` 不動。`--work` 位於 git 工作樹內 → exit 2 `private_in_repo`，且在任何 `gh` 呼叫之前。

### Exit Code

- `0`：無漂移，且讀取完整。
- `2`：參數或輸入錯誤（政策、`--repos`、`--latest-ref` 無法解析、範本無法解析、`--work` 位於 git 樹內、寫檔失敗）。在建立任何 run 目錄之前失敗者不發佈任何東西。
- `3`：讀取不完整（有 repo `read_failed`，或限流／額度中止）且沒有達門檻的漂移。
- `4`：有未豁免、嚴重度 ≥ `--fail-on` 的漂移（報告已產出）。與 `3` 同時成立時以 `4` 為準；兩者都記在 `drift.json` 的 `summary`。

### 額度估計

設 $R$ 為 repo 數、$F$ 為每 repo 取到的 workflow 檔數、$P$ 為不同 pin 數：總呼叫數約為 $R$（列目錄）＋ 404 時的確認（至多 $R$）＋ $\sum F$（取檔）＋ 4（解析 ref 與範本三檔）＋ $P$（compare，上限 30）。典型 $R=10$ 約 50–80 次 REST；`--max-files-per-repo` 預設 20 時最壞約 254 次，在 `--min-interval 3` 下約 13 分鐘。

## `merge-compliance`（每週合併合規統計，#222）

分類依序處理 excluded、不確定或不完整資料、統計豁免，再執行一般檢查。可選的規則函式 `stats_exemption` 缺席時沿用既有分類；命中結果列於 JSON 的 `exemptions.stats_exemption`，含 `exemption_id`，Markdown 亦顯示 id。報告版本不變，下游應容忍新鍵。舊快照缺少合併者或 head 分支時不會取得新豁免，須線上重新收集；離線重放不會補資料。仍命中 excluded 的 PR 不會自動轉為豁免，須由使用者調整設定。

唯讀、可重現的子命令：直接重用「規則 repo」的官方判定函式與規則表（含合併當時的歷史 `pmo/models.json` 與合併前 CI 截點），統計時間窗內已合併 PR 的合規情形。設計見 `docs/design-notes/222-merge-compliance.md`。

### 怎麼跑

#### 需要準備的檔與 clone

1. **規則 repo 本機唯讀 clone**：必須為**非 shallow**、且 `pmo/` 目錄下無未提交變更（`git status --porcelain -- pmo/` 為空）；每次排程執行前請先更新至最新 `HEAD`。
2. **`--repos`（必填）**：`kind: "mcq-weekly-repos"`、`schema_version: 1` 的 JSON 清單（不可為空、不可有大小寫重複）。
3. **`--config`（選填）**：非主線分支等排除規則（`kind: "mcq-merge-compliance-config"`、`schema_version: 1`，未知鍵會 exit 2）。
4. **`--owner-approvals`（選填）**：本人同意紀錄 JSON（鍵為 `<repo>#<pr>`，比對時不分大小寫並正規化為小寫，值為 `{"approval_id": "...", "head": "<40 碼 SHA>"}`）。
5. **獨立 `--work` 目錄**：必須位於任何 git worktree 之外，且不可與 `mcq-weekly collect` 共用。

#### 排除設定範例

下例是合成資料，可直接複製後換成自己的 repo、分支與作者。每條規則的 `author` 只能寫一個值；同一類 PR 有多個作者時，每個作者各寫一條。

```json
{
  "kind": "mcq-merge-compliance-config",
  "schema_version": 1,
  "excluded": [
    {"repo": "acme/data-repo", "base_ref": "data/costs", "author": "app/example-uploader",
     "path_prefixes": ["costs/v1/"], "reason": "自動資料 PR"},
    {"repo": "acme/data-repo", "base_ref": "data/costs", "author": "example-owner",
     "path_prefixes": ["costs/v1/"], "reason": "自動資料 PR"},
    {"repo": "acme/service", "base_ref": "drill/base", "reason": "演練分支"}
  ]
}
```

- 自動上傳的資料 PR，作者可能是部署用的 GitHub App（`app/<名稱>`）與擁有者帳號，不一定是 `app/github-actions`。先用 `gh pr view <號碼> -R <repo> --json author` 查實際值。
- 作者寫錯時規則不會命中、也不會報錯，那些 PR 會進母數；第一次設定後請核對報告的 `excluded` 筆數。
- 每週固定執行時，建議週界為週六 00:00 JST 起整 7 天（`--from`／`--to` 為週五 `15:00:00Z`）。

#### 本人同意紀錄漏登

- 紀錄檔由規則 repo 的維護者維護在該 repo 的 `pmo/owner_approvals.json`（格式見上面 `--owner-approvals`）；執行時把 `--owner-approvals` 指到本機 clone 裡的這個檔。
- 漏登，或登記的 `head` 與合併的 head 不同：該筆不會免審，照一般規則判定，報告通常會多出一筆不合規；不會報錯。
- 補法：請維護者在上述檔案補登（`head` 用 40 碼完整 SHA），更新 clone 後重跑。若只要重算最近一次的結果，可加 `--offline`，用同一個 `--work` 與相同的 `--from`／`--to`／`--repos`（只能重放 `out.json` 指向的那一次）。

#### 指令（給排程方照做）

```bash
mcq-weekly merge-compliance \
  --repos /path/to/private/repos.json \
  --rules-repo /path/to/rules-repo-clone \
  --from 2030-01-01T00:00:00Z \
  --to 2030-01-08T00:00:00Z \
  --work /path/to/private/merge-compliance-work \
  [--config /path/to/private/config.json] \
  [--owner-approvals /path/to/private/owner-approvals.json] \
  [--offline] \
  [--min-interval 3] \
  [--min-remaining 2500]
```

- `--from`（含）與 `--to`（不含）須為 UTC ISO8601（`YYYY-MM-DDTHH:MM:SSZ`）且 `from < to`。
- `--offline`：零 `gh` 呼叫，重放 `<work>/out.json` 指向的那份 `input.json`（`window` 與 `repos` 不符會 exit 2）。

#### 輸出位置

```text
<work>/
  runs/<NNN>/
    input.json        # 列舉結果、PR 資料、CI、檔清單、repo_errors、truncated（0600）
    compliance.json   # 結構化報告，kind: "mcq-merge-compliance"（0600）
    compliance.md     # 人類可讀摘要（0600）
  out.json            # 指向最新發佈的 run（原子替換，0600）
```

stderr 摘要行只輸出計數，錯誤訊息亦不回印 repo 名、PR 編號、標題或原始值。

#### Exit Code

- `0`：讀取完整且無 `unverified`。
- `2`：參數／時間窗／設定／`--repos`／`--offline` 快照不符、規則 repo shallow 或 dirty、介面簽名不符、規則表異常、`--work` 位於 git worktree 內（`private_in_repo`）或被其他命令佔用（`work_in_use`）。
- `3`：有 `unverified` 項目、`truncated`、`notes.repo_errors` 非空（仍寫檔），或遇 rate limit／quota 中止（不切換 `out.json`）。

`flags` 的 `out_of_scope` 表示所有合併 PR 的變更均在已驗證量測範圍之外；`scope_unknown` 表示證據不足以判定。這些旗不改變分數或合計。舊檔沒有旗不代表在範圍內；新檔沒有範圍旗亦須同看 `code_quality`。
