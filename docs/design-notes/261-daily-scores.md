# #261 每日主分支品質與架構分數（設計 第 3 版）

狀態：架構師已核准（第 3 版），已實作。

## 介面

```bash
qmetrics daily --config FILE --clones DIR --start YYYY-MM-DD --end YYYY-MM-DD [--out FILE]
```

- `DIR/<dir>` 是本機 clone。程式不 clone、不 fetch、不抓網路、不讀時鐘（partial clone 除外：缺的物件由 Git 自己下載，見 #262）。
- `--start`／`--end`：日本時間（+09:00）日期，含頭尾；`start > end` 或格式錯 → exit 2。
- JSON 由 `render_json` 產生，預設 stdout，`--out` 寫檔。
- 結束碼：0 成功；2 工具錯誤（stderr `qmetrics: error <code>: <message>`，不輸出部分結果）。單日算不出是 `null`，不是錯誤。

設定檔（JSON，形狀同 `mcq-weekly run --configs`）：

```json
{"kind": "qmetrics-daily-config", "schema_version": 1,
 "repos": [{"name": "acme/app", "dir": "app", "branch": "origin/main",
            "targets": [{"name": "core", "src": "src/acme", "tests": ["tests"]}]}]}
```

- `branch` 原樣交給 `gitio.resolve_commit`。只 fetch 的 clone 要寫 `origin/main`；寫 `main` 會量到舊的本機 ref。解不到 → exit 2 `unknown_revision`。
- `src`：正規化相對路徑，`"."` 為 repo 根。拒絕空字串、`./`、`//`、尾端 `/`、`..`、絕對路徑 → exit 2。
- `tests`：非空陣列，每項是目錄或 `.py` 檔，同樣正規化。不用檔名規則自動排除。
- `src` 等於任一 `tests` 項、或在其底下 → exit 2（否則整個目錄靜默變 `not_applicable`）。
- 其他 exit 2：`kind`／`schema_version` 不符、未知鍵、缺欄位、名稱重複、clone 不存在、`preflight` 拒絕。

## 輸出例子（示意：手算數字，非實測；名稱與 rev 合成）

```json
{"kind": "qmetrics-daily", "schema_version": 1, "tool_version": "0.16.2",
 "python_version": "3.12", "legacy_version": "legacy-quality-v1", "arch_version": "arch-score-v2",
 "window": {"start": "2026-12-25", "end": "2026-12-26", "tz": "+09:00"},
 "repos": [{"name": "acme/app", "branch": "origin/main",
            "unmeasured": [{"ext": ".md", "files": 12, "bytes": 40311}]}],
 "rows": [
  {"date": "2026-12-25", "repo": "acme/app", "target": "core", "rev": "3f9c1a07b2d4e85f6a1c09d7e2b4f83a5c6d1e02",
   "changed": true, "quality_score": 81.25, "arch_score": 74.5, "quality_reason": null, "arch_reason": null,
   "lines": 1200, "modules": 14},
  {"date": "2026-12-26", "repo": "acme/app", "target": "core", "rev": "9b0e4d2c71a8f35e60d4b9c2a7e1f8d3b5c04a6f",
   "changed": true, "quality_score": 80.0, "arch_score": 74.5, "quality_reason": null, "arch_reason": null,
   "lines": 1200, "modules": 14},
  {"date": "2026-12-26", "repo": "acme/app", "target": "tools", "rev": "9b0e4d2c71a8f35e60d4b9c2a7e1f8d3b5c04a6f",
   "changed": true, "quality_score": 90.0, "arch_score": 80.0, "quality_reason": null, "arch_reason": null,
   "lines": 300, "modules": 3}],
 "totals": [
  {"date": "2026-12-26", "repo": "acme/app", "quality_score": 82.0, "arch_score": 75.6,
   "quality_reason": null, "arch_reason": null, "lines": 1500, "targets": ["core", "tools"], "scope_changed": false},
  {"date": "2026-12-26", "repo": null, "quality_score": 82.0, "arch_score": 75.6,
   "quality_reason": null, "arch_reason": null, "lines": 1500,
   "targets": ["acme/app:core", "acme/app:tools"], "scope_changed": false}]}
```

驗算：12-26 品質 = (1200×80.0 + 300×90.0) / 1500 = 82.0；架構 = (1200×74.5 + 300×80.0) / 1500 = 75.6。12-25 的其他列與合計省略，其名單同 12-26。

## 契約（每條一個改壞會轉紅的測試；合成 git repo，時間用 `GIT_COMMITTER_DATE`）

- **C-1 日界線**：JST 23:59:59 的 commit 算當天，次日 00:00:00 不算。cutoff 由 `datetime(…, tzinfo=+09:00)` 算。改壞：改用 UTC 或 `<=` 則紅。
- **C-2 first-parent**：merge commit 的 committer time ≥ cutoff（屬次日）；它的第二親是當天較晚的 commit。正確選 merge 的第一親（當天較早的 main commit）。改壞：去掉 `--first-parent` 則紅。
- **C-3 沿用**：當天無新 commit → `rev` 沿用前一天，`changed: false`。
- **C-4 窗口前無 commit**：`rev: null`、reason `no_commit`、`changed: false`，不計入合計。改壞：計入則紅。
- **C-5 沒有 `.py`**：目錄不存在，或只剩被排除的檔 → reason `not_applicable`，不計入合計，`targets` 不含它；該列分數 `null`。改壞：當 0 分計入或列入 `targets` 則紅。
- **C-6 Σlines = 0**：只有空 `__init__.py` 的目錄（計入，分數 100）。全部計入目錄 `lines` 為 0 → 合計分數 `null`、reason `not_applicable`，不除以零。改壞：去掉守衛則紅（ZeroDivisionError）。
- **C-7 src_failures**：語法錯誤目錄列 `src_failures`，`lines` 有值、`modules` 為 `null`；同日兩維合計 `null`，其他目錄不硬算。改壞：跳過失敗目錄算合計則紅。
- **C-8 no_modules**：`src="."` 只有根 `__init__.py` → legacy 有值、arch reason `no_modules`；arch 合計 `null`，legacy 合計照算。改壞：把 arch 當 0 則紅。
- **C-9 名單與 scope_changed**：前一天（窗口前一天也一樣）只用 `ls-tree` 判名單，不算分數。名單不同 → `scope_changed: true`。改壞：永遠 false 則紅。
- **C-10 changed**：`rev` 與前一天不同 → true。改壞：永遠 false 則紅。
- **C-11 測試排除**：`tests` 陣列排除後，分數、`lines`、`modules` 與測試搬出 src 時相同。改壞：不傳 `exclude` 則紅。
- **C-12 路徑驗證**：`src: "./src"`、`tests` 與 `src` 重疊 → exit 2，stdout 為空。改壞：接受並靜默算成 `not_applicable` 則紅。
- **C-13 加權**：合計 = Σ(lines×score)/Σlines，用手算值比對（示意例子）。改壞：簡單平均則紅。
- **C-14 全體合計**：直接對全部 repo 的計入列套做法 6。某 repo 那天沒有計入目錄（`not_applicable`／`no_commit`）→ 不影響全體；某 repo `src_failures` → 全體 `null`。改壞：前者讓全體變 `null`、或後者被忽略，都紅。
- **C-15 可重現**：同輸入跑兩次位元組相同；`TZ` 不同結果也相同。改壞：輸出未排序或讀系統時區則紅。
- **C-16 單日一致**：目錄沒有測試時，單日分數＝對同一 commit 跑 `qmetrics repo --json` 後的 `legacy_quality`／`arch_quality`。改壞：用不同的 tree 則紅。
- **C-17 記憶表**：鍵 `(src 路徑, tests 陣列, src tree sha)` 相同只呼叫一次 `analyze`；同 tree 換路徑要重算。改壞：鍵去掉路徑則紅。
- **C-18 既有輸出不變**：`analyze(tests=...)` 字串呼叫與 `exclude=()` 的 `qmetrics repo --json` 與改動前相同。比對前正規化 `tool_version`、`python_version`、`git_version`。改動前先存 `tests/golden/repo_report_before.json`。
- **C-19 unmeasured**：依 `ls-tree -r -l` 的副檔名與大小統計，不讀內容，`.py` 不列；submodule 跳過；窗口結束前沒有任何 commit → `[]`。改壞：讀內容或列 `.py` 則紅。
- **C-20 branch**：上游多一個 commit、只 fetch 時，`origin/main` 量到新 commit、`main` 量到舊的。解不到 → exit 2 `unknown_revision`。改壞：改用本機 ref 則紅。
- **C-21 日期與設定**：`start > end`、非 `YYYY-MM-DD`、設定規則違反 → exit 2。改壞：接受則紅。

## 做法

1. **時間與 commit 選擇**：`git log --first-parent --format=%H %ct <branch>` 取整條鏈（一次）。cutoff＝次日 00:00 +09:00 的 Unix 秒；取鏈上第一個 `ct < cutoff`。committer time，與 `rev-list --before` 同基準。
2. **計入名單**：該日 commit 的 src（扣掉 `exclude`）含至少一個 `.py` 且 commit 存在。只用 `metrics.list_tree`，不分析。窗口第一天的前一天同此規則。
3. **排除測試**：`repo.analyze` 新增 `exclude`，語意 `f == e or f.startswith(e + "/")`，在 `src_blobs` 上過濾（見「檔案」）。daily 把整個 `tests` 陣列轉成 `exclude`；`tests` 參數傳 `None`（不列測試檔、`tests_count` 為 `None`）。
4. **公式**：不改。`legacy_quality`、`arch_quality` 原值，不四捨五入。
5. **`changed`**：`rev` 與前一天不同。
6. **目錄合計（兩維各自判）**：對計入列，某維有任一 `null` → 該維合計 `null`，reason 取 (repo, target) 排序第一個的 reason；計入為空 → `not_applicable`（有 commit 時）或 `no_commit`（無 commit）；`Σlines = 0` → `not_applicable`；否則加權平均。`lines` 為計入列之和（分數 `null` 時仍給）；`targets` 為計入名單。
7. **全體合計**：把全部 repo 的計入列放在一起，套做法 6 同一個函式；不從 repo 合計再算一次。
8. **列與合計的覆蓋**：每個日期 × repo × 目錄一列；每個日期一列各 repo 合計，加一列全體（`repo: null`）。`scope_changed` 對 repo 合計與全體各判斷一次。
9. **記憶表**：鍵 `(src 路徑, tests 陣列, src tree sha)`。同鍵結果相同，只算一次；重用時 `rev` 仍填當天的 commit。
10. **`unmeasured`**：每個 repo 用窗口最後一天的 commit，整個 tree，依副檔名（小寫，無副檔名 `(none)`）排序。
11. **reason 封閉清單**：`not_applicable`、`no_commit`、`src_failures`、`no_modules`。
12. **排序**：`rows` 依 (date, repo, target)；`totals` 依 (date, repo)，全體列放該日最後。JSON 鍵排序。
13. **執行**：依序分析，不平行化。

## 檔案、函式與依賴

- 放 qmetrics：只需 git 與既有公式；#262 的 mcqweekly 可直接呼叫（依賴單向 mcq* → qmetrics）。
- 新增 `src/qmetrics/daily.py`：`load_config(path)`；`measure_target(git, rev, target)`（回 `repo.analyze` 的完整 dict，不是輸出列；#262 用這兩個）；`run(config, clones, start, end)`（回 dict）。選 rev、記憶表、合計是內部函式。
- `repo.py`：`analyze(git, rev, src, tests, top_modules=5, exclude=())`。`tests` 可為 `None`（見做法 3）；`exclude` 在 `src_blobs` 上過濾（約 3 行）。字串呼叫行為不變（C-18）。
- `code_quality.py`：`_unavailable_reason` 改名為 `unavailable_reason`（定義 :39、呼叫 :155 兩處）。
- `cli.py`：加 `daily` 子指令，JSON 仍由 `render_json` 產生。
- 依賴：cli → daily → repo／code_quality／gitio；daily 不 import cli 與 mcq*。不改 gitio、metrics、imports、arch_score。
- #262 要補的（不在本 issue）：`code_quality.pr_delta` 讀 `tool_version`／`schema_version`，`analyze` 的回傳沒有這兩欄，#262 要自己補。
- 文件：README 新增 `qmetrics daily` 一節（參數、設定檔、輸出欄位、reason 清單、限制）。
- 捨棄：呼叫 `qmetrics repo` 子行程（讀不到排除測試的結果）；daily 自己挑檔（重複 `analyze` 的邏輯）。

## 限制

- 要完整 clone；partial clone 會讓 Git 自己下載缺的檔。

- 測試排除後，src 對測試模組的 import 變成 unresolved 計數，arch 分數會改變；接受（測試不可算進分數）。
- `analyze` 的 `warnings`（如 `arch_import_root_suspect`）與 `preflight` 警告不進每日輸出；import root 設錯看不出來。
- 只量 Python；其他語言只在 `unmeasured` 列副檔名與大小。
- 時間以 committer time 為準。舊 commit 之後以 fast-forward 進主分支、或時鐘偏移時，會算到它進主分支之前的日子；回補與每日跑的結果可能不同。GitHub rebase merge 會改寫 committer time（推論，未驗）。
- 直譯器版本影響 `ast.parse`：舊版遇新語法會變 `src_failures`，全體合計一起 `null`。檔頭 `python_version` 可看出。
- 依序分析，單次回補耗時不在此估計。

## 實作規則（架構師複審 N-1～N-7，已補入）

- **N-1 不計入列的數字**：`no_commit`、`not_applicable` 列的 `lines`、`modules` 給 `0`；`src_failures` 列照 C-7（`lines` 有值、`modules` 為 `null`）。
- **N-2 計入判斷只有一處**：`repo.source_blobs(git, rev, src, exclude)` 列出 `src` 的 `.py` 並套 `exclude`，在讀 blob 之前過濾；計入名單與 `analyze` 都呼叫它。
- **N-3 歷史完整**：daily 用 `preflight(git)`（`history=True`），淺 clone 回 exit 2 `shallow_repository`；先 `resolve_commit(branch)`，再把得到的 sha 交給 `git log --first-parent`。
- **N-4 `tests` 不可為 `"."`**：與其他路徑同一條規則（空段、`.`、`..`、前後 `/` 皆 exit 2）；`src` 可為 `"."`。
- **N-5 `changed` 的第一天**：窗口第一天的 `changed` 與窗口前一天比較（C-10 加斷言）；C-3 的改壞是「沿用日標 `changed: true`」。
- **N-6 全體無計入列**：全部 repo 都沒有計入列時，任一列有 commit → `not_applicable`，全都沒有 → `no_commit`。
- **N-7**：見上方「12-25 的其他列與合計省略」。

### 實作時定下的兩點（PM 已同意）

- **C-8 與 C-6 的交會**：C-8 說「legacy 合計照算」，但只有空的根 `__init__.py` 時 Σlines = 0，依做法 6 合計必為 `null`（`not_applicable`）。測試的 C-8 夾具給根 `__init__.py` 一行內容（`lines` ＞ 0），使 legacy 合計有值。
- **`unmeasured` 的窗口**：取窗口最後一天的 rev；該日 rev 為 `null`（窗口結束前完全沒有 commit）時為 `[]`。窗口內沒有自己的 commit、但前面有 commit 時，仍列出沿用的那個 commit 的統計。
