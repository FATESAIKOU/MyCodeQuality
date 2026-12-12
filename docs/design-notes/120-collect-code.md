# #120 `mcq-weekly collect-code` 跨 Repo Code Artifact 收集與週報串接設計

- **狀態**：設計草案（對應 `origin/main` `ccf872f`）
- **相關文件**：
  - [docs/weekly-driver.md](../weekly-driver.md)（`mcq-weekly collect` 驅動契約）
  - [docs/periodic.md](../periodic.md) §4（code artifact 命名與 `index.json`）
  - [docs/design-notes/109-architecture-score.md](109-architecture-score.md) §3.4、§6.1、§10（`mcq-report arch-weekly` 介面與契約）

---

## 0. 目標與範圍

讓跨 repo 架構週報不需人工下載與組裝 `artifacts.json`：由 `mcqweekly` 新增 `collect-code` 子指令，自動向各 repo 收集 `mcq-code--...` artifact、安全解壓並驗證 `index.json` 與 `qmetrics-repo.json`、組裝 `mcq-report arch-weekly` 所需的輸入目錄（`artifacts.json` ＋各 artifact 子目錄），並在同一指令內串接執行 `arch-weekly` 產出週報 JSON 與 Markdown，供中央每週排程直接呼叫。

本設計**不修改**既有設計文件（`109-architecture-score.md`、`docs/periodic.md` 等）；若實作時需對既有契約做選擇或調整，統一列於 [§8 需要決定的事](#8-需要決定的事)。

---

## 1. CLI 介面與參數設計

### 1.1 子指令名稱與參數

在 `mcq-weekly` 新增單一一站式子指令 `collect-code`（對齊既有 `mcq-weekly collect` 的一站式模式：收集→驗證→出表→原子發佈）：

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
  [--min-interval 3] \
  [--min-remaining 2500]
```

| 參數 | 必填 | 預設 | 設計決定與理由 |
|---|---|---|---|
| `--repos` | 是 | — | `mcq-weekly-repos`（`schema_version: 1`）JSON 檔，沿用 `mcqweekly.repos.load_repos` 驗證。 |
| `--week` | 是 | — | 目標 ISO 週（`YYYY-Www`）。使用 `--week` 而非 `--from/--to`：直接對齊 `mcq-report arch-weekly --week`，由 `mcqreport.arch_weekly.parse_iso_week` 解析為 UTC 週一 `00:00:00Z` 至下週一 `00:00:00Z`（左閉右開），避免呼叫端傳入非 ISO 週邊界的日期區間。不讀系統時鐘。 |
| `--work` | 是 | — | 私有工作目錄，沿用 `safety.private_location` 檢查（必須位於任何 git 工作樹之外，否則 exit 2 `private_in_repo`）。 |
| `--prev` | 否 | `None` | 前一 ISO 週的 `mcq-arch-weekly` JSON 檔。處理方式見 §1.2。 |
| `--task-table` | 否 | `None` | 同週 `mcq-weekly-table` JSON（`schema_version` 1 或 2）。傳入時透傳給 `arch_weekly.render_md(..., task_table=...)`，於同一份 `arch-weekly.md` 並列輸出任務品質週表與架構分數週報（不修改 `table.json`）。 |
| `--collect-only` | 否 | `False` | 僅完成收集、驗證與組裝 `artifacts.json`（不執行 `arch-weekly` 出表，且不切換 `out.json`），供除錯或外部手動呼叫 `mcq-report arch-weekly --artifacts ...` 時使用；exit code 仍依收集／驗證結果決定（全部成功 exit 0、部分失敗／全過期／rate limit exit 3、參數或快取／離線錯誤 exit 2）。 |
| `--offline` | 否 | `False` | 零 `gh` 呼叫：僅讀 `<work>/manifests/code-<key>.json`、已快取的 `<work>/artifacts/<id>/` 與已快取的 commit 日期（不重新截斷）。 |
| `--max-candidates-per-week` | 否 | `5` | 整數 `1`–`50`（非法值 → `bad_arguments` exit 2）。先依 `artifact_name` 去重，再依 `(repo, 名稱日期所屬 ISO 週)` 分組，每組只保留 `created_at` 最新的 `K` 份（同分時 `artifact_name` 升冪）。 |
| `--min-interval` | 否 | `3` | 沿用 `cli.add_pacing`（`min_interval_value`，有限非負數），每次 `gh` 呼叫（`gh api rate_limit` 除外）間隔秒數。 |
| `--min-remaining` | 否 | `2500` | 沿用 `cli.add_pacing`（`min_remaining_value`，非負整數），core remaining 低於此值時暫停至 reset（最多 3 次）。 |

### 1.2 `--prev` 與前一週資料的處理

- **若呼叫端顯式傳入 `--prev <path>`**：
  - 使用 `mcqreport.arch_weekly.load_prev_report(args.prev, window["prev_iso_week"])` 驗證其為 `mcq-arch-weekly` v1 且 `window.iso_week == prev_iso_week`（不符則 exit 2 `bad_prev_report`）。
  - 此時 `collect-code` **只需收集目標週 `--week`** 的 code artifacts，不需額外下載前一週 artifact。
- **若省略 `--prev`**：
  - 考量中央排程在 GitHub Actions 上通常使用全新的 `$RUNNER_TEMP` 作為 `--work`，若只從 `--work` 找上次 run，在無持久化快取的 CI 環境下 `delta_vs_prev_week` 會永遠退化為 `missing_prev_week`。
  - 因此決定：**未傳 `--prev` 時，`collect-code` 將收集窗口自動擴展為 `[prev_week.from, curr_week.to)`（涵蓋前一週與本週兩個 ISO 週）**，把兩週候選一併寫入本次 `artifacts.json` 並交由 `arch_weekly.build_arch_weekly(..., prev_report=None)` 依設計 109 §10.2 自動解析 `prev_iso_week`。（由於 `gh api repos/{repo}/actions/artifacts` 依 repo 保留設定回傳 artifact 列表且列表未經截斷檢查，擴展收集窗口**不會增加任何列表 API 呼叫**，僅在冷快取下多下載各 repo 前一週經 `artifact_name` 去重後的未過期候選。）
  - 若於同一持久化 `--work` 重複執行，`<work>/artifacts/<id>/` 快取會直接命中，前一週下載為 0 次。

### 1.3 `--work` 目錄結構與輸出佈局

沿用 `mcq-weekly collect` 的私有目錄與原子發佈協定（目錄 `0700`、檔案 `0600`、禁止 symlink）：

```text
<work>/
  artifacts/<id>/                  # 共用快取（與 task collect 共用 id 空間，不衝突）
    index.json
    qmetrics-repo.json
  commits/<repo_slug>__<rev>.json  # committed_at 快取（見 §3.3）
  manifests/code-<key>.json        # 離線清單（沿用 manifest_key(lo, hi, repos)；傳 --prev 與否收集窗口 [lo, hi) 不同，故 key 自動分開）
  runs/<NNN>/
    artifacts/                     # 供 mcq-report arch-weekly --artifacts 使用的完整輸入目錄
      artifacts.json               # kind: "mcq-code-artifacts", schema_version: 1
      <id>/ -> 複製自 ../../artifacts/<id>/ 內已驗證檔案（定案使用複製而非硬連結，避免與快取共用 inode；禁止 symlink）
    arch-weekly.json               # mcq-arch-weekly v1（--collect-only 時省略）
    arch-weekly.md                 # Markdown 週報（--collect-only 時省略）
    run.json                       # 診斷統計（gh_calls, gh_api_calls, downloads, cache_hits, failed, exit_code...）
  out.json                         # {"current": "runs/<NNN>"}，原子切換（--collect-only 時不建立亦不切換）
```

> **注意**：`mcqreport.arch_weekly._check_safe_rel_path` 嚴格禁止 `path` 穿越任何 symlink，因此 `runs/<NNN>/artifacts/<id>/` 不可使用 symlink；實作上於 `runs/<NNN>/artifacts/<id>/` 寫入已驗證的檔案副本（`index.json` 與 `qmetrics-repo.json` 通常僅數 KB，且權限設為 `0600`），確保 `runs/<NNN>/artifacts/` 為完全獨立、可單獨交付給 `mcq-report arch-weekly --artifacts` 的標準目錄。

---

## 2. 與既有 `collect` 的重用邊界與相依方向

### 2.1 套件相依方向

- **`mcqreport`**：維持 **stdlib only**、不連網、不讀時鐘、**不 import `mcqweekly`、`qmetrics` 或 `taskquality`**（`src/mcqreport/arch_weekly.py` 已遵守此邊界）。
- **`mcqweekly`**：目前已經 import `mcqreport`（`common`、`names`）與 `taskquality`；`collect-code` 直接從 `mcqreport.arch_weekly` 匯入 `parse_iso_week`、`build_arch_weekly`、`render_md`、`load_prev_report`、`load_task_table` 等函式，並複用 `mcqreport.common`（`ToolError`、`parse_utc`、`read_json_bytes`、`read_json_file`）與 `mcqreport.names`（`repo_slug`、`split_repo`、`check_target`、`REV_RE`），不重複實作任何週報計算或 `repos.json` 規則。

### 2.2 `src/mcqweekly/` 內部共用抽取邊界

將 `src/mcqweekly/collect.py` 中與「任務／程式碼無關」的 GitHub artifact 基礎設施抽至新模組 `src/mcqweekly/_artifacts.py`（不改變既有 `collect.py` 的公開行為）：

| 類別 | 抽取共用（放入 `_artifacts.py` 或沿用既有模組） | 各自保留（`collect.py` vs `collect_code.py`） |
|---|---|---|
| **節流與額度** | 沿用 `pacing.py`（`Pacer`、`RateLimitStop`、`QuotaStop`、`default_bytes_runner`）、`shared.py`（`Counting`、`next_run_dir`） | — |
| **隱私與檔案 I/O** | 沿用 `safety.py`（`private_location`）、`fsio.py`（`ensure_private_dir`、`fsync_dir`、`render`、`replace_atomically`、`write_new_file`） | — |
| **Repo 清單** | 沿用 `repos.py`（`load_repos`、`is_v1`） | — |
| **Artifact 列表** | `LIST_ARGV`、`normalize_artifact`、`parse_artifact_pages`、`list_artifacts` | — |
| **Zip 安全解壓與快取** | `SAFE_FILE_RE`、`MAX_ZIP_BYTES`、`MAX_MEMBER_BYTES`、`MAX_TOTAL_BYTES`、`extract_zip`、`_read_member`、`_tighten`、`ArtifactFail`、快取命中/重抓/離線骨架（傳入 `verify_fn` callback） | — |
| **Manifest 原子安裝** | `_install_manifest` | manifest `kind` 與內容結構（task 含 `population`；code 含 `commits` 日期快取或 `artifacts`） |
| **篩選與驗證** | — | task：`choose_artifacts`（`mcq-task--...`、`final > prov`）、`verify_artifact`（`snapshot` + `config`）、`load_population`（`gh issue list`）<br>code：`choose_code_artifacts`（`mcq-code--...`）、`verify_code_artifact`（`qmetrics-repo.json`） |

---

## 3. 選取、驗證與 `committed_at` 取得方式

### 3.1 名稱預篩與候選保留策略

- **名稱只用來篩，不作為信任依據**（對齊 `docs/periodic.md` §4）：
  - 格式：`mcq-code--<owner>.<repo>--<target>--<YYYYMMDD>--<rev 7>`（`src/mcqreport/names.py` `code_name`）。
  - 預篩正規式：`rf"mcq-code--{re.escape(repo_slug(repo))}--([A-Za-z0-9._-]+)--([0-9]{{8}})--([0-9a-f]{{7}})"`，且 `<target>` 不可為 `.` 或 `..`（對齊 `check_target`），`<YYYYMMDD>` 須為合法日期且落入收集日界 `[collect_from.date(), collect_to.date())`。
- **先依 `artifact_name` 去重，再保留窗內全部未過期候選**：
  - 下載前先依 `artifact_name` 去重（同名多筆時取 `created_at` 最新者），再對去重後所有未過期（`expired == False`）且名稱符合的候選進行下載、驗證並寫入 `artifacts.json`。
  - **理由**：(1) workflow re-run 會以同一 `(repo, target, date, rev7)` 名稱重新上傳新 `id` 的 artifact，且 `arch_weekly.select_repo_artifact` 排序鍵為 `(committed_at DESC, artifact_created_at DESC, artifact_name ASC, path ASC)`（同名同 `rev` 具相同 `committed_at`），故下載前依 `artifact_name` 取 `created_at` 最新者與 `select_repo_artifact` 排序相容，並可避免重複下載與重複查詢 `commits/{rev}`；(2) 同一 repo 可能有多個 `target` 或同日多次 commit，`collect-code` 應保留去重後的全部候選讓 `arch-weekly` 單一權威執行選取，避免兩處重複實作或與 `committed_at` 排序衝突。
  - 若某 repo 在窗內有符合名稱的 artifact 但**全部已過期**，於 `run.json` 記錄為 `expired`（`arch-weekly` 端則呈現 `missing_artifact`）。
  - **修訂（PM 裁決：每週每 repo 候選數上限）**：真實 10 repo 實算顯示單一高頻 push repo 在兩週窗內可達約 156 份 code artifact，全數下載＋查 commits 在 3 秒節流下單一 repo 即超過 15 分鐘。因此改為：**先依 `artifact_name` 去重（同前），再依 `(repo, 名稱日期所屬 ISO 週)` 分組，每組只保留 `created_at` 最新的 `K` 份（`--max-candidates-per-week K`，整數 `1`–`50`，預設 `5`；同分時 `artifact_name` 升冪）**；其餘不下載、不查 commits，計入 `run.json` 的 `candidates_skipped`（每 repo 一個計數）。離線模式直接沿用 manifest 記錄的保留候選，不重新截斷。
    - **取捨與限制**：CI 在 push 時產生 artifact，最新 commit 的 artifact 通常 `created_at` 最新，`arch-weekly` 依 `committed_at DESC` 取代表；`K=5` 對偶發的舊 commit 重跑留有餘裕。但若舊 commit 在同一週內被重跑超過 `K` 次且 `created_at` 比最新 commit 還新，截斷後可能漏掉真正最新 commit 的 artifact。
    - **#174 修訂**：上限單位改為每 `(repo, target, 名稱日期所屬 ISO 週)`（原為每 `(repo, 週)`），並新增 `--max-targets-per-repo`（預設 `8`；超出者不收集，列入 `run.json.targets_skipped` 且 exit 3）。見 `docs/design-notes/174-multi-target-arch.md` D-0、W-3。

### 3.2 驗證規則（只信 `index.json`）

對每個下載或命中快取的 `<work>/artifacts/<id>/` 執行 `verify_code_artifact(path, repo)`：

1. 讀取 `index.json`（不得為 symlink），驗證：
   - `kind == "mcq-report-index"`、`schema_version == 1`（嚴格整數，排除 `bool`）、`report == "code"`。
   - `repo`（大小寫無關）吻合請求的 `repo`。
   - `rev` 符合 `mcqreport.names.REV_RE`（7–40 碼小寫 hex）；`target` 通過 `check_target`。
2. 驗證 `files[]`：
   - 非空清單，每個成員 `name` 符合 `SAFE_FILE_RE`、無重複 `name`、不含 `index.json`、無重複 `kind`。
   - 目錄內無 `files[]` 之外的未列管檔案（`index.json` 除外），且無 symlink。
   - 必須包含 `name == "qmetrics-repo.json"`（`kind == "qmetrics-repo"`、`schema_version == 1`）。
   - 計算每個列出檔案的 `sha256`，須與 `files[]` 記載完全一致。
3. 讀取 `qmetrics-repo.json`，確認為合法 JSON 物件（不為 `dict` 以外型別）。
4. 任一步驟失敗 → 拋出 `ArtifactFail("verify", <code>)`，刪除損壞快取（`--offline` 下保留錯誤紀錄不重抓），**不寫入 `artifacts.json`**，不中斷其他 artifact 或其他 repo。

### 3.3 Manifest 欄位來源與 `committed_at` 精確到秒的取得方式

設計 109 §10.3.2 規定 `artifacts.json` 每筆 entry 須含五個欄位：`repo`、`artifact_name`、`committed_at`（嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`）、`artifact_created_at`（嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`）、`path`。

經查證既有實作：
- `artifact_created_at`：直接來自 GitHub `actions/artifacts` API 的 `created_at` 欄位。
- `index.json`（`src/mcqreport/index.py`）與 `qmetrics-repo.json`（`src/qmetrics/cli.py`）：依設計 109 §3.4 與 `docs/periodic.md` §4 **刻意不含任何時間戳**，僅有完整 40 碼 `rev`（commit SHA）。
- Artifact 名稱：僅包含 committer date 的 UTC 日期 `YYYYMMDD`，**不含 `HH:MM:SS`**。

因此，`committed_at` 精確到秒的取得方式決定如下：

- **決定（主方案）：查詢 GitHub Commits API 並快取於 `<work>/commits/<repo_slug>__<rev>.json`**
  - `verify_code_artifact` 從 `index.json` 取得完整 `rev` 後，先查本地快取 `<work>/commits/<repo_slug>__<rev>.json`（或離線 manifest 內紀錄）；若未命中（且非 `--offline`），經 `Pacer`（計入 `gh_calls` 與 `gh_api_calls`，受 `--min-interval` 與 `ensure_quota` 約束）呼叫：
    ```text
    gh api repos/{repo}/commits/{rev}
    ```
  - 讀取 `commit.committer.date`（GitHub REST API 回傳 ISO-8601 時間戳，可能是 `Z` 或帶時區偏移如 `+08:00`），正規化為嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`；驗證其 UTC 日期與 artifact 名稱上的 `<YYYYMMDD>` 一致（若不符則記 `ArtifactFail("verify", "committed_at_mismatch")`）。
  - **優點**：完全不需改動既有 `index.json`、`qmetrics-repo.json` 或 `.github/workflows/code-quality-report.yml`；對已發佈的所有舊 `mcq-code--...` artifact 皆可直接適用；同一 `(repo, rev)` 快取後為 0 次 API 呼叫。
  - **若 `commits/{rev}` 查詢遭 rate limit**：觸發 `RateLimitStop` 立即中止；**若查詢回傳非 rate-limit 失敗（如 404/403）**：該 artifact 記 `failed(stage="commit_date", code="gh_failed")`，其餘照跑。

> 備選替代方案（若不希望增加任何 `commits/{rev}` API 呼叫）列於 [§8 需要決定的事](#8-需要決定的事) 供裁決。

---

## 4. 失敗處理、Exit Code 與隱私契約

### 4.1 失敗隔離與 Exit Code

| 情境 | 處理方式 | Exit Code |
|---|---|---|
| 全部 repo 成功取得（含 `arch-weekly` 判定為 `not_applicable` 或 `no_modules` 的合法量測結果） | 寫入 `runs/<NNN>/`（`artifacts/artifacts.json`、`arch-weekly.json`、`arch-weekly.md`、`run.json`），原子切換 `out.json` | `0` (`EXIT_OK`) |
| 單一 repo `list_artifacts` 失敗（非 rate-limit，如 403 權限不足／網路錯） | 該 repo 記入 `run.json` `repo_reasons`，`artifacts.json` 無該 repo 項目（`arch-weekly` 標為 `missing_artifact`），其餘 repo 照跑並照常發佈 | `3` (`EXIT_INCOMPLETE`) |
| 單一 artifact 下載／zip／驗證／`commit_date` 失敗 | 該 artifact 記入 `run.json` `failed`（`stage`, `code`），不寫入 `artifacts.json`，其餘照跑並照常發佈 | `3` (`EXIT_INCOMPLETE`) |
| 某 repo 在收集窗內有符合名稱的 artifact 但全部已過期（`expired`） | 該 repo 記入 `run.json` `repo_reasons` 為 `expired`，`artifacts.json` 無該 repo 項目（`arch-weekly` 標為 `missing_artifact`），其餘 repo 照跑並照常發佈 | `3` (`EXIT_INCOMPLETE`) |
| 任一 repo 在 `arch-weekly` 結果為 `missing_artifact`、`invalid_artifact` 或 `src_failures` | 週報照常發佈 | `3` (`EXIT_INCOMPLETE`) |
| Rate limit（429、含 rate limit 的 403、GraphQL `RATE_LIMITED`）或 `QuotaStop` | `Pacer` 立即中止、不重試；中止後不再發任何 `gh` 呼叫，所有有候選但未寫入 manifest 的 repo 皆記 `rate_limited` / `quota_unknown`，已完成並寫入 manifest 的 repo 照常發佈（列表階段即限流時已列出但未下載的 repo 亦記 `rate_limited` 不補下載） | `3` (`EXIT_INCOMPLETE`) |
| 參數錯誤（`--week`、`--repos`、`--min-interval`、`--min-remaining`）、`--work` 位於 git 工作樹內、快取含 symlink、`--offline` 缺 manifest 或 manifest 損壞、`arch-weekly`／寫檔失敗 | 寫 stderr 單行 `mcq-weekly: error <code>: <msg>`；不動既有的 `out.json` 與 manifest | `2` (`EXIT_TOOL_ERROR`) |

> **Exit 3 判斷規則（定案）**：`collect-code` 一律以**逐 repo `status`** 與收集階段狀態判斷 exit code，**不讀 `arch-weekly` 的 `summary.incomplete`**（因 `summary.incomplete` 會將 `not_applicable` 與 `no_modules` 計入）。只要任一 repo 發生 `list_failed`、`rate_limited`、`quota_unknown`、artifact 下載／zip／驗證／`commit_date` 失敗、全過期 `expired`，或 `arch-weekly` 逐 repo 結果為 `missing_artifact`、`invalid_artifact`、`src_failures`，即回傳 `3`；若僅有 `not_applicable` 或 `no_modules` 則維持 `0`。

### 4.2 隱私與安全

- `--work`、`--prev`、`--task-table` 經 `safety.private_location` 檢查（解析 `realpath` 後不得位於任何含 `.git` 的工作樹內，否則 exit 2）。
- 私有 repo 的 `qmetrics-repo.json`（含模組路徑 `worst_modules[].path`）與週報輸出只落地於 `--work`（目錄 `0700`、檔案 `0600`），不進 git 樹。
- stderr 只印錯誤代碼與計數，不印 repo 模組路徑或內部明細。
- 不讀取憑證；`gh` 登入狀態由呼叫環境處理。

---

## 5. 契約編號（C-1 – C-8）

| 編號 | 契約內容（皆須有對應自動化測試） |
|---|---|
| **C-1** | `--week YYYY-Www`、`--repos`、`--min-interval`、`--min-remaining` 與 `--work` 隱私檢查在任何 `gh` 呼叫前驗證；非法輸入一律 exit 2 且 stderr 單行 `mcq-weekly: error <code>: <msg>`。 |
| **C-2** | 每個 repo 一次分頁 `list_artifacts`；名稱只用於預篩 `mcq-code--<slug>--<target>--<YYYYMMDD>--<rev7>`，先依 `artifact_name` 去重（同名取 `created_at` 最新者）再保留收集窗內所有未過期候選；全過期 repo 記錄 `expired`。 |
| **C-3** | Zip 安全解壓（拒絕 `..`、絕對路徑、反斜線、子目錄、symlink、重複檔名、超過 32 MiB zip／16 MiB 單檔／32 MiB 總量），先寫 `.tmp` 再原子更名，快取目錄 `0700`／檔案 `0600`、拒絕快取 symlink（exit 2）。 |
| **C-4** | 只信 `index.json`（`kind == "mcq-report-index"`、`schema_version == 1`、`report == "code"`、`repo` 吻合、`rev`／`target` 合法、`files[]` 含 `qmetrics-repo.json` 且 `sha256` 吻合、無未列管檔）；單一 artifact 或 repo 失敗不使整體失敗（exit 3）。 |
| **C-5** | `committed_at` 由 `gh api repos/{repo}/commits/{rev}` 取得 `commit.committer.date` 並轉為嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`（與名稱日期一致且可快取），產出符合設計 109 §10.3.2 的 `artifacts.json`（安全相對路徑）。 |
| **C-6** | 一站式呼叫 `mcqreport.arch_weekly` 產出 `arch-weekly.json` 與 `arch-weekly.md`（支援 `--prev`、未傳 `--prev` 時自動涵蓋前週、`--task-table` 並列），以 `runs/<NNN>/` ＋原子 `out.json` 發佈；發佈失敗時不動舊 `out.json` 與 manifest。 |
| **C-7** | `--offline` 零 `gh` 呼叫，使用已儲存的 manifest、快取 artifact 與快取 commit 日期重跑並驗證；缺 manifest 時 exit 2 `no_manifest`。 |
| **C-8** | 所有 `gh` 呼叫（`rate_limit` 除外）受 `Pacer` `--min-interval` 節流與 `ensure_quota`（`--min-remaining`）保護；遇 `RateLimitStop`／`QuotaStop` 立即中止、保留已完成結果照常發佈並 exit 3。 |

---

## 6. 測試計畫、實作切分與真實驗收步驟

### 6.1 測試計畫（`tests/test_weekly_collect_code.py`）

沿用 `tests/test_weekly_collect.py` 的全合成做法（`FakeGh` 文字與二進位 runner、假時鐘與假 sleeper、合成 zip，**零網路呼叫**），對應覆蓋 `C-1` 至 `C-8`：
1. 參數與隱私邊界（`C-1`）：非法 `--week`、`--work` 在 git worktree 內、非法 `--min-interval` / `--min-remaining` → exit 2、0 次 `gh` 呼叫。
2. 篩選與同週多筆保留（`C-2`）：跨週邊界、同日多 commit 與多 `target` 皆保留至 `artifacts.json`，並由 `arch-weekly` 選出最新 `committed_at`；全過期回報 `expired` + exit 3。
3. Zip 安全與快取衛生（`C-3`）：Zip Slip（`..`、子目錄）、symlink、重複檔名、超限、快取 symlink → exit 2。
4. 驗證與隔離（`C-4`）：`index.json` `report != "code"`、`repo` 不符、`qmetrics-repo.json` `sha256` 竄改、未列管檔；驗證單一 repo 失敗仍產出其餘 repo 週報並 exit 3。
5. `committed_at` 與跨時區正規化（`C-5`）：驗證 `+08:00` commit date 轉 UTC、與名稱日期不符時拒收、二次執行命中 commit 快取 0 次額外 `commits` API 呼叫。
6. 一站式發佈與並列（`C-6`）：驗證 `runs/<NNN>/artifacts/artifacts.json`、`arch-weekly.json`、`arch-weekly.md`、`out.json`；測試有 `--prev`、無 `--prev`（自動涵蓋前週）、與 `--task-table` 並列輸出。
7. 離線模式與發佈原子性（`C-7`）：線上執行後接 `--offline` 驗證位元組一致；無 manifest → exit 2 `no_manifest`。
8. Pacing 與 Rate Limit 中止（`C-8`）：`429` / `RATE_LIMITED` / `QuotaStop` 立即中止並保留已完成 repo 發佈，exit 3。

### 6.2 實作切分建議（2 個 PR）

- **PR-1（純重構，無新功能）**：將 `list_artifacts`、`extract_zip`、`_tighten`、`_install_manifest`、`ArtifactFail` 等通用邏輯從 `src/mcqweekly/collect.py` 抽至 `src/mcqweekly/_artifacts.py`，確保既有 `tests/test_weekly_collect.py` 全數通過。
- **PR-2（`collect-code` 功能與文件）**：新增 `src/mcqweekly/collect_code.py`、於 `src/mcqweekly/cli.py` 註冊 `collect-code`、新增 `tests/test_weekly_collect_code.py`、更新 `docs/weekly-driver.md`。

### 6.3 真實驗收步驟（10 Repo 與 12-11 週五 `collect` 之關係）

1. **準備 `repos.json`**：於 git 工作樹外建立 10 個 repo 的 `repos.json`（包含 `FATESAIKOU/MyCodeQuality` 與**第二個團隊內 Python repo**；其餘私有 repo 名稱不寫入公開文件）。
2. **執行 `collect-code`**：
   ```bash
   mcq-weekly collect-code --repos /path/to/repos.json --week <YYYY-Www> \
     --work "$RUNNER_TEMP/mcq-arch-work" --min-interval 3 --min-remaining 2500
   ```
   （本機驗收時 `--work` 請指定工作樹外的私有目錄，勿使用 `/tmp`。）
3. **API 用量估計（10 repo；以去重後每週候選數 $N$ 為假設）**：
   - **估計假設**：設每個 repo 每週經 `artifact_name` 去重後的未過期候選數平均為 $N$（常態每週排程 1 個 `target`、1 次 commit 時 $N \approx 1$；若當週有多個 `target` 或多次 push，下載與 `commits/{rev}` 呼叫數隨 $N$ 線性倍增）。
   - `list_artifacts`：10 repo × 1 次分頁列表 ≈ 10 次 REST。
   - 下載 zip（未傳 `--prev`、冷快取，本週＋前週各 $N$ 份）：約 $20N$ 次 REST（$N = 1$ 時約 10～20 次）。
   - `commits/{rev}`（冷快取，依去重後候選之不重複 `rev` 計）：約 $20N$ 次 REST（$N = 1$ 時約 10～20 次）。
   - **合計（冷快取）**：約 $10 + 40N$ 次 REST（$N = 1$ 時約 **30～50 次 REST**，於 `--min-interval 3` 下約 1.5～2.5 分鐘）；**暖快取重跑**：約 10 次 REST（約 30 秒）。遠低於 `--min-remaining 2500` 門檻。
4. **與 12-11 週五 `collect`（任務週報）的關係**：
   - 兩者可共用同一份 `repos.json`，但建議使用各自獨立的 `--work`（或同 `--work` 下 `collect-code` 使用 `code-<key>.json` manifest 與 `arch-weekly.json` 輸出，避免覆蓋 `collect` 的 `table.json`）。
   - 先跑 `mcq-weekly collect` 產出任務週表 `table.json`，再於 `collect-code` 傳入 `--task-table <task-work>/runs/<NNN>/table.json`，即可在驗收當日同時產出並列版 `arch-weekly.md`。

---

## 7. 中央每週排程設計

對齊設計 109 §6.1–6.2 與 下游成本系統 既有 `mcq-weekly-table` workflow 的運作模式（本設計僅引用其模式，**不在本單修改 下游成本系統**）：

- **排程時機**：各 repo 的 `code-quality-report.yml` 於每週一 UTC `03:17`（`cron: "17 3 * * 1"`）執行；中央排程安排於週一稍晚（例如 UTC `04:30` 或與週表排程接續執行），目標 `--week` 取剛結束的上一 ISO 週（或當週視週報定義而定，由排程計算 `YYYY-Www` 傳入）。
- **呼叫指令**：
  ```bash
  mcq-weekly collect-code \
    --repos "$REPOS_JSON" \
    --week "$ISO_WEEK" \
    --work "$RUNNER_TEMP/mcq-arch-work" \
    --min-interval 3 \
    --min-remaining 2500
  ```
  （若與 下游成本系統 `mcq-weekly-table` 同 workflow 串接，可接續於 task table 步驟之後並加上 `--task-table "$TASK_TABLE_JSON"`。）
- **跨 repo 讀取身分與最小權限**：
  - 中央排程預設的 `GITHUB_TOKEN` 僅能存取中央排程所在 repo，**不足以**跨 repo 讀取各目標 repo 的 workflow artifacts 與 commit 資訊（會回傳 403 `list_failed`）。
  - 需使用具跨 repo 授權的讀取身分（**GitHub App** 或 **fine-grained PAT**），對各目標 repo 僅授予 **`actions: read`** 與 **`contents: read`** 權限。
  - **不需要** `issues: write`、`pull-requests: write` 或 `contents: write`（符合設計 109 §6.2 不自動開單原則）。
  - 實際的跨 repo 讀取身分配置與授權細節依 [docs/weekly-driver.md](../weekly-driver.md)（運作上的限制：「跨 repo 讀取身分由營運面決定」）辦理，本文件不寫入任何帳號名稱或金鑰內容。
- **與 下游成本系統 `mcq-weekly-table` workflow 並列方式**：
  - `mcq-weekly-table` 負責呼叫 `mcq-weekly collect` 產出任務品質週表；
  - 架構週報可作為同一個中央週表 workflow 內的獨立 job（`needs` task table job 或獨立並行），或為獨立 workflow，最終將 `arch-weekly.json` 與 `arch-weekly.md` 作為私有 artifact / 週報輸出，兩者在 JSON schema 層維持零耦合。

---

## 8. 需要決定的事

1. **`committed_at` 精確到秒的取得方式（§3.3）**：
   - **選項 A（建議）**：`collect-code` 呼叫 `gh api repos/{repo}/commits/{rev}` 取得 `commit.committer.date` 並本地快取（不改既有 schema 與 workflow，10 repo 冷快取多 ~10–20 次 API）。
   - **選項 B**：不呼叫 `commits` API，直接以 artifact 名稱上的 `<YYYYMMDD>` 組成 `<YYYY-MM-DD>T00:00:00Z` 填入 `committed_at`（0 次額外 API、不需 `contents: read`，但同日多筆 commit 將退化為依 `artifact_created_at` 排序，且 `provenance.committed_at` 不精確到秒）。
   - **選項 C**：修改 `code-quality-report.yml` 與 `qmetrics-repo.json`／`index.json` 直接內嵌 `committed_at`（需動既有設計與 schema，且舊 artifact 不適用）。
2. **未傳 `--prev` 時的前一週資料來源（§1.2）**：
   - **選項 A（建議）**：`collect-code` 自動將收集窗口擴展為兩週（`prev_week` ＋ `curr_week`），交由 `arch-weekly` 從 `artifacts.json` 自動解析前一週（在無狀態 CI `$RUNNER_TEMP` 下仍可算出 `delta_vs_prev_week`）。
   - **選項 B**：未傳 `--prev` 時只收集本週，改為掃描同 `--work` 下最近一次 `window.iso_week == prev_iso_week` 的 run（適合長期本機持久化 `--work`，但在全新 `$RUNNER_TEMP` CI 環境會得到 `missing_prev_week`）。
3. **跨 repo `collect-code` 與 `collect` 共用 `--work` 的目錄隔離（§6.3）**：
   - **選項 A（建議）**：營運排程上為 `collect` 與 `collect-code` 各自指定獨立的 `--work`（例如 `$RUNNER_TEMP/mcq-task-work` 與 `$RUNNER_TEMP/mcq-arch-work`），確保 `runs/<NNN>/` 與 `out.json` 語意單純、互不覆蓋。
   - **選項 B**：允許共用同一個 `--work`，`collect-code` 改用獨立的 `arch-out.json` 與 `arch-runs/<NNN>/`。
