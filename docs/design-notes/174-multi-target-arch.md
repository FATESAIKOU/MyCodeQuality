# 174 arch-weekly：同一 repo 多個 target 的 artifact 選擇

狀態：設計草案 r4（回應審查 F-1…F-6；r3 回應 W-1…W-3、N-1…N-4；r4 回應 R-1、R-2、R-3、nit-1…3）。基準：`origin/main` 055df3d。引用格式「路徑:行號」，皆為對該 commit 實際讀過的檔案；沒讀的標「未讀」。範例用合成名稱 `acme/widgets`。

## 0. 對齊清單（需 PMO／下游團隊對齊；PM 先看這裡）

1. 輸出契約升 `mcq-arch-weekly` schema_version 2（`repos[]` 加 `target`、summary 改名；D-4、D-5）——下游讀取端要先支援 v1／v2。
2. 下游以 `(repo, target)` 為鍵，不可再以 `repo` 為唯一鍵（§6 下游）。
3. summary 欄位 `scored_repos`／`null_repos` 改為 `scored_rows`／`null_rows`，新增 `total_rows`、`dropped_targets`（D-5）。
4. **collect-code 的每週候選上限語意變更（F-1，D-0）**：由「每 repo 每 ISO 週 K 份」改為「每 (repo, target, ISO 週) K 份」；`--max-candidates-per-week` 的語意與 `docs/weekly-driver.md:170` 文字隨之改變；manifest 形狀不變、不升版；`run.json` 只加一個選填鍵 `targets_skipped`（W-3）、`schema_version` 仍 1；`candidates_skipped` 語意由「每 repo 被丟份數」變為「該 repo 所有 target 被丟份數之和」，下游若讀它會看到數字變大（N-4）。單週下載量最壞為舊值 × target 數，但受新的 `--max-targets-per-repo`（預設 8）限制：最壞為 `K × 8`（W-3）。
5. 停產 target 不產列、改列入 `dropped_targets`，不影響 exit（D-6；待決 #4）。
6. **遷移週 delta 斷裂（W-2）**：第一個 v2 週的 `--prev` 若是 v1 檔，有 target 的列的 delta 全部為 `missing_prev_week`（只有 `target: null` 列能拿到前期；D-6），下游在遷移那一週會看到 delta 全缺。
7. **Markdown 表頭改動（W-2）**：表頭新增「Target」欄、Worst Modules 小節標題改為 `### {repo} / {target}`、Summary 行改為 `Rows: … (repos: …)`（D-5）；人讀的週報版面與舊版不同（非版本化契約，但下游若解析 Markdown 需知）。
8. **target 數上限（W-3，PM 裁定）**：collect-code 新增 `--max-targets-per-repo`（預設 8）；超出者不收集，並在 `run.json.targets_skipped` 與 exit 3 讓它可見（D-0）。
9. **已知限制（W-1）**：截斷鍵（`created_at`）與選取鍵（`committed_at`）不一致，D-0／D-1 的「資訊不丟」不包含這一種情況；警告全文見 D-0「文件警告全文」，由 `docs/weekly-driver.md:170` 轉載。PMO 與下游不可假設「每個 target 的 committed_at 最新者必在 arch-weekly 輸入中」。

## 1. 問題

- `src/mcqreport/arch_weekly.py:224-238`：`select_repo_artifact(candidates, window)` 先濾 `window["from_dt"] <= c["_committed_dt"] < window["to_dt"]`，再以 `(committed_at 新→舊, created_at 新→舊, artifact_name, path)` 排序取第一筆。**每個 repo 只回一筆**；排序鍵不含 target。
- `:512-518,531-533`（`build_arch_weekly` 自 `:512` 起）：`by_repo` 以 `entry["repo"].lower()` 分組，每 repo 只選一筆、只產一列。
- artifact 名含 target：`src/mcqreport/names.py:53` `return f"mcq-code--{slug}--{target}--{day}--{rev[:7]}"`；`src/mcqweekly/collect_code.py:56-58` 的 `code_artifact_pattern` 以 `([A-Za-z0-9._-]+)` 抓 target。
- collect-code 刻意保留所有 target 的候選：`docs/design-notes/120-collect-code.md:119` 「同一 repo 可能有多個 `target` 或同日多次 commit，`collect-code` 應保留去重後的全部候選讓 `arch-weekly` 單一權威執行選取」。
- **但 collect-code 的每週上限會先丟候選（F-1）**：`src/mcqweekly/collect_code.py:72-86` `_keep_newest_per_week` 依 ISO 週分組（`:75-78`），每組依 `created_at` 新→舊只留前 `max_candidates_per_week`（預設 5，`:42`），**分組不含 target**；呼叫點 `:132`；被丟的份數只累計進 `run.json` 的 `candidates_skipped`（`:441`、`:672`，每 repo 一個計數），報告不列、`_compute_exit_code`（`:505-516`，`bad_statuses` 在 `:512`）不看，exit 仍為 0。實例（審查重現）：一個 repo 本週 `core` 推 6 次、`plugins` 推 1 次，K=5 時 `plugins` 的唯一候選被丟，arch-weekly 永遠看不到它。所以 D-1「資訊不丟」要成立，上游候選保留必須一起改（D-0）。
- **截斷鍵與選取鍵不同（W-1）**：截斷依 `created_at`（`src/mcqweekly/collect_code.py:83`，在 `choose_code_artifacts` 內經 `:132` 呼叫；`:435` 呼叫它），而 arch-weekly 的選取依 `committed_at` 優先（`src/mcqreport/arch_weekly.py:224-238`）。`committed_at` 要到 `collector.get_verified`（`src/mcqweekly/collect_code.py:482`，`:299` 的 commits API）才取得，而 `:435` 先於 `:482`，截斷時未知。`docs/design-notes/120-collect-code.md:119` 已警告此事，(2) 全文：「(2) 同一 repo 可能有多個 `target` 或同日多次 commit，`collect-code` 應保留去重後的全部候選讓 `arch-weekly` 單一權威執行選取，避免兩處重複實作或與 `committed_at` 排序衝突」（本設計 r2 只引了前半；同行 (1) 說明去重鍵與 `select_repo_artifact` 排序相容，僅限同名 re-run，不涵蓋不同 rev）。這是現行缺口，D-0 評估見下。
- manifest 條目**沒有 target 欄**：`src/mcqweekly/collect_code.py:484-492`（條目鍵為 `repo`、`artifact_name`、`committed_at`、`artifact_created_at`、`path`）；`src/mcqreport/arch_weekly.py:190-199` 驗證後也只保留這些鍵。target 只能由 `artifact_name` 解析，或讀 `index.json` 的 `target`（`src/mcqreport/index.py:92`，`src/mcqweekly/collect_code.py:158-164` 驗證它是合法 target）。
- 後果（issue 描述）：acme/widgets 有 target `core`、`plugins`，每次 push 都產 artifact。誰當週的 `committed_at` 較新，誰就是該 repo 的代表；本週 `core`、上週 `plugins` 時，`compute_delta`（`:409-435`）比的是兩個不同模組集合，或 provenance 的 `artifact_name` 不同但 `_check_prov_comparable`（`:384-396`）只比 `qmetrics_ref`、`python_version`、`formula_version`，**完全不看 target**，所以會輸出「comparable」的假 delta。（推論：這是現行缺陷的第二面，issue 只提到 not_comparable。）

## 2. 決定與替代案

### D-0 collect-code 候選保留納入本單範圍（F-1，擋合併項）

現況見 §1。選項：

- **(i) 上限改為每 `(repo, target, ISO 週)` K 份（建議）**：`_keep_newest_per_week` 的分組鍵由 `(iso.year, iso.week)` 改為 `(target, iso.year, iso.week)`。target 已在 `choose_code_artifacts` 解析並驗證（`:112-116`），只需把它存進 `by_name` 的列（`:124` 的 `{**item, "day": yyyymmdd}` 加 `"target": target`），實作時確認下游使用 `chosen` 列處沒有鍵白名單（本設計未逐處讀）。每個 target 各自最多 K 份，所以任一 target 只要本週有候選就至少留一份（K ≥ 1，`:47` 已驗），C-1 在 K 任何合法值下成立。
- **(ii) 維持每 repo 上限、改成每 target 至少保留一個**：先每 target 取最新一份，再依新→舊補到 K。比較：保住 K 的「每 repo 下載量上界」這一原意；但 target 數 T > K 時仍須超過 K（「至少一個」與「上限 K」互斥，要另定規則）；規則是兩階段、較難說明與測試；單一高頻 target 仍可擠壓其他 target 的第 2…K 份（不影響本單目標，但行為不直覺）。
- (iii)（審查提出的最低限）只把被丟的 target 寫進 `run.json`：不修丟失，只讓它可見；拒絕作為主方案，可與 (i) 疊加但不需要。

選 (i) 的理由：規則一句話（上限的單位是「一條時間序列」，而 `(repo, target)` 才是一條時間序列，與 D-1 的列單位一致）、與 `120-collect-code.md:119` 的「保留全部候選」意圖相容、不引入兩階段規則。代價：下載與 commits 查詢的最壞量由每 repo `K×週數` 變為 `K×週數×T`（原上限的動機見 `docs/design-notes/120-collect-code.md:121`（修訂段，非原裁決）：單 repo 在 3 秒節流下的耗時；T 的上界由下述 `max_targets_per_repo` 限制；各 repo 實際 target 數分布未測）；`--max-candidates-per-week` 仍可由操作者調小。

**W-1 評估：新的 per-(repo,target,週) 上限仍可能擠掉 committed_at 最新的候選嗎？——會，但條件窄。**
- 重現（`PYTHONPATH=src`，同一 target、同一 ISO 週 6 份候選，commit 時間與 workflow 完成順序相反——例如較早 commit 的 workflow 被重跑而 `created_at` 較新；K=5）：`choose_code_artifacts` 保留 `bbbbbbb…fffffff` 五份、丟 `aaaaaaa`（`skipped == 1`）；而 `aaaaaaa` 的 `committed_at` 最新，arch-weekly 依 `:224-238` 本會選它，它不在 manifest（輸出：`kept ['bbbbbbb','ccccccc','ddddddd','eeeeeee','fffffff'] skipped 1`、`committed_at-newest: aaaaaaa survives: False`）。
- 必要條件：同一 `(repo,target,週)` 內候選 > K（預設 5）**且**「committed_at 最新者」的 `created_at` 排在該組倒數（需 ≥K 份 created_at 更新者；「通常是對舊 commit 的重跑」為推論，未從真實 artifact 驗證）。D-0 (i) 只把「跨 target 互擠」移除，沒有也無法移除這一組內的鍵不一致；此條件在 r2 前即存在（舊規則是每 repo 每週 K 份，更容易觸發），所以 (i) 只會讓它更少發生。
- 選項：(A) 把 committed_at 前移到截斷前：每份候選多一次 commits API（`:299`），與 `120-collect-code.md:121` 的節流動機衝突（成本 = 全部候選數而非 K×T 份），且 committed_at 取得失敗時（`:482` 現行的失敗路徑）要新增「該候選能否參與排名」規則。(B) 每組保留較多候選（K 調大）：不消除條件，只提高門檻、增加下載。(C) **接受並鎖定（建議）**：D-0 與 D-1 的措辭由「資訊不丟」改為「每 `(repo,target,週)` 保留 created_at 最新的 K 份；committed_at 與 created_at 的順序不一致且該組候選 > K 時，arch-weekly 看不到 committed_at 最新者，為已知限制」；以 C-18 測試鎖現況（截斷鍵為 created_at），並在 `docs/weekly-driver.md:170` 的上限說明加下列警告（定稿全文，PR-0 照抄）。若日後實務上觸發，再單獨開單做 (A)。
- **文件警告全文**（繁中定稿；`docs/weekly-driver.md:170` 於 `--max-candidates-per-week` 說明末尾接「注意：」一句）：「注意：上限依 `created_at` 截斷，而 arch-weekly 依 `committed_at` 選取；兩者順序不一致，且同一 (repo, target, ISO 週) 的候選數超過上限時，`committed_at` 最新者可能不在收集結果中。」
- 建議 (C)：該缺口現行已存在、觸發面窄（需 >K 份同組且重跑倒序）、(A) 的成本與 120 文件的節流設計相衝；本單不引入新的 API 呼叫。（PM 決；列入 §6 待決 #7。）

**W-3 每 repo 總候選上限（PM 裁定）**：(i) 讓下載量最壞為 `K × 週數 × T`，T 無上限。新增 `max_targets_per_repo`（CLI `--max-targets-per-repo`，預設 `DEFAULT_MAX_TARGETS_PER_REPO = 8`，合法範圍 1–`MAX_TARGETS_PER_REPO_CAP`（=50，與 K 的 cap 同層級的常數，`src/mcqweekly/collect_code.py:43` 旁）；驗證沿用 `_validate_max_candidates_per_week`（`:46-52`）的形狀，錯誤 `bad_arguments`）。
- 規則：`choose_code_artifacts` 在 `by_name`／`non_expired` 之後、`_keep_newest_per_week` 之前，取出本 repo 有（非過期、視窗內）候選的 target 集合；超過 N 個時，依 target 名稱字典序保留前 N 個，其餘 target 的候選全部不收集。因此單 repo 最壞下載量 ≤ `K × 週數 × N`（預設 `5 × 週數 × 8`）。
- 回傳值：`choose_code_artifacts` 由 `(chosen, all_expired, skipped)` 改為再多回傳 `skipped_targets: list[str]`（已排序）——簽名改動僅限 `collect_code` 內部（呼叫點 `:435` 與測試；`mcqreport` 不 import 它）。`_collect_online`（`:422-448`）新增與 `candidates_skipped`（`:425`）平行的 `targets_skipped: dict[str, list[str]]`（預設每 repo 空串列）。
- 可見訊號（不靜默）：(1) `run.json` 加選填鍵 `targets_skipped`（`{repo: [target…]}`，只含非空者；形狀為加鍵、`schema_version` 仍 1，`:661`）。(2) `_compute_exit_code`（`:503-516`）新增一個參數 `targets_skipped`，任一 repo 非空 ⇒ `EXIT_INCOMPLETE`（3）——理由：被丟的 target 的資料整個沒進 arch-weekly，與 `missing_artifact` 同屬收集不完整；與 D-6 的「target 停產不影響 exit」不同，因為這裡是上限丟的、不是 target 自然消失。(3) 結束時對每個有 skipped 的 repo 在 stderr 印一行 `warning: <repo> targets skipped by --max-targets-per-repo=N: t1,t2`（沿用 collect-code 現有的 stderr 診斷輸出方式；該輸出函式的位置本設計未讀，實作 PR 對齊）。manifest 不記（manifest 只記已收集的條目，記丟失者會改形狀）。
- `--offline`：不重新截斷（比照 K），不計 `targets_skipped`（沿用 run.json 既有行為，`:672` 的離線值為空；實作確認）。
- 單 target 與 ≤8 target 的 repo：行為與現行逐位相同，`targets_skipped` 空、exit 不變。
- 替代案（捨棄）：把 skipped 寫進 manifest（改形狀、要升版）；超出者不 exit 3 只警告（會靜默丟資料，PM 要求可見）；依最近活動而非名稱序保留（名稱序決定性、不需 commits API，且與 D-5 排序一致）。

**相容性與版本**：
- manifest（`mcq-code-artifacts`，`schema_version` 1，`src/mcqweekly/collect_code.py:647`）形狀不變，只是同樣輸入下可能多幾筆條目 ⇒ **不升版**。既有 manifest 檔照常被 `arch-weekly` 讀取（它們只是缺那些被舊規則丟掉的候選，無需遷移）。
- `run.json`（`schema_version` 1，`:661`）：`candidates_skipped` 仍是每 repo 一個計數，語意改為「所有 target 被丟份數之和」；新增選填鍵 `targets_skipped`（W-3；加鍵不升版——讀取端對未知鍵的行為未讀，列入 §6 未驗，§0 項 4 要求下游對齊）。
- 離線模式（`--offline`）沿用 manifest 記錄的候選、不重新截斷（`tests/test_weekly_collect_code.py:738-758` 已測），不受影響。
- 單 target repo：分組只多一個常數 target 維度，結果與現行逐位相同（既有測試 `tests/test_weekly_collect_code.py:700-736`、`:996-1004`、`:1003-1017` 的資料皆單一 target `main`，應不需改）。
- 要改的文字：`docs/weekly-driver.md:170`（同處新增 `--max-targets-per-repo N`（整數 `1`–`50`，預設 `8`；非法 → exit 2 `bad_arguments`）說明句：「每 repo 最多收集 N 個 target（依名稱字典序）；超出者不收集，列入 `run.json` 的 `targets_skipped` 並使 exit 為 3」；並依 C-15 把原句「同分時 `artifact_name` 升冪」保留不動；「每 `(repo, 名稱日期所屬 ISO 週)`」→「每 `(repo, target, 名稱日期所屬 ISO 週)`」）、`src/mcqweekly/cli.py:96` help（`per repo per ISO week` → `per repo target per ISO week`）、`src/mcqweekly/collect_code.py:73,100` docstring、`--max-targets-per-repo` 的 help 與 `docs/weekly-driver.md`（同處）；`docs/design-notes/120-collect-code.md:121` 是歷史裁決，不改原文，另在其後加一行「#174 修訂：上限改為每 (repo, target, 週)」。

**PR 切分**：獨立 **PR-0**（見 §5；含 W-3），先於 arch-weekly v2 合併或同批；它單獨成立（沒有 v2 也修好「target 被丟」的資訊遺失），且不依賴 `names.code_target`。

### D-1 每個 `(repo, target)` 一列（案 a，建議）

- 分組鍵由 `repo.lower()` 改為 `(repo.lower(), target)`；`select_repo_artifact` 本身**不改**（輸入改為單一 target 的候選）。
- 本週列集合 ＝ 本週視窗內**有候選的所有 target**；某 repo 本週視窗內完全沒候選 → 維持 v1 行為，一列 `status: missing_artifact`，`target: null`。
- prev-week 比對鍵：`(repo.lower(), target)`。這同時修好「比到不同 target」與「假 comparable」。
- 優點：每 target 的最新候選不再被其他 target 擠掉（前提是 D-0；不含 W-1 的組內 created_at／committed_at 不一致限制，已知限制）、無設定、無任意權重、行為決定性（target 名只當分組鍵，不再靠 commit 時刻決勝）。缺點：輸出形狀變（見 D-4 版本與 D-5 下游影響）；列數隨 target 數增加。

### D-2 固定主 target 的設定（案 b）

- 需要新設定來源。現況：`--repos` 是 `mcq-weekly-repos` v1，`repos` 只能是字串清單（`src/mcqreport/arch_weekly.py:137-141`；`src/mcqweekly/repos.py` 只讀了前 40 行，共用此格式，未讀完）。可選來源：(i) `--repos` 升 v2 放 `{repo, primary_target}`——兩個 CLI（`mcq-report arch-weekly`、`mcq-weekly collect-code`）與 `repos.py` 都要改，格式變更波及所有讀 repos.json 的指令；(ii) 新旗標 `--primary-target OWNER/REPO=TARGET`（可重複），collect-code 要轉傳；(iii) policy 檔（如 `drift_policy.py` 的 `mcq-caller-policy`，`src/mcqreport/drift_policy.py:1`）——那是 drift 專用、`TOP_KEYS` 拒絕未知鍵（`:23`），不該混用。
- 未設定的 repo 仍有同樣的跳動問題，需要另一個預設規則（例如字典序最小 target）才決定性，但「預設主 target」與「當週沒有該 target 的 artifact」時仍要定義（missing_artifact 還是退而求其次）。
- 優點：輸出形狀不變、可維持 v1。缺點：其他 target 的分數整個不可見（靜默丟資訊）、新增設定面、仍要定義缺席行為。
- 結論：不當主方案；若 PM 要「只看某些 target」，可在 D-1 之上加選填的 `--targets` 過濾（延後，不在本單範圍）。

### D-3 加權合併（案 c）

- 需要每個 target 的權重（新設定，來源同 b 的三選項）；不同 target 的模組集合不同，分數不可通約（均值無語意基準）；`worst_modules` 要合併（各 target 的 `path` 可能衝突）；provenance 是單一 `qmetrics_ref`／`rev`，多 target 可能不同，`_check_prov_comparable` 無法套用。
- 結論：拒絕。語意不明、設定面最大、可比性最難證明。

### D-4 版本策略：schema_version 2

- 契約規則：`docs/weekly-compare.md:74` 「`metrics` 的清單（名稱與順序）是契約；任何增、刪、改序都必須升輸出 `schema_version`」；`:75` 「下游讀取端只接受已知版本…不做『≥2 自動放行』」。該規則寫在 compare 文件，但輸出契約的同一精神適用於 `mcq-arch-weekly`（推論；arch-weekly 自己的版本規則文件未找到，`docs/periodic.md:400` 只寫 `schema_version: 1`）。
- D-1 對 repos[] 加 `target` 鍵、改變列數與 summary 語意 ⇒ 升 `SCHEMA_VERSION = 2`（`src/mcqreport/arch_weekly.py:19`）。`load_prev_report` 的版本檢查（`:615-616`）放寬為接受 1 與 2（見 D-6）。
- 「單 target 行為與輸出不變」的精確定義：**單 target repo 的選取、分數、delta、delta_status 與 v1 完全相同**；位元組不可能逐位不變（多了 `target` 鍵、`schema_version` 為 2）。證明方式見 C-7（投影等價測試）。若 PM 要求單 target 位元組逐位不變，只有「`target` 鍵只在多 target repo 出現」一途，那會讓列形狀依資料而變，下游得處理兩種形狀，**不建議**，列為待決。

### D-5 輸出形狀（v2）

repos[] 每列在 `repo` 之後加 `target`（字串，或 `null`：該 repo 本週無任何候選，或 `artifact_name` 無法解析出 target）。其餘列鍵與順序不變。排序鍵：`(repo.lower(), target is not None, target or "")`——`target` 為 `None` 的列排在同 repo 其他列之前，且不會讓 `None` 與字串直接比較（否則 `TypeError`）。同一 repo 至多一列 `None`（C-5）。

summary（`src/mcqreport/arch_weekly.py:469-499` 現為 `total_repos`、`scored_repos`、`null_repos`…，全以列數計；`:490-492` 寫出這三鍵）：列數 ≠ repo 數後，`*_repos` 名稱會說謊。v2：`total_repos`（distinct repo 數）、`total_rows`、`scored_rows`、`null_rows` 取代 `scored_repos`／`null_repos`；新增 `dropped_targets`（D-6，`[{"repo","target"}]`，依同排序鍵排序）；`null_by_reason`、`comparable_deltas`、`mean_score`、`min_score`、`max_score`、`incomplete` 照舊但以列計。mean 以列為單位意味 target 多的 repo 權重較大（待決，見 §6）。

**改名的下游影響清單**（對 origin/main 已 `grep -rn "scored_repos\|null_repos\|total_repos"` 全 repo）：
- `src/mcqreport/arch_weekly.py:490-492`（寫出）；`:797`（`render_md`：`- Repos: {s['scored_repos']}/{s['total_repos']} scored`）——v2 改為 `- Rows: {scored_rows}/{total_rows} scored (repos: {total_repos})`（`total_repos` 仍可用；單 target 時列數與 repo 數相同）。
- `tests/test_arch_weekly.py:251`（`scored_repos == 0`）、`:503-505`（`total_repos`／`scored_repos`／`null_repos`）、`:719` 註解、`:735-737`——改用 `*_rows`（單 target 資料，值不變）；`:503`、`:735` 的 `total_repos` 仍有效。
- `docs/design-notes/109-architecture-score.md:536-538,576,589-597,640,649`：v1 summary 的歷史定義。不改原文，在該節加一行「v2 見 #174：`*_repos` → `*_rows`」。
- `docs/periodic.md:382-401`、`docs/weekly-driver.md:184-185` 的 summary／版本字樣（PR-2 更新，§5）。
- 下游讀取端：未讀（§6）。

Markdown（`render_md`，`:788-805`）：表頭加「Target」欄；Worst Modules 小節標題由 `### {repo}`（`:782`）改為 `### {repo} / {target}`（target 為 null 時只寫 repo）。Markdown 非版本化契約，但為 v2 一併改。

### D-6 target 的取得與 prev 相容

- target 來源：從 `artifact_name` 解析（避免為選取而先讀 `index.json`）。解析函式放 `mcqreport/names.py`（與 `code_name` 同處、單一事實來源）：`code_target(repo, artifact_name) -> str | None`，用與 `src/mcqweekly/collect_code.py:56-58` 同一格式（`mcq-code--<slug>--<target>--<8 位數>--<7 hex>`）fullmatch 並 `check_target`；不符回 `None`。`arch_weekly` 已 import `mcqreport.names`（`:15`），不增依賴；仍不 import `mcqweekly`（`:3`）。
- 一致性：驗證 artifact 時，`index.json` 的 `target`（`src/mcqreport/index.py:92`）若存在且與名稱解析值不同 → `invalid_artifact`（`"index.json target != artifact_name target"`）。`index.json` 缺 `target` 鍵不新增拒絕（`_read_and_check_index`，`:253-273` 現不讀 target；舊 artifact 相容）。（`index.json` 是否必有 target：只讀到 `src/mcqreport/index.py:92` 寫入端，未驗舊 artifact。）
- `--prev` 接受 v1 與 v2：v2 prev 列照 `(repo, target)`；v1 prev 列沒有 `target`，以 `provenance.artifact_name`（`:317` 寫入、`:556` 為已知鍵）經 `code_target` 解出；v1 列有 `provenance`（`status` 為 `ok`，或非 ok 但帶 provenance，見 `_build_repo_row` `:438-466`：非 ok 列的 provenance 取自 payload 或為 null）才解得出 target。**`provenance` 為 null 且非 `missing_artifact` 的 v1 列**（如 `invalid_artifact`）不可得 target，規則（與 `compute_delta` 現行實作逐行對齊，`:409-435`）：不丟棄、不視為無前期，而以鍵 `(repo.lower(), None)` 收進 prev 表（`_prev_row_is_absent`，`:399-406`，只對 `None` 與 `missing_artifact` 回真，所以它仍是「存在的」prev 列）。結果：
  - 本週該 repo 的 `target: null` 列（`missing_artifact` 或名稱不可解析者）拿到它，走 `compute_delta` 現有路徑（`curr score None` ⇒ `not_comparable`、`["curr_score_null", "prev_score_null"]`，`:412-419`），與 v1 相同。
  - 本週該 repo 有 target 的列拿不到它 ⇒ `missing_prev_week`（v1 在此情況會是 `not_comparable`／`prev_score_null`，`:424-425`）。這是**僅限遷移週、僅限這類 v1 列**的已知差異，不比錯 target，亦不寫 `compute_delta`。
  - `missing_artifact` 的 v1 列：照 `_prev_row_is_absent` 不收進 prev 表，與現行相同。
  遷移週結果：v1 當時的「獲勝 target」與本週同名者可比，其餘 target 為 `missing_prev_week`；**不會**比錯 target。v1 與 v2 prev 同週內混合不會發生（單一檔案）。
- `--artifacts` 自動算前一週（`:523-528`）：同樣按 `(repo, target)` 分組選 prev 視窗內各 target 的代表。
- **repo 層缺席的前期回退（PM 裁定 3，實作與本段一致；對照 D-4「單 target 行為不變」）**：本週某 repo 視窗內零候選（`missing_artifact`、`target: null`）時，若前一週該 repo 的非缺席列「恰有一列」，就取它作為 `prev_week_score` 來源（`compute_delta` 仍走 curr 為 null 的分支，`delta_status` 與 `delta_reason` 不變）；前一週有多列（多 target）則不取，`prev_week_score` 為 `null`。理由：v1 在這種情況必取前期分數（`test_curr_null_keeps_prev_week_score`，中-6e），單 target repo 整週缺席是 v1 的既有行為；若只靠 `(repo, None)` 的鍵，單 target repo 在缺席週會失去前期分數，與 D-4「單 target 的 delta 與 v1 相同」矛盾。此回退不會造成假 comparable（curr 分數為 null 時不比對），也不會把其他 target 的分數借給有候選的 target（那些列仍只走 `(repo, target)` 鍵，C-3）。轉紅測試：`test_c7_single_target_projection_equals_v1_golden`（拿掉回退 → golden 的 W49 `b` 列 `prev_week_score` 由 75.0 變 null，已實測轉紅）與 `test_c17_dropped_target_is_informational_and_repo_absence_is_exit_3`（斷言 `prev_week_score == 40.0`，已實測轉紅）。
- **index.json target 為 null（PM 裁定 5）**：視為不存在，不做比對（`test_c6_…` 的 `acme/third` 列）；只有非 null 且與名稱解析值不同者 → `invalid_artifact`。
- **缺席規則（對稱化，F-4）**：
  - **repo 層缺席**（該 repo 本週視窗內零候選）：維持 v1，一列 `target: null`、`missing_artifact`；`src/mcqweekly/collect_code.py:512` 的 `bad_statuses` 含它，exit 3。
  - **target 層缺席**（該 repo 本週仍有其他 target 的候選，但某 target 前一週有「非缺席」的 prev 列、本週無候選）：**不產列**，而列入 `summary.dropped_targets`（資訊性，不影響 exit；否則 collect-code 因「某 target 停產」exit 3，是行為改變）。這與 repo 層的差別有意為之：整個 repo 消失是收集失敗；單一 target 停產是正常的演化。
  - repo 層缺席時不再另列 `dropped_targets`（該 repo 的 `missing_artifact` 列已表達）。
  - 想把 target 層缺席也當失敗的替代案：產 `target: "<停產者>"`、`missing_artifact` 列（exit 3）——與 repo 層完全對稱，但 target 正常停產會讓每週 exit 3 直到 prev 不再含它；不建議，列入待決 #4。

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
- `_build_summary`：D-5（含 `dropped_targets`）。
- 列排序用 `_row_sort_key(row) -> tuple[str, bool, str]`（D-5 的鍵，單一定義處）。

`collect_code.py`（PR-0）：`_keep_newest_per_week` 分組鍵加 `target`；`choose_code_artifacts` 的列多 `target`，新參數 `max_targets_per_repo`（預設 `DEFAULT_MAX_TARGETS_PER_REPO`）、回傳多 `skipped_targets: list[str]`；`_collect_online` 與 `run_collect_code` 傳遞 `max_targets_per_repo`；`_compute_exit_code` 多 `targets_skipped` 參數；`run.json` 多選填鍵 `targets_skipped`；CLI 多 `--max-targets-per-repo`（`src/mcqweekly/cli.py:93` 旁）。

不動：`select_repo_artifact`、`compute_delta`、`_check_prov_comparable`、`validate_code_artifact` 的分數邏輯、CLI 旗標（無新設定來源，這是 D-1 的主要優點）。

依賴方向：`arch_weekly` → `names`、`common`、`table`（現況 `:13-16`）；無新環；`mcqweekly.collect_code` 仍呼叫 `arch_weekly`，不反向。

## 4. 可驗契約

- C-1（`build_arch_weekly` 層；端到端候選保留由 C-13 保證）：同一 repo 兩個 target（`core`、`plugins`）各有視窗內 artifact，輸出 repos[] 有兩列，`target` 分別為 `"core"`、`"plugins"`，順序 `(repo.lower(), target)`；不論兩者 `committed_at` 先後，兩列都在。
- C-2：多 target repo 兩週資料（兩週皆含兩 target、provenance 相同）→ 兩列 `delta_status == "comparable"`，各自的 `prev_week_score` 來自同 target 的上週列；把本週兩 target 的 `committed_at` 先後對調，輸出的列內容不變。
- C-3：上週只有 `plugins`、本週只有 `core` → 本週 `core` 列 `missing_prev_week`；不會拿 `plugins` 的分數當 prev。
- C-4：同 `(repo, target)` 視窗內多筆候選 → 仍依 `select_repo_artifact` 規則（`committed_at`、`created_at`、`artifact_name`、`path`）取一筆。
- C-5：repo 本週無候選 → 一列 `target: null`、`status: "missing_artifact"`（與 v1 同）；`artifact_name` 無法解析 target 的候選 → 歸入 `target: null` 組。
- C-6：`index.json` 的 `target` 與名稱解析值不同 → 該列 `invalid_artifact`；`index.json` 無 `target` 鍵 → 不影響。
- C-7（單 target 等價）：對現有 `tests/test_arch_weekly.py` 的單 target 案例（該檔 `:97` 的 fixture 用 `target="repo"`；其餘未逐一讀），v2 輸出去掉各列 `target` 鍵、把 `summary` 的 `total_rows`／`scored_rows`／`null_rows` 對回 `total_repos`／`scored_repos`／`null_repos`、`schema_version` 改 1，必須與 v1（以 main 的實作產生並存成測試 golden）逐位元組相同。這是「單 target 行為不變」的證明；golden 在實作 PR 一次性由 main 產生，之後不再需要 v1 程式碼。
- C-8：`SCHEMA_VERSION == 2`，輸出 `schema_version` 為 2；summary 鍵清單與順序鎖定（改動必升版）。
- C-9：`--prev` 為 v1 檔：列的 target 由 `provenance.artifact_name` 解出；解出同名者可比，其餘 `missing_prev_week`；`provenance` 為 null 且非 `missing_artifact` 的 v1 列以 `(repo, None)` 收進 prev 表：只被本週 `target: null` 列使用（走現有 `compute_delta`，`delta_reason` 為 `["curr_score_null","prev_score_null"]`），有 target 的列得 `missing_prev_week`；`missing_artifact` 的 v1 列視為無前期（`_prev_row_is_absent`）。`--prev` 為 v2 檔：照 `(repo, target)`。`schema_version` 3、bool、缺值 → `bad_prev_report`。
- C-10：`code_target`：合法名稱回 target；非 `mcq-code--` 格式、slug 不符、非法 target、日期或 rev 長度不符 → `None`；target 含 `--` 時仍正確（尾端 8 位數日與 7 hex 為固定長度，fullmatch 不含歧義）。
- C-11：Markdown 表頭含「Target」欄；Worst Modules 標題含 target。
- C-13（F-1，collect-code）：同一 repo 同一 ISO 週，`core` 6 份、`plugins` 1 份、K=5 → `plugins` 那份被保留，`core` 保留 5 份，`candidates_skipped[repo] == 1`；K=1 → 每 target 各 1 份。
- C-14（F-1，端到端，PR-2）：以 C-13 的資料經 collect-code 的 fixture 產出 manifest，餵 `build_arch_weekly`，repos[] 含 `plugins` 列。
- C-15（F-1，單 target 不變）：單 target repo 在 K 各值下，`chosen`、`skipped` 與改前相同（沿用 `tests/test_weekly_collect_code.py:996-1004`、`:700-736` 既有斷言）；manifest／run.json 的 `schema_version` 仍為 1。
- C-16（D-5 排序）：`target` 為 `None` 與字串混合的同 repo 列排序不拋 `TypeError`，`None` 在前。
- C-17（D-6 缺席）：repo 有 `core`（本週有）、`plugins`（僅上週有）→ 無 `plugins` 列，`summary.dropped_targets == [{"repo": "acme/widgets", "target": "plugins"}]`，collect-code exit 0；repo 本週零候選 → `missing_artifact` 列、exit 3、`dropped_targets` 不含該 repo。
- C-18（W-1，鎖現況）：同一 `(repo,target,週)` 6 份候選、K=5，`created_at` 最舊者即使 `committed_at` 最新也被丟（`chosen` 不含它、`skipped == 1`）——測試名稱註明「已知限制，見 174 D-0」；未來改鍵時此測試應被有意改動。
- C-19（W-3）：repo 有 10 個 target（各 1 份候選）、`max_targets_per_repo=8` → `chosen` 只含名稱序前 8 個 target，`skipped_targets` 為其餘 2 個（已排序），`run_collect_code` 的 `run.json.targets_skipped == {repo: [t9, t10]}`、exit code 3、stderr 含 warning 行；target ≤ 8 → `targets_skipped` 無該 repo、exit 0；`max_targets_per_repo` 為 0、51、bool、非整數 → `bad_arguments`；`--offline` 不重新截斷；`manifest.schema_version`／`run.json.schema_version` 仍 1。
- C-12（PR-0，collect-code）：在 `targets_skipped` 為空的前提下，`collect-code` 的 exit 判定（`src/mcqweekly/collect_code.py:509-516`）在多 target、全部 ok 時仍為 0；任一列 `missing_artifact`／`invalid_artifact`／`src_failures` 仍 3。
- C-12b（PR-0，collect-code）：`targets_skipped` 任一 repo 非空 ⇒ exit 3（`EXIT_INCOMPLETE`），即使其餘全部 ok；與 C-19 的 exit 斷言一致。

測試策略：C-1…C-6、C-8…C-11 為 `build_arch_weekly`／`load_prev_report`／`code_target` 的純函式測試，使用 tmp_path 假 artifact 目錄（比照現有 `tests/test_arch_weekly.py`），無替身；C-7 為 golden；C-12、C-12b、C-13、C-15、C-18、C-19 在 `tests/test_weekly_collect_code.py` 加案例（已讀 `:700-760`、`:985-1030` 一帶，其餘未逐案讀）；C-14 屬 PR-2，以 collect-code 的 fixture（`FakeGh` 式替身，同該檔）產出的 manifest 餵 `build_arch_weekly`。驗收門檻由 PM 定。

## 5. PR 切分

0. **PR-0**：collect-code 每 `(repo, target, 週)` 上限（D-0）＋ C-12、C-12b、C-13、C-15、C-18、C-19（W-3 的 `--max-targets-per-repo`）、`docs/weekly-driver.md:170`（含 D-0「文件警告全文」與 `--max-targets-per-repo` 說明句）、`src/mcqweekly/cli.py:96` help、`120-collect-code.md` 註記。獨立、可單獨 merge，先於或與 PR-2 同批；不依賴 PR-1。
1. PR-1：`names.code_target` ＋ C-10（獨立、無行為改變）。
2. PR-2：`arch_weekly` v2（分組、prev 鍵、summary、md、`load_prev_report`）＋ C-1…C-9、C-11、C-14、C-16、C-17 ＋ golden；同 PR 更新 `docs/periodic.md:382-401` 與 `docs/weekly-driver.md:184-185` 的 `mcq-arch-weekly v1` 字樣與新增「多 target」一節、README 更新。因版本與形狀必須一起升，不可再拆。
3. 下游遷移（PR 之外）：見 §6。

## 6. 風險、待決、未驗

**下游影響與遷移（需經 PMO 與下游團隊對齊）**
- 下游（成本週報與其週表，由另一個團隊維護）讀 `arch-weekly.json` 與 `run.json`。我**未讀下游程式**，不知道它如何用 `repos[]`（是否以 `repo` 為唯一鍵、是否檢查 `schema_version == 1`）。依契約精神它只接受已知版本，v2 會被拒；即使放行，`repo` 不再唯一，以 repo 為鍵的 join 會覆蓋或重複。
- 本 repo 內 `render_md(report, task_table)` 並列週表只是把兩個 Markdown 拼接（`src/mcqreport/arch_weekly.py:726-742`），不以 repo join（已讀）。
- `run.json` 的欄位：只讀到 `src/mcqweekly/collect_code.py:661-672`（`schema_version` 1、`candidates_skipped`）；本設計不改其形狀，只改 `candidates_skipped` 的計數口徑（D-0）。
- 遷移建議：先與下游團隊對齊 v2 欄位（`target`、summary 的 `*_rows`），下游先支援讀 v1／v2 並以 `(repo, target)` 為鍵，再發 v2 實作。遷移週的 delta 行為見 D-6。

**待決**（選項＋建議）
1. 主方案：(a) per-target 列＋v2（建議）／(b) 主 target 設定＋v1／(c) 加權合併（拒絕）。（PM 決；改變輸出契約，需 PMO 與下游對齊。）
2. 單 target 位元組逐位不變是否為硬性要求：若是，需「target 鍵只在多 target repo 出現」，但列形狀依資料而變；建議不採，以 C-7 投影等價為準。（PM 決。）
3. summary 命名：`*_rows` 取代 `*_repos`（建議）／保留舊名但語意為列數（不建議，名稱說謊）。mean／min／max 以列計還是以 repo 平均再平均。（PM 決；下游對齊。）
4. 停產 target（只在前一週有）：建議 `summary.dropped_targets`（資訊性、不影響 exit；規則見 D-6，與 repo 層缺席的差別已寫明）；替代案：產 `missing_artifact` 列（完全對稱、但正常停產也會 exit 3）。屬 v2 形狀，升版時一次定。（PM 決。）
5. `null` target 組的處理（名稱不可解析）是否改為直接拒絕整份 manifest（`bad_manifest`）：現 `_validate_manifest_entry`（`:173-199`）對 `artifact_name` 只要求非空字串；收緊會讓舊 manifest 失效。建議不收緊。（PM 決。）
6. 若日後要「只看部分 target」：加選填 `--targets` 過濾（本單不做）。
7. W-1 的截斷鍵／選取鍵不一致：建議接受並以 C-18＋文件警告鎖定（D-0 選項 C）；替代為 (A) 前移 committed_at（多一次 API 呼叫）。（PM 決。）
8. W-3 的 `max_targets_per_repo` 預設 8 與 exit 3 語意（PM 已裁定採此機制；預設值可在審查時再調）。
9. **已決（PM）：K 截斷（`candidates_skipped`）不 exit、target 上限（`targets_skipped`）exit 3，不統一（R-3）。** 理由：K 截斷是既有行為，只丟同一個 `(repo, target)` 序列內較舊的候選，該序列仍進 arch-weekly（W-1 的限制另以文件警告與 C-18 鎖定）；target 上限丟的是整條序列，該 target 完全不進 arch-weekly，性質不同，與 `missing_artifact` 同屬收集不完整，故後者 exit 3、前者不 exit。

**風險**：列數隨 target 數成長，下游表格變長；目標名稱含 `.`、`-` 等字元時下游顯示需處理（推論）。

**未驗**：下游讀取端行為；舊 artifact 的 `index.json` 是否必有 `target`；`tests/test_arch_weekly.py` 未逐一讀（只讀到 summary 斷言與 fixture）、collect-code 測試只讀到上限相關段；D-0 之 `chosen` 列多一鍵對下游使用處的影響（實作 PR 確認）；`tests/test_public_names.py` 以實作 PR 為準（本 PR 只含設計文件）；`run.json` 讀取端對未知鍵 `targets_skipped` 的行為；各 repo 實際 target 數分布；collect-code 現有 stderr 診斷輸出的位置。
