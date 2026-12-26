# #235 skill-effect 以 arch-delta `id` 組 PR 鍵

狀態：架構師作者稿，依非作者審查修訂（第 2 版），待再審。基線 `origin/main` `3b4a4f5`（含 #234）。

## 0. 結論

- 只改 `src/mcqreport/skill_effect.py`：arch-delta 的列有 `id` 就用完整身分組鍵，沒有 `id` 照舊用「票的 `owner/repo`＋整數 `pr`」。
- 旗標、輸出形狀與 `schema_version`（2）、arch-delta 產出端都不動。一個 PR。
- 本單取代 #217「跨 repo 列接不上、不修」的裁定，範圍限於有 `id` 的列。

PM 已採用：

- **P-1**：`id` 在但不合法或與 `pr` 矛盾 → 整次拒收（`bad_shape`、exit 2），不退回整數鍵。產出端只在 `id` 合法時寫它、`pr` 取自同一字串（`collect_arch_delta.py` 的 `build_arch_delta`），所以出現這種列代表檔案被改過或壞了；退回整數鍵會靜默接到別的 PR。

## 1. 行為

逐列判斷，看的是該列**有沒有 `id` 這個鍵**。`pr` 不論有無 `id` 都照現行要求（必有、整數、非布林）。

| 列的情況 | 鍵或結果 |
|---|---|
| 沒有 `id` | 現行：`normalize_pr(票的 owner/repo + "#" + pr)` |
| `id` 合法且編號＝`pr` | `normalize_pr(id)`；repo 可以與票不同 |
| `id` 不合法（`null`、非字串、不符 `mcqreport.names.TICKET_RE` 整串比對） | `bad_shape` |
| `id` 合法但編號≠`pr` | `bad_shape` |

- **新舊混合**（同一檔或同一票內有的列有 `id`、有的沒有）：各列照上表，不整檔降級。沒有 `id` 的列與有 `id` 的列得到同一個鍵、且在同一票 → `duplicate_pr`。
- **大小寫**：`owner`、`repo` 不分大小寫（`normalize_pr` 轉小寫），母體、重複判定、report 對照都用同一個鍵。
- **錯誤順序**：依現行順序逐列處理，遇到首個錯誤即停（例如前面的列已 `duplicate_pr`，就不會看到後面的壞 `id`）；不加第二遍掃描。沒有更早的錯誤時，接不上母體的列也驗證 `id`。檢查在第一次寫檔之前，失敗不寫輸出。
- **訊息**固定為 `arch-delta row id must be owner/repo#n matching pr`，不回顯 `id` 或任何 repo 名（194 C-14）。
- 鍵組好之後的規則不變：同票同鍵 `duplicate_pr`；鍵不在母體計 `unjoined_prs`；勝出票的列接合；非勝出票依其 report 是否列出該 PR 忽略或計 `unjoined_prs`。

對現行結果（現行完全不看 `id`）的改變有兩類：

- `id` 合法、與 `pr` 一致且 repo 與票不同的列：原本接不上、接到同號的本 repo PR、或報 `duplicate_pr`，現在接到 `id` 指的 PR。
- `id` 在但不合法或與 `pr` 矛盾的列（P-1）：不論 repo，原本可能成功，現在 `bad_shape`。

**限制**：舊快照不合格的識別（如 `#007`）沒有 `id`（#234 例外），該列照舊規則，跨 repo 時仍接不上或撞鍵。

## 2. 介面與模組

| 項目 | 內容 |
|---|---|
| `_arch_key(ticket, row) -> str` | 私有；參數由整數 `pr` 改為整列。上表的唯一實作處 |
| `_arch_rows` | 只改呼叫方式，簽名與回傳不變 |
| 依賴 | 新增套件內部 `skill_effect.py → names.TICKET_RE`；不新增第二條識別正規式，無環 |
| 不改 | `normalize_pr`、`PR_RE`、`join_population`、`skill_effect_cli.py`、`collect_arch_delta.py`、`table.py` |

SOLID：組鍵仍集中在一個函式（SRP）；沒有新抽象，OCP／LSP／ISP 不涉及；依賴方向不變（DIP）。估實作約 10 行、測試約 90 行。

## 3. 捨棄的方案

- **`id` 不合法時退回整數鍵**：靜默接錯，正是本單要修的錯。
- **`id` 不合法時計入 `unjoined_prs`**：壞檔看起來像正常的接不上。
- **整檔有任一列缺 `id` 就全用舊規則**：新產出檔遇到一張舊快照的票就整批退回。
- **只用 `id`、不再核對 `pr`**：矛盾檔案會被收下。
- **升 arch-delta 版本以要求 `id`**：舊檔要照舊可用。

## 4. 介面契約

| 編號 | 輸入 → 輸出或錯誤 |
|---|---|
| C-1 | 既有範例的 arch-delta 各列補上「票的 repo＋`pr`」的 `id` → 輸出與沒有 `id` 時位元組相同 |
| C-2 | 票 `acme/widgets#1` 合併 `acme/widgets#7`、`acme/gadgets#7`，兩列帶 `id`、數值不同 → `join_population` 回兩列、各拿自己的 `arch_delta`／`legacy_delta`、未接合數 0；同一組資料走 CLI → exit 0、`summary.unjoined_prs == 0`（改動前是 `duplicate_pr`） |
| C-3 | 票在 `acme/widgets`、唯一的列 `id` 是 `acme/gadgets#7`，母體另有他票的 `acme/widgets#7` → 數值接到 `gadgets#7`；`widgets#7` 拿不到 |
| C-4 | 沒有任何 `id` → 與改動前相同，含同票兩列同號 → `duplicate_pr`、跨 repo 列接不上 |
| C-5 | 同一檔有帶 `id` 與不帶 `id` 的列、鍵不相撞 → 各依 §1 接合 |
| C-6 | 同一票一列 `id: acme/widgets#7`、一列不帶 `id` 的 `pr: 7`（票在 `acme/widgets`）→ `duplicate_pr` |
| C-7 | `id: ACME/Widgets#7`、report 是 `acme/widgets#7` → 接上；同票兩列 `id` 只差大小寫 → `duplicate_pr` |
| C-8 | `id` 為 `null`、整數、`""`、`#7`、`widgets#7`、`acme/widgets#007`、`#0`、10 位編號、名稱含空白（各一例）→ `bad_shape`，訊息恰為 §1 的固定字串；CLI：exit 2，stderr 恰為 `mcq-report: error bad_shape: arch-delta row id must be owner/repo#n matching pr` 一行，事先不存在的 JSON 與 Markdown 輸出路徑仍都不存在 |
| C-9 | `id: acme/widgets#8`、`pr: 7` → 同 C-8 的結果；該列在母體外時也一樣 |

## 5. 測試策略與 PR

- 逐 PR 的數值歸屬用 `join_population` 單元測試斷言（CLI 只輸出組別聚合）；C-2 另用同一組資料走 CLI（`mcq-report skill-effect`）驗成功與 `unjoined_prs`，改動前要轉紅。C-8 每個值都以單元測試斷言錯誤碼與完整訊息；至少一例走 CLI，非法值用可辨識的 repo 名（如 `acme/leak-probe#007`），斷言 stderr 整行與兩個輸出路徑。其餘用 `join_population` 單元測試。C-4 靠既有 C-17 測試與範例位元組測試不改就綠，另加跨 repo 一例。
- `docs/examples/skill-effect/arch-delta.json` 維持沒有 `id`，作為舊檔案例。
- 一個 PR：`skill_effect.py`、測試、`docs/skill-effect.md`（錯誤清單的 `bad_shape`／`duplicate_pr`、§4.5 含「可重跑的分類」第 1 步與同批前提、§6 最後一條）、README Unreleased 一行。同批前提對沒有 `id` 的列仍成立。

## 6. 審查清單

行為表與混合／大小寫／矛盾（§1）、介面與依賴（§2）、捨棄方案（§3）、契約是否可測且會轉紅（§4、§5）、舊檔相容（逐一對 `skill_effect.py`）。
