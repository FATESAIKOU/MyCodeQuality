# #234 週表與架構明細帶「已合併 PR 完整身分」欄位

狀態：架構師作者稿，依非作者審查與複審修訂（第 3 版），待再審。基線 `origin/main` `2d9c24f`。

## 0. 結論

- 週表 `rows[]` 加選填鍵 `merged_prs`；`mcq-task-arch-delta` 的 `tickets[].prs[]` 加鍵 `id`。
- **兩個 `schema_version` 都不升**（週表維持 2、arch-delta 維持 1）。
- 不新增收集、不新增 gh 呼叫、不改 `taskquality-report`。
- 一個實作 PR。

PM 已採用：

- P-1 不升版（§3）。
- P-2 識別相異以不分大小寫判定（GitHub 的 owner／repo 不分大小寫）。
- P-3 週表不拿 arch-delta 的 `id` 去核對 `merged_prs`，也不因此拒收（§6）。
- P-4 兩端用同一個合法域，不合格就不寫該識別；不新增拒收、不改結束碼；`state` 未知就省略清單。舊快照不合格識別的驗收例外見 issue #234「例外」一節：「每筆加 `id`」「都在 `merged_prs` 裡」只對合格識別適用。

## 1. 欄位語意

**完整識別**（兩端同一個合法域）：整串符合 `mcqreport.names.TICKET_RE` 的 `owner/repo#n`（編號 1～9 位、無前導零；repo 名無空白）。寫出時與任務報告 `prs[].pr` 逐位元組相同（不改大小寫、不重排版、不修正）。

快照的格式檢查比這個寬（`taskquality/formats.py` 的 `PR_ID_RE`：`#007`、`#0`、10 位編號、含空白的名稱都通過）。這類舊快照**現行不會被拒收**，本單也不拒收：只是不寫該識別（issue #234「例外」）。

### 1.1 `mcq-weekly-table` `rows[].merged_prs`

- 型別：字串陣列。該列報告 `prs[]` 中 `state == "merged"` 的 `pr`，順序照報告。
- 沒有已合併 PR 且 `prs_merged == 0` → `[]`。
- **寫出時保證**：項目相異，且長度等於該列 `prs_merged`。
- **省略**（整個鍵不存在，不寫 `null`、不寫部分清單、不補）：

| 情況 | 說明 |
|---|---|
| 缺 | 報告沒有 `prs` 或它不是陣列；已合併項沒有 `pr` |
| 狀態未知 | 任一項的 `state` 缺、`null`、非字串，或不是 `merged`／`open`／`closed_unmerged`（`score.py` 產出的三個值）：無法確知它是否已合併 |
| 空／錯 | 已合併項的 `pr` 不在合法域（非字串、`""`、`#7`、`widgets#7`、`acme/widgets#007`） |
| 重複 | 已合併項有兩個相同識別（不分大小寫） |
| 對不上 | `prs_merged` 不是整數（缺、`null`、布林），或不等於已合併項數 |

- 狀態確定是 `open` 或 `closed_unmerged` 的項，`pr` 等其他內容不影響本欄。
- 省略時該列其他欄位、summary、flags 照舊。`build_table` 現在就會拒絕或失敗的輸入，行為不變。
- 讀取端看到沒有這個鍵，一律當「未知」（舊產出或來源給不出，兩者同樣處理）。

### 1.2 `mcq-task-arch-delta` `tickets[].prs[].id`

- 型別：字串。快照 `id` 在合法域內的每一筆都有，不論 `status`（含 `fetch_failed`、`rebase_merged`、`no_artifact` 等）。
- 值取自任務快照的 PR `id`；該筆能進 `prs[]` 的條件是它與報告的已合併 `prs[].pr` 完全相同（`collect_arch_delta.py` 的 `build_arch_delta`），所以兩邊逐位元組一致。
- 整數 `pr` 保留不動；不同 repo 的同號 PR 以 `id` 分辨。
- **不在合法域**（issue #234「例外」）：該筆照現行輸出（列、數值、`status`、結束碼都不變），只是沒有 `id`；該列也沒有 `merged_prs`。
- 現行就會失敗的情況不變：快照無效，或報告列了快照沒有的已合併 PR → exit 2 `no_snapshot`；repo 名本身不合法而在取數時失敗的，照現行。
- **重複**：兩份輸出的來源不同。週表的清單來自**報告**；arch-delta 的列來自**目前的快照**（以報告的已合併識別過濾）。快照在工作目錄、報告發布後仍可能變動：
  - 報告本身有重複 → 週表省略 `merged_prs`；arch-delta 依快照的筆數輸出。
  - 報告只有一筆 A、快照後來多了一筆相同的 A → arch-delta 輸出兩筆 `id` 相同的列，數值重複計入（現行行為），週表仍是 `[A]`。**本設計不偵測、不阻止**；要阻止得新增拒收或改分數。取得端（`taskquality fetch`）按（repo 小寫、編號）去重，所以正常產出不會發生。用 `id` 的讀取端要自己拒收重複（#232 的 C-2 即是）。

### 1.3 兩邊的關係

arch-delta 與週表出自**同一批報告**（同一個 `runs/<n>/`），且某票的列有 `merged_prs` 時：該票的 `prs[]` 每一筆都有 `id`，`id` 的**集合**與 `merged_prs` 相同（單上要求的「都在裡面」因此成立）。筆數只在快照與報告一致時相同。不同批不保證，讀取端要用前自行核對。

## 2. 模組切割與介面

| 模組 | 改動 | 不做 |
|---|---|---|
| `src/mcqreport/table.py` | 新私有函式 `_merged_prs(prs, count) -> list[str] \| None`（純函式，`None`＝省略；含狀態與合法域判斷）；`_row` 在現有欄位算完後呼叫，非 `None` 才加鍵（既有失敗輸入照舊失敗） | 不加 summary 鍵、不加 md 欄、不加 stderr 訊息、不改 `_arch_index` |
| `src/mcqreport/names.py` | 不改；`table.py` 引用既有 `TICKET_RE` | 不新增第二條識別格式的正規式 |
| `src/mcqweekly/collect_arch_delta.py` | `build_arch_delta` 在 `pr["id"]` 符合 `TICKET_RE` 時併入該列結果；`_pr_out` 有 `id` 才輸出 | 不改 `pr_guarded`／`_row`／`_unavailable` 簽名、不改排序、不改快取 |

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

**回補舊週不是本單保證**，下一次正常收集自然帶新欄位。要回補時：

前提：快照有效、收集快取齊全、先前成功的 arch 收集留下的 API 回應與 artifact 快取齊全。

注意：`collect` 發佈新的 `runs/<m>/` 並把 `out.json` **切到這一輪**（舊輪目錄保留）；之後的 `collect-arch-delta`、`collect-pr-meta` 讀的都是它。不想動到現用的目前輪次，先把整個 `--work` 複製到另一個私有目錄，在複本上做。

1. `mcq-weekly collect --offline`，其餘參數同原來那次。
2. `mcq-weekly collect-arch-delta --offline`（同一個 `--work`，同一份 `--formula`），寫出 `runs/<m>/arch-delta.json`。缺快取時該 PR 記 `fetch_failed`、exit 3（仍寫檔）；exit 2 就停，不用殘留檔。
3. 這時 `runs/<m>/table.json` 有 `merged_prs`，但**沒有** `code_quality`（`collect` 建表不讀 arch-delta）。要帶架構欄位得再合成一次，寫到新的私有路徑（不覆蓋任何 `runs/` 內的檔與原表）：

   ```
   mcq-report table --reports <work>/runs/<m>/reports --from <UTC> --to <UTC> \
     --arch-delta <work>/runs/<m>/arch-delta.json [--population <原表用的那份>] \
     --out <回補目錄>/table.json --md <回補目錄>/table.md
   ```

4. 檢查各步結束碼，並比對：新表拿掉 `merged_prs`、頂層 `tool_version` 後，與原本帶架構欄位的表相同；新 arch-delta 拿掉 `id` 後與原檔相同。不同就不要當成同一份資料。

**單獨合成的表與 `collect` 的表不等價**：沒有 `failed_tickets`、`provisional_tickets`、`notes`；`incomplete` 為 `false`、`incomplete_reasons` 為空，即使該輪其實不完整；md 沒有不完整附註；沒給 `--population` 時 `closed_at` 全是 `null`。完整性要看同一輪的 `runs/<m>/table.json`，兩份一起保存。本單不改這點（現行 `--arch-delta` 本來就只能這樣合成）。

## 4. SOLID 與精簡

- SRP：`_merged_prs` 只回答「這一列給不給得出完整清單」。符合。
- OCP：只加鍵，讀取端不必改。符合。
- LSP：無繼承或替換關係。不適用。
- ISP：讀取端不被迫依賴新鍵。符合。
- DIP：依賴方向同 §2，報告合成端不依賴收集端。符合。

精簡：重用 `TICKET_RE`、快照 `id`、報告 `prs[]`。估實作約 25 行、測試約 160 行，另加範例重產、舊輸出固定檔與文件數行。

## 5. 風險與未決

| 項目 | 由誰決定 |
|---|---|
| `skill_effect` 仍用「票的 repo＋整數編號」組 PR 鍵（`_arch_key`），跨 repo 會接錯或報 `duplicate_pr`。有了 `id` 可以修，但會改它的結果，本單不做；建議另開單 | PM |
| 本 repo 外的週表讀取端未重查（§3） | PM |
| 快照在報告發布後被改出重複時，arch-delta 會重複列出且重複計分（§1.2）；現行行為，本單只讓它看得出來 | PM（要不要另開單） |
| 週表會多出跨 repo 的 PR 名稱；`flags` 原本就列 PR 識別，敏感等級不變，存放位置規矩照舊 | 不需決定 |

## 6. 捨棄的方案

- **升版（週表 3／arch-delta 2）**：`compare`、`arch_weekly` 拒收 3，`table --arch-delta` 拒收 2；要同時改所有讀取端與下游順序，沒有換到任何東西。
- **給不出時寫 `merged_prs: null`**：單上要求不寫。
- **用清單長度改算 `prs_merged`**：會改既有數值。
- **把清單放進 `taskquality-report` 的 metrics**：改報告 schema，超出範圍；報告已有 `prs[]`。
- **週表拿 arch-delta `id` 核對，不符就拒收**：新增拒絕條件，舊輸入之外的行為改變；核對屬於要用它的讀取端。
- **清單另行排序**：報告已依（repo、編號）排序。
- **收緊快照的 `PR_ID_RE`，或不合格就 exit 2**：會讓現在收得進的舊快照失敗（P-4）。
- **arch-delta 對快照去重**：改分數。

## 7. 介面契約

每條都要有一個在移除實作或寫錯時會紅的測試。「合併項」＝報告 `prs[]` 中 `state == "merged"`。

| 編號 | 輸入 → 輸出或錯誤 |
|---|---|
| C-1 | 合併項 A、B，另有 `open` 項 C 與 `closed_unmerged` 項 D，`prs_merged=2` → `merged_prs == [A, B]`（照報告順序、原字串） |
| C-2 | `prs` 為空陣列（或只有未合併項）、`prs_merged=0` → `merged_prs == []` |
| C-3 | 合併項 `acme/widgets#7` 與 `acme/gadgets#7`、`prs_merged=2` → 兩個都在清單 |
| C-4 | §1.1 省略表的每一種情況（含 `state` 缺／`null`／`"Merged"` 搭配 `prs_merged=0`、含空白的 repo 名、只差大小寫的重複、`prs_merged` 為布林 `true` 且一個合併項）→ 該列沒有 `merged_prs` 鍵，其餘鍵值與 summary 不受影響 |
| C-5 | 任一既有範例輸入 → 輸出拿掉 `merged_prs` 後與改動前相同；md 位元組不變；週表 `schema_version` 仍是 2 |
| C-6 | `collect-arch-delta`，快照識別在合法域 → `prs[]` 筆數不變、每筆 `id` 等於報告合併項的 `pr` 字串、`pr` 等於 `id` 的編號；`rebase_merged` 與 `fetch_failed` 的筆也一樣 |
| C-7 | 同一票合併 `acme/widgets#7` 與 `acme/gadgets#7` → 剛好兩筆，`pr == 7`，`id` 分別是這兩個字串 |
| C-8 | 任一既有輸入 → arch-delta 拿掉各筆 `id` 後與改動前相同；`schema_version` 仍是 1；gh 呼叫序列不變 |
| C-9 | 同一批 `collect` → `collect-arch-delta` → `table --arch-delta` → 每個有 `merged_prs` 的列，該票每筆都有 `id` 且 `id` 集合等於 `merged_prs` |
| C-10 | 週表有無 `merged_prs` 各一份 → `compare`、`arch_weekly` 的 `--task-table` 都接受，且輸出相同 |
| C-11 | arch-delta 有無 `id` 各一份 → `table --arch-delta` 與 `skill-effect` 都接受，且輸出相同 |
| C-12 | 快照合併 PR 的識別為 `acme/widgets#007`、`#0`、10 位編號（各一例，另一例 9 位編號為合法）→ 不合格者該筆在 `prs[]` 但沒有 `id`、週表該列沒有 `merged_prs`；9 位者兩邊都有；結束碼與其他欄位同改動前 |
| C-13 | 報告發布後快照多加一筆相同的已合併 PR → arch-delta 兩筆 `id` 相同、週表清單一筆、結束碼同改動前 |
| C-14 | 刪掉 arch API 快取後 `collect-arch-delta --offline` → 該筆 `status == "fetch_failed"`、仍有 `id`、exit 3 |
| C-15 | 線上跑過 `collect` → `collect-arch-delta` → `table --arch-delta` 的 `--work`，依 §3 回補步驟重跑 → gh 零呼叫；新表同時有 `merged_prs` 與 `code_quality`；拿掉 `merged_prs`、`tool_version` 後與原本帶架構欄位的表相同；舊輪的檔位元組不變，`out.json` 指向新輪 |

## 8. 測試策略

- C-1～C-4：`build_table` 單元測試，手寫最小報告。每個省略案例先確認改動前的 `build_table` 能處理它；改動前就失敗的輸入另外斷言行為不變，不算省略案例。
- C-5、C-8：改動前（基線 commit）的週表範例、一次固定假 gh 收集的 arch-delta 輸出與 gh argv 序列，存成 `tests/` 下的固定檔；測試自動剝掉新欄位後比對（週表另忽略頂層 `tool_version`）。`docs/examples/weekly-table/` 的三份週表 JSON 重產後由既有位元組測試釘住。
- C-6、C-7、C-12～C-15：沿用 `tests/test_collect_arch_delta.py` 的假 gh 與工作目錄輔助函式。先斷言 `prs[]` 的精確筆數，再逐筆比字串，不寫只有全稱量詞的斷言。
- C-9：先斷言測資裡有「有鍵、非空、跨 repo 同號」的列與對應的 arch 票，另有一個空清單的列，再比集合。
- C-10、C-11：同一份合成輸入加與不加新鍵，比對讀取端輸出。`docs/examples/weekly-compare/` 與 `docs/examples/skill-effect/arch-delta.json` 維持沒有新欄位，作為舊檔案例。
- 全部合成資料（`acme/...`）；不需要真機。

## 9. PR 切分

**一個 PR**。兩個欄位的關係（C-9）要兩邊都在才能驗。

- `src/mcqreport/table.py`、`src/mcqweekly/collect_arch_delta.py`
- 測試（C-1～C-15）與舊輸出固定檔
- 範例：上列三份週表 JSON，以及 `docs/examples/weekly-table/arch/arch-delta.json`（各筆補 `id`）
- 文件：`docs/weekly-table.md` §1.2（`merged_prs` 與省略條件）、`docs/weekly-driver.md` 的 `collect-arch-delta` 一節（`prs[].id`、同批前提、§3 的回補步驟與限制）；版本與 README 變更紀錄照專案發版慣例，由 PM 定

## 10. 審查清單（給非作者審查者）

模組切割與依賴（§2）、介面與缺空錯重複（§1）、版本相容（§3，逐一對程式）、SOLID 與精簡（§4）、捨棄方案（§6）、風險（§5）、契約可測（§7、§8）。
