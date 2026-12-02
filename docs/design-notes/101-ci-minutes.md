# #101 每票 CI runner 時間：架構設計（第三版）

- 狀態：第三版，已依非作者複審（`REVIEW-i101-design-r2.md`，高 4／中 3／低 1）與 PM 2026-12-02 第三輪裁定修訂；待 PM 複審。本單由架構師寫設計，PM 是非作者審查者。
- 範圍：快照新增 job 時間、`taskquality` 三個新指標、`mcq-report table` 的 rows／summary／Markdown、`compare` 的新計數欄、文件與範例、API 成本。**不含**實作、不含真機、不含真實 GitHub API 呼叫。
- 資料：全部合成（`acme/widgets`）；沒有真實 repo 名稱、單號或憑證。
- 依據：工單全文、`docs/design-notes/93-review-grammar.md` 的版號與 compare 慣例、`docs/design-notes/11-task-quality.md` 的快照／整數秒慣例、MCC PM 2026-12-02 回覆（欄名／單位／缺值已定）、非作者審查報告 `REVIEW-i101-design.md` 與 `REVIEW-i101-design-r2.md`、PM 2026-12-02 第二與第三輪裁定（§13 逐條對應）。
- 行號以 `bafac26`（本設計第一版 commit，程式碼與 `5c5fb1a` 相同）為準。
- 第一版 → 第二版的差異集中在：未完成 run 的計數、單次 fetch 的去重、跨次重抓的實際行為、compare 的覆蓋率抑制、未知 event 的 fail-closed、重複 run 衝突、成本邊界、舊輸出證明、分頁診斷與 PR 順序。逐條見 §13.1。
- 第二版 → 第三版的差異集中在：`completed` 空 jobs 的假設與 `total_count` 交叉檢查、缺 `jobs` 與未知 event 的優先順序、compare 的必要證據、額度的條件式上界與 jobs 呼叫量可觀測量、去重身份統一含 repo、compare 舊輸出的依名稱比對、遍歷已展開的 `ci_runs`、小數秒截整秒。逐條見 §13.2。

## 0. 先看這裡：決策摘要

| 題目 | 結論 |
|---|---|
| 1. 快照 | `ci_runs[]` 每筆加選填 `jobs[]`，逐 job 存 `status`、`conclusion`、`started_at`、`completed_at`；另有選填的 run 層 `jobs_total_count`（jobs 巡覽各頁 `total_count` 的最大值）。不存 job 名稱／runner／log。新 `fetch` 一律寫 `jobs`（可為 `[]`），有 `total_count` 時寫 `jobs_total_count`；舊快照沒有這兩個鍵。快照 `schema_version` **維持 1**。 |
| 2. 指標 | 每票 `ci_runner_seconds`（整數秒）、`ci_billable_minutes`（每個 job 進位到分鐘再加總）、`ci_jobs_incomplete`（整數，0＝完整）。範圍是該票**所有 PR 的 `event="pull_request"`、所有 attempt、所有 workflow、所有 job**；`ci_workflows` 只屬於 `ci_first_green`，不套用在新指標。job 未完成／缺時間：可算的照算，另計 `ci_jobs_incomplete`，**不整欄 null**。`ci_jobs_incomplete` 另外把「未完成的 run」各計 1；`total_count > len(jobs)` 時改計差額（至少 1，與 run 層 1 取大、不重複）；`completed`＋`jobs: []` 維持 0／0／0，但這是明寫的**假設**（§3.3）。這是對 MCC「欄名＝job 數」的小延伸，PM 會告知 MCC。只有「舊快照／混合／同 run 衝突（缺 `jobs` 鍵最優先）」才三欄 null＋`ci_jobs_missing`；有 jobs 資料時才看 event，event 未知→該 run 計 1、jobs 不加總。 |
| 3. 報告／週表 | 報告 `schema_version` **維持 2**；週表 **維持 2**；compare 輸出 **維持 1**。全部是加鍵，既有鍵的值不變；舊報告缺新鍵→週表欄位 `null`（不是 0）。週表 `rows[]` 加三鍵、`summary` 加三鍵與 `_null_rows`；Markdown 在最後加兩欄（`CI 秒`、`CI 計費分`）。compare **納入**三個新計數欄；缺證據的一邊 before／after 為 `null`，delta `null` 並帶該邊的 `delta_reason` `before_evidence_missing`／`after_evidence_missing`，不升級、不拒絕；兩邊必要證據齊全後，覆蓋不全時 delta 為 `null` 並附既有 `delta_reason`（§4.4）。 |
| 4. API | 每個 `(repo, run_id, run_attempt)` 在**單次 fetch 內恰好一次** jobs 邏輯呼叫（跨 PR 共用表去重；分頁與重試另計）。呼叫量是**條件式上界**：單票 jobs 頁面請求（含重試）≤ 4 × ΣP_i（P_i＝該 attempt 的頁數）；`12T` 只在「每個 run ≤256 jobs」的規劃假設下成立，不是無條件上界。呼叫量隨 T、P 線性；排程量與其他端點（含 collect pacing／min-remaining）的合計由營運面把關，本單不保證。`score`／`collect`／`table`／`compare` 對 jobs **0 次呼叫**。跨次 fetch：final 的票由 `select` 跳過（不再 fetch）；prov／無 artifact 會重抓，jobs 會再打一次；跨次重用已完成 attempt 的 jobs 列後續單 P-1。fetch 成功結束時 stderr 記一行 jobs 邏輯呼叫數（C-28）。 |
| 5. PR 切分 | **兩個 PR，順序固定：先 PR-1，後 PR-2**。PR-1 快照＋指標＋`docs/taskquality.md`＋測試；PR-2 週表／compare＋文件＋範例＋測試。PR-2 依賴 PR-1（範例要用新 score 產生）。兩個 PR 都不升 `tool_version`；release 版號 **0.9.0**（P-2 已定）。 |
| 6. 測試 | C-1～C-28，全部合成；涵蓋多 job、多 attempt、未完成 run、`total_count` 矛盾、小數秒、舊快照、混合、衝突、未知 event、無 CI、分頁、去重、多頁、多 repo（含同 `run_id` 跨 repo）、Markdown、compare 必要證據與覆蓋率、舊輸出位元組、jobs 呼叫量回報。實作報告逐條對測試名；C-26／C-27 的舊工具 fixture 由 base commit 產生。 |

## 1. 現況與問題定位（只讀，未改碼）

- `taskquality fetch` 已把每個 PR 的 Actions run 寫進快照的 `ci_runs[]`（`src/taskquality/fetch.py:631-689`）：`run_id`、`workflow`、`event`、`head_sha`、`run_attempt`、`created_at`、`status`、`conclusion`；`run_attempt > 1` 時另打 `attempts/{k}` 補齊（`fetch.py:644-660`）。**沒有 job 層的 `started_at`／`completed_at`**，所以算不出 runner 時間。
- `ci_runs_dict` 在**每個 PR 的迴圈內**建立（`fetch.py:631`），不同 PR 共用同一個 run 時會各自再抓一次；要在 fetch 層另設共用表，才能保證「單次 fetch 每 attempt 至多一次」（§2.2）。
- 快照驗證只檢查 run 欄位（`src/taskquality/formats.py:191-215`），多餘的鍵會被忽略；`event` 不在驗證清單內，所以缺 `event` 的快照合法。這是加欄與 fail-closed 的基礎。
- `score` 的 `ci_first_green` 只取 `run_attempt == 1` 且 workflow 符合 config `ci_workflows` 的 run（`src/taskquality/score.py:232-270`）；PR 的 `ci_runs` 計數也是同一套篩選。這和「該票所有 PR run 的成本」是不同問題，不能直接沿用。
- `mcqweekly collect` 不讀報告的數字，而是用 artifact 裡的 snapshot／config 離線 `score_ticket` 重算（`src/mcqweekly/collect.py:336`、`:491`）。因此 **job 時間必須進快照**；只放在報告或 fetch 期的暫存變數，collect 就重算不出來。
- `collect` 對 jobs **0 次呼叫**：它只列／下載／驗證 artifact，artifact 以 id 快取（`collect.py:383-412`，`if final.is_dir()` 命中就重用）。
- 排程的 `mcq-report select` 會跳過已有未過期 `--final--` artifact 的單（`src/mcqreport/selection.py:65-81` 的 `_final_tickets`、`:128-130` 的 `skipped_final`）；`issues` 事件不套 final 檢查（`selection.py:109-115`）。這是跨次「不重抓 jobs」的實際來源，不是 fetch 自己有快取。
- 備援路徑 `mcqweekly run` 預設重用 `<work>/snapshots/<name>.json`（`src/mcqweekly/run.py:150-152`），只有 `--refetch` 才重抓；重用前驗證，重用不查額度、不呼叫 gh（`run.py:160` 的註解）。
- `mcq-report table` 把報告 metrics 抄進週表 rows／summary（`src/mcqreport/table.py:32-55`、`:130-140`）；`compare` 以固定順序列計數欄（`src/mcqreport/compare.py:26-38`）。兩者都是 additive 加鍵最安全的地方。
- JSON 序列化是 `sort_keys=True`（`src/taskquality/formats.py:392-394`、`src/mcqreport/common.py:42-44`），所以「新鍵一定在尾端」的推定是錯的；實際順序見 §4.0。
- `taskquality fetch` 沒有獨立 pacer：單 process 循序呼叫，`execute_with_retry` 對 403／429 最多重試 3 次、單次睡眠 ≤60 秒（`fetch.py:194-222`）。workflow 的 ticket matrix 是 `max-parallel: 1`（`.github/workflows/task-quality-report.yml:128`），單票 `timeout-minutes: 20`（同檔 `:125`）。`--min-interval`／`--min-remaining` 只存在於 `mcqweekly collect`／`run`（§5.4），不是 fetch 的防線。

## 2. 快照契約（D-1～D-3）

### 2.1 形狀

`ci_runs[]` 每筆多兩個**選填**的鍵：`jobs` 陣列與 run 層的 `jobs_total_count`。新 `fetch` 對每個 run attempt 都寫 `jobs`（沒有 job 時是 `[]`），API 有給 `total_count` 時寫 `jobs_total_count`（整數）；舊快照兩個鍵都沒有。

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
  "jobs_total_count": 3,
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

run 層的 `jobs_total_count` 是 jobs 巡覽各頁 `total_count` 的**最大值**（選填；所有頁都沒有可用值時不寫）。它只當完整性交叉檢查（§2.2、§3.3），不是成本的一部分。頁與頁的值不一致時取最大值，是偏保守的設計選擇，不是 API 保證。

每個 job 物件**只有**四個鍵：

| 鍵 | 型別 | 說明 |
|---|---|---|
| `status` | 非空字串 | GitHub job 的 `status` 原樣（例如 `queued`、`in_progress`、`completed`）；不列舉，未來值照收。 |
| `conclusion` | 字串或 `null` | GitHub job 的 `conclusion` 原樣；未完成時為 `null`。 |
| `started_at` | ISO 8601 UTC 字串或 `null` | 原樣；未開始為 `null`。 |
| `completed_at` | ISO 8601 UTC 字串或 `null` | 原樣；未完成為 `null`。 |

**不存** `id`、`name`、`runner_id`、`runner_name`、`runner_group_name`、`labels`、`steps`、`head_sha`、`html_url`。理由：指標只需要時間；job 名稱可能夾帶部署參數等內部資訊，runner 名稱也沒有分析價值。job `id` 只在 fetch 內部用來去重與排序，不進快照。

`jobs` 的順序：fetch 以 job `id` 升冪排序後再拿掉 `id`；同一組資料不管 API 回傳順序，快照位元組相同。

### 2.2 抓取、去重與分頁（`fetch.py`）

**遍歷位置（中-7）**：在每個 PR 的 `ci_runs` 建好、排序好之後（`fetch.py:631-674`），**逐筆走訪該 PR 已展開的 `ci_runs`**。既有程式已把每個舊 attempt（`k = 1..run_attempt-1`）用 `attempts/{k}` metadata 建成獨立的 ci_run，`run_attempt` 本身也是獨立一筆；每一筆 `ci_run` 的 `run_attempt` 就是它要抓的 attempt。**不要**另外跑 `k = 1..run_attempt` 的迴圈（會對已展開的 attempt 重複打）。對每一筆：

```
GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100
```

- 每筆 `ci_run` 以自己的 `(pr_repo.lower(), run_id, run_attempt)` 查 `jobs_cache`；未命中才呼叫 `fetch_run_jobs` 並寫回。attempt 1 與被補齊的 attempt 都要有 jobs，不能只抓最新 attempt。
- **去重位置在 fetch 層**：`fetch_snapshot` 建立 `jobs_cache: dict[tuple[str, int, int], tuple[list[dict], int | None]]`，鍵是 `(pr_repo.lower(), run_id, run_attempt)`，在進入 PR 迴圈之前建立，跨所有 PR 共用；值是 `(jobs, jobs_total_count)`。`ci_runs_dict` 仍留在每個 PR 內（既有行為，只去重同一 PR 的重複 run 記錄）。第一個需要該 attempt 的 PR 抓一次，其餘 PR 直接重用同一份 job 清單與 total。**不得**只靠 `ci_runs_dict`，那在 PR 迴圈內（`fetch.py:631`），跨 PR 無效。
- 鍵含 repo 的原因：jobs URL 的第一段是 repo；同一個 `run_id` 若在兩個 repo 字串下出現，要各自抓、各自算（score 端用同一個身份，§3.1）。fetch 用的是 `parse_pr_id` 解析出的請求 repo（`fetch.py:525`），score 用輸出 PR id 的 repo（`fetch.py:538-547` 以 base repo 的 `full_name` 寫 `output_pr_id`）；兩邊都 `.lower()` 後比較，正常快照兩者是同一字串。
- **attempt metadata 呼叫（`fetch.py:646-660`）不變、不去重**：它仍只在 `run_attempt > 1` 時每 PR 各打 `k=1..run_attempt-1`；本單只新增 jobs 的去重，不改既有端點的呼叫次數。
- 用 `gh api --paginate`，每頁 100 筆；分頁的每一頁是 `{"total_count": N, "jobs": [...]}`。現有 `parse_paginated_json`（`fetch.py:234-261`）只會攤平 `workflow_runs`，且會丟掉 `total_count`。本單新增 `parse_paginated_pages(raw) -> list[Any]`：依序解出串接的頂層 JSON 值（**不攤平、不過濾**）；`parse_paginated_json` 改用它實作，對每個值套舊規則（list → extend、dict 有 `workflow_runs` → extend、其餘 append），輸出與舊版完全相同（comments／reviews／commits／runs 的測試釘住）。`fetch_run_jobs` 只走 pages 版本，要求每個值都是物件。
- 每頁必須是物件、`jobs` 必須是陣列；`total_count` 若存在必須是非負整數（bool 不算），否則 `incomplete_pagination`。把各頁 `jobs` 串起來，以 job `id` 去重。**同一個 id 出現兩次 → `incomplete_pagination`**（不猜哪一筆才對）；缺 `id`、`id` 不是整數、`status` 缺或不是非空字串、`conclusion` 非字串且非 `null` → `gh_failed`。
- **`total_count` 只用來交叉檢查（高-1）**：本次巡覽各頁的 `total_count` 取最大值記為 `jobs_total_count`；所有頁都沒有可用值時不寫這個鍵。`total_count` 不用來決定「哪些 job 屬於這個 attempt」（那是 jobs 陣列與 id 去重的工作），也不因此讓 fetch 失敗；頁與頁不一致時取最大值（保守）。score 端以 `jobs_total_count > len(jobs)` 判定該 run 不完整（§3.3）。
- **jobs 呼叫量回報（C-28）**：fetch 內部以 `jobs_calls` 計數 `fetch_run_jobs` 的實際呼叫次數（cache miss；分頁與重試不重複計）。成功結束時在 stderr 印一行 `jobs calls: N`（固定前綴）；不寫入快照、不改 stdout。這是本單唯一新增的可觀測量。
- 任何一個 `gh` 子行程非 0 或 JSON 壞 → `incomplete_pagination`，**診斷只保證有 `run_id`、`attempt`**；`gh api --paginate` 對整次巡覽只有一個結束狀態，拿不到「第幾頁失敗」，所以設計不承諾頁碼（§5.6）。
- 既有的 `attempts/{k}` metadata 呼叫（`fetch.py:644-660`）**不變**；jobs 呼叫是額外的一次，不是取代它。
- `per_page=100` 是上限；一個 attempt 的 job 數超過 100 時多一頁，仍算「每個 attempt 一次 jobs API（含分頁）」。

### 2.3 驗證與相容（`formats.py`）

`validate_snapshot` 對每個 `ci_run`：

- `jobs` **可缺**（舊快照）；有這個鍵時必須是 list。
- `jobs_total_count` **可缺**；有這個鍵時必須是非負整數（bool 不算），否則是 `snapshot_bad_shape`。它與 `jobs` 不互相要求（手寫快照可能只有其中一個；score 只在有 `jobs` 時使用）。
- 每個 job 必須是 object；`status` 必須是非空字串；`conclusion` 可缺或 `null`，有值時必須是字串；`started_at`、`completed_at` 可缺或 `null`，有值時以 `parse_job_time` 驗證（格式錯照既有行為回 `bad_time`）。
- `parse_job_time` 是本單新增的解析器：接受 `YYYY-MM-DDTHH:MM:SSZ` 與 `YYYY-MM-DDTHH:MM:SS.<fraction>Z`（小數秒任意位數），**丟掉小數部分（截到整秒，不四捨五入）**，回傳 UTC datetime。既有 `parse_iso_utc` 維持嚴格、不含小數秒；run 層與其他欄位仍用它。**時間字串不因驗證而改寫**：快照存原樣，score 每次重算時再截。
- 其他多餘的鍵忽略（與現有快照的 forward-compat 規則一致）。
- 不檢查 `completed_at >= started_at`；這是計算層的「無法算出時間」情形，不是快照形狀錯誤。比較與相減都在截成整秒後做（§3.2）。不檢查 `status` 是否為已知值；GitHub 新增狀態時不要拒絕整個快照。`event` 仍不驗證（可缺、可為任意字串）；未知 event 由 score fail-closed 處理（§3.1）。

快照 `schema_version` **維持 1**：

- 新工具讀舊快照：`jobs` 缺→指標 null（§3.3），其他欄位照舊；`jobs_total_count` 缺（或 `total_count` 沒給）→不做交叉檢查，不因此把指標變 null。
- 舊工具讀新快照：`jobs`／`jobs_total_count` 是未知鍵，被忽略；既有指標逐位元不變。
- 因此不需要升版。快照是原始資料，不是指標語義；升版只會讓舊 `fetch`／`score` 拒絕讀新檔，換不到任何東西。

### 2.4 為什麼不是彙總欄（D-1）

被捨棄的方案：在 fetch 期算好 `ci_runner_seconds`／`ci_billable_minutes` 放進每個 run 或 PR，快照只存結果。理由：

1. `collect` 用 snapshot 離線重算（`collect.py:336`、`:491`）；定義日後要改（例如排除某種 job、改計費口徑）就必須重抓，不能只重算。
2. 同一批 job 要同時算「整數秒」與「每 job 進位分鐘」；只存一個彙總無法同時保留兩種口徑。
3. 無法區分「job 未完成」與「job 時間缺漏」，也無法稽核。
4. 快照大小增加有限：一個 job 物件約 100 bytes（四個鍵＋時間字串），一個 5 PR、每 PR 4 個 run、每 run 10 個 job 的單約多 20 KB；遠低於 `collect` 的 32 MiB artifact 上限。真正大的矩陣（>100 jobs）會多分頁，但那是少數。

## 3. 指標定義（D-3～D-6、D-13～D-17）

### 3.1 範圍

以**該票**的 PR 集合（`ticket_prs_raw`，即報告 `prs[]` 的來源）為準：

- **event 判定在「有 jobs 資料」之後（高-2 優先順序）**：先看 event 是否為已知非 PR（例如 `"push"`）——是的話直接排除，不看 jobs。其餘納入判定範圍的 run（event 為 PR 或未知）若缺 `jobs` 鍵，一律先走 §3.3 的三欄 `null`＋`ci_jobs_missing`，**不**用 event 決定它是不是未知（舊快照／混合最優先）。有 jobs 資料時：
  - `event` 恰好等於 `"pull_request"` → 納入成本。
  - `event` 缺、`null`、空字串或非字串 → **未知 event，不當 PR 假定**：該 run 的 job 不計入加總，整個 run 讓 `ci_jobs_incomplete` 加 1（§3.3）。
  - 明確是其他字串（例如 `"push"`）→ 已知非 PR，**整個 run 排除，也不加 1**（它不在這張票的 PR 成本範圍）。
  - **已知限制（不改 fetch）**：fetch 寫入時缺值會預設 `"pull_request"`（`fetch.py:654`、`:665` 的 `str(... or "pull_request")`），這是既有行為，本單**不改那兩行**。因此新 fetch 產生的快照不會出現「缺 event」；score 的未知 event fail-closed 只保護手寫或跨版本拼接的快照。若 GitHub 回應本身缺 event，fetch 會寫成 `pull_request`，快照事後無法辨認來源，列為已知限制（§11）。
- **所有 attempt**（1..`run_attempt`，已展開成獨立 `ci_run`，§2.2）都算，包含被 GitHub 取消或失敗的 attempt；它們都消耗 runner 時間。
- **所有 workflow** 都算，不套 config 的 `ci_workflows`；那是 `ci_first_green` 的設定，不是成本口徑。
- 所有 job 都算，包含失敗、取消、neutral；`conclusion == "skipped"` 的 job 時間為 0（§3.2）。
- **去重身份（中-5）**：`(repo.lower(), run_id, run_attempt)`，fetch 與 score 全文統一。score 的 repo 取參照該 run 的 PR：`parse_pr_id(pr["id"])[0].lower()`；快照的 run 本身沒有 repo 欄，`pr["id"]` 是 canonical `owner/repo#num`，fetch 以 base repo 的 `full_name` 寫入（`fetch.py:538-547`），正常快照兩邊是同一字串。同一張票裡，同一個身份只算一次。判定如下：
  1. 所有副本都有 `jobs`，且 `jobs`（排序後的四鍵 job 清單，順序無關）、`status`、`event` 都相同 → 只算第一筆（排序後任取一筆皆可，結果相同）。
  2. 任一沒有 `jobs` 鍵的副本 → 視為混合 → 三欄 `null`＋`ci_jobs_missing`（§3.3）。
  3. 副本的 `jobs` 不同、或 `status`／`event` 不同 → 視為衝突 → 三欄 `null`＋`ci_jobs_missing`。不猜哪一筆才對。
  - 同組副本的 `event` 全為已知非 PR（例如全部是 `"push"`）→ 整組排除，不計成本也不加 1；同組內同時有已知 PR 與已知非 PR（例如一份 `"pull_request"`、一份 `"push"`）→ 依上一條視為衝突，三欄 `null`＋`ci_jobs_missing`。
  - **跨 repo 的相同 `run_id` 是不同 run**：不進同一組、各自算。內容相同也不去重（它們是不同 repo 的 run）；內容不同也不是衝突。這由 C-13／C-24 釘住。
  - 比較 `jobs` 時以「四鍵 job 物件的多重集合」為準；`jobs` 陣列順序不影響判定（新快照按 id 排序，但手寫資料未必）。job `id` 不進快照，所以同一 run 內兩個內容完全相同的 job 在比較時無法區分，這是可接受的（它們本來就是同值）。
  - **不跨票去重**；快照是每票獨立的。
- open／closed／merged PR 都算；成本已經發生，不因 PR 沒合併而不算。
- 只算**快照內**的 PR：若某張票的 PR 在 `--search-repo` 範圍外，它不在快照，成本不會被算；這與 `collect` 既有的「cross-repo PRs are not counted」限制一致，文件要寫明。

### 3.2 公式

對每個可算的 job：

```
start_s = parse_job_time(started_at)                  # 小數秒已截掉（§2.3）
end_s   = parse_job_time(completed_at)                # 同上
duration_seconds = int((end_s - start_s).total_seconds())
billable_minutes = ceil(duration_seconds / 60)        # (duration_seconds + 59) // 60
```

可算的條件：`conclusion != "skipped"`、`status == "completed"`、`started_at` 與 `completed_at` 都不是 `null`、且**截成整秒後** `end_s >= start_s`。時間字串的格式由 `validate_snapshot` 先擋（格式錯是 `bad_time`，不是 incomplete）；計算層只處理已驗證的格式。**小數秒一律先截到整秒（丟掉小數，不四捨五入），再比較與相減**；不是先相減再截。例：`…:10.900Z` 對 `…:10.100Z` → 兩個都是 `:10` → 0 秒、可算；`…:10.999Z` 對 `…:11.001Z` → `:10` 對 `:11` → 1 秒、1 分鐘（直接相減會是 0 秒）。`duration_seconds` 必為非負整數。`completed_at == started_at` 或兩者在同一秒（零秒）可算，秒數與分鐘都是 0，**不算 incomplete**。`conclusion` 為 `"cancelled"`、`"neutral"` 等且時間完整時，照算。

票級：

```
ci_runner_seconds   = Σ duration_seconds
ci_billable_minutes = Σ billable_minutes
ci_jobs_incomplete  = Σ 1（不可算的 job，排除 skipped；只掃 event=="pull_request" 的 run）
                    + Σ run_incomplete（每個去重後的 run 一筆，見 §3.3）
run_incomplete      = event 未知 → 1（jobs 不計）
                    = event == "pull_request" →
                      max(status != "completed" ? 1 : 0,
                          jobs_total_count 有值且 > len(jobs)
                            ? max(1, jobs_total_count - len(jobs)) : 0)
```

`ci_billable_minutes` 是「每個 job 先進位到分鐘再加總」，**不是**把總秒數進位；例：兩個 30 秒的 job → 2 分鐘（不是 1 分鐘）。它也不乘 runner 倍率、不算 queue 時間、不含 storage／artifact 費用；名稱沿用 MCC 的欄名。這是**估計，不是 GitHub 帳單**：`skipped` 即使 API 給了時間也以 0 計（MCC 假設，PM 會與 MCC 核實）、queue 時間不計、runner 倍率不乘。

### 3.3 缺值、未完成與舊快照

四種情形要分開：

| 情形 | `ci_runner_seconds` | `ci_billable_minutes` | `ci_jobs_incomplete` | 說明 |
|---|---|---|---|---|
| 新快照，所有納入的 run 都 `completed` 且 job 都可算 | 整數 | 整數 | 0 | 完整。 |
| 新快照，部分 job 未完成／缺時間／時間反轉，或 run 未完成，或 `total_count` 與 jobs 數矛盾 | 可算部分之和 | 可算部分之和 | >0 | **不整欄 null**；這是下界，計數告訴讀者少幾個（見下面的 run 規則）。 |
| 舊快照／混合／同 run 衝突（納入的 run 有缺 `jobs` 或副本不一致） | `null` | `null` | `null` | 沒有可信的 job 資料，不編造；`missing` 三筆 `ci_jobs_missing`。 |
| 完全沒有 PR run（含沒有 PR） | 0 | 0 | 0 | 沒有成本，不是未知。 |

「混合」快照（同一票有些 run 有 `jobs`、有些沒有）視同舊快照：三欄 `null`，不把已知的那幾筆加起來假裝是全部。新 `fetch` 不會產生這種快照；這是手改或跨版本拼接的保護。判定範圍是**納入的 run**（`event` 為 `"pull_request"` 或未知）；已知非 PR 的 run 缺 `jobs` 不影響（它本來就不算）。**缺 `jobs` 鍵優先於 event 判定**（§3.1）：先決定三欄 null，才輪到 event。若納入的 run 集合是空的（全部是已知非 PR），三欄 **0／0／0**，不是 null。

未完成的 job **不進** `ci_runner_seconds`／`ci_billable_minutes`，但進 `ci_jobs_incomplete`；`ci_jobs_incomplete` 的 0 只代表「這批納入的 run 都 completed、job 都算得出來」，不代表 ticket 已結束或 CI 已綠。舊快照的 `ci_jobs_incomplete` 是 `null`（未知），不是 0。

**run 層的 1（高-1，D-13）**：先套 §3.1 的優先順序——納入範圍且缺 `jobs` 鍵的 run 先讓整票三欄 `null`，不進這裡。對每個去重後的 `(repo, run_id, run_attempt)`，下列情形讓該 run 貢獻 `run_incomplete`（每 run 一筆，**取大不相加**）：

- `event` 未知（缺／`null`／空字串／非字串）：整個 run 的 job 不算，`run_incomplete = 1`。**這個 1 優先於 status 與 `total_count` 的加計**：即使同時 `status != "completed"` 或有 `total_count` 差額，仍是 1。
- `event` 恰好 `"pull_request"`：
  - `status != "completed"`（`queued`、`in_progress`、`waiting`、空字串、任何非 `completed` 值）→ 至少 1：API 之後可能長出新 job；`jobs: []` 時尤其不能呈現成「完整零成本」。
  - `jobs_total_count` 有值且 `jobs_total_count > len(jobs)`（`len(jobs)` 是該 attempt 去重後、寫進快照的 job 數）→ 至少 1，且取 `max(1, jobs_total_count - len(jobs))`；這是「回應自相矛盾／分頁沒收齊」的交叉檢查。
  - 兩者同時成立 → 取兩者的**最大值**，不是相加（同一個 run 的未知不重複計）。例：`status:"in_progress"`、`jobs_total_count=5`、`jobs` 2 筆 → `max(1, 3) = 3`。
  - `jobs_total_count` 缺或頁面都沒有可用值 → 不做這項交叉檢查；`completed` 且 `jobs: []` 維持 0。
- 已知非 PR（例如 `"push"`）：整組排除，`run_incomplete = 0`，不進成本也不加 1。

**`completed`＋`jobs: []` 的 0 是假設，不是證明**：run metadata 與 jobs 是兩個先後獨立的請求，兩次請求之間有競態，API 也可能偶爾不一致；沒有 `total_count` 可交叉檢查時，設計選擇把空陣列當「真的沒有 job」（否則所有正常無 job 的 run 都會被誤報）。若 API 有給 `total_count` 且大於 `len(jobs)`，改用上面的差額，避免把矛盾當 0。`total_count < len(jobs)` 的情況本單不觸發任何加計（只信 jobs 陣列）；這是 PM 裁定「只處理 `>`」的邊界，不在本輪往下追。

已有 job 的未完成 run：可算的 job 照算、不可算的 job 照 §3.2 計，run 本身再依上表加計。例：`in_progress` run 有 1 個 30 秒 job 與 1 個 `queued` job → 秒 30、分鐘 1、`ci_jobs_incomplete=2`（1 個 job＋1 個 run）。`queued` run 已有 1 個 20 秒 completed job → 秒 20、分鐘 1、`ci_jobs_incomplete=1`（job 可算，run 未完成加 1）。

**這是對 MCC「欄名＝job 數」的小延伸**：`ci_jobs_incomplete` 平常數的是不可算的 job，現在未完成／event 未知的 run 本身也佔 1。理由是「尚未出現的 job」也讓總成本不完整；PM 會告知 MCC。文件（`docs/taskquality.md`、`docs/weekly-table.md`）要用一句話寫明這個口徑。

`missing` 的原因代碼新增 **`ci_jobs_missing`**，只用在三欄 null 時（舊快照、混合、同 run 衝突）；`missing` 的欄位路徑分別是 `metrics.ci_runner_seconds`、`metrics.ci_billable_minutes`、`metrics.ci_jobs_incomplete`。未完成 job／run（有數字）**不進** `missing`；它不是缺值，是下界加計數。

### 3.4 與 `ci_first_green` 的關係

- `ci_first_green` **完全不改**：仍只取 `run_attempt == 1`、仍套 `ci_workflows`、仍只比較第一個 head 上的 run（`score.py:232-270`）。
- 新指標是另一個問題：該票所有 PR run 的成本。兩者可以同時存在：一個 attempt 2 的 workflow 可能讓成本增加，但不會改變 `ci_first_green`。
- PR 的 `ci_runs` 計數（`score.py` 的 `ci_runs` 欄）也不改；`prs_without_ci`、`clean`、`flags` 都不受新指標影響。新指標是資訊欄，不進 `clean` 的七個條件。
- config 的 `ci_workflows_unmatched` 警告仍掃整個快照的 run；jobs 不影響它。

### 3.5 合成向量（實作時直接拿去寫測試）

除特別註明，所有 run 都是 `event: "pull_request"`、`status: "completed"`、`conclusion` 不影響成本；job 時間為秒級 UTC。

| 向量 | 資料 | 預期 |
|---|---|---|
| A 基本 | 2 PR、3 個可算 job：120s＋61s＋30s | `ci_runner_seconds=211`；`ci_billable_minutes=2+2+1=5`；`ci_jobs_incomplete=0` |
| B 每 job 進位 | 兩個 30s job | `ci_runner_seconds=60`；`ci_billable_minutes=2`（不是 1） |
| C 未完成 job | 一個 completed run：60s job＋queued job＋completed 但 `started_at:null`＋completed 但 `completed_at:null`＋`completed_at < started_at` | 秒 60、分鐘 1、`ci_jobs_incomplete=4`（4 個 job；run 本身 completed，不加 1） |
| D skipped | skipped、兩個時間都 null；另有一個 10s job | 秒 10、分鐘 1、`ci_jobs_incomplete=0` |
| E 無 CI | PR 的 `ci_runs: []` | 三欄 0、無 `missing` |
| F 舊快照 | 有 `event:"pull_request"` 的 run、沒有 `jobs` 鍵 | 三欄 `null`；三筆 `ci_jobs_missing` |
| G 混合 | 一個 PR run 有 `jobs`、一個 PR run 沒有 | 三欄 `null`（不部分加總） |
| H 去重（相同） | 同一 `(repo, run_id, run_attempt)` 在兩個 PR，內容相同、100s，第二份的 jobs 反序 | `ci_runner_seconds=100`（不是 200） |
| I 已知非 PR | `event:"push"` 的 run 100s；`event:"pull_request"` 的 run 10s | 秒 10、分鐘 1、`ci_jobs_incomplete=0`；push 不計也不加 1 |
| J workflow | `ci_workflows:["ci"]`；`docs` workflow 的 attempt 2 20s＋`ci` 的 attempt 1 10s | 秒 30；`ci_first_green` 只看 `ci` attempt 1，維持原值 |
| K 未知 event | `event` 鍵缺失的 run 100s | 秒 0、分鐘 0、`ci_jobs_incomplete=1`；job 不計 |
| L 未完成 run、空 jobs | `status:"queued"`、`jobs: []` | 秒 0、分鐘 0、`ci_jobs_incomplete=1` |
| M 未完成 run、有 jobs | `status:"in_progress"`、一個 30s completed job＋一個 queued job | 秒 30、分鐘 1、`ci_jobs_incomplete=2`（1 job＋1 run） |
| N 衝突 | 同一 `(repo, run_id, run_attempt)` 在兩個 PR，一份 100s、一份 200s | 三欄 `null`；三筆 `ci_jobs_missing` |
| O 未知 event 疊未完成 | `event` 缺、`status:"in_progress"`、`jobs: [30s]` | 秒 0、分鐘 0、`ci_jobs_incomplete=1`（只加 1） |
| P completed、空 jobs | `status:"completed"`、`jobs: []` | 秒 0、分鐘 0、`ci_jobs_incomplete=0`（假設，見 §3.3） |
| Q `total_count` 矛盾 | `status:"completed"`、`jobs_total_count: 3`、`jobs` 2 筆（60s＋30s） | 秒 90、分鐘 2、`ci_jobs_incomplete=1`（3−2） |
| R 小數秒 | 一個 job `started_at …:10.999Z`、`completed_at …:11.001Z`；另一個 `…:10.900Z` → `…:10.100Z` | 秒 1、分鐘 1、`ci_jobs_incomplete=0`（先截整秒：10→11 是 1 秒；10→10 是 0 秒，不是直接相減的 0 秒） |
| S 跨 repo 同 `run_id` | `acme/widgets` 與 `acme/gadgets` 各有 `run_id=9001`、attempt 1；子案例一內容相同各 100s；子案例二 A 100s、B 200s | 相同：秒 200、分鐘 4、incomplete 0（不同 run，不去重）；不同：秒 300、分鐘 6、incomplete 0（不是衝突） |

## 4. 報告、週表與 compare（D-6～D-9、D-15）

### 4.0 JSON 鍵的實際順序（已實測）

`render_json` 兩個模組都是 `sort_keys=True`＋縮排 2（`taskquality/formats.py:392-394`、`mcqreport/common.py:42-44`）。本設計已用 `PYTHONPATH=src python3` 實際序列化含新鍵的物件，結果（節錄）：

```
"metrics": {
  "approved_head_stale": 0,
  "ci_billable_minutes": 5,
  "ci_first_green": {...},
  "ci_jobs_incomplete": 0,
  "ci_runner_seconds": 211,
  "clean": true
}
```

- `metrics` 的新鍵**不是**在尾端：`ci_billable_minutes` 落在 `approved_head_stale` 之後、`ci_first_green` 之前；`ci_jobs_incomplete`、`ci_runner_seconds` 落在 `ci_first_green` 與 `clean` 之間。
- `missing[]` 以 `(field, reason)` 排序（`score.py:653`），三筆新 `ci_jobs_missing` 會**插進**既有清單：`metrics.ci_billable_minutes` 在 `metrics.ci_first_green` 之前、`metrics.ci_jobs_incomplete` 在之後、`metrics.ci_runner_seconds` 再之後。不是 append。
- 週表 `rows[]`、`summary` 的鍵也是排序後輸出；`_null_rows` 緊接在同名前綴之後（例：`ci_runner_seconds`、`ci_runner_seconds_null_rows`）。
- compare 的 `metrics` 是**陣列**，順序由程式固定：十個既有 `COUNT_KEYS` 之後接三個 `OPTIONAL_COUNT_KEYS`（`ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`，即 `fix_prs_within_7d` 之後、`review_first_pass` 之前），再接既有的 ratio／distribution／flags 列。新列**不是**整個陣列的尾端。每個 metric 物件的鍵仍排序（`after`、`before`、`delta`、`delta_reason`、`name`）。
- 因此舊輸出比對不能假設新列的位置；測試要**依名稱移除**新增的 metric 列／Markdown 列後再比 bytes（§4.6、C-26／C-27）。

### 4.1 報告（`taskquality-report`）

`metrics` 正好多三個鍵：

```json
{
  "ci_billable_minutes": 5,
  "ci_jobs_incomplete": 0,
  "ci_runner_seconds": 211
}
```

上例只列新鍵，鍵序是排序後的順序；在完整 `metrics` 中的實際位置見 §4.0。

- 新增的是鍵，不是新物件；頂層鍵、`prs[]` 的鍵、`usage`、`counters`、`warnings` 都不變。`clean` 不變。實際序列化位置見 §4.0。
- 三鍵都是非負整數或 `null`；`ci_jobs_incomplete` 0 代表這批納入的 run 與 job 都算得出來，`null` 代表沒有可信的 job 資料（舊快照／混合／衝突）。
- `schema_version` **維持 2**；`tool_version` 在 PR-1／PR-2 **不動**（由 release PR 處理，§9.1；P-2 已定 0.9.0）。
- 人類可讀的 `taskquality score` 摘要**不加新行**（P-4 已定：不加；要看新指標用 `--json` 或週表）。
- 唯一副作用：舊快照的 `missing` 多三筆，所以摘要的 `missing fields: N` 會 +3；這是正確的「多了三個不知道的值」，不是回歸。`missing` 清單的順序見 §4.0，不是 append。

### 4.2 週表 `rows[]`／`summary`

`rows[]` 每列多三鍵，抄自報告 metrics：

- `ci_runner_seconds`：整數或 `null`。
- `ci_billable_minutes`：整數或 `null`。
- `ci_jobs_incomplete`：整數或 `null`。

報告缺這三鍵（舊報告）→ 列上三鍵都是 `null`，**不補 0**。`_row` 以既有的 `_number_or_none` 正規化（bool 不是 int），避免手寫報告的浮點數或字串污染 summary。

`summary` 多三組：

- `ci_runner_seconds`：非 `null` 列之和；`ci_runner_seconds_null_rows`：`null` 列數。
- `ci_billable_minutes`：同上；`ci_billable_minutes_null_rows`。
- `ci_jobs_incomplete`：同上；`ci_jobs_incomplete_null_rows`。

沿用既有計數欄規則（`table.py:130-140`）：全部 `null` 時和是 0、`_null_rows` 是列數。因此**不能**只看 summary 的 0 就說「這一週 CI 成本為 0」；要一起看 `_null_rows`（文件與 Markdown 的註記會講，§4.3）。

summary 是各票欄位之和，**不跨票去重**：同一個 run 若被兩張票的 PR 參照，會在兩列各算一次。這是「每張單的成本」口徑，不是公司總帳；`docs/weekly-table.md` 要寫明。`ci_jobs_incomplete` 也照這個規則相加，包含 §3.3 的 run 層 1。

週表頂層鍵不變；`schema_version` **維持 2**；`mcq-report table` 的報告閘門仍只接受 `taskquality-report` schema 2（`table.py:18` 的 `REPORT_SCHEMA_VERSION=2` 與 `cli.py:180-181` 的檢查不變）。舊 v2 報告沒有新鍵，照收，列為 `null`；新 v2 報告有三鍵，照收。這正是「加欄、舊欄語義不變、不升版」。

### 4.3 Markdown（`render_md`）

在現有 11 欄**最後**追加兩欄，既有 11 欄的順序與值不動：

```
單｜模型｜角色｜成本｜審查輪數｜一次過｜CI 首綠｜未審先合｜無 CI 合併｜首審過期（Q-8）｜7 天內修正（Q-9）｜CI 秒｜CI 計費分
```

- 列值：`ci_runner_seconds`、`ci_billable_minutes`；`null` → `—`。
- 秒數欄若該列 `ci_jobs_incomplete` 是非 `null` 且 >0，且秒數本身不是 `null`，顯示 `N（未完成 M）`（全形括號、無空白）。這是下界的提示，不另開欄。秒數為 `null` 時只顯示 `—`（三欄正常會同為 null；手寫資料不齊時以秒數為準）。
- 合計列：兩欄用 summary 的加總（沿用既有「全 null 和為 0」規則）；若 summary 的 `ci_jobs_incomplete` >0，秒數欄同樣加 `（未完成 M）`。
- 若 `summary["ci_runner_seconds_null_rows"] > 0`，在**合計列之後**加一行（`render_md` 的一部分；`collect` 的「不完整」行在其後）：
  `> CI 成本：N 列沒有 job 時間資料（舊快照或資料不全），總計只含其餘列。`
  這樣 summary 的 0 不會被誤讀成「全部量到 0」。這一行是 additive，不影響舊欄。
- 其餘規則不變：`|` 跳脫、null 顯示 `—`、樣本不足註記。

### 4.4 compare（含覆蓋率抑制）

`mcq-report compare` 的輸入仍是 `mcq-weekly-table` 1 或 2，**前後必須同版**；輸出 `schema_version` 仍為 1。新指標是 additive 的計數欄：

- **欄位清單與順序**：`COUNT_KEYS` **維持十個既有必需欄**（`_check_table` 的必需檢查不動）；新增 `OPTIONAL_COUNT_KEYS = ("ci_runner_seconds", "ci_billable_minutes", "ci_jobs_incomplete")` 與 `ALL_COUNT_KEYS = COUNT_KEYS + OPTIONAL_COUNT_KEYS`。輸出 `metrics` 先依 `ALL_COUNT_KEYS` 產生（十個既有欄走 `_count_metric`、後三欄走 `_cost_metric`），三鍵在 `fix_prs_within_7d` 之後、`review_first_pass` 之前；之後才接既有的 ratio／distribution／flags 列（`compare.py:175-182` 的現況）。新列不是整個 `metrics` 陣列的尾端。
- 這三鍵列為**選填**：`_check_table` 對每個 optional 主鍵與 `<key>_null_rows` **各自**檢查——缺的允許；有值時主鍵必須是 `null` 或非負整數，`_null_rows` 必須是 `null` 或非負整數；其他型別（字串、負數、bool）→ `bad_table`。**缺或 `null` 都算必要證據不足，不是 `bad_table`**。**不再要求成對**（第二版要求「全缺或全有」會讓部分新增鍵直接 `bad_table`，與第三輪「缺任何證據就 delta null」衝突）。舊 v1／v2 表沒有這三鍵，仍可被 compare 讀。
- **必要證據（高-3，第三輪）**：對每個新欄 `key`，一邊的證據是該邊 `summary` 的下列四個值**都是非 null 數值**：`key`、`key + "_null_rows"`、`ci_jobs_incomplete`、`ci_jobs_incomplete_null_rows`。缺任何一個（鍵缺或值為 `null`）→ 該邊證據不足，`delta` 為 `null`，`delta_reason` 加 `before_evidence_missing`／`after_evidence_missing`（兩邊都不足就兩個都加；排序、去重）；值存在但不是非負整數（字串、負數、bool）→ `_check_table` 的 `bad_table`（形狀錯，不是證據缺）。部分新增鍵（例如只有主鍵、沒有 `_null_rows`，或 `_null_rows` 為 `null`）走這條，不是 `bad_table`。
- **兩邊證據齊全時**，才看第二版的覆蓋率規則。若該欄在任一張表的 `summary.<key>_null_rows > 0`，或任一張表的 `summary.ci_jobs_incomplete > 0`，`delta` 為 `null`，`delta_reason` 加對應的 `before_null_rows`／`after_null_rows`／`before_incomplete_jobs`／`after_incomplete_jobs`：
  - 對 `ci_jobs_incomplete` 欄本身也套同一規則：任一 `ci_jobs_incomplete > 0` 時，這一欄的 delta 也抑制（兩個下界的「未知數」不是可直接相減的成本）。只有兩邊都 0、且 `_null_rows` 都 0 時，delta 才是 0。
  - 兩邊都完整（無 null 列、`ci_jobs_incomplete` 都 0）→ `delta = after − before`，**不加** `delta_reason`。
  - `delta_reason` 只在被抑制時出現；欄位物件仍含 `delta: null`（鍵存在），Markdown 才走得到說明欄。
  - 邊界：`ci_jobs_incomplete_null_rows > 0` 本身不另外抑制（PM 只要求它是非 null 數值）；依 score／table 的一致性，該欄有 null 列時成本欄也會有 null 列，會由該欄的 `_null_rows` 抑制。手寫表若故意違反這個一致性，不在本單防護範圍。
- compare 的 Markdown：三列新指標也走 `_md_row`；`_md_row` **先**檢查 `delta_reason`，存在時說明欄顯示 `不可比（證據不全）`（涵蓋覆蓋率不足與必要證據缺失）；沒有 `delta_reason` 才走既有 `delta` 分支。其他列的輸出 bytes 不變。`docs/examples/weekly-compare` 的輸入是 v1、沒有新鍵，重產後這三列是 `null`＋`delta_reason`，正好示範舊表相容。
- **同版不是完整性保證（低-9）**：`schema_version` 相同只代表形狀規則相同，不代表兩張表的覆蓋率一樣。可比性由必要證據、`_null_rows` 與 `ci_jobs_incomplete` 決定（上面規則），不由版號決定。混版（1 對 2）照舊 exit 2 `bad_schema_version`。

### 4.5 版本盤點與理由（D-6）

**原則（沿用 #93 §7.4）**：只有「既有指標的語義變了（同一份資料前後算出不同值）」才升該報告的 `schema_version`；形狀沒變的輸入不因此升。本單是**加鍵**，既有鍵的值對同一份輸入不變，所以全部不升。

| artifact／常數 | 現況 | 本單 | 理由 |
|---|---|---|---|
| `taskquality-snapshot` | 1 | **1** | 原始資料加選填 `jobs`／`jobs_total_count`；舊工具忽略未知鍵，新工具把缺鍵視為未知。升版只會讓舊工具拒絕新快照。 |
| `taskquality-report`（`taskquality.SCHEMA_VERSION`） | 2 | **2** | `metrics` 加三鍵；既有指標值的計算路徑不改。舊報告缺新鍵→週表 null；沒有「同一份輸入算出不同舊值」的情形。升 3 會讓 `mcq-report table` 的閘門拒絕所有舊報告，也會讓 MCC 的 {1,2} 驗證多一個版本。 |
| `mcq-weekly-table` | 2 | **2** | rows／summary 加三鍵；舊欄語義與順序不變；MCC 解析器對多出的鍵忽略、缺鍵不要求（PM 回覆）。升版會讓 MCC 的 {1,2} 驗證拒收整張表。 |
| `mcq-weekly-compare`（輸出） | 1 | **1** | 輸出 `metrics` 多三列，屬 additive；新增 `delta_reason` 也是加鍵。compare 的數字是差值，不是絕對指標；版號表示「輸出格式」，不是欄位數。 |
| `taskquality-config` | 1／2 | **1／2** | 沒有新鍵；`ci_workflows` 的語義不變。 |
| `taskquality-input` | 1 | **1** | 沒有新鍵。 |
| `mcq-report-index`／`mcq-weekly-run`／`manifest`／`repos`／`population` | 1 | **1** | 不帶新指標；index 的 `files[].schema_version` 原樣記錄各檔版號。 |
| `tool_version` | 0.8.0 | **PR-1／PR-2 不動** | 依 #93 慣例，release PR 才升；P-2 已定 **0.9.0**（release PR）。 |

**相容矩陣**：

| 方向 | 行為 |
|---|---|
| 新 `score` 讀舊快照 | 三欄 `null`＋`ci_jobs_missing`；舊指標不變。 |
| 舊 `score` 讀新快照 | 忽略 `jobs`／`jobs_total_count`；舊指標不變；看不到新指標（正常）。 |
| 新 `table` 讀舊 v2 報告 | 三欄 `null`；其他列不變。 |
| 舊 `table` 讀新 v2 報告 | 忽略新 metrics；不產生新欄；不會壞。 |
| 新 `collect` 讀舊 artifact | 重算得到三欄 `null`；週表照出。 |
| 舊 `collect` 讀新 artifact | 舊 `validate_snapshot` 忽略 `jobs`；重算舊指標；正常。 |
| 新 `compare` 讀舊 v1／v2 表 | 新三欄 before／after／delta `null`；不 `bad_table`。 |
| 舊 `compare` 讀新 v2 表 | 忽略 summary 的新鍵；正常。 |

### 4.6 舊輸出不變的證明方式（中-7）

issue 要求「舊欄值逐位元不變（既有範例與向量不退）」。第二版改成「**同一份舊輸入、同一個新工具，與舊工具輸出逐字比對**」，不再用「更新後的 golden 剝掉新鍵」假裝證明。

1. **舊輸入固定**：在 PR 開始時，從 base commit（`bafac26` 的程式碼與 `5c5fb1a` 相同）把既有輸入原樣固定成測試資料，不手改：`tests/data/i101_pre_score_input.json`（既有合成快照，無 `jobs`；用 base commit 的測試 helper 產生後落地）、`tests/data/i101_pre_table_input.json`（base commit 的 `tests/test_n10b_weekly_table.py::_twenty_tickets()` 產生的 20 份報告，落地成 JSON 陣列；`n10b_weekly_table.json` 是**輸出** golden，不是這份輸入）、`tests/data/i101_pre_compare_before.json`／`i101_pre_compare_after.json`（`docs/examples/weekly-compare/before.json`／`after.json` 的原樣拷貝，兩者都是 v1；v2 同版規則由 C-21 的合成表覆蓋）。
2. **舊工具輸出 fixture**：用 base commit 的程式（舊 `score`／`table`／`compare`）對上述舊輸入實際跑一次，把輸出 bytes 存成 `tests/data/i101_pre_score_output.json`、`i101_pre_table_output.json`、`i101_pre_table_output.md`、`i101_pre_compare_output.json`、`i101_pre_compare_output.md`。fixture 由舊工具產生，不是手寫，也不是用新工具回推。輸入與輸出 fixture 用不同的檔名（`_input`／`_output`），避免同名覆蓋。
3. **測試方法**：同一份舊輸入，用新工具跑一次；只移除**已列舉的新增**，再以同一個 `render_json`／`render_md` 重新序列化，斷言 bytes 與舊 fixture 完全相同。允許的新增只有：
   - score：`metrics` 的三個新鍵、`missing` 的三筆新 `ci_jobs_missing`；人類摘要的 `missing fields` 數量 +3（若測試摘要文字）。
   - table：`rows[]` 三鍵、`summary` 三鍵＋三個 `_null_rows`、Markdown 兩欄（表頭、分隔列、每列、合計列）與（`_null_rows>0` 時）那行註記。
   - compare：三列新指標（位置在 `fix_prs_within_7d` 之後、`review_first_pass` 之前；舊輸入下必要證據缺，`delta` 為 `null` 且帶 `before_evidence_missing`／`after_evidence_missing`）與 Markdown 同位置三列。**測試以名稱移除**這三列後再序列化，bytes 與舊 fixture 相同；既有列的 bytes 不變，不得假設新列的位置。
4. **新輸入另外測**：含 `jobs` 的新快照／新報告，單獨用新 golden 釘住（`tests/data/n10b_weekly_table.*`、`docs/examples/*` 重產），**不用**它來證明舊輸出不變。C-16 另外斷言「同一份快照有 jobs 與刪掉 jobs，舊 metrics 值逐一相同」。
5. **鍵序以實測為準**：見 §4.0；測試不得假設新鍵或新列的位置，也不得用「字串尾端替換」當比對方法。
6. **向量**：`tests/vectors/*`（審查行）完全不動；本單不碰文法。

## 5. API 呼叫量、節流與增量（D-10～D-12、D-14）

### 5.1 端點

- 新端點：`GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=100`，每個 `(repo, run_id, run_attempt)` 在**單次 fetch 內**一次（分頁時多頁）。
- 既有 attempt metadata：`GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{k}`，仍只在 `k < run_attempt` 時呼叫（`fetch.py:644-660`）；jobs 呼叫**不取代**它，也不去重它。
- 沒有其他既有端點提供 job 的 `started_at`／`completed_at`：run 物件只有 run 層時間（含 queue 與 workflow 整體），不是 job 加總；`timing`／`billable` 欄位也不在目前的 run 回應裡。要 job 時間只能打 jobs 端點。

### 5.2 每次 fetch 的典型估算（不是上界）

以下「既有」不含分頁的額外頁；分頁每多一頁 +1。`jobs` 欄是**去重後的邏輯呼叫**（每次假設 1 頁）。

| 型態 | PR 數 | 每 PR run 數 | 每 run attempt | 既有（ticket 2＋每 PR 5＋attempt metadata） | jobs | 合計 | 增幅 |
|---|---|---|---|---|---|---|---|
| A 小 | 1 | 1 | 1 | 7 | 1 | 8 | +14% |
| B 典型 | 2 | 2 | 1 | 12 | 4 | 16 | +33% |
| C 有重跑 | 2 | 2 | 1.25（一個 2） | 13 | 5 | 18 | +38% |
| D 較大 | 3 | 3 | 1.33（各一個重跑） | 20 | 12 | 32 | +60% |
| E 極端 | 3 | 5 | 3 | 47 | 45 | 92 | +96% |

- 這張表只描述典型情境，**不是**每小時安全性的證明；上界見 §5.3。
- 既有＝ticket 的 timeline＋labels（2）＋每 PR 的 detail／comments／reviews／commits／runs（5）＋每個重跑的 attempt metadata（1）。典型情況每種分頁各 1 頁。
- 排程上限 20 票／repo／次（`max-tickets` 預設；`docs/periodic.md:279`、`.github/workflows/task-quality-report.yml:37-39`）。典型 B～D：20×16～32＝**每次 320～640 次呼叫**（含 jobs）。這個數字不能直接外推成「一天」或「一小時」的上界；下面用公式。

### 5.3 呼叫量的條件式上界（不宣稱每小時安全）

定義：

- `T_ticket`＝該票在單次 fetch 內**去重後**的 `(repo, run_id, run_attempt)` 數（§2.2；每個 attempt 恰好一次 jobs 邏輯呼叫）；`T_max`＝同一批 fetch 中各票 `T_ticket` 的最大值。
- `J_i`＝第 i 個 attempt 的 job 數；`P_i = max(1, ceil(J_i / 100))`＝該次 jobs 巡覽的頁數。
- `Q_ticket`＝該票 jobs 端點的 HTTP 執行次數（含分頁與重試）；`Q_total`＝一批 fetch 的總和。
- **分頁**：程式不另設頁數上限；`P_i` 由實際 job 數決定，超過 100 就多一頁。
- **重試上限**：每個邏輯呼叫最多重試 3 次（`execute_with_retry` 的 `max_retries=3`，`fetch.py:194-222`），即最多 4 次執行；每次重試前睡眠 ≤60 秒。
- **attempt 數上限**：`k` 迴圈的上界是 API 回報的 `run_attempt`（`fetch.py:644`），程式沒有另外的硬上限，也不會對同一個 attempt 無限迴圈；重跑次數是人的行為，不是本工具能限制的。一個 run 的 attempt 數（記為 `A`）只影響它自己貢獻的 `T_ticket`，不改變上界形式。

公式：

```
每票邏輯呼叫 ≤ T_ticket
每票頁面請求（含分頁）≤ Σ P_i
每票含重試的 HTTP 執行 ≤ 4 × Σ P_i

若每個 run 的 job 數 ≤ 256（GitHub matrix 的規劃假設，未在本 repo 實測）：
      P_i ≤ 3  →  Q_ticket ≤ 12 T_ticket
否則 12 T_ticket 不成立；只能用 4 × Σ P_i。
一批 N 票：Q_total = Σ Q_ticket ≤ 4 × Σ_tickets Σ_i P_i
           在 256 jobs／run 的假設下 ≤ 12 N T_max
```

`4 × Σ P_i` 對任何 `J_i` 都成立；`12 T_ticket` 是加上「每 run ≤256 jobs」的規劃假設後的**條件式**結果，不是無條件上界。

每小時的量＝該小時內發生的 fetch 批次 × 每批的 `Q_total`。fetch 次數由 workflow 觸發決定，不是由本工具限制：

- **排程**：一次 ≤20 票（N=20）。單批上界是 `4 × Σ P_i`；在 256 jobs／run 假設下是 `≤240 T_max`，`T_max=1` 時 jobs 邏輯呼叫 ≤240 次。這是單批的條件式算術，**不是每小時上界**。
- **手動 `workflow_dispatch`**：上限 256 票（N=256）；單批在 256 jobs／run 假設下 `≤3,072 T_max`。不提供固定票數建議；要不要分批由營運面決定，並先量 `gh api rate_limit`。
- **`issues: closed` 事件**：每次 1 票（N=1）→ `Q_ticket ≤ 4 × Σ P_i`；事件次數由關單頻率決定，一小時內可能很多次，這是既有行為的放大。
- **多 repo**：若每個 repo 用自己的 `GITHUB_TOKEN`，額度是各自的 1,000/hr（GitHub 文件；本 repo 未實測）；若用同一把共用 token，總量是各 repo 批次相加。是否落在假設額度內取決於當時的批次數、T 與 P，不由本單保證。本單**不加**跨進程節流；對策是錯開排程與降低 `max-tickets`。
- **總結**：呼叫量隨 T、P 線性；排程量與其他端點（含 `mcqweekly collect` 的 `--min-interval`／`--min-remaining`）的合計由營運面把關，本單不保證。

速率假設與失敗行為：

- `GITHUB_TOKEN` 的 1,000/hr 與工單假設的 5,000/hr 都可能，文件列兩種；上線後用 `gh api rate_limit` 量測（R-6）。
- 超額時：`execute_with_retry` 對 403／429 重試 3 次（每次睡 ≤60 秒），仍是限流就 `rate_limited`，**整張票失敗、不寫快照**（fail-closed）；排程的後續票照跑（`fail-fast: false`），結果是缺 artifact，不是低估的成本。這是可接受的失敗模式。

**可觀測量（C-28）**：fetch 內部以 `jobs_calls` 計數 `fetch_run_jobs` 的實際呼叫次數（cache miss；分頁與重試不重複計）；成功結束時在 stderr 印一行 `jobs calls: N`。這是本單唯一新增的可觀測量，不寫入快照、不改 stdout。

### 5.4 節流與既有防線（哪些保護 jobs、哪些不保護）

- **fetch 自己沒有 pacer**：單 process 循序呼叫，沒有 sleep、沒有 `rate_limit` 前置查詢；唯一的序列化是 workflow 的 ticket matrix `max-parallel: 1`（`.github/workflows/task-quality-report.yml:128`）與單票 `timeout-minutes: 20`（同檔 `:125`）。本單不新增 fetch 內 sleep／第二套 pacer：那會拖慢單票，且與 workflow 的序列化重複；要限流就調 `max-tickets`、錯開排程，或另開單。
- **`mcqweekly collect` 的 pacing**：`--min-interval`（預設 3 秒，所有 gh 呼叫間隔）、`--min-remaining`（預設 2500；列表前與每次下載前查 core remaining，低於就睡到 reset，最多暫停 3 次）、rate limit 立即中止（`docs/weekly-driver.md:39-41`、`src/mcqweekly/pacing.py:91-146`）。**它只保護 collect 的 artifact 列表與下載，不保護 `taskquality fetch` 的 jobs**；而且 collect 對 jobs 是 0 次呼叫，所以週報路徑（預設路徑）不受新端點影響。
- **`mcqweekly run` 的額度查詢**：每張**要即時抓取**的單之前查一次 core remaining（`run.py:160`）；重用快照的單不查也不呼叫。這是備援路徑的防線，不是 workflow 的。
- **`max-tickets`**：排程預設 20、上限 256（workflow `:37-39`、`periodic.md:279`），是現有最直接的總量槓桿。
- **結論**：不能用「一天約 N 次」證明安全；以 §5.3 的條件式公式溝通。呼叫量隨 T、P 線性；排程量、手動批次與多 repo 同時段的合計由營運面把關，本單不保證（R-2）。

### 5.5 增量：實際會與不會重打 jobs 的情形（D-10、D-14）

「已算過的 run 用快照不重打」分四層，第二版照實際程式寫清楚：

1. **算分層（0 次 jobs）**：`taskquality score`、`mcqweekly collect`、`mcq-report table`、`mcq-report compare` 都只讀快照／報告；同一批 job 只抓一次，之後重算 0 次 API。`collect` 用 artifact 裡的 snapshot 離線重算（`collect.py:336`、`:491`）。
2. **單次 fetch 內（去重）**：`fetch_snapshot` 的 `jobs_cache`（§2.2）保證每個 `(repo, run_id, run_attempt)` 至多一次 jobs 呼叫；同一個 run 出現在同票兩個 PR 時，第二個 PR 重用第一份。這是 PM 裁定的 fetch 層去重（高-2）。
3. **跨次 fetch（實際行為，依程式）**：
   - **已有 final artifact 的票：不重抓。** 排程的 `mcq-report select` 用未過期的 `--final--` artifact 建立 `finals`，命中就放進 `skipped_final`、不排入 matrix（`selection.py:65-81`、`:128-130`），所以不會有 fetch、也不會有 jobs 呼叫。final 的判定是 `names.is_final`（滿 `settle-days`、報告 `status` 不是 `in_progress`、`missing` 沒有 `ci_incomplete`；`names.py:56-62`）。
   - **只有 prov（或沒有 artifact）的票：會重抓。** prov 不是 final，下一次排程仍會選到；fetch 是全新 process，沒有舊快照輸入，**所有端點（含 jobs）重新打**。`issues: closed` 事件與手動 `workflow_dispatch` 也不套 final 檢查（`selection.py:109-115`、`:147-155`），各會再抓一次。
   - **備援 `mcqweekly run`：預設重用快照。** `<work>/snapshots/<name>.json` 存在且驗證通過、且沒有 `--refetch` 就重用（`run.py:150-152`），**0 次 jobs**；`--refetch` 才全部重抓。
   - **週報 `mcqweekly collect`：0 次 jobs。** 它只列／下載 artifact（以 id 快取；`collect.py:383-412`），下載的是 workflow 已產生的快照；final 優先的 artifact 選擇（`docs/weekly-driver.md:25`）代表同一張票不會再抓。
   - **沒有**跨次「只重用已完成 attempt 的 jobs」：一個 prov 快照即使包含已完成的 attempt，下一次 fetch 仍會重打。這是 P-1，本單不做。
4. **P-1 的介面（後續單，不在本單）**：workflow 下載前一版 artifact、把 snapshot 路徑傳給 `fetch`；新增 `taskquality fetch --reuse-snapshot PATH`：只重用 `(repo, run_id, run_attempt)` 已存在且 `status == "completed"` 的 `jobs`；未完成、缺鍵、ticket 不符者照抓（ticket 不符要忽略或報錯由該單定）。本單不改 CLI、不改 workflow；先上線量測再決定是否開單。

**給 MCC 說明用的一句話**：「同一張票已有 final artifact 後，排程就不再 fetch（因此不再打 jobs）；只有 prov 或沒有 artifact 的票會重抓，重抓時 jobs 會再打一次；週報 `collect` 本身對 jobs 是 0 次呼叫。同一次 fetch 內每個 attempt 只打一次；跨次重用已完成 attempt 的 jobs 列後續單（P-1），本單不做。」

### 5.6 失敗語義與診斷（中-8）

jobs 是分頁端點：任何一個 `gh` 子行程非 0、JSON 壞、頁形狀不是 `{"jobs":[...]}`、job id 重複 → `incomplete_pagination`；訊息只保證含 `run_id`、`attempt`（`gh api --paginate` 對整次巡覽只有單一結束狀態，**拿不到失敗頁碼**，不承諾頁碼）。單一 job 缺 `id`／`status` 或型別錯 → `gh_failed`。

任何失敗都**整張快照不寫**（原子寫入：`fetch.py:705-723` 先寫 tmp、fsync、`os.replace`；舊 `--out` 不會被覆蓋）。不採「跳過壞的 job、存部分資料」：成本是加總，少一個 job 就是少算，且快照沒有 warning 欄位可以表達「這張快照不完整」。寧可整張票這次失敗、下次重抓，也不要產出低估的成本。

## 6. 模組、介面、依賴與 SOLID

### 6.1 模組切割

| 模組 | 職責 | 不做什麼 |
|---|---|---|
| `taskquality.fetch` | 打 GitHub API、抓 job 四欄與 `total_count`、排序／去重（含單次 fetch 的 jobs 共用表）、寫快照、回報 jobs 呼叫數（stderr） | 不算秒數、不決定 incomplete、不套 `ci_workflows`。 |
| `taskquality.formats` | 快照形狀驗證（`jobs`／`jobs_total_count` 選填、`parse_job_time`） | 不做時間加總、不判斷 job 是否可算、不判斷 event。 |
| `taskquality.score` | 從快照算三個新指標、去重／衝突判定、run 層未知與 `total_count` 交叉檢查、組 `missing`、輸出報告 | 不打 API、不讀 artifact、不格式化週表。 |
| `mcqreport.table` | 把報告 metrics 抄進週表、summary、Markdown | 不重算 CI 指標、不讀快照。 |
| `mcqreport.compare` | 比對兩張週表的 summary、以必要證據與覆蓋率抑制新欄 delta | 不重算、不驗證 rows 的新鍵（可選）。 |
| `mcqweekly.collect` | 離線重算（既有） | 不新增 jobs 呼叫；不因新欄改流程。 |

### 6.2 介面（模組內，非 CLI）

- `fetch.py` 的 `fetch_snapshot`：在進入 PR 迴圈前建立 `jobs_cache: dict[tuple[str, int, int], tuple[list[dict], int | None]]`（鍵 `(pr_repo.lower(), run_id, run_attempt)`；值是 `(jobs, jobs_total_count)`），供所有 PR 共用；函式簽名與 CLI 參數不變（沒有跨次重用，P-1 不在本單）。另建 `jobs_calls = 0`，每次實際呼叫 `fetch_run_jobs` 加 1，成功結束時 stderr 印 `jobs calls: N`（C-28）。
- `fetch.py` 新增內部 helper：`fetch_run_jobs(pr_repo, run_id, attempt, runner, sleeper, time_func) -> tuple[list[dict], int | None]`
  - 回傳 `(jobs, jobs_total_count)`：`jobs` 是每個 job 的四鍵 dict，已按 id 排序、已去重；`jobs_total_count` 是各頁 `total_count` 的最大值，沒有可用值時 `None`。
  - 不把 `id` 放進回傳的 job；失敗丟 `ToolError`。
  - 由 `fetch_snapshot` 先查 `jobs_cache`，未命中才呼叫並寫回。
- `fetch.py` 新增 `parse_paginated_pages(raw) -> list[Any]`：依序解出串接的頂層 JSON 值（不攤平、不過濾）；`parse_paginated_json` 改用它實作，對每個值套舊規則（list → extend、dict 有 `workflow_runs` → extend、其餘 append），輸出與舊版完全相同（comments／reviews／commits／runs 的測試釘住）。`fetch_run_jobs` 只走 pages 版本，逐頁讀 `total_count` 與 `jobs`，非物件的頁 → `incomplete_pagination`。
- `formats.validate_snapshot`：既有簽名不變；`jobs` 與 `jobs_total_count` 的驗證在原本的 `ci_run` 迴圈內；新增 `parse_job_time`（接受整秒與小數秒，截到整秒）。
- `score.py` 內部：`ci_cost_metrics(prs) -> tuple[int | None, int | None, int | None, bool]`
  - 輸入是 ticket 的 PR 清單（`score_ticket` 已有的 `ticket_prs_raw` 或其等價資料）；回傳三欄與「是否未知」；不修改輸入。
  - 內部先依 §3.1 以 `(repo.lower(), run_id, run_attempt)` 去重、判定混合／衝突，再依 §3.2／§3.3 加總（含 `jobs_total_count` 交叉檢查）；event／status 的 fail-closed 都在這裡，不散到 `table`。
  - `score_ticket` 在 metrics 組好後呼叫一次，將結果放進三鍵；若未知，把 `metric_missing` 的三個鍵各設為 `["ci_jobs_missing"]`，由既有的 missing 組裝產生三筆 `metrics.ci_*`。
- `table.py`：`COUNT_FIELDS`、`METRIC_FIELDS` 陣列尾端加三鍵；`_row` 以 `_number_or_none` 正規化；`render_md` 尾端加兩欄與註記行。
- `compare.py`：`COUNT_KEYS` 維持十欄；新增 `OPTIONAL_COUNT_KEYS`（三鍵）與 `ALL_COUNT_KEYS`，輸出先走 `ALL_COUNT_KEYS`（前十欄 `_count_metric`、後三欄 `_cost_metric`），之後接既有 ratio／dist／flags；`_check_table` 對 optional 三鍵各自做型別檢查（缺或 `null` 允許、不再要求成對；其他型別才 `bad_table`）。新增 `_cost_metric(name, before, after, b_summary, a_summary)`：先檢查 §4.4 的四值必要證據，缺→`delta: null`＋`<side>_evidence_missing`；齊全才看 `_null_rows`／`ci_jobs_incomplete`，否則 `delta = after − before`；回傳物件含 `delta` 鍵，`delta_reason` 只在抑制時出現。`_md_row` 先看 `delta_reason`。既有十欄路徑不動。

### 6.3 依賴方向

```
fetch ─→ formats
score ─→ formats, conventions
mcqreport.table ─→ mcqreport.common（不 import taskquality）
mcqreport.compare ─→ mcqreport.common（不 import taskquality）
mcqweekly.collect ─→ taskquality.formats, taskquality.score（既有）
```

沒有新邊、沒有環。`table.py` 仍不 import taskquality；新指標的定義在 `score.py`，`table.py` 只搬數值。`compare.py` 只比 summary，不 import score。`collect` 的重算路徑不變。`fetch` 的 jobs 共用表是函式內狀態，不跨模組。

### 6.4 SOLID 與該層級檢查

| 原則 | 結果 | 說明 |
|---|---|---|
| SRP | 符合 | fetch 只取資料、score 只算、table 只格式化；run 層未知、`total_count` 交叉檢查與事件判定集中在 `score.ci_cost_metrics`。 |
| OCP | 符合 | 加鍵、不改既有鍵；舊讀者忽略未知鍵，新讀者把缺鍵視為 null。compare 只對三個新欄加必要證據與抑制，既有十欄路徑不動。 |
| LSP | 不適用／符合 | 沒有子型別替換；資料契約的「舊快照」是較弱的輸入，新 score 以 null 表達未知，不假裝完整。 |
| ISP | 符合 | job 只存四欄，不快照整個 GitHub job 物件；table 的 rows 只多三個數值。 |
| DIP | 符合 | fetch 的 runner／sleeper／time 已注入；score／table／compare 是純函式；新邏輯沒有直接呼叫 subprocess 或時鐘。 |
| DRY | 符合 | 秒數、計費、去重、run 層未知只在 `score.py` 一處定義；table／compare 不重算。jobs 去重只在 fetch 的共用表一處。 |
| KISS | 符合 | 不加 schema 版號、不加跨次快取、不加新 CLI；用既有 metrics→rows→summary 管線。compare 的抑制用既有 summary 欄位判斷，不新增快照欄。 |

## 7. 被捨棄的方案

1. **fetch 期算好彙總欄**：`collect` 無法離線重算；無法同時保留秒與計費分鐘；無法稽核未完成 job。否決（§2.4）。
2. **只存 run 層時間**（`run_started_at`／`updated_at`）：含 queue／workflow 整體，不是 job 加總；也不能給每 job 進位。否決。
3. **不進快照，table 直接從 GitHub 抓**：table 是純函式、不連網；且會重複抓、破壞 `collect` 的離線模型。否決。
4. **新頂層 `ci_jobs[]`**：要另外關聯 run／PR，還要處理 event；放在 `ci_runs[]` 內最自然。否決。
5. **升 snapshot／report／table 版號**：additive 加鍵、舊值不變；升版會讓舊工具／MCC 的 {1,2} 驗證拒收，換不到東西。否決（§4.5）。
6. **所有 job 只要有一個未完成就整欄 null**：MCC 明確要求可算的照算＋`ci_jobs_incomplete`；整欄 null 會讓大部分進行中的票失去成本資訊。否決（D-3）。
7. **只算 `ci_workflows` 設定的 workflow**：成本是該票所有 PR run；`ci_workflows` 是 `ci_first_green` 的口徑。否決（D-4）。
8. **在 fetch 內加第二套 pacing／sleep**：workflow 已 `max-parallel: 1`，單 process 循序；再加 sleep 只會拖慢，且與 collect 的 pacer 重複。否決（§5.4）。
9. **跨次 fetch 快取（本單做）**：需要 workflow 下載舊 artifact 並改 CLI；介面與測試量另計。PM 裁定不做，列後續 P-1（已定；§5.5）。
10. **Markdown 只放一欄**：MCC 要兩個欄位；只放一個會讓另一個只能看 JSON。P-3 已定兩欄。
11. **compare 不納入新欄**：compare 的職責是鏡射 summary；不納入會讓新欄無法看前後差。納入，但設為可選。否決不納入。
12. **`ci_jobs_total`**：工單沒要求；`ci_jobs_incomplete` 已足以表達下界。先不加，避免欄位膨脹。
13. **未知 event 當 PR（第一版做法）**：會把 push 成本錯歸、或把未知當已知。PM 裁定 fail-closed：只有 `event == "pull_request"` 才算，未知讓 run 計 1（D-16）。
14. **重複 run 取排序第一筆（第一版做法）**：一筆空或過時時會掩蓋未知。PM 裁定：不同／有缺就三欄 null＋`ci_jobs_missing`（D-17）。
15. **compare 用同版號當完整性保證（第一版做法）**：同版只代表形狀相同；覆蓋率由 `_null_rows`／`ci_jobs_incomplete` 判斷（D-15）。
16. **把 256 jobs／run 當程式硬上限**：那是 GitHub 的 matrix 限制，不是本工具的契約；程式不因超過 256 就拒絕，只會多分頁。估算用它，程式不驗它。
17. **`completed`＋`jobs: []` 一律當未知**：會讓正常無 job 的 run 全變 null，失去可比性；PM 裁定維持 0，但明寫假設並用 `total_count` 交叉檢查（第三輪高-1）。否決極端解。

## 8. 風險與已定事項

| 編號 | 風險／未決 | 影響 | 處理／決定者 |
|---|---|---|---|
| R-1 | 快照變大 | artifact 上限 32 MiB；估計每 job 約 100 bytes，典型 +幾 KB～20 KB | 可接受；若遇到超大矩陣，先看 artifact 大小再談壓縮。 |
| R-2 | API 量增加 | 典型 +33%～60%（估算，不是上界）；手動 256 票的單批 jobs 呼叫在 256 jobs／run 假設下 ≤3,072·T_max，這不是每小時上界；多 repo 同時段會相加 | 呼叫量隨 T、P 線性；排程與其他端點（含 collect pacing／min-remaining）的合計由營運面把關，本單不保證；上線後量 `rate_limit`；本單不加跨進程節流。PM 決定是否另開節流單。 |
| R-3 | 舊 artifact 的 CI 欄 null | 歷史週表的 CI 總計只含新 artifact；summary 0 可能被誤讀 | `_null_rows`＋Markdown 註記；文件寫明；compare 抑制 delta。 |
| R-4 | prov artifact 少算之後的 attempt；final 可能在 job 未完成時就成立 | 週報若只看到 prov（或 final 時仍有未完成 job），成本是下界 | `ci_jobs_incomplete` 顯示下界；`is_final` 的條件（`names.py:56-62`）本單不改；若 MCC 要 final 必須代表 job 完整，另開單改 `is_final`／artifact 命名（需 PM 與 MCC 決定）。 |
| R-5 | jobs 端點失敗／run 被刪 | 整張票 fetch 失敗，該票當次沒有新 artifact | fail closed（§5.6）；下次排程重試。可接受，因為錯的成本比缺的成本更糟。 |
| R-6 | GITHUB_TOKEN 的 1,000/hr vs 工單的 5,000/hr | 估法不同，可能高估或低估 | 文件列兩種假設；上線後用 `gh api rate_limit` 量測（未驗）。 |
| R-7 | skipped job 的 time 欄位實際形狀 | 若 skipped 也有時間，我們仍以 conclusion 判 0（MCC 假設，待核實） | 以 conclusion 為準；合成測試釘住；PM 會與 MCC 核實。 |
| R-8 | 同一 run 出現在兩 PR | 不去重會雙倍成本 | 單次 fetch 以 `(repo, run_id, run_attempt)` 去重（D-14）；score 用同一身份去重；不同／有缺→null（D-17）。 |
| R-9 | Markdown 變寬 | 13 欄，閱讀負擔 | 兩欄放最後；文件說明；P-3 已定保留兩欄。 |
| R-10 | 同一 `run_id` 在不同 repo 出現 | 它們是不同 repo 的 run；若仍視為同一組會錯判衝突或少算 | 身份含 repo：不進同一組、各自算；內容相同也不去重、內容不同也不是衝突（§3.1；C-13／C-24）。 |
| R-11 | 未知 event 讓成本變 0＋incomplete=1 | 讀者可能只看秒數 | 文件與 Markdown 的「未完成」提示；`ci_jobs_incomplete` 是必要讀數。 |
| R-12 | `completed`＋`jobs: []` 的假設；run metadata 與 jobs 請求之間有競態，API 也可能偶爾不一致 | 沒有 `total_count` 時可能低估 | 有 `jobs_total_count > len(jobs)` 時以差額加計（至少 1）；缺 `total_count` 時維持 0 並在文件寫明假設（§3.3）。 |
| R-13 | fetch 缺 `event` 時既有預設 `pull_request`（`fetch.py:654`、`:665`），本單不改 | 快照事後無法辨認 event 是原始或預設；未知 event 的 fail-closed 只保護手寫／拼接快照 | 已知限制（§3.1、§11）；要改 fetch 的預設另開單。 |

## 9. PR 切分、檔案清單與完成判準（D-9）

### 9.1 切分、順序與各階段行為

**兩個 PR，順序固定：先 PR-1，後 PR-2。** PR-2 依賴 PR-1：範例要用新 `score` 產生的報告（含三個新 metrics）重產；PR-2 的 compare 舊表測試也要用 PR-1 的新 score 產生「重算後」的表。PR-2 不合併在 PR-1 之前；若 PR-1 被 revert，先 revert PR-2。兩個 PR 都不升 `tool_version`；release PR（P-2：0.9.0）在兩者之後。

- **PR-1：快照＋指標＋核心文件＋測試**
  - `fetch` 抓 jobs、單次 fetch 去重、`formats` 驗證（含 `jobs_total_count`／小數秒）、`score` 算三指標／run 層未知與 `total_count` 交叉檢查／去重衝突／`ci_jobs_missing`；fetch 成功時 stderr 印 jobs 呼叫數。
  - `docs/taskquality.md` 快照／指標／API 段（含 `completed` 空 jobs 的假設與 `total_count` 交叉檢查）；`docs/periodic.md` 的 API 呼叫量條件式上界與營運面把關（不寫固定票數）。
  - 測試：C-1～C-16、C-23～C-26、C-28；`tests/test_fetch.py`、`tests/test_taskquality.py`、`tests/data/n10a_baseline_*`（新鍵與 missing 數）、`tests/data/i101_pre_score_output.json`（舊工具 fixture）。
  - **單獨合併後 main 的行為**：新 fetch 寫 `jobs`／`jobs_total_count`；新 score 的報告多三鍵與（舊快照時）三筆 `ci_jobs_missing`；舊 `table`／`compare` 忽略新 metrics，週表與 compare 輸出與合併前**位元組相同**（在舊輸入上）；`collect` 重算可用，週表不變。所有既有功能不變，**不會更糟**。
- **PR-2：週表／compare＋文件＋範例＋測試**
  - `table` rows／summary／Markdown、`compare` 計數欄＋`delta_reason`。
  - `docs/weekly-table.md`、`docs/weekly-compare.md`、`docs/examples/weekly-table/*`、`docs/examples/weekly-compare/*`、`tests/data/n10b_weekly_table.*`、`tests/data/i101_pre_table_input.json`、`tests/data/i101_pre_table_output.*`、`tests/data/i101_pre_compare_before.json`、`tests/data/i101_pre_compare_after.json`、`tests/data/i101_pre_compare_output.*`。
  - 測試：C-17～C-22、C-27；`tests/test_n10b_weekly_table.py`、`tests/test_n10d_compare.py`、`tests/test_compare_examples.py`、`tests/test_table_examples.py`、`tests/test_weekly_collect.py`。
  - **單獨合併後 main 的行為**：週表出現新三鍵與兩欄；舊報告的列為 null；compare 多三列（舊表 null）；舊表比較不 `bad_table`。**不會更糟**。
- **Release PR（P-2 已定 0.9.0；PM 安排）**：三個套件版號與 `README` release note；重產所有嵌 `tool_version` 的範例與測試。依 #93 慣例，不把 release 混進 PR-1／PR-2。
- **Fallback（只有 PM 同意才用）**：單一 PR、兩個 commits（快照＋指標 → 週表＋範例），commit 順序與上述相同；仍不升 `tool_version`。

**各階段完整測試清單**：PR-1 合併前跑整套 `pytest`，且 C-1～C-16、C-23～C-26、C-28 全過；PR-2 合併前再跑整套，且 C-17～C-22、C-27 全過（不能只跑新增檔）。PR-1 的測試不得依賴 PR-2 的欄位；PR-2 的測試可以依賴 PR-1 的 metrics。

### 9.2 檔案清單

**PR-1**

- `src/taskquality/fetch.py`（jobs 抓取、分頁解析 `parse_paginated_pages`、排序／去重、fetch 層共用表、`jobs_total_count`、jobs 呼叫數回報）
- `src/taskquality/formats.py`（`jobs`／`jobs_total_count` 選填驗證、`parse_job_time`）
- `src/taskquality/score.py`（三指標、run 層未知、`total_count` 交叉檢查、event fail-closed、去重衝突、`ci_jobs_missing`）
- `docs/taskquality.md`（快照 `jobs`／`jobs_total_count` 欄位、指標定義、`completed` 空 jobs 的假設、run 層 1 的延伸、API jobs 端點、`ci_jobs_missing`、與 `ci_first_green` 的差別）
- `docs/periodic.md`（API 呼叫量條件式上界與營運面把關一句；不新增流程）
- `tests/test_fetch.py`
- `tests/test_taskquality.py`
- `tests/data/n10a_baseline_absent_json.txt`、`n10a_baseline_null_json.txt`、`n10a_baseline_absent_summary.txt`、`n10a_baseline_null_summary.txt`（分數 golden；新鍵與 missing 數）
- `tests/data/i101_pre_score_input.json`、`tests/data/i101_pre_score_output.json`（舊輸入與舊工具輸出 fixture，base commit 產生）

**PR-2**

- `src/mcqreport/table.py`（`COUNT_FIELDS`／`METRIC_FIELDS`／`_row`／`render_md`）
- `src/mcqreport/compare.py`（`COUNT_KEYS`／`OPTIONAL_COUNT_KEYS`／`ALL_COUNT_KEYS`／`_check_table`／`_cost_metric`／`_md_row`）
- `docs/weekly-table.md`（§1.2、§1.3、§1.5、§1a；run 層口徑與不跨票去重）
- `docs/weekly-compare.md`（計數欄清單、十欄必需→十欄必需＋三欄可選、`delta_reason`、必要證據與覆蓋率）
- `docs/examples/weekly-table/table.json`、`table.md`、`table-small.json`、`table-small.md`、`README.md`
- `docs/examples/weekly-compare/compare.json`、`compare.md`、`compare-small.json`、`compare-small.md`
- `tests/weekly_table_examples.py`（合成 snapshot 加 jobs；至少一列舊快照無 jobs）
- `tests/test_table_examples.py`（若 top-level／summary 斷言需更新）
- `tests/data/n10b_weekly_table.json`、`tests/data/n10b_weekly_table.md`
- `tests/data/i101_pre_table_input.json`、`tests/data/i101_pre_table_output.json`、`tests/data/i101_pre_table_output.md`、`tests/data/i101_pre_compare_before.json`、`tests/data/i101_pre_compare_after.json`、`tests/data/i101_pre_compare_output.json`、`tests/data/i101_pre_compare_output.md`（舊輸入與舊工具輸出 fixture，base commit 產生）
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

- C-1～C-28 全過；`pytest` 全綠；PR-1 與 PR-2 各自合併後綠（不把測試留到最後）；PR-2 在 PR-1 之後。
- 合成資料涵蓋：多 job、多 attempt、未完成 run（空／非空 jobs）、`total_count` 矛盾、小數秒、skipped 帶時間、取消／neutral、零秒、反轉、舊快照、混合、同 run 衝突、未知 event、無 CI、event 過濾、workflow 過濾、去重、多頁、重複 id、多 repo（含同 `run_id` 跨 repo）、Markdown、compare 必要證據與覆蓋率、舊輸出位元組、jobs 呼叫數回報。
- 週表 JSON 與 Markdown 都出現新欄；`docs/examples/weekly-table` 重產並釘住；舊 11 欄的 cell 不變；compare 範例重產；舊輸出的 fixture 比對通過（C-26／C-27）。
- `docs/taskquality.md`、`weekly-table.md`、`weekly-compare.md`、`periodic.md` 與契約一致；`ci_jobs_missing`、run 層 1、`total_count` 交叉檢查與假設、`delta_reason` 與必要證據都有文件；文件寫明「估計不是帳單」。
- 沒有任何真實 repo 名稱／單號／憑證進設計、文件或範例；沒有呼叫真的 GitHub API。
- 版號：snapshot 1、report 2、table 2、compare 輸出 1 不變；`tool_version` 在 PR-1／PR-2 不動；release note 草稿已寫（§9.4），release 版號 **0.9.0**。
- 非作者審查（PM）與 CI 綠；12-04 前完成。若來不及，PR-1 優先，PR-2 可延到 12-05 但需 PM 同意（issue 允許切小）。

### 9.4 release note 草稿（0.9.0；P-2 已定）

> **0.9.0：每票 CI runner 時間**
>
> - `taskquality-report` 的 `metrics` 新增 `ci_runner_seconds`（整數秒）、`ci_billable_minutes`（每 job 進位到分鐘再加總）、`ci_jobs_incomplete`（整數，0＝完整；未完成／未知 event 的 run 本身也計 1，`jobs_total_count` 與 jobs 數矛盾時以差額計，表示尚有未知 job）；`mcq-weekly-table` 的 `rows`／`summary` 同步新增，Markdown 末尾多 `CI 秒`／`CI 計費分` 兩欄。
> - **沒有升任何 `schema_version`**：snapshot 1、report 2、table 2、compare 1。新舊工具可互讀；舊快照／舊報告沒有 job 資料時，三欄是 `null`（週表 `_null_rows` 會顯示），不是 0。
> - 成本口徑：該票所有 PR 的 `event=pull_request`、所有 attempt、所有 workflow、所有 job 的 `completed_at − started_at`（小數秒先截整秒）；`ci_workflows` 只影響 `ci_first_green`，不影響成本。未完成／缺時間的 job 排除並計入 `ci_jobs_incomplete`；`completed` 空 jobs 視為 0 是明寫的假設，若 `total_count` 更大則以差額計。`ci_billable_minutes` 不乘 runner 倍率，也不是 GitHub 帳單金額（是估計）。
> - 同一次 fetch 內每個 attempt 的 jobs 只打一次（跨 PR 去重；同 `run_id` 跨 repo 是不同 run）。排程對已有 final artifact 的票不再 fetch；prov／無 artifact 會重抓。`mcqweekly collect` 對 jobs 仍是 0 次 API（重用 artifact 快照）。
> - `mcq-report compare` 多三列計數；舊週表沒有這三欄時 before／after／delta 為 `null` 並附 `delta_reason` 的 `before/after_evidence_missing`，不拒絕；必要證據齊全但覆蓋率不全時 delta 為 `null` 並附既有 reason。
> - 下游若 pin 本 repo 的週表範例或向量，請改 pin 0.9.0 的 tag；用 `main` 會立刻看到新欄。

## 10. 測試契約（C-1～C-28；實作報告逐條對測試名）

以下「輸入→輸出」都是合成資料；測試檔為建議位置，實作可改名但要在報告對照。每條都標了 PR 階段；PR-1 的測試不得依賴 PR-2 的欄位。

### PR-1（C-1～C-16、C-23～C-26、C-28）

- **C-1（快照寫入 job 四欄與 `jobs_total_count`）**：一個 attempt 1 的 run，jobs 頁回兩個 job（120 秒 success、61 秒 failure），`total_count: 2`。`fetch` 寫出的 `ci_runs[0].jobs` 有兩筆，每筆**只有** `status`、`conclusion`、`started_at`、`completed_at`；沒有 `id`、`name`、`runner_*`、`labels`、`steps`；`ci_runs[0].jobs_total_count == 2`；沒有 `total_count` 的回應則不寫這個鍵；`schema_version` 仍 1；快照頂層鍵不變。測試：`test_i101_snapshot_jobs_shape`（`tests/test_fetch.py`）。
- **C-2（單次 fetch 去重、每筆 attempt 對應與呼叫計數）**：fake runner 計數。輸入一票兩個 PR，共用同一個 run（`run_id=9001`、attempt 1）→ jobs 端點只被呼叫 1 次；兩個 PR 的 `ci_runs` 都帶相同的 `jobs`。另加一票的兩個 PR 分屬 `acme/widgets` 與 `acme/gadgets`、`run_id` 相同 → jobs 被呼叫 2 次（鍵含 repo），不互相重用，且兩份 jobs 內容不同時各自進對應 repo 的 `ci_runs`（不是同一份）。run B 有 attempt 3 → 快照有三筆 `ci_run`（attempt 1／2／3），**每筆以自己的 `(repo, run_id, run_attempt)` 拿到對應 attempt 的 jobs**（用不同秒數或 job 數區分，斷言三筆的 jobs 各自正確，不只計呼叫數）；jobs 呼叫 3 次，attempt metadata 仍只被呼叫 k=1,2 各一次。同一個 run B 出現在兩個 PR 時，attempt metadata 會被呼叫兩次（既有行為未改，測試要釘住）。多頁（兩頁）時 `gh` invocation 仍是 1 次、兩頁 jobs 全部進同一筆快照。**跨次沒有快取**：連續呼叫 `fetch_snapshot` 兩次（同一個 fake runner）→ jobs 呼叫次數相加（第二次不重用第一次的結果）。測試：`test_i101_jobs_calls_deduped_per_fetch`、`test_i101_jobs_multirepo_and_repeat_fetch`、`test_i101_jobs_per_expanded_attempt`。
- **C-3（分頁、重複 id 與原子性）**：jobs 兩頁（2 筆＋1 筆）→ 三筆都進快照；兩頁 `total_count` 不一致（例如 3 與 4）時 `jobs_total_count` 取最大值 4，jobs 陣列仍以 id 去重。同一 job id 出現在兩頁 → `incomplete_pagination`，`--out` 不存在（或舊檔 bytes 不變）。第二頁非 0／JSON 壞／頁物件沒有 `jobs` 陣列 → `incomplete_pagination`；訊息含 `run_id`、`attempt`（頁碼可有可無，不得斷言有頁碼）。測試：`test_i101_jobs_pagination`、`test_i101_jobs_pagination_failure_is_atomic`。
- **C-4（位元組決定性）**：同一組 API 資料，jobs 頁與 job 順序反轉，跑兩次 `fetch` → 兩份快照 bytes 相同（jobs 按 id 排序、`render_json` 鍵排序）。測試：`test_i101_snapshot_deterministic_with_jobs`。
- **C-5（快照驗證）**：`validate_snapshot` 接受（a）沒有 `jobs` 的舊快照、（b）`jobs: []`、（c）四欄齊全／conclusion null／時間 null 的 job、（d）小數秒時間（`2030-01-02T04:41:10.999Z`）、（e）`jobs_total_count` 為非負整數或缺少；拒絕 `jobs: {}`、job 不是 object、`status` 缺或非字串、`conclusion` 是數字、時間格式錯（`bad_time`）、`jobs_total_count` 為負數／bool／字串（`snapshot_bad_shape`）；多餘的 job 鍵不拒絕；`event` 缺或任意字串／非字串不拒絕。測試：`test_i101_validate_jobs_optional`／`test_i101_validate_jobs_bad_shape`。
- **C-6（基本加總）**：向量 A（120＋61＋30 秒、跨 2 PR／3 run）→ `ci_runner_seconds=211`、`ci_billable_minutes=5`、`ci_jobs_incomplete=0`；`clean` 與其他 metrics 不變。測試：`test_i101_cost_basic`。
- **C-7（每 job 進位）**：向量 B（兩個 30 秒 job）→ 秒 60、分鐘 2（不是 1）。測試：`test_i101_billable_per_job_ceiling`。
- **C-8（job 未完成、零秒、小數秒與取消／neutral）**：向量 C → 秒 60、分鐘 1、incomplete 4；四種不可算情形（queued、缺 started_at、缺 completed_at、時間反轉）各加 1；不是 null。零秒 job（`completed_at == started_at`）→ 0 秒、0 分鐘、incomplete 0。**小數秒**：`…:10.999Z` → `…:11.001Z` 得 1 秒、1 分鐘（先截成 10→11）；`…:10.900Z` → `…:10.100Z` 得 0 秒、0 分鐘（10→10，不是直接相減的 0.8 秒）；incomplete 0。`cancelled` 與 `neutral` 且時間完整 → 照算（例：45s＋75s → 120s、2 分鐘）。測試：`test_i101_incomplete_jobs_counted`、`test_i101_zero_and_cancelled_jobs_counted`、`test_i101_fractional_seconds_truncated`。
- **C-9（skipped）**：向量 D → skipped 不計秒／分鐘／incomplete；10 秒 job 照算。**skipped 帶完整時間**（例：90 秒）仍為 0（MCC 假設；文件標明待 MCC 核實）；skipped 時間 null 也 0。測試：`test_i101_skipped_job_is_zero_not_incomplete`。
- **C-10（無 CI）**：PR 的 `ci_runs: []`（或 ticket 沒有 PR）→ 0／0／0，`missing` 沒有 `ci_jobs_missing`。測試：`test_i101_no_ci_is_zero`。
- **C-11（舊快照）**：有 `event:"pull_request"` 的 run、沒有 `jobs` → 三欄 `null`；`missing` 有三筆 `metrics.ci_*: ci_jobs_missing`。週表列的行為由 C-17（舊報告缺鍵→`null`）與 C-21（compare 覆蓋率）驗，不在 PR-1 重複。測試：`test_i101_old_snapshot_null_and_missing`。
- **C-12（混合快照）**：一票的兩個 PR run，一個有 `jobs`、一個沒有 → 三欄 `null`（不是部分加總）。若缺 `jobs` 的是已知 `push` run、而唯一 PR run 有 jobs → 照算，不是混合（C-14 的對照）。測試：`test_i101_mixed_snapshot_is_unknown`。
- **C-13（同 repo 去重與跨 repo 不去重）**：同一 `(repo, run_id, run_attempt)` 出現在同票兩個 PR，jobs 100 秒、內容相同（第二份 jobs 反序）→ 秒 100（不是 200）；incomplete 也只算一次。**跨 repo 同 `run_id`、內容相同**（`acme/widgets` 與 `acme/gadgets` 各 100 秒）→ 兩筆都算＝200 秒（不是 100 秒），incomplete 0；不進同一組、不視為衝突。測試：`test_i101_same_run_in_two_prs_counted_once`、`test_i101_same_run_id_across_repos_counted_twice`。
- **C-14（已知非 PR event 排除）**：`event:"push"` 的 100 秒 run＋`event:"pull_request"` 的 10 秒 run → 秒 10、分鐘 1、incomplete 0；push 不加 incomplete。測試：`test_i101_non_pr_event_excluded`。
- **C-15（workflow 與 ci_first_green 分離）**：向量 J → 成本含 `docs` 的 attempt 2 20 秒，總 30；`ci_first_green` 只看 `ci` attempt 1，值與沒有 `docs` run 時相同；`ci_workflows` 不改成本。測試：`test_i101_cost_ignores_ci_workflows_filter`。
- **C-16（報告形狀、版號與舊值）**：報告頂層鍵集合、`prs[]` 鍵集合不變；`metrics` 正好多三個鍵；`schema_version==2`；序列化後新鍵位置如 §4.0（不是尾端）；`missing` 的 `missing fields` 數 +3 且新條目按 `(field, reason)` 排序。同一份快照在「有 jobs」與「把 jobs 刪掉」下，舊 metrics 值逐一相同（只有新三鍵與三筆 missing 不同）。測試：`test_i101_report_shape_and_old_values`、`test_i101_report_key_order`。
- **C-23（未完成 run、`total_count` 矛盾與空 jobs）**：向量 L（`queued`＋`jobs: []`）→ 0／0／1；向量 M（`in_progress`＋30s job＋queued job）→ 30／1／2；**`queued` 且有 1 個 20s completed job** → 20／1／1（job 照算、run 未完成 +1）；**`in_progress`＋`jobs: []`** → 0／0／1；`completed`＋`jobs: []`（向量 P）→ 0／0／0（假設）；`completed`＋正常 job → run 不加 1。**`total_count` 矛盾**：`completed`、`jobs_total_count: 3`、`jobs` 2 筆（60s＋30s）→ 90／2／1（差額 3−2）；`completed`、`jobs_total_count: 5`、`jobs` 2 筆 → 90／2／3（取差額，至少 1）；`total_count` 缺＋`jobs: []` → 0／0／0（不做交叉檢查）；`total_count == len(jobs)` → 不加。測試：`test_i101_incomplete_run_counts_one`、`test_i101_total_count_mismatch_counts_difference`。
- **C-24（重複 run 衝突 fail-closed 與跨 repo）**：同一 `(repo, run_id, run_attempt)` 在兩個 PR：副本相同（反序）→ 只算一次（C-13）；`jobs` 不同（100s vs 200s）→ 三欄 `null`＋三筆 `ci_jobs_missing`；一份 `jobs: []`、一份有 job → 三欄 `null`＋三筆（不得取排序第一筆）；一份缺 `jobs` → 三欄 `null`＋三筆；`status` 不同（completed vs in_progress）→ 三欄 `null`＋三筆。**跨 repo 同 `run_id`、內容不同**（`acme/widgets` 100s、`acme/gadgets` 200s）→ 不是衝突，兩筆都算＝300 秒、incomplete 0（不是三欄 null）。測試：`test_i101_duplicate_run_conflict_is_unknown`、`test_i101_same_run_id_across_repos_not_conflict`。
- **C-25（未知 event 與缺 jobs 的完整矩陣）**：對 `event` 缺／`null`／空字串／非字串（例如 `42`）四種，分別測 `jobs` 缺、`jobs: []`、`jobs` 有 100 秒 job 三種：
  | event | jobs 缺 | jobs: [] | jobs 有 |
  |---|---|---|---|
  | 缺／`null`／空字串／非字串 | 三欄 `null`＋三筆 `ci_jobs_missing` | 秒 0、分鐘 0、incomplete 1 | 秒 0、分鐘 0、incomplete 1（job 不計） |
  另測：與 `event:"pull_request"` 的 10 秒 run 混合（有 jobs）→ 秒 10、分鐘 1、incomplete 1（未知 run 只加 1）；`event:"push"`＋jobs 有值 → 排除，0／0／0；`event` 缺且 `status:"in_progress"`＋`jobs: [30s]` → 0／0／1（只加 1，不是 2）；`event:"push"`＋`jobs` 缺 → 排除，0／0／0（不因缺 jobs 變 null）。測試：`test_i101_unknown_event_is_incomplete`、`test_i101_event_jobs_priority_matrix`。
- **C-26（舊 score 輸出位元組不變）**：用 `tests/data/i101_pre_score_input.json`（無 jobs 的舊快照），新 `score` 的輸出只多三個 metrics 鍵與三筆 `ci_jobs_missing`；移除這些新增後以 `render_json` 重序列化，bytes 等於 base commit 舊工具產生的 `tests/data/i101_pre_score_output.json`；`missing fields` 數量為舊值 +3。測試：`test_i101_old_score_output_bytes_unchanged`。
- **C-28（jobs 呼叫量回報）**：fake runner 的 fetch 成功結束後，stderr 含一行 `jobs calls: N`，N 是本次 fetch 的 `fetch_run_jobs` 邏輯呼叫數（cache miss；分頁與重試不重複計）。案例：同一 run 在兩個 PR → `jobs calls: 1`；兩個不同 attempt → `jobs calls: 2`；跨 repo 同 `run_id` → `jobs calls: 2`；沒有 PR run → `jobs calls: 0`。stdout 與快照 bytes 不因這行改變。測試：`test_i101_jobs_calls_reported`。

### PR-2（C-17～C-22、C-27）

- **C-17（週表 rows）**：新報告 → rows 三鍵等於 metrics；舊報告缺鍵 → 三鍵 `null`；bool／字串／浮點 → `_number_or_none` 後 `null`；舊列鍵與值不變。測試：`test_i101_table_rows`（`tests/test_n10b_weekly_table.py`）。
- **C-18（summary）**：三鍵加總＋`_null_rows`；全 null 列 → 和 0、null_rows＝列數；混合 → 只加非 null；`ci_jobs_incomplete` 的加總包含 §3.3 的 run 層 1；`tickets` 不變。測試：`test_i101_table_summary`。
- **C-19（週表版號與閘門）**：`mcq-weekly-table` 的 `schema_version==2`、頂層鍵不變；`mcq-report table` 仍只接受 report schema 2（3 或 1 → `bad_schema_version`，既有測試不動）；舊 v2 報告（無新鍵）可建表。測試：`test_i101_table_schema_unchanged`。
- **C-20（Markdown）**：header 11＋2 欄、順序如 §4.3；列值／`—`／`N（未完成 M）`；合計列；`_null_rows>0` 的註記行文字與位置（合計列之後、collect 的註記之前）；既有 11 欄 cell 與舊版相同；`tests/test_table_examples.py` 重產後 bytes 相同。測試：`test_i101_markdown_columns`、`test_i101_markdown_note_for_old_rows`、`test_N97_example_bytes...`（既有）。
- **C-21（compare）**：新三欄在 `fix_prs_within_7d` 之後、`review_first_pass` 之前，順序固定；輸出 `schema_version==1`；v1／v2 同版規則不變；Markdown 的 `不可比（證據不全）`；範例重產。案例必須涵蓋：
  (a) 舊表完全缺新三鍵與 `ci_jobs_incomplete` → before／after／delta 全 null、不 `bad_table`、`delta_reason` 含 `before_evidence_missing`／`after_evidence_missing`（同為舊表時兩者都有）。
  (b) 舊快照經新 score 重算（該欄每列都是 null，summary 和為 0、`_null_rows`＝列數，`ci_jobs_incomplete` 0、`ci_jobs_incomplete_null_rows`＝列數）→ 證據齊全但 `_null_rows>0` → delta null＋`before_null_rows`／`after_null_rows`，**不是** 0−0＝0。
  (c) 混合列（同表部分 null、部分有值）與兩邊覆蓋率不同（一邊 `_null_rows=0`、另一邊 >0）→ delta null＋對應的 null_rows reason。
  (d) 兩邊完整（證據齊全、無 null 列、`ci_jobs_incomplete` 都 0）→ delta＝after−before、無 `delta_reason`。
  (e) 任一邊 `ci_jobs_incomplete>0` → 兩個成本欄與 `ci_jobs_incomplete` 欄都 delta null＋`before_incomplete_jobs`／`after_incomplete_jobs`（即使該欄 `_null_rows` 為 0）。
  (f) **部分新增鍵**：只有主鍵、沒有 `<key>_null_rows`（或反之），或 `<key>_null_rows` 為 `null` → `delta` null＋`<side>_evidence_missing`，不是 `bad_table`。
  (g) `ci_jobs_incomplete` 缺或值為 `null`（但成本鍵在）→ 三個新欄的證據都不足 → 各自 delta null＋`<side>_evidence_missing`。
  (h) 證據齊全且 `_null_rows>0`（其中一欄）→ 該欄 delta null＋對應 reason；其他完整欄仍可算。
  測試：`test_i101_compare_optional_cost_columns`、`test_i101_compare_suppresses_delta_on_coverage`、`test_i101_compare_evidence_missing`、`test_i101_compare_old_table_null_delta`（`tests/test_n10d_compare.py`）。
- **C-22（不新增計算層 API 呼叫）**：`score`、`table`、`compare` 純函式不呼叫 runner；`collect` 用含 jobs 的快照重算時，gh 呼叫清單沒有 `/jobs`（用既有的 counting runner 斷言）；`collect` 的表格有新的三欄。測試：`test_i101_collect_reuses_snapshot_without_jobs_calls`（`tests/test_weekly_collect.py`）。
- **C-27（舊 table／compare 輸出位元組不變）**：用 base commit 的舊工具對 `tests/data/i101_pre_table_input.json` 產生 `i101_pre_table_output.json`／`.md`，以及對 `tests/data/i101_pre_compare_before.json`／`_after.json` 產生 `i101_pre_compare_output.json`／`.md`；新工具在同一份輸入上：
  - table：只多 rows 三鍵、summary 三鍵＋三個 `_null_rows`、Markdown 兩欄＋（`_null_rows>0` 時）註記行；移除這些新增後 bytes 等於舊 fixture。
  - compare：只多三列（`ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`，位置在 `fix_prs_within_7d` 之後、`review_first_pass` 之前）與 Markdown 同位置三列；舊輸入下三列的必要證據缺，`delta` 為 `null` 且帶 `before_evidence_missing`／`after_evidence_missing`。**依名稱移除**這三列後再序列化，bytes 等於舊 fixture；既有十個 compare 指標的 bytes 與順序不變。
  JSON 鍵序以實際序列化結果為準（§4.0），不得假設新列的位置。測試：`test_i101_old_table_output_bytes_unchanged`、`test_i101_old_compare_output_bytes_unchanged`。

## 11. 沒驗到的

- **沒有呼叫真的 GitHub API**（任務禁止）；jobs 端點的實際回應形狀（`total_count`／`jobs`、skipped job 的 `started_at`／`completed_at`、分頁的 Link 行為）是依 GitHub 文件與既有端點類推。實作前以 fake runner 覆蓋；真機驗證留給上線後。
- **沒有跑測試或改碼**；本文件是設計，C 契約尚未被實作驗證。
- **沒有實測 rate limit**：1,000/hr（GITHUB_TOKEN）與 5,000/hr（共用 token）哪個適用於 fetch，沒有在真環境量測；估算用兩種假設並列。
- **沒有實測 GitHub matrix 的 256 jobs／run 上限**：這是文件數字，用來當分頁的規劃上界；若實際不同，§5.3 的公式仍成立，只是 `P_i` 的範例值要改。
- **沒有讀 MCC 的解析器程式**：只依 PM 回覆「多鍵忽略、缺鍵不要求、{1,2} 驗證」；若實際解析器更嚴格，需要再對齊。
- **沒有實測 artifact 大小**：job 物件的增量是估算，不是量測。
- **沒有確認 `gh api --paginate` 對 jobs 端點是否逐頁輸出物件**：依 comments／reviews／runs 的既有行為與 GitHub REST 慣例；實作時以 fake runner 先釘住。
- **沒有確認舊 `taskquality score` 對新快照的 `jobs` 是否完全忽略**：依 `validate_snapshot` 只檢查已知鍵的現況（`formats.py:191-215`）推論；C-1／C-16 會釘住新工具的方向，舊工具方向只能靠不動 schema 保證。
- **沒有實測 `total_count`**：jobs 各頁的 `total_count` 是否穩定、是否一定出現，未在真環境量；設計取各頁最大值當交叉檢查，缺值時不做檢查（§2.2、§3.3）。`total_count < len(jobs)` 不處理（PM 裁定只處理 `>`）。
- **`completed`＋`jobs: []` 的完整性是假設**：run metadata 與 jobs 是兩個請求，競態與 API 不一致可能讓空陣列不代表真的沒有 job；只有 `total_count` 可交叉檢查時才發現（§3.3、R-12）。
- **沒有實測小數秒**：GitHub 是否回 `…SS.sssZ` 未驗；`parse_job_time` 接受任意位數小數並截到整秒，格式錯仍是 `bad_time`（§2.3、C-5／C-8）。
- **fetch 的 event 預設是已知限制**：缺值時 `fetch.py:654`、`:665` 寫 `pull_request`；本單不改，score 的未知 event fail-closed 只保護手寫／拼接快照（§3.1、R-13）。
- **`parse_paginated_json` 重構的位元組相容**：改由 `parse_paginated_pages` 實作，需既有 comments／reviews／commits／runs 測試釘住；尚未實作。
- **已驗（只讀與序列化）**：實際跑 `render_json` 確認 §4.0 的鍵順序；讀過 `fetch.py`、`formats.py`、`score.py`、`table.py`、`compare.py`、`collect.py`、`run.py`、`selection.py`、`names.py`、`pacing.py` 與 `docs/weekly-driver.md` 的相關段落，確認 §1／§5.5 的重用與跳過行為；沒有執行測試。

## 12. 決定項

### 12.1 已定（架構師；形狀與一致性）

- **D-1**：快照採 `ci_runs[].jobs[]` 逐 job 原始時間，不採 fetch 期彙總。理由見 §2.4。
- **D-2**：job 只存 `status`、`conclusion`、`started_at`、`completed_at`；不存 id／name／runner／log。理由：隱私、大小、指標不需要。
- **D-3**：舊快照／混合／同 run 衝突→三欄 `null`＋`ci_jobs_missing`；新快照的未完成 job／run→可算加總＋`ci_jobs_incomplete`，不整欄 null。理由：不編造、MCC 回覆。
- **D-4**：新指標算所有 PR event、所有 attempt、所有 workflow；`ci_workflows` 只留給 `ci_first_green`。理由：工單要「該單的 PR run 全部」。
- **D-5**：`ci_runner_seconds`＝整數秒加總；`ci_billable_minutes`＝每 job 進位到分鐘再加總；skipped 0；同票同 `(repo.lower(), run_id, run_attempt)` 去重。理由：MCC 欄名／單位。
- **D-6**：snapshot 1、report 2、table 2、compare 輸出 1 全部不升；additive 加鍵、舊值不變、MCC {1,2}。理由見 §4.5。
- **D-7**：週表 rows／summary 加三鍵，Markdown 尾端加兩欄，`ci_jobs_incomplete` 以秒數欄後綴呈現，舊 11 欄不動。理由：additive、可讀。
- **D-8**：compare 納入三個新計數欄，但它們是**可選**鍵；舊表缺→必要證據不足、delta null＋`<side>_evidence_missing`，不拒絕、不升版。理由：compare 鏡射 summary、保持舊表相容。
- **D-9**：兩個 PR（核心／展示），順序固定先 PR-1 後 PR-2，都不升 `tool_version`；release 版號 0.9.0。理由：獨立 review、12-04 時程、main 安全。
- **D-10**：增量＝算分層重用快照（0 次 jobs）＋單次 fetch 內每 attempt 一次；跨次 final 不重抓（select 跳過）、prov 重抓；跨次重用已完成 attempt 列 P-1。理由：實際 workflow／CLI 沒有舊快照輸入；另做介面超出本單。
- **D-11**：jobs 任何分頁／形狀失敗→`incomplete_pagination`／`gh_failed`，整張快照不寫；不跳過壞 job。理由：成本不能低估，快照沒有 warning 欄。
- **D-12**：`ci_jobs_incomplete` 的 0 只代表納入的 run 都 completed、job 都算得出來；舊快照是 `null`，不是 0。理由：0＝完整（MCC），未知≠完整。
- **D-13（高-1；第三輪修訂）**：`status != "completed"` 或 `event` 未知的 run 讓 `ci_jobs_incomplete` 加 1（每 run 一筆；缺 `jobs` 者先走三欄 null，見 D-19）；event 為 PR 且有 `jobs_total_count > len(jobs)` 時改計 `max(1, 差額)`，與 status 的 1 取大、不重複；`completed`＋`jobs: []` 維持 0，但明寫是假設。這是對 MCC「欄名＝job 數」的小延伸，PM 會告知 MCC。
- **D-14（高-2）**：單次 fetch 在 fetch 層以 `(repo.lower(), run_id, run_attempt)` 去重，保證每 attempt 至多一次 jobs 邏輯呼叫；`attempts/{k}` metadata 維持既有行為、不去重。跨次不做快照重用（P-1）。
- **D-15（高-3；第三輪修訂）**：compare 對三個新欄先檢查必要證據（主鍵、`<key>_null_rows`、`ci_jobs_incomplete`、`ci_jobs_incomplete_null_rows` 皆非 null 數值）；缺→delta null＋`before/after_evidence_missing`；證據齊全才用 `_null_rows`／`ci_jobs_incomplete` 判斷可比性，不可比時 delta null＋既有 reason。輸出 schema 1 不變。
- **D-16（高-4）**：未知 event fail-closed：只有 `event == "pull_request"` 才算；未知 event 的 run 不計 job、run 加 1；已知非 PR 排除且不加 1。缺 `jobs` 鍵優先於 event（D-19）。
- **D-17（中-5；第三輪修訂）**：同一 `(repo.lower(), run_id, run_attempt)` 的副本有缺 `jobs` 或內容（jobs／status／event）不同→三欄 null＋`ci_jobs_missing`；相同副本（順序無關）只算一次；跨 repo 同 `run_id` 是不同 run，不進同一組。
- **D-18（中-8）**：PR 順序固定 PR-1 → PR-2；PR-2 依賴 PR-1 的 score 與 fixture；分頁失敗只保證 `run_id`、`attempt` 診斷，不承諾頁碼。
- **D-19（高-2；第三輪）**：缺 `jobs` 鍵（舊快照／混合）→ 三欄 null＋`ci_jobs_missing` 最優先；有 jobs 資料才看 event；fetch 缺 event 預設 `pull_request` 是既有行為，列已知限制、不改（R-13）。
- **D-20（高-4；第三輪）**：呼叫量寫條件式上界 `4 × Σ P_i`（含重試）；`12 T` 只在每 run ≤256 jobs 的規劃假設下成立，不宣稱無條件或每小時安全；fetch 成功時 stderr 印 `jobs calls: N`（C-28）。
- **D-21（中-6；第三輪）**：compare 舊輸出不變的證明改為「依名稱移除新增三列後與舊 bytes 相同」；新列位置固定在 `fix_prs_within_7d` 之後、`review_first_pass` 之前。
- **D-22（中-7；第三輪）**：遍歷已展開的 `ci_runs`，每筆以自身 `(repo, run_id, run_attempt)` 查 `jobs_cache`；不另跑 `k=1..run_attempt` 迴圈；C-2 斷言每筆拿到對應 attempt 的 jobs。
- **D-23（低-8；第三輪）**：時間字串含小數秒時先截成整秒再比較與相減（不四捨五入）；`parse_job_time` 接受小數秒，快照存原樣，score 重算時再截。

### 12.2 已定（PM 裁定；原待決）

- **P-1（不做）**：跨次 fetch 快照重用（`--reuse-snapshot`＋workflow 下載舊 artifact）本單不做；列後續單，先上線量測再決定。§5.5 有介面草稿。
- **P-2（0.9.0）**：release 版號 0.9.0；三個套件同一次 release；PR-1／PR-2 不動 `tool_version`。
- **P-3（兩欄）**：Markdown 保留兩欄（`CI 秒`、`CI 計費分`）；不改 JSON 契約。
- **P-4（不加）**：人類 `taskquality score` 摘要不加 CI 成本行；用 `--json`／週表。要加另開小單。

若實作時發現契約不可實作，照退回流程回報，不自行改語義。

## 13. 修訂紀錄（逐條對應審查編號）

### 13.1 第二版修訂

| 審查編號 | 裁定 | 第二版怎麼改 | 位置／契約 |
|---|---|---|---|
| 高-1（未完成 run 空 jobs） | 採納 | `status != completed` 或 event 未知的 run 讓 `ci_jobs_incomplete` +1（每 run 至多 1）；已有 job 照算、run 仍 +1；`completed`＋`jobs: []` 仍 0。寫明是 MCC「欄名＝job 數」的小延伸。新增 queued／in_progress、空／非空 jobs 向量與測試。 | §3.3、§3.5 K/L/M/O/P、D-13、C-23 |
| 高-2（增量／額度） | 採納＋PM 裁定 | fetch 層新增 `(repo, run_id, attempt)` 共用表，單次 fetch 每 attempt 至多一次；attempt metadata 不去重。照實際程式寫清楚跨次：final 由 select 跳過（不重抓）、prov／無 artifact 會重抓、`mcqweekly run` 重用快照、collect 0 次 jobs；跨次重用已完成 attempt 列 P-1。額度改成每小時公式（分頁 ≤3 頁的規劃假設、重試 3 次、`Q_ticket ≤ 12T_ticket`；排程 ≤240·T_max、手動 3,072·T_max），引用 collect 的 `--min-interval`／`--min-remaining` 與 run 的 quota check，並說明它們不保護 fetch。補多頁、多 repo、重複 fetch 呼叫計數。 | §2.2、§5.2～§5.5、D-14、C-2、C-3（第三版改成條件式上界並補 repo 身份，見 §13.2 高-4、中-5） |
| 高-3（compare 誤導 delta） | 採納 | 三個新欄各自判斷：任一邊 `_null_rows>0` 或 `ci_jobs_incomplete>0` → delta null＋`delta_reason`（`before/after_null_rows`、`before/after_incomplete_jobs`，排序陣列）；兩邊完整才 after−before；一邊 null 維持既有 null（不加 reason）。輸出 schema 1、只加鍵；Markdown 不可比說明。補全舊快照重算、混合列、不同覆蓋率、`ci_jobs_incomplete` 自身。 | §4.4、D-15、C-21 |
| 高-4（未知 event） | 採納 fail-closed | 只有 `event == "pull_request"` 才算；缺／null／空／非字串→job 不計、run +1；已知非 PR 排除且不加 1。註明 fetch 既有預設只有新快照有 event，手寫快照才受影響。補四種未知與 push 對照。 | §3.1、§3.3、D-16、C-14、C-25 |
| 中-5（重複 run 衝突） | 採納 fail-closed | 同 `(run_id, attempt)`：相同副本（順序無關）算一次；有缺 `jobs` 或 jobs／status／event 不同→三欄 null＋`ci_jobs_missing`。補跨 PR 差異、反序、缺鍵、status 不同。 | §3.1、D-17、C-13、C-24（第三版把身份改為含 repo，見 §13.2 中-5） |
| 中-6（成本口徑與 job 邊界） | 採納 | 寫明估計不是帳單；skipped 帶時間仍 0（MCC 假設待核實）；cancelled／neutral 完整時間照算；零秒可算；缺時間／反轉 incomplete；每 job 進位。補對應測試。 | §3.2、§3.3、C-8、C-9 |
| 中-7（舊輸出不變的證據） | 採納 | 改成同一份舊輸入、同一新工具、與舊工具輸出逐字比對：base commit 產生舊 fixture；新工具只移除列舉的新增再序列化，bytes 必須相同；例外清單（missing +3、新鍵、新 Markdown 欄、註記行）。JSON 鍵序以實際序列化驗證（§4.0），不從尾端推定；另測含 jobs 的新輸入。 | §4.0、§4.6、C-16、C-26、C-27（第三版把 compare 改成依名稱移除，見 §13.2 中-6） |
| 中-8（分頁與 PR 切分） | 採納 | 分頁失敗只保證 `run_id`、`attempt`，不承諾頁碼（`gh --paginate` 單一結束狀態）；測第二頁失敗與舊檔不覆蓋。PR 順序固定 PR-1 → PR-2，寫明各階段單獨合併的行為與完整測試清單；C 契約逐條標階段。 | §2.2、§5.6、§9.1、§9.3、D-18、C-1～C-28 |
| 低-9（同版不是完整性保證） | 由高-3 解決 | 明寫 `schema_version` 相同只代表形狀相同，可比性由 `_null_rows`／`ci_jobs_incomplete` 決定；混版規則不變。 | §4.4 |
| P-1 | 不做 | 跨次重用列後續單；設計給介面草稿與 MCC 一句話；本單不改 CLI／workflow。 | §5.5、§12.2 |
| P-2 | 0.9.0 | release note 與版本盤點改為 0.9.0；PR-1／PR-2 不動 `tool_version`。 | §4.5、§9.1、§9.4、§12.2 |
| P-3 | 兩欄 | Markdown 保留 `CI 秒`／`CI 計費分` 兩欄。 | §4.3、§12.2 |
| P-4 | 不加 | 人類摘要不加行；用 `--json`／週表。 | §4.1、§12.2 |

### 13.2 第三版修訂

本輪只處理 `REVIEW-i101-design-r2.md` 的高 4／中 3／低 1；沒有新增題目。逐條如下：

| 審查編號 | 裁定 | 第三版怎麼改 | 位置／契約 |
|---|---|---|---|
| 高-1（completed 空 jobs 的完整性） | 採納（維持 0，但明寫假設＋`total_count` 交叉檢查） | 維持 `completed`＋`jobs: []` = 0／0／0，但明寫這是**假設**（run metadata 與 jobs 是兩次先後請求，有競態、API 也可能偶爾不一致）。新增 run 層 `jobs_total_count`（各頁 `total_count` 最大值），`total_count > len(jobs)` 時該 run 計 `max(1, 差額)`，與 run 層 1 取大、不重複；`total_count` 缺則不做檢查；`total_count < len(jobs)` 不在本輪處理。C-23 補 queued 非空、in_progress 空、total_count 矛盾（3−2、5−2、相等、缺值）。 | §2.1、§2.2、§2.3、§3.2、§3.3、§3.5 Q、D-13、C-23、R-12 |
| 高-2（缺 jobs 與未知 event 的優先順序） | 採納 | 明訂缺 `jobs` 鍵（舊快照／混合）→ 三欄 null＋`ci_jobs_missing` **最優先**；有 jobs 資料才看 event，未知 event→該 run 計 1、jobs 不加總；已知非 PR 排除。fetch 缺 event 預設 `pull_request`（`fetch.py:654`、`:665`）寫成已知限制，**不改那兩行**。C-25 補 event 缺／null／空／非字串 × jobs 缺／空／有的完整矩陣。 | §3.1、§3.3、§11、R-13、D-16、D-19、C-25 |
| 高-3（compare 缺完整性證據） | 採納 | compare 每個新欄先檢查必要證據：兩邊的 主鍵、`<key>_null_rows`、`ci_jobs_incomplete`、`ci_jobs_incomplete_null_rows` 全是非 null 數值；缺任何一個→delta null，`delta_reason` 加 `before_evidence_missing`／`after_evidence_missing`；證據齊全才用 `_null_rows`／`ci_jobs_incomplete` 抑制（第二版既有 reason）。`_check_table` 不再要求 optional 成對；部分新增鍵走 evidence_missing，不是 `bad_table`。C-21 補部分新增鍵、incomplete 缺／null、null_rows>0。 | §4.4、§6.2、D-8、D-15、C-21 |
| 高-4（額度不是無條件上界） | 採納 | 額度改成**條件式上界**：單票頁面請求 ≤ `ΣP_i`、含重試 ≤ `4 × ΣP_i`；`12T` 只在每 run ≤256 jobs 的規劃假設下成立，不宣稱無條件或每小時安全。刪除固定票數建議與無依據的排程安全宣稱，改成「呼叫量隨 T、P 線性；排程量與其他端點（含 collect pacing／min-remaining）的合計由營運面把關，本單不保證」。新增 stderr `jobs calls: N`（C-28）。 | §5.3、§5.4、§8 R-2、§2.2、D-20、C-28 |
| 中-5（去重身份不一致） | 採納 | 去重身份全文統一 `(repo.lower(), run_id, run_attempt)`；fetch／score／測試一致。跨 repo 同 `run_id` 是不同 run：內容相同也各自算（不因去重少算）、內容不同也不是衝突。C-13／C-24 補兩種，§3.5 S 補向量。 | §2.2、§3.1、§3.3、§6.2、§8 R-8／R-10、D-5、D-14、D-17、C-2、C-13、C-24 |
| 中-6（compare 舊輸出與列順序） | 採納 | compare 舊輸出不變改寫成：依**名稱移除**新增的三個 metric 列／Markdown 列後與舊輸出 bytes 相同；不再用「尾端」當比對方法。列位置以實際 `compare.py` 為準：三列在 `fix_prs_within_7d` 之後、`review_first_pass` 之前（不是整個陣列尾端）。C-27 同步。 | §4.0、§4.4、§4.6、D-21、C-27 |
| 中-7（attempt 走訪位置） | 採納 | 明定遍歷**已展開的 `ci_runs`**（既有 `fetch.py` 已把 attempt 1..`run_attempt-1` 建成獨立 `ci_run`），每筆以自身 `(repo, run_id, run_attempt)` 查 `jobs_cache`；不要另跑 `k=1..run_attempt` 迴圈。C-2 斷言每筆拿到對應 attempt 的 jobs，不只計呼叫數。 | §2.2、§6.2、D-22、C-2 |
| 低-8（小數秒與測試缺口） | 採納 | 時間字串含小數秒時，**先截成整秒再比較與相減**（不四捨五入）；新增 `parse_job_time`，快照存原樣、score 重算時截。C-5 驗證接受小數秒、C-8 補向量、§3.5 R；C-25 補非字串 event。 | §2.3、§3.2、§3.5 R、D-23、C-5、C-8、C-25 |
