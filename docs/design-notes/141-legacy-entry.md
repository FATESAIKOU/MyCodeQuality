# 141 舊入口 `quality.yml` 的處置與 README 範例

狀態：設計草案（待非作者審查與 PM 決定）。基準：`origin/main` ef1e957。引用皆為本次讀過的檔案，格式「路徑:行號」。

## 1. 問題與一個關鍵發現

issue #141 的假設是「兩個入口做同一件事、只是規則不同」。讀檔後**不成立**：

| | `quality.yml`（舊） | `code-quality-report.yml` |
|---|---|---|
| 功能 | `qmetrics diff`（PR／push 差異）＋ push 時 `qmetrics repo` ＋ 可選 Gate（`quality.yml:57–79,81–96,107–111`） | 只有 `qmetrics repo`＋`mcq-report index`＋artifact（`code-quality-report.yml:91–107,109–120`） |
| 事件 | push、pull_request（`quality.yml` Measure step 內 `case` 對其他事件 exit 2，約 `:57–66`） | 不看事件，量 `rev` 或 `github.sha`（`code-quality-report.yml:63`） |
| `qmetrics-ref` | 預設 `main`（`quality.yml:21–26`）＝浮動 | 必填、無預設（`code-quality-report.yml:9–14`） |
| `runs-on` | 寫死 `ubuntu-latest`（`quality.yml:40`） | input，預設 `ubuntu-latest`（`code-quality-report.yml:39–43`），job 用運算式（`:54`） |
| action pin | `actions/checkout@v4`、`setup-python@v5`、`upload-artifact@v4`（`quality.yml:43,48,98`） | 全部完整 SHA＋版本註解（`code-quality-report.yml:61,67,123`） |
| 權限 | 頂層 `contents: read`（`quality.yml:35–36`） | 頂層與 job 皆 `contents: read`（`:49–57`） |
| `run` 安全旗標 | 無 `set -euo pipefail` 於 Install 與 Gate step（Install `:52–56`、Gate `:107–111`）；Measure 有 | 每個 `run` 都有 |

**`quality.yml` 是唯一的 PR 差異量測與 Q1 gate 入口**：`code-quality-report.yml` 沒有 `diff`、沒有 `gate`、沒有 label 處理。本 repo 自己的 CI 也用它：`.github/workflows/ci.yml:52`（`uses: ./.github/workflows/quality.yml`，`fail-on: q1`，`qmetrics-ref` 取 PR head SHA，fork PR 回退 `main`，`ci.yml:59`）。

因此「退役 quality.yml」等於**拿掉 PR gate**，除非先有替代入口。這是方案比較的核心。

## 2. 現況引用

- `docs/design-notes/139-caller-drift.md:102`：`uses` 符合 `…/(code-quality-report|task-quality-report|quality)\.ya?ml@(.+)` 者才看；`quality` → `legacy`（舊入口）。
- `139-caller-drift.md:283`：`legacy_entry`｜error｜「有 `kind == legacy` 的 job（舊入口 `quality.yml`）；若政策 `legacy: "allow"` 降為 info」。`src/mcqreport/drift_rules.py:386–388`：`severity = INFO if ctx.policy["legacy"] == "allow" else ERROR`；`drift_rules.py:26`：`ENTRY_KIND = {…, "quality": "legacy"}`；`drift_policy.py:33` 預設 `"legacy": "forbid"`。
- `139-caller-drift.md:298`：legacy「沒有範本，只報 `legacy_entry`」；`:756`（C-27）legacy job 不檢查 `with` 鍵。
- `139-caller-drift.md:37`（D8）：exit 4＝漂移達 `--fail-on` 門檻（預設 `warn`，`:379`）。→ 預設政策下，只要有 caller 用 quality.yml，drift 引擎 exit 4。
- `README.md:18`：`quality.yml@main`（範例）；`:23`：`qmetrics-ref: <full commit SHA>`；`:107`：`quality.yml@<ref>`；`:114`：本 repo 自測說明。
- `docs/periodic.md:345`：「`uses:` 不寫 `@main` 或 `@v4` 這種會移動的 ref」；`:342`：升版時 `uses:` 的 SHA 與 `qmetrics-ref` 同版。
- `tests/test_workflows.py:16–18`：只認 `CODE`、`TASK`、`CI`；`:56`：`wf` fixture 只含 CODE、TASK；`:160`、`:309`：actionlint 步驟字串逐字比對兩個檔；`:314`、`:324`：runs-on 契約只對 CODE、TASK。**`quality.yml` 不在任何測試裡**（`grep` 只在 `tests/test_drift*.py` 的 fixture 字串出現，那是合成 caller，與 workflow 本體無關）。
- 最新 tag `v0.10.0`；`pyproject.toml:3` 版本 `0.10.0`。#140 PR-A（`--allow-label`）已 merge 但**不在** v0.10.0（`git tag --sort=-v:refname` 最新為 v0.10.0；PR-A 為其後 commit 338b64c）。
- `quality.yml` **尚無** `allow-label` input（`quality.yml` 全文 111 行無此字）；`140-parametrize-conventions.md` §8 已把該修改列為 PMO 推的 workflow 變更。

## 3. 方案

### 方案 A：退役 quality.yml

A0（單純刪除）：舊 caller 壞；本 repo 的 `ci.yml:52` 也壞；**PR gate 消失**。否決。
A1（先建替代入口，再退役）：替代入口＝一個新的差異量測 reusable（等於把 quality.yml 改名並套 code-quality-report 的規則），quality.yml 留一個版本當 deprecation 後刪除。
- 通知：舊 caller 無法被動通知（reusable 沒有 deprecation 機制）；唯一可用的是 `mcq-weekly collect-callers`／`mcq-report drift` 的 `legacy_entry`（error，exit 4），加 release note。
- 與 #139：drift 引擎已把它當 error 報，A1 期間每個週期都 exit 4，直到 caller 遷移；deprecation 期可用政策 `legacy: "allow"`（info，不計 exit）豁免，期滿改回 `forbid`。
- 成本：多一個新入口檔、新測試、新文件、drift 引擎新 kind（`139` 的 `ENTRY_KIND` 與 `KINDS` 要加）；為了一個 caller。

### 方案 B：保留，與 code-quality-report 同規（建議）

在 `quality.yml` 補：
1. `qmetrics-ref`：`required: true`、拿掉 `default`（同 `code-quality-report.yml:9–14`）。
2. `runs-on` input（`type: string`、預設 `ubuntu-latest`、同 `code-quality-report.yml:39–43`），job 用同一個運算式（`code-quality-report.yml:54`；測試的 `RUNS_ON_EXPR`，`test_workflows.py:314`）。
3. 三個 action 改完整 SHA＋版本註解（值與 `test_workflows.py:182–186` 的 `PINNED` 表相同）。
4. 每個 `run` 開頭 `set -euo pipefail`（Install、Gate 兩個 step 補上）。
5. `allow-label` input（140 PR-A 已排定，同一次 workflow 變更一併做）。
6. `fail-on` description 不再說「the default main moves」之類的字句（`quality.yml:21–26` 該段落改寫）。

與 code-quality-report 的**刻意差異**（保留）：事件限 push／pull_request；`fetch-depth: 0`（diff 需完整歷史，`quality.yml:45` 該行註解）；沒有 `target`／`rev`／`retention-days`／outputs（沒有 index artifact；artifact 名固定 `qmetrics`）。檔名與 `name: quality` 不改（改名會破壞所有 pin 在舊路徑的 caller 與 139 的 `ENTRY_KIND`）。

### 方案 C：quality.yml 變薄轉接

quality.yml 內 `uses:` 新入口。問題：
- 不存在可轉接的新入口（§1：code-quality-report 無 diff／gate）；要做仍須新建 A1 的新檔，再加一層，檔數比 A1 還多。
- reusable 內 `uses:` 另一個 reusable：本 repo 內的 `./.github/workflows/x.yml` 相對於誰解析、被外部 repo 以 `@<SHA>` 呼叫時是否取同一 commit，**我沒有驗過**（未驗，見 §9）；改用 `FATESAIKOU/MyCodeQuality/.github/workflows/x.yml@<ref>` 則 ref 必須是已存在的 commit，無法指向「自己這個 commit」，只能浮動 ref（正是要消除的問題）或兩段式發佈。
- 巢狀 reusable 多一層權限／輸入傳遞，`permissions` 要在兩層都對。
否決。

### 比較

| | A1 | B | C |
|---|---|---|---|
| 入口數 | 一個（新） | 兩個（各司其職） | 三個檔 |
| gate 是否中斷 | 遷移期需雙跑 | 否 | 否 |
| 外部 caller 動作 | 必遷移（改 `uses:` 路徑與 `with`） | 只在升版時加 `qmetrics-ref`（本來就該 pin） | 必遷移 |
| drift 引擎改動 | 要（新 kind） | 見 N-1（建議後續單） | 要 |
| 風險 | 中 | 低 | 高（未驗） |

**建議 B**：兩個入口**職責不同**（差異 gate vs 全 repo 週報），「只剩一個入口」不可行也不必要；驗收的「兩者同規」用 B 達成，並用測試鎖住。

## 4. B 的細節設計

### 4.1 label 放行（問題：gate 與 `--allow-label` 在新舊入口怎麼放行）

- 只有 `quality.yml` 有 gate；`code-quality-report.yml` 沒有 PR 事件也沒有 gate，不需要 label 輸入（刻意不加）。
- `quality.yml` 新增 `allow-label`：`type: string`、`default: quality:arch-ok`。Gate step：`env: ALLOW_LABEL: ${{ inputs.allow-label }}`，指令 `qmetrics gate --file qmetrics.json --event pull_request --labels-json "$LABELS" --allow-label="$ALLOW_LABEL"`（`=` 連寫，因 label 可能以 `-` 開頭；`140` C-6a）。與 `140` §8 的 PMO 修改清單一致，不重複定義。
- workflow input 是單一字串；CLI 雖可重複（`README.md:104`），input 一個 label 夠用；多 label 需求另提（不在本單）。
- 空白 input 會被 CLI 以 exit 2 拒絕（`README.md:109`「a blank label is a tool error」）；workflow 不另行驗證。
- 與 `qmetrics-ref` 的相依：新 workflow 呼叫新 CLI 旗標，caller 的 `qmetrics-ref` 必須指向含 PR-A 的 ref，否則舊 CLI exit 2（`140` R-2）。因 B 讓 `qmetrics-ref` 必填，caller 必須自選版本；release note 寫明「`allow-label` 需 `qmetrics-ref` ≥ v0.11.0」。

### 4.2 本 repo 自測（`ci.yml:52`）

- 已傳 `qmetrics-ref`，不受「必填」影響。傳入的運算式 fork 回退 `'main'`（`ci.yml` 該行）：這是 caller 自己的選擇，與 reusable 的契約無關；本設計不改（fork PR 的 SHA 可能抓不到，註解已說明）。
- 未傳 `runs-on` → 預設 `ubuntu-latest`，行為不變。
- 本 repo 的 `uses: ./.github/workflows/quality.yml` 讓 PR 的 workflow 與 CLI 同一個 commit，**升版錯配不會發生在本 repo**；因此這一支 PR 的 CI 就是 B 的第一個真機驗證（只能在 PMO 推上去後才跑得出來）。

### 4.3 與 #139 的關係

- B 之後 `quality.yml` 仍是 `kind == legacy`，`legacy_entry` 仍 error，drift 預設 exit 4。這與 B 的前提矛盾（它不再是「舊」入口）。**需另單處理**（N-1）：把 `139` 的 kind 由 `legacy` 改為描述功能的名字（例如 `diff`），給它範本規則（`with` 鍵集合、pin 規則），`legacy_entry` 退場或僅在 `legacy: "forbid"` 時對舊 `main` 預設行為報；這會動 `ENTRY_KIND`、`KINDS`、`139` 的 C-13／C-27 與 fixture，屬另一張單，**本單不改程式**。
- 過渡：維持現狀，唯一 caller 若在 B 之後要被 drift 豁免，可用政策 `legacy: "allow"`（`drift_policy.py:33` 的列舉值），但那會同時把「真正過時的入口」也降為 info，故只作暫時措施並附理由。

### 4.4 `test_workflows.py` 新契約

現況：quality.yml 不在任何測試（§2）。B 要求把它納入，但**不能直接把它加進 `wf` fixture**：許多既有測試是 CODE／TASK 專屬（`UPLOAD_JOB`、`UPLOAD_PATH`、`PERMISSIONS`、`PINNED` 之上載步驟名稱 `Upload artifact`、`index` 等，`test_workflows.py:192–193,237–244`），quality.yml 的 upload step 沒有名稱與同樣的欄位。設計：

- 新增 `QUALITY = WORKFLOWS / "quality.yml"` 與一個**探索式**集合 `ENTRIES`：`WORKFLOWS` 下所有 `trigger(doc)` 含 `workflow_call` 的檔（目前三個；`ci.yml` 與 `quality-report.yml` 不是）。通用契約改對 `ENTRIES` 跑，這樣未來新增入口自動被涵蓋。
- 通用契約（對 `ENTRIES`）：
  - 只有 `workflow_call` 觸發；頂層 `permissions` 的所有值皆 `read`，且任何 job 層 `permissions` 不超出頂層；無 `secrets`。
  - `qmetrics-ref` 必填且無預設值。
  - 每個 job 的 `runs-on` 等於 `RUNS_ON_EXPR`；`runs-on` input 為 string、預設 `ubuntu-latest`；`inputs.runs-on` 只出現在 `jobs.*.runs-on`。
  - 每個 `uses` 為允許的 owner、完整 SHA、與 `PINNED` 表同值、行尾有版本註解；checkout 的 `persist-credentials` 為 false。
  - 每個 `run` 以 `set -euo pipefail` 開頭、不含 `${{`；無 `continue-on-error`。
  - `pip install` 行以 `PIP_PREFIX` 開頭（`test_workflows.py:187`）。
- 既有 `wf` fixture 與各專屬測試**不動**（鎖住其行為）；只把上列通用測試的參數集換成 `ENTRIES`。
- actionlint 步驟（`ci.yml` 的 Lint 步驟與 `test_workflows.py:160,309` 的字串比對）要把 `quality.yml` 加進檔案清單（目前只列兩個檔，§2）。`ci.yml` 屬 `.github/workflows/`，測試與其字串必須**同一個 PR** 改（見 §6）。
- quality.yml 專屬契約：`on.workflow_call.inputs` 的鍵集合為 {python-version, src, tests, qmetrics-ref, fail-on, allow-label, runs-on}；`allow-label` 預設 `quality:arch-ok`；Gate step 的 `run` 含 `--allow-label="$ALLOW_LABEL"` 且 env 取自 `inputs.allow-label`；Gate 的 `if` 逐字為 `${{ inputs.fail-on == 'q1' && github.event_name == 'pull_request' }}`。

## 5. README 與文件（本 repo PR，不涉 `.github/workflows/`）

- `README.md:18` 的 `@main` 改為 `@<ref>`（與 `:107` 一致，並加註解說明為 tag 或完整 SHA）；`:23` 的註解保留語意：「`qmetrics-ref` 必填，pin 同一版」。
- `README.md` 的 Gate 小節補一句：放行 label 由 `allow-label` input 設定（預設 `quality:arch-ok`）。
- `docs/periodic.md` 的 §8 第 5 點（`:345`）已通用，不改；只在升版流程補一句「`quality.yml` 的 caller 同樣要同時改 `uses:` 與 `qmetrics-ref`」。
- 不新增「已棄用」字樣；quality.yml 沒有被棄用。

## 6. PR 切分與發佈順序

分兩條，因為 `.github/workflows/` 由 PMO 推：

1. **PR-1（本 repo，一般）**：README 兩處、`docs/periodic.md` 一句。測試無關，可立即 merge。
2. **發佈 v0.11.0**（含 #140 PR-A／PR-B；release note 寫明：`allow-label` 需 `qmetrics-ref ≥ v0.11.0`；`quality.yml` 之後 `qmetrics-ref` 必填）。
3. **PR-W（PMO 推，含測試）**：`quality.yml`（§3 B 的 1–6）、`ci.yml` 的 actionlint 檔案清單、`tests/test_workflows.py` 的新契約與字串更新。**測試不能先於 workflow 單獨 merge**：新契約會對舊 quality.yml 失敗；`test_workflows.py:160,309` 的字串又與 `ci.yml` 綁在一起，所以三者同一個 PR。
4. **外部 caller 遷移**：caller 在 PR-W merge 之後，才把 `uses:` 改為 `quality.yml@<v0.11.0 的完整 SHA>` 並同時加 `qmetrics-ref: <同一 SHA>`。在此之前它 pin 在舊 commit，舊檔仍可用，不會壞（pin 到 SHA 的 caller 不受 main 上的變更影響；若它是 `@main`，則 PR-W 後會因缺 `qmetrics-ref` 失敗——**我沒有看過該 caller 的實際檔案**，brief 稱它 pin 落後多個 commit，以此為準）。
5. **drift**：N-1 另單；在那之前週期性 drift 對該 caller 仍報 `legacy_entry`。

順序理由：先 tag 再改 workflow，避免 workflow 引用尚不存在於任何 tag 的 CLI 旗標（`140` R-2）；先 workflow 再遷移 caller，避免 caller 指向不存在的 input。

## 7. 契約（可驗）

- **C-1**：`quality.yml` 的 `on.workflow_call.inputs.qmetrics-ref` 有 `required: true` 且無 `default`。
- **C-2**：`quality.yml` 每個 job 的 `runs-on` 等於 `RUNS_ON_EXPR`；`inputs.runs-on` 只出現在 `jobs.<id>.runs-on`；input 為 string、預設 `ubuntu-latest`。
- **C-3**：`quality.yml` 每個 `uses` 為 `actions/*@<40 位十六進位>`，與 `PINNED` 同值，行尾有 `# v<數字>` 註解；`actions/checkout` 的 `persist-credentials` 為 false。
- **C-4**：`quality.yml` 每個 `run` 以 `set -euo pipefail` 開頭、無 `${{`、無 `|| true` 類吞錯。
- **C-5**：`ENTRIES` 以檔案探索產生，等於 {code-quality-report.yml、task-quality-report.yml、quality.yml}；新增一個 `workflow_call` 檔若不符 C-1／C-2／C-3 → 測試失敗（以 `tmp_path` 合成檔驗證探索與判定函式本身）。
- **C-6**：`allow-label` input 預設 `quality:arch-ok`；Gate step env 的 `ALLOW_LABEL` 取自該 input，指令含 `--allow-label="$ALLOW_LABEL"`。
- **C-7**：`ci.yml` 的 actionlint 步驟列出三個 workflow 檔（含 quality.yml）；`test_workflows.py` 的比對字串同步。
- **C-8**：`README.md` 不含 `quality.yml@main`；所有 `quality.yml@` 後接 `<ref>` 占位或完整 SHA（以文字測試驗證）。
- **C-9**：`tests/test_public_names.py` 通過，本文件與改動的 docs 不含私有名稱。
- **C-10（不動）**：既有 `test_workflows.py` 對 CODE／TASK 的測試名稱與結果不變；`tests/test_drift*.py` 不修改且通過（B 不動程式碼）。

## 8. 依賴方向與 SOLID

- 只有文件、測試與 workflow YAML 變動；`src/` 不動。測試依賴 workflow 檔（單向），無環。
- 單一職責：`quality.yml`＝PR／push 差異與 gate；`code-quality-report.yml`＝全 repo 週報 artifact。B 保持這個切分，不合併職責。
- 開放封閉：通用契約對「探索到的入口集合」跑，新入口無須改測試即被涵蓋。

## 9. 風險與未驗

- **未驗**：巢狀 reusable 的 `./` 路徑解析（方案 C 的論點之一）；此項不影響建議（C 另有三項否決理由）。
- **未驗**：外部 caller 實際的 `uses` 與 `with`（沒讀）；§6-4 的結論依 brief 描述。
- **未驗**：`PINNED` 的三個 SHA 套到 quality.yml 後 actionlint 是否有新警告（需 CI）；`quality.yml` 的 `upload-artifact@v4` 對應的 SHA 與 `code-quality-report.yml:123` 相同版本（v4.6.2）為推論，實作時以 `PINNED` 表為準。
- **R-1**：`qmetrics-ref` 變必填後，以 `@main` 且沒傳 `qmetrics-ref` 的 caller 會失敗。這是預期行為（浮動 ref 本就是問題），release note 要寫。
- **R-2**：N-1 未處理時 drift 對該 caller 永久 exit 4；若政策用 `legacy: "allow"` 暫時降級，注意它也降低其他舊入口的警示。
- **R-3**：PR-W 把 workflow、`ci.yml`、測試綁在一起，PMO 必須整包推；拆開會讓 CI 紅。

## 10. 需要決定的事

見報告檔（選項與建議）。摘要：N-1 drift 的 `legacy` kind 要不要改名並給範本（建議另開單，本單不做）；N-2 `allow-label` input 單值或多值（建議單值）；N-3 要不要在 PR-W 同時把 `quality.yml` 的 job 加上 `permissions: contents: read`（建議加，與 code-quality-report 同）；N-4 v0.11.0 發佈時點（建議先於 PR-W）。
