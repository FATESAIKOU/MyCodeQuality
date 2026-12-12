# 140 預設即慣例的常數：參數化與標明

狀態：設計草案（待非作者審查與 PM 決定）。基準：`main` 77fe7eb。本文件不改任何既有設計文件；需動既有文件處列在「需要決定的事」。

## 1. 範圍與原則

三組寫死的常數，處理方式不同：

| 組 | 常數 | 處理 |
|---|---|---|
| ① 放行 label | `src/qmetrics/gate.py:8` `ALLOW_LABEL = "quality:arch-ok"` | 參數化：CLI 旗標 `--allow-label`，預設不變 |
| ② 架構審查用語 | `src/taskquality/conventions.py:130` `STRUCTURE_NOTE_MARKERS`、`:134–135` `ARCH_ROLE_PREFIXES`／`ARCH_ROLE_SUFFIX` | 參數化：config 新鍵；內建 grammar 不再特判 |
| ③ 層級 label、④ 長檔名候選 | `src/mcqweekly/select.py:16,19`、`src/mcqweekly/run.py` `LEVELS`；`src/mcqweekly/shared.py:66–72` | **只做文件標明**，不改程式 |

頭條契約：**不改任何旗標、鍵的預設值下，所有既有輸出位元組相同**（`taskquality defaults` stdout、內建 `config_digest`、向量檔結果、gate 的輸出與 exit code、`score` 報告）。

## 2. 現況（含行號）

### 2.1 gate（組①）

- 使用點：`gate.py:58`（`ALLOW_LABEL in labels`）、`:59`（`notice: …; allowed by label quality:arch-ok`）、`:60`（`gate: FAIL …; an architect may allow it with label quality:arch-ok`）。`decide(file, event, labels_json)`（`gate.py:41`）簽名沒有 label 參數。
- CLI：`src/qmetrics/cli.py:27`（help 字串含 label 名）、`:203–204`（呼叫 `gate.decide`）。
- 文件：`README.md:14`、`:95`、`:108`；`.github/workflows/quality.yml:30–31`（`fail-on` input 說明）、`:114–116`（Gate step，只傳 `--labels-json`）。
- 測試：`tests/test_gate.py:8`（`OK = "quality:arch-ok"`）、`:58–59`（近似 label 不匹配的 parametrize：大小寫、前後綴、尾空白）。

### 2.2 架構審查用語（組②）

- `conventions.py:129` `VERDICT_LINE_PREFIX_RE = ^\S*審查：`（判斷「像審查行」以計 `unparsed`，`:174`）。
- `:130` `STRUCTURE_NOTE_MARKERS = ("架構", "結構")`：用於 `:201`（`note` 含任一標記 → `structure_note=True`，不論 grammar 是否內建；只要 pattern 有 `note` 群組）。
- `:133` `ARCH_VERDICT_PATTERN`（模型欄可省略的架構 pattern）、`:134–135` `ARCH_ROLE_PREFIXES`／`ARCH_ROLE_SUFFIX`、`:136` `ROLE_CAPTURE_RE = ^(\S*審查)：`。
- `:140` `is_builtin_grammar(config)`：`verdict_pattern` 逐字等於 `DEFAULT_CONFIG["verdict_pattern"]`。
- 兩處特判：
  - `:165` `arch = is_builtin_grammar(config) and _is_arch_role_line(line)`（`_is_arch_role_line`，`:146–154`）：內建 grammar 才做架構 pattern 分派；自訂 pattern 完全沒有架構審查（v0.7.1 行為）。
  - `:204` `v_kind == "other" and is_builtin_grammar(config)`：內建 grammar 才套「結論白名單守衛」（§4.1），自訂 pattern 不套。
- 全部引用點：只有 `conventions.py` 自己；測試在 `tests/test_conventions_lock.py`、`tests/test_review_line_vectors.py`（以 `DEFAULT_CONFIG` 逐筆驗 `tests/vectors/review_lines.json` 88 筆）、`tests/test_n37_review_line_parsing.py`。
- 文法規格：`docs/review-lines.md` §3（架構／結構角色行；`:105` 寫「只有內建 pattern 才做架構分派」；`:106` 寫「沒有新的 config 鍵」）、`docs/taskquality.md:323,325`、既有設計 `docs/design-notes/93-review-grammar.md:40–47,97`。
- 另有一個**不同概念**不在本單：`formats.py` 的 `VALID_USAGE_ROLES`（用量 role 的 `arch`），與審查行的角色用語無關，不動。

### 2.3 config 與 digest

- `DEFAULT_CONFIG`（`conventions.py:6–29`）是 `taskquality defaults` 的 stdout（`cli.py:99`），也是不給 `--config` 時 `score` 直接使用的 config（`cli.py:152`）。`tests/test_conventions_lock.py:25–27` 以 `DEFAULTS_STDOUT_SHA256`、`BUILTIN_DIGEST` 鎖死兩者。
- `formats.py:9–24` `RECOGNIZED_CONFIG_KEYS`（14 個）；`calculate_config_digest`（`:435`）只雜湊「在 cfg 裡存在的認得鍵」。**含意：新增選填鍵時，沒有該鍵的 config（含 `DEFAULT_CONFIG`）digest 不變；有該鍵的才變。** 這是「預設位元組相同」成立的機制，前提是**不把新鍵放進 `DEFAULT_CONFIG`**。
- 版本：`CONFIG_SCHEMA_VERSIONS = (1, 2)`（`formats.py:28`）；`V2_ONLY_CONFIG_KEYS = ("ci_required", "started_label")`（`:27`），v1 帶這兩鍵 → `config_bad_shape`（`validate_config`，`:360–364`）；其他未知鍵被忽略（`docs/taskquality.md:165`）。`taskquality defaults` 印出 `schema_version: 1`。

## 3. 設計

### 3.1 `--allow-label`（組①）

**決定 D-1：旗標掛在 `qmetrics gate`，可重複，預設 `quality:arch-ok`。**

- 介面：`qmetrics gate --file F --event E [--labels-json J] [--allow-label LABEL ...]`。`decide(file, event, labels_json, allow_labels=None)`；`None`（沒給旗標）→ `("quality:arch-ok",)`。模組常數改名 `DEFAULT_ALLOW_LABEL`（保留 `ALLOW_LABEL` 別名不必要：模組內部常數，無外部匯入；實作確認 grep 無其他引用即可）。
- 理由：多團隊使用同一個 reusable workflow，各自的放行 label 名不同；允許多個以支援過渡（新舊 label 並存）。比對維持**完全相等**（區分大小寫、無近似），與 README 現行承諾一致。
- 驗證：每個 label 必須是非空字串，且不含前後空白以外的限制不加（label 可含空白與冒號）；空字串 → `ToolError("bad_arguments", "--allow-label must be a non-empty string")`，exit 2（沿用 `cli.py` 既有 tool-error 路徑，stderr 一行）。拒絕空字串是因為 workflow 若把空 input 傳進來，應大聲失敗，不是退回預設或讓空 label 配到空 label（fail-closed）。
- 與環境變數的關係：**不新增環境變數**。CLI 是唯一決定點；workflow 以 input 傳入，再由 step 的 `env` 轉成旗標（既有的 `LABELS` 做法同型）。
- workflow input（PMO 推，僅列修改，見 §7）：`allow-label`，字串，預設 `quality:arch-ok`；Gate step 加 `ALLOW_LABEL: ${{ inputs.allow-label }}` 與 `--allow-label "$ALLOW_LABEL"`。workflow input 只能單一字串；要多個 label 走 CLI 直接呼叫。
- 輸出訊息：**隨 label 名**。預設時字串位元組相同：
  - `notice: {detail}; allowed by label {matched}`（`matched`＝labels 中第一個命中的 allow label，依 `allow_labels` 給定順序）；
  - `gate: FAIL {detail}; an architect may allow it with label {allow_labels[0]}`；多個時改寫為 `…with one of the labels: A, B`（只在 ≥2 個時；單一時維持現行字串）。
- `cli.py:27` help 改為 `Q1: fail on crossing_1000 / ast_dup unless the PR carries an allow label (default: quality:arch-ok)`。help 非輸出契約。
- 不處理：label 的來源（`--labels-json`）不變；`decide` 仍純函式。

### 3.2 架構審查用語移入 config（組②）

**決定 D-2：四個選填鍵、config `schema_version` 3 才可用（建議；替代案見「需要決定的事」）。**

新鍵（皆選填，**不進 `DEFAULT_CONFIG`**，進 `RECOGNIZED_CONFIG_KEYS` 且只在存在時進 digest）：

| 鍵 | 型別 | 缺省的有效值（＝現行常數） | 驗證 |
|---|---|---|---|
| `structure_note_markers` | 字串陣列（可空陣列＝關閉此規則） | `["架構", "結構"]` | 元素為非空字串，否則 `config_bad_shape` |
| `arch_role_prefixes` | 字串陣列（可空＝關閉架構分派） | 內建 grammar：`["架構", "結構", "架構師"]`；自訂 grammar：`[]`（維持現行「自訂 pattern 沒有架構審查」） | 元素為非空字串 |
| `arch_role_suffix` | 非空字串 | `"審查"` | 非空字串 |
| `arch_verdict_pattern` | 字串 | 內建 grammar：`ARCH_VERDICT_PATTERN`；自訂 grammar：無 | 可編譯（否則 `bad_pattern`）；必須有具名群組 `role`、`verdict`、`head`（`model`、`note` 可無，否則 `config_bad_shape`） |

交叉規則：有效的 `arch_role_prefixes` 非空、且有效的 `arch_verdict_pattern` 不存在（只會發生在自訂 grammar）→ `config_bad_shape`（「arch_role_prefixes needs arch_verdict_pattern with a custom verdict_pattern」）。

**「內建 grammar 不再特判」的精確定義**：

- `:165` 改為 `arch = _is_arch_role_line(line, settings)`，其中 `settings = arch_settings(config)` 由 config 解出**有效值**（上表「缺省」欄）。分派不再問 `is_builtin_grammar`；是否分派只看有效 `arch_role_prefixes` 是否非空。
- `is_builtin_grammar` 退為 `arch_settings` 內部「鍵不在時填缺省」的相容墊片（為了預設輸出位元組相同，缺省必須在內建 grammar 與自訂 grammar 間不同）。鍵一旦存在，行為只由鍵決定，與 grammar 是否內建無關。因此：自訂 grammar 的團隊寫 `arch_role_prefixes`＋`arch_role_suffix`＋`arch_verdict_pattern` 就得到架構審查；內建 grammar 的團隊改 `arch_role_prefixes` 就改用語，或設 `[]` 關掉。
- `ROLE_CAPTURE_RE`（`:136`）改由有效 `arch_role_suffix` 組出（`^(\S*<re.escape(suffix)>)：`），預設 suffix 下與現行 regex 逐字等價。分隔的全形冒號 `：` 與 `VERDICT_LINE_PREFIX_RE`（`:129`，`unparsed` 計數用）**不在本單參數化範圍**（列入風險 R-3）。
- `:201` 改用有效 `structure_note_markers`（不論 grammar；現行即如此）。
- **`:204` 的結論白名單守衛仍保留 `is_builtin_grammar`**（決定 D-3）：它是「內建 pattern 的結論欄語意」（§4.1），不是團隊用語；建議不動，另列為需要決定的事 N-3（如要參數化，是另一個鍵，另單）。
- 預設值下：`arch_settings(DEFAULT_CONFIG)` 與任何不含新鍵的 config，有效值就是現行常數，`evaluate_review_line` 的每個分支與現在相同。

**版本（D-2 理由）**：v2 舊工具會靜靜忽略未知鍵（`docs/taskquality.md:165`），以 v2 承載新鍵時，舊工具對同一份 config 算出不同的 `structure_note`／架構分派卻看不出來（舊工具的 digest 也不含新鍵）。v2 的引入就是為了擋這種情況，所以沿用同一做法：`V3_ONLY_CONFIG_KEYS`，`CONFIG_SCHEMA_VERSIONS = (1, 2, 3)`；v1／v2 帶任一新鍵 → `config_bad_shape`（`config key K requires schema_version=3`）；v3 須有 v1 全部必填鍵、也接受 v2 的鍵。`taskquality defaults` 仍印 `schema_version: 1`（位元組不變）。版本不符的錯誤訊息文字由 `schema_version=1 or 2` 改為 `schema_version=1, 2 or 3`（唯一會變的既有輸出，且是錯誤路徑；`tests/` 若有字串比對需同步）。

**`config_digest`**：新鍵在 config 裡存在就進 digest（與 `ci_required`、`started_label` 同）。因此「明寫了預設值」的 config 與「省略」的 config digest 不同，儘管行為相同；這是誠實的（config 文字不同），文件寫明，不做正規化。

**向量與 release note**：`tests/vectors/review_lines.json` 以 `DEFAULT_CONFIG` 驗證、向量格式沒有 config 欄位，**不改、不加向量、不需新 tag 規則**；新行為用合成 config 的單元測試鎖（§6）。release note 寫：新增 `qmetrics gate --allow-label`；config `schema_version` 3 與四個選填鍵；預設向量與預設 digest 不變，下游 pin 的 tag 無須動。merge_check 向量於本 repo 內沒有實體檔（只在 `93-review-grammar.md:492` 提到下游以 tag 引用），本單不碰。

### 3.3 文件標明（組③④）

**決定 D-4：不參數化，三處文件寫明「這是現行慣例、為何不可調」。**

- 層級 label（`select.py:19` `LEVEL_LABELS = ("層級:c","層級:d")`、`select.py:16` `RULES = "closed-completed-cd-v1"`、`run.py` `LEVELS`）：
  - `docs/weekly-driver.md`「母體（population）怎麼選」一節（現 `:70–78` 附近）新增小段「慣例：層級 label」：母體的資格條件含 `層級:c`／`層級:d` 兩個 label 名，寫死在程式；它們也是 population 輸出契約的一部分（`rules` 欄位值 `closed-completed-cd-v1`），參數化會改變規則輸出，所以目前不提供旗標；團隊 label 命名不同時，需另開單設計（`rules` 值要隨之升版）。
  - `docs/periodic.md` 加一句連結指向上述小段（接在週期流程母體描述處）。
- 長檔名候選（`shared.py:66–72`、`mcqweekly/cli.py:79` help、`weekly-driver.md:19,32`、`README.md:70`）：保留 `<owner>__<repo>__<N>.taskquality-input.json`；`docs/weekly-driver.md` 的 `--costs` 與「成本」兩處措辭中性：「外部成本匯出工具可能輸出的長檔名」，說明短名優先、長名只是相容候選，不綁定任何特定產出者。（#135 已把簡稱處理掉；實作時 grep 確認無殘留。）
- `docs/taskquality.md`：「結構審查註記排除」（`:323`）與「架構／結構角色行」（`:325`）改述為「預設值；可由 config 的 `structure_note_markers`／`arch_*` 鍵覆寫（config v3）」，並在 config v2 小節之後新增「config v3」小節（鍵表同 §3.2）；`docs/review-lines.md:105–106` 兩句（「只有內建 pattern 才做架構分派」「沒有新的 config 鍵」）改為「預設如此；`arch_*` 鍵存在時依鍵」與新鍵說明；digest 小節（`:169`）的「14 個」更新為 18 個。
- `README.md:95,108`：改述放行 label 預設 `quality:arch-ok`、可由 `--allow-label`／`allow-label` input 改寫。

## 4. 依賴方向與 SOLID

- `qmetrics.gate`：只多一個參數，無新依賴；`decide` 仍純。`qmetrics.cli` → `gate`（既有方向）。
- `taskquality.conventions` 新增 `arch_settings(config) -> ArchSettings`（凍結資料：prefixes、suffix、arch pattern 已編譯或 None、markers）與一個預設表；`formats.validate_config` 負責驗證（與現有鍵同處），`conventions` 不重驗。依賴方向維持 `conventions → formats`（既有 `import parse_pr_id`）；`formats` 不得 import `conventions`（避免環）：驗證所需的「內建 grammar 判斷」只比對傳入 cfg 的 `verdict_pattern` 與 `DEFAULT_CONFIG`，故 `validate_config` 需要知道內建 pattern 字串——做法：`validate_config` 不判斷 grammar，交叉規則改在 `arch_settings` 解出時由 `conventions` 以同一個 `ToolError("config_bad_shape", …)` 拋出，並在 `cli.py`（score 路徑，`:152` 附近）於 `validate_config` 之後呼叫 `arch_settings` 一次以便早失敗（單一位置，exit 2）。
- S：驗證在 `formats`、解析在 `conventions`、評估在 `evaluate_review_line`，職責不混。O：用語由資料擴充，新增團隊不改程式。L／I／D：無繼承；`evaluate_review_line(line, config, *, compiled=None)` 簽名不變，內部取得 `settings`（可由呼叫端預先算好傳入的 keyword 為可選優化，不在本單契約內）。
- 效能：`extract_verdicts_detailed` 對每行呼叫 `evaluate_review_line`；`arch_settings` 每呼叫都重解會重編譯 regex。契約要求同一個 config 物件的解析結果被快取（以 `id(config)` 之外更穩的做法：在 `extract_verdicts_detailed` 入口算一次再往下傳 keyword `settings=`）。

## 5. 被捨棄的方案

- **把新鍵放進 `DEFAULT_CONFIG`**：違反頭條契約（`taskquality defaults` 與內建 digest 變）。若要走這條，需對 digest 做「等於預設就省略」正規化，且 `defaults` 輸出必變，與鎖死測試衝突。
- **單一巢狀物件 `arch_review: {…}`**：digest 與驗證可行，但與現有扁平鍵風格不一致，且 `structure_note_markers` 不限架構審查（對任何帶 `note` 群組的 pattern 作用），硬塞進 `arch_review` 語意不對。
- **新鍵進 config v2**：見 §3.2 版本理由（舊工具靜默忽略）。
- **層級 label 參數化**：動母體規則輸出契約，PMO 已裁示只標明。
- **環境變數覆寫放行 label**：增加第二個決定點，與「CLI 為唯一決定點」衝突。
- **同時參數化 `VERDICT_LINE_PREFIX_RE` 與冒號分隔**：範圍擴大，且影響 `unparsed` 計數，另議（R-3）。

## 6. 契約（C-1…）

頭條：

- **C-1（預設位元組相同）**：不含新鍵的 config 與 `DEFAULT_CONFIG`：`taskquality defaults` stdout sha256＝`tests/test_conventions_lock.py:26` 的值；內建 `config_digest`＝`:25` 的值；`tests/vectors/review_lines.json` 88 筆逐筆通過；`score --json` 對既有測試輸入的輸出不變。現有 lock 測試不改即通過。
- **C-2（gate 預設）**：不給 `--allow-label` 時，`decide` 與 CLI 在所有既有 `tests/test_gate.py` 案例下 stdout、exit code 位元組相同（含 `quality:arch-ok` 的 notice 與 FAIL 字串）。

gate：

- **C-3**：`--allow-label X` 且 labels 含 `X`、報告有超標 → exit 0，stdout `notice: {detail}; allowed by label X`；labels 只含預設的 `quality:arch-ok` → exit 1。
- **C-4**：可重複；`--allow-label A --allow-label B`，labels 含 `B` → exit 0、訊息 `allowed by label B`；兩者皆含 → 訊息用給定順序第一個（`A`）；FAIL 訊息為 `…an architect may allow it with one of the labels: A, B`。
- **C-5**：比對完全相等：對任一 allow label，大小寫變體、前後綴、尾空白皆不放行（沿用 `test_gate.py:58` 的 parametrize，以自訂 label 重跑）。
- **C-6**：`--allow-label ""` → exit 2，stderr 一行 `qmetrics: error bad_arguments: …`，stdout 空；非 `pull_request` 事件即使給了空值也先驗證（參數驗證在事件判斷之前）。
- **C-7**：`decide` 不讀環境變數、不連網；同輸入同輸出。

config：

- **C-8（版本）**：v1／v2 config 含 `structure_note_markers`／`arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 任一 → `config_bad_shape`（exit 2）；v3 接受；v3 缺 v1 必填鍵 → `config_bad_shape`；`schema_version: 4` → `config_bad_shape`。v1、v2 既有案例結果不變。
- **C-9（型別驗證）**：`structure_note_markers` 非陣列或含非字串／空字串、`arch_role_prefixes` 同、`arch_role_suffix` 非字串或空字串 → `config_bad_shape`；`arch_verdict_pattern` 不可編譯 → `bad_pattern`；缺 `role`／`verdict`／`head` 任一群組 → `config_bad_shape`；空陣列合法。
- **C-10（交叉）**：自訂 `verdict_pattern`＋`arch_role_prefixes` 非空＋沒有 `arch_verdict_pattern` → `config_bad_shape`；內建 grammar＋`arch_role_prefixes` 非空＋沒有 `arch_verdict_pattern` → 合法（用內建架構 pattern）。
- **C-11（digest）**：新鍵存在才進 digest：v3 config 加任一新鍵 → digest 與不加不同；移除 → 與原值相同；其他認得鍵的 digest 不受影響；無新鍵時等於現行演算法結果（C-1）。
- **C-12（內建 grammar 預設語意）**：內建 grammar、未寫新鍵：`架構審查：結論：核准（head 7c3e45b）` 等現有架構行案例結果不變；`資料結構審查` 仍走一般 pattern。
- **C-13（內建 grammar＋自訂用語）**：內建 grammar＋`arch_role_prefixes: ["Architecture"]`＋`arch_role_suffix: "審查"`：`Architecture審查：…` 走架構 pattern（模型可省），`架構審查：…` 改走一般 pattern（即不再是架構角色行）。`arch_role_prefixes: []`：兩者都走一般 pattern，`:165` 等價於 false。
- **C-14（自訂 grammar 保留架構審查）**：自訂 `verdict_pattern`（具 `role`／`model`／`verdict`／`head`）＋`arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 三鍵：符合角色的行用 `arch_verdict_pattern`；不符合的行用自訂 pattern；沒寫三鍵的自訂 grammar 行為與現行相同（無架構分派、無守衛）。
- **C-15（標記）**：`structure_note_markers: ["design"]`：`note` 含 `design` → `structure_note=True`，`note` 含「架構」不再觸發；`[]`：任何 `note` 都不觸發；未寫：與現行相同（內建與自訂 grammar 皆然，且 pattern 無 `note` 群組時此規則不作用）。
- **C-16（守衛不變）**：`:204` 的條件維持內建 grammar 才套（自訂 grammar 加了 `arch_*` 鍵也不會啟用白名單守衛）。
- **C-17（suffix）**：`arch_role_suffix: "Review"`＋`arch_role_prefixes: ["Arch"]`＋對應 `arch_verdict_pattern`（冒號仍為 `：`）：`ArchReview：…` 被判為架構角色行；以 `re.escape` 組 regex，suffix 含正則特殊字元（如 `.`、`(`）不得被當作 regex 解讀。
- **C-18（`taskquality defaults`）**：輸出不含任何新鍵且 `schema_version` 仍 1（C-1 的一部分，獨立列出以防日後有人「順手」補進預設）。

文件：

- **C-19**：`tests/test_public_names.py` 通過；本文件與所有改動的 docs 不含私有名稱（沿用該測試的雜湊清單）；`docs/review-lines.md`、`docs/taskquality.md` 的 pattern 與鍵數描述與程式一致（既有 `test_docs_review_lines_pattern_matches_default_config` 通過）。

## 7. 測試計畫

- 新檔 `tests/test_gate_allow_label.py`：C-2–C-7（合成報告 JSON，用 `tmp_path`；CLI 以 `qmetrics.cli.main` 呼叫）。`tests/test_gate.py` 不改（C-2 的證據）。
- 新檔 `tests/test_arch_config.py`：C-8–C-18，全部用合成 config（以 `copy.deepcopy(DEFAULT_CONFIG)` 加 `schema_version: 3` 與新鍵；自訂 grammar 用最小 pattern，例如 `^(?P<role>\S*Review): (?P<model>\S+) verdict: (?P<verdict>.+?) \(head (?P<head>[0-9a-f]{7,40})\)`）。
- **改壞驗證**（mutation）：實作 PR 的描述需附「刻意改壞後測試會失敗」的證據：(i) 把 `arch_settings` 缺省改成不依內建 grammar 分流 → C-14（沒寫鍵的自訂 grammar）失敗；(ii) 把新鍵加進 `DEFAULT_CONFIG` → C-1／C-18 失敗；(iii) gate 的 `matched` 改成取 `allow_labels[0]` → C-4 失敗；(iv) 忽略 `arch_role_suffix` 的 `re.escape` → C-17 失敗。
- 現有 `test_conventions_lock.py`、`test_review_line_vectors.py`、`test_n37_review_line_parsing.py`、`test_gate.py`、`test_public_names.py` 必須**不修改**即全綠。
- 驗收門檻由 PM 定。

## 8. 實作切分

建議 **2 個 PR**（互不依賴，可並行；排序由 PM 定）：

- **PR-A（gate 旗標＋文件）**：`gate.py`、`cli.py`、`tests/test_gate_allow_label.py`、`README.md`（放行 label 兩處）、§3.3 中層級 label 與長檔名的三處文件標明（`docs/weekly-driver.md`、`docs/periodic.md`）。`.github/workflows/quality.yml` 的修改由 PMO 另推（見下）。
- **PR-B（config 鍵＋conventions）**：`formats.py`（鍵集合、版本、驗證、digest 集合）、`conventions.py`（`arch_settings`、`evaluate_review_line` 與 `extract_verdicts_detailed` 傳遞 settings）、`cli.py` 的早失敗呼叫、`tests/test_arch_config.py`、`docs/taskquality.md`、`docs/review-lines.md`。

PR-B 觸碰結構（版本與用語解析），屬必經審查；PR-A 的 gate 變更屬免經候選（只多一個旗標），由 PM 判。

**需 PMO 推的 `.github/workflows/quality.yml` 修改**：
1. 新增 input `allow-label`（`type: string`、`default: quality:arch-ok`、description 說明精確比對）。
2. `fail-on` 的 description（`:30–31`）把「the label quality:arch-ok」改為「the allow label (input allow-label, default quality:arch-ok)」。
3. Gate step（`:114–116`）：`env` 加 `ALLOW_LABEL: ${{ inputs.allow-label }}`；指令改為 `qmetrics gate --file qmetrics.json --event pull_request --labels-json "$LABELS" --allow-label "$ALLOW_LABEL"`。
4. 注意：此 step 安裝的是 `qmetrics-ref` 指定的版本；呼叫端若 pin 到舊 tag、卻用新 workflow，會因舊 CLI 無此旗標而 exit 2。workflow 的 merge 需排在含 PR-A 的 tag 之後，或在 release note 註明（R-2）。

## 9. 風險與未決

- **R-1** 新 config 版本 3 要求舊產出 artifact／既有 config 不受影響（只有寫新鍵的 config 才需 v3）。週表重算用 artifact 內的 config，舊 artifact 不含新鍵，結果不變。
- **R-2** workflow 與 CLI 版本錯配（上述 §8-4）。
- **R-3** 冒號 `：`、`VERDICT_LINE_PREFIX_RE` 的「審查」仍寫死：自訂 suffix 為非「審查」時，`unparsed` 對該角色行不計數。已知限制，文件寫明；若需要，另單。
- **R-4** 每行重算 `arch_settings` 的效能（§4）：契約由實作在入口算一次。
- **R-5** 明寫預設值與省略的 digest 不同（§3.2），可能讓兩個行為相同的 repo 在週表被標 `config_digest_differs`；文件已寫。
- **R-6** `bad_pattern`（編譯失敗）與 `config_bad_shape`（群組不齊）沿用既有 `verdict_pattern` 的兩個錯誤碼，不新增代碼。

## 10. 需要決定的事

見報告檔（選項與建議）。摘要：N-1 新鍵版本（v3 vs v2）；N-2 `--allow-label` 可重複 vs 單一；N-3 `:204` 守衛是否一併參數化；N-4 是否為 `config_digest` 做「等於預設則省略」正規化；N-5 `docs/review-lines.md:105–106` 與 `docs/design-notes/93-review-grammar.md` 的改動方式（本單只改前者，93 設計文件作為歷史紀錄不動）。
