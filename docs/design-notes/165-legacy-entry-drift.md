# 165 drift：入口 `quality.yml` 改依範本規則處置

狀態：設計草案 r2（依審查修訂；Q-1／Q-2／Q-3 已由 PM 裁定，見 §8）。基準：`origin/main` ded9fc0。引用皆為對該 commit 讀過的檔案，格式「路徑:行號」；補丁 `141w-workflows.patch`（#141 PR-W，尚未 merge）以「PR-W」稱之，其內容只引自該補丁與結構審查報告。

## 1. 問題

#141 PR-W 之後，`quality.yml` 與 `code-quality-report.yml` 同規（`qmetrics-ref` 必填無預設、`runs-on`／`allow-label` 選填、inputs 鍵集合 {python-version, src, tests, qmetrics-ref, fail-on, allow-label, runs-on}、job 層 `permissions: contents: read`）。但 drift 引擎仍把每個 `quality.yml` caller 標 `kind == legacy` 並報 `legacy_entry`（error，exit 4）：

- `src/mcqreport/drift_rules.py:26`：`ENTRY_KIND = {…, "quality": "legacy"}`；`:386-388`：`rule_legacy_entry` 對每個 `kind == "legacy"` 的 job 報，政策 `legacy: "allow"` 才降 info。
- `src/mcqreport/drift_policy.py:33`：預設 `"legacy": "forbid"`。
- 139 §2.1（`docs/design-notes/139-caller-drift.md:102`）「`quality` → `legacy`（舊入口）」；`:298`「`legacy` 沒有範本，只報 `legacy_entry`」。

#141 N-1 已定（`141-legacy-entry.md` §4.3）：不用政策 `legacy:"allow"`（會放寬全域），改依範本規則處置。本單設計該處置。

## 2. 現況事實（影響設計的）

1. **pin 類規則本來就對所有 kind 的 job 跑，與 kind 無關**：`rule_pin_invalid` 迭代 `ctx.jobs`（`drift_rules.py:410-419`），`_qmetrics_findings` 含 `qmetrics_missing`（error）、`qmetrics_not_sha`（warn）、`ref_mismatch`（error，`uses:` SHA ≠ `qmetrics-ref`）（`:422-430`）；`rule_pin_not_allowed`、`rule_pin_stale` 同（`:458-497`）。所以 legacy job 今天已經會被報 `pin_invalid(qmetrics_missing)`。
2. **只有 `code`／`task` 有範本**：`build_template` 只從範本 caller 取 `code`／`task` job，`reusable_inputs` 只有兩鍵（`drift.py:283-305`，原文 `"reusable_inputs": {"code": _input_names(docs["code"]), "task": _input_names(docs["task"])}` 在 `:303`）。`rule_runs_on_differs`（`drift_rules.py:607-620`）與 `rule_permissions_drift` 的 job 層（`:667-670`）以 `ctx.template["jobs"].get(job["kind"])` 取範本、取不到就跳過；`rule_unknown_with_key` 明寫 `if job["kind"] not in ("code", "task"): continue`（`:623-633`）。
3. **kind 在擷取時只由檔名決定**：`_job_of`：`kind = ENTRY_KIND[matched.group(1)] if matched else None`（`drift.py:382-386` 附近；`ENTRY_RE` 在 `:33`）；`_with_fields` 之後才填 `qmetrics_ref`（`:349-380`）。
4. **檔級 role**：`_file_role` 有任一 legacy job 即 `"legacy"`（`drift.py:430-431`）；`rule_no_caller` 把 caller／legacy／unparseable 都算有 caller（`drift_rules.py:360-365`）。
5. **toplevel 權限規則**對 role 為 caller／legacy 的檔、頂層 `permissions` 非空即報 warn（`drift_rules.py:654-666`）。README 的 `quality.yml` 範例頂層正是 `permissions: contents: read`、job 層沒有權限（`README.md:8-24`）。若不處理，**文件寫的合規範例會被 drift 報 warn**，預設 `--fail-on warn` 即 exit 4。
6. **輸出／快照版號共用一個常數**：`SCHEMA_VERSION = 1`（`drift.py:30`），快照驗證（`:248`）、報告輸出（`:731`）、`src/mcqweekly/collect_callers.py:344,420` 都用它；快照 `template.reusables` 嚴格要求鍵集合恰為 `{code, task}`（`drift.py:170-179`），`collect_callers` 的範本只取三檔、`TEMPLATE_NAMES`（`collect_callers.py:39`）、C-24「至多 4 次呼叫」（`:129`、`:147-155`）。
7. **政策**：`legacy` 為 `"forbid"|"allow"`（`drift_policy.py:22,127-130`）；`expected_jobs`／`pin_groups` 的 kind 只允許 `code`、`task`（`:87-90`）；既有測試要求 `expected_jobs: ["legacy"]` 被拒（`tests/test_drift.py:373`）。
8. 範本之外，`legacy_entry` 的 detail 為空（`drift_rules.py:261`）。

## 3. 決定與替代案

### D-1 kind 的命名：依形狀分流，新增 kind `quality`，`legacy` 只留給「尚未遷移的形狀」（建議）

`quality.yml` 的 job：**有 `with.qmetrics-ref`（非 `None`）→ `kind = "quality"`；沒有 → `kind = "legacy"`**（`with` 型別錯誤時 `qmetrics_ref` 為 `None` 但 `malformed` 含 `with`，此時歸 `quality`，因為已有 `unparseable` 在報，不再疊 `legacy_entry`）。判準理由：PR-W 前後唯一不相容的形狀就是 `qmetrics-ref` 變必填（舊版預設 `main`）；舊 inputs 是新 inputs 的子集（PR-W 只新增 `allow-label`、`runs-on`，結構審查 ⑤），所以「用舊 inputs」不構成可偵測的過時訊號，缺 `qmetrics-ref` 才是。

- 替代案 K-A：kind 維持 `legacy`，在規則裡以形狀決定是否報。缺點：合規入口仍叫 legacy，`with`／`runs-on`／權限規則要為 legacy 特判，kind 名與事實相反；政策與輸出長期帶著誤導名稱。
- 替代案 K-B：全部 `quality.yml` job 改名 `quality`，`legacy_entry` 改在規則內以形狀判斷。缺點：`jobs[].kind`、`files[].role` 的 `legacy` 值消失，`tests/test_drift.py:157`（C-6 kind 對應）、`:312-327`（C-13）、`tests/test_drift_review139p2a.py:176`（role）都要改預期，違反「既有測試不弱化」且 diff 大。
- 選 K-C（本節建議）的理由：既有的 legacy **行為**測試不需弱化：內嵌案例（`tests/test_drift.py:152`、`tests/test_drift_rules2b.py:293-322`）本來就沒有 `qmetrics-ref`，仍是 `legacy`。**但不是一字不改**：drift 測試的預設 fixture `tests/fixtures/callers/drift/repos/acme__legacy/quality.yml` 帶 `with.qmetrics-ref`，依 D-1 會變 `quality`，使 `test_c13_legacy_entry_is_error_and_its_pin_is_listed`（`tests/test_drift.py:312`）、`test_c13_legacy_allow_downgrades_to_info`（`:320`）、`test_legacy_file_has_role_legacy`（`tests/test_drift_review139p2a.py:173`）失敗（對 D-1 判準的推論）。處置見 C-2 的「需改動清單」，與 141 §4.3 N-1 的預期（動 `ENTRY_KIND`／`KINDS`／139 的 C-13／C-27 與 fixture）一致。

### D-2 `legacy_entry` 與政策、exit code、finding 代碼

- `legacy_entry` 代碼、嚴重度（error）、空 detail、政策 `legacy` 鍵與值域、`legacy:"allow"`→info 全部**不變**；語意改寫為「`quality.yml` caller 仍是缺 `qmetrics-ref` 的舊形狀（未遷移）」。`pin_invalid(qmetrics_missing)` 同時照舊報（事實 2.1；不去重，行為與今日一致，且兩者回答不同問題：入口過時 vs 缺必填 input）。
- **不新增 finding 代碼**，所以 `by_code` 名單（139 §4.4「`by_code` 含 §3 的全部代碼並補 0」）不變；exit code 規則（139 §4.5）不變：合規 `quality` caller 沒有 error，不再拉 exit 4；未遷移者仍 exit 4。
- 政策檔格式不變、不新增鍵；既有政策檔（含 `legacy` 鍵者）逐字相容。`expected_jobs`／`pin_groups` 不接受 `quality`（`quality.yml` 是選配入口，不是「應有 job」；見 §8 待決 Q-3）。

### D-3 輸出契約與 `schema_version`

**PM 裁定（Q-1）：drift 輸出 `schema_version` 1→2。** 理由：既有值 `legacy` 的語意改變（R-2：從「舊入口」變成「缺 `qmetrics-ref` 的舊形狀」），合規 caller 的 `jobs[].kind` 由 `legacy` 變 `quality`；與 `docs/weekly-compare.md:74`「清單是契約，增、刪、改序都必須升輸出 `schema_version`」一致，也符合本設計自己的規則「改語意＝升版」。規則寫進 139 §3.2／§4.4：**新增列舉值、或既有值語意改變，輸出皆升版**。

- **拆常數**：`drift.py:30` 的單一 `SCHEMA_VERSION = 1` 拆成
  - `SNAPSHOT_SCHEMA_VERSION = 1`：`collect_callers` 的快照與 run 記錄（`src/mcqweekly/collect_callers.py:344,420`）、快照驗證（`drift.py:248-249`）只用它；快照輸入版號照舊只接受 1（已存的 v1 快照不被 `bad_snapshot` 拒）。
  - `OUTPUT_SCHEMA_VERSION = 2`：只用於 `build_drift` 輸出（`drift.py:731`）。
  - `drift_policy.py:17` 的 `SCHEMA_VERSION`（政策檔版號）不動，仍為 1。
  - `collect_callers.py:20` 的 import 改名；`SCHEMA_VERSION` 這個名稱不再保留（避免誤用），若實作要留相容別名須在 PR 內說明。
- **消費點與測試**（對 `ded9fc0` grep）：程式消費點只有上列三處（`drift.py:248-249`、`:731`、`collect_callers.py:344,420`）；repo 內無讀回 drift 輸出的程式。測試中硬寫輸出版號 1 的斷言，實作時以 `grep -n "schema_version" tests/test_drift*.py tests/test_weekly_collect_callers.py` 逐一判斷：斷言「輸出」者改 2，斷言「快照／政策／run 記錄」者維持 1（上列檔內出現的 `"schema_version": 1` 絕大多數是輸入政策與快照，不動）。新增 C-9 斷言輸出為 2、快照仍 1。
- **下游須知**（release note 與 docs 要寫）：讀取 `mcq-caller-drift` 輸出的下游須接受 `schema_version` ∈ {1, 2}（舊產物仍為 1），並知道 `jobs[].kind` 值域為 {code, task, legacy, quality}；`quality` 為新增，且既有的 `legacy` 之意義改為「缺 `qmetrics-ref` 的舊形狀」。repo 外消費者未驗。
- 替代案 V-1（不升版）：被 PM 否決，因語意改變與 compare 的契約原則衝突。

### D-4 範本規則的來源：引擎內常數 `QUALITY_TEMPLATE`＋鎖定測試（建議）

`quality` 的範本事實是三項：合法 `with` 鍵集合、job 層所需權限 `{"contents":"read"}`、預設 runner `ubuntu-latest`。放在 `drift_rules`（或 `drift`）的一個常數，由 `build_template` 併入 `template["reusable_inputs"]["quality"]` 與 `template["jobs"]["quality"] = {"runs_on": None, "permissions": {"contents": "read"}}`，讓既有的 `rule_runs_on_differs`／`rule_permissions_drift` 的查表路徑直接適用（事實 2）。（**PM 裁定 Q-2：採此案。**）一個**新測試**讀 repo 內真實的 `.github/workflows/quality.yml`（以 `wfparse`，同 `test_drift_rules2b.py:108` 的 C-25 做法），斷言 `on.workflow_call.inputs` 鍵集合等於該常數，使它不會悄悄過時。

- 替代案 T-B：範本 reusable 進快照（`template.reusables.quality`，`collect_callers` 多取一檔）。較忠實於「範本取自最新 ref」（139 §3.3，`:354`），但：快照 `reusables` 鍵集合現為嚴格 `{code, task}`（`drift.py:170-179`），要改成可選才相容舊快照；C-24 呼叫數 4→5；`bad_template` 路徑與快照 sha256 驗證都要擴；而這些成本只為了一個目前只有一個消費者的檔案。**不選**，列為後續（Q-2）：當 `quality.yml` 的 inputs 開始與 repo 內常數分叉、或第二個 reusable 需要同樣處理時再做。
- 代價（誠實列出）：常數描述的是「本 repo 目前的 `quality.yml`」，而引擎的 `mcq_repo` 是參數；對別的 MCQ fork 以不同 inputs 發佈時會誤報。以鎖定測試與文件說明接受之。

### D-5 `quality` kind 沿用／新增的檢查

| 檢查 | 對 `quality` | 做法 |
|---|---|---|
| `uses:` 完整 SHA（`pin_invalid/uses_not_sha`） | 沿用 | 現有規則 kind 無關（事實 1），不改 |
| `qmetrics-ref` 為 SHA、與 `uses:` 同版（`qmetrics_not_sha`、`ref_mismatch`） | 沿用 | 同上 |
| `pin_stale`、`pin_not_allowed` | 沿用 | 同上；舊 SHA（PR-W 之前）但有傳 `qmetrics-ref` 的 caller 由 `pin_stale` 抓落後，不另猜 |
| `pin_split` | 不適用 | `pin_groups` 只含 code／task，不變 |
| 缺 `qmetrics-ref` | 不屬 `quality`：成為 `legacy`（D-1），報 `legacy_entry`＋`pin_invalid(qmetrics_missing)` | — |
| `with` 鍵集合（`unknown_with_key`） | **新增** | `rule_unknown_with_key` 的 kind 篩選改為「`ctx.template["reusable_inputs"]` 有該 kind」；`legacy` 仍無（不檢查，C-27 不變） |
| `runs_on_differs` | **新增（免改規則）** | 範本 job 以 D-4 提供；`runs-on` 可為字串或 JSON 陣列字串，沿用 `drift._with_fields` 既有處理（`drift.py:349-380`） |
| job 層權限 `excess`／`missing` | **新增，語意與 code／task 不同**（見下） | 見 D-6 |
| 檔級 `toplevel` 權限 | **新增例外**（見下） | 見 D-6 |
| `gate_*`、`issue_trigger_missing`、`if_differs`、`cron_*` | 不適用 | `quality` 沒有作者閘門與排程範本；`cron_if_mismatch` 對任何有 `if` 的 job 照舊 |
| `job_shape`／`no_caller` | 不變 | `quality` 不是 expected job；有 `quality` job 的檔 role 為 `caller`，故 `no_caller` 不報 |

### D-6 `quality` 的權限規則（有效權限）

事實 5 說明：code／task 規則（頂層必為 `{}`、job 層必須明列）與 README 的 quality 範例（頂層 `contents: read`、job 層無）相衝；兩者功能上都合法（呼叫端授權不得小於 reusable 所需；`quality.yml` 需要 `contents: read`）。規則改為：

- **有效權限**＝job 層 `permissions`（有明寫時）否則檔級頂層 `permissions`。**擷取層**（`drift.py` 的 `_permissions_of`／`_job_of`，現只看 job 層：`:372-380`）把檔級頂層（映射或純量）一併帶進 job 的 `effective_permissions` 欄位（job 層明寫者用 job 層；否則用頂層；兩層皆無則為「未宣告」）。純量 `read-all`／`write-all` 依既有 `BROAD_PERMISSIONS` 判準（`drift_rules.py`）視為過寬，報 `excess`；`read-all` 因涵蓋 `contents: read` 但屬過寬，同樣 `excess`，不另報 `missing`。
- `excess`（error）：有效權限含 `contents` 以外的鍵，或任何值為 `write`／`read-all`／`write-all`（判準同 `_job_permission_findings` 的 excess 一半，`drift_rules.py:641-651`）。
- `missing`（error）：**有任何明寫的權限宣告**（job 層或頂層，映射），且有效權限的 `contents` **不是 `read`**（含 `contents: none`、`contents` 缺席、`permissions: {}`），而且不是被 `write` 覆蓋（`write` 已報 `excess`，不再報 `missing`）。完全沒有宣告者不報（有效權限取決於 repo 預設，drift 看不到，**未驗**其誤判風險）。
- **實作形式**：現有 `_job_permission_findings` 的 `missing` 只判「鍵是否存在」（`drift_rules.py:645`：`key not in granted`），`contents: none` 會被放行，**不能只「沿用」**。`quality` 的 `missing` 要改寫該行或另寫一支以有效權限判值（`granted.get("contents") != "read"` 且 `granted.get("contents") != "write"`）的函式；`code`／`task` 路徑逐字不變。
- `toplevel`（warn）：對檔內 MCQ job **全為 `quality`** 者，頂層恰為 `{"contents": "read"}` 不報；其他值照舊報；含 code／task job 的檔不變（既有測試 `test_drift_rules2b.py:288-298` 不動）。
- 為區分 job 層 `permissions: {}`（明確無權限）與未寫，擷取層在 job 上加一個布林欄位 `permissions_set`（`_permissions_of`，`drift.py:372-380`）；只供規則讀，不進輸出。`permissions: null`（`drift.py:374` 視為未寫）沿用「未宣告」。
- **實作改寫**：實作未加 `permissions_set` 欄位。改以 `effective_permissions` 的值區分：`None`＝未宣告（job 與頂層皆未寫），`{}`＝明寫空映射。結果與本條等價，少一個只有規則讀取的欄位。

替代案 E-A：`quality` 完全套用 code／task 規則 → README 範例報 warn＋error，**否決**。替代案 E-C：`quality` 不做權限檢查 → 失去對 `write` 授權的偵測，**否決**。

## 4. 依賴與模組界線（改動點）

依賴方向不變：`drift` → `drift_rules` → `drift_gate`；`drift_policy` 不依賴它們；`collect_callers` 只呼叫 `drift` 的公開函式。無環、不新增 import（`tests/test_mcqreport_imports.py` 邊界不動）。

| 檔 | 改動 |
|---|---|
| `src/mcqreport/drift_rules.py:25-26` | `KINDS` 加 `"quality"`；`ENTRY_KIND["quality"]` 保持映射到一個「待分流」值（實作可保留 `"legacy"` 為預設、由 `_job_of` 升為 `quality`，或改存中性鍵；以契約為準） |
| `drift_rules.py:623-633` | `rule_unknown_with_key` 改查 `ctx.template["reusable_inputs"].get(kind)`，為 `None` 時跳過 |
| `drift_rules.py:654-671` | 權限：toplevel 例外；`quality` 的有效權限分支（D-6）；`code`／`task` 路徑逐字不變 |
| `drift_rules.py:211-215` | `check_kinds` 隨 `KINDS`（`len(KINDS)` 上限自動為 4） |
| `drift.py:283-305` | `build_template` 併入 `QUALITY_TEMPLATE`（D-4）；不改 snapshot 與 `template` 參數 |
| `drift.py:382-400` | `_job_of`：`quality` 檔名依 `qmetrics_ref` 決定 `quality`／`legacy`（D-1）；kind 須在 `_with_fields` 之後決定；`permissions_set`、`effective_permissions`（D-6，帶入檔級頂層） |
| `drift.py:30,248-249,731`；`src/mcqweekly/collect_callers.py:20,344,420` | `SCHEMA_VERSION` 拆為 `SNAPSHOT_SCHEMA_VERSION`（=1，快照與 run 記錄）與 `OUTPUT_SCHEMA_VERSION`（=2，drift 輸出）（D-3） |
| `drift_rules.py:138-139` | `check_kind` 隨 `KINDS`（只經 `check_kinds` 使用，`:214`），不另改 |
| `tests/fixtures/callers/drift/repos/acme__legacy/quality.yml` 等 | 見 C-2 需改動清單 |
| `drift.py:430-431` | `_file_role` 不變（仍以 `legacy` job 決定） |
| `drift_policy.py`、`collect_callers.py` | **不動** |
| `docs/design-notes/139-caller-drift.md` | `:102`、`:283`、`:298`、`:326`（kind 列舉）、`:354`、C-13／C-27 文字，補述 D-1…D-6 與升版規則（D-3）；`docs/weekly-driver.md` 若列代碼語意則同步（**未驗是否列出**，實作時 `grep`） |

SOLID：單一職責（擷取決定形狀與 kind、規則只比對、範本事實集中於一個常數）；開放封閉（規則表只改一列的篩選條件，C-29 的「加規則＝加一列」不破）；介面隔離（不碰政策與快照格式）。違反者：`QUALITY_TEMPLATE` 與 `quality.yml` 有重複事實（D-4 已列代價與鎖定測試）。

## 5. 契約（可驗）

- **C-1**：`quality.yml` job 含 `with.qmetrics-ref` → `jobs[].kind == "quality"`；不含 `with`、或 `with` 沒有該鍵 → `"legacy"`；`with` 為非映射（malformed）→ `"quality"`。
- **C-2**：kind `legacy` 的所有行為與今日相同：`legacy_entry`（error，`legacy:"allow"`→info）、不檢查 `with` 鍵（C-27）、不檢查 job 層權限、檔級 role `legacy`；**既有 legacy 行為測試不弱化**（斷言內容不放寬、不刪）。**需改動的既有測試與 fixture（誠實清單）**：
  1. `tests/fixtures/callers/drift/repos/acme__legacy/quality.yml`：拿掉 `with.qmetrics-ref`（連同 `with:`），使它仍是真正的 legacy；`test_c13_legacy_entry_is_error_and_its_pin_is_listed`、`test_c13_legacy_allow_downgrades_to_info`（`tests/test_drift.py:312,320`）、`test_legacy_file_has_role_legacy`（`tests/test_drift_review139p2a.py:173`）的斷言不改。
  2. 新增 `quality` 形狀的合規 fixture（如 `acme__quality-ok`：`quality.yml` 帶同版 `qmetrics-ref`、頂層 `permissions: contents: read`），供 C-1／C-3 使用。
  3. 新增該 fixture 入快照後，若 `REPOS` 預設載入使既有的 repo 清單、`summary` 計數、`by_code` 斷言改變，這些斷言依實際差異更新（實作時逐一列入 PR 描述）。
  4. 輸出版號斷言改 2（D-3）。
  **已實跑的依據**（對 `ded9fc0`，`PYTHONPATH=src`，flock）：把 `acme__legacy/quality.yml` 拿掉 `with` 後，`tests/test_drift*.py`＋`tests/test_weekly_collect_callers.py`＋`tests/test_readme_entry_refs.py` 共 500 passed（含上述三個測試），表示該 fixture 改法不影響其他測試；未改 fixture 的基準為 498 passed。三個測試在 D-1 實作後會失敗則為對判準的推論，未實跑（引擎尚未改）。
- **C-3**：合規 `quality` caller（完整 SHA 的 `uses:` 與同值 `qmetrics-ref`、鍵集合 ⊂ 七鍵、頂層 `permissions: {contents: read}` 或 job 層同值）→ 無 error／warn（pin 落後在 `max_behind` 內）；**無 `legacy_entry`**；exit 0。
- **C-4**：`quality` job 有七鍵以外的 `with` 鍵 → `unknown_with_key`（error，每鍵一筆）；七鍵（含 `allow-label`、`runs-on`）皆不報。
- **C-5**：`quality` job `runs-on` ≠ `ubuntu-latest` 且不在政策 `runs_on` → `runs_on_differs`（warn）；在白名單、或 JSON 陣列字串形式與白名單相符 → 無。
- **C-6**：`quality` 權限：job 層含 `write` 或 `contents` 以外的鍵 → `permissions_drift(excess)`；有宣告但有效權限的 `contents` 不是 `read`（含 job 層 `permissions: {}`、`contents: none`、缺 `contents`，即使頂層有 `contents: read` 也以 job 層為準）→ `missing`；頂層純量 `write-all`／`read-all` 且 job 層未寫 → `excess`；頂層 `contents: read` 且 job 層未寫 → 無；兩層皆未宣告 → 無；頂層恰 `{contents: read}` 且檔內 MCQ job 全為 `quality` → 無 `toplevel`；頂層為其他值，或檔內含 code／task job → 照舊 `toplevel`（warn）。
- **C-7**：`quality` job 缺 `qmetrics-ref`→ 同時 `legacy_entry`（error）與 `pin_invalid/qmetrics_missing`（error）；`uses:` SHA ≠ `qmetrics-ref` → `ref_mismatch`（error）；`uses:` 非完整 SHA → `pin_invalid/uses_not_sha`；落後超過 `max_behind` → `pin_stale`（warn）。（皆為既有規則對新 kind 生效的回歸斷言。）
- **C-8**：政策與快照格式不變：既有政策（含 `legacy` 鍵）與既有快照目錄逐字可用；`expected_jobs: ["quality"]`、`pin_groups` 含 `quality` 仍被拒（`bad_policy`）。
- **C-9**：輸出 `schema_version` 為 2（`OUTPUT_SCHEMA_VERSION`）；快照與 run 記錄仍為 1（`SNAPSHOT_SCHEMA_VERSION`），版號 1 的既有快照仍被接受、輸出版號 2 的快照不被接受；`summary.by_code` 的鍵集合與既有相同（無新代碼）；`jobs[].kind` 值域為 {code, task, legacy, quality}。
- **C-10（鎖定）**：repo 內 `.github/workflows/quality.yml` 的 `on.workflow_call.inputs` 鍵集合等於 `QUALITY_TEMPLATE` 的鍵集合；其 job 層 `permissions` 等於 `QUALITY_TEMPLATE` 的權限。（此測試要求 PR-W 已 merge：`main` 的 `quality.yml` 目前只有五個 inputs，沒有 `allow-label`、`runs-on`，在 PR-W merge 之前 C-10 必紅，見 §6。）
- **C-11**：`uses: ./.github/workflows/quality.yml`（本地路徑，如本 repo 的 `ci.yml:52`）不是 MCQ job（`drift.py:402-420` 的前綴比對 `f"{mcq_repo}{ENTRY_PREFIX}"`），drift 不報。
- **C-12**：`tests/test_public_names.py` 通過；本文件與改動的文件、fixture 不含私有名稱。

測試層級與替身：C-1…C-9、C-11 為單元層，用 `tests/drift_helpers.py` 的合成快照（`tmp_path`，同 `test_drift_rules2b.py` 的 `run(...)` 寫法），不連網；C-10 讀 repo 檔（同 C-25）；新 fixture 放 `tests/fixtures/callers/drift/repos/` 下，名稱用 `acme/…`。驗收門檻由 PM 定。

## 6. 過渡與 PR 切分

1. **PR-W（#141，已設計、PMO 推 workflow 部分）先 merge**；C-10 依賴其 `quality.yml`。**#165 實作 PR 必須在 PR-W merge 之後才開**（C-10 在 PR-W 之前會紅；不用 skip 掩蓋）。若 PR-W 與實作須在同一發佈批次內依序處理，也以此順序為準。
2. **PR-1（本單，team 推，一般 PR）**：`drift.py`、`drift_rules.py`、`collect_callers.py` 的改動（§4，含版號常數拆分）、新測試（C-1…C-11）、C-2 清單中的 fixture 與斷言更新、新 fixture、139 與相關文件、release note 更新（下游須接受 `schema_version` {1, 2}，列出 kind 名單）。單一 PR（改動集中、彼此耦合，拆開會有中間狀態不一致：kind 分流先上而規則未上會讓合規 caller 暫時缺檢查）。
3. 兩者**同一個 release**：N-1 的「同批」解讀為同一發佈批次（141 §4.3），不要求同一 PR。

**同一 caller 在各階段的行為**（描述性；只以 #141 記載的已知形狀「完整 SHA 釘在舊版 `quality.yml`、落後約 70 個 commit、沒傳 `qmetrics-ref`」為準）：

| 階段 | 結果 |
|---|---|
| 今日（引擎舊、workflow 舊） | `legacy_entry`（error）＋`pin_invalid/qmetrics_missing`（error）＋落後的 `pin_stale`；exit 4 |
| PR-W merge、PR-1 未 merge | drift 結果同上（R-2，141 §9）；但 `quality.yml` 的 `qmetrics-ref` 變必填，未傳的 caller 其 workflow 實跑會失敗（與 drift 判準無關，影響發佈時序） |
| PR-1 merge、caller 未遷移 | **findings 與今日逐項相同**（kind 仍為 `legacy`）；exit 4，且現在的語意明確：「尚未遷移」 |
| caller 遷移（同一 PR 升 `uses:` 並加同版 `qmetrics-ref`） | kind `quality`；若權限為頂層 `contents: read`，無 error／warn；exit 0 |
| caller 只升 `uses:`、漏傳 `qmetrics-ref` | 仍 `legacy`＋`qmetrics_missing`（workflow 實跑也會因必填 input 失敗；drift 先抓到） |
| caller 只加 `qmetrics-ref`、沒升 `uses:` | `ref_mismatch`（error） |

## 7. 實跑驗收（描述性）

- **回歸**：對同一份快照，PR-1 前後的報告，凡 kind 為 `legacy` 的 repo，findings 逐項相同（含數量與嚴重度）。
- **已知外部 caller**：遷移前 findings 與今日相同；遷移後（`uses:` 與 `qmetrics-ref` 同為含 PR-W 的完整 SHA、權限為 README 形狀）預期無 error／warn。**這一格需真機實跑才算驗到，設計階段未驗。**
- 本 repo 自身的 `ci.yml` 以本地路徑呼叫，drift 不掃（C-11，由結構審查 ⑤ 與 `drift.py` 前綴比對推論，未實跑）。

## 8. 風險、未決與未驗

- **Q-1（PM 已決）**：輸出 `schema_version` 升 2，先拆快照／輸出常數（D-3）。
- **Q-2（PM 已決）**：範本以引擎常數＋鎖定測試（讀真實 `quality.yml` 比對，D-4／C-10）；T-B 列為後續。
- **Q-3（PM 已決）**：政策不能指名 `quality`，本單不做（C-8；既有「`expected_jobs: ["legacy"]` 被拒」測試不動）。
- **未驗**：D-6「兩層皆未宣告權限不報」的誤判風險（取決於 repo 預設 token 權限，drift 看不到）；repo 外消費者；`weekly-driver.md` 是否列出 kind／代碼語意；已知 caller 遷移後的實際權限寫法。
- **R-1**：常數與 `quality.yml` 分叉 → 由 C-10 擋（只在本 repo 的 CI，對別的 fork 不保證）。
- **R-2**：`legacy` 這個名字之後的意思是「缺 `qmetrics-ref` 的舊形狀」，文件須寫清楚；`legacy_entry` 的 detail 仍為空，不說明原因（加 `reason` 會動 §3.2 的 detail 契約，不在本單）。
