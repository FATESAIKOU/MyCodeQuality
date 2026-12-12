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
- 文件：`README.md:95`、`:108`；`.github/workflows/quality.yml:30–31`（`fail-on` input 說明）、`:110–111`（Gate step，只傳 `--labels-json`）。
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

- `DEFAULT_CONFIG`（`conventions.py:6–29`）是 `taskquality defaults` 的 stdout（`cli.py:99`），也是不給 `--config` 時 `score` 直接使用的 config（`cli.py:152`）。`tests/test_conventions_lock.py:26–27` 以 `DEFAULTS_STDOUT_SHA256`、`BUILTIN_DIGEST` 鎖死兩者。
- `formats.py:9–24` `RECOGNIZED_CONFIG_KEYS`（14 個）；`calculate_config_digest`（`:435`）只雜湊「在 cfg 裡存在的認得鍵」。**含意：新增選填鍵時，沒有該鍵的 config（含 `DEFAULT_CONFIG`）digest 不變；有該鍵的才變。** 這是「預設位元組相同」成立的機制，前提是**不把新鍵放進 `DEFAULT_CONFIG`**。
- 版本：`CONFIG_SCHEMA_VERSIONS = (1, 2)`（`formats.py:28`）；`V2_ONLY_CONFIG_KEYS = ("ci_required", "started_label")`（`:27`），v1 帶這兩鍵 → `config_bad_shape`（`validate_config`，`:360–364`）；其他未知鍵被忽略（`docs/taskquality.md:165`）。`taskquality defaults` 印出 `schema_version: 1`。

## 3. 設計

### 3.1 `--allow-label`（組①）

**決定 D-1：旗標掛在 `qmetrics gate`，可重複，預設 `quality:arch-ok`。**

- 介面：`qmetrics gate --file F --event E [--labels-json J] [--allow-label LABEL ...]`。`decide(file, event, labels_json, allow_labels=None)`；`None`（沒給旗標）→ `("quality:arch-ok",)`。模組常數改名 `DEFAULT_ALLOW_LABEL`（保留 `ALLOW_LABEL` 別名不必要：模組內部常數，無外部匯入；實作確認 grep 無其他引用即可）。
- 理由：多團隊使用同一個 reusable workflow，各自的放行 label 名不同；允許多個以支援過渡（新舊 label 並存）。比對維持**完全相等**（區分大小寫、無近似），與 README 現行承諾一致。
- 驗證：每個 label **trim 後必須非空**（label 可含空白與冒號，比對仍用原字串、完全相等）；空字串或全空白 → `ToolError("bad_arguments", "--allow-label must be a non-empty string")`，exit 2（沿用 `cli.py` 既有 tool-error 路徑，stderr 一行）。**實作須把 allow-label 驗證移到 `gate.py:43` 的事件判斷之前**（現行非 `pull_request` 事件在 `:43–44` 直接回傳），否則非 PR 事件的空值不會失敗。拒絕空／空白是因為 workflow 若把空 input 傳進來，應大聲失敗，不是退回預設或讓空 label 配到空 label（fail-closed）。
- 與環境變數的關係：**不新增環境變數**。CLI 是唯一決定點；workflow 以 input 傳入，再由 step 的 `env` 轉成旗標（既有的 `LABELS` 做法同型）。
- argparse 陷阱：GitHub label 可以 `-` 開頭，`--allow-label -x` 會被 argparse 當選項而報 argparse 自己的錯誤（非 `qmetrics: error bad_arguments` 格式）。因此文件與 workflow 範例一律寫成 `--allow-label="$VAR"`（等號連寫）。
- workflow input（PMO 推，僅列修改，見 §8）：`allow-label`，字串，預設 `quality:arch-ok`；Gate step 加 `ALLOW_LABEL: ${{ inputs.allow-label }}` 與（僅非預設值時附上的）`--allow-label="$ALLOW_LABEL"`（見 §8、`141-legacy-entry.md` §4.1）。workflow input 只能單一字串；要多個 label 走 CLI 直接呼叫。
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
| `structure_note_markers` | 字串陣列（可空陣列＝關閉此規則） | `["架構", "結構"]` | 元素為字串且 **trim 後非空**；元素數 ≤ `MAX_CONFIG_LIST_ITEMS`、每元素長度 ≤ `MAX_CONFIG_TOKEN_LEN`；否則 `config_bad_shape` |
| `arch_role_prefixes` | 字串陣列（可空＝關閉架構分派） | 內建 grammar：`["架構", "結構", "架構師"]`；自訂 grammar：`[]`（維持現行「自訂 pattern 沒有架構審查」） | 元素為字串、非空、**不得含任何空白字元**（`el == el.strip()` 且無 `\s`；`role` 擷取是 `\S*…`，含空白的元素永遠不會命中，等於靜默失效，故拒絕）；元素數與長度上限同上；否則 `config_bad_shape`。比對用原字串 |
| `arch_role_suffix` | 非空字串 | `"審查"` | trim 後非空、長度 ≤ `MAX_CONFIG_TOKEN_LEN` |
| `arch_verdict_pattern` | 字串 | 內建 grammar：`ARCH_VERDICT_PATTERN`；自訂 grammar：無 | 長度 ≤ `MAX_CONFIG_PATTERN_LEN`（超過 → `config_bad_shape`）；可編譯（否則 `bad_pattern`）；必須有具名群組 `role`、`verdict`、`head`（`model`、`note` 可無，否則 `config_bad_shape`） |

長度上限（常數定義在 `formats.py`，實作可用同名）：`MAX_CONFIG_LIST_ITEMS = 16`、`MAX_CONFIG_TOKEN_LEN = 64`、`MAX_CONFIG_PATTERN_LEN = 512`。理由：現行預設最長的值是 3 個元素、各不超過 3 個字，上限留一個數量級的餘裕；目的是擋誤貼整段文字或 config 檔被塞入超大值造成每行比對與 artifact 膨脹，不是安全邊界。**不防 ReDoS**：`arch_verdict_pattern` 與既有 `verdict_pattern` 同樣對每則留言第一行做 `match`；config 來自 repo 維護者，信任等級與 `verdict_pattern` 相同，長度上限不保證 pattern 不會災難性回溯，文件（`docs/taskquality.md` v3 小節）須明確聲明此點。

交叉規則：有效的 `arch_role_prefixes` 非空、且有效的 `arch_verdict_pattern` 不存在（只會發生在自訂 grammar）→ `config_bad_shape`（「arch_role_prefixes needs arch_verdict_pattern with a custom verdict_pattern」）。

**哪些行為由 config 鍵驅動、哪個守衛仍依 grammar（逐項）**：

| 位置 | 行為 | 決定者 |
|---|---|---|
| `:154`／`:165` | 是否為架構角色行、是否走架構 pattern 分派 | 鍵驅動：有效 `arch_role_prefixes`（非空才分派）；`arch_settings` 在鍵缺席時依 `is_builtin_grammar` 填缺省值（缺省值＝現行常數；內建 grammar 為現行三個前綴，自訂 grammar 為 `[]`） |
| `:136`（`ROLE_CAPTURE_RE`） | 角色名擷取 | 鍵驅動：有效 `arch_role_suffix`，以 `^(\S*<re.escape(suffix)>)：` 組出，預設 suffix 下與現行 regex 逐字等價 |
| `:166` | 架構行使用的 verdict pattern | 鍵驅動：有效 `arch_verdict_pattern` |
| `:201` | `note` 含標記 → `structure_note` | 鍵驅動：有效 `structure_note_markers`（現行即不論 grammar） |
| **`:204`** | 結論白名單守衛（`v_kind == "other"` 的行不當審查計數，改記 `unrecognized_verdict`） | **仍依 `is_builtin_grammar(config)`**，不由任何新鍵驅動（決定 D-3／N-3） |
| `:129`、分隔冒號 `：` | `unparsed` 判斷與角色行分隔 | 不參數化（R-3） |

- `is_builtin_grammar` 因此在兩處仍有作用：`arch_settings` 鍵缺席時的缺省選擇，以及 `:204` 守衛。**不存在「行為與 grammar 是否內建無關」的說法**；鍵存在時，上表「鍵驅動」各列不再看 grammar，但 `:204` 一律看。
- 結果：自訂 grammar 的團隊寫 `arch_role_prefixes`＋`arch_role_suffix`＋`arch_verdict_pattern` 就得到架構審查分派；內建 grammar 的團隊改 `arch_role_prefixes` 就改用語，或設 `[]` 關掉。
- **前提（計數差異只在架構角色被計為審查時成立）**：`evaluate_review_line` 在 `conventions.py:199` `if role not in config["review_roles"]: return result` 先返回，早於守衛（`:204`）與 `counts_as_review=True`（`:210`）。預設 `review_roles=["審查"]`，`架構審查` 不在其中（`docs/review-lines.md:107`、`:203` 已寫明「要計入須把 `架構審查` 加進 `review_roles`」）。因此下列差異**只在 `review_roles` 含 `架構審查` 時**才出現。
- **預設 `review_roles` 下（內建與自訂 grammar 皆同）**：架構行不計入任何情況，守衛不被觸及，score 結果相同。實測（`evaluate_review_line`，`DEFAULT_CONFIG`）：`架構審查：結論：待定（head 7c3e45b）` → `parsed=True`、`role='架構審查'`、`verdict_class='other'`、`counts_as_review=False`、`unparsed=False`、`unrecognized_verdict=False`；`架構審查：結論：通過（head 7c3e45b）` → `parsed=True`、`verdict_class='pass'`、`counts_as_review=False`、`unparsed=False`。該行不進 `V`、不增 `unparsed_verdict_lines`。
- **已知差異（守衛不隨鍵移動；前提：`review_roles` 含 `架構審查`）**：同一行 `架構審查：結論：待定（head 7c3e45b）`（結論不在白名單，`v_kind="other"`）——內建 grammar 下被守衛攔下：`parsed=False`、`unparsed=True`、`unrecognized_verdict=True`、`counts_as_review=False`（實測）；自訂 grammar 加了 `arch_*` 鍵時守衛關閉：`counts_as_review=True`、`verdict_class="other"`。結論在白名單者（`架構審查：結論：通過（…）`）內建＋含架構的 roles 為 `counts_as_review=True`、`verdict_class="pass"`（實測），兩邊無差異。
- **對 score 的實際計數影響（同前提）**（讀 `conventions.py:262–283`、`score.py:252,278–300`）：
  - 內建 grammar（守衛攔下）：該行 `unparsed_verdict_lines` +1、記入 `unrecognized_at`；**不**進 `V`，所以不影響 `verdicts` 數、`first_review_pass`、`fix_rounds`、`approved_head_stale`。
  - 自訂 grammar＋`arch_*`（守衛關閉）：該行進 `V`，`verdict="other"`；`verdicts` 數 +1、`unrecognized_count` +1；若它是第一則，`first_review_pass=None`（`unrecognized_verdict`）；`V` 內任一 `other` → `fix_rounds=None`（`unrecognized_verdict`）；若它是最後一則，`approved_head_stale=None`（`unrecognized_verdict`）；`unparsed_verdict_lines` 不增加。
  - 這與現行自訂 grammar 對一般角色行的處理一致（自訂 grammar 本來就無守衛），只是新鍵讓架構行也落入同一路徑。此差異列為已知限制，寫入 `docs/taskquality.md` v3 小節（連同前提），並由 C-14／C-16 鎖定。
- `ROLE_CAPTURE_RE`（`:136`）由有效 `arch_role_suffix` 組出；分隔的全形冒號與 `VERDICT_LINE_PREFIX_RE` 不在本單範圍（R-3）。
- 預設值下：`arch_settings(DEFAULT_CONFIG)` 與任何不含新鍵的 config，有效值就是現行常數，`evaluate_review_line` 的每個分支與現在相同。

**版本（D-2 理由）**：v2 舊工具會靜靜忽略未知鍵（`docs/taskquality.md:165`），以 v2 承載新鍵時，舊工具對同一份 config 算出不同的 `structure_note`／架構分派卻看不出來（舊工具的 digest 也不含新鍵）。v2 的引入就是為了擋這種情況，所以沿用同一做法：`V3_ONLY_CONFIG_KEYS`，`CONFIG_SCHEMA_VERSIONS = (1, 2, 3)`；v1／v2 帶任一新鍵 → `config_bad_shape`（`config key K requires schema_version=3`）；v3 須有 v1 全部必填鍵、也接受 v2 的鍵。`taskquality defaults` 仍印 `schema_version: 1`（位元組不變）。版本不符的錯誤訊息文字由 `schema_version=1 or 2` 改為 `schema_version=1, 2 or 3`（唯一會變的既有輸出，且是錯誤路徑；審查已 grep 確認 src／tests／docs 無測試以此字串比對，但 `docs/taskquality.md:165–166` 的「`schema_version` 接受 `1` 與 `2`」與「錯誤訊息的版本文字改為 `schema_version=1 or 2`」在 v3 後過時，須在文件清單修訂）。

**消費端 `src/mcqweekly/collect.py`（PR-B 範圍）**：`collect.py:22` 匯入 `CONFIG_SCHEMA_VERSIONS`，`:74–78` 的 `kind_accepts` 以它判定 index 內 config artifact 的 `schema_version`，`:218` 以 `validate_config` 驗 artifact、`:223` 比對版本。決定：(1) 新版 mcq-weekly 經由 `CONFIG_SCHEMA_VERSIONS=(1,2,3)` 自動接受 v3 artifact；`collect.py` 預期無需改邏輯，但列入 PR-B 檔案清單並加測試（C-20）。(2) artifact verify（`verify_artifact`，`collect.py:218`）只呼叫 `validate_config`，**不**呼叫 `arch_settings`，故 C-10 的交叉規則（自訂 grammar＋`arch_role_prefixes` 非空但缺 `arch_verdict_pattern`）在 artifact verify **不檢查**；決定維持如此——`validate_config` 不得 import `conventions`（§4 避環）；C-20 鎖定此現況。**rescoring 路徑（已決）**：`Collector.take`（`collect.py:366`）直接呼叫 `score_ticket(snapshot, input_data, config)`，不經 `cli.py` 的早失敗。C-10 違規的 config 在此會於 `extract_verdicts_detailed` 入口的 `arch_settings` 拋 `ToolError`（`config_bad_shape`），而 `take` 以 `except TOOL_ERRORS`（`collect.py:367`）捕捉，記為 `failed_record(ticket, 'score', 'config_bad_shape')`——**不是無聲失敗**，也不新增 `ArtifactFail` 代碼（該 ticket 進 failed 清單，其餘照常）。這只會出現在手工改寫的 artifact（正常 artifact 由經 cli 早失敗的 score 路徑產生），列為已知限制；C-20 鎖定。(3) **跨版本偏斜（已知限制）**：舊版 mcq-weekly（`CONFIG_SCHEMA_VERSIONS=(1,2)`）讀到含新鍵的 v3 config artifact 會以 `config_schema_mismatch`／不接受而拒絕。release note 須寫一句：「使用 config `schema_version` 3 的 repo，其彙整端（mcq-weekly）須先升級到含 #140 的版本，否則該 artifact 會被拒絕。」未使用新鍵的 repo 不受影響（R-1）。

**`config_digest`**：新鍵在 config 裡存在就進 digest（與 `ci_required`、`started_label` 同）。因此「明寫了預設值」的 config 與「省略」的 config digest 不同，儘管行為相同；這是誠實的（config 文字不同），文件寫明，不做正規化。

**向量與 release note**：`tests/vectors/review_lines.json` 以 `DEFAULT_CONFIG` 驗證、向量格式沒有 config 欄位，**不改、不加向量、不需新 tag 規則**；新行為用合成 config 的單元測試鎖（§6）。release note 寫：新增 `qmetrics gate --allow-label`；config `schema_version` 3 與四個選填鍵；預設向量與預設 digest 不變，下游 pin 的 tag 無須動。merge_check 向量於本 repo 內沒有實體檔（只在 `93-review-grammar.md:492` 提到下游以 tag 引用），本單不碰。

### 3.3 文件標明（組③④）

**決定 D-4：不參數化，三處文件寫明「這是現行慣例、為何不可調」。**

- 層級 label（`select.py:19` `LEVEL_LABELS = ("層級:c","層級:d")`、`select.py:16` `RULES = "closed-completed-cd-v1"`、`run.py` `LEVELS`）：
  - `docs/weekly-driver.md`「母體（population）怎麼選」一節（現 `:70–78` 附近）新增小段「慣例：層級 label」：母體的資格條件含 `層級:c`／`層級:d` 兩個 label 名，寫死在程式；它們也是 population 輸出契約的一部分（`rules` 欄位值 `closed-completed-cd-v1`），參數化會改變規則輸出，所以目前不提供旗標；團隊 label 命名不同時，需另開單設計（`rules` 值要隨之升版）。
  - `docs/periodic.md` 加一句連結指向上述小段（接在週期流程母體描述處）。
- 長檔名候選（`shared.py:66–72`、`mcqweekly/cli.py:79` help、`weekly-driver.md:19,32`、`README.md:70`）：保留 `<owner>__<repo>__<N>.taskquality-input.json`；`docs/weekly-driver.md` 的 `--costs` 與「成本」兩處措辭中性：「外部成本匯出工具可能輸出的長檔名」，說明短名優先、長名只是相容候選，不綁定任何特定產出者。（#135 已把簡稱處理掉；實作時 grep 確認無殘留。）
- `docs/taskquality.md:165–166`：v2 小節版本規則（「`schema_version` 接受 `1` 與 `2`」「錯誤訊息的版本文字改為 `schema_version=1 or 2`」）在 v3 後過時，於新增的 v3 小節更正為 1、2、3 與新訊息文字；v3 小節並須聲明「`arch_verdict_pattern` 不防 ReDoS（與 `verdict_pattern` 同信任等級）」與「自訂 grammar 加 `arch_*` 鍵時守衛不隨之開啟」（§3.2 計數差異）。
- `docs/taskquality.md`：「結構審查註記排除」（`:323`）與「架構／結構角色行」（`:325`）改述為「預設值；可由 config 的 `structure_note_markers`／`arch_*` 鍵覆寫（config v3）」，並在 config v2 小節之後新增「config v3」小節（鍵表同 §3.2）；`docs/review-lines.md:105–106` 兩句（「只有內建 pattern 才做架構分派」「沒有新的 config 鍵」）改為「預設如此；`arch_*` 鍵存在時依鍵」與新鍵說明；digest 小節（`:169`）的「14 個」更新為 18 個。
- `README.md:95,108`（`:14` 不含放行 label，勿改）：改述放行 label 預設 `quality:arch-ok`、可由 `--allow-label`／`allow-label` input 改寫。

## 4. 依賴方向與 SOLID

- `qmetrics.gate`：只多一個參數，無新依賴；`decide` 仍純。`qmetrics.cli` → `gate`（既有方向）。
- `taskquality.conventions` 新增 `arch_settings(config) -> ArchSettings`（凍結資料：prefixes、suffix、arch pattern 已編譯或 None、markers）與一個預設表；`formats.validate_config` 負責驗證（與現有鍵同處），`conventions` 不重驗。依賴方向維持 `conventions → formats`（既有 `import parse_pr_id`）；`formats` 不得 import `conventions`（避免環）：驗證所需的「內建 grammar 判斷」只比對傳入 cfg 的 `verdict_pattern` 與 `DEFAULT_CONFIG`，故 `validate_config` 需要知道內建 pattern 字串——做法：`validate_config` 不判斷 grammar，交叉規則改在 `arch_settings` 解出時由 `conventions` 以同一個 `ToolError("config_bad_shape", …)` 拋出，並在 `cli.py`（score 路徑，`:150`／`:152` 附近）於 `validate_config` 之後呼叫 `arch_settings` 一次以便早失敗（exit 2）。`arch_settings` 另在 `extract_verdicts_detailed` 入口算一次（見效能段）；不經 `cli.py` 的呼叫端（`mcqweekly.collect.Collector.take` 的 rescoring）因此在入口才拋 `config_bad_shape`，由 `take` 歸為 `failed(score, config_bad_shape)`（§3.2 消費端）。artifact verify 不呼叫 `arch_settings`。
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

- **C-1（預設位元組相同）**：不含新鍵的 config 與 `DEFAULT_CONFIG`：`taskquality defaults` stdout sha256＝`tests/test_conventions_lock.py:27`（`DEFAULTS_STDOUT_SHA256`）的值；內建 `config_digest`＝`:26`（`BUILTIN_DIGEST`）的值；`tests/vectors/review_lines.json` 88 筆逐筆通過；`score --json` 對既有測試輸入的輸出不變。現有 lock 測試不改即通過。
- **C-2（gate 預設）**：不給 `--allow-label` 時，`decide` 與 CLI 在所有既有 `tests/test_gate.py` 案例下 stdout、exit code 位元組相同（含 `quality:arch-ok` 的 notice 與 FAIL 字串）。

gate：

- **C-3**：`--allow-label X` 且 labels 含 `X`、報告有超標 → exit 0，stdout `notice: {detail}; allowed by label X`；labels 只含預設的 `quality:arch-ok` → exit 1。
- **C-4**：可重複；`--allow-label A --allow-label B`，labels 含 `B` → exit 0、訊息 `allowed by label B`；兩者皆含 → 訊息用給定順序第一個（`A`）；FAIL 訊息為 `…an architect may allow it with one of the labels: A, B`。
- **C-5**：比對完全相等：對任一 allow label，大小寫變體、前後綴、尾空白皆不放行（沿用 `test_gate.py:58` 的 parametrize，以自訂 label 重跑）。
- **C-6**：`--allow-label ""` 或全空白（`"   "`）→ exit 2，stderr 一行 `qmetrics: error bad_arguments: …`，stdout 空；非 `pull_request` 事件即使給了空值也先驗證（實作須把驗證移到 `gate.py:43` 事件判斷之前）。
- **C-6a**：`-` 開頭的 label：`--allow-label=-x`，labels 含 `-x` → exit 0、`allowed by label -x`（等號連寫形式可用）。
- **C-7**：`decide` 不讀環境變數、不連網；同輸入同輸出。

config：

- **C-8（版本）**：v1／v2 config 含 `structure_note_markers`／`arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 任一 → `config_bad_shape`（exit 2）；v3 接受；v3 缺 v1 必填鍵 → `config_bad_shape`；`schema_version: 4` → `config_bad_shape`。v1、v2 既有案例結果不變。
- **C-9（型別驗證）**：`structure_note_markers` 非陣列或含非字串／空字串／全空白元素、`arch_role_prefixes` 同且另拒含任何空白字元的元素（`" 架構"`、`"架 構"`、`"架構\t"` → `config_bad_shape`；`"架構"` 合法）、`arch_role_suffix` 非字串或空／全空白 → `config_bad_shape`；元素數 > 16、任一元素或 suffix 長度 > 64、`arch_verdict_pattern` 長度 > 512 → `config_bad_shape`（恰在上限值合法）；`arch_verdict_pattern` 不可編譯 → `bad_pattern`；缺 `role`／`verdict`／`head` 任一群組 → `config_bad_shape`；空陣列合法。
- **C-10（交叉）**：自訂 `verdict_pattern`＋`arch_role_prefixes` 非空＋沒有 `arch_verdict_pattern` → `config_bad_shape`；內建 grammar＋`arch_role_prefixes` 非空＋沒有 `arch_verdict_pattern` → 合法（用內建架構 pattern）。
- **C-11（digest）**：新鍵存在才進 digest：v3 config 加任一新鍵 → digest 與不加不同；移除 → 與原值相同；其他認得鍵的 digest 不受影響；無新鍵時等於現行演算法結果（C-1）。
- **C-12（內建 grammar 預設語意）**：內建 grammar、未寫新鍵：`架構審查：結論：核准（head 7c3e45b）` 等現有架構行案例結果不變；`資料結構審查` 仍走一般 pattern。
- **C-13（內建 grammar＋自訂用語）**：內建 grammar＋`arch_role_prefixes: ["Architecture"]`＋`arch_role_suffix: "審查"`：`Architecture審查：…` 走架構 pattern（模型可省），`架構審查：…` 改走一般 pattern（即不再是架構角色行）。`arch_role_prefixes: []`：兩者都走一般 pattern，`:165` 等價於 false。
- **C-14（自訂 grammar 保留架構審查）**：自訂 `verdict_pattern`（具 `role`／`model`／`verdict`／`head`）＋`arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 三鍵：符合角色的行用 `arch_verdict_pattern`；不符合的行用自訂 pattern；沒寫三鍵的自訂 grammar 行為與現行相同（無架構分派、無守衛）。**計數差異（§3.2；前提：config 含 `review_roles: ["審查","架構審查"]`，測試須明寫）**：同一行 `架構審查：結論：待定（head 7c3e45b）`——內建 grammar＋預設鍵：`unparsed=True`、`unrecognized_verdict=True`、`counts_as_review=False`；自訂 grammar＋三鍵：`counts_as_review=True`、`verdict_class="other"`、`unparsed=False`。**預設 roles 案例（鎖定「不計」）**：`review_roles` 為預設 `["審查"]` 時，同一行在內建與自訂（＋三鍵）grammar 皆 `parsed=True`、`verdict_class="other"`、`counts_as_review=False`、`unparsed=False`、`unrecognized_verdict=False`，score 不進 `V`、不增 `unparsed_verdict_lines`。再經 `extract_verdicts_detailed`／`score` 驗：前者 `unparsed_verdict_lines` +1 且不進 `V`；後者進 `V`，使 `unrecognized_count` +1、`first_review_pass`／`fix_rounds`／`approved_head_stale` 依位置為 `None`（`unrecognized_verdict`）。
- **C-15（標記）**：`structure_note_markers: ["design"]`：`note` 含 `design` → `structure_note=True`，`note` 含「架構」不再觸發；`[]`：任何 `note` 都不觸發；未寫：與現行相同（內建與自訂 grammar 皆然，且 pattern 無 `note` 群組時此規則不作用）。
- **C-16（守衛不變）**：`:204` 的條件維持依 `is_builtin_grammar`（自訂 grammar 加了 `arch_*` 鍵也不會啟用白名單守衛；內建 grammar 加 `arch_*` 鍵時守衛仍啟用）。計數結果由 C-14 鎖定。
- **C-17（suffix）**：`arch_role_suffix: "Review"`＋`arch_role_prefixes: ["Arch"]`＋對應 `arch_verdict_pattern`（冒號仍為 `：`）：`ArchReview：…` 被判為架構角色行；以 `re.escape` 組 regex，suffix 含正則特殊字元（如 `.`、`(`）不得被當作 regex 解讀。
- **C-20（collect）**：`mcqweekly.collect` 路徑：index 內 `taskquality-config` 的 `schema_version: 3` artifact（含新鍵）可被接受並通過 verify；`schema_version: 4` 被拒；v3 artifact 含自訂 grammar＋`arch_role_prefixes` 但缺 `arch_verdict_pattern`（C-10 違規）在 artifact verify **不被拒**（鎖定決定：verify 不呼叫 `arch_settings`）；v1／v2 artifact 行為不變；**rescoring**：同一個 C-10 違規 config 的 artifact 經 `Collector.take` → `score_ticket` 時，該 ticket 記為 `failed(stage='score', code='config_bad_shape')`，不拋出到 `run_collect` 外、不無聲略過、其餘 ticket 照常計分。
- **C-18（`taskquality defaults`）**：輸出不含任何新鍵且 `schema_version` 仍 1（C-1 的一部分，獨立列出以防日後有人「順手」補進預設）。

文件：

- **C-19**：`tests/test_public_names.py` 通過；本文件與所有改動的 docs 不含私有名稱（沿用該測試的雜湊清單）；`docs/review-lines.md`、`docs/taskquality.md` 的 pattern 與鍵數描述與程式一致（既有 `test_docs_review_lines_pattern_matches_default_config` 通過）。

## 7. 測試計畫

- 新檔 `tests/test_gate_allow_label.py`：C-2–C-7（含 C-6a；合成報告 JSON，用 `tmp_path`；CLI 以 `qmetrics.cli.main` 呼叫）。`tests/test_gate.py` 不改（C-2 的證據）。
- 新檔 `tests/test_arch_config.py`：C-8–C-18；C-20 放新檔 `tests/test_collect_config_v3.py`。全部用合成 config（以 `copy.deepcopy(DEFAULT_CONFIG)` 加 `schema_version: 3` 與新鍵；自訂 grammar 用最小 pattern，例如 `^(?P<role>\S*Review): (?P<model>\S+) verdict: (?P<verdict>.+?) \(head (?P<head>[0-9a-f]{7,40})\)`）。
- **改壞驗證**（mutation）：實作 PR 的描述需附「刻意改壞後測試會失敗」的證據：(i) 把 `arch_settings` 缺省改成不依內建 grammar 分流 → C-14（沒寫鍵的自訂 grammar）失敗；(ii) 把新鍵加進 `DEFAULT_CONFIG` → C-1／C-18 失敗；(iii) gate 的 `matched` 改成取 `allow_labels[0]` → C-4 失敗；(iv) 忽略 `arch_role_suffix` 的 `re.escape` → C-17 失敗；(v) 把 `CONFIG_SCHEMA_VERSIONS` 的 3 拿掉 → C-8、C-20 失敗；(vi) 拿掉 `validate_config` 的 v3 版本 gate（v2 帶新鍵不報錯）→ C-8 失敗；(vii) 把 `:204` 守衛改成永遠套用或隨 `arch_*` 鍵開啟 → C-14／C-16 失敗（**前提**：案例 config 含 `review_roles: ["審查","架構審查"]`；用預設 roles 時守衛不被觸及，此改壞不會失敗，所以測試須明寫 roles）；(viii) 把 allow-label 驗證放回事件判斷之後 → C-6 失敗。
- 現有 `test_conventions_lock.py`、`test_review_line_vectors.py`、`test_n37_review_line_parsing.py`、`test_gate.py`、`test_public_names.py` 必須**不修改**即全綠。
- 驗收門檻由 PM 定。

## 8. 實作切分

建議 **2 個 PR**（互不依賴，可並行；排序由 PM 定）：

- **PR-A（gate 旗標＋文件）**：`gate.py`、`cli.py`、`tests/test_gate_allow_label.py`、`README.md`（放行 label 兩處）、§3.3 中層級 label 與長檔名的三處文件標明（`docs/weekly-driver.md`、`docs/periodic.md`）。`.github/workflows/quality.yml` 的修改由 PMO 另推（見下）。
- **PR-B（config 鍵＋conventions）**：`formats.py`（鍵集合、版本、驗證、digest 集合）、`conventions.py`（`arch_settings`、`evaluate_review_line` 與 `extract_verdicts_detailed` 傳遞 settings）、`cli.py` 的早失敗呼叫、`src/mcqweekly/collect.py`（預期不改邏輯，僅在實作發現需改時動）、`tests/test_arch_config.py`、`tests/test_collect_config_v3.py`（C-20）、`docs/taskquality.md`（含 `:165–166` v2 敘述修訂）、`docs/review-lines.md`。

PR-B 觸碰結構（版本與用語解析），屬必經審查；PR-A 的 gate 變更屬免經候選（只多一個旗標），由 PM 判。

**需 PMO 推的 `.github/workflows/quality.yml` 修改**：
1. 新增 input `allow-label`（`type: string`、`default: quality:arch-ok`、description 說明精確比對）。
2. `fail-on` 的 description（`:28–31`，文字在 `:30–31`）把「the label quality:arch-ok」改為「the allow label (input allow-label, default quality:arch-ok)」，使非預設 label 時不失真。
3. Gate step（`:110–111`）：`env` 加 `ALLOW_LABEL: ${{ inputs.allow-label }}`；指令**只在 `ALLOW_LABEL` 不等於預設值 `quality:arch-ok` 時**才附 `--allow-label="$ALLOW_LABEL"`，預設時維持現行指令（不傳旗標）；理由與寫法以 `141-legacy-entry.md` §4.1 為準（舊 CLI 與新 workflow 錯配時不 exit 2）。
4. 注意：此 step 安裝的是 `qmetrics-ref` 指定的版本；呼叫端若 pin 到舊 tag、卻用新 workflow，會因舊 CLI 無此旗標而 exit 2。workflow 的 merge 需排在含 PR-A 的 tag 之後，或在 release note 註明（R-2）。

## 9. 風險與未決

- **R-1** 新 config 版本 3 要求舊產出 artifact／既有 config 不受影響（只有寫新鍵的 config 才需 v3）。週表重算用 artifact 內的 config，舊 artifact 不含新鍵，結果不變。**反方向（舊 mcq-weekly 讀 v3 artifact）會被拒絕**——已知限制，release note 須寫（§3.2）。
- **R-7**（依前提重評：**降為低**）守衛 `:204` 不隨 `arch_*` 鍵移動，自訂與內建 grammar 對同一架構行的計數不同——但只在 `review_roles` 含 `架構審查` 時（§3.2 前提）。預設 config 下架構行兩邊皆不計入，score 結果相同；須團隊主動把 `架構審查` 加進 `review_roles` 並用自訂 grammar＋`arch_*` 才出現。已知限制，C-14 鎖定兩種 roles 的結果。
- **R-8** 長度上限不防 ReDoS（§3.2），文件聲明。
- **R-2** workflow 與 CLI 版本錯配（上述 §8-4）。
- **R-3** 冒號 `：`、`VERDICT_LINE_PREFIX_RE` 的「審查」仍寫死：自訂 suffix 為非「審查」時，`unparsed` 對該角色行不計數。已知限制，文件寫明；若需要，另單。
- **R-4** 每行重算 `arch_settings` 的效能（§4）：契約由實作在入口算一次。
- **R-5** 明寫預設值與省略的 digest 不同（§3.2），可能讓兩個行為相同的 repo 在週表被標 `config_digest_differs`；文件已寫。
- **R-6** `bad_pattern`（編譯失敗）與 `config_bad_shape`（群組不齊）沿用既有 `verdict_pattern` 的兩個錯誤碼，不新增代碼。

## 10. 需要決定的事

見報告檔（選項與建議）。摘要：N-1 新鍵版本（v3 vs v2）；N-2 `--allow-label` 可重複 vs 單一；N-3 `:204` 守衛是否一併參數化；N-4 是否為 `config_digest` 做「等於預設則省略」正規化；N-5 `docs/review-lines.md:105–106` 與 `docs/design-notes/93-review-grammar.md` 的改動方式（本單只改前者，93 設計文件作為歷史紀錄不動）。

## 11. 審查回應（第一輪）

| 審查項 | 處理 | 章節 |
|---|---|---|
| 高-1 「與 grammar 是否內建無關」與 `:204` 守衛矛盾 | 採「守衛仍依 grammar」：§3.2 改為逐項表（鍵驅動 vs. 守衛）；刪除矛盾說法；寫明自訂 grammar 加 `arch_*` 時 `counts_as_review=True` 與內建 `unrecognized_verdict` 的差異及 score 計數影響；C-14／C-16 鎖定；R-7 | §3.2、C-14、C-16、R-7 |
| 中-1 長度上限／ReDoS | 三個長度常數與理由；明寫不防 ReDoS；文件須聲明 | §3.2、R-8、C-9 |
| 中-2 全空白元素 | 元素／suffix trim 後非空 | §3.2、C-9 |
| 中-3 `collect.py` 與跨版本偏斜 | 列入 PR-B；決定 artifact verify 不查 C-10；新增 C-20；舊工具拒絕 v3 列已知限制與 release note | §3.2、§8、C-20、R-1 |
| 覆蓋缺口（守衛計數、版本 gate 改壞） | C-14 加計數；改壞清單 (v)–(viii) | C-14、§7 |
| 低 C-1 行號對調 | 更正為 digest `:26`、defaults `:27` | C-1、§2.3 |
| 低 quality.yml／README 行號、§7→§8 | 更正為 `:110–111`、README `:95,108`；交叉引用改 §8 | §2.1、§3.1、§3.3、§8 |
| 低 `docs/taskquality.md:166` 過時 | 列入文件清單與 PR-B | §3.2、§3.3、§8 |
| 低 allow-label 驗證順序 | 明寫移到事件判斷之前；C-6、改壞 (viii) | §3.1、C-6 |
| 低 `-` 開頭 label | 範例用 `--allow-label=`；C-6a | §3.1、C-6a |
| 低 空白 label | trim 後非空，空白組成拒絕 | §3.1、C-6 |
| 低 「PMO」字眼 | 不改（角色名，公開守衛通過）；不處理 | — |

## 12. 審查回應（第二輪）

| 審查項 | 處理 | 章節 |
|---|---|---|
| 高（前提缺失）計數差異只在 `review_roles` 含 `架構審查` 時成立（`conventions.py:199` 先返回） | 加前提句與出處；寫出預設 roles 結果（自行重跑 `evaluate_review_line` 實測）；C-14 註明 roles 並加預設 roles「不計」案例；§7 改壞 (vii) 標前提；R-7 重評為低 | §3.2、C-14、§7、R-7 |
| 中 collect rescoring 不經 cli 早失敗 | 列為已知限制：`Collector.take` 把 `config_bad_shape` 歸為 `failed(score, config_bad_shape)`，不新增 `ArtifactFail` 代碼；§3.2 與 §4 敘述對齊；C-20 加 rescoring 案例 | §3.2、§4、C-20 |
| 低-1 `arch_role_prefixes` 含空白元素靜默失效 | 元素不得含任何空白字元；C-9 加案例 | §3.2 表、C-9 |
| 其餘低項 | 審查者已確認通過，不動 | — |
