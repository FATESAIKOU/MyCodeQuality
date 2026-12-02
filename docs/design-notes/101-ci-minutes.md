# #101 每票 CI runner 時間：架構設計

- 狀態：設計完成，待 PM 審（本單由架構師寫設計，PM 是非作者審查者）。
- 範圍：快照新增 job 時間、`taskquality` 三個新指標、`mcq-report table` 的 rows／summary／Markdown、`compare` 的新計數欄、文件與範例、API 成本。**不含**實作、不含真機、不含真實 GitHub API 呼叫。
- 資料：全部合成（`acme/widgets`）；沒有真實 repo 名稱、單號或憑證。
- 依據：工單全文、`docs/design-notes/93-review-grammar.md` 的版號與 compare 慣例、`docs/design-notes/11-task-quality.md` 的快照／整數秒慣例、MCC PM 2026-12-02 回覆（欄名／單位／缺值已定，不再待決）。
- 行號以本 worktree 的 `5c5fb1a` 為準。

## 0. 先看這裡：決策摘要

| 題目 | 結論 |
|---|---|
| 1. 快照 | `ci_runs[]` 每筆加選填 `jobs[]`，逐 job 存 `status`、`conclusion`、`started_at`、`completed_at`；不存 job 名稱／runner／log。新 `fetch` 一律寫 `jobs`（可為 `[]`）；舊快照沒有這個鍵。快照 `schema_version` **維持 1**。 |
| 2. 指標 | 每票 `ci_runner_seconds`（整數秒）、`ci_billable_minutes`（每個 job 進位到分鐘再加總）、`ci_jobs_incomplete`（整數，0＝完整）。範圍是該票**所有 PR 的 `event=pull_request`、所有 attempt、所有 workflow、所有 job**；`ci_workflows` 只屬於 `ci_first_green`，不套用在新指標。job 未完成／缺時間：可算的照算，另計 `ci_jobs_incomplete`，**不整欄 null**；只有「舊快照完全沒有 job 資料」才三欄 null＋`ci_jobs_missing`。 |
| 3. 報告／週表 | 報告 `schema_version` **維持 2**；週表 **維持 2**；compare 輸出 **維持 1**。全部是加鍵，既有鍵的值不變；舊報告缺新鍵→週表欄位 `null`（不是 0）。週表 `rows[]` 加三鍵、`summary` 加三鍵與 `_null_rows`；Markdown 在最後加兩欄（`CI 秒`、`CI 計費分`）。compare **納入**三個新計數欄；舊表缺鍵時 before／after／delta 都是 `null`，不升級、不拒絕。 |
| 4. API | 每個 run attempt 多 **1 次** `GET /repos/{r}/actions/runs/{id}/attempts/{k}/jobs?per_page=100`（分頁）。典型每票 1.3～1.6 倍呼叫；排程上限 20 票／repo／次時，每次約 320～640 次，遠低於 5,000/hr；手動 256 票的極端批次可能超過，文件要註明。`score`／`collect`／`table`／`compare` 對 jobs **0 次呼叫**（重用快照）。跨次 `fetch` 不新增快照快取；prov→final 的重抓次數有上限，列為後續選項。 |
| 5. PR 切分 | **兩個 PR**：PR-1 快照＋指標＋`docs/taskquality.md`＋測試；PR-2 週表／compare＋文件＋範例＋測試。兩個 PR 都不升 `tool_version`；release PR 由 PM 決定（建議 **0.9.0**）。每個 PR 單獨合併都不會讓 main 更糟。 |
| 6. 測試 | C-1～C-22，全部合成；涵蓋多 job、多 attempt、未完成、舊快照、無 CI、分頁、去重、Markdown、compare、舊欄不變。實作報告逐條對測試名。 |

## 1. 現況與問題定位（只讀，未改碼）

- `taskquality fetch` 已把每個 PR 的 Actions run 寫進快照的 `ci_runs[]`（`src/taskquality/fetch.py:631-689`）：`run_id`、`workflow`、`event`、`head_sha`、`run_attempt`、`created_at`、`status`、`conclusion`；`run_attempt > 1` 時另打 `attempts/{k}` 補齊（`fetch.py:644-660`）。**沒有 job 層的 `started_at`／`completed_at`**，所以算不出 runner 時間。
- 快照驗證只檢查上述 run 欄位（`src/taskquality/formats.py:191-215`），多餘的鍵會被忽略；這是加欄相容的基礎。
- `score` 的 `ci_first_green` 只取 `run_attempt == 1` 且 workflow 符合 config `ci_workflows` 的 run（`src/taskquality/score.py:232-270`）；PR 的 `ci_runs` 計數也是同一套篩選。這和「該票所有 PR run 的成本」是不同問題，不能直接沿用。
- `mcqweekly collect` 不讀報告的數字，而是用 artifact 裡的 snapshot／config 離線 `score_ticket` 重算（`src/mcqweekly/collect.py:336`、`:491`）。因此 **job 時間必須進快照**；只放在報告或 fetch 期的暫存變數，collect 就重算不出來。
- `mcq-report table` 把報告 metrics 抄進週表 rows／summary（`src/mcqreport/table.py:32-56`、`:96-110`、`:131-140`）；`compare` 以固定順序列計數欄（`src/mcqreport/compare.py:26-38`）。兩者都是 additive 加鍵最安全的地方。
- 目前 `docs/taskquality.md:68` 的 `ci_runs` 欄位說明只有 run 層；API 清單（同檔 `:400-414`）也沒有 jobs 端點。文件要跟著快照契約一起改。

## 2. 快照契約（D-1～D-3）

### 2.1 形狀

`ci_runs[]` 每筆多一個**選填**的 `jobs` 陣列；新 `fetch` 對每個 run attempt 都寫（沒有 job 時是 `[]`），舊快照沒有這個鍵。

```json
{
  "run_id": 9001,
  "workflow": "ci",
  "event": "pull_request",
  "head_sha": "0000000ccccccccccccccccccccccccccccccccc",
  "run_attempt": 2,
  "created_at": "2030-01-02T04:41:00Z",
  "status": "completed",
  "conclusion": "success",
  "jobs": [
    {
      "status": "completed",
      "conclusion": "success",
      "started_at": "2030-01-02T04:41:10Z",
      "completed_at": "2030-01-02T04:43:10Z"
    },
    {
      "status": "completed",
      "conclusion": "failure",
      "started_at": "2030-01-02T04:41:15Z",
      "completed_at": "2030-01-02T04:42:16Z"
    },
    {
      "status": "completed",
      "conclusion": "skipped",
      "started_at": null,
      "completed_at": null
    }
  ]
}
```

每個 job 物件**只有**四個鍵：

| 鍵 | 型別 | 說明 |
|---|---|---|
| `status` | 非空字串 | GitHub job 的 `status` 原樣（例如 `queued`、`in_progress`、`completed`）；不列舉，未來值照收。 |
| `conclusion` | 字串或 `null` | GitHub job 的 `conclusion` 原樣；未完成時為 `null`。 |
| `started_at` | ISO 8601 UTC 字串或 `null` | 原樣；未開始為 `null`。 |
| `completed_at` | ISO 8601 UTC 字串或 `null` | 原樣；未完成為 `null`。 |

**不存** `id`、`name`、`runner_id`、`runner_name`、`runner_group_name`、`labels`、`steps`、`head_sha`、`html_url`。理由：指標只需要時間；job 名稱可能夾帶部署參數等內部資訊，runner 名稱也沒有分析價值。job `id` 只在 fetch 內部用來去重與排序，不進快照。

`jobs` 的順序：fetch 以 job `id` 升冪排序後再拿掉 `id`；同一組資料不管 API 回傳順序，快照位元組相同。

### 2.2 抓取與分頁（`fetch.py`）

在既有 `ci_runs` 建好、排序好之後（`fetch.py:631-689` 的尾端），對每個 `(run_id, k)` **恰好一次**：

```
GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{k}/jobs?per_page=100
```

- `k` 走訪 1..`run_attempt`，包含 `run_attempt` 本身；attempt 1 與被補齊的 attempt 都要抓，不能只抓最新 attempt。
- 用 `gh api --paginate`，每頁 100 筆；分頁的每一頁是 `{"total_count": N, "jobs": [...]}`。現有 `parse_paginated_json`（`fetch.py:234-261`）只會攤平 `workflow_runs`，所以要加一個帶 `list_key` 的解析器（或等價的專用解析器）；**不得改既有呼叫的預設行為**（comments／reviews／commits／runs 的形狀不變）。
- 每頁的 `jobs` 必須是陣列；把各頁串起來，以 job `id` 去重。**同一個 id 出現兩次 → `incomplete_pagination`**（不猜哪一筆才對）；缺 `id`、缺 `status`、`status` 非字串、`conclusion` 非字串且非 `null` → `gh_failed`。`total_count` **不用來判斷完整性**：`gh api --paginate` 的結束碼與 Link 巡覽已是完整性的訊號；多驗一個 `total_count` 只會增加 API 變動時的假失敗。
- 任何一頁非 0 或 JSON 壞 → `incomplete_pagination`，訊息含 `run_id`、`attempt`、頁碼；**不寫快照**。這與既有 comments／reviews／commits／runs 的分頁失敗語義一致（`fetch.py:560-620`），也符合原子寫入（`fetch.py:705-723`）。
- 既有的 `attempts/{k}` metadata 呼叫（`fetch.py:644-660`）**不變**；jobs 呼叫是額外的一次，不是取代它。
- `per_page=100` 是上限；一個 attempt 的 job 數超過 100 時多一頁，仍算「每個 attempt 一次 jobs API（含分頁）」。

### 2.3 驗證與相容（`formats.py`）

`validate_snapshot` 對每個 `ci_run`：

- `jobs` **可缺**（舊快照）；有這個鍵時必須是 list。
- 每個 job 必須是 object；`status` 必須是非空字串；`conclusion` 可缺或 `null`，有值時必須是字串；`started_at`、`completed_at` 可缺或 `null`，有值時以 `parse_iso_utc` 驗證（格式錯照既有行為回 `bad_time`）。
- 其他多餘的鍵忽略（與現有快照的 forward-compat 規則一致）。
- 不檢查 `completed_at >= started_at`；這是計算層的「無法算出時間」情形，不是快照形狀錯誤。不檢查 `status` 是否為已知值；GitHub 新增狀態時不要拒絕整個快照。

快照 `schema_version` **維持 1**：

- 新工具讀舊快照：`jobs` 缺→指標 null（§3.3），其他欄位照舊。
- 舊工具讀新快照：`jobs` 是未知鍵，被忽略；既有指標逐位元不變。
- 因此不需要升版。快照是原始資料，不是指標語義；升版只會讓舊 `fetch`／`score` 拒絕讀新檔，換不到任何東西。

### 2.4 為什麼不是彙總欄（D-1）

被捨棄的方案：在 fetch 期算好 `ci_runner_seconds`／`ci_billable_minutes` 放進每個 run 或 PR，快照只存結果。理由：

1. `collect` 用 snapshot 離線重算（`collect.py:336`、`:491`）；定義日後要改（例如排除某種 job、改計費口徑）就必須重抓，不能只重算。
2. 同一批 job 要同時算「整數秒」與「每 job 進位分鐘」；只存一個彙總無法同時保留兩種口徑。
3. 無法區分「job 未完成」與「job 時間缺漏」，也無法稽核。
4. 快照大小增加有限：一個 job 物件約 100 bytes（四個鍵＋時間字串），一個 5 PR、每 PR 4 個 run、每 run 10 個 job 的單約多 20 KB；遠低於 `collect` 的 32 MiB artifact 上限。真正大的矩陣（>100 jobs）會多分頁，但那是少數。

## 3. 指標定義（D-3～D-6）

### 3.1 範圍

以**該票**的 PR 集合（`ticket_prs_raw`，即報告 `prs[]` 的來源）為準：

- 只取 `event` 為 `"pull_request"` 的 run；`event` 缺（舊快照或手寫資料）視為 PR run，**明確為其他 event 才排除**。
- **所有 attempt**（1..run_attempt）都算，包含被 GitHub 取消或失敗的 attempt；它們都消耗 runner 時間。
- **所有 workflow** 都算，不套 config 的 `ci_workflows`；那是 `ci_first_green` 的設定，不是成本口徑。
- 所有 job 都算，包含失敗、取消、neutral；`conclusion == "skipped"` 的 job 時間為 0，不計入 `ci_jobs_incomplete`（GitHub 不對跳過的 job 計費）。
- 同一張票裡，同一個 `(run_id, run_attempt)` 只算一次：若同一個 run 因 branch／commit 對應而出現在兩個 PR 的 `ci_runs`，以有 `jobs` 的那筆為準（兩筆都有時取排序後第一筆；正常快照兩筆相同）。**不跨票去重**；快照是每票獨立的。
- open／closed／merged PR 都算；成本已經發生，不因 PR 沒合併而不算。
- 只算**快照內**的 PR：若某張票的 PR 在 `--search-repo` 範圍外，它不在快照，成本不會被算；這與 `collect` 既有的「cross-repo PRs are not counted」限制一致，文件要寫明。

### 3.2 公式

對每個可算的 job：

```
duration_seconds = int(completed_at - started_at)   # 兩者都是 UTC，秒級
billable_minutes = ceil(duration_seconds / 60)      # (duration_seconds + 59) // 60
```

可算的條件：`conclusion != "skipped"`、`status == "completed"`、`started_at` 與 `completed_at` 都不是 `null`、且 `completed_at >= started_at`。時間字串的格式由 `validate_snapshot` 先擋（格式錯是 `bad_time`，不是 incomplete）；計算層只處理已驗證的格式。`duration_seconds` 必為非負整數；時間字串是秒級，不會有浮點。

票級：

```
ci_runner_seconds   = Σ duration_seconds
ci_billable_minutes = Σ billable_minutes
ci_jobs_incomplete  = Σ 1（不可算的 job，排除 skipped）
```

`ci_billable_minutes` 是「每個 job 先進位到分鐘再加總」，**不是**把總秒數進位；例：兩個 30 秒的 job → 2 分鐘（不是 1 分鐘）。它也不乘 runner 倍率、不算 queue 時間、不含 storage／artifact 費用；名稱沿用 MCC 的欄名，文件要寫清楚這個口徑。

### 3.3 缺值、未完成與舊快照

三種情形要分開：

| 情形 | `ci_runner_seconds` | `ci_billable_minutes` | `ci_jobs_incomplete` | 說明 |
|---|---|---|---|---|
| 新快照，所有 job 都有可算時間 | 整數 | 整數 | 0 | 完整。 |
| 新快照，部分 job 未完成／缺時間／時間反轉 | 可算部分之和 | 可算部分之和 | >0 | **不整欄 null**；這是下界，計數告訴讀者少幾個。 |
| 舊快照（至少一個納入的 run 沒有 `jobs` 鍵） | `null` | `null` | `null` | 沒有 job 資料，不編造；`missing` 三筆 `ci_jobs_missing`。 |
| 完全沒有 PR run（含沒有 PR） | 0 | 0 | 0 | 沒有成本，不是未知。 |

「混合」快照（同一票有些 run 有 `jobs`、有些沒有）視同舊快照：三欄 `null`，不把已知的那幾筆加起來假裝是全部。新 `fetch` 不會產生這種快照；這是手改或跨版本拼接的保護。

未完成的 job **不進** `ci_runner_seconds`／`ci_billable_minutes`，但進 `ci_jobs_incomplete`；`ci_jobs_incomplete` 的 0 只代表「這批納入的 job 都算得出來」，不代表 ticket 已結束或 CI 已綠。舊快照的 `ci_jobs_incomplete` 是 `null`（未知），不是 0。

邊界：若某個未完成 run 的 `jobs` 是 `[]`（API 還沒建立 job），沒有 job 可計數，`ci_jobs_incomplete` 仍是 0；這是 prov 快照的下界，final 會補。若 PM 要把「沒有 job 的未完成 run」算 1，需改欄位語義（不建議；MCC 的欄名是 jobs）。

`missing` 的原因代碼新增 **`ci_jobs_missing`**，只用在三欄 null 時；`missing` 的欄位路徑分別是 `metrics.ci_runner_seconds`、`metrics.ci_billable_minutes`、`metrics.ci_jobs_incomplete`。未完成 job（有數字）**不進** `missing`；它不是缺值，是下界加計數。

### 3.4 與 `ci_first_green` 的關係

- `ci_first_green` **完全不改**：仍只取 `run_attempt == 1`、仍套 `ci_workflows`、仍只比較第一個 head 上的 run（`score.py:232-270`）。
- 新指標是另一個問題：該票所有 PR run 的成本。兩者可以同時存在：一個 attempt 2 的 workflow 可能讓成本增加，但不會改變 `ci_first_green`。
- PR 的 `ci_runs` 計數（`score.py` 的 `ci_runs` 欄）也不改；`prs_without_ci`、`clean`、`flags` 都不受新指標影響。新指標是資訊欄，不進 `clean` 的七個條件。
- config 的 `ci_workflows_unmatched` 警告仍掃整個快照的 run；jobs 不影響它。

### 3.5 合成向量（實作時直接拿去寫測試）

| 向量 | 資料 | 預期 |
|---|---|---|
| A 基本 | 2 PR、3 個可算 job：120s＋61s＋30s | `ci_runner_seconds=211`；`ci_billable_minutes=2+2+1=5`；`ci_jobs_incomplete=0` |
| B 每 job 進位 | 兩個 30s job | `ci_runner_seconds=60`；`ci_billable_minutes=2`（不是 1） |
| C 未完成 | 一個 60s job＋queued＋completed 但 `started_at:null`＋completed 但 `completed_at:null`＋`completed_at < started_at` | 秒 60、分鐘 1、`ci_jobs_incomplete=4` |
| D skipped | skipped、兩個時間都 null；另有一個 10s job | 秒 10、分鐘 1、`ci_jobs_incomplete=0` |
| E 無 CI | PR 的 `ci_runs: []` | 三欄 0、無 `missing` |
| F 舊快照 | 有 run、沒有 `jobs` 鍵 | 三欄 `null`；三筆 `ci_jobs_missing` |
| G 混合 | 一個 run 有 `jobs`、一個沒有 | 三欄 `null`（不部分加總） |
| H 去重 | 同一 `(run_id, attempt)` 在兩個 PR，100s | `ci_runner_seconds=100`（不是 200） |
| I event | `event:"push"` 的 run 100s；`event:"pull_request"` 的 run 10s | 秒 10；push 不計 |
| J workflow | `ci_workflows:["ci"]`；`docs` workflow 的 attempt 2 20s＋`ci` 的 attempt 1 10s | 秒 30；`ci_first_green` 只看 `ci` attempt 1，維持原值 |

## 4. 報告、週表與 compare（D-6～D-9）

### 4.1 報告（`taskquality-report`）

`metrics` 正好多三個鍵：

```json
{
  "ci_runner_seconds": 211,
  "ci_billable_minutes": 5,
  "ci_jobs_incomplete": 0
}
```

- 新增的是鍵，不是新物件；頂層鍵、`prs[]` 的鍵、`usage`、`counters`、`warnings` 都不變。`clean` 不變。
- 三鍵都是非負整數或 `null`；`ci_jobs_incomplete` 0 代表這批 job 都算得出來，`null` 代表沒有 job 資料（舊快照）。
- `schema_version` **維持 2**；`tool_version` 在 PR-1／PR-2 **不動**（由 release PR 處理，§9.1）。
- 人類可讀的 `taskquality score` 摘要**不加新行**（避免改既有文字輸出）；要看新指標用 `--json` 或週表。若要加，另開小單。
- 唯一副作用：舊快照的 `missing` 多三筆，所以摘要的 `missing fields` 數量會 +3；這是正確的「多了三個不知道的值」，不是回歸。

### 4.2 週表 `rows[]`／`summary`

`rows[]` 每列多三鍵，抄自報告 metrics：

- `ci_runner_seconds`：整數或 `null`。
- `ci_billable_minutes`：整數或 `null`。
- `ci_jobs_incomplete`：整數或 `null`。

報告缺這三鍵（舊報告）→ 列上三鍵都是 `null`，**不補 0**。`_row` 用既有的 `_number_or_none` 正規化（bool 不是 int），避免手寫報告的浮點數或字串污染 summary。

`summary` 多三組：

- `ci_runner_seconds`：非 `null` 列之和；`ci_runner_seconds_null_rows`：`null` 列數。
- `ci_billable_minutes`：同上；`ci_billable_minutes_null_rows`。
- `ci_jobs_incomplete`：同上；`ci_jobs_incomplete_null_rows`。

沿用既有計數欄規則（`table.py:131-140`）：全部 `null` 時和是 0、`_null_rows` 是列數。因此**不能**只看 summary 的 0 就說「這一週 CI 成本為 0」；要一起看 `_null_rows`（文件與 Markdown 的註記會講，§4.3）。

summary 是各票欄位之和，**不跨票去重**：同一個 run 若被兩張票的 PR 參照，會在兩列各算一次。這是「每張單的成本」口徑，不是公司總帳；`docs/weekly-table.md` 要寫明。

週表頂層鍵不變；`schema_version` **維持 2**；`mcq-report table` 的報告閘門仍只接受 `taskquality-report` schema 2（`table.py:18` 的 `REPORT_SCHEMA_VERSION=2` 與 `cli.py:180-181` 的檢查不變）。舊 v2 報告沒有新鍵，照收，列為 `null`；新 v2 報告有三鍵，照收。這正是「加欄、舊欄語義不變、不升版」。

### 4.3 Markdown（`render_md`）

在現有 11 欄**最後**追加兩欄，既有 11 欄的順序與值不動：

```
單｜模型｜角色｜成本｜審查輪數｜一次過｜CI 首綠｜未審先合｜無 CI 合併｜首審過期（Q-8）｜7 天內修正（Q-9）｜CI 秒｜CI 計費分
```

- 列值：`ci_runner_seconds`、`ci_billable_minutes`；`null` → `—`。
- 秒數欄若 `ci_jobs_incomplete` 是非 `null` 且 >0，顯示 `N（未完成 M）`（全形括號、無空白）。這是下界的提示，不另開欄。
- 合計列：兩欄用 summary 的加總；若 `ci_jobs_incomplete` 加總 >0，秒數欄同樣加 `（未完成 M）`。
- 若 `ci_runner_seconds_null_rows > 0`，在表格最後加一行（`render_md` 的一部分，collect 的「不完整」行在其後）：
  `> CI 成本：N 列沒有 job 時間資料（舊快照），總計只含其餘列。`
  這樣 summary 的 0 不會被誤讀成「全部量到 0」。這一行是 additive，不影響舊欄。
- 其餘規則不變：`|` 跳脫、null 顯示 `—`、樣本不足註記。

### 4.4 compare

`mcq-report compare` 的輸入仍是 `mcq-weekly-table` 1 或 2，**前後必須同版**；輸出 `schema_version` 仍為 1。新指標是 additive 的計數欄：

- `COUNT_KEYS` 在 `fix_prs_within_7d` 之後追加 `ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`，順序與週表 summary 一致（`compare.py:26-38`）。
- 這三鍵列為**選填**：`_check_table` 對舊表用 `summary.get(key)`（缺→`None`），不套「十個既有計數欄必須存在」的規則（`docs/weekly-compare.md:48` 要改寫）。舊 v1／v2 表沒有這三鍵，仍可被 compare 讀；before／after／delta 都是 `null`。
- 新表有值時，delta = after − before；一邊 null → delta null（既有規則）。compare **納入**新欄，因為 compare 的職責是鏡射 summary 的每個數值欄；不納入會讓新欄只能看週表、不能看前後差。
- 混版（1 對 2）照舊 exit 2 `bad_schema_version`；新舊都是 v2 但一邊缺新鍵，**不是混版**，可以比，只是新欄 delta 為 null。這是「同版＋可選新鍵」的必然結果。
- compare 的 Markdown 會多三列（`—` 或數字），由既有的 `_md_row` 自動產生；`docs/examples/weekly-compare` 的輸入是 v1、沒有新鍵，重產後這三列會是 null，正好示範舊表相容。

### 4.5 版本盤點與理由（D-6）

**原則（沿用 #93 §7.4）**：只有「既有指標的語義變了（同一份資料前後算出不同值）」才升該報告的 `schema_version`；形狀沒變的輸入不因此升。本單是**加鍵**，既有鍵的值對同一份輸入不變，所以全部不升。

| artifact／常數 | 現況 | 本單 | 理由 |
|---|---|---|---|
| `taskquality-snapshot` | 1 | **1** | 原始資料加選填 `jobs`；舊工具忽略未知鍵，新工具把缺鍵視為未知。升版只會讓舊工具拒絕新快照。 |
| `taskquality-report`（`taskquality.SCHEMA_VERSION`） | 2 | **2** | `metrics` 加三鍵；既有指標值的計算路徑不改（`ci_first_green`、`clean`、`fix_rounds` 等原樣）。舊報告缺新鍵→週表 null；沒有「同一份輸入算出不同舊值」的情形。升 3 會讓 `mcq-report table` 的 `REPORT_SCHEMA_VERSION=2` 閘門拒絕所有舊報告，也會讓 MCC 的 {1,2} 驗證多一個版本要處理。 |
| `mcq-weekly-table` | 2 | **2** | rows／summary 加三鍵；舊欄語義與順序不變；MCC 解析器對多出的鍵忽略、缺鍵不要求（PM 回覆）。升版會讓 MCC 的 {1,2} 驗證拒收整張表。 |
| `mcq-weekly-compare`（輸出） | 1 | **1** | 輸出 `metrics` 多三列，屬 additive；compare 的數字是差值，不是絕對指標；版號表示「輸出格式」，不是欄位數。依 repo 慣例，輸出鍵只增不改不升版。 |
| `taskquality-config` | 1／2 | **1／2** | 沒有新鍵；`ci_workflows` 的語義不變。 |
| `taskquality-input` | 1 | **1** | 沒有新鍵。 |
| `mcq-report-index`／`mcq-weekly-run`／`manifest`／`repos`／`population` | 1 | **1** | 不帶新指標；index 的 `files[].schema_version` 原樣記錄各檔版號。 |
| `tool_version` | 0.8.0 | **PR-1／PR-2 不動** | 依 #93 慣例，release PR 才升；建議 0.9.0（PM 決定）。 |

**相容矩陣**：

| 方向 | 行為 |
|---|---|
| 新 `score` 讀舊快照 | 三欄 `null`＋`ci_jobs_missing`；舊指標不變。 |
| 舊 `score` 讀新快照 | 忽略 `jobs`；舊指標不變；看不到新指標（正常）。 |
| 新 `table` 讀舊 v2 報告 | 三欄 `null`；其他列不變。 |
| 舊 `table` 讀新 v2 報告 | 忽略新 metrics；不產生新欄；不會壞。 |
| 新 `collect` 讀舊 artifact | 重算得到三欄 `null`；週表照出。 |
| 舊 `collect` 讀新 artifact | 舊 `validate_snapshot` 忽略 `jobs`；重算舊指標；正常。 |
| 新 `compare` 讀舊 v1／v2 表 | 新三欄 before／after／delta `null`；不 `bad_table`。 |
| 舊 `compare` 讀新 v2 表 | 忽略 summary 的新鍵；正常。 |

### 4.6 舊欄不變的證明方式

issue 要求「舊欄值逐位元不變（既有範例與向量不退）」。做法：

1. **程式路徑**：新指標只在 `score.py` 的 metrics 字典尾端加三個鍵；`ci_first_green`、`clean`、`prs_without_ci`、`fix_rounds` 等既有計算不呼叫新 helper，也不改輸入。週表只在 `COUNT_FIELDS`／`METRIC_FIELDS`／Markdown 尾端加；compare 只在 `COUNT_KEYS` 尾端加。
2. **報告**：`tests/data/n10a_baseline_*` 只加三個新鍵與三筆新 `missing`，既有鍵的值一個都不改（PR diff 可逐行審）；`tests/test_taskquality.py` 的既有舊指標斷言保留。C-16 再用同一份快照「有 jobs」與「把 jobs 刪掉」各算一次，斷言舊 metrics 值逐一相同；這比對舊 golden 的 strip 更直接，也不會把更新後的 golden 當成舊預期。
3. **週表**：`tests/test_n10b_weekly_table.py` 既有的舊欄值斷言不動；新增測試把新列鍵／summary 鍵剝掉，比對測試內硬編的舊 row／summary 預期 dict。Markdown 則斷言既有 11 欄的 cell 字串與舊版逐一相同（新欄在尾端）。
4. **範例**：`docs/examples/weekly-table/*` 重產並釘位元組；在 PR-2 把 base commit 的 `table.json`／`table.md` 原樣拷貝成 `tests/data/i101_pre_table.json`／`.md`（不手改），新增測試剝掉新 JSON 鍵／Markdown 尾端兩欄與註記行後，與這兩份舊拷貝 bytes 相同。`docs/examples/weekly-compare/*` 只重產輸出，輸入的 v1 表不動。
5. **向量**：`tests/vectors/*`（審查行）完全不動；本單不碰文法。

## 5. API 呼叫量、節流與增量（D-10～D-12）

### 5.1 端點與呼叫數

- 新端點：`GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{k}/jobs?per_page=100`，每個 `(run_id, k)` 一次（分頁時多頁）。
- 既有 attempt metadata：`GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{k}`，仍只在 `k < run_attempt` 時呼叫（`fetch.py:644-660`）；jobs 呼叫**不取代**它。
- 沒有其他既有端點提供 job 的 `started_at`／`completed_at`：run 物件只有 run 層時間（含 queue 與 workflow 整體），不是 job 加總；`timing`／`billable` 欄位也不在目前的 run 回應裡。所以「從別處拿」不成立；要 job 時間只能打 jobs 端點。

### 5.2 每票呼叫量估算

以下「既有」不含分頁的額外頁；分頁每多一頁 +1。`jobs` 每 attempt 至少 1 次，>100 jobs 每多 100 個 +1。

| 型態 | PR 數 | 每 PR run 數 | 每 run attempt | 既有（ticket 2＋每 PR 5＋attempt metadata） | jobs | 合計 | 增幅 |
|---|---|---|---|---|---|---|---|
| A 小 | 1 | 1 | 1 | 7 | 1 | 8 | +14% |
| B 典型 | 2 | 2 | 1 | 12 | 4 | 16 | +33% |
| C 有重跑 | 2 | 2 | 1.25（一個 2） | 13 | 5 | 18 | +38% |
| D 較大 | 3 | 3 | 1.33（各一個重跑） | 20 | 12 | 32 | +60% |
| E 極端 | 3 | 5 | 3 | 47 | 45 | 92 | +96% |

- 既有＝ticket 的 timeline＋labels（2）＋每 PR 的 detail／comments／reviews／commits／runs（5）＋每個重跑的 attempt metadata（1）。典型情況每種分頁各 1 頁。
- 排程上限 20 票／repo／次（workflow 的 `max-tickets` 預設；`docs/periodic.md:279`）。典型 B～D：20×16～32＝**每次 320～640 次呼叫**。若 prov→final 期間重抓最多約 3 次（`settle-days` 預設 2，`periodic.md:120`、`:171-174`），一天最多約 1,000～1,900 次，分散在多次排程；仍低於 5,000/hr。
- 手動 `workflow_dispatch` 的 `tickets` 上限 256（`periodic.md:279`）。以 D 的 32 次/票估，256×32≈**8,200 次**，單一批就可能超過 5,000/hr；這是既有上限的放大，不是本設計新增的上限。建議文件寫「手動批次請 ≤50 票或分批」，程式不改。E 型極端更貴；不要用 256×E 當常態。

### 5.3 對額度的影響（5,000/hr 與 GITHUB_TOKEN 的差別）

- 本單假設工單說的「全公司共用 5,000/hr」是 `mcqweekly collect` 用的使用者／組織 token 額度。**collect 對 jobs 是 0 次呼叫**：它只下載既有 artifact、用快照重算；新指標不增加 collect 的 GitHub 呼叫。所以週報路徑對 5,000/hr 的影響是 0。
- `taskquality fetch` 在 workflow 裡用的是 `GH_TOKEN: ${{ github.token }}`（`.github/workflows/task-quality-report.yml:80`、`:141`、`:183` 的 select 與 ticket steps），這是 **per-repo 的 installation token**；GitHub 文件說 `GITHUB_TOKEN` 的 REST 額度是每 repo 每小時 1,000 次（企業資源另計）。本 repo 沒有實測這個數字；若正確，排程 20 票的 320～640 次會用掉 32%～64% 的每小時預算，重抓日可能接近上限，但仍在內。若實際是 5,000/hr，餘裕更大。
- 若「全公司共用」指的是所有 repo 的 fetch 都用同一把 5,000/hr token（工單的假設），以每次 640 次估，7 個 repo 同時排程約 4,480 次，第 8 個就會超過；對策是錯開排程或降低 `max-tickets`，不是在本單加跨進程節流。
- 結論：正常排程安全；手動大批次與多 repo 同時段是風險（R-2）。需要量測實際 `gh api rate_limit` 後再調 caps。

### 5.4 節流

- `taskquality fetch` 沒有獨立的 pacer：它在單一 process 內循序呼叫，`execute_with_retry` 對 403／429／GraphQL RATE_LIMITED 重試 3 次，單次睡眠上限 60 秒（`fetch.py:194-232`）。新 jobs 呼叫沿用同一條路徑，沒有新增並行。
- workflow 的 ticket matrix `max-parallel: 1`（`.github/workflows/task-quality-report.yml:118`），所以同一 repo 一次只跑一張票；新呼叫不會讓多張票同時打 API。
- `mcqweekly collect` 的 `Pacer`（`src/mcqweekly/pacing.py:91-146`）不變；它只 pacing artifact list／下載／rate_limit，與 jobs 無關。
- 不在 `fetch` 內加 sleep 或第二套 pacer：那會讓單張票變慢，且與 workflow 的序列化重複；真有需要，先用 `max-tickets` 與排程錯開。

### 5.5 增量與快照重用（D-10）

「已算過的 run 用快照不重打」分成兩層：

1. **算分層（已達成）**：`taskquality score`、`mcqweekly collect`、`mcq-report table`、`mcq-report compare` 都只讀快照／報告；同一批 job 只抓一次，之後重算 0 次 API。這是週報的主要路徑，也是「已算過」的意思。
2. **抓取層（本單的極限）**：一次 `fetch` 內，每個 `(run_id, attempt)` 的 jobs 呼叫恰好一次（去重）。**跨次 `fetch` 沒有快照快取**：`taskquality fetch` 的 CLI 沒有「讀舊快照」參數，workflow 也沒有把上一個 prov artifact 傳給它；因此 prov→final 的重抓會把包含 jobs 的所有端點再打一次。依 `select` 的 final 規則與 `settle-days`，同一張票常見是 2～3 次（`periodic.md:120`、`:171-174`）；狀態一直 `in_progress` 或 `ci_incomplete` 會更久。這不是新引入的重複（既有端點本來就重抓），只是 jobs 讓每次變貴。

要把跨次抓取也做成增量，需要 workflow 先下載前一版 artifact、把 snapshot 路徑傳給 `fetch`，`fetch` 再比對 `(run_id, attempt)` 的 `status`／`conclusion` 是否已完成並重用 `jobs`。這是另一個工作流＋CLI 的介面變更，**不在本單**；若 API 量成為問題，建議另開一張單，設計介面 `--reuse-snapshot PATH`（舊快照只重用已完成 attempt 的 jobs；未完成或不存在者照抓；ticket 不符→忽略或錯誤，由該單定）。本單的估算已把 2～3 次重抓算進去。

### 5.6 失敗語義

jobs 是分頁端點：任何一頁非 0、JSON 壞、頁形狀不是 `{"jobs":[...]}`、job id 重複 → `incomplete_pagination`，整張快照不寫（原子寫入，`fetch.py:705-723`）。單一 job 缺 `id`／`status` 或型別錯 → `gh_failed`。不採「跳過壞的 job、存部分資料」：成本是加總，少一個 job 就是少算，且快照沒有 warning 欄位可以表達「這張快照不完整」。寧可整張票這次失敗、下次重抓，也不要產出低估的成本。

## 6. 模組、介面、依賴與 SOLID

### 6.1 模組切割

| 模組 | 職責 | 不做什麼 |
|---|---|---|
| `taskquality.fetch` | 打 GitHub API、抓 job 四欄、排序／去重、寫快照 | 不算秒數、不決定 incomplete、不套 `ci_workflows`。 |
| `taskquality.formats` | 快照形狀驗證（`jobs` 選填） | 不做時間加總、不判斷 job 是否可算。 |
| `taskquality.score` | 從快照算三個新指標、組 `missing`、輸出報告 | 不打 API、不讀 artifact、不格式化週表。 |
| `mcqreport.table` | 把報告 metrics 抄進週表、summary、Markdown | 不重算 CI 指標、不讀快照。 |
| `mcqreport.compare` | 比對兩張週表的 summary | 不重算、不驗證 rows 的新鍵（可選）。 |
| `mcqweekly.collect` | 離線重算（既有） | 不新增 jobs 呼叫；不因新欄改流程。 |

### 6.2 介面（模組內，非 CLI）

- `fetch.py` 內部：`fetch_run_jobs(pr_repo, run_id, attempt, runner, sleeper, time_func) -> list[dict]`
  - 回傳每個 job 的四鍵 dict，已按 id 排序、已去重；失敗丟 `ToolError`。
  - 不把 `id` 放進回傳值。
- `fetch.py` 內部：分頁解析器加 `list_key` 參數（預設 `None` 維持舊行為）；jobs 傳 `"jobs"`。
- `formats.validate_snapshot`：既有簽名不變；`jobs` 的驗證在原本的 `ci_run` 迴圈內。
- `score.py` 內部：`ci_cost_metrics(prs) -> tuple[int | None, int | None, int | None, bool]`（或等價的 dict；第四項是「是否未知」）
  - 輸入是 ticket 的 PR 清單；回傳三欄與「是否未知」；不修改輸入。
  - `score_ticket` 在 metrics 組好後呼叫一次，將結果放進三鍵；若未知，填 `metric_missing` 三筆。
- `table.py`：`COUNT_FIELDS`、`METRIC_FIELDS` 尾端加三鍵；`_row` 以 `_number_or_none` 正規化；`render_md` 尾端加兩欄與註記行。
- `compare.py`：`COUNT_KEYS` 尾端加三鍵；新增 `OPTIONAL_COUNT_KEYS`（三鍵）給 `_check_table`，缺→`None`，不改既有十欄的必需性。

### 6.3 依賴方向

```
fetch ─→ formats
score ─→ formats, conventions
mcqreport.table ─→ mcqreport.common（不 import taskquality）
mcqreport.compare ─→ mcqreport.common（不 import taskquality）
mcqweekly.collect ─→ taskquality.formats, taskquality.score（既有）
```

沒有新邊、沒有環。`table.py` 仍不 import taskquality；新指標的定義在 `score.py`，`table.py` 只搬數值。`compare.py` 只比 summary，不 import score。`collect` 的重算路徑不變。

### 6.4 SOLID 與該層級檢查

| 原則 | 結果 | 說明 |
|---|---|---|
| SRP | 符合 | fetch 只取資料、score 只算、table 只格式化；新 helper 只做 CI 成本。 |
| OCP | 符合 | 加鍵、不改既有鍵；舊讀者忽略未知鍵，新讀者把缺鍵視為 null。沒有改 enum 或既有分支。 |
| LSP | 不適用／符合 | 沒有子型別替換；資料契約的「舊快照」是較弱的輸入，新 score 以 null 表達未知，不假裝完整。 |
| ISP | 符合 | job 只存四欄，不快照整個 GitHub job 物件；table 的 rows 只多三個數值。 |
| DIP | 符合 | fetch 的 runner／sleeper／time 已注入；score／table／compare 是純函式；新邏輯沒有直接呼叫 subprocess 或時鐘。 |
| DRY | 符合 | 秒數與計費只在 `score.py` 一處定義；table／compare 不重算。 |
| KISS | 符合 | 不加 schema 版號、不加快取層、不加新 CLI；用既有 metrics→rows→summary 管線。 |

## 7. 被捨棄的方案

1. **fetch 期算好彙總欄**：`collect` 無法離線重算；無法同時保留秒與計費分鐘；無法稽核未完成 job。否決（§2.4）。
2. **只存 run 層時間**（`run_started_at`／`updated_at`）：含 queue／workflow 整體，不是 job 加總；也不能給每 job 進位。否決。
3. **不進快照，table 直接從 GitHub 抓**：table 是純函式、不連網；且會重複抓、破壞 `collect` 的離線模型。否決。
4. **新頂層 `ci_jobs[]`**：要另外關聯 run／PR，還要處理 event；放在 `ci_runs[]` 內最自然。否決。
5. **升 snapshot／report／table 版號**：additive 加鍵、舊值不變；升版會讓舊工具／MCC 的 {1,2} 驗證拒收，換不到東西。否決（§4.5）。
6. **所有 job 只要有一個未完成就整欄 null**：MCC 明確要求可算的照算＋`ci_jobs_incomplete`；整欄 null 會讓大部分進行中的票失去成本資訊。否決（D-3）。
7. **只算 `ci_workflows` 設定的 workflow**：成本是該票所有 PR run；`ci_workflows` 是 `ci_first_green` 的口徑。否決（D-4）。
8. **在 fetch 內加第二套 pacing／sleep**：workflow 已 `max-parallel: 1`，單 process 循序；再加 sleep 只會拖慢，且與 collect 的 pacer 重複。否決。
9. **跨次 fetch 快取（本單做）**：需要 workflow 下載舊 artifact 並改 CLI；介面與測試量另計，12-04 前不做。列後續（P-1）。
10. **Markdown 只放一欄**：MCC 要兩個欄位；只放一個會讓另一個只能看 JSON。放兩欄在尾端，成本是表變寬。否決。
11. **compare 不納入新欄**：compare 的職責是鏡射 summary；不納入會讓新欄無法看前後差。納入，但設為可選。否決不納入。
12. **`ci_jobs_total`**：工單沒要求；`ci_jobs_incomplete` 已足以表達下界。先不加，避免欄位膨脹。

## 8. 風險與未決

| 編號 | 風險／未決 | 影響 | 處理／決定者 |
|---|---|---|---|
| R-1 | 快照變大 | artifact 上限 32 MiB；估計每 job 約 100 bytes，典型 +幾 KB～20 KB | 可接受；若遇到超大矩陣，先看 artifact 大小再談壓縮。 |
| R-2 | API 量增加 | 典型 +33%～60%；手動 256 票可能 >5,000/hr；多 repo 同時段可能擠壓 | 正常排程安全；文件寫批次建議；量測 `rate_limit` 後再調 caps。PM 決定是否要後續節流單。 |
| R-3 | 舊 artifact 的 CI 欄 null | 歷史週表的 CI 總計只含新 artifact；summary 0 可能被誤讀 | `_null_rows`＋Markdown 註記；文件寫明。 |
| R-4 | prov artifact 少算之後的 attempt | 週報若只看到 prov，成本是下界 | final artifact 取代 prov；`ci_jobs_incomplete` 只反映 job 未完成，不反映「之後又重跑」。文件寫明 prov 是快照時點。 |
| R-5 | jobs 端點失敗／run 被刪 | 整張票 fetch 失敗，該票當次沒有新 artifact | fail closed（§5.6）；下次排程重試。可接受，因為錯的成本比缺的成本更糟。 |
| R-6 | GITHUB_TOKEN 的 1,000/hr vs 工單的 5,000/hr | 估法不同，可能高估或低估 | 文件列兩種假設；上線後用 `gh api rate_limit` 量測（未驗）。 |
| R-7 | skipped job 的 time 欄位實際形狀 | 若 skipped 也有時間，我們仍以 conclusion 判 0；不影響秒數，但 `ci_jobs_incomplete` 不會多算 | 以 conclusion 為準；合成測試釘住。真機未驗（§11）。 |
| R-8 | 同一 run 出現在兩 PR | 不去重會雙倍成本 | 以 `(run_id, attempt)` 去重（D-5）；測試 C-13。 |
| R-9 | Markdown 變寬 | 13 欄，閱讀負擔 | 兩欄放最後；文件說明；若 PM 要縮，可只留一欄（P-3）。 |
| P-1 | 跨次 fetch 快照重用 | 目前 prov→final 重抓全部端點；不是新問題但變貴 | 本單不做；建議後續單（§5.5）。PM 決定是否開。 |
| P-2 | release 版號 | PR-1／PR-2 不升 `tool_version`；release PR 要選 0.9.0 或 0.8.1 | 建議 0.9.0（新增欄位）；PM 決定。 |
| P-3 | Markdown 兩欄 vs 一欄 | 兩欄清楚但寬；一欄較窄但少一個口徑 | 目前兩欄；PM 可改，改成一個不影響 JSON。 |
| P-4 | 人類 `taskquality score` 摘要是否加新行 | 不加；用 `--json`／週表 | 預設不加；PM 要加再開小單。 |

## 9. PR 切分、檔案清單與完成判準（D-9）

### 9.1 切分與理由

**兩個 PR**（建議；若 PM 要單一 PR，見下面的 fallback）：

- **PR-1：快照＋指標＋核心文件＋測試**
  - `fetch` 抓 jobs、`formats` 驗證、`score` 算三指標與 `missing`。
  - `docs/taskquality.md` 快照／指標／API 段；`docs/periodic.md` 的 API 呼叫量一句。
  - 測試：fetch、score、golden、baseline。
  - 合併後 main：報告多三鍵；週表還不顯示（舊 table 忽略未知 metrics）；所有既有功能不變。**不會更糟。**
- **PR-2：週表／compare＋文件＋範例＋測試**
  - `table` rows／summary／Markdown、`compare` 計數欄（可選）。
  - `docs/weekly-table.md`、`docs/weekly-compare.md`、`docs/examples/weekly-table/*`、`docs/examples/weekly-compare/*`、`tests/data/n10b_weekly_table.*`。
  - 合併後 main：週表出現新欄；舊報告的列為 null；compare 多三列（舊表 null）。**不會更糟。**
- **Release PR（PM 決定）**：三個套件版號與 `README` release note；重產所有嵌 `tool_version` 的範例與測試。建議 **0.9.0**（新增功能；不是 breaking）。依 #93 慣例，不把 release 混進 PR-1／PR-2。

**為什麼不是單一 PR**：PR-1 的快照形狀與指標定義是 reviewer 的主要風險，PR-2 是展示層與 pinned bytes；分開可以獨立 review、獨立回滾，且 PR-2 可以在 PR-1 之後很快接上。12-04 前兩個小 PR 比一個大 PR 好審。若時間不夠，fallback 是**單一 PR、兩個 commits**（快照＋指標 → 週表＋範例），但仍不升 `tool_version`；不要為了併 PR 而把 release 版號混進來。

### 9.2 檔案清單

**PR-1**

- `src/taskquality/fetch.py`（jobs 抓取、分頁解析、排序／去重）
- `src/taskquality/formats.py`（`jobs` 選填驗證）
- `src/taskquality/score.py`（三指標、`ci_jobs_missing`）
- `docs/taskquality.md`（快照 `jobs` 欄位、指標定義、API jobs 端點、`ci_jobs_missing`、與 `ci_first_green` 的差別）
- `docs/periodic.md`（API 呼叫量／批次建議一句；不新增流程）
- `tests/test_fetch.py`
- `tests/test_taskquality.py`
- `tests/data/n10a_baseline_absent_json.txt`、`n10a_baseline_null_json.txt`、`n10a_baseline_absent_summary.txt`、`n10a_baseline_null_summary.txt`（分數 golden；新鍵與 missing 數）

**PR-2**

- `src/mcqreport/table.py`（`COUNT_FIELDS`／`METRIC_FIELDS`／`_row`／`render_md`）
- `src/mcqreport/compare.py`（`COUNT_KEYS`／`OPTIONAL_COUNT_KEYS`／`_check_table`）
- `docs/weekly-table.md`（§1.2、§1.3、§1.5、§1a）
- `docs/weekly-compare.md`（計數欄清單、十欄必需→十欄必需＋三欄可選）
- `docs/examples/weekly-table/table.json`、`table.md`、`table-small.json`、`table-small.md`、`README.md`
- `docs/examples/weekly-compare/compare.json`、`compare.md`、`compare-small.json`、`compare-small.md`
- `tests/weekly_table_examples.py`（合成 snapshot 加 jobs；至少一列舊快照無 jobs）
- `tests/test_table_examples.py`（若 top-level／summary 斷言需更新）
- `tests/data/n10b_weekly_table.json`、`tests/data/n10b_weekly_table.md`
- `tests/data/i101_pre_table.json`、`tests/data/i101_pre_table.md`（base commit 拷貝，給 strip 後 bytes 比對）
- `tests/test_n10b_weekly_table.py`
- `tests/test_n10d_compare.py`
- `tests/test_compare_examples.py`（通常只重產；若斷言 metric 清單需更新）
- `tests/test_weekly_collect.py`（斷言新欄從 score 到 table 的傳遞；不需要改 collect 程式）

**Release PR（不在本單的兩個 PR）**

- `src/taskquality/__init__.py`、`src/mcqreport/__init__.py`、`src/mcqweekly/__init__.py` 的 `__version__`
- `README.md` release note
- 任何嵌 `tool_version` 的範例／golden（`test_table_examples.py:45` 的 `0.8.0` 等）

**明確不在本單**：`mcqweekly/collect.py` 的重算流程、`pacing.py`、`select.py`、workflow 的 matrix／artifact 下載、`taskquality fetch` 的 CLI 參數（跨次快取留 P-1）、審查行向量。

### 9.3 完成判準

- C-1～C-22 全過；`pytest` 全綠；PR-1 與 PR-2 各自合併後綠（不把測試留到最後）。
- 合成資料涵蓋：多 job、多 attempt、未完成、skipped、舊快照、混合、無 CI、event 過濾、workflow 過濾、去重、分頁、重複 id、Markdown、compare 舊表。
- 週表 JSON 與 Markdown 都出現新欄；`docs/examples/weekly-table` 重產並釘住；舊 11 欄的 cell 不變；compare 範例重產。
- `docs/taskquality.md`、`weekly-table.md`、`weekly-compare.md`、`periodic.md` 與契約一致；`ci_jobs_missing` 有文件。
- 沒有任何真實 repo 名稱／單號／憑證進設計、文件或範例；沒有呼叫真的 GitHub API。
- 版號：snapshot 1、report 2、table 2、compare 輸出 1 不變；`tool_version` 在 PR-1／PR-2 不動；release note 草稿已寫（§9.4）。
- 非作者審查（PM）與 CI 綠；12-04 前完成。若來不及，PR-1 優先，PR-2 可延到 12-05 但需 PM 同意（issue 允許切小）。

### 9.4 release note 草稿（0.9.0；PM 定）

> **0.9.0：每票 CI runner 時間**
>
> - `taskquality-report` 的 `metrics` 新增 `ci_runner_seconds`（整數秒）、`ci_billable_minutes`（每 job 進位到分鐘再加總）、`ci_jobs_incomplete`（整數，0＝完整）；`mcq-weekly-table` 的 `rows`／`summary` 同步新增，Markdown 末尾多 `CI 秒`／`CI 計費分` 兩欄。
> - **沒有升任何 `schema_version`**：snapshot 1、report 2、table 2、compare 1。新舊工具可互讀；舊快照／舊報告沒有 job 資料時，三欄是 `null`（週表 `_null_rows` 會顯示），不是 0。
> - 成本口徑：該票所有 PR 的 `event=pull_request`、所有 attempt、所有 workflow、所有 job 的 `completed_at − started_at`；`ci_workflows` 只影響 `ci_first_green`，不影響成本。未完成／缺時間的 job 排除並計入 `ci_jobs_incomplete`；`ci_billable_minutes` 不乘 runner 倍率，也不是 GitHub 帳單金額。
> - `mcq-report compare` 多三列計數；舊週表沒有這三欄時 before／after／delta 為 `null`，不拒絕。`mcqweekly collect` 對 jobs 仍是 0 次 API（重用 artifact 快照）。
> - 下游若 pin 本 repo 的週表範例或向量，請改 pin 0.9.0 的 tag；用 `main` 會立刻看到新欄。

## 10. 測試契約（C-1～C-22；實作報告逐條對測試名）

以下「輸入→輸出」都是合成資料；測試檔為建議位置，實作可改名但要在報告對照。

- **C-1（快照寫入 job 四欄）**：一個 attempt 1 的 run，jobs 頁回兩個 job（120 秒 success、61 秒 failure）。`fetch` 寫出的 `ci_runs[0].jobs` 有兩筆，每筆**只有** `status`、`conclusion`、`started_at`、`completed_at`；沒有 `id`、`name`、`runner_*`、`labels`、`steps`；`schema_version` 仍 1。測試：`test_i101_snapshot_jobs_shape`（`tests/test_fetch.py`）。
- **C-2（每個 attempt 一次 jobs 呼叫）**：同一 PR 有 run A（attempt 1）與 run B（attempt 3）；fake runner 計數。jobs 端點被呼叫 4 次（A×1＋B×3），每個 `(run_id, k)` 一次；attempt metadata 仍只被呼叫 B 的 k=1,2 兩次。測試：`test_i101_jobs_calls_per_attempt`。
- **C-3（分頁與重複 id）**：jobs 兩頁（2 筆＋1 筆）→ 三筆都進快照；同一 job id 出現在兩頁 → `incomplete_pagination`，`--out` 不存在（或舊檔不被覆蓋）；第二頁非 0／JSON 壞／頁物件沒有 `jobs` 陣列 → `incomplete_pagination`。測試：`test_i101_jobs_pagination`、`test_i101_jobs_pagination_failure_is_atomic`。
- **C-4（位元組決定性）**：同一組 API 資料，jobs 頁與 job 順序反轉，跑兩次 `fetch` → 兩份快照 bytes 相同（jobs 按 id 排序、`render_json` 鍵排序）。測試：`test_i101_snapshot_deterministic_with_jobs`。
- **C-5（快照驗證）**：`validate_snapshot` 接受（a）沒有 `jobs` 的舊快照、（b）`jobs: []`、（c）四欄齊全／conclusion null／時間 null 的 job；拒絕 `jobs: {}`、job 不是 object、`status` 缺或非字串、`conclusion` 是數字、時間格式錯（`bad_time`）；多餘的 job 鍵不拒絕。測試：`test_i101_validate_jobs_optional`／`test_i101_validate_jobs_bad_shape`（`tests/test_taskquality.py` 或 formats 測試）。
- **C-6（基本加總）**：向量 A（120＋61＋30 秒、跨 2 PR／3 run）→ `ci_runner_seconds=211`、`ci_billable_minutes=5`、`ci_jobs_incomplete=0`；`clean` 與其他 metrics 不變。測試：`test_i101_cost_basic`。
- **C-7（每 job 進位）**：兩個 30 秒 job → 秒 60、分鐘 2（不是 1）。測試：`test_i101_billable_per_job_ceiling`。
- **C-8（未完成與缺時間）**：向量 C → 秒 60、分鐘 1、incomplete 4；四種不可算情形各加 1；不是 null。測試：`test_i101_incomplete_jobs_counted`。
- **C-9（skipped）**：向量 D → skipped 不計秒／分鐘／incomplete；10 秒 job 照算。測試：`test_i101_skipped_job_is_zero_not_incomplete`。
- **C-10（無 CI）**：PR 的 `ci_runs: []`（或 ticket 沒有 PR）→ 0／0／0，`missing` 沒有 `ci_jobs_missing`。測試：`test_i101_no_ci_is_zero`。
- **C-11（舊快照）**：有 run、沒有 `jobs` → 三欄 `null`；`missing` 有三筆 `metrics.ci_*: ci_jobs_missing`；週表列三欄 `null`。測試：`test_i101_old_snapshot_null_and_missing`。
- **C-12（混合快照）**：一票的兩個 run，一個有 `jobs`、一個沒有 → 三欄 `null`（不是部分加總）。測試：`test_i101_mixed_snapshot_is_unknown`。
- **C-13（跨 PR 去重）**：同一 `(run_id, attempt)` 出現在同票兩個 PR，jobs 100 秒 → 秒 100（不是 200）；incomplete 也只算一次。測試：`test_i101_same_run_in_two_prs_counted_once`。
- **C-14（event 過濾）**：`event:"push"` 的 100 秒 run＋`event:"pull_request"` 的 10 秒 run → 秒 10；`event` 缺的 run 視為 PR（防禦）。測試：`test_i101_non_pr_event_excluded`。
- **C-15（workflow 與 ci_first_green 分離）**：向量 J → 成本含 `docs` 的 attempt 2 20 秒，總 30；`ci_first_green` 只看 `ci` attempt 1，值與沒有 `docs` run 時相同；`ci_workflows` 不改成本。測試：`test_i101_cost_ignores_ci_workflows_filter`。
- **C-16（報告形狀與版號）**：報告頂層鍵集合、`prs[]` 鍵集合不變；`metrics` 正好多三個鍵；`schema_version==2`；同一份快照在「有 jobs」與「把 jobs 刪掉」下，舊 metrics 值逐一相同（只有新三鍵與三筆 missing 不同）。測試：`test_i101_report_shape_and_old_values`。
- **C-17（週表 rows）**：新報告 → rows 三鍵等於 metrics；舊報告缺鍵 → 三鍵 `null`；bool／字串／浮點 → `_number_or_none` 後 `null`；舊列鍵與值不變。測試：`test_i101_table_rows`（`tests/test_n10b_weekly_table.py`）。
- **C-18（summary）**：三鍵加總＋`_null_rows`；全 null 列 → 和 0、null_rows＝列數；混合 → 只加非 null；`tickets` 不變。測試：`test_i101_table_summary`。
- **C-19（週表版號與閘門）**：`mcq-weekly-table` 的 `schema_version==2`、頂層鍵不變；`mcq-report table` 仍只接受 report schema 2（3 或 1 → `bad_schema_version`，既有測試不動）；舊 v2 報告（無新鍵）可建表。測試：`test_i101_table_schema_unchanged`。
- **C-20（Markdown）**：header 11＋2 欄、順序如 §4.3；列值／`—`／`N（未完成 M）`；合計列；`_null_rows>0` 的註記行；既有 11 欄 cell 與舊版相同；`tests/test_table_examples.py` 重產後 bytes 相同。測試：`test_i101_markdown_columns`、`test_i101_markdown_note_for_old_rows`、`test_N97_example_bytes...`（既有）。
- **C-21（compare）**：新三欄在 `fix_prs_within_7d` 之後、順序固定；舊表缺鍵 → before／after／delta 全 null、不 `bad_table`；新表有值 → delta＝after−before；一邊 null → delta null；v1／v2 同版規則不變；輸出 `schema_version==1`；範例重產。測試：`test_i101_compare_optional_cost_columns`、`test_i101_compare_old_table_null_delta`（`tests/test_n10d_compare.py`）。
- **C-22（不新增計算層 API 呼叫）**：`score`、`table`、`compare` 純函式不呼叫 runner；`collect` 用含 jobs 的快照重算時，gh 呼叫清單沒有 `/jobs`（用既有的 counting runner 斷言）；`collect` 的表格有新的三欄。測試：`test_i101_collect_reuses_snapshot_without_jobs_calls`（`tests/test_weekly_collect.py`）。

## 11. 沒驗到的

- **沒有呼叫真的 GitHub API**（任務禁止）；jobs 端點的實際回應形狀（`total_count`／`jobs`、skipped job 的 `started_at`／`completed_at`、分頁的 Link 行為）是依 GitHub 文件與既有端點類推。實作前若能用合成 runner 覆蓋即可；真機驗證留給上線後。
- **沒有跑測試或改碼**；本文件是設計，C 契約尚未被實作驗證。
- **沒有實測 rate limit**：1,000/hr（GITHUB_TOKEN）與 5,000/hr（共用 token）哪個適用於 fetch，沒有在真環境量測；估算用兩種假設並列。
- **沒有讀 MCC 的解析器程式**：只依 PM 回覆「多鍵忽略、缺鍵不要求、{1,2} 驗證」；若實際解析器更嚴格，需要再對齊。
- **沒有實測 artifact 大小**：job 物件的增量是估算，不是量測。
- **沒有確認 `gh api --paginate` 對 jobs 端點是否逐頁輸出物件**：依 comments／reviews／runs 的既有行為與 GitHub REST 慣例；實作時以 fake runner 先釘住。
- **沒有確認舊 `taskquality score` 對新快照的 `jobs` 是否完全忽略**：依 `validate_snapshot` 只檢查已知鍵的現況（`formats.py:191-215`）推論；C-1／C-16 會釘住新工具的方向，舊工具方向只能靠不動 schema 保證。

## 12. 決定項與待決

### 已定（架構師；形狀與一致性）

- **D-1**：快照採 `ci_runs[].jobs[]` 逐 job 原始時間，不採 fetch 期彙總。理由見 §2.4。
- **D-2**：job 只存 `status`、`conclusion`、`started_at`、`completed_at`；不存 id／name／runner／log。理由：隱私、大小、指標不需要。
- **D-3**：舊快照／混合快照→三欄 `null`＋`ci_jobs_missing`；新快照的未完成 job→可算加總＋`ci_jobs_incomplete`，不整欄 null。理由：不編造、MCC 回覆。
- **D-4**：新指標算所有 PR event、所有 attempt、所有 workflow；`ci_workflows` 只留給 `ci_first_green`。理由：工單要「該單的 PR run 全部」。
- **D-5**：`ci_runner_seconds`＝整數秒加總；`ci_billable_minutes`＝每 job 進位到分鐘再加總；skipped 0；同票同 `(run_id, attempt)` 去重。理由：MCC 欄名／單位。
- **D-6**：snapshot 1、report 2、table 2、compare 輸出 1 全部不升；additive 加鍵、舊值不變、MCC {1,2}。理由見 §4.5。
- **D-7**：週表 rows／summary 加三鍵，Markdown 尾端加兩欄，`ci_jobs_incomplete` 以秒數欄後綴呈現，舊 11 欄不動。理由：additive、可讀。
- **D-8**：compare 納入三個新計數欄，但它們是**可選**鍵；舊表缺→null，不拒絕、不升版。理由：compare 鏡射 summary、保持舊表相容。
- **D-9**：兩個 PR（核心／展示），都不升 `tool_version`；release PR 建議 0.9.0。理由：獨立 review、12-04 時程、main 安全。
- **D-10**：增量＝算分層重用快照（0 次 jobs 呼叫）＋單次 fetch 內每 attempt 一次；跨次 fetch 不快取，prov→final 的重抓有上限，列 P-1。理由：workflow 沒有舊快照輸入；另做 CLI／workflow 介面超出本單。
- **D-11**：jobs 任何分頁／形狀失敗→`incomplete_pagination`／`gh_failed`，整張快照不寫；不跳過壞 job。理由：成本不能低估，快照沒有 warning 欄。
- **D-12**：`ci_jobs_incomplete` 的 0 只代表納入的 job 都算得出來；舊快照是 `null`，不是 0。理由：0＝完整（MCC），未知≠完整。

### 待 PM 決定（不擋實作）

- **P-1**：要不要另開「跨次 fetch 快照重用」單（`--reuse-snapshot`＋workflow 下載舊 artifact）？本單不做。建議：先上線量測，再決定。
- **P-2**：release 版號 0.9.0（建議）或 0.8.1？三個套件同一次 release。
- **P-3**：Markdown 兩欄（目前）或只留一欄？不影響 JSON 契約。
- **P-4**：人類 `taskquality score` 摘要是否加一行 CI 成本？目前不加，用 `--json`／週表。

若實作時發現契約不可實作，照退回流程回報，不自行改語義。
