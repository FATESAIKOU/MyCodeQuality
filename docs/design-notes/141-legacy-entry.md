# 141 舊入口 `quality.yml` 的處置與 README 範例

狀態：設計草案 r3（第二輪審查 N1、L1–L3 已修；待複審與 PM 決定）。基準：`origin/main` 826fa7e（已含 v0.11.0）。引用皆為對該 commit 重新讀過的檔案，格式「路徑:行號」；行號以 `git show origin/main:<path>` 核對。

## 1. 問題與一個關鍵發現

issue #141 的假設是「兩個入口做同一件事、只是規則不同」。讀檔後**不成立**：

| | `quality.yml`（舊） | `code-quality-report.yml` |
|---|---|---|
| 功能 | `qmetrics diff`（PR／push 差異）＋ push 時 `qmetrics repo` ＋ 可選 Gate（`quality.yml:57–79,81–96,107–111`） | 只有 `qmetrics repo`＋`mcq-report index`＋artifact（`code-quality-report.yml:91–107,109–120`） |
| 事件 | push、pull_request（`quality.yml` Measure step 內 `case` 對其他事件 exit 2，`:67–71`（exit 2 在 `:70`）） | 不看事件，量 `rev` 或 `github.sha`（`code-quality-report.yml:63`） |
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
- `README.md:18`：`quality.yml@main`（範例）；`:23`：`qmetrics-ref: <full commit SHA>`；`:111`：`quality.yml@<ref>`；`:116`：CLI 說明（`--allow-label` 可重複、「a blank label is a tool error」同句）；`:118`：本 repo 自測說明。（main 826fa7e；v0.11.0 release note 使 design 基準的行號後移 4 行。）
- `docs/periodic.md:345`：「`uses:` 不寫 `@main` 或 `@v4` 這種會移動的 ref」；`:342`：升版時 `uses:` 的 SHA 與 `qmetrics-ref` 同版。
- `tests/test_workflows.py:16–18`：只認 `CODE`、`TASK`、`CI`；`:56`：`wf` fixture 只含 CODE、TASK；`:160`、`:309`：actionlint 步驟字串逐字比對兩個檔；`:314`、`:324`：runs-on 契約只對 CODE、TASK。**`quality.yml` 不在任何測試裡**（`grep` 只在 `tests/test_drift*.py` 的 fixture 字串出現，那是合成 caller，與 workflow 本體無關）。
- **發佈狀態：v0.11.0 已發（含 #140 PR-A `--allow-label` 與 PR-B）**：tag `v0.11.0`，`pyproject.toml:3` 為 `0.11.0`，commit 826fa7e。`README.md:36` 與 `:116` 已說明 `--allow-label`。
- `quality.yml` **尚無** `allow-label` input（全文 111 行無此字；Gate step 在 `:107–111`）；`140-parametrize-conventions.md` §8 已把該修改列為 PMO 推的 workflow 變更。
- **唯一已知外部 caller 的事實（由 drift 實跑取得，非本設計自讀）**：它以 40 碼 commit SHA pin 在 `quality.yml`（不是 `@main`），落後主分支約 70 個 commit，且未傳 `qmetrics-ref`（因此用預設 `main`）。

## 3. 方案

### 方案 A：退役 quality.yml

A0（單純刪除）：舊 caller 壞；本 repo 的 `ci.yml:52` 也壞；**PR gate 消失**。否決。
A1（先建替代入口，再退役）：替代入口＝一個新的差異量測 reusable（等於把 quality.yml 改名並套 code-quality-report 的規則），quality.yml 留一個版本當 deprecation 後刪除。
- 通知：舊 caller 無法被動通知（reusable 沒有 deprecation 機制）；唯一可用的是 `mcq-weekly collect-callers`／`mcq-report drift` 的 `legacy_entry`（error，exit 4），加 release note。
- 與 #139：drift 引擎已把它當 error 報，A1 期間每個週期都 exit 4，直到 caller 遷移；deprecation 期可用政策 `legacy: "allow"`（info，不計 exit）豁免，期滿改回 `forbid`。
- 成本：多一個新入口檔、新測試、新文件、drift 引擎新 kind（`139` 的 `ENTRY_KIND` 與 `KINDS` 要加，`drift_rules.py:25–26`）；為了一個 caller。

### 方案 B：保留，與 code-quality-report 同規（建議）

在 `quality.yml` 補：
1. `qmetrics-ref`：`required: true`、拿掉 `default`（同 `code-quality-report.yml:9–14`）。
2. `runs-on` input（`type: string`、預設 `ubuntu-latest`、同 `code-quality-report.yml:39–43`），job 用同一個運算式（`code-quality-report.yml:54`；測試的 `RUNS_ON_EXPR`，`test_workflows.py:314`）。
3. 三個 action 改完整 SHA＋版本註解（值與 `test_workflows.py:182–186` 的 `PINNED` 表相同）。
4. 每個 `run` 開頭 `set -euo pipefail`（Install、Gate 兩個 step 補上）。
5. `allow-label` input（140 PR-A 已排定，同一次 workflow 變更一併做）。
6. 兩處 description 改寫：(i) `qmetrics-ref` 的 description（`quality.yml:21–26`；`:24` 的 "the default \"main\" moves" 隨預設值移除而改寫）；(ii) `fail-on` 的 description（`quality.yml:27–33`，文字在 `:28–31`）：「unless the PR has the label quality:arch-ok」在非預設 label 時失真，改為「unless the PR has the allow label (input allow-label, default quality:arch-ok)」（與 `140` §8 第 2 點的改寫相同）。

與 code-quality-report 的**刻意差異**（保留）：事件限 push／pull_request；`fetch-depth: 0`（diff 需完整歷史，`quality.yml:45` 該行註解）；沒有 `target`／`rev`／`retention-days`／outputs（沒有 index artifact；artifact 名固定 `qmetrics`）。檔名與 `name: quality` 不改（改名會破壞所有 pin 在舊路徑的 caller 與 139 的 `ENTRY_KIND`）。

### 方案 C：quality.yml 變薄轉接

quality.yml 內 `uses:` 新入口。問題：
- 不存在可轉接的新入口（§1：code-quality-report 無 diff／gate）；要做仍須新建 A1 的新檔，再加一層，檔數比 A1 還多。
- reusable 內 `uses:` 另一個 reusable：本 repo 內的 `./.github/workflows/x.yml` 相對於誰解析、被外部 repo 以 `@<SHA>` 呼叫時是否取同一 commit，**我沒有驗過**（未驗，見 §9）；改用 `FATESAIKOU/MyCodeQuality/.github/workflows/x.yml@<ref>` 則 ref 必須是已存在的 commit，無法指向「自己這個 commit」，只能浮動 ref（正是要消除的問題）或兩段式發佈。
- 巢狀 reusable 多一層權限／輸入傳遞，`permissions` 要在兩層都對。
否決。

### 方案 D：單一 reusable 加 `mode`（diff／repo）輸入

不新建檔：在 `code-quality-report.yml`（或 `quality.yml`）加 `mode` 輸入，一個入口內分支做 `diff`＋gate 或 `repo`＋index。
- 優點：入口數降為一；不須新 kind 與新檔。
- 缺點：（1）兩種模式的事件、權限、`fetch-depth`（diff 需 `0`）、artifact 名稱與 outputs、`retention-days` 都不同，job 內全是條件分支，`code-quality-report.yml` 的契約（`test_workflows.py` 對它的專屬測試、artifact／index 合約）要放寬；（2）caller 的 `with` 鍵集合隨 mode 而異，drift 範本（`139`）要依 mode 分兩套規則，等於把 kind 分裂搬進 `with`；（3）既有以 `quality.yml` 為路徑的 caller 仍須遷移（改 `uses:` 路徑），沒有省掉遷移成本；（4）一個檔同時承載 PR gate 與週報，失敗面互相牽連（週報 artifact 的 `required` 與 gate 的 `if-no-files-found: ignore` 語意衝突）。
- 結論：不選；它用「一個職責不單一的入口」換掉「兩個職責單一的入口」，違反單一職責，且不省 caller 遷移。

### 比較

| | A1 | B | C | D |
|---|---|---|---|---|
| 入口數 | 一個（新） | 兩個（各司其職） | 三個檔 | 一個（多職） |
| gate 是否中斷 | 遷移期需雙跑 | 否 | 否 | 遷移期需雙跑 |
| 外部 caller 動作 | 必遷移（改 `uses:` 路徑與 `with`） | 升 `uses:`（同時傳 `qmetrics-ref`，見 §6、R-1） | 必遷移 | 必遷移 |
| drift 引擎改動 | 要（新 kind） | 見 N-1（另單，與 B 同批條件） | 要 | 要（範本依 mode 分） |
| 風險 | 中 | **中**（N-1 未落地前 drift 對該 caller 持續紅燈，見 §4.3、R-2） | 高（未驗） | 中高 |

**建議 B**：兩個入口**職責不同**（差異 gate vs 全 repo 週報），「只剩一個入口」不可行也不必要；驗收的「兩者同規」用 B 達成，並用測試鎖住。

## 4. B 的細節設計

### 4.1 label 放行（問題：gate 與 `--allow-label` 在新舊入口怎麼放行）

- 只有 `quality.yml` 有 gate；`code-quality-report.yml` 沒有 PR 事件也沒有 gate，不需要 label 輸入（刻意不加）。
- `quality.yml` 新增 `allow-label`：`type: string`、`default: quality:arch-ok`。Gate step：`env: ALLOW_LABEL: ${{ inputs.allow-label }}`，`run` 以 `set -euo pipefail` 開頭，**只在 `ALLOW_LABEL` 不等於預設值 `quality:arch-ok` 時**才附 `--allow-label="$ALLOW_LABEL"`（`=` 連寫，因 label 可能以 `-` 開頭；`140` C-6a）：

  ```
  args=()
  if [ "$ALLOW_LABEL" != "quality:arch-ok" ]; then args+=("--allow-label=$ALLOW_LABEL"); fi
  qmetrics gate --file qmetrics.json --event pull_request --labels-json "$LABELS" ${args[@]+"${args[@]}"}
  ```

  理由（M5 決定）：預設值時不傳旗標，則 `uses:` 已升、但 `qmetrics-ref` 仍 < v0.11.0 的 `fail-on: q1` caller 的 Gate 行為與現在完全相同（舊 CLI 不認旗標也不會被呼叫到），不因錯配而 exit 2；只有主動改用非預設 label 的 caller 才需要 `qmetrics-ref ≥ v0.11.0`。預設值在 workflow 內出現兩處（input default 與比較字串），以測試（C-6）鎖住兩者相等。空白 input 不等於預設，會被傳出並由 CLI exit 2 拒絕（`README.md:116`「a blank label is a tool error」；`README.md:36`「empty or all-blank value exits 2」）。**這是刻意偏離 `140` §8 第 3 點（M5）**：該點原寫為無條件傳 `--allow-label="$ALLOW_LABEL"`，會讓上述錯配的 caller 因舊 CLI 不認旗標而 exit 2；本設計以條件式取代，並在同一 PR 一併修正 `140` §8 第 3 點與第 2 點（見 §6-4），兩份文件不再矛盾。
- workflow input 是單一字串（N-2 已定：單值）；CLI 雖可重複（`README.md:116`「repeatable」；`:103`），input 一個 label 夠用；多 label 需求另提（不在本單）。
- 與 `qmetrics-ref` 的相依：v0.11.0 已發佈，PR-W 可直接以它為升版目標；非預設 `allow-label` 需 `qmetrics-ref ≥ v0.11.0`，release note 與 workflow 的 input description 都寫明。B 讓 `qmetrics-ref` 必填，caller 必須自選版本。

### 4.2 本 repo 自測（`ci.yml:52`）

- 已傳 `qmetrics-ref`，不受「必填」影響。傳入的運算式 fork 回退 `'main'`（`ci.yml:59`）：這是 caller 自己的選擇，與 reusable 的契約無關；本設計不改（fork PR 的 SHA 可能抓不到，註解已說明）。
- 未傳 `runs-on` → 預設 `ubuntu-latest`，行為不變。
- 本 repo 的 `uses: ./.github/workflows/quality.yml` 讓 PR 的 workflow 與 CLI 取自同一個 commit：同一 repo 的 PR 與 push 不會錯配；fork PR 因 `qmetrics-ref` 回退 `main`，可能不同（風險低，見 `ci.yml:59` 註解）。這一支 PR 的 CI 就是 B 的第一個真機驗證，發生在 PMO 的 workflow commit 與 team 的測試 commit 同時到位（單一 PR 轉 ready）之後；draft 不跑 CI，所以轉 ready 前不會有結果（§6-4）。

### 4.3 與 #139 的關係

- B 之後 `quality.yml` 仍是 `kind == legacy`，`legacy_entry` 仍 error，drift 預設 exit 4。這與 B 的前提矛盾（它不再是「舊」入口）。**N-1 已定＝(a)：另開單**，把 `legacy` 的處置改為依範本規則（不用政策 `legacy: "allow"`）；**N-1 列為與 B（PR-W）同批的條件**，順序見 §6：把 `139` 的 kind 由 `legacy` 改為描述功能的名字（例如 `diff`），給它範本規則（`with` 鍵集合、pin 規則），`legacy_entry` 退場或僅在 `legacy: "forbid"` 時對舊 `main` 預設行為報；這會動 `ENTRY_KIND`、`KINDS`、`139` 的 C-13／C-27 與 fixture，屬另一張單，**本單不改程式**。
- 過渡：N-1 單的單號在 PR-W merge 前必須存在，且 N-1 與 PR-W 同一發佈批次（同一輪 merge、同一個 release）落地；在兩者都落地前，drift 對該 caller 持續報 `legacy_entry`（error、exit 4）。**不採用**政策 `legacy: "allow"` 作過渡（`drift_policy.py:33` 預設 `"forbid"`；改成 `allow` 會把所有真正過時的舊入口也降為 info，等於放寬全域政策）。

### 4.4 `test_workflows.py` 新契約

現況：quality.yml 不在任何測試（§2）。B 要求把它納入，但**不能直接把它加進 `wf` fixture**：許多既有測試是 CODE／TASK 專屬（`UPLOAD_JOB`、`UPLOAD_PATH`、`PERMISSIONS`、`PINNED` 之上載步驟名稱 `Upload artifact`、`index` 等，`test_workflows.py:192–193,237–244`），quality.yml 的 upload step 沒有名稱與同樣的欄位。設計：

- 新增 `QUALITY = WORKFLOWS / "quality.yml"` 與一個**探索式**集合 `ENTRIES`：`WORKFLOWS` 下所有 `trigger(doc)` 含 `workflow_call` 的檔（目前三個；`ci.yml` 與 `quality-report.yml` 不是）。通用契約改對 `ENTRIES` 跑，這樣未來新增入口自動被涵蓋；另有一條獨立斷言 `ENTRIES ⊇ {三個已知入口}`，防止探索函式退化成空集合而讓全部通用測試空轉。
- 通用契約（新測試，對 `ENTRIES`）：
  - 只有 `workflow_call` 觸發；頂層 `permissions` 的所有值皆 `read`，且任何 job 層 `permissions` 不超出頂層；無 `secrets`。
  - `qmetrics-ref` 必填且無預設值。
  - 每個 job 的 `runs-on` 等於 `RUNS_ON_EXPR`；`runs-on` input 為 string、預設 `ubuntu-latest`；`inputs.runs-on` 只出現在 `jobs.*.runs-on`。
  - 每個 `uses` 為允許的 owner、完整 SHA、與 `PINNED` 表同值、行尾有版本註解；checkout 的 `persist-credentials` 為 false。
  - 每個 `run` 以 `set -euo pipefail` 開頭、不含 `${{`；無 `continue-on-error`。
  - `pip install` 行以 `PIP_PREFIX` 開頭（`test_workflows.py:187`）。
- **取捨（二選一已定）**：既有 `wf` fixture（`test_workflows.py:56–58`，`params=[CODE, TASK]`）與各 CODE／TASK 專屬測試（`UPLOAD_JOB`／`UPLOAD_PATH`，`:192–193`；上載測試 `:237–244`）**原封不動**；上列通用契約**另寫一組新測試**，以 `ENTRIES` 為參數集（新的 fixture，如 `entry`），**不改**既有測試的參數集。因此既有測試名稱與結果不變（C-10）。`PERMISSIONS`（`:21`，只有 CODE／TASK 兩鍵）的既有 `test_c_p10_permissions_are_exactly_the_design_set`（`:69`）不動；新的權限通用測試只比對「頂層皆 `read`、job 層不超出頂層」，不查 `PERMISSIONS` 表，避免 `KeyError`。
- actionlint 步驟（`ci.yml` 的 Lint 步驟與 `test_workflows.py:160,309` 的字串比對）要把 `quality.yml` 加進檔案清單（目前只列兩個檔：`ci.yml:46`）。`ci.yml` 屬 `.github/workflows/`，測試與其字串必須**同時 merge**（見 §6）。
- **刻意不契約**（寫明以免被視為遺漏）：`quality.yml` 的 upload 步驟（`:98–105` 的 `if: ${{ !cancelled() }}`、`if-no-files-found: ignore`）、`timeout-minutes`（`:41`）、artifact 名稱 `qmetrics`、`fetch-depth: 0`（`:45` 註解）。理由：這些是差異量測入口的刻意差異（§3 B），不與 code／task 入口同規，鎖住只會讓日後調整變成改測試。
- quality.yml 專屬契約：`on.workflow_call.inputs` 的鍵集合為 {python-version, src, tests, qmetrics-ref, fail-on, allow-label, runs-on}；`allow-label` 預設 `quality:arch-ok`；Gate step 的 env `ALLOW_LABEL` 取自 `inputs.allow-label`，`run` 以 `set -euo pipefail` 開頭，`--allow-label` 只出現在 `ALLOW_LABEL != <預設值>` 的條件分支內，且該條件中的字面預設值等於 input 的 `default`；job 層有 `permissions: contents: read`（N-3 已定）；Gate 的 `if` 逐字為 `${{ inputs.fail-on == 'q1' && github.event_name == 'pull_request' }}`。

## 5. README 與文件（本 repo PR，不涉 `.github/workflows/`）

- `README.md:18` 的 `@main` 改為 `@<ref>`（與 `:111` 一致，並加註解說明為 tag 或完整 SHA）；`:23` 的註解保留語意：「`qmetrics-ref` 必填，pin 同一版」。
- `README.md` 的 Gate 小節（`:103` 附近）補一句：放行 label 由 `allow-label` input 設定（預設 `quality:arch-ok`；非預設值需 `qmetrics-ref ≥ v0.11.0`）。
- `docs/periodic.md` 的 §8 第 5 點（`:345`）已通用，不改；只在升版流程補一句「`quality.yml` 的 caller 同樣要同時改 `uses:` 與 `qmetrics-ref`」。
- 不新增「已棄用」字樣；quality.yml 沒有被棄用。

## 6. PR 切分與發佈順序

分兩條，因為 `.github/workflows/` 由 PMO 推：

1. **PR-1（本 repo，一般，team 推）**：README（`:18`、`:103` 附近）、`docs/periodic.md` 一句；C-8 的 README 文字測試（`tests/` 下，不在 `.github/`）也在此 PR。可立即 merge。
2. ~~發佈 v0.11.0~~ **已完成**：v0.11.0 已發（含 #140 PR-A／PR-B，`README.md:36`）。PR-W 直接以它為升版目標；release note 補一行：`quality.yml` 之後 `qmetrics-ref` 必填。
3. **前置（PR-W 之前，必做）**：確認並通知唯一已知 caller：它以 40 碼 SHA pin 在 `quality.yml`（落後約 70 個 commit）且未傳 `qmetrics-ref`（用預設 `main`）。PR-W 之後新 workflow 要求 `qmetrics-ref`，所以該 caller 必須**同一個 PR 同時升 `uses:`（到含 PR-W 的 commit SHA）並加 `qmetrics-ref`**。由 PM 經 PMO 通知該 caller 的維護者並取得確認；其 pin 在舊 SHA，PR-W merge 本身不會讓它壞，壞的時機是它升 `uses:` 卻漏傳 `qmetrics-ref`（R-1）。N-1 的單號也要在此時已開（§4.3）。
4. **PR-W（單一 PR，PM 已裁定）**：整包為一個 PR，PMO 合併一次；`.github/workflows/` 的 commit 由 PMO 推，其餘由 team 推。
   - PMO 推（commit 1）：`quality.yml`（§3 B 的 1–6，加 N-3 job 層 `permissions`，Gate step 依 §4.1）、`ci.yml` 的 actionlint 檔案清單（`ci.yml:46`）。
   - team 推（commit 2，不在 `.github/` 下）：`tests/test_workflows.py` 的新契約與 `:160,309` 的字串更新；另外同一 PR 修 `docs/design-notes/140-parametrize-conventions.md`：§8 第 3 點（Gate step 改為只在非預設值時傳 `--allow-label=`，與 §4.1 一致）、第 2 點 `fail-on` description（非預設 label 時不失真）、§3.1 中複述無條件旗標處。**以 141 §4.1 為準**，`140` §8 第 3 點原文作廢。
   - 單一 PR 讓新契約、`ci.yml` 字串與 `quality.yml` 同一次 merge，不存在中間狀態使 main 的 CI 變紅。
   - 真機驗證：PR 轉 ready（draft 不跑 CI）且兩個 commit 皆已在 PR 上之後，CI 才實際跑到 B 的 workflow（§4.2）。
5. **外部 caller 遷移**：PR-W merge 後，caller 在**一個 PR** 中把 `uses:` 改為 `quality.yml@<含 PR-W 的完整 SHA>` 並加 `qmetrics-ref: <同一 SHA>`。因 Gate 只在非預設 `allow-label` 時傳旗標（§4.1），即使該 caller 暫時錯配 `qmetrics-ref`，`fail-on: q1` 行為也不變。
6. **drift**：N-1 另單、與 PR-W 同批發佈（§4.3）；兩者落地前週期性 drift 對該 caller 仍報 `legacy_entry`。

順序理由：v0.11.0 已先於 workflow 存在（無須再發佈即可避免 workflow 引用不存在的 CLI 旗標，`140` R-2）；先通知再改 workflow，避免 caller 在升版時漏傳必填 input；先 workflow 再遷移 caller，避免 caller 指向不存在的 input。

## 7. 契約（可驗）

- **C-1**：`quality.yml` 的 `on.workflow_call.inputs.qmetrics-ref` 有 `required: true` 且無 `default`。
- **C-2**：`quality.yml` 每個 job 的 `runs-on` 等於 `RUNS_ON_EXPR`；`inputs.runs-on` 只出現在 `jobs.<id>.runs-on`；input 為 string、預設 `ubuntu-latest`。
- **C-3**：`quality.yml` 每個 `uses` 為 `actions/*@<40 位十六進位>`，與 `PINNED` 同值，行尾有 `# v<數字>` 註解；`actions/checkout` 的 `persist-credentials` 為 false。
- **C-4**：`quality.yml` 每個 `run` 以 `set -euo pipefail` 開頭、無 `${{`、無 `|| true` 類吞錯。
- **C-5**：每個探索到的 `workflow_call` 檔都過 C-1…C-4（新增一個不合規的 `workflow_call` 檔 → 測試失敗；新增合規者 → 無須改測試，與 §4.4、§8 一致；以 `tmp_path` 合成檔驗證探索與判定函式本身）。**另列 C-5b**：`ENTRIES ⊇ {code-quality-report.yml、task-quality-report.yml、quality.yml}`（至少含三個已知入口，不是精確集合）。
- **C-6**：`allow-label` input 預設 `quality:arch-ok`；Gate step env 的 `ALLOW_LABEL` 取自該 input；`--allow-label=` 只出現在 `ALLOW_LABEL` 不等於預設值的條件分支（輸入 `quality:arch-ok` → 指令不含旗標；輸入其他值 → 含 `--allow-label=<值>`；以抽出 `run` 腳本並以 `bash` 用假的 `qmetrics` 記錄 argv 驗證）；條件中的字面預設值等於 input `default`。
- **C-7**：`ci.yml` 的 actionlint 步驟列出三個 workflow 檔（含 quality.yml）；`test_workflows.py` 的比對字串同步（PR-W；§6-4）。
- **C-8（PR-1）**：`README.md` 不含 `quality.yml@main`；所有 `quality.yml@` 後接 `<ref>` 占位或完整 SHA（以文字測試驗證）。
- **C-11**：`quality.yml` job 層有 `permissions: contents: read`，且頂層與 job 層權限皆只有 `read`（N-3）。
- **C-9**：`tests/test_public_names.py` 通過，本文件與改動的 docs 不含私有名稱。
- **C-10（不動）**：既有 `test_workflows.py` 對 CODE／TASK 的測試名稱與結果不變；`tests/test_drift*.py` 不修改且通過（B 不動程式碼）。

## 8. 依賴方向與 SOLID

- 只有文件、測試與 workflow YAML 變動；`src/` 不動。測試依賴 workflow 檔（單向），無環。
- 單一職責：`quality.yml`＝PR／push 差異與 gate；`code-quality-report.yml`＝全 repo 週報 artifact。B 保持這個切分，不合併職責。
- 開放封閉：通用契約對「探索到的入口集合」跑，新入口無須改測試即被涵蓋（C-5）；`ENTRIES ⊇ 三個已知入口`（C-5b）防止探索退化。

## 9. 風險與未驗

- **未驗**：巢狀 reusable 的 `./` 路徑解析（方案 C 的論點之一）；此項不影響建議（C 另有三項否決理由）。
- **事實來源**：外部 caller 的 pin 方式（40 碼 SHA、落後約 70 commit、未傳 `qmetrics-ref`）來自 drift 實跑（PM 提供），本設計未自行讀該 caller 檔案；其 `with` 其餘鍵未驗。
- **未驗**：`PINNED` 的三個 SHA 套到 quality.yml 後 actionlint 是否有新警告（需 CI）；`quality.yml` 的 `upload-artifact@v4` 對應的 SHA 與 `code-quality-report.yml:123` 相同版本（v4.6.2）為推論，實作時以 `PINNED` 表為準。
- **R-1**：`qmetrics-ref` 變必填後，任何沒傳它的 caller 升 `uses:` 到 PR-W 之後的 commit 即失敗。已知 caller 即屬此類（pin 在舊 SHA、未傳 `qmetrics-ref`）：PR-W 前置（§6-3）要先通知它，升版時同一個 PR 同時改 `uses:` 與加 `qmetrics-ref`。這是預期行為（浮動 ref 本就是問題），release note 要寫。
- **R-2**：N-1 未與 PR-W 同批落地時，drift 對該 caller 持續 exit 4（風險「中」）；不以政策 `legacy: "allow"` 降級（會放寬全域）。

## 10. 已定與待決

已定（PM 裁定）：**N-1＝(a)** 另開單，把 `legacy` 的處置改為依範本規則（不用政策 `legacy: "allow"`），與 PR-W 同批；**N-2＝** `allow-label` 單值；**N-3＝** `quality.yml` job 層加 `permissions: contents: read`（C-11）；**N-4＝** v0.11.0 已發佈，先於 PR-W；**PR-W 整包為單一 PR**（PMO 推 workflow commit、team 推 tests／140 修正 commit，PMO 合併一次）。

待決：無（PR-W 已定為單一 PR，§6-4）。
