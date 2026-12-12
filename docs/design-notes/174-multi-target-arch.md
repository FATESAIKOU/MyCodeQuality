# 174 arch-weekly：同一 repo 多個 target 的 artifact 選擇

狀態：設計草案 r1。基準：`origin/main` 055df3d。引用格式「路徑:行號」，皆為對該 commit 實際讀過的檔案；沒讀的標「未讀」。範例用合成名稱 `acme/widgets`。

## 1. 問題

- `src/mcqreport/arch_weekly.py:224-238`：`select_repo_artifact(candidates, window)` 先濾 `window["from_dt"] <= c["_committed_dt"] < window["to_dt"]`，再以 `(committed_at 新→舊, created_at 新→舊, artifact_name, path)` 排序取第一筆。**每個 repo 只回一筆**；排序鍵不含 target。
- `:512-518,531-533`：`by_repo` 以 `entry["repo"].lower()` 分組，每 repo 只選一筆、只產一列。
- artifact 名含 target：`src/mcqreport/names.py:53` `return f"mcq-code--{slug}--{target}--{day}--{rev[:7]}"`；`src/mcqweekly/collect_code.py:56-58` 的 `code_artifact_pattern` 以 `([A-Za-z0-9._-]+)` 抓 target。
- collect-code 刻意保留所有 target 的候選：`docs/design-notes/120-collect-code.md:119` 「同一 repo 可能有多個 `target` 或同日多次 commit，`collect-code` 應保留去重後的全部候選讓 `arch-weekly` 單一權威執行選取」。
- manifest 條目**沒有 target 欄**：`src/mcqweekly/collect_code.py:484-492`（條目鍵為 `repo`、`artifact_name`、`committed_at`、`artifact_created_at`、`path`）；`arch_weekly.py:190-199` 驗證後也只保留這些鍵。target 只能由 `artifact_name` 解析，或讀 `index.json` 的 `target`（`src/mcqreport/index.py:92`，`collect_code.py:158-164` 驗證它是合法 target）。
- 後果（issue 描述）：acme/widgets 有 target `core`、`plugins`，每次 push 都產 artifact。誰當週的 `committed_at` 較新，誰就是該 repo 的代表；本週 `core`、上週 `plugins` 時，`compute_delta`（`:409-435`）比的是兩個不同模組集合，或 provenance 的 `artifact_name` 不同但 `_check_prov_comparable`（`:384-396`）只比 `qmetrics_ref`、`python_version`、`formula_version`，**完全不看 target**，所以會輸出「comparable」的假 delta。（推論：這是現行缺陷的第二面，issue 只提到 not_comparable。）

## 2. 決定與替代案

### D-1 每個 `(repo, target)` 一列（案 a，建議）

- 分組鍵由 `repo.lower()` 改為 `(repo.lower(), target)`；`select_repo_artifact` 本身**不改**（輸入改為單一 target 的候選）。
- 本週列集合 ＝ 本週視窗內**有候選的所有 target**；某 repo 本週視窗內完全沒候選 → 維持 v1 行為，一列 `status: missing_artifact`，`target: null`。
- prev-week 比對鍵：`(repo.lower(), target)`。這同時修好「比到不同 target」與「假 comparable」。
- 優點：資訊不丟、無設定、無任意權重、行為決定性（target 名只當分組鍵，不再靠 commit 時刻決勝）。缺點：輸出形狀變（見 D-4 版本與 D-5 下游影響）；列數隨 target 數增加。

### D-2 固定主 target 的設定（案 b）

- 需要新設定來源。現況：`--repos` 是 `mcq-weekly-repos` v1，`repos` 只能是字串清單（`arch_weekly.py:137-141`；`src/mcqweekly/repos.py` 只讀了前 40 行，共用此格式，未讀完）。可選來源：(i) `--repos` 升 v2 放 `{repo, primary_target}`——兩個 CLI（`mcq-report arch-weekly`、`mcq-weekly collect-code`）與 `repos.py` 都要改，格式變更波及所有讀 repos.json 的指令；(ii) 新旗標 `--primary-target OWNER/REPO=TARGET`（可重複），collect-code 要轉傳；(iii) policy 檔（如 `drift_policy.py` 的 `mcq-caller-policy`，`src/mcqreport/drift_policy.py:1`）——那是 drift 專用、`TOP_KEYS` 拒絕未知鍵（`:19`），不該混用。
- 未設定的 repo 仍有同樣的跳動問題，需要另一個預設規則（例如字典序最小 target）才決定性，但「預設主 target」與「當週沒有該 target 的 artifact」時仍要定義（missing_artifact 還是退而求其次）。
- 優點：輸出形狀不變、可維持 v1。缺點：其他 target 的分數整個不可見（靜默丟資訊）、新增設定面、仍要定義缺席行為。
- 結論：不當主方案；若 PM 要「只看某些 target」，可在 D-1 之上加選填的 `--targets` 過濾（延後，不在本單範圍）。

### D-3 加權合併（案 c）

- 需要每個 target 的權重（新設定，來源同 b 的三選項）；不同 target 的模組集合不同，分數不可通約（均值無語意基準）；`worst_modules` 要合併（各 target 的 `path` 可能衝突）；provenance 是單一 `qmetrics_ref`／`rev`，多 target 可能不同，`_check_prov_comparable` 無法套用。
- 結論：拒絕。語意不明、設定面最大、可比性最難證明。

### D-4 版本策略：schema_version 2

- 契約規則：`docs/weekly-compare.md:74` 「`metrics` 的清單（名稱與順序）是契約；任何增、刪、改序都必須升輸出 `schema_version`」；`:75` 「下游讀取端只接受已知版本…不做『≥2 自動放行』」。該規則寫在 compare 文件，但輸出契約的同一精神適用於 `mcq-arch-weekly`（推論；arch-weekly 自己的版本規則文件未找到，`docs/periodic.md:384` 只寫 `schema_version: 1`）。
- D-1 對 repos[] 加 `target` 鍵、改變列數與 summary 語意 ⇒ 升 `SCHEMA_VERSION = 2`（`arch_weekly.py:19`）。`load_prev_report` 的版本檢查（`:615-616`）放寬為接受 1 與 2（見 D-6）。
- 「單 target 行為與輸出不變」的精確定義：**單 target repo 的選取、分數、delta、delta_status 與 v1 完全相同**；位元組不可能逐位不變（多了 `target` 鍵、`schema_version` 為 2）。證明方式見 C-7（投影等價測試）。若 PM 要求單 target 位元組逐位不變，只有「`target` 鍵只在多 target repo 出現」一途，那會讓列形狀依資料而變，下游得處理兩種形狀，**不建議**，列為待決。

### D-5 輸出形狀（v2）

repos[] 每列在 `repo` 之後加 `target`（字串，或 `null`：該 repo 本週無任何候選，或 `artifact_name` 無法解析出 target）。其餘列鍵與順序不變。排序：`(repo.lower(), target)`，`None` 排最前（單一列時無歧義）。

summary（`arch_weekly.py:469-499` 現為 `total_repos`、`scored_repos`、`null_repos`…，全以列數計）：列數 ≠ repo 數後，`*_repos` 名稱會說謊。v2：`total_repos`（distinct repo 數）、`total_rows`、`scored_rows`、`null_rows` 取代 `scored_repos`／`null_repos`；`null_by_reason`、`comparable_deltas`、`mean_score`、`min_score`、`max_score`、`incomplete` 照舊但以列計。mean 以列為單位意味 target 多的 repo 權重較大（待決，見 §6）。

Markdown（`render_md`，`:788-805`）：表頭加「Target」欄；Worst Modules 小節標題由 `### {repo}`（`:782`）改為 `### {repo} / {target}`（target 為 null 時只寫 repo）。Markdown 非版本化契約，但為 v2 一併改。

### D-6 target 的取得與 prev 相容

- target 來源：從 `artifact_name` 解析（避免為選取而先讀 `index.json`）。解析函式放 `mcqreport/names.py`（與 `code_name` 同處、單一事實來源）：`code_target(repo, artifact_name) -> str | None`，用與 `collect_code.py:56-58` 同一格式（`mcq-code--<slug>--<target>--<8 位數>--<7 hex>`）fullmatch 並 `check_target`；不符回 `None`。`arch_weekly` 已 import `mcqreport.names`（`:15`），不增依賴；仍不 import `mcqweekly`（`:3`）。
- 一致性：驗證 artifact 時，`index.json` 的 `target`（`index.py:92`）若存在且與名稱解析值不同 → `invalid_artifact`（`"index.json target != artifact_name target"`）。`index.json` 缺 `target` 鍵不新增拒絕（`_read_and_check_index`，`:253-273` 現不讀 target；舊 artifact 相容）。（`index.json` 是否必有 target：只讀到 `index.py:92` 寫入端，未驗舊 artifact。）
- `--prev` 接受 v1 與 v2：v2 prev 列照 `(repo, target)`；v1 prev 列沒有 `target`，以 `provenance.artifact_name`（`:317` 寫入、`:556` 為已知鍵）經 `code_target` 解出；`provenance` 為 null 的列不可得 target → 視為無前期紀錄（這類列本來也不能比：`compute_delta` `:424-425`）。遷移週結果：v1 當時的「獲勝 target」與本週同名者可比，其餘 target 為 `missing_prev_week`；**不會**比錯 target。v1 與 v2 prev 同週內混合不會發生（單一檔案）。
- `--artifacts` 自動算前一週（`:523-528`）：同樣按 `(repo, target)` 分組選 prev 視窗內各 target 的代表。
- 只在前一週出現、本週視窗無候選的 target：不產列（否則 `collect_code.py:513` 的 `bad_statuses` 含 `missing_artifact` 會使 collect-code 因「某 target 停產」exit 3——行為改變）。代價：停產的 target 從週報消失、無提示（待決，見 §6）。

## 3. 介面

`names.py`：
```python
def code_target(repo: str, artifact_name: str) -> str | None:
    """Target part of a code artifact name, or None when the name is not mcq-code--<slug>--<target>--<day>--<rev7>."""
```

`arch_weekly.py`：
- `SCHEMA_VERSION = 2`。
- 新增 `_group_by_target(entries: list[dict]) -> dict[str | None, list[dict]]`；`build_arch_weekly` 對每個 repo 對每個 target 呼叫既有 `select_repo_artifact`、`_build_repo_row`（加 `target` 參數，寫入列）、`compute_delta`（簽名不變，輸入的 prev_row 已按 `(repo, target)` 取）。
- `_prev_rows_by_repo` → `_prev_rows_by_key`，鍵 `(repo.lower(), target)`，仍用 `_prev_row_is_absent`（`:399-406`）單一規則。
- `_valid_prev_row`（`:586-603`）：v2 列 `target` 須為字串或 null；v1 列沒有 `target` 鍵（容許缺）。
- `load_prev_report`：接受 `schema_version` ∈ {1, 2}（bool 仍拒）；錯誤訊息改「mcq-arch-weekly schema_version 1 or 2」。
- `_build_summary`：D-5。

不動：`select_repo_artifact`、`compute_delta`、`_check_prov_comparable`、`validate_code_artifact` 的分數邏輯、CLI 旗標（無新設定來源，這是 D-1 的主要優點）。

依賴方向：`arch_weekly` → `names`、`common`、`table`（現況 `:13-16`）；無新環；`mcqweekly.collect_code` 仍呼叫 `arch_weekly`，不反向。

## 4. 可驗契約

- C-1：同一 repo 兩個 target（`core`、`plugins`）各有視窗內 artifact，輸出 repos[] 有兩列，`target` 分別為 `"core"`、`"plugins"`，順序 `(repo.lower(), target)`；不論兩者 `committed_at` 先後，兩列都在。
- C-2：多 target repo 兩週資料（兩週皆含兩 target、provenance 相同）→ 兩列 `delta_status == "comparable"`，各自的 `prev_week_score` 來自同 target 的上週列；把本週兩 target 的 `committed_at` 先後對調，輸出的列內容不變。
- C-3：上週只有 `plugins`、本週只有 `core` → 本週 `core` 列 `missing_prev_week`；不會拿 `plugins` 的分數當 prev。
- C-4：同 `(repo, target)` 視窗內多筆候選 → 仍依 `select_repo_artifact` 規則（`committed_at`、`created_at`、`artifact_name`、`path`）取一筆。
- C-5：repo 本週無候選 → 一列 `target: null`、`status: "missing_artifact"`（與 v1 同）；`artifact_name` 無法解析 target 的候選 → 歸入 `target: null` 組。
- C-6：`index.json` 的 `target` 與名稱解析值不同 → 該列 `invalid_artifact`；`index.json` 無 `target` 鍵 → 不影響。
- C-7（單 target 等價）：對現有 `tests/test_arch_weekly.py` 的單 target 案例（該檔 `:97` 的 fixture 用 `target="repo"`；其餘未逐一讀），v2 輸出去掉各列 `target` 鍵、把 `summary` 的 `total_rows`／`scored_rows`／`null_rows` 對回 `total_repos`／`scored_repos`／`null_repos`、`schema_version` 改 1，必須與 v1（以 main 的實作產生並存成測試 golden）逐位元組相同。這是「單 target 行為不變」的證明；golden 在實作 PR 一次性由 main 產生，之後不再需要 v1 程式碼。
- C-8：`SCHEMA_VERSION == 2`，輸出 `schema_version` 為 2；summary 鍵清單與順序鎖定（改動必升版）。
- C-9：`--prev` 為 v1 檔：列的 target 由 `provenance.artifact_name` 解出；解出同名者可比，其餘 `missing_prev_week`；`provenance` 為 null 的 v1 列視為無前期。`--prev` 為 v2 檔：照 `(repo, target)`。`schema_version` 3、bool、缺值 → `bad_prev_report`。
- C-10：`code_target`：合法名稱回 target；非 `mcq-code--` 格式、slug 不符、非法 target、日期或 rev 長度不符 → `None`；target 含 `--` 時仍正確（尾端 8 位數日與 7 hex 為固定長度，fullmatch 不含歧義）。
- C-11：Markdown 表頭含「Target」欄；Worst Modules 標題含 target。
- C-12：`collect-code` 的 exit 判定（`collect_code.py:509-516`）在多 target、全部 ok 時仍為 0；任一列 `missing_artifact`／`invalid_artifact`／`src_failures` 仍 3。

測試策略：C-1…C-6、C-8…C-11 為 `build_arch_weekly`／`load_prev_report`／`code_target` 的純函式測試，使用 tmp_path 假 artifact 目錄（比照現有 `tests/test_arch_weekly.py`），無替身；C-7 為 golden；C-12 在 collect-code 現有測試上加一案例（未讀該測試檔）。驗收門檻由 PM 定。

## 5. PR 切分

1. PR-1：`names.code_target` ＋ C-10（獨立、無行為改變）。
2. PR-2：`arch_weekly` v2（分組、prev 鍵、summary、md、`load_prev_report`）＋ C-1…C-9、C-11、C-12 ＋ golden；同 PR 更新 `docs/periodic.md:382-401` 與 `docs/weekly-driver.md:184-185` 的 `mcq-arch-weekly v1` 字樣與新增「多 target」一節、README 更新。因版本與形狀必須一起升，不可再拆。
3. 下游遷移（PR 之外）：見 §6。

## 6. 風險、待決、未驗

**下游影響與遷移（需經 PMO 與下游團隊對齊）**
- 下游（成本週報與其週表，由另一個團隊維護）讀 `arch-weekly.json` 與 `run.json`。我**未讀下游程式**，不知道它如何用 `repos[]`（是否以 `repo` 為唯一鍵、是否檢查 `schema_version == 1`）。依契約精神它只接受已知版本，v2 會被拒；即使放行，`repo` 不再唯一，以 repo 為鍵的 join 會覆蓋或重複。
- 本 repo 內 `render_md(report, task_table)` 並列週表只是把兩個 Markdown 拼接（`arch_weekly.py:726-742`），不以 repo join（已讀）。
- `run.json` 的欄位未讀（`collect_code.py:678` 只確認寫出）；本設計不改 `run.json`。
- 遷移建議：先與下游團隊對齊 v2 欄位（`target`、summary 的 `*_rows`），下游先支援讀 v1／v2 並以 `(repo, target)` 為鍵，再發 v2 實作。遷移週的 delta 行為見 D-6。

**待決**（選項＋建議）
1. 主方案：(a) per-target 列＋v2（建議）／(b) 主 target 設定＋v1／(c) 加權合併（拒絕）。（PM 決；改變輸出契約，需 PMO 與下游對齊。）
2. 單 target 位元組逐位不變是否為硬性要求：若是，需「target 鍵只在多 target repo 出現」，但列形狀依資料而變；建議不採，以 C-7 投影等價為準。（PM 決。）
3. summary 命名：`*_rows` 取代 `*_repos`（建議）／保留舊名但語意為列數（不建議，名稱說謊）。mean／min／max 以列計還是以 repo 平均再平均。（PM 決；下游對齊。）
4. 停產 target（只在前一週有）是否要呈現：現設計不呈現。選項：summary 加 `dropped_targets` 計數／清單（建議，但屬 v2 形狀的一部分，要在升版時一次定）。（PM 決。）
5. `null` target 組的處理（名稱不可解析）是否改為直接拒絕整份 manifest（`bad_manifest`）：現 `_validate_manifest_entry`（`:173-199`）對 `artifact_name` 只要求非空字串；收緊會讓舊 manifest 失效。建議不收緊。（PM 決。）
6. 若日後要「只看部分 target」：加選填 `--targets` 過濾（本單不做）。

**風險**：列數隨 target 數成長，下游表格變長；目標名稱含 `.`、`-` 等字元時下游顯示需處理（推論）。

**未驗**：下游讀取端行為；`run.json` 欄位；舊 artifact 的 `index.json` 是否必有 `target`；`tests/test_arch_weekly.py` 與 collect-code 測試未逐一讀；`tests/test_public_names.py` 以實作 PR 為準（本 PR 只含設計文件）。
