# 每週表（`mcq-report table`）

`mcq-report table` 把一個目錄裡的 taskquality 報告（每張單一份）整理成一張週表：每張單一列，加上總計與逐 PR 清單。它只用標準函式庫，不連網，也不讀時鐘；窗的起訖由呼叫端給，表本身不篩選。

本文件涵蓋三部分：taskquality 的 PR 欄位（§0）、週表的命令與輸出（§1），以及讀取方要求的追加欄位（§1a）。

## 0. taskquality 的 PR 欄位

- **`first_review_head_stale`**（PR 層）：已合併、有審查結論（V 非空）、快照有 `head_sha` 時，合併前第一筆結論（`V[0]`）的 head 不是 PR `head_sha` 的前綴 → `true`，是 → `false`；其餘（未合併、V 為空或 `null`、快照無 `head_sha`）→ `null`。
- **`first_review_head_stale_prs`**（metrics）：已合併 PR 中 `first_review_head_stale` 為 `true` 的數目。
- **`ci_runs`**（PR 層）：該 PR 計入的 CI run 數，與 `prs_without_ci` 同一套篩選。

只加不改：舊的鍵與值不變，舊版報告沒有這些鍵時，週表對應欄位為 `null`。

## 1. 命令

```
mcq-report table --reports <目錄> --from <UTC> --to <UTC> [--population <population.json>] [--arch-delta <arch-delta.json>] --out <table.json> [--md <table.md>]
```

- `--reports`：目錄內每個 `*.json` 都必須是 `kind: "taskquality-report"` 且 `schema_version: 2`，否則 exit 2。任一檔版號不是 2（含缺、非整數、布林）→ **整批** exit 2 `bad_schema_version`，訊息含檔名、實際值與期望值 2，不產生表檔。`mcq-report table` 不讀 v1 報告（要重建舊週表，請用當時的工具或已存的 v1 表）；`mcqweekly collect` 是例外，它用 snapshot／config 重算（見 weekly-driver）。依檔名排序讀入，最後依 `ticket` 排序輸出。同一張單出現兩份 → exit 2。
- `--from`、`--to`：只寫進輸出（`window`），表不依它篩選。格式為 `YYYY-MM-DDTHH:MM:SSZ`。
- `--population`：選填，見 §1a。
- `--arch-delta`：選填（#156 PR-3），`mcq-weekly collect-arch-delta` 寫出的 `mcq-task-arch-delta`（`schema_version` 1），見 §1.2 的 `code_quality`。給了之後它的 `window` 必須與 `--from`／`--to` 相同（比的是時刻），不同 → exit 2 `window_mismatch`，不寫任何輸出檔；壞格式 → exit 2 `bad_arch_delta`。不給時輸出與本旗標出現前位元組相同。
- `--costs`：保留給 #63 驅動（成本匯出目錄）；本單還不支援，給了就 exit 2（`not supported yet`）。
- `--md`：人看的 Markdown 表，見本節最後。

錯誤（exit 2，stderr 一行 `mcq-report: error <code>: <msg>`）：目錄不存在（`bad_reports_dir`）、JSON 壞（`bad_json`）、kind 不對（`bad_report`）、ticket 重複（`duplicate_ticket`）、population 的 kind 不對（`bad_population`）、時間格式錯（`bad_time`）、`--arch-delta` 的 window 與週表不同（`window_mismatch`）、`--arch-delta` 格式不對（`bad_arch_delta`）。

### 1.1 輸出 JSON

```json
{
  "kind": "mcq-weekly-table",
  "schema_version": 2,
  "tool_version": "0.18.0",
  "window": {"from": "...", "to": "..."},
  "incomplete": false,
  "incomplete_reasons": [],
  "rows": [ ... ],
  "summary": { ... },
  "flags": { ... }
}
```

鍵排序、縮排 2、結尾換行；同樣的輸入產生位元組相同的輸出。

**條件式頂層鍵（#156 PR-3）**：`formula` 只在給了 `--arch-delta` 時才有（取自該檔，一律存在）；沒給時頂層鍵集合與上面相同，輸出位元組不變。給了之後 `summary` 多五個鍵（見 §1.3），每列多 `code_quality`（見 §1.2）。與 #80 驅動加的 `failed_tickets` 等條件式頂層鍵並列；同一個旗標組合下，鍵集合固定。

### 1.2 每列（`rows[]`）

- `ticket`、`status`、`tool_version`、`config_digest`：取自該張報告。
- `prs_merged`、`fix_rounds`、`review_first_pass`（`{num, den}`）、`ci_first_green`（`{num, den}`）、`unreviewed_merged_prs`、`prs_without_ci`、`unparsed_verdict_lines`、`post_merge_verdicts`、`first_review_head_stale_prs`、`cycle_seconds`：取自報告的 metrics。
- `merged_prs`（#234，選填）：報告中已合併 PR 的完整 `owner/repo#n` 識別，依報告順序保留原字串；沒有已合併 PR 且 `prs_merged` 為 0 時為空陣列。缺少 `prs`、任何 PR 的狀態未知、已合併識別缺失或格式不合法（編號須為 1～9 位且無前導零）、識別不分大小寫重複，或 `prs_merged` 非整數／與清單長度不同時省略整個鍵；未合併項的識別不影響清單。缺鍵表示未知。
- `review_rounds`：已合併 PR 的 `verdicts` 之和。任一已合併 PR 的 `verdicts` 為 `null` → 該列 `null`；沒有已合併 PR → `null`。
- `fix_prs_within_7d`（Q-9）：已合併 PR 中，`merged_at` 在「最早合併的 PR 的 `merged_at`」之後、且不超過 7×86400 秒（含）的 PR 數。與最早合併同一秒的 PR 不算（「之後」）。沒有已合併 PR → `null`。
- `cycle_seconds`：取自 metrics。
- `ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`（#101）：取自報告 metrics 的三個非負整數或 `null`；`ci_runner_seconds` 是整數秒、`ci_billable_minutes` 是每個 job 進位到分鐘再加總、`ci_jobs_incomplete` 的 0 代表納入的 run 與 job 都算得出來（未完成／未知 event 的 run 本身也計 1）。舊報告沒有這三鍵 → 三欄 `null`，**不補 0**。三欄只要**任何一欄**是非 `null` 但不合法（布林、字串、浮點、**負整數**）→ 該列**三欄一律 `null`**（完成狀態未知，不能只把壞的那一欄改成 `null` 而讓另兩欄看起來完整）；三欄都合法則保留原值。缺鍵與單欄 `null` 不算「不合法」，照該欄 `null`。舊快照的三欄 `null` 與 `ci_jobs_missing` 是 score 的責任，見 `docs/taskquality.md`。
- `usage`：報告的 `usage.by_role_model` 原樣；報告的 `usage` 為 `null` → `null`。
- `closed_at`：見 §1a。
- `code_quality`（#156 PR-3，只在給了 `--arch-delta` 時有）：取自 arch-delta 票層的 `code_quality` 物件 `{delta, legacy_delta, arch_delta, arch_status}`；該票不在檔內，或票的 `code_quality` 為 `null`（`partial`、結構性 `not_comparable` 等）→ `null`。`arch_status` 不是 `ok` 時 `arch_delta` 為 `null`，架構項貢獻 0（見 `docs/design-notes/156-task-score-arch.md` §4.4）。票有 `flags` 時該物件多一個 `flags` 陣列（例如 `rebase_unchecked`）。`delta` 是程式碼品質的 Δ（數字越大越好）；本欄是 MCQ 提供的括號那一項，不是任務分數。只含本票 report 的已合併 PR（#211）。

缺鍵（例如舊版報告沒有 Q-8 欄位）→ 該欄 `null`，**不補 0**。

### 1.3 總計（`summary`）

- **計數欄**（`prs_merged`、`review_rounds`、`fix_rounds`、`unreviewed_merged_prs`、`prs_without_ci`、`unparsed_verdict_lines`、`post_merge_verdicts`、`first_review_head_stale_prs`、`fix_prs_within_7d`、`ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`）：非 `null` 值之和，加上 `<欄>_null_rows`（為 `null` 的列數）。全部列都是 `null` 時和是 0、`_null_rows` 是列數；因此不能只看和 0 就說這一週的 CI 成本是 0，要一起看 `ci_runner_seconds_null_rows`。`ci_jobs_incomplete` 的加總包含 score 的 run 層 1（未完成的 run、未知 event），是「成本下界」的提示，不是帳單金額。
- **比率欄**（`review_first_pass`、`ci_first_green`）：`num`、`den` 各自加總（`null` 的列不計），`null_rows` 記 `null` 的列數，`sample_sufficient` ＝ `den ≥ 20`。
- **分布欄**（`review_rounds_dist`、`cycle_seconds_dist`；`review_rounds` 本身是上面的計數欄）：`n`（非 `null` 的列數）、`median`、`p90`、`sample_sufficient`。百分位用最近秩法：排序後取第 ⌈p×n⌉ 個（整數運算），p 為 0.5 與 0.9。`n < 20` 時 `median`、`p90` 為 `null`。
- `tickets`：列數。
- **不跨票去重**（#101）：summary 是各票欄位之和。同一個 run 若被兩張票的 PR 參照，會在兩列各算一次；`ci_jobs_incomplete` 也照這個規則相加。這是「每張單的成本」口徑，不是公司或 repo 的總帳。
- `usage_by_role_model`：所有列的 `usage` 依 `(role, provider, model)` 再加總。token 鍵：任一項為 `null` → `null`。加權：只要任何參與的項目帶有 `weighted_micro_units` 鍵，就輸出 `weighted_micro_units`（非 `null` 之和；全部 `null` 才 `null`）與 `weighted_null_rows`（各項的 `weighted_null_rows` 加總；沒帶 `weighted` 鍵的項目，每項算作一個 null 列）。都沒有加權鍵 → 不輸出這兩個鍵。沒有任何列有 `usage` → `null`。（與 #61 的規則一致。）
- `usage_null_rows`：`usage` 為 `null` 的列數（這些列不參與 `usage_by_role_model` 的加總）。
- **條件式五鍵（#156 PR-3，只在給了 `--arch-delta` 時有）**：`code_quality_delta`（所有 `code_quality` 非 `null` 的列之 `delta` 和；全部為 `null` → `null`，不是 0）、`code_quality_delta_null_rows`（`code_quality` 為 `null` 的列數）、`arch_delta_sum`、`legacy_delta_sum`（只加總 `code_quality` 非 `null` 的列；`arch_delta` 為 `null` 的列不進 `arch_delta_sum`）、`arch_unavailable_by_reason`（物件，鍵＝列的 `arch_status` 非 `ok` 的原因、值＝列數，只列大於 0 者，鍵排序；無則 `{}`）。加總以十進位精確運算加總各列已寫出的值，最後四捨五入（`round_half_up`）：`code_quality_delta` 到 2 位，`arch_delta_sum`、`legacy_delta_sum` 到 4 位；結果為零時寫 `0.0`，不寫 `-0.0`。不夾值，所以三者之間不要求等於彼此的加權組合（逐列捨入的差異除外）。

### 1.4 逐 PR 清單（`flags`）

`flags` 只列出逐 PR 的事實，依 `(ticket, pr)` 排序：

- `merged_without_review`：`[{"ticket", "pr"}]`，已合併且合併前審查結論數為 0。
- `merged_without_ci`：`[{"ticket", "pr"}]`，已合併且 `ci_runs` 為 0（與 `prs_without_ci` 的判定相同）。
- `verdict_format_mismatch`：`[{"ticket", "pr", "state", "lines"}]`，**所有** PR 中 `unparsed_verdict_lines > 0` 者（不限已合併），`lines` 為該數。
- `flags_null_prs`：有任一項判不出來的 PR 數（已合併而 `verdicts` 為 `null`、已合併而沒有 `ci_runs`、或沒有 `unparsed_verdict_lines`）。這些 PR 不列入上面三張清單。

### 1.5 Markdown（`--md`）

欄位：單｜模型｜角色｜成本｜審查輪數｜一次過｜CI 首綠｜未審先合｜無 CI 合併｜首審過期（Q-8）｜7 天內修正（Q-9）｜CI 秒｜CI 計費分。

- 最後兩欄（#101）：`CI 秒` 是 `ci_runner_seconds`、`CI 計費分` 是 `ci_billable_minutes`；`null` 顯示「—」。該列 `ci_jobs_incomplete` 非 `null` 且大於 0、而秒數不是 `null` 時，秒數顯示成 `N（未完成 M）`（全形括號、無空白），表示這是下界；秒數為 `null` 時只顯示「—」。
- 合計列：兩欄用 summary 的加總（沿用「全 null 和為 0」的規則）；`summary` 的 `ci_jobs_incomplete > 0` 時，秒數欄同樣加「（未完成 M）」。
- 若 `summary["ci_runner_seconds_null_rows"] > 0`，在合計列之後加一行：
  `> CI 成本：N 列沒有 job 時間資料（舊快照或資料不全），總計只含其餘列。`
  這樣 summary 的 0 不會被誤讀成「全部量到 0」。`mcqweekly collect` 自己的「不完整」註記在這一行之後。
- 成本只是估計，不是 GitHub 帳單：`ci_billable_minutes` 不乘 runner 倍率、不含 queue／storage／artifact 費用。
- **`code_quality` 欄（#156 PR-3，只在給了 `--arch-delta` 時多一欄，欄名固定）**：格式為 `delta`；`arch_status` 不是 `ok` 時加註 ` [arch0:<原因>]`（例如 `[arch0:no_modules]`），有 `flags` 時每個加註 ` [<flag>]`；`code_quality` 為 `null` → 「—」。合計列是 summary 的 `code_quality_delta`，有 `code_quality_delta_null_rows` 時加「（N 列未算）」。有 `arch_unavailable_by_reason` 時，在合計列之後加一行 `> 架構項 0（算不出，貢獻 0）：<原因> N 列、…。`。沒給旗標時，欄位與註記都不出現。

- 模型以 `provider/model` 列出，多個以「、」連接；角色同序。
- 成本：列內 `weighted_micro_units` 合計；沒有時顯示「—」。
- 最後一列「合計」取 `summary`；比率樣本不足（den < 20）加「（樣本不足）」。
- 所有 `null` 一律顯示「—」。
- 表格的 `|` 會被跳脫成 `\|`。

## 1a. 追加欄位（讀取方要求）

- **`closed_at`（每列）**：UTC 字串或 `null`。由 `--population <population.json>` 提供，格式為 #63 產出的 `{"kind": "mcq-weekly-population", "schema_version": 1, ..., "tickets": [{"ticket", "closed_at", "level"}]}`。本單只讀 `tickets[].ticket` 與 `tickets[].closed_at`；`kind` 不符 → exit 2。沒給 population，或單不在 population 裡 → `null`。
- **`flags`（頂層）**：見 §1.4。
- **`incomplete`、`incomplete_reasons`（頂層，一律有）**：`incomplete` 為布林；`incomplete_reasons` 為 `[{"repo" 或 "ticket": ..., "reason": ...}]`，排序為全序：repo 項在前、ticket 項在後，同類內依小寫名稱（repo 或 ticket）再依 reason；完全相同的項目去重。單獨跑 `mcq-report table` 一律是 `false` 與 `[]`。#63 驅動會帶入 reasons：有任一項 → `incomplete` 為 `true`。
- `window` 鍵維持 `{"from", "to"}`。
- **collect 加的頂層鍵（#80）**：`failed_tickets`（驅動加的，依 (ticket, stage, code) 排序的失敗清單）、`provisional_tickets`（整數，沒有時為 0；只計有 `prov` artifact 且已算出列的單，不進 `incomplete_reasons`，也不單獨讓 `incomplete` 為 `true`）、`notes`（字串清單，排序去重；至少含 `"cross-repo PRs are not counted (search_repos = own repo)"`，有 `no_artifact` 時再加 `"tickets closed before workflow adoption have no artifact"`；有 artifact 但不在 c/d 母體的單，加 `"N tickets with artifacts were outside the c/d population and skipped"`（N 為數量，沒有就不加）；`--no-missing-check` 加 `"level filter not applied (--no-missing-check)"`，`--offline` 加 `"level filter not applied (--offline)"`）。`rows`、`summary`、`flags` 的定義不變；`mcq-report compare` 讀取這些表不需改（有端到端測試）。
- collect 的 `incomplete_reasons` 可能出現：repo 層 `list_failed`、`truncated`、`rate_limited`、`quota_unknown`；單層 `no_artifact`、`expired`、`stage:code`（failed）。

## 1b. 範例（v2，collect 形狀）

`--arch-delta` 的合成範例在 `docs/examples/weekly-table/arch/`（`reports/`、`arch-delta.json`、`table.json`、`table.md`；由 `mcq-report table --arch-delta` 產生，`tests/test_table_arch_examples.py` 釘住位元組）。各情境見該目錄的 `README.md`。

可執行的 v2 週表範例在 `docs/examples/weekly-table/`：`table.json`／`table.md`（完整，含 failed、provisional、白名單守衛造成的 `null` 審查指標、`no_artifact` 與母體外 artifact 的 note；`#103` 是沒有 `jobs` 的舊快照，CI 成本欄為 `null` 並帶註記）與 `table-small.json`／`table-small.md`（兩張單的簡短版，含 job 時間的 CI 成本）。它們由 `tests/weekly_table_examples.py` 用假 gh 與合成 artifact 真的跑 `mcq-weekly collect` 後原樣取出，不是手寫；`tests/test_table_examples.py` 會重新產生並釘住位元組。檔案怎麼產、各情境與 v1→v2 差異見該目錄的 `README.md`。

v1→v2 只換版號與值：頂層鍵集合相同（給了 `--arch-delta` 時多 `formula`，見 §1、§1a），`schema_version` 為 2、`tool_version` 為 `0.8.0`，但同一份輸入在 0.7.1 與 0.8.0 下可能算出不同數字（文法放寬、白名單守衛、架構／結構角色），v1 與 v2 的數字不要直接相比。

## 程式介面（給 #63）

```python
from mcqreport.table import build_table, render_md

build_table(reports: list[dict], window: dict, closed_at: dict | None = None,
            incomplete_reasons: list[dict] | None = None) -> dict
render_md(table: dict) -> str
```

- `reports`：已讀進來、kind 已檢查的 taskquality-report dict，每張單一份。
- `window`：`{"from": UTC, "to": UTC}`。
- `closed_at`：`{ticket: UTC 字串或 None}`。
- `incomplete_reasons`：`None` → `[]` 與 `false`。
- `build_table` 不做 I/O；讀檔、驗證與寫檔在 `mcq-report table` 的 CLI 裡。

## 2. 設計決定（N10b 報告 §7）

1. **Q-9「之後」**：以嚴格大於最早合併的時間計算；與最早合併同一秒的 PR 不算。
2. **`review_rounds` 沒有已合併 PR → `null`**：沒有已合併的單不當作 0 輪，避免拉低分布。
3. **比率的 `null_rows` 放在比率物件內**：`{num, den, null_rows, sample_sufficient}`；分布物件只有 `n`，沒有 `null_rows`。
4. **`usage_by_role_model` 的加權規則與 `usage_null_rows`**：見 §1.3。
5. **`first_review_head_stale` 為 `null` 時不進 `missing[]`**：為了讓既有 golden 只新增鍵；代價是快照沒有 `head_sha` 時沒有 reason 可查。
6. **`flags_null_prs`**：有任一項判不出來的 PR 計入（已合併而 `verdicts` 為 `null`、已合併而沒有 `ci_runs`、或沒有 `unparsed_verdict_lines`）。這些 PR 不進三張清單。
7. **md 合計列的「審查輪數」**：顯示 `中位 X、P90 Y`；樣本不足加「（樣本不足）」。
8. **版本**：`mcqreport.__version__ = "0.5.0"`（mcq-report 原本沒有版本常數，而且不 import taskquality）。taskquality 的 `TOOL_VERSION` 維持 0.5.0，沒有升版（N10a 也沒有升）。
9. **summary 鍵名**：分布欄為 `review_rounds_dist`、`cycle_seconds_dist`；`review_rounds` 是計數加總（同時有 `review_rounds_null_rows`）。
10. **`ci_runs` 缺鍵的舊報告**：`merged_without_ci` 判不出來，計入 `flags_null_prs`，不算作「有 CI」。

`flags` 的 `out_of_scope` 表示所有合併 PR 的變更均在已驗證量測範圍之外；`scope_unknown` 表示證據不足以判定。這些旗不改變分數或合計。舊檔沒有旗不代表在範圍內；新檔沒有範圍旗亦須同看 `code_quality`。
