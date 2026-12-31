# 設計：合併合規每週固定統計（#222）

> 狀態：已核准。本文件不包含實作。
> 所有範例均使用合成資料（`acme/widgets` 等）與整點時間；規則表與判定函式來源一律稱為「規則 repo」。

> 分類順序與輸出契約更新見 [#259 統計豁免設計](259-stats-exemption.md)。

## 1. 背景、目標與已知口徑

目前合併合規統計沒有每週固定產出。本設計定義一個獨立、唯讀、可重現的子命令（掛在既有 `mcq-weekly` CLI 下），**直接重用規則 repo 的官方判定函式與規則表**，不抄寫第二份判定邏輯，並遵循既有每週工具的隱私、節流與 fail-closed 慣例。

**已定口徑（PM 裁定）：**
1. **規則與判定版本**：所有 PR 均以 `--rules-repo` clone 的 `HEAD` 版規則表與判定程式重算；只有模型輪換表 `pmo/models.json` 取各 PR 合併當時（`mergedAt`）的版本。輸出另記錄 `HEAD` 的 commit 時間（`rules_repo_committed_at`），方便辨識 clone 是否過舊。
2. **表外檢查**：規則表未引用的檢查鍵（目前為 `lean_line`）**不計入不合規**，改列入輸出附註。
3. **每週觸發**：採用**選項 B**（在已能讀取各 repo 的私有環境排程執行 CLI）。選項 A（`workflow_call`）保留為「之後需要再開」。
4. **清單外 repo**：本版不另做「`--repos` 清單外還有已合併 PR」的提示，列入已知限制。
5. **PR 切分**：本單為 `層級:c`（2 個 PR：`PR-1`、`PR-2`；本單不做 `PR-3`）。

輸出內容：
- 時間窗內已合併 PR 總數、母數、不合規數、豁免數、排除數、未驗數。
- 不合規逐筆清單（含 repo、PR 編號、合併時刻、失敗的 check key 與規則原因）。
- 豁免與非主線分支另計（不計入母數，也不靜默丟棄；但豁免 PR 若 CI 紅燈仍留在母數並判不合規）。
- 附註（表外檢查、未啟用規則、同家族同 session 豁免筆數、無法驗證／截斷項目、額度診斷）。

非目標：
- 不在公開 repo 複製或維護第二份規則表或判定程式。
- 不自動修改、關閉或留言於任何 PR。
- 不讀系統時鐘（時間窗與判定日皆由輸入決定）。
- 不觸碰或寫入規則 repo 的本機 clone（含禁止產生 `__pycache__`）。

---

## 2. 模組切割、依賴方向與重用清單

本命令放在 `mcq-weekly`（既有「需要 `gh`、節流、原子發佈」的位置）；`mcqreport` 維持純離線工具。

| 模組 | 職責 | 不做 |
|---|---|---|
| `mcqweekly/rules_source.py` | 唯一碰規則 repo 的地方：檢查乾淨與非 shallow、單檔載入模組與規則表、介面簽名檢查、歷史 `models.json`、推導計入鍵 | 不呼叫 `gh` |
| `mcqweekly/compliance.py` | 純函式：判定結果加設定 → 分類、彙總、恆等式檢查、JSON／Markdown 渲染 | 不做 I/O |
| `mcqweekly/collect_compliance.py` | 逐 repo 列舉 PR、抓資料（含合併前 CI 與 attempt）、呼叫 `evaluate_pr`、寫快照與發佈 | 不含判定規則 |
| `mcqweekly/cli.py` | 新增 `merge-compliance` 子命令 | 不含業務邏輯 |

- **依賴方向**：`cli → collect_compliance → {rules_source, compliance, pacing, fsio, repos, safety}`；`compliance` 不反向依賴任何模組。
- **重用既有元件**：
  - `mcqweekly.pacing.Pacer(stop_on_rate_limit=True)`
  - `mcqweekly.safety.private_location`（只對 `--work` 強制）
  - `mcqweekly.fsio.{render, ensure_private_dir, write_new_file, replace_atomically}`
  - `mcqweekly.shared.next_run_dir`
  - `mcqweekly.repos.load_repos`（kind `mcq-weekly-repos`）
  - `mcqreport.common.parse_utc`
- **PR 資料與檔清單**：直接呼叫官方 `merge_check.fetch_pr_data` 與 `fetch_pr_files`，將 `gh_runner` 接到 `Pacer`，避免自行轉接漏掉 `createdAt`／`mergedAt`（會讓合併後補貼的審查被計入，屬 fail-open）。`baseRefName` 不在 `fetch_pr_data` 回傳內，由列舉查詢取得；CI 依 C-3 自行抓取。
- **信任邊界**：本工具會載入並執行 `--rules-repo` 內的 Python 檔案，只能指向呼叫端信任的本機唯讀 clone。

- **SOLID**：S 符合（規則載入、純分類、I/O 編排、CLI 各一模組）。O 符合（新增規則鍵只改規則表）。L 不適用（無繼承）。I 符合（`compliance` 只收判定結果與設定）。D 部分符合：`collect_compliance` 直接用官方函式，不另立抽象；外部介面集中在 `rules_source` 檢查。
- **捨棄方案**：把 `merge_check.py` 複製進本 repo（公開私有內容、兩份會分歧）；放 `mcqreport`（它是離線工具）；沿用拋棄式手動腳本（歷史 `models.json` 可能靜默取到現行版）；選項 A（見 §4）。
- **估計（推論）**：實作約 500–650 行，測試約 700 行。
- **風險與未決**：上游 Python 介面沒有版本承諾（PMO）；排程主機與憑證（PMO）。

---

## 3. 契約總覽（可寫成轉紅測試）

### C-1：CLI 介面、獨立 `--work` 與時間窗（不讀時鐘）

```text
mcq-weekly merge-compliance \
  --repos <repos.json> \
  --rules-repo <規則 repo 本機唯讀 clone 路徑> \
  --from <UTC ISO8601> \
  --to <UTC ISO8601> \
  --work <私有輸出目錄> \
  [--config <呼叫端設定 JSON>] \
  [--owner-approvals <同意紀錄 JSON>] \
  [--offline] \
  [--min-interval 3] \
  [--min-remaining 2500]
```

- `--repos` 必填，重用 `mcqweekly.repos.load_repos`（kind `mcq-weekly-repos`）；大小寫不分重複或空清單 → exit `2`。輸出 JSON 必須記錄 repo 清單。
- `--from`（含）與 `--to`（不含）須為有效 UTC 時間戳（`YYYY-MM-DDTHH:MM:SSZ`）且 `from < to`（經 `parse_utc`）；缺漏、格式錯或 `from >= to` → exit `2`，不呼叫 `gh`。
- 程式不讀系統時鐘；傳給 `evaluate_pr` 的 `current_date` 固定為該 PR 的合併日 `mergedAt[:10]`（絕不呼叫 `utc_today()` 或 `datetime.now()`）。
- `private_location()` **只對 `--work` 強制**：若 `--work` 解析 realpath 後位於任何 git worktree 內 → exit `2` `private_in_repo`（在任何 `gh` 呼叫之前）。`--config`、`--owner-approvals` 不受此限（允許放在私有 repo checkout 內）。
- **獨立 `--work`**：不可與 `mcq-weekly collect` 共用 `--work`。開跑時若 `<work>/out.json` 已存在且其指向的 run 不是本命令的 kind（`mcq-merge-compliance`）→ exit `2` `work_in_use`，避免覆寫 `collect` 指標。
- 權限：輸出目錄 `0700`、檔案 `0600`，沿用原子發佈協定（寫入 `runs/<NNN>/`，再以 `os.replace` 切換 `out.json`）。
- stderr 摘要行只印計數，不印 repo 名、PR 編號、標題或 `detail`。

### C-2：重用官方判定、介面保護與規則表推導（fail-closed）

- **載入與乾淨檢查**（在任何 `gh` 呼叫之前執行）：
  - `git -C <rules-repo> rev-parse --is-shallow-repository` 為 `true` → exit `2` `rules_repo_shallow`（不逐筆標 `unverified`）。
  - `git -C <rules-repo> status --porcelain -- pmo/` 非空 → exit `2` `rules_repo_dirty`（避免記錄的 `rules_repo_commit` 與實際執行程式不符）。
  - 匯入時設定 `sys.dont_write_bytecode = True`，並以 `importlib.util.spec_from_file_location` 載入單一檔案 `pmo/merge_check.py`，不修改 `sys.path`。
  - 以 `inspect.signature` 檢查必要介面：`load_rules_data`、`fetch_pr_data`、`fetch_pr_files`、`is_rule_active` 與 `evaluate_pr`（必須接受 `rules_data`、`current_date`、`owner_approval`、`pr_files`）；缺少或簽名不符 → exit `2`。（`load_models_data` 只吃路徑，不列為必要介面。）
  - 規則表必須經 `load_rules_data(path)` 載入（保留上游型別檢查），且 `schema_version` MAJOR 為 `1`。
- **計入不合規的 check key 由規則表推導，任一異常一律 exit `2`**：
  - 生效規則：`core == true`，或 `merge_check.is_rule_active(rule, <日期>)` 為真。判某 PR 時日期取 `mergedAt[:10]`，該 PR 的計入鍵是生效規則 `target_check_key` 的聯集。`counted_check_keys` 以 `--to` 前一秒的日期推導（生效狀態隨日期只增不減，即整週聯集）。`notes.inactive_rules` 是該日期仍不生效的 rule id。上述 exit `2` 條件 3、4 以此集合判定。
  1. 任一 rule 缺 `target_check_key`（非空字串）或 `core`（布林）。
  2. 任一 `core == true` 的規則其 `enabled` 不是 `true`。
  3. 生效規則推導出的任一 check key 不在 `evaluate_pr` 回傳的 `checks` 內。
  4. 推導出的計入集合為空。
  5. `checks[*].status` 出現 `pass`、`fail`、`warn` 以外的值。
  - `target_check_key` 支援半形逗號 `,` 分隔多鍵，去空白後取聯集。
  - `checks` 中出現、但未被任何規則引用的鍵（目前為 `lean_line`）**不計入不合規**，改列入 `notes.extra_checks_not_counted`。
- **執行隔離**：單筆 PR 呼叫 `evaluate_pr` 若拋出任何例外 → 該筆標記 `unverified`（原因 `evaluate_error`），exit `3`。
- 輸出記錄：`rules_version`、`rules_schema_version`、`rules_repo_commit`（完整 40 碼 SHA）、`rules_repo_committed_at`（UTC ISO8601）、`counted_check_keys`（排序陣列）。

### C-3：歷史模型輪換表（`models.json`）與合併前 CI

- **歷史 `models.json`**：
  - 以 `git -C <rules-repo> rev-list -1 --first-parent --before=<mergedAt> HEAD -- pmo/models.json` 查詢（加 `--first-parent` 避免 merge commit 帶入日期較早的分支 commit）。
  - 回傳空 SHA → 該 PR 標記 `unverified`（原因 `models_history_unavailable`），**絕不**以空 SHA 呼叫 `git show` 或退回 `HEAD` 版本。
  - 取得 SHA 後以 `git show <sha>:pmo/models.json` 讀取並用 `json.loads` 解析（依 `<sha>` 快取）。
  - 解析失敗，或頂層缺少 `models`、`bands.REV`、`chains` 任一 → 該 PR 標記 `unverified`（原因 `models_history_invalid`）。
- **合併前 CI（使用 `gh run list`，非 check-runs）**：
  - 呼叫 `gh run list --repo <repo> --commit <head> --limit 100 --json databaseId,name,status,conclusion,createdAt,attempt,startedAt,updatedAt`。
  - 回傳筆數等於 `100`（達上限）→ 該 PR 標記 `unverified`（原因 `ci_truncated`）。
  - 查詢失敗 → 該 PR 標記 `unverified`（原因 `ci_fetch_failed`），**絕不可餵空清單**（空清單在目前規則為 `warn`，等同合規）。
  - 丟掉 `createdAt >= mergedAt` 的 run。
  - 對每個保留的 run 取「合併前最後一個 attempt」：`attempt == 1` 時就是該 run（用 run list 的 `status`、`conclusion`、`updatedAt`）；`attempt > 1` 時查 attempts API，取 `run_started_at < mergedAt` 的最後一個。該 attempt 未完成或完成時的 `updated_at > mergedAt` → 餵 `status: "in_progress", conclusion: null`。任一 attempts 查詢失敗 → `unverified`（`ci_fetch_failed`）。
  - `check_ci_runs` 將 `skipped`／`neutral` 也判 `fail` 屬官方行為，原樣沿用。

### C-4：豁免、排除、分類順序與設定檔 Schema

**分類順序固定**：`excluded` → `unverified` → `exemptions`（僅限計入的 check key 全部非 `fail` 時）→ 母數（`population`）。

**恆等式**（程式與測試必須斷言）：
`total_merged == population + count(exemptions.data_only_pr) + count(exemptions.bot_owner_approval) + count(excluded) + count(unverified)`

**`--config` JSON Schema**：
```json
{
  "kind": "mcq-merge-compliance-config",
  "schema_version": 1,
  "excluded": [
    {
      "repo": "acme/widgets",
      "base_ref": "data/auto",
      "author": "app/github-actions",
      "path_prefixes": ["data/v1/"],
      "reason": "automated data branch"
    }
  ]
}
```
- `author` 與 `path_prefixes` 為選填；未知鍵 → exit `2`。
- 若規則指定 `path_prefixes`，必須**全部**變更檔都命中才排除；變更檔清單取不全時不排除（改走 `unverified`）。

**`--owner-approvals` JSON Schema**：
- 鍵為 `<repo>#<pr>`（小寫），值為 `{"approval_id": "...", "head": "<40 碼 SHA>"}`。
- 只有 `head` 與 PR 的 `headRefOid` 相同時才將 `approval_id` 傳入 `evaluate_pr`。本版不重驗 `approval_id` 真偽（寫入限制與 `notes`）。

**豁免遇 CI 紅燈（重要）**：
- `data_only_pr`（來自規則表）與 `bot_owner_approval`（作者名單來自規則表、同意 id 來自 `--owner-approvals`）只免除五項審查檢查，`ci` 照判。
- 只有當計入的 check key **全部非 `fail`** 時，該 PR 才進入 `exemptions` 並移出母數。
- 若命中豁免但 `ci`（或其他計入鍵）為 `fail`，該 PR **留在母數並列入 `non_compliant`**，該筆額外加上 `exemption` 欄標明命中的豁免類型。

### C-5：逐 repo 列舉、對半切窗、Fail-Closed 與額度節制

- **逐 repo 列舉（含對半切窗）**：
  - 依 `--repos` 清單逐 repo 查詢時間窗內已合併 PR；單一 repo 列舉失敗記入 `notes.repo_errors` 並使 exit 為 `3`。
  - 單 repo 搜尋回滿 `1000` 筆時，將該 repo 的時間窗對半切割遞迴再查；以 `repo#pr` 去重，並用 `mergedAt` 做精確 `[from, to)` 過濾。
  - 若切到不可再切（例如單秒）仍回滿 `1000` 筆，標記 `truncated: true`。
- **`truncated` 或 `notes.repo_errors` 非空時**：仍寫檔，`complete: false`，`summary.total_merged`、`population`、`non_compliant` 為 `null`（受影響 repo 的 `by_repo` 同樣處理），exit `3`。只有 `unverified` 時 `complete` 維持 `true`，數字照列，exit `3`。限流中止：不切換 `out.json`，exit `3`。
- **各來源上限**（回傳筆數等於上限即視為取不全 → `unverified`）：
  - 搜尋：`1000`（先對半切窗，無法再切才 `truncated`）。
  - CI run list：`100`。
  - 變更檔清單：`fetch_pr_files` 分頁全取，筆數與 `changedFiles` 不符即 `unverified`。
  - 單筆 PR API／`evaluate_pr` 失敗 → 記 `unverified`，exit `3`。
- **額度節制**：沿用 `Pacer`（`--min-interval` 預設 `3`、`--min-remaining` 預設 `2500`）。遇 rate limit（429 / 含 rate limit 的 403 / GraphQL `RATE_LIMITED`）立即中止、不重試，exit `3`。
- **離線模式與快照**：每次線上與離線執行都將列舉結果、PR 資料、CI、檔清單寫入 `runs/<NNN>/input.json`。`--offline` 零 `gh` 呼叫，讀取 `out.json` 指向的那份 `input.json`；若 `window` 或 `repos` 不符 → exit `2`。

### C-6：輸出 Schema 與可讀摘要

JSON 輸出（`kind: "mcq-merge-compliance"`, `schema_version: 1`）：

```json
{
  "kind": "mcq-merge-compliance",
  "schema_version": 1,
  "complete": true,
  "window": { "from": "2030-01-01T00:00:00Z", "to": "2030-01-08T00:00:00Z" },
  "repos": ["acme/widgets"],
  "rules_version": "2030-01-01.1",
  "rules_schema_version": "1.0.0",
  "rules_repo_commit": "0000000000000000000000000000000000000000",
  "rules_repo_committed_at": "2030-01-01T00:00:00Z",
  "counted_check_keys": ["author", "ci", "different_family", "review_comment", "review_score_band"],
  "summary": {
    "total_merged": 100,
    "population": 90,
    "non_compliant": 3,
    "exempt_total": 4,
    "excluded_total": 5,
    "unverified_total": 1
  },
  "by_repo": {
    "acme/widgets": {
      "total_merged": 100,
      "population": 90,
      "non_compliant": 3,
      "exempt_total": 4,
      "excluded_total": 5,
      "unverified_total": 1
    }
  },
  "non_compliant": [
    {
      "repo": "acme/widgets",
      "pr": 42,
      "merged_at": "2030-01-02T00:00:00Z",
      "head_ref_oid": "1111111111111111111111111111111111111111",
      "failed_checks": ["review_comment"],
      "details": { "review_comment": "..." },
      "exemption": null
    }
  ],
  "exemptions": {
    "data_only_pr": [
      { "repo": "acme/widgets", "pr": 20, "merged_at": "2030-01-03T00:00:00Z", "head_ref_oid": "2222222222222222222222222222222222222222" }
    ],
    "bot_owner_approval": [
      { "repo": "acme/widgets", "pr": 21, "merged_at": "2030-01-04T00:00:00Z", "head_ref_oid": "3333333333333333333333333333333333333333", "approval_id": "apr-1" }
    ]
  },
  "excluded": [
    { "repo": "acme/widgets", "pr": 10, "base_ref": "data/auto", "reason": "automated data branch" }
  ],
  "unverified": [
    { "repo": "acme/widgets", "pr": 11, "reason": "ci_truncated" }
  ],
  "notes": {
    "extra_checks_not_counted": { "lean_line": 0 },
    "inactive_rules": ["no_ci_fail_for_non_doc"],
    "same_family_waiver_count": 0,
    "owner_approval_unverified": true,
    "repo_errors": {},
    "truncated": false
  }
}
```

- 同份輸入（時間窗、repo 清單、規則 repo commit、快照）必須產出位元組相同的 JSON（`sort_keys=True`、縮排 2、UTF-8、結尾換行）。
- Markdown 摘要（`compliance.md`）列出：時間窗、規則版本／commit／時間、總數／母數／不合規數、`by_repo` 各 repo 統計、另計明細、附註。

---

## 4. 每週固定產出的觸發方式（已定選項 B）

- **選項 B（採用）**：在已具備各 repo 唯讀權限的私有環境排程執行 `mcq-weekly merge-compliance`，使用獨立 `--work` 目錄。不新增長效跨 repo secret、不必在 CI 做私有 repo 完整歷史 checkout。
- **選項 A（之後需要再開）**：可重用 `workflow_call` 供私有呼叫端排程呼叫（註：呼叫端的 `GITHUB_TOKEN` 僅涵蓋呼叫端自身 repo，跨 repo 需額外 PAT／App token）。

**外部配合項（不在本 repo 範圍內，需由 PMO 協調開單）：**
1. 排程主機與執行者（確認既有每週排程是否已跑 `mcq-weekly`）。
2. 非 shallow、每次執行前更新的規則 repo 本機唯讀 clone。
3. 私有 `--repos` 清單、`--config` 排除設定與 `--owner-approvals` 匯出。
4. 產出存放位置與讀取權限。
5. （建議，不擋本單）規則 repo 宣告 `evaluate_pr`／`fetch_pr_data`／`fetch_pr_files` 與 `core`／`target_check_key` 有外部讀者，變更前通知。

---

## 5. 對齊私有基準與差異原因分類

基準數字與逐筆清單存放於**私有端基準檔**（不進本公開 repo）。重現與比對是私有端的驗收步驟，不新增 CLI 旗標。

若對比結果不一致，差異報告須將每筆差異歸類至下列原因之一：
1. `window_or_visibility`：時間窗邊界或憑證可見 repo 集合不同。
2. `rules_version_diff`：規則 repo commit 或 `rules_version` 不同。
3. `baseline_models_not_historical`：基準端未取合併當時的歷史 `models.json`。
4. `ci_source_diff`：CI 來源不同（例如基準用 check-runs 且將 `skipped`／`neutral` 視為通過，而 `check_ci_runs` 判 fail）。
5. `ci_cutoff_diff`：CI run 合併前截點或重跑 attempt 處理不同。
6. `extra_check_diff`：表外檢查（例如 `lean_line`）是否計入不同。
7. `exempt_definition_diff`：豁免 PR 遇 CI 紅燈時，是否仍移出母數不同。
8. `exemption_config_diff`：`--owner-approvals` 或非主線分支排除設定不同。
9. `truncation_diff`：留言或變更檔清單是否因分頁上限截斷不同。

---

## 6. 已知限制

- **清單外 repo**：本版只統計 `--repos` 內列出的 repo，不額外提示清單外還有已合併 PR。
- **CI 合併前截點為近似值**：attempt 的 `updated_at` 並非精確的完成時間，用於判定「合併時尚未完成」僅為近似。
- **額度檢查範圍**：`--min-remaining` 只檢查 REST `core` 額度，`gh pr list`／`gh pr view` 走 GraphQL；遇 GraphQL 限流仍依錯誤訊息中止。
- **統計不等於 merge 閘門重放**：`evaluate_pr` 不含 `merge.py` 的審查者 id、同家族同 session 查證與本人同意有效性檢查（本版僅記 `same_family_waiver_count` 與 `owner_approval_unverified: true`）。
- **事後編輯**：PR 內文與留言若在合併後被編輯，讀取到的是最新內容。
- **口徑差異**：規則表與判定程式使用 clone `HEAD`，只有 `models.json` 取合併當時版本。

---

## 7. 測試策略與 PR 切分

### 測試（合成資料，不碰真實 repo）
使用合成的假規則模組（`fake_rules_repo` fixture，含最小 `pmo/merge_rules.json`、`pmo/merge_check.py`、`pmo/models.json` 與假 git 歷史）與合成 PR JSON：
- **C-1**：缺 `--repos`／時間參數、非法時間、`from >= to`、`--work` 在 git worktree 內、`out.json` 非本 kind（`work_in_use`）→ exit `2` 且零 `gh` 呼叫；驗證傳給 `evaluate_pr` 的 `current_date == mergedAt[:10]` 且不呼叫 `utc_today()`。
- **C-2**：shallow clone → exit `2` `rules_repo_shallow`；dirty clone → exit `2` `rules_repo_dirty`；缺介面或簽名不符 → exit `2`；`core` 規則 `enabled != true`、缺 `target_check_key`／`core`、計入鍵不在 `checks`、計入集合為空、非法 `status` → exit `2`；表外檢查（如 `lean_line`）只進 `notes.extra_checks_not_counted`。
- **C-3**：假 git repo 合併前後不同版 `models.json`（含 `--first-parent` 案例）取合併前版本；回空 SHA 或缺關鍵欄位標 `unverified`；`attempt == 1`、`updatedAt` 晚於 `mergedAt`、結果 success → `ci` 判 `fail`；CI 合併後重跑轉綠仍判 `fail`；CI 查詢失敗或達 100 筆上限標 `unverified`（絕不餵空清單）。
- **C-4**：豁免 PR 若 CI 紅燈仍留在母數並進 `non_compliant`（附 `exemption` 欄）；`--config` 未知鍵 exit `2`；`--owner-approvals` 的 `head` 不符不套用；恆等式與分類順序驗證。
- **C-5**：單 repo 滿 1000 筆時對半切窗、去重、精確 `[from, to)`；切到不可再切仍滿 → `truncated: true`、`complete: false`、`population`／`non_compliant` 為 `null`、exit `3`；repo 列舉失敗 → `complete: false`、`notes.repo_errors` 非空、`summary.total_merged`／`population`／`non_compliant` 為 `null`、exit `3`；GraphQL rate limit（含 stderr 訊息）立即中止並 exit `3`；`--offline` 重放 `input.json` 且 `window`／`repos` 不符時 exit `2`。
- **C-6**：相同輸入兩次執行，JSON 與 Markdown 位元組相同；`by_repo` 與 `notes` 完整。
- **私有端驗收**：在私有環境以真實規則 repo clone 執行一次，比對基準檔（結果不進本公開 repo）。

### PR 切分（`層級:c`，共 2 個 PR）

| PR | 範圍 | 契約 |
|---|---|---|
| **PR-1** | `rules_source.py`、`compliance.py`、假規則 repo fixture 與單元測試（不掛 CLI、不呼叫 `gh`） | C-2、C-3（`models.json` 部分）、C-4、C-6 |
| **PR-2** | `collect_compliance.py`、`cli.py` 子命令、CI 截點與 attempt 處理、快照與發佈、`docs/weekly-driver.md` 一節、README `Unreleased`（必要時改 `pacing.py`，不改既有命令行為） | C-1、C-3（CI 部分）、C-5 |

- PR-2 依賴 PR-1。本單不做 PR-3（`workflow_call`）。
