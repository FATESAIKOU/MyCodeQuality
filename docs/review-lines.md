# 審查行文法與機器可讀測試向量

本文件定義 MyCodeQuality 中「審查行（Review Line）」的完整文法規則、解析結果欄位語義、角色與註記相容規則、合併時間判定及 CI 合併閘門條件。外部工具（例如 CI 閘門、定期品質報告、自動化合併機器人）應引用同一份文法與測試向量標準。

所有範例與說明一律使用合成資料（例如 `vendor/model-x`、`acme/widgets`）。

---

## 1. 文法與 Pattern 逐欄說明

審查行必須位於 PR 留言的**第一行**（`first_line`）。行首若有空白字元，或「審查」前面黏著 Markdown 語法等標記（例如粗體 `**` 或引用 `>`），會讓整行無法匹配或導致解析出的 `role` 不是「審查」而不計入一般審查指標；具體行為以測試向量為準。

內建標準比對模式（`DEFAULT_CONFIG["verdict_pattern"]`）：

```python
r"^(?P<role>\S*審查)：(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| )結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）"
```

各欄位與字元規則逐段說明如下：

| 段落 | 正規表示式群組 / 字元 | 說明 |
|---|---|---|
| 行首錨點 | `^` | 嚴格比對行首。行首有空白（如 ` 審查：...`）或「審查」前面黏著標記，會讓整行不匹配或使 `role` 帶著標記（如 `**審查`、`>審查`）而非預設角色，因而無法計入審查指標；具體以向量為準。 |
| 審查角色 | `(?P<role>\S*審查)` | 角色名稱，由零或多個非空白字元接「審查」結尾（例如 `審查`、`結構審查`、`安全審查`）。 |
| 角色冒號 | `：` | 必須使用**全形冒號**。半形冒號 `:` 視為不匹配。 |
| 模型名稱 | `(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)` | 模型識別字串（如 `vendor/model-x`）。以**單一半形空白**分隔的 token 序列；token 不可含空白（半形或全形）或全形括號，但可含半形括號與標點（如 `Vendor Model X (Medium)`、`vendor/model-x(結構)`）。每個後續 token 不得以 `結論：` 開頭（同一行第二個結論不會被吞進模型，M-1）。model 是自由字串，不驗證 provider/model 形狀。 |
| 可選全形註記 | `（(?P<note>[^）]*)）` | 選填，接在模型名稱後。必須為**全形括號** `（` `）`，括號內不得包含 `）`，但**可包含空白**或標點（如 `（pipe a, high）`）。無註記時 `note` 為 `null`，空括號 `（）` 時 `note` 為空字串 `""`。註記不進入審查指標。若括號為半形 `()` 則不被當成註記，而是被併入 `model`。 |
| 分隔 | `(?:(?:（note） ?)| )` | 模型（或其註記）與「結論：」之間：無註記時為**一個半形空白**；有註記時，註記的全形 `）` 之後可接**零或一個**半形空白（`（pipe a）結論：` 可收；`（pipe a）  結論：` 兩個空白不收）。全形空白 `　` 一律不收。`vendor/model-x結論：`（無註記又無空白）不收。 |
| 結論標籤 | `結論：` | 固定中文字「結論」接**全形冒號** `：`。 |
| 結論內容 | `(?P<verdict>[^（]+?)` | 結論字串（惰性），到第一個全形開括號 `（` 為止。解析時會去除首尾空白（`.strip()`）。 |
| 結論後補充 | `(?:（[^）]*）)?` | 結論後可選**一組**全形括號（不進任何指標）。半形括號不行，會併進結論字串。兩組全形括號 `要修（輕）（補充）（head …）` 不收。 |
| head 標籤 | `（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head ` | 必須以**全形開括號** `（` 開頭，接 head 之前的前綴（可有空白、全形逗號、如 `原審 `、`r4 修正，`），再接固定小寫英文字串 `head` 及一個半形空白。前綴的每個位置不得是 7 碼以上小寫十六進位、不得含 `head `、不得含 `；`／`;`，所以 `（原審 head 4cac21d）`、`（r4 修正，head 30b3c96）` 可收；`（審查對象 1111111；head 2222222）`、`（審查對象 1111111，head 2222222）`、`（原審 head 說明，head 2222222）` 不收。大寫的第二個 SHA 不會被擋（已知限制），但 head 仍必須由 `head ` 引導。 |
| head SHA | `(?P<head>[0-9a-f]{7,40})` | 審查目標 commit SHA，必須為 7 到 40 碼的**小寫十六進位**字元（`0-9a-f`）。大寫字母或 6 碼、41 碼均無法匹配。 |
| 可選補充說明 | `(?:[；;，,][^）]*)?` | head 括號內的可選補充說明。必須緊接在 head 後方以**全形分號 `；`**、**半形分號 `;`**、**全形逗號 `，`** 或**半形逗號 `,`** 起始，內容不含全形閉括號 `）`。若出現此補充，該行被標記為非標準（`nonstandard`）。head 後直接接文字（`4cac21d說明`）不收。 |
| head 閉括號 | `）` | 必須使用**全形閉括號** `）`。不得使用半形括號 `)`。 |
| 結尾補充 | （無 `$` 錨點） | pattern 結尾未加 `$`，因此全形閉括號 `）` 之後同一行接續的說明文字（例如 ` 高 1、中 3，報告見 REPORT-12-review.md`）不影響解析。 |

補充規則：
- 同一行若有第二個 `結論：`，第一個結論與 head 勝出，第二個被忽略（`審查：vendor/model-x 結論：可以 merge（head 1234567）結論：要修（head 7654321）` 的 `verdict_class` 是 `pass`）。
- head 括號之後的補充（`；`／`,` 起頭）可再出現 `head ` 字樣：第二個 `head ` 不影響解析，`head` 取第一個，該行為 `nonstandard=true`（`審查：vendor/model-x 結論：可以 merge（head 1111111；後續 head 2222222）` → `parsed=true`、`head=1111111`、`nonstandard=true`）。head 括號外的 `head ` 不算 head（`審查：vendor/model-x 結論：可以 merge（head 1111111）後續 head 2222222` 的 head 仍是第一個）。
- **pattern 匹配 ≠ 可計入**：形狀匹配但結論不在 `pass_verdicts`／`fail_verdicts` 的行，`parsed=false`、`unparsed=true`（見 §2 與 §4）。
- 自訂 `verdict_pattern`：只有與內建字串逐字相等時才套用上述新規則；不相等時維持 v0.7.1 行為。要新語義，請用 `taskquality defaults` 印出的 pattern 逐字貼上，不要手改。

---

## 2. 解析結果欄位定義

機器可讀向量檔 `tests/vectors/review_lines.json` 中每一筆測試向量均包含下列 12 個欄位（鍵名固定、順序固定）：

```json
{
  "id": "kebab-case-unique-identifier",
  "line": "逐字留言第一行",
  "parsed": true,
  "role": "審查",
  "model": "vendor/model-x",
  "note": null,
  "verdict_class": "pass",
  "head": "4cac21d",
  "counts_as_review": true,
  "unparsed": false,
  "nonstandard": false,
  "structure_note": false
}
```

各欄位定義：

1. `id`（字串，必填）：唯一識別碼，採 kebab-case（小寫英數字與連字號）。
2. `line`（字串，必填）：PR 留言第一行逐字字串。
3. `parsed`（布林值，必填）：是否**產生可用結論**：pattern 比對成功、`role`／`model`／`verdict`／`head` 均有值，且若是可計入角色，結論在白名單（`pass_verdicts`／`fail_verdicts`）內。若為 `false`，則 `role`、`model`、`note`、`verdict_class`、`head` 全為 `null`。
   - **pattern 匹配 ≠ 可計入**：`可以merge`、`可以` 的行 pattern 形狀是匹配的，但結論不在白名單，所以 `parsed=false`。（pattern 字串本身見 §1；`可以merge` 因為結論不在白名單而不是 pattern 不匹配。）
4. `role`（字串或 `null`）：解析出的角色名稱（如 `"審查"`、`"結構審查"`）。
5. `model`（字串或 `null`）：解析出的模型識別碼。架構／結構角色行（見 §3「架構／結構審查角色行」）可以省略模型，這時為空字串 `""`（不是 `null`）；`parsed` 為 `false` 時仍是 `null`。
6. `note`（字串或 `null`）：全形註記內容。若無註記為 `null`；若註記為空括號 `（）` 則為 `""`。
7. `verdict_class`（字串或 `null`）：依內建設定分類之結論類別，只能是 `"pass"`、`"fail"`、`"other"` 之一（`parsed` 為 `false` 時為 `null`）：
   - `"pass"`：`verdict.strip()` 屬於 `pass_verdicts`（`["可以 merge", "通過"]`）。
   - `"fail"`：`verdict.strip()` 屬於 `fail_verdicts`（`["要修", "要退回", "要退回設計"]`）。
   - `"other"`：只出現在**非可計入**的角色（如 `安全審查`）、舊式結構註記（`parsed=true`），或 `--input` 覆寫的結論。內建文法下，可計入角色（`審查`）的非白名單結論（如 `"可以"`、`"LGTM"`）不再是 `other`，而是 `parsed=false`（見第 10 點）。
8. `head`（字串或 `null`）：小寫十六進位 commit SHA（7～40 碼）。
9. `counts_as_review`（布林值，必填）：是否計入一般審查指標序列。
   - 判定條件：`parsed` 為真 ∧ `role` 屬於 `review_roles`（內建預設為 `["審查"]`）∧ 未因註記規則（含「架構／結構」）被排除。`parsed` 已經包含白名單判定，所以結論在白名單內才算。
10. `unparsed`（布林值，必填）：看似審查行但沒有可用結論。
    - 判定條件（二選一）：(a) `not parsed` 且開頭符合 `^\S*審查：`（pattern 失敗）；(b) pattern 匹配、角色可計入、結論不在白名單（白名單失敗，例如 `可以merge`、`要修 (輕)`）。此類留言計入 `unparsed_verdict_lines` 警示計數。注意此計數不受 `merged_at` 時間限制影響（合併後才貼的行亦計）。
11. `nonstandard`（布林值，必填）：是否為容忍但非標準之審查行。
    - 判定條件：`counts_as_review` 為真 ∧ head 後緊接全形分號 `；`、半形分號 `;`、全形逗號 `，` 或半形逗號 `,`。計入 `nonstandard_verdict_lines`。注意此計數不受 `merged_at` 時間限制影響（合併後才貼的行亦計）。
12. `structure_note`（布林值，必填）：是否因舊式註記規則被排除出一般審查。
    - 判定條件：`parsed` 為真 ∧ `role` 屬於 `review_roles` ∧ `note` 中包含「架構」或「結構」字樣。計入 `structure_note_verdicts`。注意此計數不受 `merged_at` 時間限制影響（合併後才貼的行亦計）。

---

## 3. 角色與結構審查規則

### 架構／結構審查角色行（角色行，不是註記）
- 判定：角色（`^\S*審查：` 取出的 role）**以「架構」「結構」「架構師」任一開頭，且以「審查」結尾**，才用架構 pattern。是開頭＋結尾，不是「含字樣」：`架構審查`、`結構審查`、`架構師結構審查` 都符合；`資料結構審查`、`安全審查` 不符合，照一般 pattern 處理。
- 架構 pattern 與一般 pattern 的唯一差別：模型欄（與其後的分隔）可以省略。例：`架構審查：結論：核准（head 7c3e45b）` → `parsed=true`、`model=""`；`架構審查：vendor/model-z 結論：核准（head 7c3e45b）` → `model="vendor/model-z"`。
- 這類行 `counts_as_review=false`、`structure_note=false`、`unparsed=false`（有 head 時）。結論不在白名單（如 `核准`）時 `verdict_class="other"`，但因為角色不可計入，**不**進審查序列、**不**觸發守衛、**不**讓任何指標變 `null`。
- 缺 head → `unparsed=true`。一般角色（`審查`）缺模型仍是 `unparsed=true`（只放寬架構／結構角色）。
架構 pattern（與 §1 一般 pattern 並列；只在角色符合上述規則時使用）：

```python
r"^(?P<role>\S*審查)：(?:(?P<model>[^（）\s]+(?: (?!結論：)[^（）\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| ))?結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）"
```

- 預設只有內建 pattern 才做架構分派；自訂 `verdict_pattern` 不套用（§2.4）。config `schema_version` 3 的 `arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 三鍵存在時，自訂 pattern 也可以做架構分派（見 `docs/taskquality.md` config v3 小節）。
- 有四個 config v3 的選填鍵（`structure_note_markers`、`arch_role_prefixes`、`arch_role_suffix`、`arch_verdict_pattern`），未寫時採上述預設；沒有新的計數；`role` 已經保留原文（`架構審查`／`架構師結構審查`）。
- 若把 `架構審查` 加進 `review_roles`，它就成為可計入角色，白名單與守衛適用（`核准` → `unparsed`）；要計入請把結論字加進 `pass_verdicts`／`fail_verdicts`。

### 「審查：」與「結構審查：」的分別
- 系統透過 `review_roles` 設定決定哪些角色計入審查序列，預設僅有 `["審查"]`。
- 若留言行以 `結構審查：` 開頭，文法 pattern 能夠正常匹配（`parsed=true`），但因角色不在 `review_roles` 中，故不計入審查指標（`counts_as_review=false`）。
- 結構審查結果獨立於一般審查指標之外。

### 註記含「架構／結構」的相容規則
- **舊相容寫法**：歷史上曾有審查員在 `審查：` 行中以註記方式標註結構審（例如 `審查：vendor/model-x（架構師結構審） 結論：通過（head 1234567）` 或 `審查：vendor/model-x（架構師） 結論：通過（head 1234567）`）。
- 當角色為 `審查` 且註記內容包含「架構」或「結構」字樣時，系統視為結構審查：
  - `parsed`: `true`
  - `counts_as_review`: `false`
  - `structure_note`: `true`（計入 `structure_note_verdicts`）
- **統一規範**：所有架構師與結構審查往後一律強制使用 `結構審查：` 開頭，不可再依賴註記相容規則。

### 半形括號不當註記
- 註記必須使用**全形括號** `（` `）`。
- 若使用半形括號 `(...)`，pattern 的 `model` 段 `[^\s（）]+` 會將半形括號整段視為模型名稱的一部分（例如 `vendor/model-x(結構)`）。
- 由於其未被匹配至 `note` 群組，因此不會觸發註記中的「結構」排除邏輯，仍會被算入一般審查指標（`counts_as_review=true`）。半形括號前有空白（如 `vendor/model-x (PMO-rev)`）時，這個 token 也併入 model（model 可含一個半形空白，見 §1），同樣 `parsed=true`。

---

## 4. 合併前／後的採計規則

對於已合併（`merged`）的 PR，審查結論的採計具有嚴格的時間點限制：

- **只採計合併前**：審查結論序列僅包含留言時間 `at ≤ merged_at` 的審查行（同一秒算在內）。
- **合併後審查分離**：若審查行貼出的時間 `at > merged_at`，不納入一般結論序列，改計入 `post_merge_verdicts`。
- **指標隔離**：合併後的審查行不會影響一次通過（`first_review_pass`）、修復輪數（`fix_rounds`）、重審次數（`re_reviews`）、`approved_head_stale` 或未審先合（`unreviewed_merged_prs`）之計算。
- **合併前白名單失敗的守衛**（pattern 匹配後結論不在白名單）：若 PR 在 `merged_at` 之前（含同秒；未合併的 PR 全部）有這種行，`first_review_pass`、`fix_rounds`、`approved_head_stale`、`first_review_head_stale` 回 `null`（`unrecognized_verdict`）；ticket 的 `review_first_pass`、`fix_rounds`、`approved_head_stale`、`first_review_head_stale_prs` 也回 `null`；`clean` 回 `null`（`unrecognized_verdict`）。`re_reviews` 不在守衛內，依剩下的審查序列計算。
- **`--input` 覆寫為 `other` 的效果**（與上面不同，是 input 路徑）：只讓 `first_review_pass`、`fix_rounds`、`approved_head_stale`、`clean` 回 `null`（`unrecognized_verdict`）；`first_review_head_stale` 與 `first_review_head_stale_prs`（以及 `re_reviews`）照舊計算，不受影響。守衛本身只由留言的白名單失敗驅動（`unrecognized_verdict_lines`），`--input` 的 `other` 不會讓 `first_review_head_stale` 變 `null`。
- **守衛不擴大**：pattern 失敗（例如 `要修（head abc1234說明）`、`要修` 沒有 head、兩組全形括號 `要修（輕）（補充）（head …）`）且角色可計入的行，只計入 `unparsed`，**不**觸發守衛，與 v0.7.1 相同。
- **半形括號觸發守衛**（C-25）：`要修 (輕)（head 1111111）` 的結論字是 `要修 (輕)`，形狀匹配但不在白名單，因此計入 `unrecognized_verdict` 並觸發守衛；全形的 `要修（輕）（補充）（head 1111111）` 是兩組括號，pattern 不匹配，不觸發守衛。
- **守衛的 `clean` 例外**：只有 c1（未審）或守衛指標造成的 `false` 會被守衛改成 `null`；CI 失敗或 rework 等已知的 `false` 維持 `false`。
- **計數獨立（不受 merged_at 影響）**：`unparsed`、`nonstandard`、`structure_note` 這三個計數不受 `merged_at` 影響（PR 合併後才貼的審查行若符合條件，仍會計入 `unparsed_verdict_lines`、`nonstandard_verdict_lines`、`structure_note_verdicts`），只有審查結論序列（`verdicts`）與相關審查指標受 §4 時間過濾影響。

---

## 5. 合併閘門用法（Gate Criteria）

本節判定公式定義的是「**單一審查行是不是通過行**」。

PR 能不能放行，另需依閘門自身規則綜合判定：必須取最新一輪審查、該行之 `head` 必須等於 PR 目前最新的 head（避免使用舊 commit SHA 通過的過期審查放行，即 `approved_head_stale` 規則），且已合併 PR 只採計留言時間 `at ≤ merged_at` 的審查行（詳見 §4）。

在單一審查行層級，CI 閘門或自動化工具判定該行是否為放行通過行時，必須嚴格同時滿足以下三個條件：

$$\text{可以放行} \iff \text{parsed} \land (\text{verdict\_class} == \text{"pass"}) \land \text{counts\_as\_review}$$

- 若 `parsed == false`（含結論不在白名單，例如寫成「可以」）：非合法審查行，不放行。
- 若 `verdict_class == "fail"`：審查要求退回或修改，不放行。
- 若 `counts_as_review == false`：屬於結構審查或架構註記排除，不能代表一般審查放行。

---

## 6. 引用方式與版本慣例

- **檔案位置**：本規範的機器可讀測試向量存放於 repository 的 `tests/vectors/review_lines.json`。
- **引用機制**：外部專案或合併閘門規則表應透過固定 Release Tag 的 GitHub Raw URL 引用測試向量，例如：
  `https://raw.githubusercontent.com/FATESAIKOU/MyCodeQuality/<TAG>/tests/vectors/review_lines.json`
- **契約原則**：**改向量＝改慣例**。任何對審查行解析規則的修訂，必須先更新向量檔並通過回歸測試，禁止在不更新向量的情況下私自變更解析實作。

---

## 7. 範例對照（取自測試向量）

### 正例（`parsed: true` 且 `counts_as_review: true`）

| 向量 ID | 留言第一行（逐字） | verdict_class | 說明 |
|---|---|---|---|
| `periodic-row-01-std-pass-can-merge` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d）` | pass | 最簡標準通過格式 |
| `std-pass-tong-guo` | `審查：vendor/model-x 結論：通過（head 1234567）` | pass | 「通過」標準詞 |
| `periodic-row-02-note-with-spaces` | `審查：vendor/model-x（pipe a, high） 結論：可以 merge（head 1234567）` | pass | 註記含空白合法 |
| `note-empty` | `審查：vendor/model-x（） 結論：可以 merge（head 4cac21d）` | pass | 空註記 `note=""` |
| `periodic-row-04-std-fail-yao-xiu` | `審查：vendor/model-x 結論：要修（head 30b3c96）` | fail | 「要修」標準詞 |
| `periodic-row-05-std-fail-tui-hui-40hex` | `審查：vendor/model-y 結論：要退回（head 30b3c96a1b2c3d4e5f60718293a4b5c6d7e8f901）` | fail | 40 碼 SHA 合法 |
| `std-fail-tui-hui-she-ji` | `審查：vendor/model-x 結論：要退回設計（head 30b3c96）` | fail | 「要退回設計」標準詞 |
| `periodic-row-06-supplement-after-closing-paren` | `審查：vendor/model-x 結論：要修（head 30b3c96） 高 1、中 3，報告見 REPORT-12-review.md` | fail | 閉括號後接補充文字合法 |
| `periodic-row-16-head-fullwidth-semicolon-note` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d；無高）` | pass | head 後容許全形分號補充（`nonstandard=true`） |
| `head-ascii-semicolon-note` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d;說明）` | pass | head 後容許半形分號補充（`nonstandard=true`） |
| `periodic-row-17-extra-paren-before-head-pass` | `審查：vendor/model-x 結論：可以 merge（無阻擋項）（head 4cac21d）` | pass | 結論後一組全形括號（放寬 4） |
| `periodic-row-19-model-spaces` | `審查：vendor/Model X (Medium) 結論：可以 merge（head 8521f31）` | pass | 模型名含空白與半形括號（放寬 1） |
| `note-no-space-before-conclusion` | `審查：vendor/model-x（pipe a, high）結論：可以 merge（head 1234567）` | pass | 註記後可省一個空白（放寬 2） |
| `head-prefix-round-label` | `審查：vendor/model-x 結論：可以 merge（原審 head 4cac21d）` | pass | head 括號前綴（放寬 3） |
| `head-halfwidth-comma-note` | `審查：vendor/model-x 結論：通過（head 1234567, pending）` | pass | head 後半形逗號補充（放寬 5，`nonstandard=true`） |
| `model-halfwidth-paren-display-name` | `審查：Vendor Model (High) 結論：要修（head 30b3c96）` | fail | 模型含空白與半形括號（放寬 1） |

### 特殊角色與註記排除（`parsed: true` 但 `counts_as_review: false`）

| 向量 ID | 留言第一行（逐字） | structure_note | 說明 |
|---|---|---|---|
| `periodic-row-08-arch-review-role` | `結構審查：vendor/model-z 結論：通過（head 7c3e45b）` | false | 角色為「結構審查」，不計入一般審查指標 |
| `structure-note-arch-struct` | `審查：vendor/model-x（架構師結構審） 結論：通過（head 1234567）` | true | 舊式註記含「架構／結構」排除 |
| `structure-note-arch-only` | `審查：vendor/model-x（架構師） 結論：通過（head 1234567）` | true | 舊式註記含「架構」排除 |
| `markdown-bold-whole-line` | `**審查：vendor/model-x 結論：可以 merge（head 4cac21d）**` | false | 粗體標記黏在行首，role 解析為「**審查」，不計入一般審查序列 |
| `markdown-quote-no-space` | `>審查：vendor/model-x 結論：可以 merge（head 4cac21d）` | false | 引用符號黏在行首，role 解析為「>審查」，不計入一般審查序列 |
| `other-role-security` | `安全審查：vendor/model-s 結論：通過（head 1234567）` | false | 角色不在 review_roles |
| `arch-role-no-model-approved` | `架構審查：結論：核准（head 7c3e45b）` | false | 架構角色可省略模型（`model=""`），不在 review_roles |
| `non-arch-substring-role-general` | `資料結構審查：vendor/model-x 結論：通過（head 1234567）` | false | 「含架構字樣」但不是架構角色，走一般 pattern |

### 反例（`parsed: false`）

| 向量 ID | 留言第一行（逐字） | unparsed | 原因 |
|---|---|---|---|
| `periodic-row-09-halfwidth-colon-role` | `審查:vendor/model-x 結論：可以 merge（head 4cac21d）` | false | 角色後為半形冒號（不合 `^\S*審查：`） |
| `periodic-row-10-no-space-before-conclusion` | `審查：vendor/model-x結論：可以 merge（head 4cac21d）` | true | 模型與結論間缺少空格 |
| `model-conclusion-two-spaces` | `審查：vendor/model-x  結論：可以 merge（head 4cac21d）` | true | 模型與結論間有兩個半形空白 |
| `periodic-row-11-fullwidth-space-conclusion` | `審查：vendor/model-x　結論：可以 merge（head 4cac21d）` | true | 結論前使用全形空白 |
| `periodic-row-12-halfwidth-paren-head` | `審查：vendor/model-x 結論：可以 merge(head 4cac21d)` | true | head 括號為半形 |
| `periodic-row-13-uppercase-hex-head` | `審查：vendor/model-x 結論：可以 merge（head 4CAC21D）` | true | SHA 含大寫十六進位 |
| `periodic-row-14-head-6-chars` | `審查：vendor/model-x 結論：可以 merge（head 4cac21）` | true | SHA 僅 6 碼（需 7～40 碼） |
| `head-41-chars` | `審查：vendor/model-x 結論：可以 merge（head 30b3c96a1b2c3d4e5f60718293a4b5c6d7e8f901a）` | true | SHA 為 41 碼 |
| `periodic-row-15-head-colon-after-keyword` | `審查：vendor/model-x 結論：可以 merge（head: 4cac21d）` | true | `head:` 多了冒號 |
| `head-not-at-start-of-paren` | `審查：vendor/model-x 結論：可以 merge（審查對象 1111111；head 2222222）` | true | 括號非以 head 開頭 |
| `periodic-row-21-markdown-bold` | `**審查**：vendor/model-x 結論：可以 merge（head 4cac21d）` | false | Markdown 粗體開頭 |
| `periodic-row-22-leading-space` | ` 審查：vendor/model-x 結論：可以 merge（head 4cac21d）` | false | 行首有空白 |
| `general-role-no-model-unparsed` | `審查：結論：通過（head 1234567）` | true | 一般角色缺模型（不放寬） |
| `note-two-spaces-before-conclusion` | `審查：vendor/model-x（pipe a, high）  結論：可以 merge（head 1234567）` | true | 註記後兩個空白 |
| `head-prefix-second-sha-comma-unparsed` | `審查：vendor/model-x 結論：可以 merge（審查對象 1111111，head 2222222）` | true | head 前綴含第二個 SHA |
| `head-direct-text-no-separator-unparsed` | `審查：vendor/model-x 結論：可以 merge（head 4cac21d說明）` | true | head 後直接接文字 |
| `blind-review-round-paren` | `審查（r4）：vendor/model-x 結論：要修（head 30b3c96）` | false | 角色字後括號（盲區，不收） |
| `periodic-row-24-verdict-no-space-other` | `審查：vendor/model-x 結論：可以merge（head 4cac21d）` | true | 結論不在白名單（pattern 匹配，`parsed=false`） |
| `periodic-row-25-verdict-unknown-other` | `審查：vendor/model-x 結論：可以（head 4cac21d）` | true | 結論不在白名單（「可以」不在清單） |
| `verdict-extra-halfwidth-paren-unparsed` | `審查：vendor/model-x 結論：要修 (輕)（head e786beb）` | true | 結論不在白名單；合併前會觸發守衛（`clean` 回 `null`） |
| `plain-comment-en` | `LGTM! Thanks for the fix.` | false | 一般英文留言 |
