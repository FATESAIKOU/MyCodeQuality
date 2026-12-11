第四版｜作者：ollama-cloud/deepseek-v4.1-flash（專案架構師；依 PM 對 r3 複審 M3-1／M3-2、L3-1～L3-6 的裁定修訂；原 r3 由 opencode-zen/deepseek-v4.1-flash-free 起草；本檔由 PM 審查）。一句話結論：放寬模型欄、註記後空白、head 前綴、結論後多一組括號、head 後逗號與架構／結構角色行（角色名以「架構」「結構」「架構師」開頭且以「審查」結尾）；白名單失敗改歸 `unparsed`，並以內部計數讓四項審查指標、`first_review_head_stale_prs` 與 `clean` 回 `null`；放寬本身會讓 v0.7.1 讀不到的真審查被計入（`clean` 可能 false→true），與守衛分開寫；**報告 `schema_version` 1→2、每週表 1→2、`mcq-report table` 只接受 schema 2 的報告（v1 整批拒絕）、`compare` 只比同版（1／1 或 2／2）**；單一 PR（內部 commits 1a／1b／架構角色／升版）；盲區（不以 `…審查：` 開頭）本版不收。

範例全部是合成資料（`vendor/model-x`、`acme/widgets`、假 SHA）。本文不出現任何真實審查行原文、內部倉庫名或私人資訊。

## 0. 先看這裡：決策摘要

| # | 問題 | 決定 | 理由（詳見對應節） |
|---|---|---|---|
| 1 | 六種放寬 | 1–5 用「兩個內建 pattern ＋ 一個共用解析函式」；6 用同一個函式內的 role 判斷 | 單一 regex 無法同時表達「一般審查必須有模型、架構審查可省略模型」又不重複具名群組（§2、§3） |
| 2 | 架構／結構角色行 | role 以「架構」「結構」「架構師」任一開頭且以「審查」結尾才走 arch pattern（不是含字樣），不加欄位、不加計數 | 12 欄位與既有 `review_roles` 語義不變；role 本身已帶資訊；`資料結構審查` 這類含字樣但非架構角色走一般 pattern（§2.1、§3） |
| 3 | verdict 白名單 | 可計入角色且結論不在 `pass_verdicts`／`fail_verdicts` → `parsed=false`、`unparsed=true`、不進 V；另以**內部**計數 `unrecognized_verdict_lines` 讓四項指標、`first_review_head_stale_prs` 與 `clean` 回 `null` | 不新增 metrics 鍵；報告版號的升版另由 D-13 決定（不是因為這個內部計數）；守衛只處理白名單失敗，不把不可讀的結論當成可計入（§4、D-1(a)／H2-3） |
| 4 | 盲區 | 本版**不收** | 沒有 role 錨點，無法安全區分一般留言；行形不一致；沒有 head 例證（§5） |
| 5 | 自訂 `verdict_pattern` | 逐字等於內建字串才套新規則；不同則維持 v0.7.1 行為 | 給使用者明確的相容邊界（§2.4、C-12） |
| 6 | `schema_version` | **報告 1→2；每週表 1→2；`mcq-report table` 只接受 schema 2 的報告（v1 整批 exit 2 `bad_schema_version`）；compare 輸出格式維持 1、前後輸入同版才比**；config／snapshot／input／向量／index／run／manifest／repos／population 維持原版；`tool_version` 不在本 PR 升（由緊接著的 release PR 升 0.8.0，見「實作後修訂」5）| 指標值語義變了（同一份輸入前後可能算出不同值），PMO 裁定報告版號要升；週表是同一批指標的報告，跟著升；獨立 table 不得把 v1 語義的列標成 v2；compare 的 delta 依輸入版號，混版直接拒絕（§7.4、D-13／D-14） |
| 7 | PR 切分 | **1 個 PR**（內部 commits：1a 白名單＋守衛／1b 放寬／架構角色／升版）；以 squash merge 或 merge commit 合併 | 不再有 PR-2 或 1b 的中間態：合併後 main 只有最終語義與版號；每個 commit 自己綠燈；向量檔不會互相衝突（§9、D-15） |
| 8 | 同一行兩個結論 | 第一個結論與 head 勝出；model 的重複段用 `(?!結論：)` 擋住第二個結論被吞進 model | 避免 M-1 的 pass→fail／head 換掉回歸；加 C-19 與向量（§2.2、§6.3） |
| 9 | pattern 失敗的可計入行 | **不擴大守衛**；維持 v0.7.1（`unparsed`、不影響指標） | 擴大會讓 baseline 中其餘 73 行不重複 unparsed 的 PR 全部變 null；v0.7.1 同樣忽略這類否定，不是回歸（§4.3、C-20） |
| 10 | `first_review_head_stale_prs` | **納入守衛**：有 pre-merge `unrecognized_verdict` 行的 merged PR → 該 PR 不計入、ticket 值 `null`，reason `unrecognized_verdict` | 與另三個 ticket 指標同一條規則；不新增鍵；per-PR 與 ticket 兩層都寫清楚（H2-3、C-15／C-16） |
| 11 | `clean` 非單調 | 維持 `null`，不另開 false 優先 | 「有審查、結論不明」不應寫成「未審」；文件與 release note 寫明（§4.2／§4.3） |

## 1. 現況與問題定位（只讀，未改碼）

- 內建 pattern 在 `src/taskquality/conventions.py:24`（`DEFAULT_CONFIG["verdict_pattern"]`）。目前模型欄是 `[^\s（）]+`，所以含空白或半形括號的顯示名不匹配；註記後的空白是固定一個；head 括號必須以 `head ` 開頭；結論與 head 之間不能再有括號；head 後只容忍 `；`／`;`。
- `extract_verdicts_detailed`（`conventions.py:133`）用同一個 regex 逐行匹配；`parsed` 的實務判定是 `role`／`model`／`verdict`／`head` 四個群組都非 `None`（`conventions.py:187`）。不匹配但符合 `^\S*審查：` 的行計入 `unparsed_verdict_lines`（`conventions.py:184`）。
- 結論分類只有 pass／fail／other（`conventions.py:196-202`）；`other` 會進 V，於是 `first_review_pass`、`fix_rounds`、`approved_head_stale` 變 `null`，而 `unreviewed_merged_prs` 仍把該 PR 視為「已審」（`score.py:180-209`、`score.py:283-285`）。
- `review_roles` 預設只有 `["審查"]`；`結構審查` 這類 role 可以匹配、但不進 V（`conventions.py:190`）。註記含「架構」／「結構」的舊寫法另計入 `structure_note_verdicts`（`conventions.py:191-195`）。
- 向量檔 `tests/vectors/review_lines.json` 目前 **54 筆**、12 鍵固定順序；`tests/test_review_line_vectors.py` 目前用 `DEFAULT_CONFIG["verdict_pattern"]` 的 regex 匹配後自算期望值（要改成共用 `evaluate_review_line`）。`tests/test_conventions_lock.py` 的 C-P1 逐列鎖住 `docs/periodic.md` §1 的表格，且 C-P7 鎖住 `config_digest` 與 `defaults` 輸出位元組。
- C-P1 的 `recognized` 欄目前是「regex 是否匹配」；白名單失敗的 row-24／row-25 在 regex 下匹配、在 `extract_verdicts_detailed` 下不進 V。這個不一致由 M-2 修正：`recognized` 改以 `parsed` 為準（§6.4）。
- `mcq-report table` 目前只檢查 `kind == "taskquality-report"`（`src/mcqreport/cli.py:177-178`），**不讀 report 的 `schema_version`**；`build_table` 的輸出 `schema_version` 直接取模組常數（`src/mcqreport/table.py:272`），與輸入報告的版號無關。這是 M3-1 的來源：升版後若拿 v1 報告跑 table，會得到 `schema_version: 2` 但列是 v1 語義。第四版要在 table 的路徑上加版本閘門（§7.4、C-22）。
- 因此本單不是只改一條 regex：向量、`docs/periodic.md` §1、C-P1 列、C-P7 字面值、`docs/review-lines.md`、`docs/taskquality.md` 必須同一個 PR 內一起改，否則 CI 一定紅。

## 2. 新文法（放寬 1–5）

### 2.1 兩個內建 pattern 與分派

新增模組常數（都在 `conventions.py`，不是 config 鍵）：

```python
ARCH_VERDICT_PATTERN = r"..."                                 # 下面的「架構／結構」pattern
ARCH_ROLE_PREFIXES = ("架構", "結構", "架構師")
ARCH_ROLE_SUFFIX = "審查"
```

分派規則（只在「內建文法」時啟用，見 §2.4）：

1. 用 `^\S*審查：` 取出 role 前綴（可重用 `VERDICT_LINE_PREFIX_RE` 的概念，但要比對到 role 群組）。
2. `role.startswith(ARCH_ROLE_PREFIXES) and role.endswith(ARCH_ROLE_SUFFIX)` → 用 `ARCH_VERDICT_PATTERN`。
3. 其餘 → 用 `config["verdict_pattern"]`（內建時就是 `DEFAULT_CONFIG["verdict_pattern"]`；不另設常數，見「實作後修訂」6）。
4. 兩者都不匹配 → 該行 `parsed=false`；若符合 `^\S*審查：` 則 `unparsed=true`。

**不是「含字樣」**：`資料結構審查` 雖然含「結構」，但開頭是「資」，所以走一般 pattern；有模型時 parsed、角色不在 `review_roles` → 不計入（與 v0.7.1 相同），沒有模型時 unparsed。`架構審查`、`結構審查`、`架構師結構審查` 都符合「開頭＋結尾」。`架構師` 已含在「架構」前綴內，列出三個前綴是照 PM 的裁定明寫，不影響結果。

### 2.2 一般審查 pattern（逐字）

```python
r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| )結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）"
```

逐段說明（與現行 §1 表格的差異）：

| 段落 | 新規則 | 對應放寬 |
|---|---|---|
| `role` | `\S*審查` 不變；全形冒號不變 | — |
| `model` | 以**單一半形空白**分隔的 token 序列；token 不可含空白、全形括號，但**可含半形括號與標點**。重複段是 `(?: (?!結論：)[^（）\s]+)*`：每個後續 token 不得以 `結論：` 開頭，避免同一行第二個結論被吞進 model（M-1）。因此 `Vendor Model X (Medium)`、`vendor/model-x(結構)` 都算 model；`(Medium)` 不會被當成註記（註記只認全形括號）。model 是**自由字串**，不驗證 provider/model 形狀；`審查：整體看起來不錯 結論：…` 會被接受，model=`整體看起來不錯`（L-6，既有取捨） | 1 |
| model 與結論之間 | 二選一：**(a)** 一個半形空白（無註記時）；**(b)** 全形註記 `（…）` 後接**零或一個**半形空白。因此 `…）結論：` 可收；`vendor/model-x結論：`（無註記又無空白）仍不收 | 2 |
| `verdict` | `[^（]+?`（惰性），到第一個全形開括號為止；`.strip()` 後才比對白名單 | — |
| 結論後、head 前 | 可選**一組**全形括號 `（…）`，內容不含 `）`；不進 verdict、不進任何指標。半形括號不行（會被併進 verdict 字串，通常因白名單失敗而 unparsed） | 4 |
| head 括號前綴 | `（` 之後、`head ` 之前可以有前綴，但前綴的每個位置都必須滿足：不是 7 碼以上**小寫**十六進位、不是 `head ` 字樣、不是 `；`／`;`。前綴可含空白、全形逗號、`r4` 之類的輪次字樣。因此 `（原審 head …）`、`（r4 …，head …）` 可收；`（審查對象 1111111；head …）`、`（審查對象 1111111，head …）`、`（原審 head 說明，head …）` 仍不收。**限制**：只擋小寫；大寫的第二個 SHA（`ABCDEF1`）不會被 lookahead 擋住，但 head 仍必須由 `head ` 字樣引導，所以 head 不會抓錯（L-4） | 3 |
| `head` | `[0-9a-f]{7,40}` 不變（小寫、7–40 碼、必填） | 不放寬 |
| head 後補充 | `[；;，,][^）]*`：新增全形逗號 `，` 與半形逗號 `,`；符合時 `nonstandard=true`。尾段可以再出現 `head ` 字樣（例如 `（原審 head 4cac21d；head 1111111）`）；head 取第一個合法者，第二個只在補充段，該行標 `nonstandard=true`（L-5） | 5 |
| 結尾 | 仍無 `$`；`）` 之後同一行的文字不影響解析。同一行若有第二個 `結論：`，第一個結論與 head 勝出，第二個被忽略（C-19） | — |

**前綴的設計理由**：用「不得含 7 碼以上小寫十六進位」與「不得含 `；`／`;`」機械地擋掉「括號裡先出現另一個 SHA」的常見寫法，避免把 `審查對象` 的 SHA 當成 head；用「不得含 `head `」確保括號裡第一個 `head ` 字樣就是 head，且它後面必須是合法 SHA。這是刻意的語意保護，不是為了美觀；它不是完整的「第二個 SHA 偵測器」（大寫不擋，見 L-4）。

**同一行兩個結論（M-1）**：`審查：vendor/model-x 結論：可以 merge（head 1234567）結論：要修（head 7654321）` → model=`vendor/model-x`、`verdict_class=pass`、head=`1234567`；第二個結論在 pattern 結尾之後，不影響解析。舊設計的 `(?: [^（）\s]+)*` 會把 `結論：可以 merge` 吞進 model，導致 pass→fail、head 換掉；新設計用 `(?!結論：)` 修正，54 筆既有向量的 regex 匹配結果不變（r3 腳本已驗）。

### 2.3 架構／結構審查 pattern（逐字）

```python
r"^(?P<role>\S*審查)：(?:(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| ))?結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）"
```

與一般 pattern 的唯一差別：`model`＋分隔空白整段是**可選**的，且 model 的重複段同樣加 `(?!結論：)`（M-1）。因此：

- `架構審查：vendor/model-z 結論：通過（head …）` → model=`vendor/model-z`。
- `架構師結構審查：結論：核准（head …）` → model 群組未匹配，解析時正規化為**空字串** `""`（不是 `null`）。
- `結構審查：結論：通過（head …）` → model=`""`、`verdict_class="pass"`、`counts_as_review=false`。
- `架構審查：結論：核准`（缺 head）→ 不匹配、`unparsed=true`。
- `審查：結論：通過（head …）`（一般角色缺模型）→ 用一般 pattern，不匹配、`unparsed=true`。放寬只給符合上述前綴／結尾的架構／結構角色，不擴大到一般審查。
- `資料結構審查：vendor/model-x 結論：通過（head …）` → 走一般 pattern；有模型 → parsed、不計入（與 v0.7.1 相同）。
- `資料結構審查：結論：通過（head …）`（無模型）→ 一般 pattern 缺模型 → `parsed=false`、`unparsed=true`；不會被 arch pattern 收走。

`model=""` 的選擇是為了守住「`parsed=false` 時 role／model／note／verdict_class／head 全為 `null`；`parsed=true` 時 model 是字串」這條既有不變量。代價是 model 可能是空字串，文件要明講（§7 文件同步）。D-2 已決定用 `""`。

### 2.4 自訂 `verdict_pattern` 的相容性

定義 `is_builtin_grammar(config) = config["verdict_pattern"] == DEFAULT_CONFIG["verdict_pattern"]`（逐字相等）。

- **相等**：套用 §2.2／§2.3 的分派、§3 的 role 規則、§4 的白名單與守衛。使用者只改 `review_roles`／`pass_verdicts`／`fail_verdicts` 時，仍然套新規則（因為 pattern 沒被改）。
- **不相等**：只用使用者的 pattern，行為與 v0.7.1 相同——不套架構分派、不套白名單、不套守衛（`other` 仍進 V）、不套新前綴／逗號規則。使用者自己負責 pattern 的形狀。
- 文件要寫：要新語義，請用 `taskquality defaults` 印出的新 pattern 逐字貼上，不要手改；手改一個字就會失去新規則。這是刻意的相容邊界，不是 bug（D-7）。
- `formats.validate_config` 不變：仍要求 `role`／`model`／`verdict`／`head` 四個具名群組；新 pattern 都有。沒有新 config 鍵，`config_digest` 的鍵集合不變（值會變，因為 pattern 字串變了）。

### 2.5 共用解析函式（模組內介面）

在 `conventions.py` 新增（名稱可調，實作報告要寫實際名稱）：

```python
def evaluate_review_line(line: str, config: dict, *, compiled=None) -> dict:
    """回傳一行的分類結果；不讀檔、不連網、不讀時鐘。"""
```

回傳鍵（前 10 個對應向量的非 id／line 欄位；`verdict_raw`／`unrecognized_verdict` 是內部用，不進向量、不進報告）：

```
parsed, role, model, note, verdict_class, head,
counts_as_review, unparsed, nonstandard, structure_note,
verdict_raw, unrecognized_verdict
```

`extract_verdicts_detailed` 改成呼叫它：`unparsed`／`structure_note`／`nonstandard` 直接加總；`counts_as_review` 為真時把 `role`／`model`／`verdict_class`／`head` 放進 V；`unrecognized_verdict` 為真時另計內部計數（§4.1）。這樣「一行的語義」只有一個地方定義；`score.py` 不需要知道 regex。

判定順序（重要，決定白名單與結構註記的互動）：

1. 匹配 pattern；不匹配 → `parsed=false`，`unparsed = bool(VERDICT_LINE_PREFIX_RE.match(line))`，`unrecognized_verdict=false`。
2. 檢查 `role`／`verdict`／`head` 非 `None`；`model` 只在架構 pattern 可為 `None`，正規化為 `""`。
3. `role` 不在 `review_roles` → `counts_as_review=false`，但保留 `parsed=true` 與 `verdict_class`（pass／fail／other）。**白名單與守衛不套用在這一類**。
4. `role` 在 `review_roles` 且 `note` 含「架構」／「結構」→ `structure_note=true`、`counts_as_review=false`，保留 `parsed=true` 與 `verdict_class`。**白名單與守衛也不套用在這一類**（否則舊式結構註記的自由敘述會從 `structure_note_verdicts` 掉到 `unparsed`）。
5. 其餘（可計入候選）：`verdict_raw.strip()` 不在 `pass_verdicts`／`fail_verdicts` → 整行視為**不匹配**：`parsed=false`、所有欄位 `null`、`unparsed=true`、`counts_as_review=false`、`nonstandard=false`、`structure_note=false`，並設內部旗標 `unrecognized_verdict=true`。
6. 可計入且白名單通過 → `verdict_class` 為 pass／fail；若 head 後緊接 `；;，,` 則 `nonstandard=true`；`unrecognized_verdict=false`。
7. `other` 只會出現在第 3、4 類（非可計入角色／結構註記）與 input 覆寫。

**pattern 匹配 ≠ 可計入（M-2）**：第 5 類的 pattern 形狀是匹配的，但 `parsed=false`。文件與 C-P1 不得用「regex 是否匹配」當 `recognized`；`recognized` 以 `parsed` 為準（§6.4）。`taskquality defaults` 印出的 pattern 會匹配這類行，但 `extract_verdicts_detailed` 不會把它放進 V；docs §1 要寫「形狀匹配但結論不在白名單 → 未解析」，不能寫「pattern 不匹配」。

## 3. 架構／結構審查角色行（放寬 6）

### 3.1 分類方式

- 用 role 判斷：role 以「架構」「結構」「架構師」任一開頭，且以「審查」結尾 → 走 `ARCH_VERDICT_PATTERN`。`架構審查`、`架構師結構審查`、`結構審查` 都涵蓋；`資料結構審查`、`安全審查` 不涵蓋（走一般 pattern）。不是「含字樣」。
- 不加新欄位、不加新計數。理由：
  - 12 欄位的鍵與順序不動；`role` 已經逐字保留（`架構審查`／`架構師結構審查`），要區分的人看 role 就好。
  - `counts_as_review=false` 已經表達「不計一般審查」；再加一個 `arch_verdicts` 會多一個 metrics 鍵，C-18 要求 metrics 鍵集合不變（即使本單已因指標語義升 `schema_version`，新增鍵仍是另一個決定），代價大於收益。
  - 舊式「`審查：…（架構師）`」仍走 `structure_note_verdicts`，語義不變；新式角色行不進 `structure_note`（`structure_note=false`），因為它不是靠註記排除，而是 role 本來就不在 `review_roles`。
- `核准` 之類的結論：不在 `pass_verdicts`／`fail_verdicts`，所以 `verdict_class="other"`；但 role 不可計入，**不會**進 V、不會產生 `unrecognized_verdict` 警告、不會觸發守衛、不會讓任何指標變 `null`。這是「已解析、不計一般審查」的具體含義（D-3）。
- 不把 `核准` 加進 `pass_verdicts`：那會讓一般 `審查：… 結論：核准` 也變成 pass，改變一般審查的語義，超出本單範圍。
- 不新增 `arch_roles`／`arch_verdict_pattern` config 鍵：現行 config 要求「所有必填鍵都要給」，加鍵會讓既有 config 全部 `config_bad_shape`；要加就得升 config schema，本單不做。

### 3.2 邊界

- 缺 head：仍 `unparsed=true`（head 必填不放寬）。
- 半形冒號：role 前綴不匹配，`parsed=false`、`unparsed=false`（與現行 `審查:` 一致）。
- 一般 `審查` 缺模型：`unparsed=true`（放寬只給架構／結構 role）。
- `資料結構審查：vendor/model-x 結論：通過（head …）`：走一般 pattern；`parsed=true`、`role="資料結構審查"`、`verdict_class="pass"`、`counts_as_review=false`、`unparsed=false`（與 v0.7.1 相同）。
- `資料結構審查：結論：通過（head …）`（無模型）：一般 pattern 不匹配、`parsed=false`、`unparsed=true`；不會被 arch pattern 收走（收窄規則的重點）。
- 架構 role 但結論是自由敘述（例如 `核准`、`同意`）：`parsed=true`、`other`、`counts_as_review=false`、`unparsed=false`、`unrecognized_verdict=false`。
- `review_roles` 被使用者改成包含 `架構審查` 時：該行會變成可計入候選，於是白名單與守衛生效（`核准` → `unparsed`／`unrecognized_verdict`）。文件要提醒：要計入就必須把結論字加進 `pass_verdicts`／`fail_verdicts`。

## 4. verdict 白名單與守衛（決策 3、D-1(a)）

### 4.1 新歸類：`unparsed` ＋ 內部計數，不是可計入的 `other`

對「可計入角色、非結構註記」的行：`verdict_raw.strip()` 不在 `pass_verdicts` 也不在 `fail_verdicts` → `parsed=false`、`verdict_class=null`、`unparsed=true`、`counts_as_review=false`，整行不進 V；同時 `evaluate_review_line` 回傳內部旗標 `unrecognized_verdict=true`。

**觸發條件是「pattern 匹配後白名單失敗」，不是「pattern 不匹配」**：半形括號的結論（`審查：vendor/model-x 結論：要修 (輕)（head abc1234）`）會被 `[^（]+?` 吞進 matched verdict `要修 (輕)`（pattern 匹配），白名單失敗 → `unrecognized_verdict=true`、觸發守衛；依 §2.5 步驟 5，回傳的 `parsed=false` 且所有欄位（含 `verdict_raw`）為 `null`。全形兩組括號（`要修（輕）（補充）（head …）`）是 pattern 失敗 → `unrecognized_verdict=false`、不觸發（H2-2 殘留）。兩者都不是誤判；觸發的那邊方向保守（指標變 null）。C-25 釘住這個邊界。

**為什麼要內部計數**：若不守衛，白名單失敗的否定會被靜默忽略，`clean`／`first_review_pass`／`fix_rounds`／`approved_head_stale` 會把「結論不明」誤寫成「通過」（H-1：S4 的明確否定被忽略，`clean` 由 `null` 變 `true`）。D-1(a) 的守衛只針對這個來源：只要一個 PR 在 `merged_at` 之前（含同秒）有至少一行這種「結論不被承認」的行，該 PR 的 `first_review_pass`／`fix_rounds`／`approved_head_stale`／`first_review_head_stale` 就回 `null`；整個 ticket 的對應 metrics（含 `first_review_head_stale_prs`）與 `clean` 也回 `null`。這不是把行放回 V，也不是把它算成 `other`；是「結論不可用 → 指標未知」。**注意**：這裡只說守衛；放寬 1–5 是另一個來源，會讓原本讀不到的真審查被計入，方向見 §4.2／§4.3。

**內部計數與傳遞**（不新增 metrics 鍵、不新增報告頂層鍵）：

- `evaluate_review_line` 只回傳一行的 `unrecognized_verdict` 布林值（內部）。
- `extract_verdicts_detailed` 多回一個 `unrecognized_verdict_lines`（int，內部）。計算方式：掃 comments 時，把 `unrecognized_verdict=true` 的留言 `created_at` 記下來；迴圈結束後，若 `merged_at` 不是 `None`，只數 `at <= merged_at` 的（與 V 的時間過濾一致）；`merged_at` 是 `None`（open／closed_unmerged）則全數計。合併後才貼的這類行算 post-merge，**不觸發守衛**；它們仍計入 `unparsed_verdict_lines`（見下一點）。
- `unparsed_verdict_lines` **同時計入**這些行（不受 `merged_at` 影響，維持可見）；它的 warning 文字改成涵蓋「pattern 不匹配」與「結論不在白名單」兩種（§7.1）。`unrecognized_verdict_lines` 本身不進 `pr_results`、不進 `metrics`、不進報告；只有 `score.py` 內部使用。
- `score.py` 的 per-PR 迴圈讀 `v_info["unrecognized_verdict_lines"]` 為 `pr_unrecognized`：`pr_unrecognized > 0` 時，把該 PR 的 `first_review_pass`／`fix_rounds`／`approved_head_stale`／`first_review_head_stale` 設為 `None`，`missing` reason 用既有的 `unrecognized_verdict`；`re_reviews` 不動（見 §4.3）。同時累積 `has_unrecognized_merged = True`（僅 `state == "merged"`）。
- ticket 層：`has_unrecognized_merged` 為真時，`review_first_pass`／`fix_rounds`／`approved_head_stale`／`first_review_head_stale_prs` 四個 metrics 設為 `None`，`metric_missing` reason 用 `unrecognized_verdict`；`clean` 在 `status == "complete"` 時強制 `None`，`clean_reasons` 用 `unrecognized_verdict`。`unreviewed_merged_prs` 照原公式（V 空 → 未審），不因守衛改變。`first_review_head_stale_prs` 不是 `clean` 的條件，null 不影響 `clean`。
- 若 `V is None`（input 覆寫 `verdicts: null`），沒有掃 comments，`unrecognized_verdict_lines=0`；行為與舊的 `input_null` 相同。
- `verdict_class="other"` 不會消失：非可計入角色（架構／安全等）、舊式結構註記、input 覆寫仍可能是 `other`；內建文法下 comments 的自由敘述不再產生 `other`。
- **不擴大守衛（H2-2）**：pattern 不匹配、但 role 在 `review_roles`、非結構註記、符合 `^\S*審查：` 的行，維持 v0.7.1：`parsed=false`、`unparsed=true`、不進 V、不觸發守衛、不影響指標。這是刻意不擴大；詳見 §4.3 與 C-20。注意：**這裡的 pattern 失敗不包括半形括號**；半形括號是 pattern 匹配、白名單失敗，會觸發守衛（C-25）。

### 4.2 影響表與 S2–S6 預期值

§4.2 有三個來源，必須分開看：

- **來源 A（白名單守衛，D-1(a)／H2-3）**：白名單失敗的行不進 V；若 PR 有 pre-merge 的 `unrecognized_verdict` 行，四項指標＋`first_review_head_stale_prs`＋`clean` 回 `null`。這個來源只會讓值變 `null`，不會讓 `null`／`false` 變 `true`／整數。
- **來源 B（放寬 1–5，H2-1）**：v0.7.1 讀不到的真審查行（模型空白、註記後空白、head 前綴、結論後括號、head 後逗號）變成可計入；值可能由 `null`／`false` 變 `true`／整數，`clean` 可能 `false→true`（R1–R3），`candidate_merged` 分母會變大。這是正確化，不是回歸。
- **來源 C（架構角色，同一 PR 的 commit 2）**：架構行 parsed 但不計入，不影響一般審查指標；`unparsed` 會減少（S9），可見性不變（現在是 parsed、不計入）。

下表若只寫「舊／新」而沒有註明來源，指的是**來源 A 的守衛效果**；來源 B 另列 R1–R3。

| 指標 | 舊行為（`other` 進 V） | 新行為（白名單失敗 → unparsed ＋ 守衛；來源 A） |
|---|---|---|
| `verdicts` | `other` 行算一筆 | 該行不進 V；筆數減少。放寬 1–5（來源 B）會讓原本 unparsed 的真審查進 V，筆數可能增加（R1–R3 0→1） |
| `first_review_pass` | 第一筆是 `other` → `null`；否則由第一筆決定 | 只要 PR 有 pre-merge 的 `unrecognized_verdict` 行 → `null`（`unrecognized_verdict`）；否則由剩下的第一筆決定。來源 A 不會由 true／false 變成 true；來源 B 可能 `null→true`（R1–R3） |
| `fix_rounds` | V 中任一 `other` → `null`；否則數 fail | 有 pre-merge 的 `unrecognized_verdict` 行 → `null`；否則數剩下 V 的 fail。來源 A 不會由 `null` 變整數；來源 B 可能 `null→0`（R1–R3） |
| `re_reviews` | `other` 行仍佔一個 head，可能多一輪 | 該行不在 V，head 序列少一筆；可能變小（S5：1→0）。**不守衛**；來源 B 可能 `null→0`（R1–R3）。見 §4.3 |
| `approved_head_stale` | 最後一筆是 `other` → `null` | 有 pre-merge 的 `unrecognized_verdict` 行 → `null`；否則由剩下最後一筆決定。來源 A 不會由 `null`／`false` 變成 `true`；來源 B 可能 `null→false`（R1–R3） |
| `first_review_head_stale_prs` | 由 V[0] 的 head 與最終 head 比較 | **H2-3 納入守衛**：ticket 有任一 pre-merge `unrecognized_verdict` 的 merged PR → 該 PR 的 `first_review_head_stale=null`（missing reason），ticket `first_review_head_stale_prs=null`（`metric_missing` reason）；否則照舊由 V[0] 與最終 head 比較。來源 B 在 R1–R3 是 0→0。不影響 `clean` |
| `unreviewed_merged_prs` | `other` 行讓 `verdicts > 0`，PR 不算未審 | V 空 → `verdicts == 0`，PR 算未審先合。來源 A 只會增加；來源 B 會讓原本 V 空變 V 非空，因此可能減少（R1–R3 1→0） |
| `clean` | 可能 `null`／`false`；有 `other` 時不會是 `true` | 只要 ticket 有任一 merged PR 有 pre-merge 的 `unrecognized_verdict` 行 → 強制 `null`（`unrecognized_verdict`）。來源 A 不會由 `true` 變 `null`；可能由 `false` 變 `null`（S6）。此強制 null 優先於 `c1 == false`（未審），所以只有自由敘述的 PR 會是 `clean=null`，不是 `false`。來源 B 可能 `false→true`（R1–R3）；`clean` 因此**非單調**（見下） |
| `unparsed_verdict_lines` | 只數 pattern 不匹配的行 | 來源 A 也數白名單失敗的行（不受 `merged_at` 影響）；來源 B 會讓原本讀不到的真審查變成 parsed，因此可能減少（R1–R3 1→0；S9 1→0） |
| `nonstandard_verdict_lines` | 只數 parsed 且 head 後有 `；;` 的行 | 來源 A 不增加（白名單失敗的行 `nonstandard=false`）；來源 B 的放寬 5 會讓 head 後逗號行 parsed 且 `nonstandard=true`，因此可能增加（C-5） |
| `post_merge_verdicts` | 只數 `at > merged_at` 的 V | 不變；白名單失敗的行不是 V，合併後才貼的這類行不觸發守衛，但計入 `unparsed_verdict_lines` |

**S2–S6 的逐項預期值**（數值已用 r3 的腳本重跑，含 `first_review_head_stale_prs` 欄；S1–S6、S8、S9 與本表逐格一致，0 mismatch）：

| 指標 | S2 pass@A → 自由@A | S3 自由否定@A → pass@A | S4 pass@A → 自由否定@A | S5 pass@A → 自由@B | S6 自由@A → pass@B |
|---|---|---|---|---|---|
| `verdicts` | 2→1 | 2→1 | 2→1 | 2→1 | 2→1 |
| `first_review_pass` | true→null | null→null | true→null | true→null | null→null |
| `fix_rounds` | null→null | null→null | null→null | null→null | null→null |
| `re_reviews` | 0→0 | 0→0 | 0→0 | **1→0** | **1→0** |
| `approved_head_stale` | null→null | false→null | null→null | null→null | true→null |
| `first_review_head_stale_prs` | 0→null | 0→null | 0→null | 0→null | 0→null |
| `unparsed_verdict_lines` | 0→1 | 0→1 | 0→1 | 0→1 | 0→1 |
| `unreviewed_merged_prs` | 0→0 | 0→0 | 0→0 | 0→0 | 0→0 |
| `clean` | null→null | null→null | null→null | null→null | **false→null** |

S2–S6 都有 pre-merge 的 `unrecognized_verdict` 行，所以 `first_review_head_stale_prs` 一律 null；這是 H2-3 的守衛，不是放寬造成的。半形括號的邊界（pattern 匹配、白名單失敗 → 觸發守衛）不在這五個情境裡，另由 C-25 釘住（`clean=None`、`unparsed=1`）。

補充情境：

| 情境 | 指標 | v0.7.1 → 新 | 說明 |
|---|---|---|---|
| S1 只有自由敘述（merged） | `verdicts` | 1→0 | 該行不進 V |
| | `first_review_pass`／`fix_rounds`／`approved_head_stale` | null→null | 守衛維持 null（reason 由 `unrecognized_verdict` 起算） |
| | `first_review_head_stale_prs` | 0→null | H2-3 守衛（有 pre-merge `unrecognized_verdict` 行） |
| | `re_reviews` | 0→null | V 空，沒有可比較的 head；不是守衛造成的 |
| | `unparsed_verdict_lines` | 0→1 | 白名單失敗同時計入 |
| | `unreviewed_merged_prs` | 0→1 | V 空 → 未審先合 |
| | `clean` | null→null | 強制 null（優先於 c1=false） |
| S8 三行：pass@A、自由@B、pass@B | `verdicts` | 3→2 | 自由行不進 V |
| | `first_review_pass` | true→null | 守衛 |
| | `re_reviews` | 1→1 | 剩下 pass@A→pass@B 仍有一次 head 變化；**不是 1→0**（M-3：三行例子不能拿來當 1→0 的例子） |
| | `approved_head_stale` | true→null | 守衛 |
| | `first_review_head_stale_prs` | 0→null | H2-3 守衛 |
| | `clean` | false→null | 守衛 |
| S9 架構無模型（merged） | `unparsed_verdict_lines` | 1→0 | 架構行現在 `parsed=true`、不計一般審查，所以不再算 unparsed（L-7）；可見性不變（parsed、不計入），不是變好 |
| | `unreviewed_merged_prs` | 1→1 | V 仍空 |
| | `first_review_head_stale_prs` | 0→0 | 沒有 `unrecognized_verdict` 行，守衛不觸發 |
| | `clean` | false→false | 守衛不觸發（沒有 `unrecognized_verdict` 行） |

**放寬 1–5 的效果（來源 B；R1–R3）**：以下三筆都是合成行、都只有這一行、都 merged、head 都是 A；v0.7.1 讀不到，新文法可計入。數值來自複審附錄 `out-extra-r3.txt`：

| 情境（只有這一行） | `verdicts` | `first_review_pass` | `fix_rounds` | `re_reviews` | `approved_head_stale` | `unparsed` | `unreviewed` | `first_review_head_stale_prs` | `clean` |
|---|---|---|---|---|---|---|---|---|---|
| R1 模型含空白：`審查：Vendor Model X (Medium) 結論：可以 merge（head abc1234）` | 0→1 | null→true | null→0 | null→0 | null→false | 1→0 | 1→0 | 0→0 | **false→true** |
| R2 註記後無空白：`審查：vendor/model-x（pipe a）結論：可以 merge（head abc1234）` | 0→1 | null→true | null→0 | null→0 | null→false | 1→0 | 1→0 | 0→0 | **false→true** |
| R3 head 前綴：`審查：vendor/model-x 結論：可以 merge（原審 head abc1234）` | 0→1 | null→true | null→0 | null→0 | null→false | 1→0 | 1→0 | 0→0 | **false→true** |

`review_first_pass` 的 ticket 值由 `null`（`no_verdict`）變 `{num:1, den:1}`；`candidate_merged` 0→1，`review_first_pass`／`fix_rounds`／`re_reviews` 的分母跟著變。`approved_head_stale` 欄是 per-PR 值；ticket 的 `approved_head_stale` 是 0（false 不計入 stale）。這是放寬讓「原本讀不到的真審查」被計入，不是守衛；`clean` 由 false 變 true 是正確化，不是回歸。release note 要寫明同一輸入前後不可直接比。

**`clean` 的非單調性（維持 null）**：沒有留言的合併 PR → `clean=False`（c1 失敗）；同一 PR 加一行無法辨識的留言 → `clean=None`（守衛）。也就是「有審查、結論不明」比「沒審」更不確定。這是刻意的：`clean=false` 是「已知不乾淨」，不是「未審」；把「有審查、結論不明」寫成「未審」會誤導。維持 null，不另開 false 優先；release note 要寫明。

**H2-2 的殘留（不擴大守衛）**：`pass@A` 後接 `審查：vendor/model-x 結論：要修（head abc1234說明）`（head 後直接接文字、pattern 不匹配）或 `審查：vendor/model-x 結論：要修`（無 head）→ 第二行 `parsed=false`、`unparsed=true`、不進 V；`first_review_pass=true`、`fix_rounds=0`、`clean=true`（與 v0.7.1 相同），不觸發守衛。這兩筆是 C-20 的向量；擴大守衛會讓 baseline 中其餘 73 行不重複 unparsed 的 PR 全部變 null，範圍過大（PM 裁定不擴大）。

**M-3 的 re_reviews 例子**：`pass@A, 自由敘述@B`（S5）是 1→0；三行 `pass@A, 自由@B, pass@B`（S8）是 1→1。§4.2 與 release note 一律用單行 S5 當例子，不再用三行例子。

### 4.3 風險與護欄（依來源拆開）

**來源 A：白名單守衛（D-1(a)／H2-3）**

- **只會把值變成 `null`**：`first_review_pass`／`fix_rounds`／`approved_head_stale`／`first_review_head_stale_prs`／`clean` 在來源 A 下只會被設為 null；這個來源不會把任何值變成 true／整數／0／1，也不會讓指標更樂觀。
- **`clean` 的強制 null 優先於 `c1 == false`**：只有自由敘述的 PR 會同時有 `unreviewed_merged_prs=1` 與 `clean=null`（不是 `false`）。這是照 D-1(a) 的字面落地；未審訊號仍在 `unreviewed_merged_prs` 與 `missing` 的 `clean: unrecognized_verdict`。PM 已裁定維持 null（D-12），不另開 false 優先。
- **合併後才貼的白名單失敗行**：不觸發守衛（時間過濾在 `merged_at`），但仍計入 `unparsed_verdict_lines`；不會影響任何審查指標。
- **`unrecognized_verdict` warning**：內建文法下 comments 的自由敘述不再進 V，所以這個 warning 在 comments 來源不再出現；只剩 input 覆寫（自訂 pattern 仍可能有 `other`，屬 v0.7.1 路徑）。
- **白名單失敗的 warning 確切字串**：`unparsed_verdict_lines: {n} verdict-like line(s) did not produce a usable verdict (pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)`。代碼前綴不變、不含結論原文。**不另發** `unrecognized_verdict_lines` warning：`unparsed_verdict_lines` 已涵蓋，不新增 warning 代碼。

**來源 B：放寬 1–5（H2-1，已接受）**

- v0.7.1 讀不到的真審查行現在可計入；R1–R3 的 `clean` false→true、`unreviewed` 1→0、`first_review_pass` null→true、`fix_rounds` null→0、`approved_head_stale` null→false、`unparsed` 1→0。這是正確化，不是回歸。
- `candidate_merged` 分母會變大（R1–R3 0→1）；`review_first_pass`／`fix_rounds`／`re_reviews` 的分母跟著變。release note 要寫「同一輸入前後不可直接比」。
- `nonstandard_verdict_lines` 可能增加（放寬 5 的逗號行）；`unparsed` 可能減少。
- 不要把「放寬」說成「守衛」；單一 PR 的完成判準只要求「變化限於 §4.2 的來源 A／B（commit 1a／1b），且 C-n 都有測試」；來源 C 是同一個 PR 的 commit 2。

**來源 C：架構角色（同一 PR 的 commit 2）**

- 架構無模型行由 unparsed 變 parsed／不計入；`unparsed` 1→0（S9）。可見性不變（它現在是 parsed、不計入），不是變好；不影響一般審查指標。

**殘留（H2-2，不擴大守衛）**

- pattern 失敗的可計入行（`head abc1234說明`、無 head 的 `結論：要修`）維持 v0.7.1：`parsed=false`、`unparsed=true`、不進 V、不觸發守衛、不影響指標。`pass@A` + 這類否定 → `first_review_pass=true`、`fix_rounds=0`、`clean=true`（v0.7.1 相同），不是回歸；擴大守衛會讓 baseline 中其餘 73 行不重複 unparsed 的 PR 全部變 null，範圍過大。新增兩筆向量（C-20）。
- **半形括號不是這裡的殘留**：`要修 (輕)（head abc1234）` 是 pattern 匹配後白名單失敗，會觸發守衛（C-25；`clean=None`、`unparsed=1`）。只有 pattern 失敗（全形兩組 `（輕）（補充）`、缺 head、head 後直接接文字）才不觸發。兩者都不是誤判，方向保守。
- `re_reviews` 不受守衛；可能減少（S5 1→0；R1–R3 null→0）。同一 PR 的 `clean` 若被守衛或放寬影響，需看 §4.2 的來源；不要用單一方向概括。
- `clean` 非單調：沒有留言 → false；加一行無法辨識 → null。維持 null；理由見 §4.2。

**輸出文字**

- release note 要點名：`可以merge`（無空白）以前是 `other`、計入 V；現在是 `unparsed`、不進 V。若它是 PR 唯一一行，`unreviewed_merged_prs` 加一、四項指標、`first_review_head_stale_prs` 與 `clean` 回 `null`（L-8）。
- release note 要寫：報告與每週表的 `schema_version` 由 1 升 2；`mcq-report table` 只接受 schema 2 的報告（v1 整批拒絕）；`compare` 只比同版（1／1 或 2／2），混版 exit 2；同一輸入前後不可直接比；放寬會讓 `clean` 由 false 變 true、`unreviewed` 由 1 變 0、`first_review_pass` 由 null 變 true、`fix_rounds` 由 null 變 0；守衛會讓值變 null；`candidate_merged` 分母會變。完整的 release note 草稿見 §7.5（含 下游成本系統 的「第一次 v1／v2 比較會 exit 2」）。

## 5. 盲區（決策 4）：本版不收

### 5.1 樣式與為什麼同一個 regex 收不進來

工單列的樣式（占位符）：

- `補審結果（<模型>） 結論：<結論>（head <sha>）`
- `補審（<模型>） 結論：<結論>（head <sha>）`
- `審查（<r 輪>…） 結論：<結論>（head <sha>）`（注意：這一條的「審查」後面是括號、**沒有冒號**）

三個共同點：**第一行不是以 `…審查：` 開頭**（`審查（r4）` 的 `（r4）` 在冒號前；`補審`／`補審結果` 根本沒有「審查」二字）。目前的 role 錨點 `^\S*審查：` 與 `\S*審查` 都要求「審查」緊貼全形冒號，所以整行連 pattern 都進不去，`unparsed` 也不計（`VERDICT_LINE_PREFIX_RE` 不匹配）——這就是 v0.5.0「完全看不到」的原因。

要收進來，等於要新增一種語法：`<標籤>[（<模型或輪次>）] 結論：…`，其中括號有時是模型、有時是輪次，role 也不一定是「審查」。這不是同一個 regex 的小放寬，而是：

1. 需要一份標籤白名單（`補審`、`補審結果`、`審查`…），否則任何含 `結論：` 的留言都可能被收。
2. 需要把括號內容按 role 決定是 model 還是 note（`補審（模型）` vs `審查（r4）`），這是 role 相關的後處理。
3. 需要決定 role 值（`補審` 在 `review_roles` 裡嗎？預設不在，所以收了也不計；那收了只是把 unparsed 變成 parsed/不計，意義有限）。
4. 沒有 head 的例證：若這些行沒有 head，收了也過不了「head 必填」，最後還是 unparsed；若有 head，格式未知，不能先寫死。

### 5.2 誤收風險與為什麼擋不住

若把 role 放寬成「任何非空白字串＋可選括號」，一般留言 `補充：結論：可以 merge（head 4cac21d）`、`說明（A） 結論：…` 都會被收成審查行；用「必須有 head」也擋不住，因為一般留言也可能貼 SHA。合成資料可以證明「我們列的誤收反例」是 0，但無法證明真實世界是 0；這與工單「在合成資料上證明誤收 0」的要求不符。

### 5.3 建議與文件寫法

- **本版不收**；`VERDICT_LINE_PREFIX_RE` 維持 `^\S*審查：`，所以這些行仍然 `parsed=false`、`unparsed=false`（不進任何計數，維持 v0.7.1 的可見性）。
- `docs/review-lines.md` §1 新增「已知盲區（本版不收）」小段：列出三個占位符樣式、說明原因（沒有 role 錨點、括號語義不一致、head 例證不足），並註明「若未來要收，會是新的語法與新的標籤白名單，不是本 pattern 的放寬」。
- PR 內文用占位符列出這三類與「未收」的決定；**不另開單**（照工單）。
- 加向量釘住「不誤收」：這三類各一筆 `parsed=false`、`unparsed=false`；另加一筆一般留言含 `結論：` 的反例。**L-3**：第三類的占位符是**無冒號**的 `審查（r4） 結論：…`，原本的 `blind-review-round-paren` 用的是有冒號的 `審查（r4）：…`；兩者都要有向量，無冒號那筆補在 §6.3（`blind-review-round-paren-no-colon`）。
- 若 PM 認為必須收：需要另一次設計（標籤白名單＋role 相關的括號正規化＋head 規則），本設計不假裝它能用同一個 regex 安全完成（D-4 已決定本版不收）。

## 6. 測試向量計畫

### 6.1 規則

- 先改 `tests/vectors/review_lines.json`，再改實作；同一個 PR 內 commit 順序如此，PR head 必須全綠。
- 12 鍵與順序不變：`id, line, parsed, role, model, note, verdict_class, head, counts_as_review, unparsed, nonstandard, structure_note`。
- id 用 kebab-case；`line` 一律合成資料；每條「仍不收」至少一筆反例；白名單正反各一；盲區誤收反例一組。
- 向量檔的 `schema_version` 維持 1（它是測試檔的格式版號；12 鍵與順序沒變。報告／週表的升版與它無關；向量值本身是本單要翻的資料）。
- `test_review_line_vectors.py` 改為呼叫 §2.5 的 `evaluate_review_line`，不要再自己複製一份 regex 邏輯；向量檔仍是字面 oracle（期望值不從程式推導）。測試只取 12 個向量欄位比對，忽略 `verdict_raw`／`unrecognized_verdict` 兩個內部鍵。
- 既有 54 筆；本單翻轉 6 筆（不改 id、不改 line）、新增 34 筆，總數 88 筆（`len(vectors) >= 40` 仍成立）。

以下表格的欄位縮寫：P=`parsed`、C=`counts_as_review`、U=`unparsed`、NS=`nonstandard`、SN=`structure_note`、VC=`verdict_class`；`—` 表示 `null`。`model` 的 `""` 是空字串，不是 `null`。

### 6.2 既有向量要翻的（不改 id、不改 line）

| id | P | role | model | note | VC | head | C | U | NS | SN |
|---|---|---|---|---|---|---|---|---|---|---|
| `periodic-row-17-extra-paren-before-head-pass` | true | 審查 | vendor/model-x | — | pass | 4cac21d | true | false | false | false |
| `periodic-row-18-extra-paren-before-head-fail` | true | 審查 | vendor/model-x | — | fail | e786beb | true | false | false | false |
| `periodic-row-19-model-spaces` | true | 審查 | vendor/Model X (Medium) | — | pass | 8521f31 | true | false | false | false |
| `model-display-name-spaces` | true | 審查 | Vendor Model X (Medium) | — | pass | 8521f31 | true | false | false | false |
| `periodic-row-24-verdict-no-space-other` | false | — | — | — | — | — | false | true | false | false |
| `periodic-row-25-verdict-unknown-other` | false | — | — | — | — | — | false | true | false | false |

`head-not-at-start-of-paren`（`（審查對象 1111111；head 2222222）`）維持 `P=false, U=true`，不翻；它的 line 不重複新增。row-24／row-25 是白名單失敗：pattern 形狀匹配，但 `parsed=false`、`unparsed=true`、不進 V；`unrecognized_verdict` 內部為 true（守衛用），不進向量欄位。

### 6.3 新增向量（34 筆）

| id | line（合成） | P | role | model | note | VC | head | C | U | NS | SN |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `model-halfwidth-paren-display-name` | `審查：Vendor Model (High) 結論：要修（head 30b3c96）` | true | 審查 | Vendor Model (High) | — | fail | 30b3c96 | true | false | false | false |
| `model-display-name-no-space-before-conclusion` | `審查：Vendor Model X (Medium)結論：可以 merge（head 8521f31）` | false | — | — | — | — | — | false | true | false | false |
| `model-fullwidth-space-unparsed` | `審查：Vendor　Model 結論：可以 merge（head 8521f31）` | false | — | — | — | — | — | false | true | false | false |
| `note-no-space-before-conclusion` | `審查：vendor/model-x（pipe a, high）結論：可以 merge（head 1234567）` | true | 審查 | vendor/model-x | pipe a, high | pass | 1234567 | true | false | false | false |
| `note-two-spaces-before-conclusion` | `審查：vendor/model-x（pipe a, high）  結論：可以 merge（head 1234567）` | false | — | — | — | — | — | false | true | false | false |
| `head-prefix-round-label` | `審查：vendor/model-x 結論：可以 merge（原審 head 4cac21d）` | true | 審查 | vendor/model-x | — | pass | 4cac21d | true | false | false | false |
| `head-prefix-round-and-comma` | `審查：vendor/model-x 結論：要修（r4 修正，head 30b3c96）` | true | 審查 | vendor/model-x | — | fail | 30b3c96 | true | false | false | false |
| `head-prefix-second-sha-comma-unparsed` | `審查：vendor/model-x 結論：可以 merge（審查對象 1111111，head 2222222）` | false | — | — | — | — | — | false | true | false | false |
| `head-prefix-head-without-sha-unparsed` | `審查：vendor/model-x 結論：可以 merge（原審 head 說明，head 2222222）` | false | — | — | — | — | — | false | true | false | false |
| `verdict-extra-paren-two-groups-unparsed` | `審查：vendor/model-x 結論：要修（輕）（補充）（head e786beb）` | false | — | — | — | — | — | false | true | false | false |
| `verdict-extra-halfwidth-paren-unparsed` | `審查：vendor/model-x 結論：要修 (輕)（head e786beb）` | false | — | — | — | — | — | false | true | false | false |
| `non-arch-substring-role-general` | `資料結構審查：vendor/model-x 結論：通過（head 1234567）` | true | 資料結構審查 | vendor/model-x | — | pass | 1234567 | false | false | false | false |
| `non-arch-substring-role-no-model-unparsed` | `資料結構審查：結論：通過（head 1234567）` | false | — | — | — | — | — | false | true | false | false |
| `verdict-extra-paren-no-head-unparsed` | `審查：vendor/model-x 結論：要修（輕）` | false | — | — | — | — | — | false | true | false | false |
| `head-fullwidth-comma-note` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d，待 CI）` | true | 審查 | vendor/model-x | — | pass | 4cac21d | true | false | true | false |
| `head-halfwidth-comma-note` | `審查：vendor/model-x 結論：通過（head 1234567, pending）` | true | 審查 | vendor/model-x | — | pass | 1234567 | true | false | true | false |
| `head-direct-text-no-separator-unparsed` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d說明）` | false | — | — | — | — | — | false | true | false | false |
| `countable-role-pattern-fail-head-trailing-text` | `審查：vendor/model-x 結論：要修（head abc1234說明）` | false | — | — | — | — | — | false | true | false | false |
| `countable-role-pattern-fail-no-head` | `審查：vendor/model-x 結論：要修` | false | — | — | — | — | — | false | true | false | false |
| `verdict-free-narrative-semicolon-unparsed` | `審查：vendor/model-x 結論：可以 merge；待 CI（head 4cac21d）` | false | — | — | — | — | — | false | true | false | false |
| `verdict-free-narrative-comma-unparsed` | `審查：vendor/model-x 結論：通過，但有小問題（head 4cac21d）` | false | — | — | — | — | — | false | true | false | false |
| `verdict-free-narrative-non-review-role` | `安全審查：vendor/model-s 結論：LGTM（head 1234567）` | true | 安全審查 | vendor/model-s | — | other | 1234567 | false | false | false | false |
| `structure-note-free-narrative-parsed` | `審查：vendor/model-x（架構師） 結論：核准（head 1234567）` | true | 審查 | vendor/model-x | 架構師 | other | 1234567 | false | false | false | true |
| `arch-role-no-model-approved` | `架構審查：結論：核准（head 7c3e45b）` | true | 架構審查 | `""` | — | other | 7c3e45b | false | false | false | false |
| `arch-role-no-model-pass` | `架構師結構審查：結論：通過（head 7c3e45b）` | true | 架構師結構審查 | `""` | — | pass | 7c3e45b | false | false | false | false |
| `arch-role-with-model-approved` | `架構審查：vendor/model-z 結論：核准（head 7c3e45b）` | true | 架構審查 | vendor/model-z | — | other | 7c3e45b | false | false | false | false |
| `arch-role-no-head-unparsed` | `架構審查：結論：核准` | false | — | — | — | — | — | false | true | false | false |
| `general-role-no-model-unparsed` | `審查：結論：通過（head 1234567）` | false | — | — | — | — | — | false | true | false | false |
| `blind-supplement-result` | `補審結果（vendor/model-x） 結論：可以 merge（head 4cac21d）` | false | — | — | — | — | — | false | false | false | false |
| `blind-supplement` | `補審（vendor/model-x） 結論：通過（head 4cac21d）` | false | — | — | — | — | — | false | false | false | false |
| `blind-review-round-paren` | `審查（r4）：vendor/model-x 結論：要修（head 30b3c96）` | false | — | — | — | — | — | false | false | false | false |
| `blind-review-round-paren-no-colon` | `審查（r4） 結論：可以 merge（head 1234567）` | false | — | — | — | — | — | false | false | false | false |
| `plain-comment-conclusion` | `一般留言：結論：可以 merge（head 4cac21d）` | false | — | — | — | — | — | false | false | false | false |
| `two-conclusions-one-line-first-wins` | `審查：vendor/model-x 結論：可以 merge（head 1234567）結論：要修（head 7654321）` | true | 審查 | vendor/model-x | — | pass | 1234567 | true | false | false | false |

分組（L-2）：審查者原本數到 28 筆（`arch-*` 4 筆＋`general-role-no-model-unparsed` 1 筆＋其餘 23 筆）；加上 M-1 的 `two-conclusions-one-line-first-wins`、L-3 的 `blind-review-round-paren-no-colon` 與 H2-2 的兩筆後，r3 的 6.3 是 32 筆；第四版再加 L3-2 的 `non-arch-substring-role-general`、`non-arch-substring-role-no-model-unparsed` 兩筆，共 34 筆＝`arch-*` 4 筆＋`non-arch-substring-role-*` 2 筆＋`general-role-no-model-unparsed` 1 筆＋其餘 27 筆。單一 PR 內：commit 2（架構角色）取 `arch-*` 4 筆＋`non-arch-substring-role-*` 2 筆；commit 1a／1b 取其餘 28 筆（含 `general-role-no-model-unparsed`、M-1、L-3、H2-2 兩筆；L-b）。

`verdict-extra-halfwidth-paren-unparsed` 是 pattern 匹配後白名單失敗（matched verdict 是 `要修 (輕)`；回傳仍是 `parsed=false`、欄位 null），在 `pass@A` 之後會觸發守衛：`first_review_pass`／`fix_rounds`／`clean` null、`unparsed=1`（`out-extra3-r3.txt`；C-25）。`verdict-extra-paren-two-groups-unparsed`（全形兩組）與 `countable-role-pattern-fail-*` 是 pattern 失敗，不觸發守衛（H2-2 殘留）。

### 6.4 文件表格與 C-P1 的 `recognized`（M-2）

- **C-P1 的 `recognized` 以 `parsed` 為準，不是 regex 匹配**。`tests/test_conventions_lock.py` 的 `test_C_P1_review_line_table` 改為呼叫 `evaluate_review_line(line, DEFAULT_CONFIG)`：`assert r["parsed"] is recognized`；`recognized` 為真時再 assert role；V 的斷言照舊。**移除**目前用 `re.compile(DEFAULT_CONFIG["verdict_pattern"]).match(line)` 當 `recognized` 的斷言；若仍要測「pattern 形狀匹配」，另立測試或靠向量，不要放進 C-P1 的 `recognized` 欄。`test_C_P1_rows_agree_with_vectors` 已經用 `v["parsed"]`，與新定義一致。
- C_P1 列的變動：row-17（`無阻擋項`）→ `(True, "審查", "pass")`；row-18（`輕`）→ `(True, "審查", "fail")`；row-19（`vendor/Model X (Medium)`）→ `(True, "審查", "pass")`；row-24（`可以merge`）→ `(False, None, None)`；row-25（`可以`）→ `(False, None, None)`。其餘列不變。
- `docs/periodic.md` §1 的列與 marker：row-17／18／19 由 ❌ 改 ✅；row-24／25 由 ⚠️ 改 ❌（`_c_p1_expected_marker(False, None)` 就是 ❌）。row-24／25 的說明改成：「結論不在白名單（`可以merge`／`可以`）；pattern 形狀匹配，但 `parsed=false`、`unparsed=true`、不進 V。若這是 PR 唯一一行，`unreviewed_merged_prs` 加一、四項審查指標與 `clean` 回 `null`（`unrecognized_verdict`）。」要讓它計入，把字加進自己的 `pass_verdicts`／`fail_verdicts`。
- `docs/review-lines.md` §1 的 `parsed` 定義改成「是否產生可用結論：pattern 匹配、role／verdict／head 有值（架構角色 model 可省略）、且可計入角色的結論在白名單」；`verdict_class` 的 `other` 只出現在非可計入角色／結構註記／input；`counts_as_review` 加上「白名單通過」；`unparsed` 加上「白名單失敗」。文件要有一句「pattern 匹配 ≠ 可計入」。
- `test_vectors_file_metadata_and_structure` 的 `len(vectors) >= 40` 不用改；實際會增加到 88 筆，仍成立。
- 每一列 `docs/periodic.md` §1 都必須在向量檔有同一個 `line`；`docs/review-lines.md` §7 的表格加入新 id；`test_docs_review_lines_referenced_vector_ids_exist` 只檢查「文件引用的 id 存在」，不要求所有向量都被引用。
- C-P7 的 `BUILTIN_DIGEST`、`DEFAULTS_STDOUT_SHA256` 要更新為新值（實作報告附新字面值與算法）；`V1_CI_WORKFLOWS_DIGEST` 也會因 pattern 字串變而變，實作要一起更新。

## 7. 影響面

### 7.1 程式

| 檔案 | 改動 | 不改 |
|---|---|---|
| `src/taskquality/conventions.py` | 內建 pattern 沿用 `DEFAULT_CONFIG["verdict_pattern"]`（不另設常數，見「實作後修訂」6）、`ARCH_VERDICT_PATTERN`、`evaluate_review_line`（含內部 `unrecognized_verdict`）、`extract_verdicts_detailed` 改用它並回傳內部 `unrecognized_verdict_lines`；`nonstandard` 判斷加逗號 | 不新增 config 鍵；不改 `match_ticket_ref`／`detect_rework`／`heads_match` |
| `src/taskquality/score.py` | 讀 `unrecognized_verdict_lines`；per-PR 四項＋`first_review_head_stale` 守衛；ticket 層四項 metrics＋`clean` 的守衛；per-PR `missing` 加 `first_review_head_stale` 的 reason；`score_warnings` 的 `unparsed_verdict_lines` 訊息改成確切字串 `unparsed_verdict_lines: {n} verdict-like line(s) did not produce a usable verdict (pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)`（代碼前綴不變） | 不新增 metrics 鍵、不新增報告頂層鍵；`unreviewed_merged_prs` 的公式不變；V 的使用不變；其餘指標公式不變；不另發 `unrecognized_verdict_lines` warning |
| `src/taskquality/formats.py` | 不改 | 仍要求 role／model／verdict／head 四個具名群組；沒有新 config 鍵；snapshot／input 仍只收 1，config 仍收 1／2 |
| `src/taskquality/__init__.py` | `SCHEMA_VERSION` 由 1 改 2（`score` 的報告）；`tool_version` 本 PR 不改（D-16；由 release PR 升 0.8.0，見「實作後修訂」5） | 不改 `ToolError`／`__all__`；config 的 `schema_version` 不是這裡的常數（見 `conventions.DEFAULT_CONFIG`） |
| `src/mcqreport/table.py` | 週表輸出 `SCHEMA_VERSION` 由 1 改 2；新增 `REPORT_SCHEMA_VERSION = 2`（**預期輸入報告版號**；與 `taskquality.SCHEMA_VERSION` 相等，由測試釘住。`mcqreport` 不 import `taskquality`，所以是契約常數，不是引用） | summary／flags 公式與其他列欄位不變；不新增列鍵；不新增頂層鍵 |
| `src/mcqreport/cli.py` | `_load_reports` 加版本閘門：每個 report 的 `schema_version` 必須是整數且等於 `REPORT_SCHEMA_VERSION`（2）；否則 `ToolError("bad_schema_version", "<檔名> schema_version <實際值> must be 2")`，整批 exit 2，不產生 table 檔 | 其他命令（index／name／select）的版本規則不變；不改 compare 的錯誤處理 |
| `src/mcqreport/compare.py` | 把「可讀輸入版號」與「輸出格式版號」分開：`TABLE_SCHEMA_VERSIONS = (1, 2)`、輸出 `SCHEMA_VERSION = 1`；前後輸入必須同版（混版 → exit 2 `bad_schema_version`）；`before`／`after` 各加 `schema_version` | metrics 公式、樣本門檻、delta 規則、輸出頂層鍵集合不變；**不新增 `report_schema_version_differs` warning**（每列不再有版號）；不把混版輸出成 `not_comparable` |
| `src/mcqreport/index.py` | 不改；`files[].schema_version` 原樣記錄（新報告會是 2，舊報告仍是 1） | index 自己的 `schema_version` 維持 1；不驗證 report 的語義 |
| `src/mcqweekly/collect.py` | `kind_accepts` 對 `taskquality-report` 接受 1／2（常數 `REPORT_SCHEMA_VERSIONS = (1, 2)`，只此一處）；snapshot 仍只 1、config 1／2、index 1 | 不改 verify 的檔案檢查、manifest、run 記錄；不從 `taskquality.SCHEMA_VERSION` 推導可讀版本（否則舊 artifact 會被拒）；collect 以 `score_ticket` 現算，故表仍是 2、不受 table 的閘門影響 |

### 7.2 測試

| 測試 | 影響 |
|---|---|
| `tests/vectors/review_lines.json` | 6.2 翻 6 筆、6.3 新增 34 筆；總數 88；12 鍵與順序不變；檔頭 `schema_version` 仍為 1 |
| `tests/test_review_line_vectors.py` | 改用 `evaluate_review_line`，只比 12 個向量欄位；文件 pattern 區塊比對仍要求與 `DEFAULT_CONFIG` 逐字相同（若文件放兩個 block，測試只讀第一個，實作要確認） |
| `tests/test_conventions_lock.py` | C-P1 的 `recognized` 改以 `parsed` 為準（移除 regex 當 recognized 的斷言）；C-P1 列同步 6.2／6.3；C-P7 的 `BUILTIN_DIGEST`、`DEFAULTS_STDOUT_SHA256`、`V1_CI_WORKFLOWS_DIGEST` 依新值更新（實作報告要附新字面值與算法） |
| `tests/test_taskquality.py` | 報告斷言改 `schema_version == 2`（`EXPECTED_GOLDEN_REPORT` 同步）。以留言測 `other` 的案例（C-B3 的 `未知狀態`、C-B5 的 `snap_other`、`clean` 的 `other` 案例、C-B6 的 `approved_head_stale_other`）在內建文法下會變成 `unparsed`／`unrecognized_verdict`。**不要刪掉 `other` 的覆蓋**：把這些案例改成 `--input` 覆寫 `verdict: "other"`（input 路徑不變），另加「留言自由敘述 → unparsed／四項 null／clean null／unreviewed 加一」「混合序列 → 四項 null、re_reviews 由剩下 V 計算」「R1–R3 放寬效果：clean false→true、unreviewed 1→0、first_review_pass null→true、fix_rounds null→0、candidate_merged 0→1」「clean 非單調：無留言 false、加無法辨識行變 null」「**C-25**：`pass@A` 後接半形括號 `要修 (輕)（head abc1234）` → 觸發守衛，`first_review_pass`／`fix_rounds`／`clean` null、`unparsed_verdict_lines=1`；接全形兩組 `（輕）（補充）` 或無 head → 不觸發」的新案例 |
| `tests/test_n10b_weekly_table.py` | H2-3：有 pre-merge `unrecognized_verdict` 行的 merged PR → per-PR `first_review_head_stale=null`、`missing` reason；ticket `first_review_head_stale_prs=null`、`metric_missing` reason；沒有這種行時照舊計數；`first_review_head_stale_prs` 不影響 `clean`。**另加升版**：週表 `schema_version == 2`；**不再有** `report_schema_version` 列鍵；`_report` fixture 的 `schema_version` 由 1 改 2（含 `old=True` 的「沒有 Q-8 鍵」fixture，它仍是 schema 2，只是缺欄位）；`tests/data/n10b_weekly_table.json` 重生成（top-level 2、列不變；`.md` 預期位元組不變）；加一支 `mcq-report table` 的 CLI 測試：目錄裡放一份 v1 report → exit 2 `bad_schema_version`，訊息含檔名與兩邊版號，沒有輸出檔；再加一支 `REPORT_SCHEMA_VERSION == taskquality.SCHEMA_VERSION` 的契約測試 |
| `tests/test_warnings.py` | 白名單失敗的 `unparsed_verdict_lines` warning 用確切字串；`unrecognized_verdict` 在 comments 內建文法下不再出現（只剩 input 覆寫／自訂 pattern）；不另發 `unrecognized_verdict_lines` warning |
| `tests/test_n37_review_line_parsing.py` | warning 字串改成新確切字串，斷言要同步；`test_decision4` 的半形註記案例仍是 unparsed；`test_decision2` 的結構註記語義不變；H2-2 兩筆 pattern 失敗向量 → parsed=false/unparsed=true、不觸發守衛 |
| `tests/test_n10d_compare.py` | 原本 `schema_version=2 → bad_schema_version` 的負向案例改成 `3`；新增「v2 對 v2 可比」「v1 對 v2 → exit 2 `bad_schema_version`（不輸出 compare 檔）」「`before`／`after` 帶輸入 `schema_version`」；**移除** `report_schema_version_differs` 的測試（欄位已不存在）；既有 `out["before"] == {"window", "tickets"}` 的斷言要加 `schema_version`；兩份 v1 週表仍可比（舊表回歸） |
| `tests/test_weekly_collect.py` | 週表 `schema_version` 斷言改 2；M1 段註解改成「config 收 1／2、report 收 1／2、snapshot 只收 1」；新增 index `taskquality-report` 條目版本 2（檔案也是 v2）可完成 verify 並產生一列；**明確測** index report 1 仍可收、collect 以 snapshot/config 重算、產出的表是 2（列沒有版號）；保留 snapshot 2 → `files_bad_shape`／`snapshot_kind` 的負向案例；確認表沒有 `report_schema_version` 列鍵 |
| `tests/test_report_cli.py` | index 自己的 `schema_version` 仍 1；新增/調整一支：index 的 `files[]` 原樣記錄 report 的 `schema_version`（1 與 2 各一） |
| `tests/test_compare_examples.py` | 邏輯不變；`compare.json` 與 `compare-small.json` 需重生成（`before`／`after` 多 `schema_version: 1`）；`compare*.md` 不變（Markdown 不印輸入版號）；輸入的 before／after 週表維持 v1，作為舊表回歸 |
| `tests/test_gate.py`、`test_cases.py`、`tests/test_weekly_run.py` | 預期不受影響（沒有報告／週表版號案例；`test_weekly_run` 只斷言 kind）；實作報告要列「沒改、全綠」 |

### 7.3 文件與範例

| 位置 | 改動 |
|---|---|
| `docs/review-lines.md` §1 | 換新 pattern（一般）與架構 pattern；新增 §2.2 的逐段表；補「前綴不得含 `；`／小寫第二個 SHA／`head `」「結論後最多一組括號」「同一行第二個結論由第一個勝出」「大寫第二個 SHA 不擋」「尾段可再出現 `head `」；新增「已知盲區（本版不收）」；寫「pattern 匹配 ≠ 可計入」 |
| `docs/review-lines.md` §2 | `parsed` 改為「產生可用結論（含白名單）」；`model` 補「架構行可為空字串」「model 是自由字串」；`verdict_class` 的 `other` 只出現在非可計入角色／結構註記／input；`unparsed` 補白名單失敗；`counts_as_review` 加白名單；`nonstandard` 加逗號 |
| `docs/review-lines.md` §3 | 新增架構／結構角色小節：role 以「架構」「結構」「架構師」開頭且以「審查」結尾才走 arch pattern（不是含字樣）、模型可省略、`核准`→`other` 但不計入、沒有新計數；`資料結構審查` 走一般 pattern；舊式註記規則不變 |
| `docs/review-lines.md` §4／§5 | 補守衛：PR 在 `merged_at` 前有白名單失敗行 → 四項指標、`first_review_head_stale` 與 `clean` 回 `null`（`unrecognized_verdict`）；ticket 的 `first_review_head_stale_prs` 也 null；合併後的行不觸發守衛但計入 `unparsed`；`unreviewed_merged_prs` 照 V 空；pattern 失敗的可計入行**不**擴大守衛（H2-2）；寫明「觸發＝pattern 匹配後白名單失敗」，半形括號會觸發、全形兩組不會（C-25）；若文件提到報告版號，寫 `schema_version` 2 |
| `docs/review-lines.md` §7 | 6.2／6.3 的表格列與 id（含 `two-conclusions-one-line-first-wins`、`blind-review-round-paren-no-colon`） |
| `docs/periodic.md` §1 | 表格與說明同步；row-17／18／19 改 ✅、row-24／25 改 ❌；補「模型可含單一半形空白與半形括號」「註記後可省略空白」「head 前綴」「結論後一組括號」「head 後逗號」「自由敘述＝unparsed＋守衛（四項＋first_review_head_stale_prs＋clean）」「架構行可省略模型（只限開頭／結尾規則）」「同一行兩個結論第一個勝出」「pattern 失敗的可計入行不擴大守衛」「半形括號會觸發守衛、全形兩組不會」「clean 非單調」 |
| `docs/periodic.md` §3 | 提醒：內建 `config_digest` 這次會變，前後數字不可直接比；自訂 config 的 pattern 不會自動更新；報告與週表的 `schema_version` 由 1 升 2，v1／v2 不可直接比；`mcq-report table` 只收 schema 2 報告 |
| `docs/periodic.md` §4／§8 | §4 的 `index.json` 範例：`taskquality-report` 的 `files[].schema_version` 改 2（snapshot／config 仍 1）；寫明 index 自己的 `schema_version` 仍是 1、`files[]` 版本是原樣記錄（舊 artifact 可能 1、新 artifact 2）；`mcqweekly collect` 對 report 1／2 都接受（現算），standalone `mcq-report table` 只收 2。§8 升版流程第 4 步加「報告／週表 schema 版號」與「混版 compare 會被拒絕」；release note 要有「第一次 v1／v2 比較會 exit 2」 |
| `docs/taskquality.md` §3／§4／§5 | config 範例 pattern；warning 確切字串；`unrecognized_verdict` 的適用範圍（內建文法下 comments 只剩 input／custom）；新增白名單與架構角色的說明；`no_verdict` 與 `unparsed` 的關係；守衛的 `missing` reason（含 `first_review_head_stale`）；不另發 `unrecognized_verdict_lines` warning。§4 報告範例的 `schema_version` 改 2，加一句「目前為 2；0.7.1 以前為 1，鍵集合不變但指標值語義變了」 |
| `docs/weekly-table.md` §1 | 範例 `schema_version` 改 2；`--reports` 改成「每個 report 必須 `kind: taskquality-report` 且 `schema_version: 2`；否則 exit 2 `bad_schema_version`（訊息含檔名與兩邊版號）」；**移除** `report_schema_version` 列鍵；寫明 `mcq-report table` 不讀舊報告（要重建舊週表請用當時的工具／已存的 v1 表）；`mcqweekly collect` 是例外（用 snapshot/config 重算，見 weekly-driver）；`summary` 不新增鍵 |
| `docs/weekly-compare.md` | 輸入接受 `mcq-weekly-table` 1／2，但前後必須同版（混版 exit 2 `bad_schema_version`，不輸出）；輸出 `before`／`after` 各加 `schema_version`；**不新增** `report_schema_version_differs` warning；輸出範例與「新舊不可直接比」段落同步；範例輸入維持 v1，作為舊表回歸 |
| `docs/weekly-driver.md` | collect 段補一句：index `files[]` 的 `taskquality-report` 接受 1／2（舊 artifact 1、新 artifact 2）；snapshot 仍只 1、config 1／2、index 1；collect 以 snapshot/config 重算、不讀 report 的數字；`mcq-report table`（standalone）只收 2，兩者不同 |
| `README.md` | 下次 release 的 release note 照 §7.5 的草稿：**0.8.0、報告 `schema_version` 1→2、每週表 1→2、`mcq-report table` 只收 schema 2 報告、compare 混版拒絕、第一次 v1／v2 比較會 exit 2（PMO 通知 下游成本系統）**；其餘文法／守衛／放寬／`config_digest`／pin tag 的要點照舊。不在本 PR 內假裝已發版 |
| `docs/examples/weekly-compare/*` | 輸入 `before*.json`／`after*.json` **維持 v1**（舊表回歸；不含審查行，已 grep 確認沒有 `審查：`）；`compare.json` 與 `compare-small.json` 重生成（`before`／`after` 多 `schema_version: 1`），`compare*.md` 不變；不新增 v2 範例，v2 與混版由 `test_n10d_compare` 覆蓋 |
| `tests/data/n10b_weekly_table.json` | 重生成：top-level `schema_version` 2、**沒有** `report_schema_version` 列鍵；輸入 fixtures 的 report `schema_version` 一併改 2；`.md` 預期不變 |
| `docs/design-notes/11-task-quality.md` | 歷史設計檔，不改；它的 pattern 是 0.5.0 前的快照，已有註記說明 |

### 7.4 版本與下游（D-13／D-14）

**原則（PMO 2026-11-30）**：指標語義變了（同一份資料前後會算出不同值）→ 該報告的 `schema_version` 升；形狀沒變的輸入檔不因此升。版號是每個 artifact 自己的欄位，工具不會自動改寫它。

**版本盤點**（repo 內所有叫 `schema_version` 的東西）：

| artifact／常數 | 現況 | 本單 | 理由 |
|---|---|---|---|
| `taskquality-report`（`taskquality/__init__.py` 的 `SCHEMA_VERSION`；`score.py` 的輸出） | 1 | **2** | 指標值語義變了（守衛＋放寬＋架構角色）：同一份快照／輸入／config 前後可能算出不同值。PMO 裁定。 |
| `mcq-weekly-table`（`mcqreport/table.py` 的 `SCHEMA_VERSION`） | 1 | **2** | 它把同一批指標抄進 `rows`／`summary`，是 下游成本系統 直接讀的報告；表只由**目前報告版號 2** 的報告建立（standalone CLI 有閘門；`collect` 現算），表版號才能代表資料語義。**不再有**每列 `report_schema_version`。 |
| `mcq-weekly-compare`（`mcqreport/compare.py` 的 `SCHEMA_VERSION`） | 1 | **1（輸出格式不變）** | compare 的數字不是絕對指標，是同一版輸入的差值；基準由輸入週表的版號決定，文件在 `before`／`after` 記下輸入版號，並拒絕混版。輸出鍵只增不改（additive），依 repo 慣例不升格式版號；若把 compare 也升 2，「v1 對 v1」的比較也會輸出 2，版號反而不能表示基準。**不新增** `report_schema_version_differs`（每列已無版號）。 |
| `taskquality-config`（`conventions.DEFAULT_CONFIG`；`formats.CONFIG_SCHEMA_VERSIONS`） | 1（v2 另計） | **1／2 不變** | 形狀沒變（沒有新鍵；`started_label`／`ci_required` 仍是 v2 專屬）；`validate_config` 的鍵集合與版本規則不變。內建 pattern 變了是「值」變，由 `config_digest` 表達；升 config schema 只會逼所有 config 改寫，換不到東西。 |
| `taskquality-snapshot`（`fetch.py`；`formats.validate_snapshot`） | 1 | **1** | 原始資料形狀不變；文法不在快照裡。舊快照照讀。 |
| `taskquality-input`（`formats.validate_input`） | 1 | **1** | 覆寫輸入形狀不變；`verdict: "other"` 的語義不變。 |
| 向量檔 `tests/vectors/review_lines.json` | 1 | **1** | 測試檔格式（12 鍵／順序）不變；翻的是資料值，不是格式。 |
| `mcq-report-index`（`mcqreport/index.py`） | 1 | **1** | index 不帶指標，只帶 `files[]` 的中繼資料；`files[].schema_version` 原樣記錄各檔版號（report 1／2 都會出現）。 |
| `mcq-weekly-run`（`mcqweekly/run.py`／`collect.py`） | 1 | **1** | 執行記錄（tickets、gh_calls 等），沒有審查指標。 |
| `mcq-weekly-manifest`（`collect.py`，離線快取） | 1 | **1** | 快取清單，沒有指標。 |
| `mcq-weekly-repos`（`repos.py`） | 1 | **1** | 輸入清單。 |
| `mcq-weekly-population`（`select.py`） | 1 | **1** | 輸入清單（ticket／closed_at／level）。 |
| `qmetrics-report`／`qmetrics-repo`（`qmetrics/__init__.py`） | 2／1 | **不變** | 另一個工具（程式碼品質），不消費 taskquality 的審查指標；不在本單。 |

**輸入版本規則（M3-1）**：

| 讀取方 | 輸入 | 規則 |
|---|---|---|
| `mcq-report table` | `taskquality-report` | **只接受 `schema_version == 2`**（`mcqreport.table.REPORT_SCHEMA_VERSION`，與 `taskquality.SCHEMA_VERSION` 相等，由測試釘住）。任一檔不是 2（含缺、非整數、布林）→ 整批 exit 2 `bad_schema_version`，訊息含檔名、實際值與期望值 2；不產生 table 檔。 |
| `mcqweekly collect` | index `files[]` 的 `taskquality-report` | 接受 1／2；**不讀 report 的數字**，用 snapshot／config `score_ticket` 重算；表是 2。 |
| `mcq-report compare` | `mcq-weekly-table` | 接受 1／2；前後必須相同；混版 exit 2 `bad_schema_version`（訊息含兩邊版號），不輸出 compare 檔；輸出 `before`／`after` 記輸入版號。 |

**相容規則**（舊輸入／新檔案）：

- **新工具讀舊輸入**：`score` 的 snapshot 1、input 1、config 1／2 全部照讀（`validate_*` 不變）；`mcq-report table` **不再照讀 v1 報告**——v1 整批拒絕（見上表），這是 M3-1 的修正：表的版號必須代表資料語義，不得把 v1 語義的列標成 v2；`mcqweekly collect` 的 index `files[]` 對 report 接受 1／2，snapshot 仍只 1、config 1／2、index 1；`compare` 接受 table 1／2，但前後必須同版。
- **舊工具讀新檔案**：舊 `taskquality` 讀新 snapshot／input／config 不受影響（版號沒升）；舊 `compare` 讀 table 2 → exit 2 `bad_schema_version`（fail closed）；舊 `collect` 讀 index 裡 report 2 → `files_bad_shape`（該單 failed，fail closed）；**舊 `mcq-report table` 不檢查 report 版號，會把 v2 報告讀成 table 1**——這是唯一不會 fail closed 的方向，靠「三個套件同 repo、同一次 release 整組換」與 release note 防範，列在 §8.6（T-3）。不為舊版加補丁（做不到）。
- **`compare` 混版**：現行規則是「`SCHEMA_VERSION` 同時當輸入與輸出，兩個輸入都必須等於 1，否則 exit 2 `bad_schema_version`」——跨版根本進不來。升版後改成：接受 1／2，但兩份輸入必須相同；不同版 → exit 2 `bad_schema_version`（訊息含兩邊版號），**明確拒絕**，不輸出 `not_comparable` 文件。理由：混版 delta 沒有共同基準，輸出只會被誤讀；拒絕與現行「只接受同版」的錯誤處理一致。若 下游成本系統 之後需要機器可讀的「不可比」結果，再另開決定。
- **`mcqreport` 的依賴邊界**：`src/mcqreport/cli.py` 的檔頭明寫「Does not import qmetrics or taskquality」；所以 `REPORT_SCHEMA_VERSION` 是 `mcqreport/table.py` 的在地常數，不是 import。為避免與 `taskquality.SCHEMA_VERSION` 漂移，加一支測試斷言兩者相等（測試可以 import 兩邊）；升版時一起改。
- **讀者要看的三個訊號**：`schema_version`（報告／週表格式與語義世代）、`tool_version`（實際工具版）、`config_digest`（慣例設定）。三者缺一都可能誤比；`compare` 的 `warnings` 只涵蓋後兩者（`tool_version_differs`／`config_digest_differs`），版號不同則直接拒絕（`report_schema_version_differs` 已移除）。
- **`tool_version`**：本 PR **不動 `__version__`**；由緊接著的 release PR 升 0.8.0（PM 定；`taskquality`／`mcq-report`／`mcq-weekly` 三個套件同一次 release），見「實作後修訂」5。**`config_digest`**：內建 pattern 字串變了，digest 一定變；這是預期的「慣例變了」訊號。
- **下游（pin 向量的 merge_check）**：以 release tag 的 raw URL 引用，**在它改 pin 之前行為不變**；它改 pin 後才會看到新向量與新文法。若下游用 `main` 而不是 tag，會立刻看到變更——文件要再次強調 pin tag；下游成本系統 的週表比較以 tag 為界。
- `unparsed_verdict_lines` 的 warning 文字變了（代碼前綴不變）；下游若比對整串文字會受影響，文件要註明只看代碼。
- `unrecognized_verdict_lines` 是內部計數，不是報告鍵；下游不會看到，也不應依賴。

### 7.5 release note 草稿（0.8.0；PM 定）

> **taskquality 0.8.0：報告與每週表 `schema_version` 2**
>
> - `taskquality-report` 與 `mcq-weekly-table` 的 `schema_version` 由 1 升 2。同一份資料在 0.7.1 與 0.8.0 可能算出不同指標值（預設文法放寬、白名單守衛、架構角色），**不要直接比較 v1 與 v2 的數字**；`config_digest` 也會變。
> - 預設文法新增：模型欄可含單一半形空白與半形括號、註記後可省略空白、head 前綴、結論後一組括號、head 後逗號；架構／結構角色（**角色名以「架構」「結構」「架構師」開頭且以「審查」結尾**）可省略模型。
> - 白名單失敗的行改歸 `unparsed`，並觸發守衛：有 pre-merge 這類行的 PR，`first_review_pass`／`fix_rounds`／`approved_head_stale`／`first_review_head_stale` 回 `null`；ticket 的對應 metrics、`first_review_head_stale_prs` 與 `clean` 也回 `null`。`clean` 因此非單調（沒留言是 `false`，加一行無法辨識是 `null`）。
> - **`mcq-report table` 只接受 `taskquality-report` `schema_version: 2`**；目錄裡任一報告是 v1 → 整批 exit 2 `bad_schema_version`（訊息含檔名與兩邊版號）。要重建舊週表請用存下來的 v1 週表或當時的工具。
> - **`mcq-report compare` 只比同版週表**（1／1 或 2／2）。**升版後第一次把 v1 與 v2 放在一起比較會 exit 2 `bad_schema_version`**；請以 release tag 為界，等兩邊都是 v2 再比。PMO 會通知 下游成本系統 這個切換點。
> - `mcqweekly collect` 不受 table 閘門影響：它用 artifact 裡的 snapshot 與 config **重算**（不讀舊 report 的數字），index 的 report 1／2 都接受，產出的表是 2。
> - 下游若 pin 本 repo 的向量或 workflow，請改 pin 0.8.0 的 tag；用 `main` 會立刻看到變更。

## 8. 結構審查：模組、介面、依賴、SOLID

### 8.1 模組切割

| 模組 | 職責 | 不做什麼 |
|---|---|---|
| `taskquality/conventions.py`（改） | 內建 pattern（`DEFAULT_CONFIG["verdict_pattern"]`，不另設常數）、一行審查行的分類（`evaluate_review_line`，含內部 `unrecognized_verdict`）、V 的擷取、三個既有計數與一個內部計數 | 不讀檔、不連網、不讀時鐘、不算指標、不知道 `clean` |
| `taskquality/score.py`（改） | 讀內部計數，套「四項指標與 `clean` 回 null」的政策；warning 文字；指標與 V 的用法其餘不變；輸出報告版號 2 | 不解析 regex、不知道 pattern 長什麼樣、不把內部計數寫進報告 |
| `taskquality/__init__.py`（改） | `SCHEMA_VERSION = 2`（報告版號）；`tool_version` 隨 release | 不把 config 版號搬來這裡；config 版號在 `conventions.DEFAULT_CONFIG` |
| `taskquality/formats.py`（不改） | config 驗證仍要求四個具名群組；snapshot／input 仍只收 1，config 收 1／2 | 不新增 config 鍵；不因報告升版而改輸入驗證 |
| `mcqreport/table.py`（改） | 週表版號 2；宣告 `REPORT_SCHEMA_VERSION = 2`（預期輸入報告版號；與 `taskquality.SCHEMA_VERSION` 由測試釘住）；summary／flags 公式不變 | 不重算指標、不讀 taskquality 的 regex；不新增列鍵 |
| `mcqreport/cli.py`（改） | `_load_reports` 的報告版本閘門：只收 `schema_version == 2`；否則整批 exit 2 `bad_schema_version`（檔名＋兩邊版號）；其他命令列不變 | 不解析報告內容、不重算指標；不改 index／name／select 的版本規則 |
| `mcqreport/compare.py`（改） | 可讀輸入版號（1／2）與輸出格式版號（1）分開；前後同版才比；輸出記輸入版號 | 不把混版 delta 輸出成正常結果；不改 delta 公式；**不加** `report_schema_version_differs` |
| `mcqweekly/collect.py`（改） | index `files[]` 的 report 接受 1／2（`REPORT_SCHEMA_VERSIONS`）；其餘 kind 的版本規則不變；用 `score_ticket` 現算，表是 2 | 不讀 report 檔內容（現況就是重算）；不從 taskquality 的當前版號推導可讀版本 |
| `tests/test_review_line_vectors.py`（改） | 用同一個 `evaluate_review_line` 驗向量；向量檔是字面 oracle | 不複製第二份文法 |
| `docs/*`（改） | 對外文法、範例、版本說明 | 不成為第二個實作 |

### 8.2 介面（模組內，非 CLI）

```python
evaluate_review_line(line: str, config: dict, *, compiled=None) -> dict
```

- 輸入：一行字串、完整 config（含 `verdict_pattern`、`review_roles`、`pass_verdicts`、`fail_verdicts`）。
- 輸出：§2.5 的 12 個鍵（10 個向量欄位＋`verdict_raw`／`unrecognized_verdict`）；`parsed=false` 時 `role`／`model`／`note`／`verdict_class`／`head` 全為 `None`；`parsed=true` 且架構行無模型時 `model=""`。
- 錯誤：不丟例外；格式不合就是 `parsed=false`。不讀 `line` 以外的環境。
- 相容性：`extract_verdicts_detailed` 的回傳鍵與型別**除了新增內部 `unrecognized_verdict_lines` 外**不變；這個鍵不進 `pr_results`、不進 `metrics`、不進報告。`score.py` 是唯一消費者。

### 8.3 依賴方向

```
taskquality.cli ──> taskquality.score ──> taskquality.conventions ──> taskquality.formats
mcqweekly.collect ──> taskquality.score（重算報告）／taskquality.formats（驗證 snapshot、config）
mcqreport.table ──> （只讀 report dict，不 import taskquality）
mcqreport.compare ──> （只讀 table dict，不 import taskquality）
tests/test_review_line_vectors.py ──> taskquality.conventions
```

- 沒有新依賴、沒有環；`conventions` 仍只依賴 `formats.parse_pr_id`。
- 不把 pattern 或分類搬到 `score`（那會讓「一行怎麼算」散在兩處）；不把指標政策搬到 `conventions`（那會讓純文法模組知道 `clean`）。守衛是「指標政策」，留在 `score`；`conventions` 只提供「這行是不是白名單失敗」的內部旗標。
- 版號常數留在各自的 artifact 擁有者：報告版號在 `taskquality`、週表／compare／預期輸入報告版號在 `mcqreport`、artifact 驗證規則在 `mcqweekly.collect`。不讓下游從 `taskquality.SCHEMA_VERSION` 推導「可讀的舊版」（那會在下一次升版時把舊 artifact 全部拒掉）。
- `mcqreport` 的檔頭明寫不 import `qmetrics` 或 `taskquality`；所以 `mcqreport.table.REPORT_SCHEMA_VERSION` 是**在地契約常數**，由測試斷言等於 `taskquality.SCHEMA_VERSION`，不是 import。這保住 `mcqreport` 可獨立發佈／測試的邊界；漂移由測試擋。

### 8.4 SOLID 與該層級檢查

- **S（單一職責）**：符合。`evaluate_review_line` 只回答「這一行是什麼」；`extract_verdicts_detailed` 只負責來源選擇、時間過濾、計數；`score` 只算指標與套守衛政策；`compare` 把「可讀輸入版號」與「輸出格式版號」分成兩個常數，不讓一個值同時表達兩件事；`mcq-report table` 的版本閘門在 CLI（有檔名可報），`build_table` 保持純函式。
- **O（開放封閉）**：部分符合。新放寬只改內建常數與一個函式，不動 `score` 的其餘公式；使用者仍可換 pattern／白名單。**不符合**的地方：內建文法用「pattern 字串逐字相等」判斷，這是字串比對而非型別或旗標；好處是不用新 config 鍵、不改 config schema，壞處是使用者手改一個字就會失去新規則。這是刻意的取捨，寫進文件與測試（C-12），不假裝它是漂亮的擴充點。替代方案（新 config 鍵 `grammar_version`／`builtin_rules`）會動 config schema 與 digest，本單不做。
- **L（里氏替換）**：不適用（沒有繼承）。
- **I（介面隔離）**：符合。`score` 只看 `extract_verdicts_detailed` 的回傳（含內部計數），不看 regex 群組；向量測試只看 `evaluate_review_line` 的回傳，不看內部 pattern 分支。
- **D（依賴反轉）**：不適用（沒有外部服務；pattern 與白名單由 config 注入，已經是資料驅動）。

### 8.5 被捨棄的方案

| 方案 | 為何捨棄 |
|---|---|
| 單一 mega-regex 同時容納一般與架構行 | Python 不允許重複具名群組；用 conditional／lookahead 硬拼會變成不可讀、難測的 regex，且無法表達「一般角色必須有模型」 |
| 新增 config 鍵 `arch_verdict_pattern`／`arch_roles`／`grammar_version` | 現行 config 要求所有必填鍵都要給，加鍵會讓既有 config 全部 `config_bad_shape`；要加就得升 config schema，超出本單 |
| 新增 metrics 鍵 `unrecognized_verdict_lines` | 新指標鍵會改 `metrics` 鍵集合（C-18 要求不變），是另一個決定；本單用內部計數＋既有 `unparsed_verdict_lines` 承載。升 `schema_version` 是為了語義，不是為了這個鍵 |
| 保留 `other` 進 V，只改 `unreviewed_merged_prs` 的定義 | 仍然把自由敘述當成可計入結論，違反工單的「不得被收成可計入的 other」 |
| 保留 `other` 但不進 V，也不加守衛 | 會出現「已解析、不是 pass／fail、又不計入任何計數」的黑洞；H-1 的 `clean` 變樂觀 |
| 把 `核准` 加進 `pass_verdicts` | 會讓一般 `審查：… 結論：核准` 變成 pass，改變一般審查語義 |
| 接受盲區的三種寫法 | 沒有 role 錨點、括號語義不一致、head 例證不足；誤收風險無法用合成資料證明為 0 |
| 把 head 前綴放寬成任意文字 | 會把 `（審查對象 <sha>；head <sha>）` 收進來，可能抓錯 head；本設計用「不得含 `；`／小寫 7 碼十六進位／`head `」擋掉常見寫法 |
| 把 `re_reviews` 也納入守衛 | D-1(a) 的守衛清單只列四項＋`first_review_head_stale_prs`＋`clean`；`re_reviews` 的 1→0 已寫成殘留風險（§4.3），若 PM 要再收緊是另一個決定 |
| 把守衛擴大到 pattern 失敗的可計入行（H2-2） | 會讓 baseline 中其餘 73 行不重複 unparsed 的 PR 全部變 null，範圍過大；v0.7.1 同樣忽略這類否定，不是回歸；PM 已裁定不擴大（§4.3、C-20） |
| `first_review_head_stale_prs` 不納入守衛（第二版的做法） | H2-3 已裁定納入；它與另三個 ticket 指標同一條規則，不新增鍵；per-PR 與 ticket 兩層都回 null |
| 只升 `taskquality-report`、不升 `mcq-weekly-table` | 週表是 下游成本系統 直接讀的同一批指標；不升會讓 v2 的數字掛 v1 版號，舊 `compare`（只收 1）也會照比。升週表才讓舊工具 fail closed |
| 拆成 PR-1／PR-2（或 1a／1b 兩個 PR） | M3-2：PR-2 與 1b 都會改 `unparsed_verdict_lines` 或四項指標值，若不在升版同一個 PR，main 會出現「語義已變、版號未變」的中間態；單一 PR（squash/merge）才完全避開 |
| 升版獨立成一個 PR（先升版、再改語義） | 會留下「v2 版號、舊語義」的 main，v2 在 release 前沒有穩定意義；PMO 的原則只禁止反方向，但乾淨的界線是「第一個改指標值的 PR 帶著升版」 |
| `mcq-report table` 接受舊報告、每列加 `report_schema_version`，compare 只警告 | M3-1：表的版號會與列的資料語義脫鉤（v1 報告 → table 2）；compare 對兩張 v2 表只警告，混版 delta 仍被當成正常結果。PM 選 (b)：table 只收 2 的報告，整批拒絕；列鍵與 warning 一併移除 |
| table 版號取所有列的最小值 | 混合列的 `summary` 仍是混合語義，表版號取最小值只是把問題藏起來；直接拒絕 v1 報告更簡單，也讓「表的版號代表資料」成立 |
| 架構角色用「含字樣」判斷 | L3-2：`資料結構審查` 會被誤收進 arch pattern；模型可省略的放寬只該給真正的架構／結構角色。改成「開頭＋結尾」規則 |
| `compare` 混版輸出 `not_comparable` 而非拒絕 | 混版 delta 沒有共同基準；輸出一個看似正常的文件容易被人只挑數字看。exit 2 `bad_schema_version` 與現行錯誤處理一致 |
| config `schema_version` 升 3 | config 形狀沒變（沒有新鍵）；`validate_config` 的鍵集合與 v1／v2 規則不變。升版只會逼所有 config 改寫；內建 pattern 的變更是「值」，由 `config_digest` 表達 |

### 8.6 風險與未決

| 風險 | 影響 | 對策／由誰決定 |
|---|---|---|
| 混合序列（pass 後接自由敘述否定）被忽略 | H-1 原本會讓 `clean` 變 true | 已加守衛：四項指標、`first_review_head_stale_prs` 與 `clean` 回 null；`unparsed` 警告；D-1(a)／H2-3 已決定 |
| 只有自由敘述的合併 PR 變成 `unreviewed_merged_prs` | 未審先合數字上升 | 這是「不可讀＝沒審」的方向；`clean` 強制 null（不是 false）；`first_review_head_stale_prs` 也 null；D-1(a)／H2-3 已決定 |
| 放寬 1–5 讓原本讀不到的真審查被計入 | `clean` false→true、`unreviewed` 1→0、`first_review_pass` null→true、`fix_rounds` null→0、`candidate_merged` 分母變 | 這是本單目的，不是回歸；R1–R3 表；release note 寫「同一輸入前後不可直接比」（H2-1） |
| `clean` 非單調 | 無留言 false；加無法辨識行變 null | 維持 null；理由：有審查、結論不明不應寫成未審；文件與 release note 寫明（D-12） |
| `re_reviews` 可能減少（S5 1→0） | 看起來變好，但同一 PR 的 `clean` 是 null；放寬也可能讓 null→0（R1–R3） | 已接受；不守衛；release note 寫明（§4.3） |
| pattern 失敗的可計入行不觸發守衛（H2-2） | `pass@A` 後的 `要修（head abc1234說明）` 被忽略，`clean` 仍是 true | v0.7.1 相同，不是回歸；PM 裁定不擴大；兩筆向量（C-20）與 §4.3 殘留寫明 |
| 模型欄是自由字串，一般留言只要 `審查：`＋`結論：`＋head 就可能被收 | model 可能是整句（`整體看起來不錯`） | 這本來就是審查行的定義；model 不進報告輸出；負向量釘住（L-6） |
| 前綴只擋小寫第二個 SHA | 大寫第二個 SHA 不被擋，但 head 仍由 `head ` 引導 | 文件寫明限制（L-4）；不是誤收 |
| 尾段可再出現 `head ` | 第二個 head 字樣合法，但 head 取第一個 | 文件寫明；`nonstandard=true`（L-5） |
| head 前綴 regex 複雜、可能回溯 | 單行長度有限；審查報告 redos 最慢 2.42 ms | M-1 只加一個 lookahead；實作報告要重跑 redos |
| C-P1／docs §1／C-P7 三個鎖一起動 | 少改一個就紅 | 單一 PR 的完成判準列入 C-17；實作報告逐項列出 |
| 自訂 pattern 與內建逐字相等才套新規則 | 使用者手改 pattern 會失去新規則 | 文件寫清楚；C-12 測試「舊 pattern 仍產生 other」 |
| 舊版 `mcq-report table` 不檢查 report 版號 | 會把 v2 報告讀成 v1 週表（唯一不 fail closed 的方向） | 三個套件同 repo、同一次 release 整組換；release note 寫明；列上的 `tool_version` 會不同，`compare` 會警告（`tool_version_differs`）。不為舊版加補丁（做不到；T-3） |
| `compare` 拒絕跨版比較 | 升版後第一次「上週 v1／這週 v2」的比較會 exit 2 | 這是刻意的：混版 delta 沒有共同基準；release note 與 docs 寫明，下游成本系統 以 tag 為界（D-16） |
| `mcq-report table` 拒絕 v1 報告 | 不能用新工具重建舊週表；舊週表只能用存下來的 v1 表 | 這是 M3-1 (b) 的目的：表的版號要代表資料。docs 與 release note 寫明「重建舊週表請用當時的工具／已存的表」 |
| `REPORT_SCHEMA_VERSION` 與 `taskquality.SCHEMA_VERSION` 漂移 | gate 用錯版號（太鬆或太嚴） | 兩者由測試斷言相等；升版時一起改；`mcqreport` 不快取 `taskquality` 的值 |
| `collect` 接受 report 1／2、standalone `table` 只收 2 | 使用者混淆兩條路徑 | docs 明確區分：collect 用 snapshot/config 重算（不讀 report 數字），table 直接讀報告所以只收當前版 |
| 報告版號升了但鍵集合沒變 | 只看鍵的讀者不會發現語義變了 | release note 點名；`compare` 拒絕混版；`docs/taskquality.md` 與 `docs/periodic.md` 寫明版號與不可直接比 |
| config 版號不升，使用者以為行為不變 | 沒覆寫 pattern 的 config 會套新預設文法 | 這是本單目的；`config_digest` 一定會變（慣例訊號）；release note 寫明；自訂 pattern 者維持 D-7 的舊行為 |
| 下游用 `main` 而非 tag | 立刻看到行為變更 | 文件再次強調 pin tag；release note 寫明；週表比較以 tag 為界 |

## 9. PR 切分、排序與契約

### 9.1 切分與排序

**1 個 PR**（M3-2 (a)；不再有 PR-2，也不把 1a／1b 拆成兩個 PR）。PR 內部分成依序的 commits；**以 squash merge 或 merge commit 合併，不要 rebase 成逐 commit 進 main**——否則 main 會經過「語義已變、版號未變」的 commit 序列。合併後 main 只看到最終狀態。

**PR「預設文法放寬＋verdict 白名單＋守衛＋架構角色＋升版」**

檔案清單（逐檔；以審查者第六節為基礎，對 repo 核對後補上 `src/mcqreport/cli.py`）：

- `src/`（7）：`src/taskquality/conventions.py`、`src/taskquality/score.py`、`src/taskquality/__init__.py`、`src/mcqreport/table.py`、`src/mcqreport/cli.py`、`src/mcqreport/compare.py`、`src/mcqweekly/collect.py`。
- `tests/`（12）：`tests/vectors/review_lines.json`、`tests/test_review_line_vectors.py`、`tests/test_conventions_lock.py`、`tests/test_taskquality.py`、`tests/test_n10b_weekly_table.py`、`tests/test_warnings.py`、`tests/test_n37_review_line_parsing.py`、`tests/test_n10d_compare.py`、`tests/test_weekly_collect.py`、`tests/test_report_cli.py`、`tests/test_compare_examples.py`、`tests/data/n10b_weekly_table.json`。（`tests/data/n10b_weekly_table.md` 預期不變，實作報告要確認。）
- `docs/` 與範例（8）：`docs/review-lines.md`、`docs/periodic.md`、`docs/taskquality.md`、`docs/weekly-table.md`、`docs/weekly-compare.md`、`docs/weekly-driver.md`、`docs/examples/weekly-compare/compare.json`、`docs/examples/weekly-compare/compare-small.json`。
- **不在本 PR**：`README.md` 的 release note（§7.5 草稿；由發版流程貼）、本設計文件（PM 決定是否同 PR）。合計實作檔 27 個；diff 大部分是向量與文件，審查建議分兩輪看（文法與守衛／版號與 compare）。

**內部 commits（依序；每個 commit 自己跑 `pytest` 綠）**：

**commit 1a：白名單＋守衛**：§2.2 一般 pattern、§2.5 共用函式（含內部 `unrecognized_verdict`）、§4 白名單與守衛、C-10～C-12、C-15～C-20、C-25；6.2 的 row-24／25 翻轉、6.3 的守衛相關向量；`score.py` 的守衛與 warning 文字；`test_taskquality`／`test_warnings`／`test_n37` 對應案例。此 commit 仍維持版號 1（PR 內，不是 main）。

**commit 1b：放寬 1–5**：§2.2 的模型／註記／head 前綴／結論後括號／逗號放寬；C-1～C-5、C-9、C-13、C-14；6.2 的 row-17／18／19／`model-display-name-spaces` 翻轉、6.3 的放寬向量；`test_review_line_vectors`／`test_conventions_lock` 的 C-P1／C-P7 字面值同步。仍維持版號 1。

**commit 2：架構角色**：§2.1／§2.3／§3 的角色規則（開頭＋結尾，不是含字樣）、C-6～C-8；6.3 的 `arch-*` 4 筆＋`non-arch-substring-role-*` 2 筆；`docs/review-lines.md` §3、`docs/periodic.md` §1 的架構列。仍維持版號 1。

**commit 3：升版與下游**：C-18、C-21～C-24；`taskquality.SCHEMA_VERSION` 1→2；`mcqreport/table.py` 週表 1→2＋`REPORT_SCHEMA_VERSION=2`；`mcqreport/cli.py` 的 table 版本閘門；`mcqreport/compare.py` 同版規則與 `before`／`after` 版號；`mcqweekly/collect.py` 的 report 1／2；所有版本相關測試、goldens、`docs/examples/weekly-compare/compare.json`／`compare-small.json`、`docs/*` 的版號段落；`tool_version` 本 PR 不動（由 release PR 升 0.8.0，見「實作後修訂」5）。這個 commit 讓最終狀態自洽。

**完成判準**：

- C-1～C-25 全過：C-18 的指標值來源分別在 commit 1a（守衛）／1b（放寬）／2（架構角色），C-18 的版號與 C-21～C-24 在 commit 3（升版）；其餘在 1a／1b／2。`pytest` 全綠；**每個 commit 單獨綠**（不允許把測試留到最後一個 commit 才修）。
- `docs/periodic.md` §1 與 C-P1、向量三者一致；C-P7 的 `BUILTIN_DIGEST`、`DEFAULTS_STDOUT_SHA256`、`V1_CI_WORKFLOWS_DIGEST` 新字面值由實作報告附上。
- `mcq-report table` 的 v1 拒絕、`compare` 的 1／1、2／2 與混版拒絕、`collect` 的 report 1／2 重算，都有測試；表沒有 `report_schema_version` 列鍵；`REPORT_SCHEMA_VERSION == taskquality.SCHEMA_VERSION` 有測試。
- 指標變化只限 §4.2 的來源 A／B（commit 1a／1b）與來源 C（commit 2，只影響 `unparsed_verdict_lines`）；不要用單一方向的概括句描述。
- 0.8.0 的 release note 草稿（§7.5）已寫；README 不在本 PR 假裝發版。

### 9.2 契約（實作報告逐條對到測試名）

- **C-1**：`審查：Vendor Model X (Medium) 結論：可以 merge（head 8521f31）` → `parsed=true`、`model="Vendor Model X (Medium)"`、`verdict_class="pass"`、`counts_as_review=true`、`unparsed=false`。
- **C-2**：`審查：vendor/model-x（pipe a, high）結論：可以 merge（head 1234567）` → `parsed=true`、`note="pipe a, high"`、`counts_as_review=true`；`審查：vendor/model-x（pipe a, high）  結論：…`（兩個空白）→ `parsed=false`、`unparsed=true`；`審查：vendor/model-x結論：…`（無註記無空白）→ `parsed=false`、`unparsed=true`。
- **C-3**：`審查：vendor/model-x 結論：可以 merge（原審 head 4cac21d）` 與 `…（r4 修正，head 30b3c96）` → `parsed=true`、head 分別為 `4cac21d`／`30b3c96`；`（審查對象 1111111；head 2222222）`、`（審查對象 1111111，head 2222222）`、`（原審 head 說明，head 2222222）` → `parsed=false`、`unparsed=true`。
- **C-4**：`審查：vendor/model-x 結論：要修（輕）（head e786beb）` → `parsed=true`、`verdict_class="fail"`；`（輕）（補充）（head …）`（兩組）與 `要修 (輕)（head …）`（半形）與 `要修（輕）`（缺 head）→ `parsed=false`、`unparsed=true`。**半形那筆是 pattern 匹配、白名單失敗（matched verdict 是 `要修 (輕)`；回傳仍是 `parsed=false`、欄位 null），會觸發守衛（C-25）；兩組與缺 head 是 pattern 失敗，不觸發（H2-2 殘留）。**
- **C-5**：`審查：vendor/model-x 結論：可以 merge（head 4cac21d，待 CI）` 與 `…（head 1234567, pending）` → `parsed=true`、`nonstandard=true`、`counts_as_review=true`；`（head 4cac21d說明）`（無分隔）→ `parsed=false`、`unparsed=true`、`nonstandard=false`。
- **C-6**：`架構審查：vendor/model-z 結論：核准（head 7c3e45b）` → `parsed=true`、`role="架構審查"`、`model="vendor/model-z"`、`verdict_class="other"`、`counts_as_review=false`、`unparsed=false`、`structure_note=false`。**角色收窄**：`資料結構審查：vendor/model-x 結論：通過（head 1234567）` → 走一般 pattern、`parsed=true`、`role="資料結構審查"`、`model="vendor/model-x"`、`verdict_class="pass"`、`counts_as_review=false`、`unparsed=false`（與 v0.7.1 相同）；`資料結構審查：結論：通過（head 1234567）`（無模型）→ `parsed=false`、`unparsed=true`（不會被 arch pattern 收走）。
- **C-7**：`架構審查：結論：核准（head 7c3e45b）`、`架構師結構審查：結論：通過（head 7c3e45b）` 與 `結構審查：結論：通過（head 7c3e45b）` → `parsed=true`、`model=""`、`counts_as_review=false`、`unparsed=false`；後兩者 `verdict_class="pass"`。三者都符合「開頭是架構／結構／架構師、結尾是審查」。
- **C-8**：`架構審查：結論：核准`（缺 head）→ `parsed=false`、`unparsed=true`。
- **C-9**：`審查：結論：通過（head 1234567）`（一般角色缺模型）→ `parsed=false`、`unparsed=true`；放寬只給架構／結構 role。
- **C-10**：`審查：vendor/model-x 結論：可以 merge；待 CI（head 4cac21d）` 與 `結論：通過，但有小問題（head 4cac21d）` → `parsed=false`、`verdict_class=null`、`unparsed=true`、`counts_as_review=false`、不進 V、`nonstandard=false`、內部 `unrecognized_verdict=true`。
- **C-11**：`安全審查：vendor/model-s 結論：LGTM（head 1234567）` → `parsed=true`、`verdict_class="other"`、`counts_as_review=false`、`unparsed=false`；`審查：vendor/model-x（架構師） 結論：核准（head 1234567）` → `parsed=true`、`other`、`structure_note=true`、`counts_as_review=false`；兩者都不觸發守衛。
- **C-12**：用 v0.7.1 的舊 pattern 字串當 config（與新內建不相等）→ `審查：vendor/model-x 結論：可以（head 4cac21d）` 仍是 `parsed=true`、`other`、`counts_as_review=true`（舊行為），V 有 other、`unrecognized_verdict_lines=0`；用新內建 pattern → 同一行 `parsed=false`、`unparsed=true`、內部 `unrecognized_verdict=true`、V 空。
- **C-13**：`補審結果（vendor/model-x） 結論：可以 merge（head 4cac21d）`、`補審（vendor/model-x） 結論：通過（head 4cac21d）`、`審查（r4）：vendor/model-x 結論：要修（head 30b3c96）`、`審查（r4） 結論：可以 merge（head 1234567）`（無冒號）、`一般留言：結論：可以 merge（head 4cac21d）` → 全部 `parsed=false`、`unparsed=false`（不進任何計數）。
- **C-14**：下列既有反例維持 `parsed=false`：head 必填、全形冒號、7–40 小寫十六進位、半形 head 括號、大寫、6／41 碼、行首空白、markdown、全形空白、兩個空白、半形註記、`（審查對象 …；head …）`。6.2 的 6 筆是本單刻意翻轉，不算在「維持」之內；其餘既有標準正例維持 `parsed=true` 且欄位不變。
- **C-15**：`extract_verdicts_detailed` 回傳內部 `unrecognized_verdict_lines`（int）：只數「可計入角色、非結構註記、結論不在白名單」的行；merged PR 只數 `at <= merged_at`，非 merged 全數計；這些行同時計入 `unparsed_verdict_lines`（不受 `merged_at` 影響）；`structure_note_verdicts`／`nonstandard_verdict_lines` 只對 parsed 且符合條件的行計數；`score_warnings` 的 `unparsed_verdict_lines:` 訊息是確切字串 `unparsed_verdict_lines: {n} verdict-like line(s) did not produce a usable verdict (pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)`，不含結論原文；**不另發** `unrecognized_verdict_lines` warning；`unrecognized_verdict` 在內建文法下只由 input `other` 或自訂 pattern 觸發。
- **C-16**：以留言測 `other` 的既有案例改用 `--input` 覆寫 `verdict: "other"` 後，`first_review_pass=null`、`fix_rounds=null`、`approved_head_stale=null`、`missing` 的 `unrecognized_verdict` 與舊行為相同；以留言自由敘述測時：V 空 → `unreviewed_merged_prs` 加一、四項指標與 `clean` null、`missing` reason `unrecognized_verdict`、`unparsed_verdict_lines` 加一；混合序列（pass＋自由敘述）→ 四項指標與 `clean` null，`re_reviews` 由剩下 V 計算；合併後才貼的自由敘述行 → 不觸發守衛、四項指標照舊、`unparsed_verdict_lines` 仍加一。**H2-3**：有 pre-merge `unrecognized_verdict` 行的 merged PR → per-PR `first_review_head_stale=null` 且 `missing` 有 `prs[...].first_review_head_stale: unrecognized_verdict`；ticket `first_review_head_stale_prs=null` 且 `metrics.first_review_head_stale_prs: unrecognized_verdict`；其他 merged PR 的 per-PR 值仍計算，但 ticket 值 null；`first_review_head_stale_prs` 不影響 `clean`。`re_reviews` 不由守衛改動（S5 1→0 是殘留）。**H2-2**：`pass@A` 後接 `審查：vendor/model-x 結論：要修（head abc1234說明）` 或 `審查：vendor/model-x 結論：要修` → 第二行 parsed=false/unparsed=true、不觸發守衛；`first_review_pass=true`、`fix_rounds=0`、`clean=true`（v0.7.1 相同），`unparsed_verdict_lines` 加一。**H2-1**：R1–R3 的放寬效果：`clean` false→true、`unreviewed` 1→0、`first_review_pass` null→true、`fix_rounds` null→0、`candidate_merged` 0→1。**clean 非單調**：無留言 false；加無法辨識行變 null。
- **C-17**：向量檔 12 鍵與順序不變、id 皆 kebab-case 且唯一；`docs/review-lines.md` §7 引用的 id 都存在；`docs/review-lines.md` 的 pattern 區塊與 `DEFAULT_CONFIG["verdict_pattern"]` 逐字相同；`docs/periodic.md` §1 的每一列都與 C-P1 列、向量 line 一致；C-P1 的 `recognized` 以 `parsed` 為準（不是 regex）；C-P7 的 `BUILTIN_DIGEST`、`DEFAULTS_STDOUT_SHA256`、`V1_CI_WORKFLOWS_DIGEST` 已更新為新值；向量 88 筆（6.2 6 翻轉＋6.3 34 新增）；`test_warnings` 對確切 warning 字串。
- **C-18**：`taskquality score` 的報告頂層鍵集合、`metrics` 鍵集合與 `prs` 項目鍵集合與 v0.7.1 **相同**（`schema_version` 這個鍵仍在，值由 `1` 改為 `2`）；`tool_version` 本 PR 不變（不升，由 release PR 升 0.8.0；見「實作後修訂」5）、`config_digest` 與 v0.7.1 不同；同一輸入跑兩次位元組相同；同一輸入在 v0.7.1 與新版的**指標值可能不同**（鍵與型別不變），來源有三個：守衛（值變 null）、放寬（`clean` false→true、`unreviewed` 1→0、`first_review_pass` null→true、`fix_rounds` null→0、`candidate_merged` 分母變）、架構角色（只讓 `unparsed_verdict_lines` 減少，不影響四項指標與 `clean`）；文件與 release note 已寫明，且 **`schema_version` 已由 1 升 2**，前後不可直接比。
- **C-19**：`審查：vendor/model-x 結論：可以 merge（head 1234567）結論：要修（head 7654321）` → `parsed=true`、`model="vendor/model-x"`、`verdict_class="pass"`、`head="1234567"`、`counts_as_review=true`；第二個結論與 head 被忽略（M-1）。
- **C-20**：`審查：vendor/model-x 結論：要修（head abc1234說明）` 與 `審查：vendor/model-x 結論：要修`（無 head）→ `parsed=false`、`unparsed=true`、不進 V；在 `pass@A` 之後接這兩行，`first_review_pass=true`、`fix_rounds=0`、`clean=true`（與 v0.7.1 相同），`unparsed_verdict_lines` 加一，**不觸發** `unrecognized_verdict` 守衛（H2-2 不擴大）。
- **C-21（不升版的版本盤點）**：`taskquality-snapshot` 仍為 1（`score` 讀 1；2 → `snapshot_bad_shape`）；`taskquality-input` 仍為 1（2 → `input_bad_shape`）；`taskquality-config` 仍接受 1／2（3 → `config_bad_shape`；`taskquality defaults` 印出的 config 仍是 `schema_version: 1`）；向量檔仍為 1；`mcq-report-index` 仍為 1，且 `files[].schema_version` 原樣記錄各檔版號（report 1／2 都會出現）；`mcq-weekly-run`／`mcq-weekly-manifest`／`mcq-weekly-repos`／`mcq-weekly-population` 仍為 1。沒有任何工具會改寫這些檔的版號。
- **C-22（`mcq-report table` 的版本閘門與週表升版）**：`mcq-report table` 只接受 `kind=taskquality-report` 且 `schema_version == mcqreport.table.REPORT_SCHEMA_VERSION`（=2，與 `taskquality.SCHEMA_VERSION` 相等，由測試釘住）的報告。任一檔不符（含缺、非整數、布林）→ **整批** exit 2 `bad_schema_version`，訊息含檔名、該檔版號與期望值 2；不產生 table 檔。符合時輸出 `schema_version == 2`；頂層鍵不變（含 `kind`、`tool_version`、`window`、`incomplete`、`incomplete_reasons`、`rows`、`summary`、`flags` 與 collect 追加鍵）；**每列不再有 `report_schema_version`**；`summary`／`flags` 公式與其他列欄位不變；同一輸入位元組相同。`build_table` 的輸入契約同步為「已驗 kind 與 schema_version」；`mcqweekly collect`／`run` 以 `score_ticket` 現算，永遠是 2，不受 gate 影響。`tests/data/n10b_weekly_table.json` 重生成（top-level 2、列不變；fixtures 的 report 版號改 2）。
- **C-23（compare 的同版規則，簡化）**：`mcq-report compare` 接受 `schema_version` 為 1 或 2 的 `mcq-weekly-table`（布林、3、缺 → exit 2 `bad_schema_version`）；**前後必須同版**，1 對 2 → exit 2 `bad_schema_version`（訊息含兩邊版號），不輸出 compare 檔；同版（1 或 2）→ 正常輸出，`kind=mcq-weekly-compare`、輸出 `schema_version == 1`（輸出格式不變）、`before`／`after` 各多一個 `schema_version`（= 輸入版號），其餘欄位與 v0.7.1 相同；**沒有** `report_schema_version_differs` warning（欄位已不存在）。兩份 v1 週表仍可比（舊表回歸）；v1 與 v2 不可比。
- **C-24（collect 的 artifact 版本驗證）**：`mcqweekly collect` 的 index `files[]`：`taskquality-report` 接受 1 與 2（其他 → `files_bad_shape`）；`taskquality-snapshot` 仍只接受 1（index 條目不是 1 → `files_bad_shape`；index 條目是 1 但檔案本身是 2 → `snapshot_kind`）；`taskquality-config` 仍接受 1／2；`mcq-report-index` 本身仍只接受 1；舊 artifact（report 1）與新 artifact（report 2）都能完成 verify；collect **不讀** report 檔內容，用 snapshot／config 重算，週表是 2、沒有 `report_schema_version` 列鍵。
- **C-25（半形括號觸發守衛）**：在 `pass@A` 之後接 `審查：vendor/model-x 結論：要修 (輕)（head abc1234）` → 第二行 pattern 匹配（matched verdict 是 `要修 (輕)`）、白名單失敗、`parsed=false`（欄位 null）、`unparsed=true`、內部 `unrecognized_verdict=true`；`first_review_pass=null`、`fix_rounds=null`、`clean=null`、`unparsed_verdict_lines=1`（`out-extra3-r3.txt`；其餘受守衛的指標同 §4.1）。對照：`要修（輕）（補充）（head abc1234）`（全形兩組）與 `要修`（無 head）是 pattern 失敗，不觸發守衛：`first_review_pass=true`、`fix_rounds=0`、`clean=true`（H2-2 殘留）。兩者都不是誤判；觸發的那邊方向保守。

## 10. 已決定（2026-11-30，PM；D-1 另依審查報告；D-8／D-13／D-16 依 PMO）

- **D-1（語意）已決定：採 (a)**。白名單失敗的行仍不進 V、不算 `other`；但 PR 在 `merged_at` 前（含同秒）有這種行時，`clean`、`first_review_pass`、`fix_rounds`、`approved_head_stale`、`first_review_head_stale_prs` 回 `null`（`unrecognized_verdict`）；`unreviewed_merged_prs` 照 V 空→未審。`re_reviews` 不守衛（§4.3 的殘留）。決定者：PM；依審查報告 H-1／H2-3。
- **D-2（欄位語義）已決定**：架構行沒有模型欄時，`model=""`（不是 `null`）。決定者：PM。
- **D-3（語意）已決定**：架構行的 `核准` 保持 `verdict_class="other"`；不進 V、不警告、不觸發守衛；不把 `核准` 加進 `pass_verdicts`。決定者：PM。
- **D-4（範圍）已決定**：盲區三種寫法本版不收；加無冒號向量（L-3）。決定者：PM。
- **D-5（輸出文字）已決定**：`unparsed_verdict_lines` 的 warning 文字改成涵蓋白名單失敗；代碼前綴不變。決定者：PM。
- **D-6（流程）已被 D-15 取代**：原決定是 2 個 PR；第四版依 M3-2 (a) 改成 1 個 PR（內部 commits 1a／1b／架構角色／升版）。決定者：PM；取代者：PM。
- **D-7（相容性）已決定**：自訂 `verdict_pattern` 與內建字串逐字相等才套新規則；release note 寫明手改一個字就失去新規則。決定者：PM。
- **D-8（版本，2026-11-30，PMO 裁定；原 PM 決定被取代）**：原決定是 `schema_version` 維持 1；**PMO 裁定改為升版**（理由與範圍見 D-13）——報告指標的語義變了，同一份資料前後會算出不同值，下游不能直接比。文件與 release note 要寫明前後不可直接比；C-18 同步。
- **D-9（H2-1）已決定：接受 (a)**。放寬 1–5 會讓原本讀不到的真審查被計入；`clean` 可能 false→true、`unreviewed` 1→0、`first_review_pass` null→true、`fix_rounds` null→0；`candidate_merged` 分母會變。文件把來源 A（守衛）與 B（放寬）分開寫（C 是同一 PR 的架構角色 commit），release note 寫前後不可直接比。決定者：PM。
- **D-10（H2-2）已決定：不擴大守衛**。pattern 失敗的可計入行維持 v0.7.1（unparsed、不影響指標）；加兩筆向量。決定者：PM。
- **D-11（H2-3）已決定：納入守衛**。`first_review_head_stale_prs` 與另三個 ticket 指標同規則；per-PR `first_review_head_stale` null＋missing reason；不新增鍵。決定者：PM。
- **D-12（clean 非單調）已決定：維持 null**。不另開 false 優先；文件與 release note 寫明「有審查、結論不明」不應寫成「未審」。決定者：PM。
- **D-13（版本，2026-11-30，PMO；取代 D-8；第四版依 D-14／D-15 調整落地）已決定：升版**。PMO 的理由：已有指標的語義變了（同一份資料前後算出不同值），對下游等於不能直接比；「四項審查指標＋`first_review_head_stale_prs`＋`clean` 回 null」的守衛 PMO 也同意（寧可說不知道）。落地：`taskquality-report` **1→2**；`mcq-weekly-table` **1→2**，但**只有 schema 2 的報告能建表**（D-14），所以沒有每列 `report_schema_version`；`mcq-weekly-compare` 輸出格式 **維持 1**、輸入接受 1／2 但前後必須同版（混版 exit 2 `bad_schema_version`）、`before`／`after` 記輸入版號；`taskquality-snapshot`／`input`／`config`（1／2）／向量檔／`mcq-report-index`／`mcq-weekly-run`／`manifest`／`repos`／`population` **維持原版**（理由逐一列在 §7.4）。`tool_version` **0.8.0**，由 release PR 升（D-16；`#93` 內不升，見「實作後修訂」5）。`#93` 為單一 PR（D-15）。
- **D-14（M3-1，2026-11-30，PM）已決定：(b)＋簡化**。`mcq-report table` 只接受 `schema_version` 等於目前報告版號（2）的報告；任一檔不符 → 整批 exit 2 `bad_schema_version`，訊息含檔名與兩邊版號。因為 table 只吃當前版報告，**移除每列的 `report_schema_version`、compare 的 `report_schema_version_differs` 與相關契約**。`compare` 簡化成：兩輸入的 `schema_version` 必須相同且屬於可讀集合（1／2），不同 → exit 2 `bad_schema_version`；輸出記輸入版號。`mcqweekly collect` 因為都用 `score_ticket` 現算，不受影響（index 的 report 1／2 都接受）。舊週表（v1）仍可被 compare 讀，但不能與 v2 比。決定者：PM。
- **D-15（M3-2，2026-11-30，PM）已決定：(a) 單一 PR**。PR-2 併入 PR-1，只剩一個 PR；內部 commits 1a 白名單＋守衛／1b 放寬／架構角色／升版，依序；每個 commit 單獨跑測試綠；以 squash merge 或 merge commit 合併，不 rebase 成逐 commit 進 main。不再有「中間態」。決定者：PM。
- **D-16（release，2026-11-30，PM／PMO）已決定**：下次 release **0.8.0**（三個套件同一個 tag）；PMO 將通知 下游成本系統；release note 要有「升版後第一次 v1／v2 的 compare 會 exit 2」的段落，草稿見 §7.5。T-3 的舊 table 殘留照舊（不做補丁）。決定者：PM；下游成本系統 通知：PMO。

**待決（不擋設計）**：

- **T-3 舊 `mcq-report table` 讀 v2 報告**：不做補丁（無法改舊版），靠整組同 release 換工具；若 PMO 要求更強的保護，需另開設計（舊版只檢查 `kind`，沒有「不改 kind 就能讓它拒絕」的欄位）。
- T-1（版號）與 T-2（下游成本系統 切換）已由 D-16 決定；沒有其他未決項。

若實作時發現契約不可實作，照退回流程回報，不自行改語義。

## 對審查意見的回應

沒有不同意審查報告的點；H-1、M-1～M-3、L-1～L-8 都照 PM 的裁定改了。以下是落地時的必要澄清，不是反對：

1. **H-1 的 `clean` 優先序**：照 PM 的字面「有這種行就回 null」，`clean` 的強制 null 優先於 `c1 == false`。所以只有自由敘述的 PR 會同時有 `unreviewed_merged_prs=1` 與 `clean=null`（不是 `false`）。若 PM 要讓未審優先顯示 `false`，請明示，我再改 §4.2／§4.3 與 C-16。
2. **`re_reviews` 不守衛**：D-1(a) 的清單只列四項＋`clean`；S5 的 1→0 是已接受的殘留，已寫進 §4.3、§8.6 與 release note。若 PM 要把它也 null，這是新決定，會改 C-16 與 §4.2。
3. **M-2 的 `recognized` 改動會動測試**：不只是文件；`test_C_P1_review_line_table` 的 regex 斷言要移除／改成 `parsed`，否則 row-24／row-25 會出現「regex 匹配但 recognized=false」的矛盾。這是照 PM 的「以 parsed 為準」落地。
4. **L-4 的限制**：大寫第二個 SHA 不被前綴 lookahead 擋住；head 仍由 `head ` 引導，所以不是誤收。文件照實寫「只擋小寫」，不宣稱完整擋住第二個 SHA。
5. **`first_review_head_stale_prs`（r2 已決定納入守衛）**：r2 的 H2-3 已裁定納入；per-PR `first_review_head_stale` 與 ticket `first_review_head_stale_prs` 都回 null，reason `unrecognized_verdict`。詳見 §4.2／§4.3／C-15／C-16。

### r2（第三版）

沒有不同意 r2 的裁定；H2-1～H2-3、L-a～L-c 都照改。

1. **H2-1 接受 (a)**：§4.2 加 R1–R3 的放寬效果表；§4.3 改成來源 A／B／C 分開；刪掉「不會比 v0.7.1 樂觀」「只增不減」「不會由 null 變整數」的概括句；PR-1 完成判準改成「變化限於 §4.2 的來源 A／B，C-n 有測試」；release note 寫前後不可直接比。
2. **H2-2 不擴大守衛**：§4.3 明寫殘留與 baseline 73 行的理由；加兩筆向量（C-20）與 `pass@A` 情境；預期 parsed=false/unparsed=true、指標不受影響。
3. **H2-3 納入守衛**：per-PR `first_review_head_stale` null＋missing reason；ticket `first_review_head_stale_prs` null＋metric_missing reason；S2–S6、S1、S8 的 new 值更新為 null；C-15／C-16／§8.6 更新；第 5 點改成已決定。
4. **clean 非單調**：維持 null；§4.2／§4.3 寫明理由。
5. **L-a**：§9.1 改成「架構無模型行不再被標 unparsed；可見性不變（parsed、不計入）」。
6. **L-b**：C-9 與 `general-role-no-model-unparsed` 歸 PR-1；PR-1 28 筆、PR-2 4 筆。（第四版已改為單一 PR，見 r3 回應與 §9.1。）
7. **L-c**：warning 確切字串寫在 §4.3／§7.1／C-15；comments 下 `unrecognized_verdict` 不再出現（只剩 input 覆寫／自訂 pattern）；不另發 `unrecognized_verdict_lines` warning。

### r3b（PMO 版號裁定）

（第四版已依 M3-1／M3-2 改寫週表列鍵與 PR 切分；本節保留當時回應，最終以 §7.4／§9／D-14／D-15 為準。）

沒有不同意；照 PMO 的原則把升版落地。以下是實作範圍的必要澄清：

1. **報告升 2**：`taskquality.SCHEMA_VERSION` 1→2；鍵集合、型別、`metrics`／`prs` 鍵都不變；變的是同一份輸入算出的值（守衛＋放寬＋架構角色）。release note 要點名三個來源。
2. **週表升 2**：它是 下游成本系統 直接讀的同一批指標；每列加 `report_schema_version`，因為 standalone `mcq-report table` 可直接讀舊報告，表格可能混合來源；`collect` 的列是當前工具重算（2）。（第四版已移除列鍵、改成 table 只收 schema 2 報告；見 r3 回應。）
3. **compare 同版才比**：輸入接受 1／2、前後必須相同；混版 exit 2 `bad_schema_version`，不輸出 `not_comparable`。輸出格式維持 1，`before`／`after` 記輸入版號，`warnings` 加 `report_schema_version_differs`。理由：delta 的基準由輸入決定，不由輸出格式版號決定；混版 delta 沒有共同基準。（第四版已移除 `report_schema_version_differs`，其餘不變。）
4. **其餘不升**：config（形狀沒變；`config_digest` 已表達慣例變更）、snapshot／input（形狀沒變，舊檔照讀）、向量檔（格式沒變）、index（不帶指標；`files[]` 原樣記錄 1／2）、run／manifest／repos／population（沒有審查指標）。
5. **PR 切分**：升版放 PR-1（第一個改指標值的 PR），不獨立；PR-2 不另升、同一 release tag。C-18 改寫，新增 C-21～C-24；測試、文件、`docs/examples/weekly-compare/compare.json`／`compare-small.json`、`tests/data/n10b_weekly_table.json` 同步。（第四版依 M3-2 (a) 改成單一 PR，見 r3 回應與 §9.1。）
6. **已知限制**：舊 `mcq-report table` 不檢查 report 版號，會把 v2 報告讀成 v1 週表；這是唯一不 fail closed 的方向，靠同 repo 同 release 整組換與 release note 防範（§8.6）。

### r3（第四版）

沒有不同意 M3-1 (b)、M3-2 (a)、L3-1、L3-2、L3-3、L3-4 的裁定；都照改。以下是落地澄清與一個我多補的測試：

1. **M3-1 (b) 的落地**：`mcq-report table` 在 `_load_reports` 檢查每個 report 的 `schema_version == 2`，不符整批 exit 2 `bad_schema_version`（訊息含檔名、實際值、期望值）；移除每列 `report_schema_version` 與 compare 的 `report_schema_version_differs`；compare 保留「1／1 或 2／2、混版拒絕」。`mcqreport` 的檔頭明寫不 import `taskquality`，所以 `REPORT_SCHEMA_VERSION` 放在 `mcqreport/table.py`，由一支測試斷言等於 `taskquality.SCHEMA_VERSION`；`collect` 用 `score_ticket` 現算，不受影響。
2. **M3-2 (a) 的落地**：只留 1 個 PR；內部 commits 1a／1b／架構角色／升版；squash 或 merge commit，不 rebase；每個 commit 自己綠。§9.1 的檔案清單逐檔列出；我在審查者第六節的 26 檔之外補了 `src/mcqreport/cli.py`（版本閘門就在 `_load_reports`，原清單漏了它），合計 27 檔。
3. **L3-1**：§4.1／§4.3 寫明守衛觸發是「pattern 匹配後白名單失敗」，不是 pattern 失敗；半形括號會觸發、全形兩組不會；新增 C-25 與 `pass@A` 情境，`clean=None`、`unparsed=1`（`out-extra3-r3.txt`）。
4. **L3-2**：角色規則收窄成「開頭是架構／結構／架構師、結尾是審查」；`資料結構審查` 走一般 pattern。**我多補了一筆無模型向量**：PM 指定的 `資料結構審查：vendor/model-x ...` 有模型，兩種規則都會 parsed，釘不住收窄本身；`資料結構審查：結論：通過（head …）` 在舊「含字樣」規則會走 arch pattern（model=""、parsed），新規則則 unparsed，才是真正的邊界。因此 6.3 加了 2 筆（合計 34 筆新增、總數 88）。另外，r3 說這類行「原本是 unparsed」——我對 repo 核對的結果是 **v0.7.1 對有模型的 `資料結構審查` 是 parsed=true／counts=false**（`DEFAULT_CONFIG` 的 regex 匹配），不是 unparsed；文件以實測為準。
5. **L3-3**：PR 清單逐檔列在 §9.1；含 `docs/weekly-driver.md`、`test_n10d_compare.py`、`test_weekly_collect.py`、`test_report_cli.py`、`test_taskquality.py`、`test_compare_examples.py`、`test_n10b_weekly_table.py`＋`tests/data`、`test_warnings.py`、`test_n37_review_line_parsing.py`；另補 `src/mcqreport/cli.py`。
6. **L3-4／L3-5／L3-6**：`test_review_line_vectors.py` 的描述改成「用 `DEFAULT_CONFIG` 的 regex 匹配後自算期望值」；§4.2 的 r2 註記刪掉，改成 r3 重跑（含 `first_review_head_stale_prs`，0 mismatch）；prototype 的印出字樣不在設計本文，未動。
7. **T-1／T-2／T-3**：T-1＝0.8.0（PM）；T-2＝PMO 通知 下游成本系統，release note 草稿 §7.5 含「第一次 v1／v2 比較會 exit 2」；T-3 維持（舊 table 讀 v2 仍不 fail closed，靠整組換）。

## 實作後修訂（2026-11-30，PM 核准；以本節為準，與上文衝突處照本節）

1. **`clean` 的守衛（取代 §4.2 的「強制 null 優先於 `c1 == false`」）**：有 pre-merge `unrecognized_verdict` 行的 ticket，`clean` 只把「未審」（c1）與守衛指標（c3–c5）造成的 `false` 改成 `null`；**已知的 `false`（CI 失敗 c2／c6、rework c7）維持 `false`**。理由：`clean=false` 的意思是「已知不乾淨」，結論不可讀不該把已知不乾淨洗成不知道；`test_c_b9a_clean_flag` 與 `test_c16_definite_rework_false_is_not_turned_into_null` 釘住。四項指標與 `first_review_head_stale_prs` 的守衛不變。
2. **ticket 層 reason**：`metric_missing[m] = (原 reason − {no_verdict}) ∪ {unrecognized_verdict}`（保留 `input_null` 等其他原因）。
3. **C-14／半形括號**：模型欄的半形括號文字併入 `model`（§2.2 的 regex 如實），`審查：vendor/model-x (custom note) 結論：可以 merge（head 1111111）` 是 `parsed=true`、`model="vendor/model-x (custom note)"`；C-14 與 §7.2 裡「半形註記維持 unparsed」的字句作廢，以 row-03／row-19 的向量與 `test_halfwidth_paren_text_is_part_of_model_not_a_note` 為準。
4. 全套測試需要已安裝套件的環境（例如 repo 外的 venv），單用 `PYTHONPATH=src` 會有環境性失敗（與本單無關）。

5. **`tool_version` 不在本 PR 升（審查 中-1，PM 裁定）**：沿用 repo 慣例，`tool_version` 在 release PR 才升；本 PR 不動 `taskquality.__version__`（仍 0.7.1），`EXPECTED_GOLDEN_REPORT` 與三個套件的 golden 也不動。緊接著的 release PR 把三個套件（`taskquality`／`mcq-report`／`mcq-weekly`）一起升 0.8.0。因此本 PR 合併後、release 前，main 上的工件會是「`schema_version: 2`、`tool_version: 0.7.1`」；`schema_version` 與 `config_digest` 是辨認新舊的依據，`tool_version` 在這段期間不可靠。§7.1、§7.4、§9.1 commit 3、C-18 原本寫的「`tool_version` 改 0.8.0」一律改為上述做法，以本條為準。
6. **`BUILTIN_VERDICT_PATTERN` 不設常數（審查 nit-1）**：§2.1 原列的這個常數沒有任何引用（`is_builtin_grammar` 直接比對 `DEFAULT_CONFIG`），已從 `conventions.py` 刪除。內建一般審查 pattern 就是 `DEFAULT_CONFIG["verdict_pattern"]`；§2.1 與分派規則第 3 點以現況為準。
