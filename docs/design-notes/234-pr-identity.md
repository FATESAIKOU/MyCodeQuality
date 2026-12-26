# #234 週表與架構明細帶「已合併 PR 完整身分」欄位

狀態：架構師作者稿，待非作者審查。基線 `origin/main` `2d9c24f`。

## 0. 結論

- 週表 `rows[]` 加選填鍵 `merged_prs`；`mcq-task-arch-delta` 的 `tickets[].prs[]` 加鍵 `id`。
- **兩個 `schema_version` 都不升**（週表維持 2、arch-delta 維持 1）。
- 不新增收集、不新增 gh 呼叫、不改 `taskquality-report`。
- 一個實作 PR。

判斷點（作者提議、單上未指示，請 PM 決定）：

- P-1 不升版（§3）。
- P-2 識別相異以不分大小寫判定（GitHub 的 owner／repo 不分大小寫）。
- P-3 週表不拿 arch-delta 的 `id` 去核對 `merged_prs`，也不因此拒收（§6）。

## 1. 欄位語意

**完整識別**：字串 `owner/repo#n`，與任務報告 `prs[].pr` 逐位元組相同（不改大小寫、不重排版）。

### 1.1 `mcq-weekly-table` `rows[].merged_prs`

- 型別：字串陣列。該列報告 `prs[]` 中 `state == "merged"` 的 `pr`，順序照報告。
- 沒有已合併 PR 且 `prs_merged == 0` → `[]`。
- **寫出時保證**：項目相異，且長度等於該列 `prs_merged`。
- **省略**（整個鍵不存在，不寫 `null`、不寫部分清單、不補）：

| 情況 | 說明 |
|---|---|
| 缺 | 報告沒有 `prs` 或它不是陣列；已合併項沒有 `pr` |
| 空／錯 | 已合併項的 `pr` 不是字串，或整串不符 `mcqreport.names.TICKET_RE`（`""`、`#7`、`widgets#7`） |
| 重複 | 已合併項有兩個相同識別（不分大小寫） |
| 對不上 | `prs_merged` 不是整數（缺、`null`、布林），或不等於已合併項數 |

- 未合併項的內容不影響本欄。
- 省略時該列其他欄位、summary、flags 照舊。`build_table` 現在就會拒絕或失敗的輸入，行為不變。
- 讀取端看到沒有這個鍵，一律當「未知」（舊產出或來源給不出，兩者同樣處理）。

### 1.2 `mcq-task-arch-delta` `tickets[].prs[].id`

- 型別：字串。每一筆都有，不論 `status`（含 `fetch_failed`、`rebase_merged`、`no_artifact` 等）。
- 值取自任務快照的 PR `id`；該筆能進 `prs[]` 的條件是它與報告的已合併 `prs[].pr` 完全相同（`collect_arch_delta.py` 的 `build_arch_delta`），所以兩邊逐位元組一致。
- 整數 `pr` 保留不動；不同 repo 的同號 PR 以 `id` 分辨。
- **缺／錯**：不會發生省略。快照 `id` 格式錯（快照無效）或報告列了快照沒有的已合併 PR，現行就是 exit 2 `no_snapshot`，行為不變。
- **重複**：取得端（`taskquality fetch`）已按（repo 小寫、編號）去重，重複只可能來自被改過的快照。此時 `prs[]` 的筆數與數值照現行，`id` 照實寫出（不靜默去重，去重會改分數）；週表同一張單會省略 `merged_prs`。

### 1.3 兩邊的關係

arch-delta 與週表**出自同一批報告**（同一個 `runs/<n>/`）時：某票的列有 `merged_prs`，該票在 arch-delta 中的 `prs[].id` 集合與它相同（單上要求的「都在裡面」因此成立）。不同批不保證，讀取端要用前自行核對（#232 的 C-2 即是）。

## 2. 模組切割與介面

| 模組 | 改動 | 不做 |
|---|---|---|
| `src/mcqreport/table.py` | 新私有函式 `_merged_prs(prs, count) -> list[str] \| None`（純函式，`None`＝省略）；`_row` 在非 `None` 時加鍵 | 不加 summary 鍵、不加 md 欄、不加 stderr 訊息、不改 `_arch_index` |
| `src/mcqreport/names.py` | 不改；`table.py` 引用既有 `TICKET_RE` | 不新增第二條識別格式的正規式 |
| `src/mcqweekly/collect_arch_delta.py` | `build_arch_delta` 把 `pr["id"]` 併入該列結果；`_pr_out` 多輸出 `id` | 不改 `pr_guarded`／`_row`／`_unavailable` 簽名、不改排序、不改快取 |

依賴方向不變：`mcqweekly → mcqreport`；`mcqreport` 仍不 import `mcqweekly`、`taskquality`。`table.py → names.py` 是同套件內部引用，無環。命令列旗標、結束碼、錯誤代碼都不變。

## 3. schema 版本與舊讀取端

不升版。理由：只加鍵，既有鍵與語意不動（先例：#101、#156）；升版反而會讓現行讀取端整批拒收。

| 讀取端（本 repo） | 讀哪一種、怎麼檢查 | 新欄位的影響 | 舊檔（沒有新欄位） |
|---|---|---|---|
| `mcqreport/compare.py` `_check_table` | 週表；版本 ∈ {1, 2}；列只要求是物件 | 忽略 | 照常 |
| `mcqreport/arch_weekly.py` `load_task_table` | 週表；版本 ∈ {1, 2}；列只查缺鍵 | 忽略 | 照常 |
| `mcqweekly/collect_code.py`（`--task-table`） | 經上一列的讀取 | 忽略 | 照常 |
| `mcqreport/table.py` `_arch_index`（`--arch-delta`） | arch-delta；版本＝1；頂層鍵集合固定；不看 `prs[]` 內容 | 忽略 | 照常 |
| `mcqreport/skill_effect_cli.py` `load_arch_delta`＋`skill_effect.py` `_arch_rows` | arch-delta；查 kind、window、`tickets` 是陣列；列只取需要的鍵 | 忽略 | 照常 |

本 repo 之外：`docs/design-notes/156-task-score-arch.md` §1.1 記錄過一個週表下游讀取端「不拒未知鍵、只收版本 1 與 2」。那是當時的觀察，本單沒有重查。

既有 `--work` 目錄要拿到新欄位：重跑 `collect-arch-delta --offline` 與 `table` 即可，不需連網；已發佈的舊檔不回寫。

## 4. SOLID 與精簡

- SRP：`_merged_prs` 只回答「這一列給不給得出完整清單」。符合。
- OCP：只加鍵，讀取端不必改。符合。
- LSP：無繼承或替換關係。不適用。
- ISP：讀取端不被迫依賴新鍵。符合。
- DIP：依賴方向同 §2，報告合成端不依賴收集端。符合。

精簡：重用 `TICKET_RE`、快照 `id`、報告 `prs[]`。估實作約 20 行、測試約 100 行，另加範例重產與文件數行。

## 5. 風險與未決

| 項目 | 由誰決定 |
|---|---|
| `skill_effect` 仍用「票的 repo＋整數編號」組 PR 鍵（`_arch_key`），跨 repo 會接錯或報 `duplicate_pr`。有了 `id` 可以修，但會改它的結果，本單不做；建議另開單 | PM |
| 本 repo 外的週表讀取端未重查（§3） | PM |
| 週表會多出跨 repo 的 PR 名稱；`flags` 原本就列 PR 識別，敏感等級不變，存放位置規矩照舊 | 不需決定 |

## 6. 捨棄的方案

- **升版（週表 3／arch-delta 2）**：`compare`、`arch_weekly` 拒收 3，`table --arch-delta` 拒收 2；要同時改所有讀取端與下游順序，沒有換到任何東西。
- **給不出時寫 `merged_prs: null`**：單上要求不寫。
- **用清單長度改算 `prs_merged`**：會改既有數值。
- **把清單放進 `taskquality-report` 的 metrics**：改報告 schema，超出範圍；報告已有 `prs[]`。
- **週表拿 arch-delta `id` 核對，不符就拒收**：新增拒絕條件，舊輸入之外的行為改變；核對屬於要用它的讀取端。
- **清單另行排序**：報告已依（repo、編號）排序。

## 7. 介面契約

每條都要有一個在移除實作或寫錯時會紅的測試。「合併項」＝報告 `prs[]` 中 `state == "merged"`。

| 編號 | 輸入 → 輸出或錯誤 |
|---|---|
| C-1 | 合併項 A、B，另有未合併項 C，`prs_merged=2` → `merged_prs == [A, B]`（照報告順序、原字串），不含 C |
| C-2 | 沒有合併項、`prs_merged=0` → `merged_prs == []` |
| C-3 | 合併項 `acme/widgets#7` 與 `acme/gadgets#7`、`prs_merged=2` → 兩個都在清單 |
| C-4 | §1.1 省略表的每一種情況（含只差大小寫的重複、`prs_merged` 為布林 `true` 且一個合併項）→ 該列沒有 `merged_prs` 鍵，且其餘鍵值與 summary 不受影響 |
| C-5 | 任一既有範例輸入 → 輸出拿掉 `merged_prs` 後與改動前相同；md 位元組不變；週表 `schema_version` 仍是 2 |
| C-6 | `collect-arch-delta` 的任一票 → 每筆 `prs[]` 有 `id`，等於報告合併項的 `pr` 字串，`pr` 等於 `id` 的編號；取得失敗與 `rebase_merged` 的筆也一樣 |
| C-7 | 同一票合併 `acme/widgets#7` 與 `acme/gadgets#7` → 兩筆 `pr == 7`、`id` 不同 |
| C-8 | 任一既有輸入 → arch-delta 拿掉各筆 `id` 後與改動前相同；`schema_version` 仍是 1；gh 呼叫序列不變 |
| C-9 | 同一批 `collect` → `collect-arch-delta` → `table --arch-delta` → 每個有 `merged_prs` 的列，該票 `prs[].id` 集合等於 `merged_prs` |
| C-10 | 週表有無 `merged_prs` 各一份 → `compare`、`arch_weekly` 的 `--task-table` 都接受，且輸出相同 |
| C-11 | arch-delta 有無 `id` 各一份 → `table --arch-delta` 與 `skill-effect` 都接受，且輸出相同 |

## 8. 測試策略

- C-1～C-4：`build_table` 單元測試，手寫最小報告。
- C-5：更新 `docs/examples/weekly-table/` 的 `table.json`、`table-small.json`、`arch/table.json` 後由既有位元組測試釘住；另在 PR 描述附「拿掉 `merged_prs` 後與舊檔相同」的比對指令與結果。
- C-6～C-9：沿用 `tests/test_collect_arch_delta.py` 的假 gh 與工作目錄輔助函式。
- C-10、C-11：同一份合成輸入加與不加新鍵，比對讀取端輸出。`docs/examples/weekly-compare/` 與 `docs/examples/skill-effect/arch-delta.json` 維持沒有新欄位，作為舊檔案例。
- 全部合成資料（`acme/...`）；不需要真機。

## 9. PR 切分

**一個 PR**。兩個欄位的關係（C-9）要兩邊都在才能驗。

- `src/mcqreport/table.py`、`src/mcqweekly/collect_arch_delta.py`
- 測試（C-1～C-11）
- 範例：上列三份週表 JSON，以及 `docs/examples/weekly-table/arch/arch-delta.json`（各筆補 `id`）
- 文件：`docs/weekly-table.md` §1.2（`merged_prs` 與省略條件）、`docs/weekly-driver.md` 的 `collect-arch-delta` 一節（`prs[].id` 與同批前提）；版本與 README 變更紀錄照專案發版慣例，由 PM 定

## 10. 審查清單（給非作者審查者）

模組切割與依賴（§2）、介面與缺空錯重複（§1）、版本相容（§3，逐一對程式）、SOLID 與精簡（§4）、捨棄方案（§6）、風險（§5）、契約可測（§7、§8）。
