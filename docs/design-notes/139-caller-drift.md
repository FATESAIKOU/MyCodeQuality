# #139 caller 漂移偵測：`mcq-report drift` 與 `mcq-weekly collect-callers` 設計

- **狀態**：設計草案 r5（已依審查 rev139d、rev139e、rev139f、rev139g 修訂；閘門判定為對範本三子句的精確比對，§2.4 為規範性逐步規格；對應 `origin/main` `c804e7f`）
- **相關文件**：
  - [docs/periodic.md](../periodic.md) §6（呼叫端範例、作者閘門與私有 repo）、§8（pin 完整 SHA 的升版流程）
  - [docs/design-notes/109-architecture-score.md](109-architecture-score.md) §10（`arch-weekly`：離線輸入與輸出風格）
  - [docs/design-notes/120-collect-code.md](120-collect-code.md)（`collect-code`：gh 讀取、節流、私有 `--work`、exit code）
  - `.github/workflows/quality-report.yml`（MCQ 自己的呼叫端範本）、`tests/test_workflows.py`（範本一致性測試）

本設計**不修改**任何既有設計文件；實作 PR 才改 `docs/weekly-driver.md`、`docs/periodic.md`（見 §9）。

---

## 0. 目標、非目標與決策摘要

**問題**：各專案 repo 的呼叫端 `.github/workflows/quality-report.yml` 靠人工複製與 pin。調查已看到：pin 有多種版本（code job 與 task job 不同、仍有舊入口 workflow、其他固定版本）、部分 task job 缺作者閘門或角色清單不同；沒有任何自動偵測。

**目標**：MCQ 內提供**唯讀、零寫入**的工具（可掛週排程）：讀各 repo 的 workflow 檔，與範本、最新 tag 及一份「政策」比對，輸出決定性的漂移報告。**不開 issue、不改任何 repo、不替專案端執行任何邏輯。**

**非目標**：

- 不修正 caller（各 repo 修正由營運面另派）。
- 不放寬私有 repo 的 task 作者閘門（接受每日 schedule 補收，沿用 periodic.md「作者閘門與私有 repo」的現狀）。
- 不實作排程 workflow（§8 只寫接口）。
- 不評估 workflow 運算式的語意（只做 §2.4 的閘門精確比對）。
- **v1 不掃描「非 `uses:`」的消費形式**：以 `git clone --branch <tag>`、`git+https://…@<ref>`、`pip install …@<ref>` 等方式取用 MCQ 的 workflow／腳本（§2.1 末、§11 #11）。

| # | 決定 | 一句理由 |
|---|---|---|
| D1 | 離線比對放 `mcqreport.drift`＋`mcqreport.drift_rules`（純函式，`mcq-report drift`）；讀取層放 `mcqweekly.collect_callers`（`mcq-weekly collect-callers`，一站式，`--collect-only` 只收不比）；`mcqweekly` import `mcqreport`，反向不成立 | 與 `arch-weekly`／`collect-code` 同型；反向不成立由**新增**的 AST import 測試鎖住（C-30；現有測試只掃單檔，不能沿用） |
| D2 | 自寫最小 YAML 子集解析器 `mcqreport.wfparse`（行式、縮排感知）；超出子集一律 `unparseable`，不猜 | stdlib 無 YAML；只需讀少數欄位；「失敗要明說」比「容忍所有 YAML」重要 |
| D3 | 解析範圍限定在「檔案文字含 MCQ repo 名」的 workflow；只解讀 `uses:` 指向 MCQ 的 job | 不碰與 MCQ 無關的檔案內容，隱私與誤報都最小 |
| D4 | 「允許的 pin 政策」用 `pin_groups`（哪些 job 種類必須同 pin）＋`allowed_pins`＋`max_behind` 表達；預設群組 `[["code","task"]]`，營運面政策可設成 `[]` | 不把「不同」直接當錯，又保留預設嚴格 |
| D5 | 落後 commit 數由**讀取層**用 `gh api compare` 取得（每個**不同的** pin 一次），寫進快照；離線引擎只讀快照 | 引擎不連網；額度與 pin 種類成正比，不與 repo 數成正比 |
| D6 | 政策檔 `mcq-caller-policy` v1（JSON）；覆寫與白名單（waiver）必須附理由；被豁免的發現仍列在報告、不計入 exit code（`if_digests` 摘要豁免同理，且在 `summary.waived_digests` 逐筆列出，§2.4.2） | 「合理客製」可見、可稽核 |
| D7 | 報告與快照只落地於 git 樹外（一站式的 `--work` 與離線的 `--out`／`--md` 都強制 `private_location`，§4.1）；報告只含 repo 名、檔名、job id、SHA、角色、cron、runs-on、數字與代碼；**每個回寫欄位都經 §3.2 的 enum／正則＋長度上限驗證，不符改寫 `"<invalid>"`**，不含 workflow 原文；不另做匿名化版本 | 公開文件與公開 fixture 只用合成資料；私有內容不外流的最小面積；保證落實到欄位而不是靠 fixture |
| D8 | exit code：`0` 無漂移且讀取完整；`2` 用法／輸入錯誤；`3` 讀取不完整（有 `read_failed`、rate limit 中止；與 `collect-code` 同義）；`4` 漂移達 `--fail-on` 門檻；同時成立時 **4 優先**（§4.5） | 讀取不完整與漂移是兩件事，不共用一碼；`summary` 兩者都記 |
| D9 | 規則引擎為「規則表」：`rules` 是 `(代碼, 條件函式)` 的序列，新增規則只增一列，不改引擎（OCP）；`detail` 的過濾由引擎集中做 | M10；讓 20 餘個代碼不集中在單一巨大函式 |
| D10 | 閘門判定＝對範本 task `if` 完整定義（三個頂層子句 `G`／`S`／`D`）的**精確比對**（正規化後子句集合恰等於範本子句集合，角色集合取 JSON 解碼值、限四個正式角色且 ⊆ 政策允許集合），其餘一律 `gate_nonstandard`（error）；唯一豁免是逐 repo、附理由的 `if_digests`（§2.4） | 前幾輪審查每輪都在「哪些變形安全」的分類或角色擷取上找到新繞過；改成沒有分類步驟、每一步可機械執行，接受集合是有限參數族（§2.4.1） |
| D11 | 「輸出不得在 git 工作樹內」只有一份實作：`private_location` 搬進 `mcqreport/private_path.py`，`mcqweekly.safety` 重新匯出同一物件 | `mcqreport` 不能 import `mcqweekly`（C-30），反向可以；重複實作需要「對齊測試」，單一實作不需要 |

---

## 1. 架構切分與相依方向

```text
 gh（contents: read）                              政策檔／範本
      │                                                  │
      ▼                                                  ▼
 mcqweekly.collect_callers  ── 寫快照目錄 ──▶  mcqreport.drift ◀── drift_rules（規則表）
 （讀取層；節流、私有 work）   <snap>/           （引擎；純函式；stdlib only）
      │                                                  │ ──▶  mcq-caller-drift JSON ＋ Markdown
      └──────────────── 都用 ───────────────▶  mcqreport.wfparse（行式解析）
```

### 1.1 模組

| 模組 | 職責 | 不做什麼 |
|---|---|---|
| `src/mcqreport/wfparse.py`（新） | `parse_workflow(text) -> Doc`：最小 YAML 子集 → 巢狀 `dict`／`list`／`str`／`None`；`ParseError(code, line)` | 不連網、不讀檔、不認識 MCQ |
| `src/mcqreport/drift_policy.py`（新） | `load_policy(path)`、`resolve(policy, repo)`（defaults＋覆寫）；schema 驗證 | 不比對 |
| `src/mcqreport/drift_rules.py`（新） | 欄位驗證器（§3.2）、`analyze_gate`、`DEFAULT_RULES`（規則表：每條規則一個純函式，輸入 `RepoCtx`、輸出 finding 清單） | 不連網、不讀檔、不彙總、不套 waiver |
| `src/mcqreport/drift.py`（新） | 引擎：`extract_jobs`、`check_repo`（逐條跑規則表、集中做 `detail` 過濾與 waiver）、`build_drift`、`render_md` | 不連網、不讀時鐘、不認識個別代碼的判定細節 |
| `src/mcqreport/private_path.py`（新；自 `mcqweekly/safety.py` 搬入） | `real_path`、`in_git_worktree`、`private_location(path, label)`：解析 symlink 後路徑本身或任一上層有 `.git` → `ToolError("private_in_repo")` | 不碰檔案內容、不連網 |
| `src/mcqweekly/safety.py`（改） | 從 `mcqreport.private_path` 重新匯出同名函式（行為不變，既有呼叫端與測試不動） | 不再有自己的實作 |
| `src/mcqreport/cli.py`（改） | 新增 `drift` 子指令；`--out`／`--md` 寫檔前呼叫 `private_location`（§4.1） | — |
| `src/mcqweekly/collect_callers.py`（新） | 列目錄、取檔、取最新 ref、取 compare、寫快照、發佈 `runs/<NNN>/`，一站式串 `mcqreport.drift` | 不解讀漂移（只用 `wfparse` 取出 pin 以決定要 compare 哪些 SHA） |
| `src/mcqweekly/cli.py`（改） | 新增 `collect-callers` 子指令 | — |

### 1.2 相依方向（無環）

`mcqreport.cli → {drift, private_path}`、`drift → {drift_rules, wfparse, drift_policy, common, names}`、`mcqweekly.safety → mcqreport.private_path`、`drift_rules → {wfparse, names}`；`mcqweekly.collect_callers → {mcqreport.drift, mcqreport.wfparse, mcqreport.common, mcqreport.names, mcqweekly.pacing, safety, fsio, repos, shared, _artifacts}`。`mcqreport` 不 import `mcqweekly`、`qmetrics`、`taskquality`（C-30）。`mcqreport.drift` 內自行驗證 `--repos`（沿用 109 §10.5.1 已接受的小重複，並以測試對齊 `mcqweekly.repos.load_repos` 的規則）。

`_artifacts` 的 `_install_manifest`、`_tighten` 是底線私有名稱：PR-3 開頭先把它們升為公開名稱（或移到 `fsio`）再引用，避免日後改名靜默壞掉。

### 1.3 SOLID 檢查

- **S**：解析（`wfparse`）、規則（`drift_rules`）、引擎與彙總（`drift`）、政策（`drift_policy`）、讀取（`collect_callers`）各一職責。
- **O**：新增漂移類別＝在 `DEFAULT_RULES` 增一列並在 §3.2 增一組 `detail` 欄位，引擎不改（C-29 以測試內加入假規則驗證）。
- **L**：所有規則滿足同一型別 `Rule = (code, fn(RepoCtx) -> list[Finding])`；引擎核對 `finding.code == rule.code`，不符視為內部錯誤。
- **I**：規則只看 `RepoCtx`（唯讀資料），不碰檔案、時鐘、網路。
- **D**：引擎依賴「規則表」抽象；`build_drift(..., rules=DEFAULT_RULES)` 可注入。
- 共用的路徑隱私檢查只有一份實作（`mcqreport.private_path`），`mcqweekly.safety` 重新匯出同一物件，離線與一站式不會規則分岔（C-33 以物件同一性鎖住）。

### 1.4 被捨棄的方案

- **方案 B：caller 內加 check job**（每個 repo 自驗）。捨棄：要改每個 repo 的 caller（本單的問題本身就是 caller 靠人工複製）、每個 repo 自己有 workflow 權限的風險面、無法跨 repo 比較版本分布。
- **整合進 `mcq-report` 且自己呼叫 gh**。捨棄：違反 `mcqreport` 不連網的邊界。
- **讀取層直接帶比對邏輯**。捨棄：離線重算（換政策重跑）與 fixture 測試需要純函式；`mcqweekly` 已依賴 `taskquality`，把比對放進去會讓它難以單獨測。
- **引入 PyYAML**。捨棄：執行期相依；且 PyYAML 對 `on:` 解成布林 `True`、對 `>-` 等行為不是這個工具要的語意。PyYAML 只留在**測試**當對照組（§10，`pyproject.toml` 已有 dev 相依）。
- **所有規則寫在單一 `check_repo` 函式**。捨棄：違反 OCP、難以單測（D9）。

---

## 2. 解析方式

### 2.1 範圍：只讀 MCQ caller

1. 取檔後，**先判大小**：原文超過 `MAX_BYTES`（256 KiB），或快照標 `too_large`／超出 `--max-bytes` 者：**不能預掃，因此不能斷定與 MCQ 有關** → `role: "unknown"`，產生 `file_skipped`（info）；不解析、不報 `unparseable`。
2. 再做**文字預掃**：檔案原文（小寫比對）不含 `policy.mcq_repo`（小寫）者，標 `ignored`（`role: "ignored"`）：不解析、不讀其內容、不報任何 finding。**0 位元組檔、只有空白與整行註解的檔**一併標 `ignored`（不含 MCQ 名，或雖在註解中提到名稱但沒有任何可解讀內容；沒有 job 可看，也沒有政策鍵能「指名」某檔必須解析）。因此引擎路徑上不會出現 `parse_workflow` 的 `empty_file`（§2.2）。
3. 含 MCQ repo 名者才 `parse_workflow`。解析失敗 → `role: "unparseable"` ＋ finding `unparseable`（error）。
4. 解析成功後，只看 `jobs.<id>` 中 `uses` 值符合 `^<mcq_repo>/\.github/workflows/(code-quality-report|task-quality-report|quality)\.ya?ml@(.+)$`（repo 名大小寫無關）的 job；其他 job 一概不看。`kind`：`code-quality-report` → `code`；`task-quality-report` → `task`；`quality` → `legacy`（舊入口）。指向 MCQ 的 `uses:` 但檔名不在清單 → finding `unknown_entry`（warn）。
5. 另取頂層 `on`（鍵 `on` 或 `"on"`）的觸發事件名集合與 `schedule[].cron`、頂層 `permissions`；這些不屬於 MCQ job，但屬於 caller 檔的結構，供 §3 使用。**事件名集合依 `on` 的形狀取**：映射 → 取其鍵（`on: {issues: {…}, push: …}`）；純量 → 該字串即唯一事件（`on: issues`）；序列 → 各元素（`on: [push, issues]`）；缺、`None` 或其他型別 → 空集合。`has_issues_trigger` ＝ 事件名集合含 `issues`；`schedule[].cron` 只在 `on` 為映射且 `schedule` 為序列時取（其他形狀 → 空）。

**範圍外（v1 非目標）**：看不見「不透過 `uses:` 而以 `git clone --branch <tag>`、`git+https://…@<ref>`、`pip install …@<ref>` 取用 MCQ」的 workflow（預掃雖會把它們判為「含 MCQ 名」，但 §2.1.4 找不到 `uses` job，結果是 `role: "caller"` 而無 job，且不報任何 finding）。這類消費者的 pin 若與 `uses:` 的 pin 分裂，本工具不會發現。決定與未來接口見 §11 #11。

### 2.2 支援的 YAML 子集（`wfparse`）

行式、縮排感知；所有純量一律是 `str`（不做型別推斷；`true`、`1`、`on` 都是字串），空值與 `~`／`null` 是 `None`。

| 支援 | 說明 |
|---|---|
| 區塊映射 | `key: value`、`key:` 後接縮排子節點；鍵可用單／雙引號 |
| 區塊序列 | `- item`、`- key: v`（其後同縮排的鍵屬於同一個映射） |
| 純量 | 純文字、單引號（`''` 跳脫）、雙引號（`\"`、`\\`、`\n`、`\t`、`\uXXXX`） |
| 區塊純量 | `\|`、`>`，含 chomping（`-`、`+`）與縮排指示；`>` 折行為單一空格、`\|` 保留換行。內容行**不再解析**（`#`、`:`、`{{ }}` 皆原樣） |
| 單行流式集合 | `[a, "b"]`、`{}`、`{a: b}`；一層，元素為純量。**序列項內單行流式映射不支援**（`- {a: b}` 拒絕為 `unsupported_syntax`；#151 PM 裁定不納入子集） |
| 註解 | 行尾 ` #...` 與整行 `#`；引號內、區塊純量內的 `#` 不是註解；**未加引號的純量裡，` #` 一律起註解，包含 `${{ … }}` 之內**（與 PyYAML／GitHub 的 YAML 規則一致，M-2；`if: ${{ a # b }}` 的值是 `${{ a`，隨後在 §2.4 因 `${{` 不平衡判為 `unparseable_if`） |
| 文件標記 | 開頭一個 `---`、BOM、CRLF |

**不支援即拒絕**（`ParseError`，永不猜）：

| `code` | 情況 |
|---|---|
| `empty_file` | 空檔或只有註解／空白；**只在 `parse_workflow` 被直接呼叫時出現**——引擎在 §2.1.2 已把這類檔標 `ignored`，不會走到這裡，也不會變成 `unparseable` |
| `too_large` | 超過 256 KiB（`MAX_BYTES`）；**僅是 `parse_workflow` 直接被呼叫時的防線**——引擎在 §2.1.1 已先判大小，不會走到這裡，也不會把它變成 `unparseable` |
| `too_many_lines` | 超過 5000 行 |
| `bad_utf8` | 無法以 UTF-8 解碼 |
| `tab_indent` | 縮排含 Tab |
| `bad_indent` | 縮排不一致、子節點縮排不深於父節點、序列項與映射混用 |
| `duplicate_key` | 同一映射內鍵重複（含重複的 job id） |
| `unsupported_syntax` | 錨點 `&`、別名 `*`、標籤 `!`、合併鍵 `<<`、複雜鍵 `?`、巢狀序列 `- - x`、第二個文件 `---`／`...`、多行流式集合。**錨點／別名／標籤只指「token 的第一個字元」**：鍵或值（含 `- ` 之後、流式集合元素）的第一個非空白字元為 `&`、`*`、`!` 才算（`?` 須後接空白、`<<` 須為鍵）；出現在純量**中段**、引號內、區塊純量內、註解內者一律是字面文字，不拒絕（見下段） |
| `bad_scalar` | 引號未閉合、跳脫無效 |
| `too_deep` | 巢狀深度超過 20 |
| `not_a_mapping` | 根節點不是映射 |

**純量內的 `!`、`&`、`*`（M-4）**：判定只看 token 開頭。`if: ${{ !cancelled() }}`（`!` 在 `${{` 之後，純量以 `$` 開頭）、`if: a && b`、`cron: 17 3 * * 1`、`if: x != 'a*b'`、`name: build & test` 都是合法純量，解析為 `str`、不報錯；真實資料中常見的 `${{ !cancelled() }}` 即此型，字面比對「出現 `!` 即拒絕」會把它誤判為 `unparseable`，本設計**不**那樣做。反之 `if: !cancelled()`、`key: &a x`、`- *a`（token 開頭）仍是 `unsupported_syntax`（YAML 本身也視為標籤／錨點／別名；GitHub 運算式要以 `${{ }}` 包住才合法）。

**容忍的格式變化**（全部有 fixture，§10）：`>-`／`|` 多行 `if:`；單／雙引號與無引號混用；行尾與行間註解；2／4 空格縮排；序列項縮排與鍵同層（`key:` 下 `- a` 不縮排）或再縮一層；`on` 以 `"on"` 引號寫；CRLF。

### 2.3 欄位擷取（`drift.extract_jobs`）

每個 caller job 擷取 `ref`（`uses` 的 `@` 後；整段到行尾、去引號）、`with.qmetrics-ref`、`with.runs-on`、`if`（`wfparse` 給的字串原文；此處**不折疊任何空白**，折疊只在 §2.4 N-3，且只折 ASCII 空白）、`permissions`（`dict`；`{}` 或缺）、`with` 的鍵集合。每個欄位缺或型別不符（例如 `permissions` 不是映射、`with` 不是映射）→ 該欄位為 `None`，並產生 `unparseable`（`detail.parse_code == "field_malformed"`、`detail.field`；error）；缺必要欄位不當作通過。所有擷取值在進入輸出前都經 §3.2 驗證。

### 2.4 閘門辨識（`drift_rules.analyze_gate`）

**本節是規範**：每一步的輸入、輸出與失敗去向都寫明，實作與測試只依本節，不留「由實作判斷」的空隙；任何原型或腳本都不是依據（本文件不引用任何原型）。

這**不是**運算式求值，也**不是**「辨識各種寫法再分類」：它是對範本 task `if` 的**完整定義**做精確比對。範本的 `if` 是三個以 `||` 相接的頂層子句；caller 的 `if` 正規化後切成頂層子句，其**子句集合**必須恰等於範本的三個子句（每個子句只能是下表三種形狀之一，可變部分只有角色集合與 cron 字串），否則 `gate_nonstandard`（error），不細分放寬或辨識不了。**注意：`ok` 保證的是「閘門子句與固定子句等於範本、角色集合 ⊆ 政策允許集合」，不保證 cron 字串與範本相同**（cron 槽只在 `schedule` 事件為真時生效，不放大 issue 作者閘門）；cron 偏離只由 `cron_differs`（warn）／`cron_if_mismatch`（error）揭露，`--fail-on error` 不會因 `cron_differs` 失敗；不設 `cron_allow` 時它固定出現在報告中。v1 沒有政策層的嚴重度覆寫鍵，要把 cron 偏離升為 error 需改 §3 的代碼嚴重度（屬設計變更，另案）。`has_issues_trigger` 的來源：對 caller 是該 caller 檔自己的 `on.issues` 是否存在；對範本是範本檔自己的 `on.issues`。

**範本子句表 `GATE_CLAUSES`**（`drift_rules` 內的字面常數；C-25 的 golden 測試鎖住它與 `.github/workflows/quality-report.yml` task job 的 `if` 一致）。範本 task `if` 的完整定義（合成寫法，與範本相同形狀）：

```text
(github.event_name == 'issues' && contains(fromJSON('["OWNER","MEMBER","COLLABORATOR","CONTRIBUTOR"]'), github.event.issue.author_association))
|| github.event.schedule == '41 2 * * *'
|| (github.event_name == 'workflow_dispatch' && inputs.tickets != '')
```

經 §2.4 的正規化切出的子句（外層括號已剝除）與槽：

| 子句 | 形狀（逐字；`<…>` 是槽） | 可變部分 | 常數 |
|---|---|---|---|
| `G`（issues 子句） | `github.event_name == 'issues' && contains(fromJSON('<ROLES>'), github.event.issue.author_association)` | `<ROLES>`：JSON 陣列文字，由 G-4 驗證 | `G_PREFIX` ＝ `github.event_name == 'issues' && contains(fromJSON('`；`G_SUFFIX` ＝ `'), github.event.issue.author_association)` |
| `S`（schedule 子句） | `github.event.schedule == '<CRON>'` | `<CRON>`：字集 `[0-9*/,\- ]{1,100}` | `S_PREFIX` ＝ `github.event.schedule == '` |
| `D`（dispatch 子句） | `github.event_name == 'workflow_dispatch' && inputs.tickets != ''` | 無 | `D_FIXED` ＝ 整句逐字 |

三個常數子句（`G`、`S`、`D`）都必須各出現至少一次；`D` 是與範本逐字相等的固定子句；範本自身必須通過（C-25：範本 task `if` → `ok`；不是 `ok` → exit 2 `bad_template`）。

#### 2.4.a 正規化 `normalize_if(text) -> NormResult`

`NormResult` ＝ `(n1: str | None, clauses: tuple[str, …], reason: str | None)`。全函式、純字串處理、不拋例外；`n1 is None` 時 `reason` ∈ {`unparseable_if`, `non_ascii_in_expr`, `quote_rewrite_unsafe`}，`clauses` 為空。「字串字面量」＝單引號 `'…'`（`''` 為跳脫）；字面量**內部**的字元一律原樣保留、不檢查字集；「運算式位置」＝字面量以外的所有位置。

| 步驟 | 輸入 → 輸出 | 規則 | 失敗去向 |
|---|---|---|---|
| **N-1 掃描** | 原文（§2.3 取得，未折疊）→ 片段序列（字面量／運算式交錯） | 自左而右逐字元：遇 `'` 開始字面量，讀到未成對的 `'` 為止（`''` 屬於內容）；遇 `fromJSON("` 走 N-2；其他字元在運算式位置，只允許 ASCII 空白（space、tab、`\r`、`\n`）與可見 ASCII（U+0021–U+007E） | 字面量未閉合 → `unparseable_if`；運算式位置出現任何其他字元（Unicode 空白如 U+00A0／U+3000、零寬字元、全形字元、`\x0b`／`\x0c`／NUL 等控制字元）→ `non_ascii_in_expr` |
| **N-2 雙引號 `fromJSON`** | `fromJSON(` 後緊接 `"` 的片段 → 單引號形 | 自該 `"` 起讀一個 JSON 字串字面量（`\` 後一字元一律跳過，到未跳脫的 `"` 為止），其後必須**緊接** `)`；以 JSON 解碼得字串 `X`；**只在** `X` 不含 `'` 且 `X` 本身可被 JSON 解析時才改寫成 `fromJSON('` ＋ `X` ＋ `')`。其他位置的 `"` 是普通字元（N-1 的可見 ASCII），之後只會造成 `not_exact` | 任一條件不成立（未閉合、其後不是 `)`、不是合法 JSON 字串、`X` 含 `'`、`X` 不可被 JSON 解析）→ `quote_rewrite_unsafe` |
| **N-3 空白折疊** | 片段序列 → 單一字串 | 運算式位置連續的 ASCII 空白折成一個空格；字面量原樣；最後去掉整體頭尾的空格 | — |
| **N-4 平衡檢查** | 字串 → 同一字串 | 運算式位置的 `(` `)` 必須配對（深度不得為負、結尾為 0） | 不平衡 → `unparseable_if` |
| **N-5 剝殼** | 字串 → 字串 | 反覆直到不變：(a) 整個字串被**一對互相匹配**的括號包住（第一個 `(` 的配對恰為最後一個字元）→ 去掉並去頭尾空格；(b) 字串以 `${{` 開頭、以 `}}` 結尾，且兩者之間的運算式位置沒有 `${{` 或 `}}` → 去掉外殼並去頭尾空格。迴圈結束後，運算式位置若仍有 `${{` 或 `}}`，或字串為空 | 殘留 `${{`／`}}`、字串為空 → `unparseable_if` |
| **N-6 切子句** | 字串 → 子句集合 | 工作清單：取一段，去頭尾空格，反覆剝外層括號（同 N-5(a)）；若剝完為空 → 失敗；在**運算式位置、括號深度 0** 處以 `\|\|` 切開（`\|\|\|` 切成 `\|\|` 加殘留的 `\|`）；切出多段者各自回到工作清單，只有一段者成為一個子句。（OR 的結合律、交換律、冪等，保持語意） | 任何一段為空（開頭、結尾、連續的 `\|\|`）→ `unparseable_if` |
| **N-7 結果** | 子句集合 → `NormResult` | `clauses` ＝ 去重並依字典序排序的子句；`n1` ＝ 以 ` \|\| ` 相接 | — |

`if_sha256` ＝ `n1` 的 UTF-8 sha256；`n1 is None` 時改用 §2.3 的原文，使任何情況都有可被摘要豁免的指紋（兩種來源不會互相碰撞：`n1` 重新正規化必得自身、不為 `None`，所以 `n1 is None` 的原文不可能等於任何 `n1`）。`normalize_if` 冪等（`N1(N1(x)) == N1(x)`）。

#### 2.4.b 判定 `analyze_gate(if_text, has_issues_trigger, roles_allowed)`

輸入 `roles_allowed` ＝ 政策 `gate_roles_allowed`（`null` 時為四個正式角色；§4.2 保證其為四個正式角色名 `OWNER`／`MEMBER`／`COLLABORATOR`／`CONTRIBUTOR` 的非空子集）；令 `A` ＝ `roles_allowed`，`core` ＝ `{OWNER, MEMBER, COLLABORATOR} ∩ A`。輸出 `{state, reason, roles, if_sha256, extra?, missing?, crons}`。

| 步驟 | 條件 → 輸出 | 失敗去向 |
|---|---|---|
| **G-1** | `has_issues_trigger` 為假 → `state = "no_issues"`（不分析 `if`；後續只可能出現 `issue_trigger_missing`，§3） | — |
| **G-2** | `if` 缺 → `state = "missing"` | — |
| **G-3** | `normalize_if` 的 `n1 is None` → `state = "nonstandard"`，`reason` ＝ 該函式的 `reason`，`roles = null` | — |
| **G-4 逐子句比對** | 對 `clauses` 的每個子句，依序試：(i) 恰等於 `D_FIXED` → 記 `D`；(ii) 以 `S_PREFIX` 開頭、以 `'` 結尾，且兩者之間的 `<CRON>` 長 1–100、每個字元屬 `[0-9*/,\- ]` → 記 `S`，並把 `<CRON>` 加入 `crons`；(iii) 長度大於 `G_PREFIX`＋`G_SUFFIX`、以 `G_PREFIX` 開頭並以 `G_SUFFIX` 結尾 → 記 `G`，中間文字 `M` 留待 G-6；(iv) 以上皆非 → 結束 | (iv) → `nonstandard`／`not_exact` |
| **G-5 集合檢查** | 三種子句都至少一個（`D`、`S`、`G`），且 `G` 子句恰一個（兩個內容不同的 `G` 即兩個不同的角色槽，視為不同形狀）| 缺任一種、或 `G` 不只一個 → `nonstandard`／`not_exact` |
| **G-6 角色擷取** | `M` → 角色集合 `S`。**只**接受「恰好一個 `contains(fromJSON('<JSON 陣列>'), github.event.issue.author_association)` 形狀」：`M` 含 `'` 者（表示子句內有第二個字面量，或 `''` 跳脫）→ `not_exact`；否則以 JSON 解析 `M`（失敗或結果不是陣列 → `roles_unparseable`）；每個元素必須是字串且**逐字（大小寫敏感）**屬於 `{OWNER, MEMBER, COLLABORATOR, CONTRIBUTOR}`，陣列不得為空，否則 `roles_invalid`（`NONE`、小寫、縮寫、空字串、非字串、空陣列皆然）；`S` ＝ 元素去重後的集合。**不得以正則掃原文取角色**；以 JSON 解碼後的值為準（`"OWNER"` 解碼為 `OWNER`，與 GitHub 的解碼一致） | `nonstandard`／`not_exact`、`roles_unparseable`、`roles_invalid`；`roles = null` |
| **G-7 角色比較** | `S ⊄ A` → `nonstandard`／`roles_extra`，`extra = sorted(S − A)`；`core ⊄ S` → `nonstandard`／`roles_missing`，`missing = sorted(core − S)`；否則 `state = "ok"`。兩種 `nonstandard` 的 `roles = sorted(S)`；`ok` 的 `roles = sorted(S)`。`S` 只少了非核心角色（例如 `CONTRIBUTOR`）仍是 `ok`：閘門只收窄、不放寬；差異由 `jobs[].gate.roles` 與 `if_differs`（info）揭露 | — |
| **G-8 範本自檢** | 範本同 kind job 的 `state` 必為 `ok`（以 `roles_allowed ＝ null` 判），否則 exit 2 `bad_template`（只對有 `uses` 範本 job 且該 kind 要求閘門者：目前只有 `task`；範本 `code` job 的 `state` 為 `no_issues` 屬正常，不要求）| exit 2 `bad_template` |
| **G-9 對應代碼**（§3） | `missing` → `gate_missing`；`nonstandard` → `gate_nonstandard`（**嚴重度一律 error**，`reason` 只是診斷）；`no_issues` 且範本同 kind 為 `ok` → `issue_trigger_missing`；範本同 kind 也非 `ok` → 不適用，不報。`cron_if_mismatch`（§3）取 `clauses` 中符合 `S` 形狀者的 `<CRON>`（`n1 is None` 時不檢查） | — |

**多個 `S` 子句**（不同 cron）全部通過 G-4，因為 `S` 子句在 `issues` 事件上為假（`github.event.schedule` 為空），不影響閘門；每個 cron 另由 `cron_if_mismatch` 逐一檢查。**多個內容相同的子句**在 N-7 去重，視為一個。

**政策只收窄**：`A` 最多是四個正式角色（§4.2 `bad_policy`），而 G-6 已把 `S` 限制在四個正式角色內，所以 `ok` 的角色集合不可能含 `NONE` 或任何其他角色；`gate_roles_allowed` 只能讓 `roles_extra` 變多（收緊要求），不能讓任何角色「變成合法」。要接受非範本寫法只有 `if_digests`（§2.4.2，留痕）。

**誤報代價**（不是放寬）：語意與範本相同但形狀不同者仍是 `gate_nonstandard`，例如 `contains` 引數換序、子句內多餘括號（`(A && B)` 的內層括號）、外層加 `always() &&`、`github.event_name == "issues"` 的雙引號形；以逐 repo 的 `if_digests` 吸收。子句順序、子句外括號、`&&`／`||` 的優先序省括號寫法、整體 `${{ }}` 外殼、角色順序與重複都**不是**誤報（正規化已處理）。**空白只做「相鄰 ASCII 空白折成一個空格」（N-3），不刪除**：同一語意但空白位置與範本不同者（例如 `,` 後無空白、`(` 後多一個空白、`==`／`!=` 兩側無空白、`)` 前多一個空白）屬 `not_exact`（fail-closed；以 `if_digests` 吸收，或直接照範本寫）；子句外層的空白與換行（含 `>-` 折行）因 N-3 末段與 N-6 對每個子句的頭尾 strip 而不影響結果。

**變形表**（全合成；`T(R, c)` ＝ 範本三子句以角色集合 `R`、cron `c`（預設 `41 2 * * *`）代入；`R4` ＝ 四個正式角色；`G`、`S`、`D` ＝ 上表三種子句；「對應」是審查報告 rev139f／rev139g 的重現編號；每列恰一個確定結果，C-10 以表驅動測試逐列驗證）：

| # | `if` | 對應 | 結果 |
|---|---|---|---|
| 1 | `T(R4)`（單行、`>-` 折行、任意多餘空白皆同）——**範本本身** | R-2 | `ok` |
| 2 | `(T(R4))`、`${{ T(R4) }}`、`${{ (T(R4)) }}`、`((T(R4)))` | — | `ok`（N-5 剝殼） |
| 3 | 三子句順序互換；各子句外多層括號；`G`、`D` 不加括號寫法（`&&` 優先序） | — | `ok` |
| 4 | `T(R4, 17 3 * * 1)`；或再多一個 `S` 子句（另一個 cron） | — | `ok` |
| 5 | 角色清單換序、重複（`["CONTRIBUTOR","OWNER","OWNER","MEMBER","COLLABORATOR"]`）；元素寫成 JSON 跳脫（`"\u004fWNER"`，解碼為 `OWNER`） | — | `ok` |
| 6 | 角色清單寫成 `fromJSON("[\"CONTRIBUTOR\",\"OWNER\",\"MEMBER\",\"COLLABORATOR\",\"OWNER\"]")`（雙引號；內容可解析、不含 `'`） | rev139f V5、rev139g #06 | `ok`（N-2 改寫；GitHub 多半拒絕此原文，fail-closed，§2.4.1(2)） |
| 7 | `T({OWNER, MEMBER, COLLABORATOR})`（少 `CONTRIBUTOR`） | — | `ok`（收窄；`if_differs` info） |
| 8 | `T({MEMBER, COLLABORATOR, CONTRIBUTOR})`（少 `OWNER`） | — | `gate_nonstandard`／`roles_missing` |
| 9 | 政策 `gate_roles_allowed = [OWNER, MEMBER]`，caller 為 `T(R4)` | — | `gate_nonstandard`／`roles_extra`（`extra` ＝ `COLLABORATOR`、`CONTRIBUTOR`） |
| 10 | 角色清單 `R4 ∪ {"NONE"}`（單引號或雙引號寫法）；`"NONE"` 取代 `CONTRIBUTOR` | R-1（rev139g #11、#13） | `gate_nonstandard`／`roles_invalid` |
| 11 | 角色清單 `R4 ∪ {"none"}`（小寫）；`" none"`；`"NONE1"`；`"NONE"`；`"FIRST_TIME_CONTRIBUTOR"`；`""`；`1`；`null`；`[["NONE"],…]`；`[]` | R-1（rev139g #12、#14–#16） | `gate_nonstandard`／`roles_invalid` |
| 12 | 角色清單不是 JSON（`[CONTRIBUTOR]`）；或是物件 `{"a":1}` | R-1 | `gate_nonstandard`／`roles_unparseable` |
| 13 | 同一子句內兩個 `contains(…)`（`G && contains(fromJSON('["NONE"]'), …)`）；另一個內容不同的 `G` 子句（`OR` 併上） | — | `gate_nonstandard`／`not_exact` |
| 14 | 缺 `D`；缺 `S`；只有 `G`；`D` 的 `!=` 改 `==`；`D` 去掉 `inputs.tickets` 條件 | R-2 | `gate_nonstandard`／`not_exact` |
| 15 | `T(R4) \|\| github.event_name == 'push'` | rev139f 附加類（V1、V4、V7–V9、V11、V14、V17、V19） | `gate_nonstandard`／`not_exact` |
| 16 | `T(R4) \|\| github.event.actor != ''` | 同上 | `gate_nonstandard`／`not_exact` |
| 17 | `T(R4) && github.event.issue.title != ''` | 同上 | `gate_nonstandard`／`not_exact` |
| 18 | `always() && T(R4)`；`!(T(R4))`；三子句改以 `&&` 相接；`event_name != 'issues'` | 同上 | `gate_nonstandard`／`not_exact` |
| 19 | `github.event_name == 'issues' && (author_association == 'OWNER' \|\| author_association == 'NONE')` 併上 `S`、`D` | rev139f X1 | `gate_nonstandard`／`not_exact` |
| 20 | `github.event_name == 'issues' && (author_association != 'OWNER' \|\| github.event.issue.title == 'x')` 併上 `S`、`D` | rev139f X2 | `gate_nonstandard`／`not_exact` |
| 21 | 單獨 `github.event_name == 'issues' && author_association != 'OWNER'`；單獨 `author_association == 'NONE'` | rev139f X4、X5 | `gate_nonstandard`／`not_exact` |
| 22 | `(G \|\| github.event_name == 'push') \|\| S \|\| D`；`(G \|\| true) \|\| S \|\| D`（括號內的 `\|\|` 被 N-6 攤平，多出的子句不是三種形狀） | — | `gate_nonstandard`／`not_exact` |
| 23 | `G \|\| 'a\|\|b' == 'a\|\|b' \|\| S \|\| D`（字面量內的 `\|\|` 不切；多出的子句） | rev139g #38 | `gate_nonstandard`／`not_exact` |
| 24 | `contains` 引數換序；`'issues'` 寫成 `'iss''ues'`；`"issues"` 雙引號 | rev139f V14、rev139g #30、#39 | `gate_nonstandard`／`not_exact` |
| 25 | `<CRON>` 含字集外字元（`41 2 * * a`）；超過 100 字元 | — | `gate_nonstandard`／`not_exact` |
| 26 | NBSP（U+00A0）、全形空白（U+3000）、零寬空格（U+200B）、`\x0b`、NUL 代替運算式位置的空白；全形括號 `（…）` | R-4（rev139g #24–#27） | `gate_nonstandard`／`non_ascii_in_expr` |
| 27 | 字面量內的 NBSP（`'iss<NBSP>ues'`） | R-4 | `gate_nonstandard`／`not_exact`（字面量原樣保留，與範本不同） |
| 28 | `fromJSON("[\"O'X\"]")`（解碼後含 `'`）；`fromJSON("[OWNER]")`（內容不可解析）；`fromJSON("[\"OWNER\"]`（未閉合）；`fromJSON("[\"OWNER\"]" )`（其後不是 `)`） | R-5 | `gate_nonstandard`／`quote_rewrite_unsafe` |
| 29 | `${{ T(R4)`；`T(R4) }}`；括號不成對（多 `(` 或多 `)`）；引號未閉合；`${{ G }} \|\| ${{ S }} \|\| ${{ D }}`（並列的 `${{ }}`） | rev139g #23 | `gate_nonstandard`／`unparseable_if` |
| 30 | 空字串；`${{ }}`；尾端或連續的 `\|\|`（`T(R4) \|\|`、`G \|\| \|\| S \|\| D`） | — | `gate_nonstandard`／`unparseable_if` |
| 31 | `has_issues_trigger` 為假（任意 `if`）；有 `on.issues` 而 `if` 缺 | — | `no_issues`；`missing` |

政策列（`gate_roles_allowed`，§4.2；非 `analyze_gate` 的輸入，是 `load_policy` 的驗證）：`null` → 接受；`["NONE"]`、`[]`、`R4 ∪ {"NONE"}`、`["owner"]`、`"OWNER"`（非陣列）、`[1]`、`["FIRST_TIME_CONTRIBUTOR"]` → exit 2 `bad_policy`；`["OWNER","MEMBER","COLLABORATOR"]`、`["OWNER"]` → 接受。

### 2.4.1 為什麼不能再被變形繞過（論證）

1. **接受集合是有限的參數族，不是文法。** `ok` 的唯一路徑：`clauses` 的每個子句都恰屬 §2.4 表的 `G`／`S`／`D` 三種形狀之一（G-4 逐子句、全字串比對，不掃描局部），三種都出現、`G` 只有一個（G-5），且 `S ⊆ A ⊆` 四個正式角色（G-6、G-7）。能通過的文字只有「範本三子句，把角色集合與 cron 代入」的 OR（子句可重複、換序、加括號）。`S` 子句在 issues 事件上為假（`github.event.schedule` 為空），`D` 是逐字固定的子句，不在 issues 事件上為真；沒有任何「把某個寫法判成安全」的分類器可被誤導，新變形只可能落在 `gate_nonstandard`。
2. **正規化只做保持語意的改寫**（以下以「GitHub 運算式的空白不具語意」為前提；推論，未在 GitHub 實機驗證）：ASCII 空白折疊（字面量內不動）；整體與子句外層的一對匹配括號；整體 `${{ }}` 外殼（GitHub 對 `if` 本來就自動包 `${{ }}`）；`||` 的攤平、排序與去重（OR 的結合律、交換律、冪等）。**唯一不保持語意的是 N-2（雙引號 `fromJSON` 改單引號）**：雙引號字串在 GitHub 運算式不是合法字串字面值，原文會令 workflow 無法通過驗證（推論，未驗），所以改寫後被判 `ok` 的原文在 GitHub 上是載入失敗（fail-closed，不會多放行任何 issue 事件）；改寫只在「內容可被 JSON 解析且不含 `'`」時才做，否則回報 `quote_rewrite_unsafe`，不讓改寫碰到任何非預期形狀。殘餘：摘要綁的是改寫後的 `N1`，所以為該 `N1` 核可的摘要也會命中其雙引號原文，該原文在 GitHub 上無效，不構成放寬。**運算式位置只允許 ASCII 空白與可見 ASCII**（N-1）：任何 Unicode 空白、零寬或全形字元都不被當作空白折疊，因此「摘要綁定的 `N1` 文字」與「GitHub 實際讀到的文字」之間沒有被我方折疊掉的字元差異。字面量內部的字元從不改動，所以 `'a  b'` 與 `'a b'` 不會被合併。
3. **角色以 JSON 解碼後的集合比較，且只接受四個正式角色名。** `S` 取自 `json.loads` 的結果，不是原文掃描（G-6）；元素必須逐字（大小寫敏感）屬於四個正式角色名，所以 `NONE`、`FIRST_TIME_CONTRIBUTOR`、小寫、前後空白、`\u` 跳脫解碼後的其他值、非字串元素、巢狀陣列都是 `roles_invalid`；GitHub 若以不分大小寫方式比較字串，也**不可能**因此放寬，因為所有元素都已是大寫的正式角色名。少角色只在缺核心角色時是 error，其餘是收窄的 `ok`。
4. **政策只能收窄（R-3）。** `gate_roles_allowed` 必須是四個正式角色名的非空子集（§4.2，違者 `bad_policy`），所以 caller 的角色集合 `S ⊆ A ⊆` 四個正式角色：`ok` 不可能含 `NONE`；`A` 只能把更多 caller 判成 `roles_extra`。放寬只能走 `if_digests`，且不可沉默（§2.4.2）。
5. **範本與政策是被信任的輸入，且各自被鎖住。** 常數由 C-25 的 golden 測試與 repo 內範本逐字對齊（範本 `if` 的三個子句與 `GATE_CLAUSES` 一致；範本自身判 `ok`）；`gate_roles_allowed` 與 `if_digests` 是營運面政策檔（與 waiver 同信任等級）。
6. **殘餘面（誠實列出，不是這一節能解的）：** (a) `wfparse` 讀到的 `if` 與 GitHub 實際讀到的是否相同（YAML 解析差異）——以 C-1 的 oracle 對照與「超出子集即拒絕」控制；(b) 閘門之外的其他防線（`on.issues.types`、job 層 `permissions`）不在本節範圍（permissions 由 `permissions_drift` 管）；(c) 範本本身若被改錯，工具會忠實地以錯的範本為準——golden 測試使「改範本」與「改常數」必須在同一個 PR 內一起出現並經審查；(d) 空白不具語意、雙引號載入失敗兩點為推論，未在 GitHub 實機驗證。

### 2.4.2 唯一的豁免機制：`if_digests`

合理的客製（例如某 repo 刻意多一個 `push` 子句）要被接受，只有一條路：政策 `repos.<name>.if_digests` 逐筆列出**該 `if` 的 `N1` 的 sha256**（取自報告 `detail.if_sha256`）與理由。符合者的 `gate_nonstandard`（任何 `reason`，包含 `roles_extra`）`waived: true`、`waiver_reason` ＝ 該筆理由，不計入漂移與 exit code；`gate_missing` 不可被豁免（沒有文字可綁定）。

**這個機制為何不是後門（檢驗結果：論證成立，但有四個條件缺一不可）：**

1. 摘要綁定**精確文字**：同 repo 的 `if` 只要改一個字元（`N1` 不同）就不再命中，立即重新報 error。這是人工逐案核准，不是工具對「某類寫法」背書。
2. **正規化的等價類必須保持語意**，否則核准一個寫法等於核准另一個：§2.4.1(2) 已逐步檢查；引號內不折疊正是為此。
3. **只能逐 repo 列**：`defaults.if_digests` 必須為空（非空 → `bad_policy`），避免某 repo 的核可外溢到所有 repo。
4. **不可沉默**：每筆豁免出現在 `findings`（`waived: true`）、計入 `summary.waived`，並逐筆列在 `summary.waived_digests`（`{repo, file, job, if_sha256, reason}`，依 repo／file／job 排序）；Markdown 報告另列一節。

**發現的漏洞與取捨（請 PM 決定）：** (i) 每筆摘要必須帶 `reason`（本設計把 `if_digests` 由純 hex 清單改為 `[{sha256, reason}]`，與 D6「覆寫必須附理由」一致；純清單會讓人貼了摘要卻沒有人記得為什麼）——這是我的新增，列為判斷點；(ii) 摘要沒有到期日（與 §11 #8 同取捨，v1 不做）；未被任何 job 用到的「孤兒摘要」不會被偵測，留待營運面清理；(iii) 摘要綁文字不綁 `file`／`job`：同 repo 內相同文字的另一個檔也會被豁免，但文字即完整語意（閘門只看 `if`），故可接受；(iv) 核可者若只看摘要而不讀原文，等於盲簽——`detail.if_sha256` 旁的原文不會寫進報告（§3.2 禁止），營運面應在私有位置對照快照原文核可。

---

## 3. 漂移類別與嚴重度

嚴重度：`error`（要修）、`warn`（要看）、`info`（事實揭露，不計入漂移）。每個 finding 結構：`{code, severity, file, job, detail, waived, waiver_reason}`；`file`／`job` 不適用時為 `null`；`detail` 只含 §3.2 允許的鍵與值。

代碼共 **20** 個（契約共 C-1～C-34；兩者不是同一個數字）。同一代碼可含多個 `detail.reason`；嚴重度若依 reason 不同，於表中寫明。

| 代碼 | 嚴重度 | 判定 |
|---|---|---|
| `read_failed` | error（不計入漂移，計入 `incomplete`） | repo 層級：列目錄、取檔或確認 repo 失敗（`detail.reason` 見 §5.5）；該 repo 其餘檢查略過 |
| `file_skipped` | info（不計入漂移） | 檔案超過 `MAX_BYTES`／`--max-bytes`（`detail.reason == "too_large"`），未取或未讀，`role: "unknown"`（§2.1.1） |
| `no_caller` | error | 無任何檔含 MCQ 引用，而 `expected_jobs` 非空 |
| `unparseable` | error | 含 MCQ 引用的檔超出子集或壞檔（`detail.parse_code` 為 §2.2 的代碼，如 `duplicate_key`、`unsupported_syntax`；`empty_file` 與 `too_large` 不會由引擎路徑產生，§2.1、§2.2），或 job 欄位型別不符／值不合 §3.2（`parse_code == "field_malformed"`，附 `field`） |
| `unknown_entry` | warn | `uses:` 指向 MCQ 但不是已知入口檔名 |
| `unknown_with_key` | error | job 的 `with` 鍵不在範本 reusable 的 `on.workflow_call.inputs` 集合內（§3.3）；拼錯的鍵會被 GitHub 靜默忽略，使設定（例如 runner）實際不生效 |
| `legacy_entry` | error | 有 `kind == legacy` 的 job（`quality.yml` 且沒有 `with.qmetrics-ref`，見 165 D-1）；若政策 `legacy: "allow"` 降為 info |
| `job_shape` | error（`missing`）／warn（`unexpected`） | `detail.missing` 列 `expected_jobs` 中沒有任何 job 的 kind；`detail.unexpected` 列政策沒預期的 kind（例如只收 task 的 repo 出現 code job；legacy 不算，由 `legacy_entry` 管）。兩者各一筆 finding |
| `pin_invalid` | error（`uses_not_sha`、`qmetrics_missing`、`ref_mismatch`）／warn（`qmetrics_not_sha`） | `detail.reason`：`uses_not_sha`＝`uses` 的 ref 不是 40 碼小寫 hex（浮動 ref、tag、短 SHA、空）；`qmetrics_missing`＝缺 `with.qmetrics-ref`（reusable 必填、無預設）；`qmetrics_not_sha`＝`qmetrics-ref` 非 40 碼 hex（docs 允許 tag，故 warn）；`ref_mismatch`＝兩者皆 40 碼 SHA 而不相等（periodic §8：要同版）。一邊不是 SHA 時不判 `ref_mismatch` |
| `pin_split` | warn | 同 repo 內，`pin_groups` 的同一組 kind 的 `uses` ref 不相同；`detail.refs` 列各 job 的 ref |
| `pin_not_allowed` | error | 政策 `allowed_pins` 非空，且某 job 的 ref 不在其中 |
| `pin_stale` | warn（`behind`、`ahead_of_latest`）／error（`not_ancestor`）／info（`unknown`） | 快照層（§3.1）：`behind`＝ref 落後最新 ref 超過 `max_behind`；`not_ancestor`＝compare 顯示 pin 與最新 ref 分岔（`diverged`）或 `unknown_pin`（compare 404／422）；**`ahead_of_latest`（warn）＝compare 為 `behind`，即 pin 比 `--latest-ref` 還新（pin 含有最新 ref 之後的 commit）**，通常是 `--latest-ref` 傳得太舊，不是該 repo 的錯，但工具無法據此判斷落後與否，故 warn 請人看；`unknown`＝快照沒有該 ref 的 compare 資料（`unavailable`、離線手寫快照缺） |
| `gate_missing` | error | task job 在 caller 有 `on.issues` 時**沒有 `if`**（§2.4 G-2）；政策 `gate.mode == "not_required"` 時降為 info；不可被摘要豁免 |
| `gate_nonstandard` | error（一律；`not_required` 時降為 info） | task job 的閘門 `state == nonstandard`（§2.4）：`if` 正規化後的子句集合不等於範本三子句。`detail.reason` ∈ `not_exact`（形狀不同：括號內 `\|\|`、`!=`、追加 `&&`／`\|\|`、單獨子句、缺子句、多出的子句、換序的 `contains`…）、`roles_unparseable`（角色清單不是 JSON 陣列）、`roles_invalid`（元素不是四個正式角色名之一：`NONE`、小寫、縮寫、空字串、非字串；或空陣列）、`roles_extra`（角色超出政策允許集合 `A`；`A` 只能是四個正式角色的子集，所以只有政策收窄時才會出現）、`roles_missing`（缺核心角色 `OWNER`／`MEMBER`／`COLLABORATOR`）、`unparseable_if`（括號、引號、`${{`／`}}` 不平衡或有空子句）、`non_ascii_in_expr`（運算式位置有 ASCII 空白與可見 ASCII 以外的字元）、`quote_rewrite_unsafe`（雙引號 `fromJSON` 不符改寫條件）；**`reason` 只是診斷，嚴重度與是否 exit 4 都不看它**（`--fail-on error` 會因它失敗）。唯一豁免是政策 `repos.<name>.if_digests`（§2.4.2）或一般 waiver |
| `issue_trigger_missing` | error | 範本同 kind job 有 issues 觸發與閘門（`state == ok`），而 caller 的該 job 是 `no_issues`（`detail.reason` 只有 `no_on_issues`＝caller 檔無 `on.issues`；有 `on.issues` 但 `if` 不是範本閘門者歸 `gate_nonstandard`，不在此重複報）；政策 `gate.mode == "not_required"` 時降為 info |
| `if_differs` | info | `if` 與範本同 kind 的 `if` 正規化後不同（事實揭露）。**抑制**（同一 job 已有更具體的說明就不重複）：該 job 的閘門分析結果會產生 `gate_missing`、`gate_nonstandard` 或 `issue_trigger_missing` 任一者時不報（以規則的原始判定為準，不論之後被降級、waived 或被摘要豁免）；兩邊 `if` 皆缺時不報。範本同 kind 沒有 `if` 或 caller 無同 kind 範本（`legacy`）→ 不適用 |
| `cron_differs` | warn | `on.schedule` 的 cron 集合與範本不同，且不在政策 `cron_allow`（每個 cron 字串逐一判） |
| `cron_if_mismatch` | error | job `if` 正規化後的頂層子句中，形如 `github.event.schedule == '<X>'`（§2.4 的 `S` 形狀）者，其 `<X>` 不在 `on.schedule` 中（`n1 is None` 時不檢查）（periodic §6：逐字相同，否則排程時 job 被跳過） |
| `runs_on_differs` | warn | `with.runs-on` 與範本（缺＝`ubuntu-latest`）不同，且不在政策 `runs_on` 白名單（比對前去除外層空白與引號差異） |
| `permissions_drift` | error（`excess`、`missing`）／warn（`toplevel`） | `detail.reason`：`excess`＝job `permissions` 有範本沒有的鍵、或任何 `write`／`read-all`／`write-all`；`missing`＝缺範本同 kind 所需的 `read` 鍵（呼叫端授權不足，reusable workflow 啟動即失敗）；`toplevel`＝頂層 `permissions` 不是空映射（範本為 `{}`）；**適用所有解析成功、`role` 為 `caller` 或 `legacy` 的檔（含只有舊入口 job 的檔，L-8）**，`file` 為該檔、`job` 為 `null`；job 層的 `excess`／`missing` 只看有範本的 kind（`legacy` job 不檢查） |

「同 kind 的範本 job」：以範本檔的 `code`／`task` job 為準（範本即 `quality-report.yml` 的最新版）；`legacy` 沒有範本，只報 `legacy_entry`；`quality` 的範本事實是引擎常數 `QUALITY_TEMPLATE`（165 D-4）。`legacy` 仍只報 `legacy_entry`（含 `unparseable`／`pin_invalid`、檔級 `permissions_drift(toplevel)` 等與範本 job 無關的檢查）。

**合併前後對照**（M10）：`pin_not_full_sha`＋`qmetrics_ref_not_sha`＋`input_missing`＋`ref_mismatch` → `pin_invalid`；`job_missing`＋`job_unexpected` → `job_shape`；`pin_behind`＋`pin_not_ancestor`＋`behind_unknown` → `pin_stale`；`permissions_excess`＋`permissions_missing`＋`permissions_toplevel` → `permissions_drift`；`field_malformed` → `unparseable`；新增 `gate_nonstandard`（第四輪起取代先前草稿的三個閘門代碼，見審查回應表）、`issue_trigger_missing`、`unknown_with_key`、`file_skipped`。合併後嚴重度**保持原值**（以 reason 分），沒有放寬或收緊任何一種判定。

### 3.1 落後計數（`pin_stale`）

最新 ref：讀取層 `--latest-ref`（tag 或 40 碼 SHA）→ 解析成 40 碼 SHA，寫入快照 `latest.ref`；`latest.name` 為 tag 名或 `null`。

- 由來：`gh api repos/<mcq_repo>/compare/<pin>...<latest> --jq '{status,ahead_by,behind_by}'`，每個**不同**的 40 碼 pin 一次（也含 `qmetrics-ref`），**至多 30 個**（`MAX_COMPARE`；超過者不 compare、記 `unavailable`、`run.json` 記數量）。`behind = ahead_by`（最新比 pin 多出的 commit 數）。**compare 的 `status` 語意**（base＝pin、head＝latest）：`identical` → `ok`、0；`ahead`（latest 在 pin 之後）→ `ok`、`behind_by = ahead_by`；`diverged` → `not_ancestor`；**`behind`（latest 落在 pin 之前，即 pin 較新）→ `ahead_of_latest`**（`behind_by` 記 0）；404／422 → `unknown_pin`。
- 取捨：不用「每 repo 一次」，因為 pin 的種類遠少於 repo 數；結果以 pin 為鍵存入 `snapshot.behind`，離線引擎零連網。
- 不選純離線 `--behind` 資料檔：需要人先算，易與快照不同步；但**離線 `mcq-report drift` 仍可手寫快照**（含 `behind`）供測試，§4.1。
- `max_behind` 預設 50，**整數**（commit 數）。這是個「別落太遠」的粗閾值，不是版本政策；預設值待決（§11）。per-kind 的 `max_behind`（code／task 分開）在 v1 **不做**（無實際需求；schema 已拒絕物件值，日後可無破壞擴充）。

### 3.2 輸出欄位驗證（M1）與 `detail` 允許值

**原則**：任何來自 caller 的字串在寫入輸出（JSON、Markdown、stderr）前，都必須通過下表驗證；不符一律寫成 `"<invalid>"` 並產生一筆 `unparseable`（`parse_code: "field_malformed"`、`field` 為下表的欄位名）。驗證在**引擎集中做**（`drift.sanitize`），不在各規則內，規則作者無法繞過。`detail` 只保留下方列出的鍵；其他鍵被丟棄（內部錯誤，C-28 以測試斷言）。

| 欄位 | 合法值（長度上限） |
|---|---|
| `repo` | `OWNER/REPO`（沿用 `repos.check_repo` 規則） |
| 檔名 `file` | `^[A-Za-z0-9._-]{1,100}\.ya?ml$`，不以 `.` 開頭 |
| job id | `^[A-Za-z0-9_-]{1,64}$` |
| ref（`uses_ref`、`qmetrics_ref`、`refs.*`、`ref`） | 40 碼小寫 hex 原樣；否則 `^[A-Za-z0-9._/-]{1,64}$` 原樣（tag／短 SHA 是版本資訊，非祕密）；其餘 `"<invalid>"` |
| `jobs[].permissions` | 鍵 `^[a-z-]{1,32}$`，值 ∈ {`read`,`write`,`none`,`read-all`,`write-all`}；至多 12 鍵；不符的鍵值對整個換成 `"<invalid>"` |
| `jobs[].runs_on`、`runs_on`、`template_runs_on` | 單一標籤 `^[A-Za-z0-9._:/-]{1,64}$`，或 JSON 標籤陣列（至多 8 個、每個 `^[A-Za-z0-9._-]{1,32}$`）；`${{ … }}` 等運算式 → `"<invalid>"` |
| `schedule[]`、`cron` | `^[0-9*/,\- ]{1,100}$`；至多 8 筆 |
| `gate.roles`、`missing`、`extra`（角色） | `^[A-Z_]{1,32}$`；至多 10 個 |
| `unknown_entry.entry` | 檔名規則（只回寫入口檔名，**不回寫 `uses` 全文與 ref**） |
| `unknown_with_key.key`、`job_shape.*`、kind | key `^[A-Za-z0-9_-]{1,64}$`；kind ∈ {`code`,`task`,`legacy`,`quality`}（165 D-3） |
| `sha256`、`if_sha256`、`template_if_sha256` | `^[0-9a-f]{64}$` |
| 整數（`line`、`size`、`behind_by`、`max_behind`） | 0 ≤ n ≤ 10⁹ |

**`detail` 的允許鍵（每代碼）**：

| 代碼 | 鍵 → 值 |
|---|---|
| `read_failed` | `reason` ∈ §5.5 清單 |
| `file_skipped` | `reason` = `too_large`；`size` |
| `no_caller`、`legacy_entry`、`gate_missing` | （空） |
| `gate_nonstandard` | `reason` ∈ {`not_exact`,`roles_unparseable`,`roles_invalid`,`roles_extra`,`roles_missing`,`unparseable_if`,`non_ascii_in_expr`,`quote_rewrite_unsafe`}；`if_sha256`；`roles`（角色清單；僅 `roles_extra`／`roles_missing`）；`extra`（僅 `roles_extra`）；`missing`（僅 `roles_missing`） |
| `unparseable` | `parse_code` ∈ §2.2 代碼（引擎路徑不產生 `empty_file`、`too_large`）∪ {`field_malformed`}；`line`；`field` ∈ {`on`,`schedule`,`permissions`,`runs_on`,`with`,`if`,`uses`} |
| `unknown_entry` | `entry` |
| `unknown_with_key` | `key` |
| `job_shape` | `missing`／`unexpected`（kind 清單，擇一） |
| `pin_invalid` | `reason` ∈ {`uses_not_sha`,`qmetrics_missing`,`qmetrics_not_sha`,`ref_mismatch`}；`uses_ref`、`qmetrics_ref` |
| `pin_split` | `refs`：`{job id: ref}` |
| `pin_not_allowed` | `ref` |
| `pin_stale` | `reason` ∈ {`behind`,`not_ancestor`,`ahead_of_latest`,`unknown`}；`ref`；`behind_by`；`max_behind` |
| `if_differs` | `if_sha256`、`template_if_sha256` |
| `issue_trigger_missing` | `reason` = `no_on_issues` |
| `cron_differs`、`cron_if_mismatch` | `cron` |
| `runs_on_differs` | `runs_on`、`template_runs_on` |
| `permissions_drift` | `reason` ∈ {`excess`,`missing`,`toplevel`}；`keys`（鍵清單）；`values`（值清單） |

### 3.3 `with` 鍵檢查（`unknown_with_key`）

範本 reusable（`code-quality-report.yml`、`task-quality-report.yml`，取自最新 ref，與範本 caller 一併進快照 `template/`）的 `on.workflow_call.inputs` 鍵集合為該 kind 的**合法 `with` 鍵**。caller job 的任何 `with` 鍵不在集合內 → `unknown_with_key`（error，每個壞鍵一筆）。`legacy` 沒有範本 reusable，不檢查；`quality` 的合法鍵是引擎常數 `QUALITY_TEMPLATE`（165 D-4，由 C-10 鎖到 repo 內 `quality.yml`）。reusable 解析不了（`wfparse` 拒絕）→ exit 2 `bad_template`；這由 MCQ 自己的 CI 鎖住（C-25 同時以 `wfparse` 解析 repo 內兩個真實 reusable workflow）。

---

## 4. 輸入／輸出介面

### 4.1 離線：`mcq-report drift`

```text
mcq-report drift \
  --snapshot <dir> \
  --policy <policy.json> \
  --out <drift.json> \
  [--md <drift.md>] \
  [--template <quality-report.yml>] \
  [--fail-on warn|error]
```

| 參數 | 必填 | 預設 | 說明 |
|---|---|---|---|
| `--snapshot` | 是 | — | 快照目錄（§4.3） |
| `--policy` | 是 | — | 政策檔（§4.2）。不提供預設政策，避免隱含營運決定 |
| `--out` | 是 | — | 輸出 `mcq-caller-drift` JSON |
| `--md` | 否 | — | Markdown 報告 |
| `--template` | 否 | 快照內的 `template/quality-report.yml` | 覆寫範本 caller 檔（可用本地 checkout 的範本；範本 reusable 仍取快照內的） |
| `--fail-on` | 否 | `warn` | 達到此嚴重度（含以上、未豁免）算漂移 → exit 4 |

不讀系統時鐘；輸出不含時間戳；同輸入位元組相同。

**輸出位置（H-C）**：`--out` 與 `--md`（離線、無論有無 `--work`）在寫任何檔之前，以 `mcqreport.private_path.private_location` 檢查：解析 symlink 後，路徑本身或任一上層有 `.git`（目錄或檔案）→ exit 2 `private_in_repo`，**兩個輸出檔都不寫**（與其他參數驗證同階段；其中一個在樹內即整體拒絕）；尚不存在的路徑以最近的既有上層判定。報告含私有 repo 名稱與版本分布（§5.4），所以離線輸出也不得落在 git 樹內。v1 **不提供** `--allow-in-repo` 之類逃生口。**實作位置（我的決定）**：`private_location` 自 `mcqweekly.safety` **搬入** `mcqreport/private_path.py`，`mcqweekly.safety` 重新匯出同一物件——`mcqreport` 不能 import `mcqweekly`，反向可以；若在 `mcqreport` 內另寫同等函式，就需要「兩份規則對齊」的測試且會隨時間分岔，單一實作則沒有這個問題（C-33 以 `mcqweekly.safety.private_location is mcqreport.private_path.private_location` 鎖住）。

### 4.2 政策檔 `mcq-caller-policy` v1

```json
{
  "kind": "mcq-caller-policy",
  "schema_version": 1,
  "mcq_repo": "acme/quality-tool",
  "defaults": {
    "expected_jobs": ["code", "task"],
    "pin_groups": [["code", "task"]],
    "allowed_pins": [],
    "max_behind": 50,
    "legacy": "forbid",
    "gate": {"mode": "required"},
    "gate_roles_allowed": null,
    "runs_on": [],
    "cron_allow": [],
    "if_digests": [],
    "waivers": []
  },
  "repos": {
    "acme/widgets": {
      "pin_groups": [],
      "if_digests": [{"sha256": "<64 碼 hex；取自報告的 detail.if_sha256>", "reason": "task 閘門多一個 push 事件子句，已由人工逐字核可"}]
    },
    "acme/gadgets": {
      "expected_jobs": ["task"],
      "runs_on": ["acme-runner"],
      "waivers": [{"code": "cron_differs", "job": "task", "reason": "staggered schedule to spread API use"}]
    }
  }
}
```

規則：

- `kind`／`schema_version` 嚴格（`schema_version` 為整數 `1`，排除 `bool`）；**未知鍵一律 `bad_policy`**（防打字錯誤被默默忽略）。
- `mcq_repo` 必填，`OWNER/REPO`（與 `repos.check_repo` 同規則，自行實作）。
- `defaults` 可省略（省略等於上表預設值，`max_behind` 50、`legacy` `forbid`）；`repos.<name>` 的每個鍵**整個取代**同名預設（不深度合併）。
- `expected_jobs`：`["code"]`、`["task"]`、`["code","task"]` 或 `[]`；`[]` 表示此 repo 預期沒有 caller（有也不報 `job_shape.unexpected`；沒有也不報 `no_caller`），列的 `status` 為 `excluded`。
- `pin_groups`：kind 清單的清單，同組的 job 必須同 `uses` ref。`[]` 表示 code 與 task 可不同 pin（營運面對 task 可落後的表達）；各 job 仍各自受 §3 的 pin 檢查與 `max_behind` 約束。
- `allowed_pins`：40 碼小寫 SHA 白名單；非空時所有 job 的 ref 必須在內（凍結版本用）。
- `max_behind`：非負整數（物件值拒絕，§3.1）。
- `legacy`：`"forbid"`｜`"allow"`。
- `gate.mode`：`"required"`｜`"not_required"`；`gate_roles_allowed`：`null` 表示四個正式角色（等同範本的角色集）；否則必須是 `OWNER`／`MEMBER`／`COLLABORATOR`／`CONTRIBUTOR` 的**非空子集**（元素逐字、大小寫敏感，不得重複以外的任何其他值；`NONE`、`FIRST_TIME_CONTRIBUTOR`、小寫、非字串、空陣列、非陣列 → exit 2 `bad_policy`），作為**允許的角色集合 `A`**（§2.4 G-7：caller 的角色超出 `A` → `roles_extra` error；缺核心角色 → `roles_missing` error）。因此 caller 的角色集合 ⊆ `A` ⊆ 四個正式角色，政策**只能收窄**，不能讓 `NONE` 或任何其他角色變成合法；放寬只能走 `if_digests`（可稽核，§2.4.2）。
- `runs_on`：標籤字串清單，每個須符合 §3.2 的 runner 標籤規則（單一標籤；多標籤陣列以其 JSON 正規化字串，如 `"[\"self-hosted\",\"linux\"]"`，亦須符合）。
- `if_digests`：**只能出現在 `repos.<name>`**（`defaults.if_digests` 必須為空，非空 → `bad_policy`）；項目為 `{sha256, reason}`，`sha256` 是 `if` 正規化文字 `N1` 的 sha256（64 碼小寫 hex，取自報告 `detail.if_sha256`），`reason` 非空必填；**唯一的閘門豁免機制**，對 `gate_nonstandard` 的任何 `reason` 生效，對 `gate_missing` 無效（§2.4.2）。
- `waivers[]`：`{code, job?, file?, reason}`；`reason` 非空必填。符合者的 finding 仍列出，`waived: true`、帶 `waiver_reason`，不計入漂移與 exit code。`code` 必須是 §3 的已知代碼。
- 政策 `repos` 的鍵必須都在快照的 repo 清單內，否則 exit 2 `bad_policy`（抓打字錯誤）。離線 `mcq-report drift` 對照快照的 repo 清單；一站式 `collect-callers` 對照 `--repos` 的清單，且在**任何 `gh` 呼叫之前**檢查（政策 schema 與 repo 鍵都只需要 `repos.json`，不需要快照，§6）。
- **政策檔含 repo 名，只放在私有位置（營運面的私有 repo／`--work` 旁），不進本 repo**；公開 repo 內只有合成 fixture 政策。

### 4.3 快照目錄（讀取層的輸出、引擎的輸入）

```text
<snap>/
  snapshot.json                         # kind "mcq-caller-snapshot", schema_version 1
  template/quality-report.yml           # 最新 ref 的範本 caller（讀取層從 MCQ repo 取）
  template/code-quality-report.yml      # 最新 ref 的 reusable（取 workflow_call.inputs，§3.3）
  template/task-quality-report.yml
  files/<owner>__<repo>/<name>          # 各 repo 的 workflow 檔原文（0600）
```

`snapshot.json`（鍵排序、不含時間戳）：

```json
{
  "kind": "mcq-caller-snapshot",
  "schema_version": 1,
  "mcq_repo": "acme/quality-tool",
  "latest": {"ref": "<40 碼 sha>", "name": "v1.2.3"},
  "behind": {"<40 碼 sha>": {"status": "ok", "behind_by": 12}},
  "template": {
    "caller": {"path": "template/quality-report.yml", "sha256": "<hex>"},
    "reusables": {
      "code": {"path": "template/code-quality-report.yml", "sha256": "<hex>"},
      "task": {"path": "template/task-quality-report.yml", "sha256": "<hex>"}
    }
  },
  "repos": [
    {"repo": "acme/widgets", "status": "ok", "error": null,
     "files": [{"name": "quality-report.yml", "path": "files/acme__widgets/quality-report.yml",
                "size": 1520, "sha256": "<hex>", "status": "ok"}]}
  ]
}
```

- `repos[].status`：`ok`、`read_failed`（`error` 為 §5.5 代碼）。`files[].status`：`ok`、`too_large`（未取檔，無 `path`）、`read_failed`。
- `behind.<sha>.status`：`ok`、`not_ancestor`、`ahead_of_latest`、`unknown_pin`、`unavailable`。
- 驗證（違者 exit 2 `bad_snapshot`）：`kind`／版號；repo 清單格式、去重（大小寫無關）、小寫排序；`files[].name` 符合 §3.2 檔名規則；`sha256` 為 64 碼 hex；`path` 為安全相對路徑（拒絕絕對路徑、`..`、symlink；同 109 C-9）且 `resolve` 後仍在 `files/`（範本在 `template/`）之下；`sha256`／`size` 與實檔相符；`behind` 的鍵為 40 碼小寫 hex。目錄內未列管的檔不讀。

### 4.4 輸出 JSON：`mcq-caller-drift` v1

```json
{
  "kind": "mcq-caller-drift",
  "schema_version": 2,
  "mcq_repo": "acme/quality-tool",
  "latest": {"ref": "<sha>", "name": "v1.2.3"},
  "template_sha256": "<hex>",
  "policy_sha256": "<hex>",
  "fail_on": "warn",
  "repos": [
    {
      "repo": "acme/widgets",
      "status": "ok",
      "files": [{"name": "quality-report.yml", "role": "caller", "sha256": "<hex>"}],
      "jobs": [
        {"file": "quality-report.yml", "job": "code", "kind": "code",
         "uses_ref": "<sha>", "qmetrics_ref": "<sha>",
         "behind": 12, "behind_status": "ok",
         "gate": null, "runs_on": null, "permissions": {"contents": "read"}}
      ],
      "schedule": ["17 3 * * 1", "41 2 * * *"],
      "findings": []
    }
  ],
  "summary": {
    "repos": 1, "ok": 1, "read_failed": 0, "excluded": 0, "with_drift": 0,
    "distinct_pins": 1,
    "pins": [{"ref": "<sha>", "jobs": 2, "behind": 12}],
    "by_code": {"gate_missing": 0, "...": 0},
    "by_severity": {"error": 0, "warn": 0, "info": 0},
    "waived": 0,
    "waived_digests": [],
    "skipped_files": 0,
    "incomplete": false
  }
}
```

- `status`：`ok`、`read_failed`、`excluded`。`files[].role`：`caller`、`legacy`、`ignored`、`unparseable`、`unknown`（§2.1.1）。`jobs[].gate` 為有範本閘門的 kind（目前 task）的 `{"state","roles","matches_template","if_sha256"}`，其餘 kind 為 `null`；`state` ∈ {`ok`,`missing`,`nonstandard`,`no_issues`}；`roles` 只在 G-6 取得角色集合（`ok`、`roles_extra`、`roles_missing`）時有值，否則 `null`；`matches_template` ＝ `N1` 與範本的 `N1` 完全相同。`summary.waived` 為所有被豁免 finding 的數量；`summary.waived_digests` 逐筆列出被 `if_digests` 豁免者（`{repo, file, job, if_sha256, reason}`，依 repo／file／job 排序，§2.4.2）——這是為了讓摘要豁免**不可沉默**（brief 稱 `waived: [...]`；因 `summary.waived` 已是整數計數，改以 `waived_digests` 命名，避免改型別）。
- **決定性**：`repos` 依 `repo.lower()`；`files` 依 `name`；`jobs` 依 `(file, job)`；`findings` 依 `(severity 排序 error<warn<info, code, file, job)`；`pins` 依 `ref`；`by_code` 含 §3 的全部代碼並補 0；序列化用 `common.render_json`；不含時間戳、不含 workflow 原文、不含任何 token 或路徑以外的環境資訊。**所有字串欄位皆已通過 §3.2 驗證**。
- `with_drift`：至少有一個**未豁免**、嚴重度 ≥ `fail_on`、且**會計入漂移**的 finding 的 repo 數；`read_failed` 與 `file_skipped` 不計入（它們驅動 `incomplete`，不驅動漂移，§4.5）。`incomplete`：有 `read_failed` repo。`skipped_files`：`file_skipped` 的檔數。
- Markdown（`render_md`）：摘要表（repo 數、漂移數、pin 分布與落後數、各代碼計數）＋逐 repo 的 finding 表（代碼、嚴重度、位置、關鍵 detail）；`waived` 另列一節；位元組決定性；同樣只用 §3.2 驗證後的值。

### 4.5 Exit code 與錯誤碼

`mcq-report` 命名空間原本只有 `0`／`2`（`cli.py` 的 `EXIT_OK`、`EXIT_TOOL_ERROR`）。`arch-weekly` **沒有** exit 3，讀取不完整只以 `incomplete` 布林寫進 JSON，所以本命令**不是**「與 `arch-weekly` 同」；`3` 的語意與 `mcqweekly.run` 的 `EXIT_INCOMPLETE`（`collect-code`／`collect`）一致，`4` 為本命令新增。

| exit | 意義 | 條件 |
|---|---|---|
| `0` | 無漂移且讀取完整 | 沒有 `incomplete`，且沒有未豁免、嚴重度 ≥ `--fail-on`、會計入漂移的 finding |
| `2` | 用法／輸入錯誤 | stderr 單行 `mcq-report: error <code>: <msg>`（一站式為 `mcq-weekly: error …`）。**離線 `mcq-report drift`：不寫 `--out`／`--md`**（所有驗證在寫檔之前完成）。**一站式：不發佈 run 目錄、不切換 `out.json`**；可預先判定的 exit 2（參數、`--work`、政策 schema 與 repo 鍵、`bad_latest_ref`、`bad_template`）都發生在**建立任何 run 目錄之前**（§6），只剩 I/O 類（`write_failed`、`chmod_failed`）可能發生在寫入途中，此時暫存目錄 `runs/<NNN>.partial` 盡力移除、`runs/<NNN>` 不出現、`out.json` 不動 |
| `3` | 讀取不完整 | 有 repo `read_failed`（含 rate limit／quota 中止），且**沒有**達門檻的漂移 |
| `4` | 漂移 | 有未豁免、嚴重度 ≥ `--fail-on` 的 finding（`read_failed`、`file_skipped` 不算）；報告已產出 |

- **兩者同時成立時 `4` 優先**。理由：漂移是**已確認的事實**（缺的 repo 只可能增加漂移，不會抵銷它），可直接行動；`3` 單獨出現代表「結果不可信、可重試」。兩個訊號都不遺失：`summary.incomplete` 與 `summary.with_drift` 永遠都寫在報告裡，排程端若要區分，讀 JSON 而不是只看 exit code。
- 單一 repo 讀取失敗不中止其他 repo；報告照出。
- 錯誤碼（exit 2）：`bad_arguments`、`bad_policy`、`bad_snapshot`、`bad_template`（範本或 reusable 無法解析，或範本 task 的 `if` 經 §2.4 判定不是 `ok`）、`bad_repos`、`bad_latest_ref`、`unreadable`、`bad_json`、`unsafe_path`、`private_in_repo`、`no_run`（`--offline` 無可用快照）、`write_failed`、`chmod_failed`；`gh_unavailable`（找不到 `gh`）。（`unparseable` 是**列內 finding**，不是 exit 2。）

---

## 5. 讀取層：`mcq-weekly collect-callers`

```text
mcq-weekly collect-callers \
  --repos <repos.json> \
  --policy <policy.json> \
  --latest-ref <tag-or-sha> \
  --work <目錄> \
  [--collect-only] \
  [--fail-on warn|error] \
  [--max-files-per-repo 20] \
  [--max-bytes 262144] \
  [--min-interval 3] \
  [--min-remaining 2500] \
  [--offline]                       # PR-3b 可選
```

- `--repos`：既有 `mcq-weekly-repos` v1（`repos.load_repos`），可與 `collect`／`collect-code` 共用同一份。
- `--policy`：同 §4.2（讀取層要 `mcq_repo`）。
- `--latest-ref`：**必填**。tag 名或 40 碼 SHA；讀取層不猜「最新」（tag 的排序語意不明確；由排程呼叫端以它的發佈慣例傳入）。
- `--max-files-per-repo`：整數 `1`–`50`，預設 20；列目錄的 `.yml`／`.yaml` 檔超過時該 repo `read_failed`（`too_many_files`），不截斷默默放行。
- `--max-bytes`：整數 `1024`–`262144`（只能調低，上限即 `MAX_BYTES`），預設 `262144`。**實際讀到的位元組數**超過此值（不論列目錄的 `size` 怎麼說）就丟棄內容、該檔標 `too_large`（`file_skipped`，§2.1.1）。`gh` 對 raw 媒體型別的回傳上限未驗，故以讀入後的長度為準。
- `--collect-only`：只寫快照（發佈為 `runs/<NNN>/snapshot/`），不比對、不切換 `out.json`；exit 依讀取結果（全成功 0、有 repo 失敗或 rate limit 3；不判漂移，故沒有 4）。
- `--offline`（**PR-3b 可選**）：零 `gh`；使用 `out.json` 指向的最近一次 run 的快照重跑引擎（例如換了政策重算），新 run 目錄 `runs/<NNN>/` 只有 `drift.json`、`drift.md`、`run.json`（`run.json.snapshot_from` 指向來源 run）；沒有 `out.json` → exit 2 `no_run`。引擎本身已能離線（`mcq-report drift --snapshot`），所以此旗標只是便利，不是 v1 必要。

### 5.1 `gh` 呼叫（全部唯讀）

| 目的 | 指令（argv，不經 shell） | 權限 |
|---|---|---|
| 列 workflow 目錄 | `gh api repos/{repo}/contents/.github/workflows` | 該 repo `contents: read` |
| 確認 repo 存在可讀（僅列目錄 404 時） | `gh api repos/{repo} --jq .full_name` | 同上 |
| 取檔原文 | `gh api -H "Accept: application/vnd.github.raw+json" repos/{repo}/contents/{path}`（二進位 runner，不解碼） | 同上 |
| 解析最新 ref | `gh api repos/{mcq_repo}/commits/{latest_ref} --jq .sha`（`latest_ref` 非 40 碼 SHA 時） | 公開 repo 讀取 |
| 取範本（caller＋兩個 reusable，共 3 檔） | 同「取檔」，對 `{mcq_repo}`、`ref={latest_sha}`、path `.github/workflows/{quality-report,code-quality-report,task-quality-report}.yml` | 公開 repo 讀取 |
| 落後計數 | `gh api repos/{mcq_repo}/compare/{pin}...{latest} --jq '{status,ahead_by,behind_by}'` | 公開 repo 讀取 |

- 讀取的是各 repo **預設分支**的 workflow（`contents` 不帶 `ref`）；不在預設分支的 caller 看不到（已知限制，文件載明）。
- **權限最小集合：各專案 repo 僅 `contents: read`**（對 MCQ 公開 repo 的呼叫不需額外授權；`repos/{repo}` 的 GET 亦只需讀取）。**不需要** `actions`、`issues`、`pull-requests`、`workflows` 或任何寫入權限（「`workflows`」是寫 workflow 檔的權限，本工具用不到）。注意：現有彙總身分（`collect` 用）只授予 `actions: read`／`issues: read`，要跑本工具需**新增 `contents: read`**，屬營運面授權變更，不在 MCQ 內。
- 只列 `type == "file"` 且名稱符合 §3.2 檔名規則（`^[A-Za-z0-9._-]+\.ya?ml$`、不以 `.` 開頭）的項目；不符者**丟棄**（記入 `run.json` 的計數，不當作檔、不當作路徑元件）。`size > --max-bytes` 的標 `too_large` 不取。
- **404 的列目錄不直接當成「沒有 workflow」**：GitHub 對「無權限」與「不存在」常都回 404（推論，未驗，§11 #7）。作法：列目錄 404 時再發一次 `repos/{repo}`：
  - 200 → repo 存在且可讀，確實沒有 `.github/workflows`：`status: ok`、`files: []`（引擎再依政策報 `no_caller`）。
  - 非 200（404／403／401／其他）→ `read_failed`（`not_found_or_no_access`）。
  - 列目錄本身回 401／403 → `read_failed`（`not_found_or_no_access`，權限類）；其他非 2xx、網路錯誤 → `read_failed`（`list_failed`）。stderr 只印代碼與計數，不印回應內文（同 §5.3）。
  - 此確認每 repo 至多一次，計入額度（§5.2）。
- **403 先看是不是速率限制**（rev139f M-3；推論，未驗：GitHub 的次級速率限制有時以 403 回應）：任何 `gh` 呼叫回 403／429 時，先以 `pacing.Pacer` **既有**的 rate limit 偵測（與 `collect-code` 同一個，不新增解析）判斷；命中 → `RateLimitStop`（`rate_limited`，中止，C-23）；未命中才歸為 `not_found_or_no_access`。`repos/{repo}` 確認呼叫同樣適用。

### 5.2 額度估計（R 個 repo；冷快取）

通式：**總呼叫數 ＝ R（列目錄）＋ R（列目錄 404 時的 `repos/{repo}` 確認，至多）＋ ΣF（取檔；每 repo 取 F 個 `.yml`／`.yaml`，F ≤ `--max-files-per-repo`）＋ 4（解析 latest 1、範本三檔 3）＋ P（compare；不同 40 碼 pin 數，≤ `MAX_COMPARE` ＝ 30）**。最壞值 ＝ `2R + R×F_max + 4 + 30`（`F_max` 即 `--max-files-per-repo`）。

| 項目（R = 10） | 呼叫數 |
|---|---|
| 列目錄 | 10 |
| 列目錄 404 時的 `repos/{repo}` 確認 | 0（典型）；至多 10 |
| 取檔（F 典型 3–6） | 10×F → 典型 30–60；最壞 10×`F_max` |
| 解析 latest（1）＋範本 caller 與 2 個 reusable（3） | 4 |
| compare（P；MCQ 的 pin 種類遠少於 repo 數，典型 3–5；範本自身 code／task 即兩個不同 pin；上限 `MAX_COMPARE` ＝ 30） | P |
| **合計（典型）** | **約 50–80 次 REST** |
| **最壞，預設 `--max-files-per-repo 20`** | 10＋10＋10×20＋4＋30 ＝ **254** |
| **最壞，`--max-files-per-repo` 上限 50** | 10＋10＋10×50＋4＋30 ＝ **554** |
| **暖快取重跑**（PR-3b 的 blob 快取） | 10 次列目錄＋4（解析 latest 與範本三檔；範本也快取則為 0）＋P（取檔以 git blob sha 命中快取 0 次） |

`--min-interval 3` 下典型約 2.5–4 分鐘；典型與預設最壞值遠低於 `--min-remaining 2500` 門檻；`F_max = 50` 的最壞值（554）仍低於門檻，但耗時約 28 分鐘（554×3 秒）。

### 5.3 快取與私有 work 目錄

```text
<work>/
  blobs/<git-blob-sha>          # PR-3b 可選：內容定址；讀入前重算 git blob sha1 驗證，壞則丟棄重抓
  runs/<NNN>.partial/            # 寫入中的暫存目錄；全部完成後才原子更名為 runs/<NNN>（失敗時盡力移除，§4.5）
  runs/<NNN>/
    snapshot/                    # 完整、可單獨交給 `mcq-report drift --snapshot`（檔案為複製，非 symlink）
    drift.json  drift.md         # --collect-only 時省略
    run.json                     # gh_calls, gh_api_calls, cache_hits, repo 失敗代碼, 丟棄的非法檔名數, exit_code …（無時間戳）
  out.json                       # {"current":"runs/<NNN>"}，原子切換（--collect-only 時不建立／不切換）
```

沿用 `safety.private_location`（`--work` 在任何 git 工作樹內 → exit 2 `private_in_repo`，在任何 `gh` 呼叫前）、`fsio`（目錄 0700、檔案 0600、拒絕 symlink、`replace_atomically`）、`shared.next_run_dir`、`pacing.Pacer`（`stop_on_rate_limit=True`，每次 `gh` 受 `--min-interval` 與 `ensure_quota` 約束；`RateLimitStop`／`QuotaStop` 立即中止，已完成的 repo 照常發佈，其餘 repo 記 `read_failed`／`rate_limited`、`quota_unknown`，exit 3）。stderr 只印代碼與計數，不印 repo 路徑內容、不印 workflow 原文。

**路徑安全（L1）**：快取與快照的檔案路徑只由**驗證過**的元件組成——檔名須符合 §3.2 檔名規則、blob sha 須為 `^[0-9a-f]{40}$`、repo 目錄由已驗證的 `OWNER/REPO` 轉成 `<owner>__<repo>`；組裝後再 `resolve`，若不在 `<work>`（快照內則 `files/`）之下 → 丟棄並記 `read_failed`（`bad_listing`）。這是 defense-in-depth（GitHub 檔名本不含 `/`），不是新的信任假設。

### 5.4 隱私邊界（決定）

- **快照含私有 repo 的 workflow 原文，報告含私有 repo 的名稱與版本分布** → 兩者都只落地在 git 樹外（一站式的 `--work`；離線 `mcq-report drift` 的 `--out`／`--md` 同樣受 §4.1 檢查），不進任何 git 樹、不上傳為 artifact；排程 workflow（§8）若要把報告留存，只能放排程所在的**私有** repo 的 artifact，不放公開 repo。
- **不分「公開報告」與「內部報告」**：報告只含代碼與短值（§3.2），不含 workflow 原文；匿名化版本（`repo` 換 `repo-NN`）列為可選項（§11），預設不做，理由：沒有對外發佈的需求，多一種輸出多一個測試面。
- 公開 repo 內的 fixture、測試、文件一律只用合成資料：`acme/*` 名稱、`1111…` 之類合成 SHA；對真實 repo 的驗收只在公開文件寫「N 個專案 repo」。
- 不讀憑證；`gh` 登入由呼叫環境處理。

### 5.5 讀取失敗代碼（`read_failed` 的 `detail.reason`）

`list_failed`、`not_found_or_no_access`、`fetch_failed`、`too_many_files`、`rate_limited`、`quota_unknown`、`blob_mismatch`（回應的 blob sha 與內容不符；PR-3b）、`bad_listing`（列目錄回應形狀不對，或檔名／sha／路徑驗證不過）。

---

## 6. 讀取流程與引擎流程（偽碼，非實作）

```text
collect-callers:
  驗證參數與 --work（任何 gh 前）→ 載入 repos；載入並驗證 policy（schema＋repos 的鍵 ⊆ repos.json 清單）
      → 以上任一失敗＝exit 2，0 次 gh、不建立 run 目錄
  resolve latest sha（1 次；失敗＝exit 2 bad_latest_ref）→ 取範本 caller＋兩個 reusable（3 次）
  在記憶體中以 wfparse／analyze_gate 驗範本（失敗＝exit 2 bad_template；此時仍未建立 run 目錄、未取任何 repo 檔）
  for repo in repos（小寫排序）:
      list（失敗→read_failed，繼續下一個；404→repos/{repo} 確認，非 200→read_failed）
      驗證檔名；for 檔 in 合法列表: size 超標→too_large；否則取檔→讀入後再查位元組數
  用 wfparse 從已取檔取出 40 碼 pin 的集合（解析失敗者略過；引擎會報 unparseable）
  for pin in sorted(pins)[:MAX_COMPARE]: compare（1 次/pin）
  建立 runs/<NNN>.partial → 寫快照；--collect-only：發佈（更名為 runs/<NNN>）後結束
  引擎（同一個 .partial 內）：build_drift → 寫 drift.json/md → 發佈 runs/<NNN> → 原子切換 out.json → exit（0／3／4）
drift（純函式）:
  驗證快照與政策 → 解析範本與 reusable → 逐 repo：
    大小→unknown／預掃→ignored／parse→unparseable／extract_jobs → RepoCtx
    → 逐條規則（DEFAULT_RULES）→ 引擎核對代碼、過濾 detail（§3.2）→ 套 waivers → 彙總
```

---

## 7. 模組內部介面（簽名）

```python
# mcqreport/wfparse.py
MAX_BYTES = 256 * 1024
class ParseError(Exception): code: str; line: int | None
def parse_workflow(data: bytes | str) -> dict: ...

# mcqreport/drift_policy.py
def load_policy(path: str) -> dict: ...                  # 驗證後的完整 policy（含 if_digests 只能在 repos 層）
def resolve(policy: dict, repo: str) -> dict: ...        # defaults 疊上 repos[repo] 覆寫

# mcqreport/drift_rules.py
Finding = dict                                           # {code, severity, file, job, detail}（waived 由引擎補）
class RepoCtx:                                           # 唯讀；規則只看它
    repo: str; policy: dict          # resolve 後
    files: list[dict]                # 每檔 {name, role, parse_error?}
    jobs: list[dict]                 # extract_jobs 的結果（已驗證欄位）
    top: dict                        # {"on_events", "schedule", "permissions", "has_issues_trigger"} 每檔
    template: "TemplateInfo"         # 範本 caller 的 jobs/schedule/gate、reusables 的 inputs 集合
    latest: dict; behind: dict       # 快照的 latest 與 behind
Rule = tuple[str, "Callable[[RepoCtx], list[Finding]]"]  # (代碼, 條件函式)
DEFAULT_RULES: tuple[Rule, ...]                          # 每個 §3 代碼恰一列
GATE_CLAUSES: dict                                       # §2.4：G／S／D 三個子句的常數（G_PREFIX、G_SUFFIX、S_PREFIX、D_FIXED）
class NormResult(NamedTuple): n1: str | None; clauses: tuple[str, ...]; reason: str | None
def normalize_if(text: str) -> NormResult: ...           # §2.4.a N-1…N-7；失敗 n1 為 None、reason 見 §2.4；不拋例外
def analyze_gate(if_text: str | None, has_issues_trigger: bool,
                 roles_allowed: frozenset[str]) -> dict: ...   # {"state","reason","roles","if_sha256","extra","missing","crons"}

# mcqreport/private_path.py（自 mcqweekly/safety.py 搬入；safety 重新匯出同一物件）
def real_path(path: str) -> Path: ...
def in_git_worktree(real: Path) -> bool: ...
def private_location(path: str, label: str) -> Path: ...   # 在 git 工作樹內 → ToolError("private_in_repo")

# mcqreport/drift.py
def extract_jobs(doc: dict, mcq_repo: str) -> list[dict]: ...
def sanitize(code: str, finding: Finding) -> Finding: ...      # §3.2：detail 鍵與值過濾、"<invalid>"
def check_repo(ctx: RepoCtx, rules=DEFAULT_RULES) -> list[Finding]: ...
def build_drift(snapshot_dir: str, policy: dict, template_text: str, fail_on: str,
                rules=DEFAULT_RULES) -> dict: ...
def render_md(report: dict) -> str: ...

# mcqweekly/collect_callers.py
def run_collect_callers(repos_path, policy_path, latest_ref, work, *, collect_only, fail_on,
                        max_files_per_repo, max_bytes, min_interval, min_remaining,
                        runner, bytes_runner, sleeper, time_func,
                        offline=False) -> int: ...
```

---

## 8. 排程整合（未來接口，**本單不含 workflow**）

- 與中央週表同型的 weekly workflow：獨立 workflow 或同 workflow 的獨立 job；步驟：安裝 MCQ（pin 完整 SHA）→ 組 `repos.json`、`policy.json`（來自私有位置）→ `mcq-weekly collect-callers --latest-ref <當週的 release tag> --work "$RUNNER_TEMP/mcq-callers-work" …` → 把 `runs/<NNN>/drift.md` 寫進 job summary、`drift.json` 作為**私有** repo 的 artifact。
- exit `4` 讓 job 變紅即「有漂移」的訊號；exit `3` 是「讀取不完整」（可重試）；**工具本身不開 issue、不 comment、不寫任何 repo**。要通知由排程端另做，不在本設計。
- 讀取身分：GitHub App 或 fine-grained PAT，對各目標 repo 只授予 `contents: read`（與 §5.1 一致；與 `collect` 使用的身分不同或另加權限，營運面決定）。
- `--latest-ref` 由排程端傳入（例如發佈流程寫入的 tag）；排程 cron 與 `collect-code`／`collect` 錯開，各用獨立 `--work`（同 120 §8 第 3 點）。
- 本單**不新增** `.github/workflows/` 檔；`tests/test_workflows.py` 不受影響。

---

## 9. 文件更新（實作 PR 內做）

- `docs/weekly-driver.md`：新增 `collect-callers` 一節與子命令最小權限表的一列（`contents: read`；compare 只讀公開 MCQ）。
- `docs/periodic.md` §8：升版流程末尾加一句「可用 `mcq-weekly collect-callers` 檢查各 repo 是否已升版」並連到 weekly-driver；並註明 v1 不檢查以 `git clone`／`pip install` 取用 MCQ 的 workflow。
- README 的指令清單加一行。
- 不改 109／120 等既有設計文件。

---

## 10. 契約、測試與實作切分

### 10.1 契約（每條皆需有自動化測試；實作報告逐條對到測試名）

| 編號 | 契約內容（輸入 → 輸出或錯誤） |
|---|---|
| **C-1** | `wfparse.parse_workflow`：支援子集（§2.2）內的每個範例（含 `>-`、`\|`、單／雙引號、註解、2／4 空格縮排、序列同縮排、`"on"` 鍵、CRLF、BOM）→ 與 PyYAML 的結果相同，**oracle 為「移除隱式解析器」的 `SafeLoader` 子類**：除 `null`（`~`、`null`、空值）外所有隱式解析器移除，使 `on`、`yes`、`3.10`、`1` 皆保持字串、`on` 鍵不變成布林；範本與 periodic.md 呼叫端範例亦相同。**另含純量中段符號的合法 fixture**（M-4）：`if: ${{ !cancelled() }}`、`if: a && b`、`cron: 17 3 * * 1`、`if: x != 'a*b'`、`name: build & test` → 皆為 `str`、不報錯、與 oracle 相同；`on` 為純量／序列（`on: issues`、`on: [push, issues]`）亦與 oracle 相同。**`#` 規則**（M-2）：`if: ${{ a # b }}` → 值為 `${{ a`（與 oracle 相同；` #` 起為註解，後續由 §2.4 判 `unparseable_if`）；引號內 `'a # b'` 不截斷。 |
| **C-2** | 輸入含 §2.2「不支援」任一項（錨點、別名、標籤、合併鍵、`?`、巢狀序列、第二文件、多行流式集合、Tab、深度 21、5001 行、257 KiB、壞 UTF-8、空檔、重複鍵、縮排不一致、引號未閉合、根節點非映射）→ `ParseError` 且 `code` 為表內對應值；**不回傳部分結果**。**token 開頭才算**（M-4）：`if: !cancelled()`、`key: &a x`、`- *a`、`? k` → `unsupported_syntax`；`${{ !x }}`、`a && b`、`17 3 * * 1` 不拒絕（見 C-1）。 |
| **C-3** | 任意位元組輸入（隨機、截斷、對 fixture 逐字元突變；固定種子）→ 只可能回傳 dict 或 `ParseError`，不出現其他例外、不逾時（單檔 < 1 秒）。 |
| **C-4** | 檔案原文不含 `mcq_repo`（大小寫無關）→ `role: "ignored"`，**不呼叫 `parse_workflow`**（測試以替身驗證）、不產生 finding（含該檔本身是壞 YAML 時）；**0 位元組檔、只有空白與整行註解的檔 → 同樣 `ignored`**，不呼叫 `parse_workflow`、無 finding（H-2；`parse_workflow` 被直接呼叫時空檔仍 → `ParseError(empty_file)`，見 C-2）。 |
| **C-5** | 含 `mcq_repo` 的壞檔／重複 job id → `role: "unparseable"` 與 `unparseable` finding（`detail.parse_code` 對應 C-2），repo 其餘檔照常檢查，不 traceback。**超過 `MAX_BYTES` 或快照標 `too_large` 的檔**（無論內容）→ `role: "unknown"` ＋ `file_skipped`（info）、**不**呼叫 `parse_workflow`、**不**產生 `unparseable`、不使 exit code 非 0（`summary.skipped_files` 計數）。 |
| **C-6** | `extract_jobs` 只回傳 `uses` 指向 `mcq_repo` 入口的 job；`kind` 對應 code／task／legacy；`uses` 指向 MCQ 但檔名未知 → `unknown_entry`（detail 只有檔名）；其他 job 不出現在輸出。 |
| **C-7** | `pin_invalid`：`uses` ref 為短 SHA／tag／`main`／空 → `reason: uses_not_sha`（error）；`qmetrics-ref` 非 SHA → `qmetrics_not_sha`（warn）；缺 → `qmetrics_missing`（error）；兩者皆 SHA 而不同 → `ref_mismatch`（error）；全合規 → 無 `pin_invalid`。 |
| **C-8** | `pin_groups == [["code","task"]]` 且兩 job 的 `uses` ref 不同 → `pin_split`（`detail.refs` 列兩 ref）；`pin_groups == []` 同樣輸入 → 無 `pin_split`；`allowed_pins` 非空且 ref 不在內 → `pin_not_allowed`。 |
| **C-9** | `pin_stale`：快照 `behind[ref].status == "ok"` 且 `behind_by > max_behind` → `reason: behind`（warn）；`≤` → 無 finding（報告列 `behind` 數字）；`not_ancestor`／`unknown_pin` → `reason: not_ancestor`（error）；`ahead_of_latest`（compare `behind`：pin 比 latest 新）→ `reason: ahead_of_latest`（warn，`behind_by` 0）；快照無該 ref 資料或 `unavailable` → `reason: unknown`（info）；`max_behind` 為整數，物件值 → exit 2 `bad_policy`（C-16）。**快照層：以手寫 `snapshot.json` 測，不經 `gh`。** |
| **C-10** | `normalize_if`／`analyze_gate`（§2.4，規範性逐步規格）：(a) 以 §2.4 變形表的 31 列做表驅動測試，每列恰一個確定結果——`ok` 列（1–7）→ `state: ok`、`roles` 為 `S` 的排序清單；`gate_nonstandard` 列（8–30）→ 對應 `reason`（`roles_missing`／`roles_extra`／`roles_invalid`／`roles_unparseable`／`not_exact`／`non_ascii_in_expr`／`quote_rewrite_unsafe`／`unparseable_if`）；第 31 列：`has_issues_trigger` 為假 → `no_issues`（不分析 `if`）、有 `on.issues` 而 `if` 缺 → `missing`；(b) **逐步契約**：N-1…N-7、G-1…G-9 每一步各有至少一個輸入證明其輸出與失敗去向（例如：N-1 的 `non_ascii_in_expr` 對 NBSP／U+3000／U+200B／全形括號／`\x0b`／NUL 各一例；N-2 的四種 `quote_rewrite_unsafe` 與一個成功改寫；N-5 剝殼與 `${{`／`}}` 殘留；N-6 的括號內 `\|\|` 被攤平、字面量內 `\|\|` 不切、空子句；G-4 四個分支；G-5 兩個不同 `G`；G-6 的 `not_exact`／`roles_unparseable`／`roles_invalid` 分界；G-7 的 `roles_extra`／`roles_missing`／`ok`）；(c) **性質測試**（固定種子，對範本與表內變形做字元突變、括號與運算子插入、Unicode 空白插入）：凡 `analyze_gate` 回 `ok`，其 `clauses` 的每個子句都恰屬 `G`／`S`／`D` 形狀、三種皆有、`G` 恰一個，且 `roles ⊆` 四個正式角色（不存在「ok 但形狀或角色不同」的路徑）；`normalize_if` 冪等（`N1(N1(x)) == N1(x)`）、只回 `NormResult`、不拋例外；字面量內空白不折疊（`'a  b'` 與 `'a b'` 的 `N1` 不同）；(d) 角色集合 `S` 必須等於 JSON 解碼集合（`"\u004fWNER"` → `OWNER`，`"NO\u004eE"` → `roles_invalid`）；(e) `has_issues_trigger` 的來源：`on` 為映射看鍵、純量看值、序列看元素（`on: issues`、`on: [push, issues]` → 真）。 |
| **C-11** | 閘門與政策：`missing` → `gate_missing`（error）；`nonstandard` → `gate_nonstandard`（**error，無論 `reason`**；以 `--fail-on error` 執行時每一種 `reason`——`roles_invalid`、`roles_extra`、`not_exact` 等——都必須 exit 4，H-B）；`gate.mode == "not_required"` 時 `gate_missing`／`gate_nonstandard`／`issue_trigger_missing` 皆為 info；`gate_roles_allowed` 為 `null` 時多一個 `NONE` 或 `FIRST_TIME_CONTRIBUTOR` → `roles_invalid`（不是 `ok`，政策也無法使其為 `ok`，R-3）；政策 `gate_roles_allowed: [OWNER, MEMBER]` 而 caller 為四個正式角色 → `roles_extra`（`extra` ＝ `COLLABORATOR`、`CONTRIBUTOR`）；缺核心角色 → `roles_missing`、只缺 `CONTRIBUTOR` → `ok`（`jobs[].gate.roles` 為 3 個；`if_differs` info）。**`if_digests`**：任何 `gate_nonstandard`（八種 `reason` 皆然）的 `detail.if_sha256` 在該 repo 的 `if_digests` 內 → `waived: true`、`waiver_reason` ＝ 該筆 `reason`、不計入漂移與 exit code，並出現在 `summary.waived_digests` 與 `summary.waived`；摘要差一個字元、或出現在別的 repo 的 `if_digests` → 不豁免；`gate_missing` 不可被摘要豁免；`defaults.if_digests` 非空 → exit 2 `bad_policy`；摘要豁免不影響同一 job 的其他 finding；一般 `waivers`（`code: gate_nonstandard`）同樣可豁免且不列入 `waived_digests`。 |
| **C-12** | `expected_jobs`：缺的 kind → `job_shape`（`detail.missing`，error）；多出的 kind → `job_shape`（`detail.unexpected`，warn）；`expected_jobs == []` → repo `status: "excluded"`、無 `no_caller`／`job_shape.unexpected`；無任何含 MCQ 引用的檔且 `expected_jobs` 非空 → `no_caller`。 |
| **C-13** | `kind == legacy` 的 job → `legacy_entry`（error；`legacy: "allow"` → info）；其 pin 仍列入 `summary.pins`。 |
| **C-14** | `runs_on_differs`／`cron_differs`／`cron_if_mismatch`／`permissions_drift`：偏離範本且不在政策白名單 → 對應代碼；在白名單 → 無；`if` 內 cron 不在 `on.schedule` → `cron_if_mismatch`；job 權限含 `write` 或多出鍵 → `permissions_drift`（`excess`）；缺所需 `read` → `permissions_drift`（`missing`）；頂層 `permissions` 非 `{}` → `permissions_drift`（`toplevel`，warn；**含只有 `legacy` job 的檔**，L-8；`legacy` job 不做 job 層 `excess`／`missing`）。**`if_differs`（info）**（M-3）：`if` 與範本同 kind 的 `if` 正規化後不同 → `if_differs`；但同一 job 已產生 `gate_missing`／`gate_nonstandard`／`issue_trigger_missing` 任一者（不論之後 waived 或被摘要豁免），或 `legacy`（無範本）→ **不**報 `if_differs`；兩者相同或僅差空白／折行 → 不報。 |
| **C-15** | waiver：符合 `{code, job?, file?}` 的 finding `waived: true` 且帶 `waiver_reason`，不計入 `with_drift` 與 exit code，仍出現在 `findings` 與 `summary.waived`；缺 `reason`、未知 `code` → exit 2 `bad_policy`。 |
| **C-16** | 政策驗證：`kind`／`schema_version`（非整數 1、`true`、`1.0` → 拒）、未知鍵、`repos` 中不在快照內的 repo、`allowed_pins` 非 40 碼小寫 hex、`mcq_repo` 非 `OWNER/REPO`、`max_behind` 為物件或負數、`gate.mode` 不在列舉、`runs_on` 不合 §3.2 字集、`defaults.if_digests` 非空、`if_digests` 項缺 `reason` 或 `sha256` 非 64 碼小寫 hex → exit 2 `bad_policy`，不寫輸出。**`gate_roles_allowed`（R-3）**：只接受 `null` 或 `OWNER`／`MEMBER`／`COLLABORATOR`／`CONTRIBUTOR` 的非空子集；`["NONE"]`、`[]`、四角色加 `NONE`、`["owner"]`（小寫）、`"OWNER"`（非陣列）、`[1]`、`["FIRST_TIME_CONTRIBUTOR"]` → exit 2 `bad_policy`、不寫輸出；`["OWNER","MEMBER","COLLABORATOR"]`、`["OWNER"]` → 接受；`defaults` 與 `repos.<name>` 兩層都適用。 |
| **C-17** | 快照驗證：缺 `snapshot.json`、錯 `kind`／版號、`path` 為絕對路徑或含 `..` 或 symlink 或 `resolve` 後跑出 `files/`（範本：`template/`）、`files[].name` 不合檔名規則、`sha256` 非 64 碼 hex 或與實檔不符、`size` 不符、repo 重複／未排序、缺 `template.reusables` → exit 2 `bad_snapshot`；單一 repo `status: "read_failed"` → 該列 `status: "read_failed"`＋`read_failed` finding，整體 exit 3（無漂移時）、報告照出。 |
| **C-18** | 輸出決定性：同輸入連跑兩次，JSON 與 Markdown 位元組相同；無時間戳；`repos`、`files`、`jobs`、`findings`、`pins` 依 §4.4 排序；`by_code` 含全部 20 個代碼並補 0。 |
| **C-19** | exit code：無未豁免漂移且無 `incomplete` → 0；有 `read_failed` 而無達門檻漂移 → 3；有 finding ≥ `--fail-on`（未豁免；`read_failed`、`file_skipped` 不算）→ 4 且 `--out` 已寫；**兩者同時成立 → 4**，且 `summary.incomplete == true` 與 `summary.with_drift ≥ 1` 同時出現在報告；`--fail-on error` 時僅 warn → 0；參數／政策／快照／範本錯 → 2（stderr 單行 `mcq-report: error <code>: …`）且不寫 `--out`／`--md`（驗證全部在寫檔之前）。 |
| **C-20** | **驗收**：對 fixture callers 目錄，`mcq-report drift` 偵測出 (a) code 與 task 的 pin 分裂、(b) task job 缺作者閘門（無 `if`）；各以 `pin_split`／`gate_missing` 出現在對應 repo 列；另 (c) 閘門不是範本寫法（例如多出 `NONE` 角色、括號內 `\|\|`）→ `gate_nonstandard`，不為 `ok`，且 `--fail-on error` 下 exit 4。 |
| **C-21** | 讀取層呼叫集合：任何一次執行發出的 `gh` argv 只包含 §5.1 的**五**種形狀（列目錄、repo 確認、取檔、解析 ref、compare；取範本三檔與取檔同形狀，不另計；斷言 argv 集合；不含 `-X`、`--method`、`-f`、`--field`、`--input`、`POST`／`PATCH`／`DELETE`）；`--collect-only` 時不比對。 |
| **C-22** | 讀取層隔離：`--work` 在 git 工作樹內 → exit 2 `private_in_repo`、0 次 `gh`；單一 repo 列目錄失敗 → 該 repo `read_failed`、其餘照跑、exit 3。**PR-3b（blob 快取）**：暖快取重跑取檔呼叫為 0；快取檔內容被竄改（blob sha 不符）→ 丟棄重抓。 |
| **C-23** | 節流與限流：所有 `gh` 呼叫（`rate_limit` 除外）受 `Pacer` 節流；rate limit／`QuotaStop` 立即中止、已完成 repo 的快照與報告照出、其餘記 `read_failed`、exit 3。 |
| **C-24** | 發佈與一站式的 exit 2 時機（M-1）：政策 schema 錯、政策 `repos` 的鍵不在 `--repos` 清單、`--work` 在 git 樹內 → exit 2 且 **0 次 `gh`**、`<work>` 內無 `runs/<NNN>`（含 `.partial`）、`out.json` 不動；`bad_latest_ref`、`bad_template`（範本或 reusable 無法解析，或範本 task 閘門非 `ok`）→ exit 2、**僅發出解析 ref 與取範本的呼叫（≤ 4）**、無 `runs/<NNN>`、`out.json` 不動；寫入途中 I/O 失敗（`write_failed`）→ exit 2、`runs/<NNN>` 不出現、`runs/<NNN>.partial` 被移除（盡力）、舊 `out.json` 不動；一站式 `--collect-only` 產出的快照可直接交給 `mcq-report drift`。**PR-3b（`--offline`）**：零 `gh`、使用 `out.json` 的快照，位元組與線上同政策的結果相同；無 `out.json` → exit 2 `no_run`。 |
| **C-25** | 範本自檢（一致性鎖）：以範本 caller 自身為唯一 caller 檔（`acme/self`）、快照內 `behind` 手寫為 `ok`／0、政策 **`pin_groups: []`**（範本本身的 code 與 task 即不同 pin——兩個 reusable 各有自己的發佈點——故自檢政策必須明確不要求同 pin，不是預設政策的例外）、其餘取預設 → 得到**零 finding**（範本 task 閘門的 `state` 為 `ok`）；**golden 鎖（R-2）**：範本 task job 的**完整** `if`（含 issues、schedule、dispatch 三個子句）經 `normalize_if` 後，`clauses` 恰為三個，且與 §2.4 子句表一一對應——`G` 子句＝ `G_PREFIX` ＋範本的角色 JSON ＋ `G_SUFFIX`、`S` 子句符合 `S` 形狀、`D` 子句逐字等於 `D_FIXED`（測試內寫死的字面常數）；`analyze_gate(範本 task if, True, 四個正式角色)` ＝ `ok`、不得是 `bad_template`（單獨改範本或單獨改常數都使此測試失敗，§2.4.1(5)）；且 repo 內兩個真實 reusable workflow 皆能被 `wfparse` 解析、`on.workflow_call.inputs` 皆含範本 `with` 的全部鍵。 |
| **C-26** | `issue_trigger_missing`：範本 task 有 `on.issues` 與閘門；caller 檔無 `on.issues` → `reason: no_on_issues`（唯一 reason；error，**不為 `not_applicable`**；有 `on.issues` 但 `if` 不是範本閘門者屬 `gate_nonstandard`，不在此重複報）；`on: issues`（純量）與 `on: [push, issues]`（序列）視為有 issues 觸發（不報 `no_on_issues`），`on: push`／`on: [push]` 視為無（L-3）。範本同 kind 本身也是 `no_issues`（如 code job）→ 不報。 |
| **C-27** | `unknown_with_key`：job 的 `with` 鍵不在對應 reusable 的 `workflow_call.inputs` 集合 → 每個壞鍵一筆 `unknown_with_key`（error）；拼錯的 `runs_on`（底線）因此被抓出；`legacy` job 不檢查；`detail.key` 通過 §3.2 驗證。 |
| **C-28** | 輸出欄位驗證（M1）：對 §3.2 每個欄位，餵入**非法值**（超長、含空白或控制字元、`${{ … }}`、不在 enum 的 permissions 值、非 `[A-Z_]` 的角色、含 `/` 的檔名、超範圍整數）→ 輸出中該值為 `"<invalid>"` 並有一筆 `unparseable`（`field_malformed`、對應 `field`）；餵入各欄位的**邊界合法值**（恰為長度上限、合法字集全集）→ 原樣輸出；引擎收到規則回傳 `detail` 含未列於 §3.2 的鍵 → 該鍵被丟棄；輸出（JSON 與 Markdown）以含特徵字串的 fixture 斷言**找不到** workflow 原文片段。 |
| **C-29** | 規則表（OCP）：`DEFAULT_RULES` 的代碼集合等於 §3 的全部代碼（每碼恰一列）；測試內以 `build_drift(..., rules=DEFAULT_RULES + (("pin_split", fake),))` 之類**注入一條假規則**，其 finding 出現在輸出且不需修改引擎；規則回傳的 `finding.code` 與規則的代碼不符 → 內部錯誤（非 exit 0）。 |
| **C-30** | 邊界（M11，**新增**的 AST 測試，不沿用既有單檔掃描）：對 `src/mcqreport/` **全部 `.py` 檔**以 `ast` 收集 import，**禁止** `mcqweekly`、`qmetrics`、`taskquality` 與任何非 stdlib 第三方；對本單新增的模組（`wfparse`、`drift_policy`、`drift_rules`、`drift`）另加 stdlib **白名單**（`__future__ argparse collections dataclasses fractions hashlib json os pathlib re sys typing`…，以測試內明列的集合為準）並禁止呼叫 `datetime.now`／`utcnow`／`today`、`time.time`／`monotonic`／`sleep`、`os.environ`（時鐘與環境）。`mcqweekly.collect_callers` 對 `mcqreport` 的引用只允許 `drift`、`wfparse`、`common`、`names`。 |
| **C-31** | 404 處理：列目錄 404 且 `repos/{repo}` 回 200 → `status: ok`、`files: []`（引擎報 `no_caller`）；列目錄 404 且 `repos/{repo}` 為 404／403 → `read_failed`（`not_found_or_no_access`）、`summary.incomplete == true`、**不**報 `no_caller`；列目錄 200 時**不**發 `repos/{repo}`；列目錄（或 `repos/{repo}` 確認）回 401／403／429：stderr 命中 `Pacer` 既有的 rate limit 偵測者 → `rate_limited` 並中止（同 C-23，M-3），否則 `read_failed`（`not_found_or_no_access`）；回 5xx／網路錯 → `read_failed`（`list_failed`）；stderr 只含代碼與計數（L-2）。 |
| **C-32** | 讀取層驗證（L1）：列目錄回應中名稱含 `/`、`..`、以 `.` 開頭、非 `.yml`／`.yaml`、含空白或控制字元者 → 丟棄（不取檔、不成為路徑元件，`run.json` 計數）；blob sha 非 `^[0-9a-f]{40}$` → `read_failed`（`bad_listing`）；組裝路徑 `resolve` 後不在目標目錄下 → 同上；取檔讀入的位元組數超過 `--max-bytes`（即使列目錄 `size` 較小）→ 丟棄、標 `too_large`；`--max-bytes` 超出 1024–262144 → exit 2 `bad_arguments`。 |
| **C-33** | 離線輸出位置（H-C）：`mcq-report drift --out`／`--md` 指向 git 工作樹內（含：位於樹內的子目錄但檔案尚不存在、經 symlink 解析後落在樹內、worktree 的 `.git` 檔）→ exit 2 `private_in_repo`、stderr 單行、**兩個輸出檔都不寫**（含 `--out` 在樹外而 `--md` 在樹內的混合情形）；兩者皆在樹外 → 照常產出；驗證發生在寫任何檔之前；`mcqweekly.safety.private_location is mcqreport.private_path.private_location`（及 `in_git_worktree`、`real_path`）——單一實作的物件同一性；一站式 `--work` 的既有行為（C-22、C-24）不變。 |
| **C-34** | 錯誤碼與原因值覆蓋（rev139f M-1）：§4.5 的每個 exit 2 碼各有一個測試觸發並斷言碼與單行格式——`bad_arguments`、`bad_policy`、`bad_snapshot`、`bad_template`、`bad_repos`、`bad_latest_ref`、`unreadable`、`bad_json`、`unsafe_path`、`private_in_repo`、`write_failed`、`chmod_failed`、`gh_unavailable`（`no_run` 屬 PR-3b，與 C-24 離線測試同列）；§5.5 的每個 `read_failed` 原因各由 `FakeGh` 觸發一次並斷言——`list_failed`、`not_found_or_no_access`、`fetch_failed`、`too_many_files`、`rate_limited`、`quota_unknown`、`bad_listing`（`blob_mismatch` 屬 PR-3b）；§2.2 的每個 `parse_code` 各有一個 fixture（含 `bad_indent`、`bad_scalar`、`not_a_mapping`，由 C-2 涵蓋）。 |

### 10.2 測試計畫

**fixtures**（`tests/fixtures/callers/`，全合成：`acme/widgets` 等名稱、`1111…`／`2222…` 合成 SHA；每個 repo 一個子目錄＋`snapshot.json`）：

| fixture | 內容 | 預期（要點） |
|---|---|---|
| `ok` | 與範本一致，pin 為 latest | 無 finding |
| `pin_split` | code 與 task 的 ref 不同（後者較舊） | 預設政策 `pin_split`；政策 `pin_groups: []` 時無 |
| `short_sha` | `uses` 與 `qmetrics-ref` 為 7 碼 | `pin_invalid`（`uses_not_sha`） |
| `floating_ref` | `@main` | `pin_invalid`（`uses_not_sha`） |
| `ref_mismatch` | `uses` 與 `qmetrics-ref` 不同 SHA | `pin_invalid`（`ref_mismatch`） |
| `qmetrics_missing` | 缺 `with.qmetrics-ref` | `pin_invalid`（`qmetrics_missing`） |
| `qmetrics_tag` | `qmetrics-ref: v1.2.3` | `pin_invalid`（`qmetrics_not_sha`，warn） |
| `pin_not_allowed` | `allowed_pins` 非空且 ref 不在內 | `pin_not_allowed` |
| `stale_behind` | 手寫快照 `behind_by` 超過 `max_behind` | `pin_stale`（`behind`） |
| `stale_not_ancestor` | 手寫快照 `status: not_ancestor` | `pin_stale`（`not_ancestor`） |
| `stale_unknown` | 手寫快照缺該 ref 的 `behind` | `pin_stale`（`unknown`，info） |
| `stale_ahead` | 手寫快照 `status: ahead_of_latest`（pin 比 latest 新） | `pin_stale`（`ahead_of_latest`，warn） |
| `gate_missing` | task job 沒有 `if`（caller 有 `on.issues`） | `gate_missing` |
| `gate_roles` | 五檔：(1) 少 `CONTRIBUTOR`；(2) 少 `OWNER`；(3) 多 `NONE`（單引號）；(4) 多 `NONE`（雙引號 `fromJSON("[\"…\"]")`）；(5) 四個正式角色，政策 `gate_roles_allowed: [OWNER, MEMBER]` | (1) `ok`＋`if_differs`（info）；(2) `gate_nonstandard`（`roles_missing`）；(3)(4) `gate_nonstandard`（`roles_invalid`）；(5) `gate_nonstandard`（`roles_extra`）；(2)–(5) 在 `--fail-on error` 下 exit 4（H-B） |
| `gate_roles_invalid` | 角色清單：四角色加小寫 `"none"`；加 `" none"`；加 `"NONE1"`；加 `"NO\u004eE"`；加數字 `1`；加空字串；四角色以 `"NONE"` 取代 `CONTRIBUTOR`；空陣列 `[]`；巢狀 `[["NONE"],…]`；非 JSON（`[CONTRIBUTOR]`）；物件 `{"a":1}`（R-1） | 前九檔 `gate_nonstandard`（`roles_invalid`）；後二檔 `roles_unparseable`；全部 `--fail-on error` 下 exit 4；**無任何一檔為 `ok`** |
| `gate_wrapper_ok` | 範本 `if` 的變體：範本本身（`>-` 折行，R-2）、`(T)`、`${{ T }}`、`((T))`、多餘空白與換行、三子句換序、子句外多層括號、`G`／`D` 不加括號、cron 與範本不同、多一個 `S` 子句、角色換序重複、`"\u004fWNER"`、雙引號且換序有重複的角色清單（可解析、不含 `'`）（變形表 1–7 列） | 全部 `ok`，無 `gate_*`（`if_differs` 僅在 `N1` 與範本不同時） |
| `gate_nonstandard_nested_or` | `issues && (author == 'OWNER' \|\| author == 'NONE')`、`issues && (author != 'OWNER' \|\| title == 'x')`（各併上 `S`、`D`；X1、X2）；括號內 `\|\|`（`(G \|\| push) \|\| S \|\| D`） | `gate_nonstandard`（`not_exact`）；加 `waivers` 才 `waived`；`--fail-on error` 下 exit 4 |
| `gate_nonstandard_append` | `T \|\| github.event_name == 'push'`、`T && …title != ''`、`T \|\| …actor != ''`、`always() && T`、`!(T)`、`contains` 換序、引號內 `\|\|` 偽裝、`'iss''ues'`、`"issues"` 雙引號 `event_name`、三子句改以 `&&` 相接 | 每檔 `gate_nonstandard`（`not_exact`） |
| `gate_nonstandard_clauses` | 缺 `D`；缺 `S`；只有 `G`；`D` 的 `!=` 改 `==`；`D` 去掉 `inputs.tickets` 條件；兩個不同的 `G` 子句；同子句兩個 `contains`；cron 含字集外字元；cron 超長（R-2） | 每檔 `gate_nonstandard`（`not_exact`） |
| `gate_nonstandard_nonascii` | 運算式位置的 NBSP（U+00A0）、全形空白（U+3000）、零寬空格（U+200B）、`\x0b`、NUL、全形括號代替空白或括號（R-4）；對照檔：同位置在**字面量內**的 NBSP | 運算式位置各檔 `gate_nonstandard`（`non_ascii_in_expr`）；對照檔 `not_exact` |
| `gate_nonstandard_dq` | `fromJSON("[\"O'X\"]")`（解碼後含 `'`）、`fromJSON("[OWNER]")`（內容非 JSON）、未閉合、其後不是 `)`（R-5）；對照：`fromJSON("[\"OWNER\",\"NONE\"]")`（可改寫，之後被角色檢查擋下） | 前四檔 `quote_rewrite_unsafe`；對照檔 `roles_invalid` |
| `gate_nonstandard_single` | 單獨 `issues && author != 'OWNER'`、單獨 `author == 'NONE'`、單獨 `author == 'OWNER'`、單獨 `contains(fromJSON(…), author)`（X3–X5） | 每檔 `gate_nonstandard`（`not_exact`） |
| `gate_nonstandard_unparseable_if` | `if: ${{ T`（`${{` 不平衡）、`T }}`、引號未閉合、括號不成對、並列的 `${{ G }} \|\| ${{ S }} \|\| ${{ D }}`、尾端或連續的 `\|\|`；另 `if: ${{ a # b }}`（M-2，截斷後不平衡） | 每檔 `gate_nonstandard`（`unparseable_if`）；無 `unparseable`（檔案本身可解析） |
| `policy_bad_roles` | 政策檔 `gate_roles_allowed` 為 `["NONE"]`、`[]`、四角色加 `NONE`、`["owner"]`、`"OWNER"`、`[1]`（各一份，R-3）；另 `["OWNER","MEMBER","COLLABORATOR"]`、`["OWNER"]`、省略（對照） | 前六份 exit 2 `bad_policy`、不寫輸出；對照三份載入成功 |
| `gate_digest_waived` | 上列任一檔＋該 repo 的 `if_digests`（含 `reason`）命中其 `if_sha256`；另一 repo 相同文字但**沒有**列摘要；另一政策把摘要放 `defaults` | 第一檔 `waived: true`、列於 `summary.waived_digests`、exit 0（無其他 finding 時）；第二個 repo 仍 error；`defaults` 層摘要 → exit 2 `bad_policy` |
| `no_issues_trigger` | caller 檔拿掉 `on.issues` | `issue_trigger_missing`（`no_on_issues`） |
| `task_only` | 只有 task job | 預設 `job_shape`（missing）；`expected_jobs: ["task"]` 無 |
| `job_extra` | `expected_jobs: ["task"]` 的 repo 另有 code job | `job_shape`（unexpected） |
| `no_caller` | 無含 MCQ 引用的檔 | `no_caller` |
| `legacy_entry` | 另有 `quality.yml` 呼叫舊入口 | `legacy_entry` |
| `unknown_entry` | `uses:` 指向 MCQ 的未知入口檔名 | `unknown_entry` |
| `unknown_with` | `with` 含拼錯的鍵（`runs_on`） | `unknown_with_key` |
| `unparseable_anchor` | caller 含 `&anchor`／`*alias` | `unparseable` |
| `empty_file` | `quality-report.yml` 0 位元組；另一檔只有註解（其中提到 MCQ 名稱的合成字樣） | 兩者皆 `role: ignored`、無 finding、不呼叫 `parse_workflow`（H-2）；`parse_workflow` 直接餵空字串 → `ParseError(empty_file)`（C-2，單元層） |
| `scalar_hash_in_expr` | `if: ${{ a # b }}`、`name: 'x # y'`（M-2） | 前者值為 `${{ a`、後者不截斷，皆與 oracle 相同（C-1） |
| `scalar_symbols` | task／code `if` 與其他純量含 `${{ !cancelled() }}`、`a && b`、`17 3 * * 1`、`name: build & test` | 與 `ok` 同結果、無 `unparseable`（M-4） |
| `on_scalar` | caller 檔 `on: issues`（純量）且 task `if` 為範本閘門；另一檔 `on: [push, issues]`（序列）；另一檔 `on: push` | 前兩者 `ok`；第三者 `issue_trigger_missing`（`no_on_issues`）（L-3） |
| `huge` | 快照標 `too_large`（不放實檔） | `role: unknown`＋`file_skipped`；**無** `unparseable`；exit 0 |
| `dup_job` | 兩個同名 job id | `unparseable`（`duplicate_key`） |
| `field_malformed` | `permissions:` 為純量、`with:` 為序列 | `unparseable`（`field_malformed`） |
| `invalid_fields` | runs-on 為 `${{ … }}`、permissions 值非 enum、角色含小寫、超長 cron | 對應欄位 `"<invalid>"`＋`unparseable`（`field_malformed`）；輸出無原文 |
| `odd_indent` | 4 空格縮排、序列同縮排、`"on"`、`>-` 折行、行尾註解、CRLF | 與 `ok` 同結果 |
| `unrelated` | 無 MCQ 引用的壞 YAML | `ignored`、無 finding |
| `runs_on_custom` | `with.runs-on: acme-runner` | `runs_on_differs`；白名單後無 |
| `if_differs` | task `if` 為範本閘門但角色少 `CONTRIBUTOR`（`ok` 且 `N1` 不同） | `if_differs`（info），無 `gate_*` |
| `if_differs_suppressed` | 同一 job 為 `gate_missing`、`gate_nonstandard`（含被 `if_digests` 豁免者）或 `no_on_issues` 各一檔 | 各檔皆**無** `if_differs`（M-3） |
| `cron_drift` | cron 與 `if` 內字串不一致／與範本不同 | `cron_if_mismatch`／`cron_differs` |
| `perm_excess` | 多 `issues: write` | `permissions_drift`（`excess`） |
| `perm_missing` | task 缺 `issues: read` | `permissions_drift`（`missing`） |
| `perm_toplevel` | 頂層 `permissions: {contents: read}` | `permissions_drift`（`toplevel`） |
| `perm_toplevel_legacy` | 只有 `legacy` job 的舊入口檔，頂層 `permissions: {contents: read}` | `legacy_entry`＋`permissions_drift`（`toplevel`，warn）；無 job 層 `excess`／`missing`（L-8） |
| `read_failed` | 快照標 `read_failed` | 列 `read_failed`、exit 3；與漂移並存時 exit 4（C-19） |

**代碼 → 契約 → fixture 對照**（每個 §3 代碼；快照層＝以手寫 `snapshot.json` 測，不經讀取層）：

| 代碼 | 契約 | fixture／測試層 |
|---|---|---|
| `read_failed` | C-17、C-19、C-22、C-23、C-31、C-32 | `read_failed`；讀取層測試（`FakeGh`） |
| `file_skipped` | C-5、C-32 | `huge` |
| `no_caller` | C-12 | `no_caller` |
| `unparseable` | C-2、C-5、C-28 | `unparseable_anchor`、`dup_job`、`field_malformed`、`invalid_fields`（`empty_file` fixture 屬 C-4 的 `ignored`，不產生此代碼；`scalar_symbols` 是反例：不得產生） |
| `unknown_entry` | C-6 | `unknown_entry` |
| `unknown_with_key` | C-27 | `unknown_with` |
| `legacy_entry` | C-13 | `legacy_entry` |
| `job_shape` | C-12 | `task_only`、`job_extra` |
| `pin_invalid` | C-7 | `short_sha`、`floating_ref`、`ref_mismatch`、`qmetrics_missing`、`qmetrics_tag` |
| `pin_split` | C-8、C-20 | `pin_split` |
| `pin_not_allowed` | C-8 | `pin_not_allowed` |
| `pin_stale` | C-9 | `stale_behind`、`stale_not_ancestor`、`stale_ahead`、`stale_unknown`（快照層） |
| `gate_missing` | C-10、C-11、C-20 | `gate_missing` |
| `gate_nonstandard` | C-10、C-11、C-16（政策）、C-20 | `gate_roles`、`gate_roles_invalid`、`gate_nonstandard_nested_or`、`gate_nonstandard_append`、`gate_nonstandard_clauses`、`gate_nonstandard_single`、`gate_nonstandard_nonascii`、`gate_nonstandard_dq`、`gate_nonstandard_unparseable_if`、`gate_digest_waived`（`gate_wrapper_ok` 與 `gate_roles` 的第 1 檔為反例：不得產生） |
| `issue_trigger_missing` | C-26 | `no_issues_trigger`、`on_scalar` |
| `if_differs` | C-14（含抑制規則）、C-18（`by_code` 補 0） | `if_differs`、`if_differs_suppressed` |
| `cron_differs`、`cron_if_mismatch` | C-14 | `cron_drift` |
| `runs_on_differs` | C-14 | `runs_on_custom` |
| `permissions_drift` | C-14 | `perm_excess`、`perm_missing`、`perm_toplevel`、`perm_toplevel_legacy` |

**層級**：
1. 純函式單元測試：`wfparse`（C-1～C-3，含 `empty_file` 直接呼叫）、`normalize_if`／`analyze_gate`（C-10，§2.4 變形表逐列表驅動，含性質測試）、`extract_jobs`、`sanitize`（C-28）、各條規則函式（C-6～C-14、C-26、C-27）。
2. 對照測試：C-1 以 PyYAML（測試專用；已是 dev 相依）搭**移除隱式解析器的 loader** 對照；`parse_workflow` 與 oracle 對範本、periodic.md 範例、全部 `ok` 類 fixture 結果相同。
3. fuzz 式（C-3）：固定種子 `random.Random(139)`，對每個 fixture 做截斷、位元組突變、行重排、縮排增減各數百次；只斷言「只出現 dict 或 `ParseError`」與時限；不引入 hypothesis。
4. 引擎與 CLI 測試：C-4、C-5（含 `too_large` 的 role 與無 `unparseable`）、C-15～C-20、C-25、C-29、C-33（含 `mcqweekly.safety` 重新匯出的同一性）；`mcq-report drift` 走 `main(argv)`，檢查 exit code、stderr 單行格式、輸出位元組。
5. 讀取層測試（C-21～C-24、C-31、C-32）：沿用 `FakeGh`（文字與二進位 runner）、假時鐘、假 sleeper，零網路；`tests/test_weekly_collect_callers.py`。
6. 邊界測試（C-30）：**新增** `tests/test_mcqreport_imports.py`，`ast` 掃描全 `src/mcqreport/`。

驗收門檻（覆蓋率、CI 時限）由 PM 定。

### 10.3 實作切分建議（3 個 PR，依序）

1. **PR-1：`wfparse`**（`src/mcqreport/wfparse.py`、`tests/test_wfparse.py`、fixtures 的 YAML 子集部分）：C-1～C-3。無 CLI、無行為變更。
2. **PR-2：引擎與 CLI**（`private_path.py`［自 `mcqweekly/safety.py` 搬入並重新匯出，行為不變］、`drift_policy.py`、`drift_rules.py`、`drift.py`、`mcq-report drift`、fixtures 與政策、`tests/test_drift.py`、`tests/test_mcqreport_imports.py`）：C-4～C-20、C-25～C-30、C-33。此 PR 結束時已可對手工快照使用，驗收 C-20 即在此。規則表可再切成「PR-2a：引擎＋pin／job／legacy 規則」與「PR-2b：閘門、permissions、cron、with 規則」（規則表使兩者互不修改對方，C-29），由 PM 看容量定。
3. **PR-3：讀取層與一站式**（`collect_callers.py`、`mcq-weekly collect-callers`、`tests/test_weekly_collect_callers.py`、文件更新 §9；先升 `_artifacts` 兩個私有名稱）：C-21～C-24（必要部分）、C-31、C-32、C-34（讀取層部分）。
   - **PR-3b（可選，有需求再做）**：blob 快取（C-22 暖快取）與 `--offline`（C-24 離線）。

PR-1 與 PR-2 可由不同實作者；PR-3 依賴 PR-1／PR-2 的介面。排序由 PM 定。

### 10.4 首跑政策與預期計數（合成情境）

**用意**：預設政策是「嚴格」的；真實專案群通常**同時**有 code／task 不同 pin、自架 runner、錯開的 cron，因此以預設政策首跑會在幾乎每個 repo 產生 warn，exit 4 是**預期結果**，不是工具壞了。首跑前先準備政策，才看得到真正的漂移。

**合成情境**（10 個 repo；全部數字為示意，非真實計數）：

| 情境 | 數量 | 預設政策下的 finding |
|---|---|---|
| code／task 在同 repo 且 pin 不同 | 6 | 各 1 個 `pin_split`（warn） |
| 使用自架 runner 標籤 `acme-runner` | 5 repo（各 2 job） | 10 個 `runs_on_differs`（warn） |
| 排程錯開（cron 不同於範本） | 3 | 3 個 `cron_differs`（warn） |
| 只有 task job（刻意不收 code） | 2 | 2 個 `job_shape`（missing，error）——需 `expected_jobs: ["task"]` |
| task 缺作者閘門 | 1 | 1 個 `gate_missing`（error）——**真漂移，不應被白名單掉** |
| task 閘門不是範本寫法（額外條件、角色多出等） | 1 | 1 個 `gate_nonstandard`（error）——真漂移；人工讀過原文確屬合理才以該 repo 的 `if_digests` 逐字核可 |
| 仍用舊入口 | 1 | 1 個 `legacy_entry`（error）——真漂移 |

預設政策 → 19 個 warn（6＋10＋3）＋5 個 error（2＋1＋1＋1）；`--fail-on warn` 下 exit 4。

**首跑建議政策**（放在營運面私有位置）：

1. `defaults.pin_groups: []`（接受 code／task 不同 pin；各 job 仍受 `pin_invalid`、`pin_stale` 約束）。
2. `defaults.runs_on: ["acme-runner"]`（把已知合理的自架標籤放進白名單；**每個** repo 的標籤都要列，否則每個 job 一筆 warn）。
3. 逐 repo 設 `expected_jobs`（只收 task 的 repo 列 `["task"]`）；`cron_allow` 列出已知錯開的 cron，或對 `cron_differs` 以 waiver 附理由。
4. 初期用 `--fail-on error`；等 warn 噪音收斂再改回 `warn`。
5. **不要**為了讓 exit 變 0 而 waiver `gate_missing`／`gate_nonstandard`／`legacy_entry`——它們正是這個工具要抓的；`gate_nonstandard` 只有在人工讀過 `if` 原文後，才以該 repo 的 `if_digests`（附理由）逐字核可。

套用後的預期：上面情境剩下 `gate_missing`×1、`gate_nonstandard`×1、`legacy_entry`×1 三個 error，exit 4；其餘為 0。

### 10.5 真實驗收步驟（不寫進公開文件的細節只在營運面留存）

1. 在 git 工作樹外建立 `repos.json`（N 個專案 repo）與 `policy.json`；依 §10.4 先用保守政策。
2. `mcq-weekly collect-callers --repos … --policy … --latest-ref <最新 tag> --work <樹外私有目錄> --collect-only`；記下 `run.json` 的 `gh_calls`（預期 §5.2 的範圍：N=10 約 50–80）與耗時。
3. 若已實作 PR-3b：同一 `--work` 重跑一次（暖快取），取檔呼叫應為 0（只剩列目錄＋compare）。
4. 跑完整比對；人工逐列核對報告與實際 workflow 檔：pin 分布與已知的分裂種數一致、已知缺閘門的 repo 出現 `gate_missing`、已知非範本閘門的出現 `gate_nonstandard`、已知的舊入口出現 `legacy_entry`；沒有 traceback。
5. 若已實作 PR-3b：`--offline` 換一份政策重算，位元組可重現；否則以 `mcq-report drift --snapshot` 對同一快照重算。
6. 確認任何 repo 在驗收前後無寫入（由 repo 端 audit／push 事件確認；本工具 argv 已有 C-21 守住）。
7. 驗收紀錄與公開文件只寫「N 個專案 repo」與計數，不寫名稱。
8. **已知未覆蓋**（rev139f L-4）：以 `git clone`／`pip install` 取用 MCQ 的非 `uses:` 消費者檔（§11 #11）會被解析為 caller、無 job、無 finding；驗收紀錄寫「已知未覆蓋：N 個」，不當作通過的證據。

---

## 11. 需要決定的事

| # | 事項 | 選項 | 建議 |
|---|---|---|---|
| 1 | 預設 `pin_groups` | A：`[["code","task"]]`（預設嚴格，營運面政策再放寬）／B：預設 `[]` | **A**。現況 code／task 不同 pin 已被裁示可接受，由營運面政策檔以 `pin_groups: []` 表達；預設嚴格讓新 repo 不會默默分裂。**範本本身即分裂（其 code 與 task 兩個 job 各自 pin 不同的 reusable），故範本自檢政策另定**（C-25 指定 `pin_groups: []`），不是預設政策的例外 |
| 2 | `max_behind` 預設與 `--fail-on` 預設 | 預設 50 與 `warn`／預設較大（如 200）／`--fail-on error` | **50＋`warn`**；上線初期可先 `--fail-on error` 看一輪實際分布再收緊 |
| 3 | 取檔範圍 | A：取所有 `.yml`／`.yaml`（上限 20，含文字預掃）／B：只取政策指名的檔 | **A**：目的就是找出未知的舊入口；成本約每 repo 多 2–3 次呼叫 |
| 4 | 讀取層與範本的來源 | A：範本取自最新 ref（本設計）／B：範本取自政策指定的 pin | **A**；B 可日後以 `--template` 覆寫達成 |
| 5 | 報告匿名化版本（`repo`→`repo-NN`） | 不做（本設計）／做 | **不做**；出現對外發佈需求再加（schema 已有 `repo` 欄，可無破壞擴充） |
| 6 | 政策檔存放位置 | 營運面私有 repo／`--work` 旁／本 repo | **營運面私有 repo**；本 repo 只放合成範例 |
| 7 | 新增 `contents: read` 授權 | 擴充現有彙總身分／另開一個只讀身分 | 營運面決定；建議**另開只讀身分**，不擴大 `collect` 的身分。**未授權／無權限的私有 repo 會得到 403 或 404（視身分而定，未驗）**——本設計以 §5.1 的 `repos/{repo}` 確認處理，不把 404 當成「沒有 workflow」 |
| 8 | waiver 沒有到期日 | 不做／加 `until`（需 `--as-of` 輸入，因工具不讀時鐘） | v1 **不做**；之後以 `--as-of` 增補，與 `arch-weekly` 不讀時鐘的原則一致 |
| 9 | 一站式命名 | `collect-callers`（與 `collect-code` 對稱）／`check-callers` | **`collect-callers`** |
| 10 | 預設分支以外的 caller | 不處理（本設計，文件載明）／加 `--ref` | **不處理**；等實際需求 |
| 11 | 非 `uses:` 的 MCQ 消費者（`git clone --branch`、`git+https://…@`、`pip install …@`） | 納入 v1 掃描／v1 不納入 | **v1 不納入**。原因：這類寫法沒有統一語法（任意 shell 字串、硬編 SHA 核對、不同 tag 命名），要可靠辨識需要另一套規則與誤報管理，而 `uses:` 已涵蓋官方呼叫端；納入會讓 §2.1「只解讀指向 MCQ 的 job」的隱私與誤報邊界失效。**未來接口**：`DEFAULT_RULES` 增列「消費者辨識」規則（輸入為已預掃的檔文字，輸出 `pin_split`／`pin_stale` 同型 finding），引擎與政策 schema 不變（OCP，D9）；屆時需另開單與設計 |
| 12 | exit code 設計 | 3＝漂移＋不完整共用／3＝不完整、4＝漂移 | **後者**（PM 已選）；同時成立 4 優先（§4.5） |
| 13 | 閘門判定規則 | 精確比對＋逐 repo `if_digests`（本設計，PM 裁決）／繼續擴充辨識分類 | **精確比對**。代價：形狀與範本不同的等價寫法（例如 `contains` 引數換序、子句內多餘括號、外層加 `always() &&`、多一個 `push` 子句）會報 error，需 `if_digests`；子句順序、子句外括號、空白、整體 `${{ }}` 外殼、角色順序與重複不在此列（正規化處理）。範本的 `if` 有三個頂層子句（issues、schedule、dispatch），所以比對對象是**整個 `if` 的子句集合**，不是單一 issues 子句。真實 caller 重跑（第五輪自查，10 個快照）：7 個 `ok`，3 個 `gate_nonstandard`（皆為真實差異：多一個 bot 登入例外子句且少 `CONTRIBUTOR`；task job 沒有作者閘門 ×2），無新增噪音 |
| 14 | `if_digests` 項目形狀 | 純 hex 清單／`[{sha256, reason}]`（我的建議） | **`[{sha256, reason}]`**，與 D6「覆寫必須附理由」一致（§2.4.2 漏洞 (i)）；待 PM 確認 |
| 15 | 離線輸出位置檢查的實作位置 | 搬 `private_location` 到 `mcqreport`（本設計）／在 `mcqreport` 另寫並以測試對齊／放 CLI 共用層 | **搬入 `mcqreport/private_path.py`**，`mcqweekly.safety` 重新匯出（D11）；唯一代價是動既有 `safety.py` 一個檔（行為不變） |
| 16 | 缺角色的嚴重度 | 缺任何角色皆 error／只缺核心角色 error，其餘為收窄的 ok（本設計） | **後者**：閘門只收窄是安全的，但缺 `OWNER`／`MEMBER`／`COLLABORATOR` 代表合法作者的 issue 不會被收；要求更嚴者可用 `gate_roles_allowed` 縮小 `A`（`A` 只能是四個正式角色的非空子集，§4.2；`core` ＝ `{OWNER, MEMBER, COLLABORATOR} ∩ A`） |

### 風險與未決（由誰決定）

- 閘門判定（§2.4）是對範本的**精確比對**：任何其他寫法（包含各 repo 合理的改寫，例如多一個 `push` 子句、或與範本只差括號位置的等價寫法）都是 `gate_nonstandard`（error）——這是刻意的 fail-loud，**誤報成本由營運面以逐 repo、附理由的 `if_digests` 吸收**，不由工具擴充辨識規則（擴充辨識＝重新引入分類步驟）。是否接受某個非範本寫法，由 PM 與營運面逐案決定；首輪結果若誤報太多，先調整範本或 caller，而不是放寬比對。`gate_roles_allowed` **只能收窄**（四個正式角色的非空子集；其他值 `bad_policy`），所以政策無法讓 `NONE` 變成合法，放寬一律走可稽核的 `if_digests`。
- `contents` API 取到的是預設分支；範本檔名／入口檔名若日後改名，`drift` 的 §2.1 清單要同步（以 C-25 的範本自檢鎖住範本，入口清單改動屬契約變更，需架構師審）。
- compare API 對極舊 pin 可能回 404／422，記為 `unknown_pin`（視為 error）；是否需要降級為 warn，待首輪實測。
- 現有彙總身分只授權 `actions`／`issues` read；未新增 `contents: read` 前，本工具對私有 repo 會得到 403 或 404，成為 `read_failed`，不能驗收（#7，營運面）。
- 呼叫端 job 若使用 `strategy.matrix`，解析忽略 `strategy`，pin 檢查仍是 per job 正確，但「job 數」與實際執行數不同（記錄即可）。
- `qmetrics_not_sha` 維持 warn（docs 允許 tag）；若 PM 想收緊為 error，是 `pin_invalid` 一處 reason 嚴重度的改動。

---

## 審查回應（rev139d → 本修訂）

> 本節與下一節使用的是**當時**草稿的代碼名稱；第四輪起三個閘門代碼已收斂為 `gate_nonstandard`（見最後一節）。

| 審查編號 | 怎麼改 | 章節 |
|---|---|---|
| **H1** 閘門放寬被判 ok | issues 子句必須完全符合範本形狀 G；任何額外 `\|\|`／條件／未知頂層子句 → `relaxed`（新碼 `gate_relaxed`，error，**不接受 `if_digests`**、只能 waiver）；辨識不了維持 `unrecognized`（warn，可 `if_digests`）；頂層額外子句須證明在 issue 事件為假（schedule／push／dispatch 合取項）才算安全；fixture `gate_relaxed_or`／`gate_relaxed_and`、契約 C-10、C-11、C-20 | §2.4、§3、§3.2、§10.1、§10.2 |
| **H2** C-25 與預設 pin_groups 矛盾 | 預設維持嚴格；C-25 指定自檢政策 `pin_groups: []`＋說明（範本 code／task 本即不同 pin）；§11 #1 補「範本本身即分裂，自檢政策另定」 | §10.1 C-25、§11 #1 |
| **M1** 欄位未驗證 | 新增 §3.2：每個回寫欄位的 enum／正則＋長度上限，不符 `"<invalid>"`＋`unparseable(field_malformed)`；`detail` 允許鍵逐碼列明；驗證集中於引擎 `sanitize`；C-28 對每欄位測合法字集與長度（原 C-18 的原文斷言併入） | §0 D7、§2.3、§3.2、§7、§10.1 C-18、C-28 |
| **M2** `too_large` 判 unparseable | 改 `role: "unknown"`＋`file_skipped`（info），先判大小再預掃，不解析；`wfparse.too_large` 只是直接呼叫的防線；C-5 與 fixture `huge` 同步 | §2.1、§2.2、§3、§4.4、§10.1 C-5、§10.2 |
| **M3** PyYAML oracle | oracle＝移除除 `null` 外全部隱式解析器的 `SafeLoader` 子類；C-1 文字寫明；層級 2 同步 | §10.1 C-1、§10.2 層級 2 |
| **M4** 代碼數與可測性 | 以實際為準：原 27 碼（brief 的 25 為契約數），合併後 **22 碼**、契約 **32 條**；補「代碼→契約→fixture」對照表；`if_differs` 歸 C-14（fixture `if_differs`）、`field_malformed` 併入 `unparseable`（C-28、fixture `field_malformed`）；C-4、C-5 補進層級 4；快照層（`pin_stale`）明列為手寫快照測試 | §3、§10.1、§10.2 |
| **M5** exit code | `0`／`2`／`3`（讀取不完整，同 collect-code）／`4`（漂移）；同時成立 **4 優先**，`summary` 兩訊號都記；§4.5 改寫實況（`arch-weekly` 無 exit 3）；`read_failed`、`file_skipped` 不計入漂移 | §0 D8、§4.4、§4.5、§8、§10.1 C-19、§11 #12 |
| **M6** 404 | 列目錄 404 再以 `repos/{repo}` 確認（每 repo 一次、計入額度）；確認不了 → `read_failed(not_found_or_no_access)`；§11 #7 改為「403 或 404，視身分而定（未驗）」；`gh` 形狀增為五種（取範本與取檔同形，rev139e L-1 更正） | §5.1、§5.2、§5.5、§6、§10.1 C-21、C-31、§11 #7 |
| **M7** issues 觸發消失 | 新增 `issue_trigger_missing`（error，reason `no_on_issues`／`no_issues_clause`）；`not_applicable` 只限範本同 kind 本身也非 `ok` | §2.4、§3、§10.1 C-26 |
| **M8** `with` 鍵 | 新增 `unknown_with_key`（error）；合法鍵取自範本 reusable 的 `workflow_call.inputs`，故快照新增兩個 reusable 檔（取檔 +2） | §3、§3.3、§4.3、§5.1、§10.1 C-27 |
| **M9** 非 `uses:` 消費者 | v1 非目標：§0 非目標、§2.1 文件化；§11 #11 決定「v1 不納入」附原因與未來接口（規則表增列辨識規則） | §0、§2.1、§9、§11 #11 |
| **M10** 收斂與 OCP | 27→22 碼（合併表於 §3 末）；`rules`＝`(代碼, 條件函式)` 表（`drift_rules.DEFAULT_RULES`），引擎集中做 detail 過濾／waiver，C-29 驗證可注入；per-kind `max_behind` 移除；blob 快取與 `--offline` 標為 PR-3b 可選；PR 切分調整（PR-2 可拆 a／b、PR-3b） | §0 D9、§1、§3、§3.1、§5、§7、§10.1 C-29、§10.3 |
| **M11** 邊界測試 | 新增 AST import 測試（全 `src/mcqreport/` 禁 `mcqweekly`／`qmetrics`／`taskquality`；新模組加 stdlib 白名單與時鐘呼叫禁用），不再說「沿用」 | §0 D1、§1.2、§10.1 C-30、§10.2 層級 6 |
| **L1** 路徑與大小 | 列目錄 `name` 須符合 `^[A-Za-z0-9._-]+\.ya?ml$` 且不以 `.` 開頭（不符丟棄）；blob sha `^[0-9a-f]{40}$`；組裝路徑 `resolve` 確認在目標下；新增 `--max-bytes`（1024–262144），超過判 `too_large`；快照驗證同步 | §4.3、§5、§5.1、§5.3、§10.1 C-17、C-32 |
| 另補：§10.4 首跑政策 | 新增合成情境的預期計數與建議政策（`pin_groups: []`、`runs_on` 白名單、`expected_jobs`、`--fail-on error`；不得 waiver 真漂移）；原 §10.4 驗收步驟順延為 §10.5 | §10.4、§10.5 |
| 另補：§5.2 pin 數 | 「已見約 4–5」更正為「典型 3–5」並說明範本自身即兩個不同 pin；P 上限 `MAX_COMPARE` 30，最壞額度重算為約 255（rev139e M-2 已更正，見下表） | §3.1、§5.2 |
| L2（順手） | 政策列舉值明列（`legacy`、`gate.mode`）；`runs_on` 範例改為單一標籤 `"acme-runner"` | §4.2 |
| L3（順手） | PR-3 開頭先把 `_artifacts` 兩個私有名稱升為公開或移到 `fsio` | §1.2、§10.3 |
| L4（順手） | `has_issues_trigger` 來源寫明；最壞額度的 P 上限；matrix 記錄；其餘措辭隨 M5 修正 | §2.4、§3.1、§5.2、風險與未決 |

---

## 審查回應（rev139e → 本修訂 r3）

| 審查編號 | 怎麼改 | 章節 |
|---|---|---|
| **H-1** 放寬閘門落到可被摘要接受的 `unrecognized` | 採建議 (a)：§2.4 改為「子句分類（gate／safe／relaxed／missing／assoc_other）→ 整體判斷順序」；`unrecognized` 只留給「整個 `if` 只有一個子句、提到 `author_association` 但不是 G」，`n > 1` 時任何 `assoc_other` 一律 `relaxed`。`fromJSON` 雙引號等純形式差異**不正規化**（GitHub 運算式字串只用單引號，替它背書無依據）：單獨成子句 → `unrecognized`、與別的子句並列 → `relaxed`。補 12 列範例表；fixture `gate_relaxed_author_or`／`_author_ne`／`_dq_or`（V8／V9／V10 型）、`gate_unrecognized_dq`；C-10、C-11、§3 `gate_relaxed`／`gate_unrecognized` 列、風險段文字一致 | §2.4、§3、§10.1 C-10／C-11、§10.2、風險與未決 |
| **H-2** 空檔矛盾、不存在的 `caller_file` | 採 (a)：0 位元組與「只有空白／整行註解」的檔 → `ignored`；刪除 `caller_file` 引用；`empty_file` 註明只在 `parse_workflow` 直接呼叫時出現；§3 `unparseable` 列與 `parse_code` 允許值同步；fixture `empty_file` 預期改 `ignored`；`unparseable` 對照列不再含 `empty_file` | §2.1.2、§2.2、§3、§3.2、§10.1 C-2／C-4／C-5、§10.2 |
| **M-1** 「不寫任何輸出檔」與 run 目錄矛盾 | 可預先判定的 exit 2（參數、`--work`、政策 schema 與 repo 鍵⊆`--repos`、`bad_latest_ref`、`bad_template`）全部排在建立 run 目錄之前（範本在記憶體驗證）；寫入用 `runs/<NNN>.partial`、完成後更名；§4.5 改寫為離線／一站式各自的保證；§6 流程重寫；C-24 加對應斷言（0 次 `gh`、無 run 目錄、`out.json` 不動） | §4.2、§4.5、§5、§5.3、§6、§10.1 C-19／C-24 |
| **M-2** 額度最壞值 | 改為通式 `2R + R×F_max + 4 + 30`；預設 F=20 → 10＋10＋200＋4＋30＝**254**；F=50 → 10＋10＋500＋4＋30＝**554**（審查報告寫 564，算式實為 554，以此為準）；補耗時與門檻說明 | §5.2 |
| **M-3** `if_differs` 孤兒 | 補進 C-14（含抑制：同 job 已有 `gate_missing`／`gate_relaxed`／`gate_unrecognized`／`gate_roles_differ`／`issue_trigger_missing`、摘要命中 `if_digests`、`legacy` 不適用）；§3 `if_differs` 列列出代碼；fixture `if_differs_suppressed`；代碼對照表更新 | §3、§10.1 C-14、§10.2 |
| **M-4** 純量內 `!`、`&`、`*` | 定義為「只有 token 第一個字元才算標籤／錨點／別名」；新增「純量內符號」段，說明真實資料常見的 `${{ !cancelled() }}` 現在視為純量；C-1 加合法 fixture、C-2 加 token 開頭拒絕例；fixture `scalar_symbols` | §2.2、§10.1 C-1／C-2、§10.2 |
| **L-1** 形狀數 | C-21 改「五種」，註明取範本與取檔同形；M6 歷史列同步 | §10.1 C-21、審查回應（前輪） |
| **L-2** 語意不通句 | 改為：列目錄 401／403 → `not_found_or_no_access`；其他非 2xx／網路錯 → `list_failed`；stderr 只印代碼與計數；C-31 加對應斷言 | §5.1、§10.1 C-31 |
| **L-3** `on` 純量／序列 | 事件名集合與 `has_issues_trigger` 依形狀取（映射看鍵、純量看值、序列看元素）；C-10、C-26、fixture `on_scalar` | §2.1.5、§10.1 C-10／C-26、§10.2 |
| **L-4** 括號順序 | 定「先剝整個 `if` 的外層括號、再切 `\|\|`、各子句再各剝一次」；`(A) \|\| (B)` 不整體剝；範例表與 fixture `gate_paren_whole`（V11 → `ok`） | §2.4、§10.2 |
| **L-5** compare `behind` | 新增 `pin_stale` reason `ahead_of_latest`（warn；pin 比 `--latest-ref` 新，多半是 latest 傳太舊）；列出 `identical`／`ahead`／`diverged`／`behind` 完整對應；快照 `behind.status` 與 `detail` 允許值同步；fixture `stale_ahead` | §3、§3.1、§3.2、§4.3、§10.1 C-9 |
| **L-6** 真實名稱範例 | §4.2、§4.3、§4.4 的 `mcq_repo` 改合成 `acme/quality-tool` | §4.2–§4.4 |
| **L-7** relaxed 時角色資訊 | `roles` 在有 gate 子句時即計算；`relaxed` 只報 `gate_relaxed`，角色放 `detail.roles` 與 `jobs[].gate.roles`，不另報 `gate_roles_differ`；fixture `gate_relaxed_roles` | §2.4、§3、§3.2、§4.4、§10.1 C-11 |
| **L-8** `toplevel` 範圍 | 適用所有解析成功且 `role` 為 `caller`／`legacy` 的檔（含舊入口檔），job 層 `excess`／`missing` 仍只看有範本的 kind；fixture `perm_toplevel_legacy` | §3、§10.1 C-14、§10.2 |

---

## 審查回應（rev139f → 本修訂 r4）

> 本節是**歷史紀錄**，使用 r4 的名稱（`GATE_REFERENCE`、「步驟 N」、`N2`）；r5 起 §2.4 改為範本三子句的集合比對與 N-／G- 步驟，以 §2.4 為準。

PM 決定停止「逐一辨識變形」，改為結構上沒有分類步驟的精確比對（D10、§2.4）。下表的「舊代碼」指前三輪草稿的 `gate_relaxed`、`gate_unrecognized`、`gate_roles_differ`，已收斂為 `gate_nonstandard`（代碼共 22 → 20）。

| 審查編號 | 怎麼改 | 章節 |
|---|---|---|
| **H-A** 單一子句的 `unrecognized` 可以是放寬且可被摘要接受 | 取消「子句分類」與 `unrecognized`：正規化後與 `GATE_REFERENCE` 逐字相同才 `ok`，其餘（含 X1–X5）一律 `gate_nonstandard`（`not_exact`）；變形表 12 列逐一給確定結果；§2.4.1 論證接受集合是有限參數族；性質測試（C-10）鎖住「ok ⇒ `N2` 等於常數」 | §2.4、§2.4.1、§3、§10.1 C-10／C-11 |
| **H-B** 角色多出只報 warn、`--fail-on error` 放行 | 角色多於允許集合 → `gate_nonstandard`（`roles_extra`，error）；移除所有「只報 warn」路徑；缺核心角色 → `roles_missing`（error），只缺非核心角色是收窄的 ok（§11 #16）；C-11 斷言 `--fail-on error` 下 exit 4；fixture `gate_roles` | §2.4 步驟 5、§3、§10.1 C-11、§10.2、§11 #16 |
| **H-C** 離線 `--out`／`--md` 沒有 git 樹外檢查 | `private_location` 搬入 `mcqreport/private_path.py`（`mcqweekly.safety` 重新匯出同一物件，D11），`mcq-report drift` 寫檔前檢查兩個輸出路徑，樹內 → exit 2 `private_in_repo` 且都不寫；C-33（含混合情形、symlink、尚不存在的路徑、物件同一性） | §0 D7／D11、§1.1、§1.2、§4.1、§7、§10.1 C-33、§11 #15 |
| **M-1** 錯誤碼與 `detail` 值無契約 | 新增 C-34（每個 exit 2 碼、`read_failed` 原因、parse code 各有觸發測試）；C-2 列舉補 `bad_indent`、`bad_scalar`、`not_a_mapping` | §10.1 C-2、C-34 |
| **M-2** `${{ }}` 內 `#` 與 oracle 衝突 | 改採 YAML 規則（` #` 起註解，包含 `${{ }}` 內）；截斷後 `${{` 不平衡 → `unparseable_if`；C-1 加例、fixture `scalar_hash_in_expr` | §2.2、§10.1 C-1、§10.2 |
| **M-3** 403 可能是速率限制 | 403／429 先以 `Pacer` 既有偵測判斷，命中 → `rate_limited` 中止；未命中才 `not_found_or_no_access`；C-31 補斷言；標明為推論未驗 | §5.1、§10.1 C-31 |
| **L-1** §10.4 warn 數字 | 改為 19 個 warn（6＋10＋3）＋5 個 error，並列出算式 | §10.4 |
| **L-2** 暖快取列漏 4 次 | 改為「10＋4（範本也快取則 0）＋P」 | §5.2 |
| **L-3** `${{ G }}` 外層包裝誤報 | 正規化步驟 2(b) 剝整體 `${{ }}` 外殼；變形表第 2 列 | §2.4 |
| **L-4** 非 `uses:` 消費者未在驗收提及 | §10.5 加「已知未覆蓋：N 個」 | §10.5 |
| PM 裁決：唯一豁免＝`if_digests` | 逐 repo、`[{sha256, reason}]`、對任何 `gate_nonstandard` 生效、`gate_missing` 不可；`summary.waived_digests` 逐筆列出；§2.4.2 檢驗「後門」論證並列四個漏洞與取捨 | §2.4.2、§3.2、§4.2、§4.4、§10.1 C-11、§11 #14 |
| 設計層發現：範本 `if` 含 schedule 子句 | brief 以為範本閘門是單一 issues 子句；實際 task `if` 是 `(issues 子句) \|\| schedule 子句`，故 `GATE_REFERENCE` 為整個 `if`（含 `<CRON>` 槽），C-25 加 golden 鎖 | §2.4、§10.1 C-25、§11 #13 |

---

## 審查回應（rev139g → 本修訂 r5；第五輪，最後一輪設計修訂）

本輪把 §2.4 寫成**規範性、可逐步機械執行**的規格（N-1…N-7、G-1…G-9：每步有輸入、輸出與失敗去向），不再留「由實作判斷」的空隙。規格以獨立的 stdlib 腳本逐字實作並自查（腳本不進 repo、本文件不引用它）：80 個變形（含審查報告 R-1／R-2／R-3／R-4／R-5 的全部重現輸入、30 個以上新構造的放寬變形）預期結果全部相符，**0 個「`ok` 但語意更寬」**；變形突變 30000 筆中所有 `ok` 皆為 `{G, S, D}` 三種子句的集合且角色 ⊆ 四個正式角色；範本本身判 `ok`；10 個真實 caller 快照為 7 個 `ok`、3 個 `gate_nonstandard`（皆真實差異）。

| 審查編號 | 怎麼改 | 章節 |
|---|---|---|
| **R-1**（高）角色清單 S 的擷取未定義，`NONE` 判 ok | G-6 寫死擷取法：只接受恰好一個 `contains(fromJSON('<JSON 陣列>'), github.event.issue.author_association)` 形狀；`<JSON 陣列>` 以 JSON 解析（失敗或非陣列 → `roles_unparseable`）；元素必須是字串且逐字（大小寫敏感）屬於四個正式角色名，空陣列亦然，否則 `roles_invalid`；去重後比較；明禁以正則掃原文。新 reason `roles_unparseable`、`roles_invalid`；變形表第 10–13 列；fixture `gate_roles_invalid`、`gate_roles`（NONE 改 `roles_invalid`）；C-10(d)、C-11 | §2.4 G-6、§2.4.1(3)、§3、§3.2、§10.1、§10.2 |
| **R-2**（高）範本自己被判 `bad_template` | 範本 task `if` 有三個頂層子句；§2.4 列出切出的子句表（`G`／`S`／`D`，合成寫法）：`D` 為逐字固定子句、`S` 為 cron 槽、`G` 為角色槽；caller 的子句集合必須恰等於範本三子句（順序、重複不拘；每個子句只能是三種形狀之一）；N-6 切子句、G-4／G-5 比對；`GATE_REFERENCE` 單一字串改為 `GATE_CLAUSES`；C-25 golden 改為比對完整 `if` 的三子句，且範本自身 `ok`；變形表第 1 列（範本本身）與第 14 列（缺子句） | §2.4、§2.4.1(1)(5)、§7、§10.1 C-25、§11 #13 |
| **R-3**（高）政策 `gate_roles_allowed` 可讓 `NONE` 判 ok 且不留痕 | 採審查建議 (a) 的強形：`gate_roles_allowed` 只能是四個正式角色名的非空子集，其他（含 `NONE`、空集合、非陣列、小寫）→ exit 2 `bad_policy`；因此 caller 角色 ⊆ `A` ⊆ 四個正式角色，`ok` 不可能含 `NONE`；放寬只能走 `if_digests`（可稽核）；C-16 補案例；fixture `policy_bad_roles`；變形表政策列 | §2.4 G-7 與「政策只收窄」、§2.4.1(4)、§4.2、§10.1 C-11／C-16、§10.2、§11 #16 |
| **R-4**（中）空白折疊用 Unicode `isspace()` | N-1 只允許 ASCII 空白（space、tab、`\r`、`\n`）與可見 ASCII；N-3 只折 ASCII 空白；運算式位置的其他字元（NBSP、U+3000、零寬、全形括號、控制字元）→ `non_ascii_in_expr`；字面量內不檢查、原樣保留；§2.3 不再折疊空白；fixture `gate_nonstandard_nonascii`、變形表第 26–27 列 | §2.3、§2.4 N-1／N-3、§2.4.1(2)、§3、§3.2、§10.2 |
| **R-5**（中）雙引號 `fromJSON` 改寫讓載入失敗的 `if` 判 ok | N-2：只在「`fromJSON(` 後緊接的 JSON 字串字面量、其後緊接 `)`、解碼後不含 `'` 且可被 JSON 解析」時改寫，否則 `quote_rewrite_unsafe`；改寫後仍須通過 G-6 的角色檢查；§2.4.1(2) 誠實標明這是唯一不保持語意的改寫（原文在 GitHub 上多半是載入失敗，fail-closed；推論未驗）；fixture `gate_nonstandard_dq`、變形表第 6、28 列 | §2.4 N-2、§2.4.1(2)、§3、§10.2 |
| **R-6**（中）原型與文件不一致 | 文件為規範：§2.4 的括號平衡、`${{ }}`、分隔、`${{` 不平衡的偵測（N-4／N-5）都由本節明寫；原型不在 repo、不被引用為依據；變形表重算（31 列＋政策列），並納入審查報告 R-1／R-2／R-3 的全部重現輸入（預期：R-1 的 `"N"`、小寫 `"none"` → `roles_invalid`；R-2 範本 → `ok`；R-3 政策 `NONE` → `bad_policy`） | §2.4、§10.1 C-10 |
| **L-1** 變形表一列併多種變形 | 拆成獨立列（第 15–18 列各自一個形狀） | §2.4 變形表 |
| **L-2** `a \|\| b && c` 型寫法 | 現在由 N-6 以頂層 `\|\|` 切子句處理（`&&` 優先序省括號寫法為 `ok`）；仍誤報的形狀列在 §2.4「誤報代價」並指向 `if_digests` | §2.4 |
| **L-3**（未改）`reason` 精確度 | 缺作者閘門的 caller 仍判 `not_exact`（缺子句）；嚴重度不變，不新增 reason | — |
| **L-4**（已答）摘要來源不碰撞 | §2.4.a 補一句：`n1` 重新正規化得自身，`n1 is None` 的原文不可能等於任何 `n1` | §2.4.a |
| 同步 | 代碼表（`gate_nonstandard` 的 8 個 reason）、§3.2 `detail`、§4.2、§4.4、§4.5、§7 簽名、C-10／C-11／C-16／C-25、fixture 與代碼→契約→fixture 對照、§11 #13／#16、風險段、§0 D10；`tests/test_public_names.py` 通過 | 全文 |

## 補述（#165：`quality.yml` 依範本規則處置）

完整設計見 `docs/design-notes/165-legacy-entry-drift.md`；此處只記對本文件的補述。

- **kind 依形狀分流**（165 D-1）：`quality.yml` 的 job 有 `with.qmetrics-ref` → `kind == quality`；沒有 → `legacy`；`with` 型別錯誤 → `quality`（已有 `unparseable` 在報）。`legacy` 之意義改為「缺 `qmetrics-ref` 的舊形狀，尚未遷移」。
- **`quality` 的檢查**（165 D-5、D-6）：`unknown_with_key`（七鍵）、`runs_on_differs`、job 層與檔級的有效權限（job 層明寫者優先，否則檔級頂層）、`pin_*` 沿用。檔級 `toplevel` 對「MCQ job 全為 `quality`、且頂層恰為 `{contents: read}`」不報。
- **輸出版號與升版規則**（165 D-3）：`build_drift` 輸出 `schema_version` 1→2；快照與 `mcq-caller-run` 記錄仍為 1（`SNAPSHOT_SCHEMA_VERSION`，快照輸入只接受 1）。**規則：新增列舉值、或既有值語意改變，輸出皆升版。** 下游須接受輸出 `schema_version` ∈ {1, 2}，`jobs[].kind` 值域為 {`code`,`task`,`legacy`,`quality`}。
- **不變**：政策鍵與格式、`legacy` 政策鍵、exit code、finding 代碼與 `by_code` 名單（無新代碼）；政策仍不能指名 `quality`（165 Q-3）。
