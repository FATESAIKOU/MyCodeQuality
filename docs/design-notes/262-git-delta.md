# #262 逐單 Δ 改從本機 git 量（設計第 2 版，架構師已核准）

逐單 Δ 改從本機 git 量合併前後兩個 commit，不下載量測檔；公式不變，`schema_version` 仍為 1；PR 清單仍由 snapshot 提供；設定檔沿用 #261 的 `qmetrics-daily-config`。

## 介面

```bash
mcq-weekly collect-arch-delta --work DIR --formula FILE [--offline] [--clones DIR --config FILE]
```

- `--clones` 與 `--config` 成對；只給一個 → exit 2 `bad_arguments`，不寫檔。兩個都不給 → 與既有輸出相同（C-1）。兩個都給 → 整次只用 git，不列 artifact、不下載量測檔；兩種來源不混用。
- `--config` 的 `branch` 本模式不用。每個 `name` 必須是 `owner/repo`（例如 `acme/app`），否則 exit 2 `bad_config`；PR 的 repo 與 `name` 以 casefold 比對；兩個只差大小寫的 `name` 同樣 exit 2 `bad_config`。設定的每個 repo 開跑前全部 `open_clone` 與 `preflight`，任一失敗 → exit 2，stdout 與檔案皆不寫。

## 資料來源（每張 PR）

| 資料 | 來源 | API |
|---|---|---|
| PR 清單、合併 commit | snapshot 的 `merge_commit_sha`（`src/taskquality/fetch.py:869` 已存） | 0 |
| 第一親、改到的檔 | `git rev-list --parents -n1 M`；`git diff --name-only --no-renames -z base M` | 0 |
| 量測 | `daily.measure_target`，`(src, tests, src tree)` 相同只量一次（memo） | 0 |
| rebase，2 parent 的合併 | 不判（真 merge commit 不是 rebase 合併） | 0 |
| rebase，1 parent 的 PR | 打一次 `pulls/{n}/commits?per_page=51`（與現行同一呼叫與快取鍵）；N−1 步的第一親鏈改用本地 `git log` | 1 |

- 1 parent 且 N>50：沿用 `rebase_unchecked`，不判。本地鍵與 API 端鍵相同，都是 `(作者名, 作者時間, 標題)`：作者名用 `%an`（不用 `%aN`，後者套 mailmap）；作者時間用 `%at` 轉成 UTC `%Y-%m-%dT%H:%M:%SZ`；標題是完整訊息的第一行（不用 `%s`，它會把多行標題折成一行）。取法：`git log -z --first-parent --no-show-signature -n N --format=%an%x00%at%x00%B M`；`-z` 讓每個 commit 以 NUL 結尾，以 NUL 切開後每三段一組（作者名、作者時間、完整訊息），最後的空段丟掉。commit 訊息與作者名不可能含 NUL，所以訊息中的 `\x1e`、`\x1f` 等控制字元不影響切分。只在 N>1 時判（同 `collect_arch_delta.py:327`）。鍵不同或筆數不足 N → 不是 rebase 合併。

## 單一目錄的規則（對 PR 的每個設定目錄）

| 兩側的 `.py` | 處理 | PR 列的 `note` |
|---|---|---|
| 兩側都沒有 | 略過 | — |
| 只有一側有 | 略過 | `scope_changed` |
| 兩側都有 | 計入：兩側都量（memo），即使 tree 相同 | — |

- 沒改到的目錄也計入：arch 權重是兩側 `modules` 的平均（`src/mcqweekly/collect_arch_delta.py:303`），未改的目錄仍在分母。不設「tree 相同就不量」的捷徑。
- 沒有任何計入的目錄 → `not_applicable`。
- 計入一個目錄 → `pr_delta`，不套 `_target_guard`（同 `collect_arch_delta.py:344-352`）。計入兩個以上 → `merge_target_deltas`，權重為兩側 `modules/2` 的和，套 `_target_guard`（同 `:295-302`）。
- `note`：有單邊缺的目錄就寫 `scope_changed`（本模式兩側同一次量，`formula_mismatch` 不會發生）。產列後才設，不經 `_delta_row` 傳入。
- 測試目錄改名不影響 src 量測（`exclude` 是前綴比對）；只有 src 的存在與否影響計入。
- 兩側都空的設定目錄：artifact 路徑整張 `no_modules`（`:280-286`），git 模式照上表算（見限制）。

## 分類（#256 的 out_of_scope）

- `arch_scope.classify(files, points, complete)` 的 `points` 傳**該 repo 所有設定目錄**的 `{"src": ...}`（`src/mcqweekly/arch_scope.py:14` 讀 `point["src"]`），`complete=True`，不用「有量到的點」，單邊缺的目錄也參與判斷。
- `files` 來自 `git diff --no-renames`，`status` 為 `"changed"`。只改文件 → `out` → `out_of_scope`；改到任一設定目錄的 `.py` → `in`。
- 300 檔上限保留（`arch_scope.py:23-24`）。`--no-renames` 把改名算兩筆，接近 300 時可能比 API 端早變 `unknown`（偏保守，不改規則）。

## 狀態與原因表（PR 列的 `status`）

| 情況 | status | 類別 | 行為 |
|---|---|---|---|
| 計入的目錄算得出 | `ok` | — | `source: ["git:a,b", "git:a,b"]`（每側一個） |
| repo 不在設定檔 | `repo_not_configured` | 結構 | 不碰 clone |
| 沒有可計的目錄 | `not_applicable` | 結構 | 同 #261 C-5 |
| 沒有 parent 的 commit | `not_applicable` | 結構 | 不沿用 `:321-322` 的 `fetch_failed` |
| merge 或 base 不在 clone | `commit_missing` | 暫時 | run exit 3；fetch 後重跑 |
| `merge_commit_sha` 缺或格式錯 | `fetch_failed` | 暫時 | 沿用 `:312-313` |
| 單張的其他 git 錯誤 | `fetch_failed`，`note: git_failed` | 暫時 | 不中斷其他 PR |
| 1 parent 的 API 失敗 | `fetch_failed` | 暫時 | 沿用 |
| 限流或額度停止 | 之後每張 `fetch_failed`（含 2 parent，不打 API） | 暫時 | exit 3，沿用 `aborted` |
| `modules` 缺或 ≤0 / 語法錯 / rebase 合併 | `no_modules` / `src_failures` / `rebase_merged` | 結構 | 沿用 |
| N>50 | `rebase_unchecked` | 旗標 | 沿用 |

- 不列 `not_comparable`：同一次執行量兩側，版本不可能不同。
- `repo_not_configured`、`commit_missing` 加進 `src/qmetrics/code_quality.py` 的原因集合（`:32-36`），否則 `combine` 的 `_check_reasons` 丟 `ValueError`。公式不動。
- `collect_arch_delta.py` 的本地 `TRANSIENT_REASONS`（`:46`）刪掉，改用 `code_quality.TRANSIENT_REASONS`；否則 `commit_missing` 不會讓 run 成為 exit 3（`_incomplete`，`:480-483`）。
- ticket：所有 PR 都 `repo_not_configured` → ticket `status: repo_not_configured`，exit 0（結構原因）；部分 → `partial`。
- 設定錯、clone 缺、淺 clone、grafts → exit 2（見 C-18）。

## 契約（每條一個改壞會轉紅的測試；合成 git repo，時間用 `GIT_AUTHOR_DATE`、`GIT_COMMITTER_DATE`）

- **C-1 預設不變**：既有 golden（`tests/arch_delta_single_golden.json`）不改、全綠（比解析後 JSON）。改壞：預設走 git → 紅。
- **C-2 成對**：只給一個 → exit 2，stderr `bad_arguments`，stdout 與檔案皆空。改壞：接受 → 紅。
- **C-3 不列 artifact、不打多餘 API**：fake runner 計數。2 parent 的 PR 呼叫 0 次；1 parent 恰 1 次 `pulls/N/commits`；計數不含 `gh api rate_limit`（pacer 的額度查詢），並斷言無 `actions/artifacts` 呼叫。改壞：逐 commit 打 API → 紅。
- **C-4 rebase 本地鍵**：真 git，作者時間 `+09:00`、標題兩行；API 假回應用 UTC `Z` 與完整訊息。1 parent 的 rebase 合併判為 `rebase_merged`。改壞：用 `%aI` 或 `%s` → 紅。
- **C-5 與 artifact 路徑一致**：同一批 commit，設定的 `tests` 在 `src` 之外；artifact 路徑用 `qmetrics repo --json` 真輸出；比 `legacy_delta`、`arch_delta`、`status`、`flags`；`source` 另判：算得出為兩側 `git:<目錄名,…>`，沒有目錄計入為 `["none","none"]`。改壞：前後點對調或漏掉一個目錄 → 紅。
- **C-24 測試排除**：`tests` 在 `src` 之下，PR 只改其中的測試檔（內容足以改變分數）→ git 模式 `legacy_delta`、`arch_delta` 皆 0。改壞：`measure_target` 漏 `exclude` → 紅。
- **C-6 欄位與 out_of_scope / in**：`measure_target` 回傳含 `src`、`tool_version`、`schema_version`，值同 `qmetrics repo`。只改文件的 PR → `out_of_scope`；只改到單邊缺目錄的 `.py` 的 PR → `in`。改壞：缺 `src` → `classify` 全 `unknown` → 紅。
- **C-7 沒有 parent**：root commit 的 PR → `not_applicable`，不 exit 2。改壞：當 `fetch_failed` → 紅。
- **C-8 未改的目錄也計入**：兩目錄只改一個 → 加權值等於 artifact 路徑；未改的目錄 `analyze` 呼叫 1 次（兩側共用）。改壞：跳過未改目錄 → 值改變 → 紅。
- **C-9 memo 鍵**：`(src, tests, tree)` 相同只量一次；同 tree 換路徑要重算。改壞：鍵去掉 tree → 紅。
- **C-10 單邊缺**：只一側有 `.py` → 不計入、`note: scope_changed`；全部單邊 → `not_applicable`。改壞：計為 0 → 紅。
- **C-11 note 與 `rebase_unchecked` 並存**：N>50 的 1 parent PR（假 API 回 51 筆），一個目錄單邊缺、另一個計入 → `status: rebase_unchecked`、`note: scope_changed`。改壞：沒寫 `scope_changed`，或 status 變 `ok` → 紅。
- **C-12 repo 名**：非 `owner/repo` → exit 2 `bad_config`；`Acme/App` 對 `acme/app` 仍配對。改壞：區分大小寫 → 紅。
- **C-13 開跑前開 clone**：第二個 repo 的 clone 缺 → exit 2，stdout 與檔案皆空（不是只寫第一個 repo）。改壞：延後開啟 → 紅。
- **C-14 repo 未設定**：該 PR 列 `repo_not_configured`；全部未設定 → ticket `repo_not_configured`、exit 0；部分 → `partial`。改壞：當 0 計入 → 紅。
- **C-15 commit 不在 clone**：列 `commit_missing`，run exit 3，其他 PR 照算。改壞：不在 `TRANSIENT_REASONS` → exit 0 → 紅。
- **C-16 額度停止**：停止後每張（含 2 parent）列 `fetch_failed`，exit 3。改壞：只停打 API 的 PR → 紅。
- **C-17 單張 git 錯誤**：兩張 PR 改同一檔；刪掉只有第一張 PR 的 base 用到的 loose blob 物件 → 第一張 `fetch_failed`、`note: git_failed`，第二張照算，exit 3，stderr 不是 `internal_error`。改壞：未轉譯或整個 run 中斷 → 紅。
- **C-18 整體 git 錯誤**：`clone_missing`、淺 clone、`info/grafts` → exit 2，stderr 為 `error <code>`，stdout 空。改壞：印成 `internal_error` → 紅。
- **C-19 `merge_commit_sha` 缺或格式錯**：列 `fetch_failed`。改壞：丟例外 → 紅。
- **C-20 字串檢查**：U+3000 名稱接受；`unicodedata.category` 為 `Cc`、`Cs`、`Zl`、`Zp` 的字元拒絕。改壞：恢復 `isprintable` → 紅。
- **C-21 多目錄加權**：兩目錄都計入 → 值等於 `Σ(Δ×權重)/Σ權重`，權重為 `modules/2` 之和。改壞：簡單平均 → 紅。
- **C-22 rebase 的 API 次數**：1 parent、N 個 commit 都在本地鏈上 → 只 1 次 API。改壞：逐步打 API → 紅。
- **C-23 offline 重放**：fixture 含 1 parent 的 PR；先線上跑（fake API），再 `--offline` 跑同 clones，位元組相同；cache 缺 → 該列 `fetch_failed`、exit 3。改壞：offline 仍呼叫 API → 紅。

`#261` 低 2 的 `_rel` 去掉多餘判斷不另立契約，由既有 `test_daily` 全綠守住；`_report` 簡化沒做。

## 要改的檔案與函式

- `src/mcqweekly/collect_arch_delta.py`：`run_collect_arch_delta` 加 `clones`、`config`，依參數挑引擎；刪本地 `TRANSIENT_REASONS`。`_Engine`、`_ticket_out`、`_Engine._point` 名字不改（既有測試在用）。
- `src/mcqweekly/delta_git.py`（新）：`GitEngine(config, clones, home, api)`，提供 `pr_guarded(repo, number, merge_sha)` 與 `.aborted`。`api` 傳 `_Engine._api`，快取與 pacer 直接重用。`qmetrics.gitio.ToolError` 在此邊界轉成 `mcqreport.common.ToolError`；`load_config`（由 `delta_git` 呼叫）的 `bad_config` 同樣在此轉譯，只此一處。
- `src/mcqweekly/_delta_rows.py`（新）：搬 `_row`、`_unavailable`、`_delta_row`、`_src_failure`、`_commit_key`、`N_MAX`、`PR_COMMITS_PAGE`、`SHA_RE`，以及目錄前後點 → 一列的合併段（`:294-306`，含守門）。`delta_git` 不得 import `collect_arch_delta`（會成環）；`_failure_reason` 不搬，`api` 的失敗一律是 `fetch_failed`。
- `src/mcqweekly/cli.py`：`collect-arch-delta` 加 `--clones`、`--config`（`:111-115`；`cmd_collect_arch_delta` `:203`）。
- `src/qmetrics/daily.py`：公開 `load_config`、`measure_target`（回傳加 `src`、`tool_version`、`schema_version`）、`open_clone`（由 `_open`，`:240`）、`tree_sha`（由 `_tree_sha`，`:131`）。`_measured`、`_text`、`_rel` 維持私有。`_text` 改只擋 C-20 的字元；`_rel` 去掉多餘判斷；`_report` 簡化沒做。
- `src/qmetrics/code_quality.py`：`STRUCTURAL_REASONS`（`:32-34`）加 `repo_not_configured`；`TRANSIENT_REASONS`（`:35`）加 `commit_missing`。
- `src/mcqweekly/arch_scope.py`：不動。

## 架構

- 依賴：`collect_arch_delta → delta_git → _delta_rows`；`delta_git → qmetrics.{daily, gitio, repo, code_quality}` 與 `mcqweekly.arch_scope`；無環；`qmetrics` 不 import `mcq*`。
- 只用 `qmetrics.daily` 的公開面（`load_config`、`measure_target`、`open_clone`、`tree_sha`），與 `repo.source_blobs`、`gitio.{preflight, resolve_commit, DIFF_OPTS, split_z}`。
- SOLID：`_delta_rows` 只做列與合併，`delta_git` 只做 git 來源（單一職責）；artifact 路徑不改，`GitEngine` 並列加入（開放封閉）；`GitEngine` 收 `api` 函式，不直接呼叫 gh（依賴反轉）。
- 精簡：不新增 flag 與 schema；`delta_git.py` 約 150 行，`_delta_rows.py` 搬移約 80 行。
- 捨棄方案：(a) 沿用 artifact 路徑只改下載（仍需 API，且量測檔缺的問題沒解）；(b) 逐 commit 打 API 走鏈（現行，N−1 次）；(c) tree 相同就跳過量測（改變加權，見 C-8）；(d) 跨次快取（PM 裁定先不做）。
- 風險：`analyze` 若不只依 src tree 與 `exclude` 而定，memo 會給錯值；由 C-5、C-9 守住。
- 切法：一個 PR。測試：合成 git repo（固定 `GIT_*_DATE`）與 fake runner；每條契約一個測試，實作時逐條改壞確認轉紅；既有 `test_daily`、`test_collect_arch_delta*` 與 golden 全綠。

## 文件更新處

- `README.md`：`qmetrics daily` 寫字串規則（C-20）與 4096 字上限；`collect-arch-delta` 寫 `--clones`、`--config`，與 `source` 的 `git:` 格式（`README.md:48` 已提醒外部讀者檢查相容性）。
- `docs/weekly-driver.md:47`：API 端點表加一句「git 模式：僅 1 parent 的 PR 打 `pulls/{n}/commits`」；`docs/design-notes/261-daily-scores.md`：「不抓網路」加註 partial clone 除外（#262 低 3）。

## 限制

- 只有 2 parent 的合併能不打 API 認出 PR 的合併；squash 與 rebase 合併的 PR 清單仍靠 snapshot。
- 只量 Python（其他語言只在 `unmeasured` 列副檔名與大小，#261）。依序量，不平行，不做跨次快取（PM 裁定）。需要完整 clone。
- 300 檔上限保留；`--no-renames` 可能比 API 端早變 `unknown`。
- 兩側都空的設定目錄：artifact 路徑整張 `no_modules`，git 模式照上表計算；設定目錄與 CI 量的目錄不同時，結果也會有差。「逐張寫原因」需要這份清單。
- `tests` 位於 `src` 之下的目錄：artifact 路徑（CI 的 `qmetrics repo` 不排除）含測試檔，git 模式排除（沿用 #261），值會不同；逐張比對時歸在這個原因。
- `scope_changed` 只在 PR 列的 `note`；週表（`mcqreport/table.py`）與 `skill_effect.py` 不讀 `note`，看不到「這張少算一個目錄」。
- `author.date` 的 `Z` 格式：PM 已用真 API 抽查，為 UTC 的 `Z`。
- 時間以 committer time 為準（沿用 #261）。
