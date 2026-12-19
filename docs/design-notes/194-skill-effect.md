# #194 最小完整改動技能的效果量測：設計

- 作者：Claude Haiku 5.5（`claude-haiku-5-5`）
- 狀態：已核准（架構師複審 #194，2026-12-19）；D4（累積窗）PMO 已確認。
- 依據：`FATESAIKOU/MyCodeQuality#194`（單本文）；格式與契約寫法照 [156 任務品質的程式碼分數](156-task-score-arch.md)。
- 公開文件：範例全部合成；下游只用「下游」稱呼；worker 只用邏輯編號（例如 `w1`），不寫機器位址、不寫私有名稱。

## 0. 結論（先講）

1. **資料今天能算的有兩類**：
   - PR 層的程式碼品質分量：`arch-delta.json` 逐 PR 的 `arch_delta` 與 `legacy_delta`（`src/mcqweekly/collect_arch_delta.py` 的 `_pr_out`，`:310-320`）。
   - PR 層的「審查一次過」「CI 首綠」：`taskquality-report` 逐 PR 的 `first_review_pass`、`ci_first_green`（`src/taskquality/score.py:255-283`、`:330-349`）。
   - 票層的合成 `delta` **不用於本指標**（見 §3、§1.3 第 7 點）。
2. **缺口**：diff 行數（`additions`／`deletions`）今天不在任何輸出裡（`src/taskquality/fetch.py:797-811` 的 PR 物件沒有存）。改由旁路 artifact `mcq-task-pr-meta`（§2.2）補。**本設計不改 snapshot 與 taskquality-report**，因此 156 的 `taskquality-report` 位元組不變這個前提仍成立。
3. **第一次讀數不等 `collect-pr-meta`**：`mcq-report skill-effect` 只認 `mcq-task-pr-meta` 的格式，不管來源；第一次讀數的 pr-meta 由 PM 以一次性 `gh` 產生（§10）。
4. **歸屬**：PR 的 `owner/repo` → worker（私有對照表）→ 該 PR 合併時刻相對該 worker 的切點，決定「有技能」或「無技能」；共用 repo 只計數。
5. **輸出**：既有子命令升級後的 `mcq-report skill-effect`，輸出獨立的 `mcq-skill-effect` JSON 與 Markdown；**不併入週表，不動 `mcq-weekly-table` 與 `compare` 的任何位元組**。**主要比較是同一 worker（＝單台 repo）切點前後**；跨 repo 的 `with`／`without` 降為參考（PMO 裁定）。
6. **樣本**：沿用 `mcqreport.table` 的 `SAMPLE_MIN = 20`，不足就標示、不出中位數；只報數與 n，**不做顯著性、不寫「有效／無效」的結論**。
7. **窗口**：建議累積窗，單週只作週報附錄（D4，PMO 12-19 已確認）。

## 1. PR → worker／時刻歸屬

### 1.1 現有欄位盤點

| 需要的資訊 | 現有位置 | 狀態 |
|---|---|---|
| PR 編號、狀態、合併時刻 | `taskquality-report` `prs[]`：`pr`（字串 `owner/repo#N`）、`state`、`merged_at`、`created_at` | 有 |
| 合併 commit | snapshot `prs[].merge_commit_sha` | 有（snapshot，非 report） |
| PR repo | `taskquality-report` 的 `pr` 字串中的 `owner/repo` | 有 |
| diff 行數 | 無。`pulls/<n>` 回應有 `additions`／`deletions`，沒存 | **缺** |
| base sha | 無（156 §1.2：靠合併 commit 的第一親） | 有替代（`merge_commit_sha` 的第一親） |
| 票的標籤 | snapshot `ticket_labels` | 有，但是票層，不是 PR 層 |

`fetch.py:797-811` 的 PR 物件實際鍵為：`id`、`title`、`body`、`state`、`draft`、`created_at`、`merged_at`、`closed_at`、`head_sha`、`merge_commit_sha`、`comments`、`reviews`、`ci_runs`。沒有 diff 行數。

**結論**：現有 PR 鍵已有 repo，可用私有 roster 歸屬；diff 行數仍須旁路補充。

### 1.2 歸屬鍵：PR 的 repo

- 歸屬鍵為 PR 字串的 `owner/repo`，比較前轉小寫。所有 worker 共用帳號開 PR，作者身分無法區分 worker。
- 單一 worker 的 repo 歸屬該 worker；共用 repo 計入 `shared`，不分台；不在 roster 的 repo 計入 `unattributed`（C-2）。
- 新 artifact `mcq-task-pr-meta`（§2.2）由 `collect-pr-meta` 對每個 PR 呼叫一次 `GET /repos/{o}/{r}/pulls/{n}`，取 `additions`、`deletions`、`base.sha`，不改 snapshot 或 taskquality-report。
- 不用票層歸屬：一張票可能跨多台 worker。

### 1.3 跨 artifact 的 PR 接合契約

三個來源的 PR 鍵型別不同，必須寫成契約：

- `arch-delta.json` 的 `tickets[].prs[].pr`：**整數**（`collect_arch_delta.py` 的 `_row`，`pr: int`，`:111`）。
- `taskquality-report` 的 `prs[].pr` 與 `mcq-task-pr-meta` 的 `prs[].pr`：**字串 `owner/repo#N`**（`src/taskquality/formats.py` 的 `parse_pr_id`）。

接合規則（C-17）：

1. **母體**＝window 內的票（與 `collect-arch-delta` 同一組 `tickets`）之 **merged** PR，以 taskquality-report 的 `pr` 字串為鍵的集合（§4.1）。
2. **正規化**：比較前，三個來源的字串鍵一律把 `owner/repo` 部分轉成小寫。理由：與 `ticket_key`（`src/mcqweekly/shared.py:52-54`）同口徑；`parse_pr_id`（`src/taskquality/formats.py:104-111`）本身不轉大小寫，若不正規化，大小寫不同會變成 `unjoined`。arch-delta 的 PR 鍵＝所屬票的 `owner/repo`（取自票的 `ticket` 字串）＋ `#` ＋ 整數 `pr`。正規化後的字串與母體的字串**完全相等**，且 arch 列來自該 PR 的勝出票，才接上。載入 report 時以票鍵小寫判重，重複則回報固定標籤 `duplicate_ticket`。
3. **對不上**：arch-delta 列的 PR 鍵不在母體，或鍵在母體但列來自非勝出票且該票 report 沒有此 merged PR → 不接合、計入 `summary.unjoined_prs`。例如 report `acme/a#1` 含 `acme/b#7`，report `acme/b#2` 不含此 PR，而後者 arch 有整數 7，則該列計入一次。
4. **反方向**：母體的 merged PR 在 arch-delta 沒有列（例如該列被略過）→ 該 PR 的 `arch_delta` 與 `legacy_delta` 為 `null`，原因 `no_arch_row`，計入 `null_by_reason`，不靜默少算。
5. **pr-meta 的鍵集合必須恰好等於母體的鍵集合**；不等 → exit 2 `population_mismatch`（不猜）。
6. **同一個正規化字串鍵出現在多張票** → 只取票鍵小寫後字典序最小的票之 report PR 列及 arch-delta 列，其餘 report 的該 merged PR 出現次數計入 `duplicate_prs`；這些被忽略票中對應的 arch 列也忽略，不計入 `unjoined_prs`。**同一張票的 arch-delta 列中，整數 `pr` 重複**（可能是同票內不同 repo 的同號 PR；arch-delta 只留整數，無法分辨）→ exit 2 `duplicate_pr`。
7. 票層合成 `delta` 不用於本指標：它只對整張票有定義，且合成公式（156 §5.3）已凍結，本設計不新增逐 PR 的合成。

### 1.4 對照表（私有，不進 repo）

- 由 PM 提供，放 PM 指定的工作目錄，不進 repo、不進公開輸出。
- 格式（schema，私有檔內容由 PM 填；範例均為合成）：

```json
{
  "schema": "mcq-worker-roster-v2",
  "workers": {
    "w1": {"repos": ["acme/repo-a"]},
    "w2": {"repos": ["acme/repo-b"]}
  },
  "shared_repos": ["acme/repo-shared"]
}
```

- 驗證次序：先驗頂層物件、schema 必須為 `mcq-worker-roster-v2`、`workers` 為物件；v1 或其他 schema、非物件、空 worker 編號、worker 值非物件、缺 `repos` 或清單型別不符，均 exit 2 `roster_bad_shape`。`workers` 可以是空物件；`repos` 可以是空清單，省略 `shared_repos` 等同空清單。worker 編號必須符合 `^w[0-9]+$`（邏輯編號，不得含 repo 名或其他私有名稱）；不符合者 exit 2 `roster_bad_shape`，錯誤訊息只寫固定標籤、不回顯該鍵。測試涵蓋合法編號、以 `owner/repo` 當鍵的惡意輸入（輸出與 stderr 皆不得出現該字串）。切點檔的 worker 編號同樣驗證。
- 每個 repo 必須是字串且符合 `owner/repo`：恰有一個 `/`，兩側均非空，且每側只含 ASCII 英數、`.`、`_`、`-`；不接受空白或其他字元。先完整驗證形狀，接著將 repo 轉小寫，再偵測衝突；接受大寫。非字串或格式不符 → exit 2 `roster_bad_shape`。
- 每個正規化 repo 只能出現一次，包括同一清單、跨 worker、worker 與 shared、shared 自身重複；重複 → exit 2 `roster_conflict`。衝突個數是重複的相異正規化 repo 數，非額外出現次數；涉及 worker 集合為所有含衝突 repo 的 worker，排序輸出，shared-only 時為空集合。固定格式 `roster_conflict workers=[...] count=N`，不輸出 repo。
- 歸屬規則：roster 由 PM 提供；列為單一 worker 的前置條件是該 repo 在量測窗 `--from..--to`（兩端均含）內歸屬沒有變動。只要窗內發生轉派（包含恰在窗邊界，或母體 PR 僅在轉派單側），PM 必須將該 repo 列入 `shared_repos`。即使母體 PR 的合併時刻在窗外，仍依此 roster 歸組。reader 無法自行驗證歷史，不檢查此條件；不做有效期間建模。
- 公開範例 `docs/examples/skill-effect/roster-synthetic.json` 的 repo 名全為合成。輸出只用 worker 邏輯編號，不含 roster 的 repo 名（C-14）。

## 2. 切點與輸入格式

### 2.1 切點檔（per-worker 重建時刻）

- 私有檔，PM 提供，格式：

```json
{
  "schema": "mcq-skill-cutover-v1",
  "workers": {
    "w1": {"skill_from": "2026-11-20T03:00:00Z"},
    "w2": {"skill_from": null}
  }
}
```

- `skill_from` 為 UTC 時刻，格式 `YYYY-MM-DDTHH:MM:SSZ`（與 `--from`／`--to` 相同，C-15）；`null` ＝ 該 worker 一直沒有技能（對照組）。
- 切點檔與 roster **分兩份**（v1 不支援合併檔，兩者 `schema` 不同），理由：不同量測窗的 roster 可能隨 repo 分配變動，窗內仍須遵守 §1.4；切點只隨重建變動。
- 機器位址不進切點檔：只用邏輯編號，對應關係由 PM 在工作目錄裡保存。

### 2.2 新輸入：`mcq-task-pr-meta`（旁路，新）

```json
{
  "kind": "mcq-task-pr-meta",
  "schema_version": 2,
  "window": {"from": "…Z", "to": "…Z"},
  "prs": [
    {"pr": "acme/repo-a#12", "additions": 10, "deletions": 3, "base_sha": "…"}
  ]
}
```

- 每個 PR 的鍵：`pr`（字串，與 §1.3 同格式）、`additions`、`deletions`（取不到 → `null`）、`base_sha`（取不到 → `null`）；頂層與每 PR 的鍵集合固定（C-1a、C-1b）。
- **本檔屬私有輸入**：PR repo 名與 roster 結合仍是私有資訊，與 roster、切點檔同樣受 §2.3 的守衛（C-13）。舊 schema_version 1 拒絕，回報 `pr_meta_bad_shape`。
- `collect-pr-meta` 的旗標與 `--work` 語意見 §6 C-12。

### 2.3 讀取方式與守衛

- `mcq-report skill-effect` 讀：taskquality-report 目錄（每票一份，`schema_version` 2）、`arch-delta.json`、`mcq-task-pr-meta`、roster、切點檔。
- 所有檔以 `--from`／`--to` 對齊 window；window 不一致 → exit 2（C-11）。
- **私有路徑守衛**：roster、切點檔、pr-meta，以及 `--out`、`--md`，一律走 `mcqreport.private_path.private_location`（`src/mcqreport/private_path.py`），錯誤碼沿用 `private_in_repo`，exit 2。判斷方式是「路徑或任一祖先有 `.git`」，因此也涵蓋 worktree 與子目錄；不另寫第二套守衛。`cli.py:28` 已在使用它。

## 3. 指標：來源、公式、缺值

| 指標 | 來源 | 每 PR 值 | 公式（對母體的 merged PR） | 缺值處理 |
|---|---|---|---|---|
| 程式碼品質 `arch_delta` | `arch-delta.json` 逐 PR `arch_delta` | 數值或 `null` | 中位數與 n（§4.2） | `null` 不進分布，計入 `null_by_reason`（沿用 156 §2.3 分類；無列者為 `no_arch_row`） |
| 程式碼品質 `legacy_delta` | `arch-delta.json` 逐 PR `legacy_delta` | 同上 | 同上 | 同上 |
| diff 行數 | `mcq-task-pr-meta` 的 `additions + deletions` | 整數或 `null` | 中位數與 n | 任一為 `null` → 該 PR `null` |
| 審查一次過率 | `taskquality-report` `prs[].first_review_pass` | `true`／`false`／`null` | `num`＝`true` 數，`den`＝非 `null` 數 | `null` 計入 `null_by_reason`，不當 `false` |
| CI 首綠率 | `taskquality-report` `prs[].ci_first_green` | `true`／`false`／`null` | `num`＝`true` 數，`den`＝非 `null` 數 | 同上 |

- **`den` 的口徑**：審查一次過的 `den` 只含母體中 `first_review_pass` 非 `null` 的 PR（即 `verdicts ≠ 0` 且結論可辨識；§3.1），不是整個母體。CI 首綠同理，只含 `ci_first_green` 非 `null` 的 PR。
- **不輸出合成 Δ**：`arch_delta` 與 `legacy_delta` 各自報中位數與 n，不做合成。
- 票層 `delta` 不進本表（§1.3 第 7 點）。

### 3.1 精確定義（以現有程式為準）

- **審查一次過**（逐 PR，`src/taskquality/score.py:255-283`）：該 PR 的審查結論序列 `V` 的第一筆 `V[0]`；`pass` → `true`；`fail` → `false`；無法辨識 → `null`（`unrecognized_verdict`）；沒有任何結論 → 逐 PR 為 `null`（`no_verdict`，`score.py:266-270`）。
- **票層的候選集合**（`score.py:403`）只計 `verdicts ≠ 0` 的 merged PR。逐 PR 的 `verdicts == 0` 之 PR，其 `first_review_pass` 為 `null`。
- **CI 首綠**（逐 PR，`score.py:330-349`）：取該 PR `ci_runs` 中 `run_attempt == 1`、且 `workflow` 屬 `ci_workflows`（若有設定）的 run，依 `created_at` 排序；取**第一個 `head_sha`** 的所有 run：全部 `completed` 且 `conclusion ∈ ci_green_conclusions` → `true`；任一 `completed` 且非綠 → `false`；其他（仍在跑）→ `null`（`ci_incomplete`）；沒有 run → `null`（`no_ci_runs`）。
- **「首綠」不是「第一次綠」**：只看第一個 head 的 attempt 1，不看後續重跑。與 taskquality 現行定義一致，本設計不改寫。
- **兩層的 null 處理差異（刻意）**：
  - 票層審查一次過（`score.py:412`）：候選中**任一** PR 為 `null` → 整票比率為 `null`。
  - 票層 CI 首綠（`score.py:487`）：任一 merged PR 為 `ci_incomplete` → 整票為 `null`；否則只計非 `null` 的 PR（`score.py:492-500`）。
  - 本設計的逐 PR 統計較寬鬆：`null` 只進 `null_by_reason`，其餘 PR 照算。這是刻意的，對帳規則見 C-5。
- **設定必須由 taskquality 報告的 `config_digest` 鎖定**：`ci_workflows`、`ci_green_conclusions` 由 taskquality 設定決定，本設計不另新增設定輸入，也不記這兩個值（taskquality-report 頂層沒有它們，`score.py:758-777`）。各票的 `config_digest` 必須存在且為非空字串（缺／空／非字串 → exit 2 `config_mismatch`），**不要求相同**：各 repo 有自己的 CI 設定，digest 本來就不同，歸屬鍵是 repo，with／without 必然帶不同 digest（PM 裁定，見 §5.2 修訂）。主要比較改為同 repo（同 worker）切點前後；同一 worker 窗內 digest 若超過一種，該 worker 標 `config_changed` 並不進主要比較（C-7、C-9）。

### 3.2 不能算的情形

- `--pr-meta` 是 reader 必填輸入；缺檔即失敗，不產生 reader 報告。在檔案備妥前，人工報告只能註明 diff 行數「未算（待 `mcq-task-pr-meta`）」，不得填 0。
- `arch_delta`、`legacy_delta` 的 `null` 原因以 156 §2.3 的分類為準（結構性／暫時性），本表只沿用，不重定義。

## 4. 比較法

### 4.1 母體、分組

**母體**：window 內的票（與 `collect-arch-delta` 同一組 `tickets`）的 **merged PR**。**不另以 `merged_at` 再過濾**。

- 理由：`mcq-report table` 的 window 是票層（`build_table(reports, window, closed_at=…)`，依票的關閉時間分週）。若母體再以 PR 的 `merged_at` 過濾，pr-meta 與 arch-delta 的 PR 集合會對不上（§1.3 第 5 點）。
- 跨週後果：
  - 合併於 window 外、但票在 window 內關閉的 PR → 仍計入此 window。
  - 合併於 window 內、但票在 window 外關閉的 PR → 不計入。
  - 每個 PR 的 `with`／`without` 歸組仍依它自己的 `merged_at` 與切點（C-3），不依 window。
  - 累積窗（D4 建議）下，這兩種偏差只落在窗邊界的票，且每張票只計一次。

每個已歸屬的 merged PR，依 `merged_at` 與其 worker 的 `skill_from` 分成：

- `with`：`skill_from` 非 `null` 且 `merged_at ≥ skill_from`（重建後，有技能）。
- `without`：其餘歸屬的 PR，即重建前（`merged_at < skill_from`）**或** `skill_from` 為 `null` 的 worker。
- `shared`：PR 的 repo 在 `shared_repos`（不計入任一組，只計數）。輸出形狀為 `{"n": k}`，**不算比率**。
- `unattributed`：PR 的 repo 不在 roster（不計入任一組，只計數）。輸出形狀為 `{"n": k}`，**不算比率**（§5.2）。
- `unjoined_prs` 是母體外的 arch-delta 列，加上來自非勝出票且其 report 未列該 merged PR 的 arch 列數；母體內缺 arch 列的 PR 仍按 repo 和切點分組，兩個架構指標記 `no_arch_row`。

`with` 與 `without` 為整體分組比較，跨 repo、含設定差異，**只作參考**。主要比較是同一 worker（同一 repo、同一套 CI 設定）切點前後的指標，輸出在 §5.2 的 `workers.<w>`；窗內該 worker 的 config_digest 若超過一種（`config_changed: true`），前後指標不輸出、不計入主要比較。

### 4.2 報數

每組及各指標的完整鍵與缺值位置以 §5.2 為準；指標 `n` 是非 null 的 PR 數。

- **比率**（審查一次過、CI 首綠）：`{n, num, den, null_rows, sample_sufficient}`，以 `table.py` 的 `_summarize_ratio`（`:174-183`）為基礎並增加 `n`（等於 `den`）。**`sample_sufficient` 是 `den ≥ SAMPLE_MIN`**（`table.py:182`），沿用 table 的 `den` 口徑；此 schema 的 `n = den`，兩者判定等價。
- **數值**（`arch_delta`、`legacy_delta`、diff 行數）：`{n, median, p90, sample_sufficient}`，中位數與 p90 用 nearest-rank，與 `_summarize_dist`（`table.py:193-203`）同形；`sample_sufficient` 為 `false` 時 `median`、`p90` 為 `null`。

### 4.3 樣本不足與不做的事

- `SAMPLE_MIN = 20`：**直接從 `mcqreport.table` 匯入同一個常數**（同套件內），不另定一份，避免漂移（C-6）。
- 樣本不足的組：照常列出 `n` 與 `num/den`，但 `sample_sufficient: false`，且 Markdown 標註「樣本不足」。
- **不做**：顯著性檢定、信賴區間、p 值、「有效／無效」字樣。輸出的鍵集合為白名單，完全相等（C-9）。
- 「兩組差」：不輸出。讀者看兩組的數與 n 自己比；這是刻意的，因為 v1 的 n 很可能不夠。

### 4.4 混淆與限制（要寫進報告）

- 不調整票的規模或類型：某週若 `with` 組多半是小票，數字會偏。v1 不做調整，只在 Markdown 註明。
- 時間、模型、任務與審查者也可能改變；整體組間差異只能描述，不能歸因給技能。

### 4.5 限制

- 共用 repo 的 PR 無法歸屬到單台，`with`／`without` 比較只含單台 repo 的 PR；`shared` 只計數。樣本量不足時照實寫「本期不足判讀」。
- 未來若 PR 本文或分支名帶有 worker 編號，可另行設計並升級 roster v3。

## 5. 輸出形狀與子命令

### 5.1 子命令

```
mcq-report skill-effect --reports <dir> --arch-delta <file> --pr-meta <file> --roster <file> --cutover <file> --from <UTC> --to <UTC> --out <json> [--md <md>]
```

- **獨立子命令**，不併入 `mcq-report table`。`mcq-weekly-table` 與 `mcq-report compare` 的位元組、指標清單與 `schema_version` 都不變（194 C-8）。
- roster、切點檔、pr-meta、`--out`、`--md` 經 `private_location` 守衛，位於 git worktree 之內 → exit 2 `private_in_repo`（C-13）。

### 5.2 JSON 輸出（`mcq-skill-effect`，`schema_version` 2）

此格式尚未對外發佈；新增 `duplicate_prs`、C-7 改為計數 digest、`workers` 加入主要比較，都是同版修正，schema_version 保持 2（PM 裁定）。以下每層均為完全相等的鍵集合，動態鍵只限指定項目；v1 輸出缺少 `shared`，與 v2 不相容。消費者須依 `schema_version` 選擇解析器並升級後再讀 v2，不可把 v2 當 v1。

- 頂層：`{kind, schema_version, window, formula, groups, workers, summary}`；`kind` 固定 `mcq-skill-effect`，版本為整數 2。
- `window`：`{from, to}`；`formula`：`{config_digest_count, sample_min}`；`config_digest_count` 是窗內相異 `config_digest` 的個數（整數；不輸出 digest 本身，也不記 CI 設定）。
- `groups`：`{with, without, shared, unattributed}`。`shared` 與 `unattributed` 各為 `{n}`；只計數禁止輸出各自組內指標與比率，但不排除其缺值進入全母體 summary。
- `with`、`without` 各為 `{n, null_by_reason, first_review_pass, ci_first_green, arch_delta, legacy_delta, diff_lines}`；組的 `n` 是組內全部 PR 數。
- 兩個比率指標各為 `{n, num, den, null_rows, sample_sufficient}`，`n = den`，`null_rows = 組的 n - den`。三個數值指標各為 `{n, median, p90, sample_sufficient}`，`n` 是非 null 的數目。
- 每組的 `null_by_reason` 及 `summary.null_by_reason` 均為以五個指標名稱為鍵的物件；每個指標值是 `{原因: 個數}` 的動態計數物件，無缺值時為 `{}`。組內每指標原因個數總和等於組 `n` 減該指標 `n`；summary 包含母體四組（含 shared、unattributed）的缺值。例如母體只有一筆 shared PR，`additions: null`、`deletions: 3`，則 `groups.shared = {"n": 1}`，`summary.null_by_reason.diff_lines = {"pr_meta_null": 1}`；shared 不輸出組內 diff 指標或比率。測試須驗證此計數及 shared 的鍵集合。
- `workers` 是 worker 邏輯編號到物件的映射，不輸出 repo 名。三種形狀：(a) 無切點（`skill_from: null`）→ `{skill_from, n_with, n_without}`；(b) 有切點、窗內 config_digest 只有一種 → 另加 `config_changed: false`、`with`、`without`，兩者各為與 `groups.with` 同形的 `{n, null_by_reason, first_review_pass, ci_first_green, arch_delta, legacy_delta, diff_lines}`；(c) 有切點、窗內 config_digest 超過一種 → `config_changed: true`，不輸出 `with`／`without`（標出來，不計入主要比較）。`n_with`、`n_without` 三種都有。
- `summary`：`{merged_prs, with_n, without_n, shared_n, unattributed_n, unjoined_prs, duplicate_prs, null_by_reason}`；`duplicate_prs` 永遠輸出，為忽略的重複 merged PR 出現次數。去重前 merged PR 出現次數 = `merged_prs + duplicate_prs`。恆等式 `merged_prs = with_n + without_n + shared_n + unattributed_n`；`unjoined_prs` 包含母體外 arch 列及非勝出票且其 report 未列該 merged PR 的 arch 列，不加入此和式。排除被忽略票的同一 merged PR 對應 arch 列後，arch 列數 = 接上勝出票母體的 arch 列數 + `unjoined_prs`；母體數 = 接上 arch 的母體 PR 數 + 缺 arch 列的母體 PR 數。

### 5.3 Markdown

- 先列「主要比較（同 repo 切點前後）」：每個有切點且 `config_changed: false` 的 worker 一組兩列（`W 切點前（without）`、`W 切點後（with）`）；`config_changed: true` 的 worker 只列一句「窗內 config_digest 有變動，前後指標不計入主要比較」。再列「參考（跨 repo 合計）」，段下固定寫「跨 repo 合計含設定差異，僅供參考。」，列＝`with`／`without`。每格寫 `num/den`（比率）或 `median (n=…)`（數值）；`sample_sufficient: false` 的格子標「樣本不足」。限制段加一句「各 repo 的 CI／評分設定可能不同（見 config_digest_count），組間差異含設定差異。」
- 列出 shared、unattributed 與母體外 arch 列數，說明只比較可歸屬的整體組別、未提供每 worker 指標及 §4.4 的限制。最後一段固定寫：「本表只報數與 n，不做顯著性判斷。」

### 5.4 確定性

- 鍵排序；陣列依 `pr` 字典序；不含生成時間（window 只來自 `--from`／`--to`）；浮點數固定小數位（與 table 的 `CODE_QUALITY_SUM_PLACES` 同一套做法）。
- 同輸入位元組相同（C-10）。

## 6. 契約清單

- **C-1a**（v2 升級起，讀取端）：`mcq-report skill-effect` 讀 pr-meta 時，頂層與每 PR 的鍵集合必須**完全相等**於 §2.2 白名單；缺鍵、多鍵或 schema_version 不是 2（包括舊版 1）→ exit 2 `pr_meta_bad_shape`。取不到的值為 `null`，是合法值，不算格式錯誤。這是第一次讀數（手動產出的檔）的唯一把關。*改壞例*：讀取端不檢查鍵集合 → 「手動檔缺 `deletions` → exit 2」測試轉紅；接受 schema_version 1 → 舊版拒絕測試轉紅；把 `null` 值當錯誤拒絕 → 「`null` 合法」測試轉紅。
- **C-1b**（PR-3 起，寫出端）：`collect-pr-meta` 寫出的檔，schema_version 為 2，頂層與每 PR 的鍵集合完全相等於 §2.2 白名單；取不到的欄位為 `null`，不省略。*改壞例*：寫出時省略 `deletions` 鍵 → 鍵集合測試轉紅。
- **C-2**：依 §1.4 次序驗證、正規化及計數衝突，錯誤格式固定；轉派 repo 在整個量測期間列 shared。不在 roster 的計 `unattributed`。測試涵蓋同清單、跨 worker、worker/shared、shared 自身重複（空 worker 集合）、多次重複只計一個衝突、大小寫、非字串、空 worker、缺 `repos`、v1 拒絕、shared 缺省、空清單、未歸屬及切點缺失；測試 PM 已列 shared 的轉派 repo：包含窗邊界轉派、只有轉派單側 PR，以及母體 PR 合併於窗外，均只進 shared；reader 不驗證轉派歷史。*改壞例*：取第一個符合項 → 重複拒絕測試轉紅；把 roster 已列 shared 的 repo 歸入 worker → shared 測試轉紅。

- **C-3**：分組只看 `merged_at` 與 `skill_from`：`merged_at ≥ skill_from` → `with`，否則 `without`（母體只含 merged PR，故沒有未合併的組）。 切點檔沒有列出某個歸屬到的 worker → exit 2 `cutover_missing`，不以「無切點」當 `without`。*改壞例*：改用 `created_at` 分組 → 邊界測試（建立於切點前、合併於切點後）轉紅。
- **C-4**：比率只算非 `null` 的 PR；`null` 進 `null_by_reason`，不進 `num` 也不進 `den`。*改壞例*：把 `null` 當 `false` → 「null 不進分母」測試轉紅。
- **C-5**（對帳）：對每張票，若**票層比率非 `null`**，則該票的逐 PR 值加總必須等於票層 `{num, den}`。子集合：審查一次過＝該票 merged 且 `verdicts ≠ 0` 的 PR；CI 首綠＝該票 merged 且 `ci_first_green` 非 `null` 的 PR。票層比率為 `null` 的票不比對（只看非 `null` 的票）。兩層 null 處理差異見 §3.1，屬刻意。（逐 PR 加總）不符 → exit 2 `reconcile_mismatch`，不猜。*改壞例*：CI 首綠對帳不排除票層為 `null`（`ci_incomplete`）的票 → 含 `ci_incomplete` 票的對帳測試轉紅；審查一次過的 `den` 把 `null` 的 PR 也算進去 → C-4 測試轉紅。
- **C-6**：`SAMPLE_MIN` 由 `mcqreport.table` 匯入；比率的 `sample_sufficient` 以 `den` 判斷、數值以 `n` 判斷；`n < SAMPLE_MIN` → `sample_sufficient: false`，數值的 `median`、`p90` 為 `null`。*改壞例*：把門檻寫死成 10 → 「與 table 同門檻」測試轉紅。
- **C-7**（PM 裁定修訂）：每份 taskquality-report 的 `config_digest` 必須存在且為非空字串；缺、空、非字串 → exit 2 `config_mismatch`。**不要求各票相同**（各 repo 的 digest 本來就不同）。窗內一張報告都沒有 → exit 2 `no_reports`（不猜空母體）。`formula` 只記相異 digest 的個數 `config_digest_count`（§5.2），不記 digest 本身。*改壞例*：缺 `config_digest` 鍵 → `test_C7_dropped_digest_key_is_config_mismatch` 轉紅；把相異數改成固定 1 → `test_C7_distinct_digests_are_counted_not_rejected` 與 `test_C7_different_repo_digests_pass_and_are_counted` 轉紅；`config_digest` 為空字串卻通過 → `test_C7_missing_empty_or_non_string_digest_is_config_mismatch` 轉紅。
- **C-8**（194，不同於 156 C-8）：`mcq-report table`（含 `--arch-delta`）與 `compare` 的既有黃金檔位元組不變。*改壞例*：在 `table` 的輸出加一個 `skill_effect` 鍵 → 黃金檔測試轉紅。
- **C-9**（v2 升級起）：`mcq-skill-effect` 的頂層與各層鍵集合白名單完全相等（§5.2，summary 含永遠露出的 `duplicate_prs`；`groups` 只含 `with`、`without`、`shared`、`unattributed`）；`workers.<w>` 的鍵集合依三種形狀各自完全相等（§5.2）；只有 `skill_from` 非 null 的 worker 輸出 `config_changed`；`config_changed: true` 的 worker 不輸出 `with`／`without`；Markdown 先列主要比較、再列參考，含固定結論句，不含 `p_value`、`ci_low`、`ci_high`、`significant` 等字樣；輸出不含 repo 名（C-14 掃描）。*改壞例*：加入 `p_value` → 鍵集合測試轉紅；把 `config_changed` 的 worker 仍輸出指標 → `test_C9_worker_whose_config_changed_has_no_metrics` 轉紅；主要比較放在參考之後 → Markdown 順序測試轉紅。
- **C-10**：同輸入兩次執行位元組相同；輸出不含生成時間。*改壞例*：加 `generated_at` → 確定性測試轉紅。
- **C-11**：`--from`／`--to` 與 `arch-delta.json`、`mcq-task-pr-meta` 的 window 不一致 → exit 2。*改壞例*：略過 window 比對 → 守衛測試轉紅。
- **C-12**（PR-3 起）：命令 `mcq-weekly collect-pr-meta --work <dir> [--from <UTC> --to <UTC>] [--offline] [--min-remaining <n>]`，讀 `<work>/out.json` 的 `current` 所指 `<work>/runs/<n>/run.json` 的 window 與該 run 的 `reports/*.json`，寫 `<work>/pr-meta.json`；`--work` 與輸出均以 `private_location` 守衛；`--work` 下路徑按既有 collect-arch-delta 慣例解析。找不到 run 或 reports → `no_run`，exit 2，不寫輸出。兩個 window 旗標須同時給出，若給出須與 run window 相等，否則 exit 2，不寫輸出；未給則使用 run window。母體依 §1.3 從 reports 取 merged PR，正規化去重；跨票重複選票鍵小寫後字典序最小的票，母體每 PR 僅一鍵。每個成功查詢的母體 PR 寫一列；成功取得但欄位不可用則該欄位寫 null。`--offline` 零網路呼叫，未處理的 PR 不寫入；限流立即停止，未處理項不寫入；單個非限流失敗不寫該項並繼續。任何未處理或失敗項時仍寫合法 v2 部分檔、exit 3，reader 因 `population_mismatch` exit 2 拒絕；全部成功 exit 0。讀寫或守衛錯誤 exit 2，不留下新輸出；以暫存檔和原子替換寫入，失敗時既有輸出保持不變。測試 collector 成功輸出直接交給 v2 reader 並通過；離線、限流、單項失敗的部分檔交給 reader 必須因母體不等而拒絕。*改壞例*：離線仍呼叫網路或失敗項填假列 → 替身計數或 reader 拒絕測試轉紅。
- **C-13**：roster、切點檔、pr-meta、`--out`、`--md` 經 `private_location`（`src/mcqreport/private_path.py`），位於 git worktree 之內 → exit 2 `private_in_repo`。*改壞例*：拿掉檢查 → 測試轉紅。
- **C-14**：所有 repo 名（包括不在 roster 的 repo）均不得出現在 reader 的對外報告（JSON／Markdown）與所有診斷（stdout／stderr／錯誤）；collector 的 stdout／stderr 也不得印 repo 名。私有 pr-meta 中間檔是例外，collector 輸出必須含 §2.2 的 `pr` 鍵以供接合；診斷只用固定標籤、worker 編號與個數。`parse_utc` 使用固定欄位標籤，重複票錯誤不印票鍵，OSError 包裝為固定檔案錯誤標籤，不印路徑或原始例外。測試分開驗證私有 collector artifact 含必要 `pr` 鍵，以及 reader 對外報告和 reader／collector 診斷不含 repo 名；涵蓋混合大小寫、shared、未列 roster、無效時間、重複票、檔案錯誤。*改壞例*：把 PR 鍵當時間錯誤標籤或印 OSError 路徑 → 掃描測試轉紅。

- **C-15**：切點時刻必須是 UTC 的 `…Z` 格式；無時區或格式不符 → exit 2。*改壞例*：接受無時區字串 → 解析測試轉紅。
- **C-16**：公開範例與測試資料全為合成；`tests/test_public_names.py` 通過。*改壞例*：範例放入私有名稱 → 該測試轉紅。
- **C-17**：§1.3 的接合規則：正規化（`owner/repo` 小寫）後字串鍵完全相等才接上；母體外 arch 列及非勝出票且其 report 未列該 merged PR 的 arch 列計入 `unjoined_prs`；母體 merged PR 在 arch-delta 無列 → 仍歸屬並計 `no_arch_row`；測試兩方向及 §5.2 恆等式；pr-meta 鍵集合與母體不等 → exit 2 `population_mismatch`；同一鍵出現多張票時取小寫票鍵字典序最小者，忽略其餘列並計 `duplicate_prs`；同票 arch-delta 整數 `pr` 重複 → exit 2 `duplicate_pr`。*改壞例*：改成只比整數 → 接合測試轉紅；字串比對不做小寫正規化 → 大小寫不同的同一 PR 測試轉紅（會變成 `unjoined`）；略過 `population_mismatch` 檢查 → 測試轉紅；同票同號不報錯 → 測試轉紅；母體 PR 無 arch-delta 列時不記 `no_arch_row`、靜默當 0 → 「無列」測試轉紅。
- **C-18**（PR-3 起）：`mcqreport` 內的 `mcq-task-pr-meta` 的 `kind`、`schema_version` 常數，與 `mcqweekly.collect_pr_meta` 的同名常數由測試釘住相等（`mcqreport` 不 import `mcqweekly`，比照 `table.py:22-23` 的做法）。*改壞例*：改其中一個常數 → 釘住測試轉紅。

## 7. 測試策略

| 層 | 覆蓋 | 資料 |
|---|---|---|
| 單元（分組、比率、分布、roster 衝突、切點解析、接合） | C-2～C-7、C-15、C-17 | 手寫的合成 report、arch-delta、pr-meta |
| 子命令端到端（v2 升級） | C-1a、C-9、C-10、C-11、C-13、C-14 | 合成的 `docs/examples/skill-effect/` |
| 表與 compare | C-8 | 既有黃金檔不更新 |
| 整合（`collect-pr-meta`，PR-3） | C-1b、C-12、C-18 | 沿用既有 `gh` 替身，計數呼叫，含失敗隔離 |
| 黑箱與公開 | C-16 | `tests/test_public_names.py` |

## 8. 程式切分（建議，每步 `main` 不變壞）

依第一次讀數的最小路徑調序：

1. **已合併 PR-1（v1）**：`mcqreport/skill_effect.py` 的純函式（歸屬、分組、比率、分布、切點解析、§1.3 接合），只吃記憶體內的資料。既有模組；後續須升級 roster 與 reader 至 v2，**不影響 table/compare 輸出**。測試 C-2～C-7、C-15、C-17。
2. **已合併 PR-2（v1）；後續升級 v2**：`mcq-report skill-effect` 子命令、合成範例、`docs/skill-effect.md`。讀的是 `mcq-task-pr-meta` 格式檔，**不依賴 `collect-pr-meta`**，因此第一次讀數不被 PR-3 擋住。測試 C-1a、C-8～C-11、C-13、C-14、C-16。輸出 schema 與 roster、pr-meta 均升 v2，與 v1 不相容；更新消費者與範例，測試 C-9 的完整白名單。
3. **PR-3（待實作）**：`mcqweekly/collect_pr_meta.py`（`collect-pr-meta` 子命令）。把第一次讀數時 PM 的一次性手動步驟做成指令。測試 C-1b、C-12、C-18（C-18 的釘住對象 `mcqweekly.collect_pr_meta` 要到這一步才存在）。

每一步都不改既有輸出（`table`、`compare`、`taskquality-report`），`main` 不壞。

## 9. 風險與未決

| 項目 | 狀況 | 處理 |
|---|---|---|
| 共用 repo 無法分台 | 有 | `shared` 只計數，不進比較；未來可考慮 roster v3（§4.5） |
| 週樣本可能遠低於 20 | 未知（未量） | 樣本不足時照實標示；需要時改用累積窗（§9-D4） |
| `ci_workflows` 設定改了，口徑跟著變 | 有可能 | `config_digest` 鎖定；同 repo 窗內改變 → `config_changed`，該 worker 不進主要比較（C-7、C-9）；跨 repo 的差異只在參考段說明 |
| roster 過期（新 repo 沒加） | 有可能 | 增加的 `unattributed` 數會上升，可見 |
| 母體與 window 的跨週偏差 | 有（§4.1） | 只影響窗邊界的票；累積窗下每張票只計一次 |
| 跨票共用 PR | 常見 | 選小寫票鍵字典序最小的票，忽略其他出現並計 `duplicate_prs`（C-17） |
| 同票內跨 repo 的同號 PR（arch-delta 只留整數） | 有可能，罕見 | 同票 arch-delta 整數重複 → exit 2 `duplicate_pr`（C-17）；大小寫不同的 `owner/repo` 先正規化再比（§1.3 第 2 點） |
| `collect-pr-meta` 的 API 成本 | 估計：每個 PR 一次 `pulls/<n>` | 與 156 §2.4 同樣要用 `--min-remaining` 與離線模式；實際 PR 數未知，見 §10 |
| 把組間差異歸因給技能 | 混淆多 | §4.4，只描述、不歸因 |

### 需要 PM 或 PMO 決定（D-n）

- **D4（PMO 12-19 已確認）**：窗口採**累積窗**：切點前後各自一個區間，由 `--from`／`--to` 與切點檔決定；**單週只作週報附錄**。理由：單週的 `with`／`without` 樣本很可能低於 `SAMPLE_MIN`（§10 尚未量過），累積窗才有機會達到門檻；單週仍可與週表對齊看趨勢。
- D5：是否之後把 diff 欄位併進 snapshot（另案，需改 snapshot 契約與其黃金檔）。本設計**不要求**。
- D6：repo 歸屬 roster 與切點檔由誰維護、放哪個工作目錄，並維持共用 repo 清單。
- 已由 PM 裁定（不再待定）：code_quality 用逐 PR 的 `arch_delta`／`legacy_delta` 分量（不用票層合成 `delta`）；一致性只用 `config_digest`（C-7 改為計數相異 digest，不要求相同；主要比較限同 repo，PMO 裁定），不新增設定輸入。

## 10. 第一次讀數怎麼跑

**現況**：PR-1／PR-2 已合併為 v1；既有 reader 與 roster 須先升級到不相容的 v2 才能依本設計首次讀數。`collect-pr-meta`（PR-3）尚未實作，手動 v2 pr-meta 可讓首次讀數不等 PR-3。

**步驟**（由 PM 本人執行，不派隊員）：

1. 升級既有 reader、roster 與輸出到 v2（依 C-1a 驗 pr-meta 格式），遷移消費者。
2. 母體清單：從**同一份** taskquality-report 目錄（window 內的票）取出所有 `prs[]` 中 `state == merged` 的 `pr` 字串，排序後存成清單。PM 以一次性 `gh` 對清單逐一取 `additions`、`deletions`、`base.sha`，寫成 §2.2 格式的 pr-meta 檔，放 PM 的私有工作目錄，**不進 repo**。因為清單與 report 同源，C-17 的母體比對必然相等。範圍：審查一次過率、CI 首綠率（已在 report 內）、PR 層 `arch_delta`／`legacy_delta` 中位數與 n、diff 行數（同一次 `gh` 呼叫即可帶出）。票層 `delta` 不用。
   - 這一次性 `gh` 呼叫是真機網路操作；是否需要本人單次授權，由 PM／PMO 判斷（§11）。
3. 執行 `mcq-report skill-effect`，看輸出的 `n`。某組某指標的 `n` 或 `den` 低於 `SAMPLE_MIN`（20）時，該格標「樣本不足」，結論寫「本期不足判讀」，不出中位數與比率的結論。若 `n` 普遍不足，結論就是「本期不足判讀」，照實寫，不硬出數字。

**第一次讀數需要的輸入**（實際資料由 PM 另行供應，本設計與實作者都不讀取、不碰）：

1. 一個 PM 指定的工作目錄（**不在 repo 內**）。
2. 該窗口的 taskquality-report 目錄（既有 artifact，`schema_version` 2）。
3. 該窗口的 `arch-delta.json`（`collect-arch-delta` 產出，已存在）。
4. `mcq-task-pr-meta`：步驟 2 的一次性手動產出（第一次讀數），或依 C-12 的完整命令產出（PR-3 之後）。
5. 私有 roster 與切點檔（PM 提供）。

指令形狀（實作後）：

```
mcq-report skill-effect --reports <工作目錄>/reports --arch-delta <工作目錄>/arch-delta.json --pr-meta <工作目錄>/pr-meta.json --roster <工作目錄>/roster.json --cutover <工作目錄>/cutover.json --from <UTC> --to <UTC> --out <工作目錄>/skill-effect.json --md <工作目錄>/skill-effect.md
```

**樣本數未知**：目前沒有量過「每週已合併 PR 數」與「歸屬到 worker 的比例」。第一次讀數時，`n` 會直接告訴我們。

## 11. 複審裁定與未決

- 架構師複審接受：§1.2 用旁路 artifact 而非改 snapshot（代價是多一次 `pulls/<n>` 呼叫）；§4.3 不輸出兩組的差；§3.1 的 CI 首綠沿用 taskquality 現行定義；§1.3 字串鍵接合與 §4.1 母體定義（附本次的正規化與 `no_arch_row` 修正）。
- 未決：§10 的一次性 `gh` 是否需要本人單次授權（待 PM／PMO 判斷）。
