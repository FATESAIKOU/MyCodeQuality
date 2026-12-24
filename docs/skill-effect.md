# 技能效果量測：`mcq-report skill-effect`（#194）

- 設計：[docs/design-notes/194-skill-effect.md](design-notes/194-skill-effect.md)（已核准；本頁是用法，契約編號 C-n 以設計為準）。
- 範例：[docs/examples/skill-effect/](examples/skill-effect/)，全部是合成資料（`acme/repo-a`、`w1`…）。

## 1. 它回答什麼

比較「重建後有技能」（`with`）與「重建前或從來沒有技能」（`without`）的 worker 所開的 PR，在四個面向上的分布：審查一次過率、CI 首綠率、程式碼品質 `arch_delta`／`legacy_delta` 的中位數、diff 行數。

它**只報數與 n**：不做顯著性檢定、不給信賴區間、不寫「有效／無效」。兩組的差不輸出，讀者自己看數。組間比較只能描述，不能歸因給技能。

獨立子命令，不併入 `mcq-report table`；`table`、`compare` 與它們的黃金檔位元組都不變。

## 2. 輸入

| 旗標 | 內容 | 隱私 |
|---|---|---|
| `--reports <dir>` | taskquality-report 目錄，每票一份（`schema_version` 2，有非空的 `config_digest`；各 repo 的值可以不同） | 一般 |
| `--arch-delta <file>` | `mcq-task-arch-delta`（`collect-arch-delta` 產出） | 一般 |
| `--pr-meta <file>` | `mcq-task-pr-meta`（見下），含 PR repo 名 | **私有** |
| `--roster <file>` | `mcq-worker-roster-v2`：worker 邏輯編號 → repo，含 shared repos | **私有** |
| `--cutover <file>` | `mcq-skill-cutover-v1`：worker 的 `skill_from` | **私有** |
| `--from` / `--to` | 窗口，UTC `YYYY-MM-DDTHH:MM:SSZ` | — |
| `--out <json>` / `--md <md>` | 輸出 | 不得在 git worktree 內 |

窗口檢查（C-11）：`--arch-delta` 與 `--pr-meta` 的 `window` 必須等於 `--from`／`--to`，否則 exit 2，且不寫任何檔案。

私有守衛（C-13）：`--roster`、`--cutover`、`--pr-meta`、`--out`、`--md` 的路徑（或任一祖先）有 `.git` 就 exit 2 `private_in_repo`。所以私有輸入要放在 repo 外的工作目錄。

### 2.1 `mcq-task-pr-meta`

```json
{
  "kind": "mcq-task-pr-meta",
  "schema_version": 2,
  "window": {"from": "2026-11-21T00:00:00Z", "to": "2026-11-28T00:00:00Z"},
  "prs": [
    {"pr": "acme/repo-a#311", "additions": 40, "deletions": 10, "base_sha": "1111…"}
  ]
}
```

- 頂層與每個 PR 的鍵集合必須**完全相等**於上面的白名單（缺鍵或多鍵 → exit 2 `pr_meta_bad_shape`，C-1a）。
- 取不到的值寫 `null`，這是合法值：`additions` 或 `deletions` 為 `null` 時，diff 指標計入 `null_by_reason`，不當 0。
- `additions`、`deletions` 是**非負整數或 `null`**（設計 §2.2、§4.2 的「整數或 `null`」）。字串、布林、小數、負數 → exit 2 `pr_meta_bad_shape`，訊息固定 `pr-meta additions and deletions must be non-negative integers or null`：不含值與 repo 名（C-14）。這是 `collect-pr-meta` 寫得出的完整集合（`int >= 0` 或 `null`），合法的產出不會被拒。`base_sha` 是字串或 `null`，讀取端不使用，不檢查。
- `prs` 的鍵集合必須等於母體（window 內票的 merged PR）：不等 → exit 2 `population_mismatch`（C-17）。

第一次讀數的 pr-meta 由 PM 以一次性 `gh` 產生；自 v0.14.0 起可用 `mcq-weekly collect-pr-meta` 產生。格式相同，來源不影響讀取。

### 2.2 roster 與 cutover

```json
{"schema": "mcq-worker-roster-v2", "workers": {"w1": {"repos": ["acme/repo-a"]}}, "shared_repos": ["acme/repo-shared"]}
```

```json
{"schema": "mcq-skill-cutover-v1", "workers": {"w1": {"skill_from": "2026-11-22T00:00:00Z"}, "w2": {"skill_from": null}}}
```

- repo 不分大小寫；任何重複 repo → exit 2 `roster_conflict`，錯誤只寫 worker 編號與個數。量測窗內轉派的 repo（包括窗邊界）須列為 shared；reader 不驗證歷史。worker 編號須符合 `w[0-9]+`（C-2）。
- `skill_from: null` ＝ 一直沒有技能（對照組）。
- 歸屬到某 worker 而切點檔沒有它 → exit 2 `cutover_missing`，不當成 `without`（C-3）。

### 2.3 錯誤（exit 2）

所有錯誤都是 exit 2，stderr 一行 `mcq-report: error <碼>: <訊息>`。所有輸入都在第一次寫檔之前讀完、檢查完；檢查失敗不留任何輸出檔（`--out`、`--md` 都不寫）。標籤一律是旗標去掉 `--`（`arch-delta`、`pr-meta`、`roster`、`cutover`），report 的標籤是 `report`。除了 argparse 的原文，訊息不含輸入值與 repo 名（C-14）。旗標缺、或 argparse 層拒絕時是 `bad_arguments`，訊息是 argparse 的原文；時間值不合法是 `bad_time`。

**讀不到或讀不懂輸入**

- `unreadable`：`--arch-delta`、`--pr-meta`、`--roster`、`--cutover` 開不起來（不存在、無權限）→ `<標籤>: <系統錯誤字串>`，例如 `roster: No such file or directory`。
- `unreadable`（report）：`--reports` 目錄裡的每個 report 開不起來 → `report: <系統錯誤字串>`。
- `unreadable`（`--reports` 目錄本身）：目錄存在但列不出內容（`os.listdir` 失敗，例如無讀取權限）→ 訊息固定是 `file error`，標籤與系統錯誤字串都不帶。這條路徑不經過逐檔讀取的標籤（`src/mcqreport/cli.py` 的 `_run_skill_effect` 兜底 `OSError`）。
- `bad_json`：任何輸入不是合法 JSON（含 UTF-8 解不開、巢狀過深、數字過長）→ `<標籤> is not valid JSON`；report 的標籤是 `report`。壞掉的 JSON **不是** `unreadable`。
- `bad_time` → 一律改寫成固定的 `invalid timestamp`：`--from`／`--to`、切點檔的 `skill_from`、`--arch-delta` 與 `--pr-meta` 的 `window.from`／`window.to`、report 的 PR `merged_at` 不是 `YYYY-MM-DDTHH:MM:SSZ`。
- `bad_input`：兜底，訊息固定 `invalid input`；輸入讓程式丟出 `ValueError`／`OverflowError`／`RecursionError` 時走這條。

**`--reports` 的內容**

- `bad_reports_dir`：`--reports` 不是目錄 → `reports directory unavailable`。
- `bad_report`：檔案不是 `kind: taskquality-report` 的物件，或 `ticket` 不是字串 → `report is not a taskquality-report`／`report needs a string ticket`。
- `bad_schema_version`：report 的 `schema_version` 不是 2 → `report schema_version must be 2`。
- `duplicate_ticket`：同一票（不分大小寫）有兩份 report → `more than one report for ticket`。

**其他輸入的結構**

- `bad_arch_delta`：`--arch-delta` 不是 `mcq-task-arch-delta` → `--arch-delta is not a mcq-task-arch-delta`。
- `window_mismatch`：`--arch-delta` 或 `--pr-meta` 的 `window` 不是物件，或 `from`／`to` 不等於 `--from`／`--to`（C-11）。
- `pr_meta_bad_shape`：pr-meta 的鍵集合不對、`kind` 不對、`schema_version` 不是 2（含舊版 1），或 `additions`／`deletions` 型別不對（見 §2.1）。
- `roster_bad_shape`：roster 不是物件、`schema` 不是 `mcq-worker-roster-v2`、`workers` 不是物件；worker 編號不符 `w[0-9]+`、worker 項不是物件或 `repos` 不是陣列；`shared_repos` 不是陣列；repo 不符 `owner/repo`。
- `roster_conflict`：見 §2.2；訊息只寫涉及的 worker 編號與重複個數。
- `bad_cutover`：切點檔的 `schema` 不是 `mcq-skill-cutover-v1`、`workers` 不是物件，或 worker 編號不符 `w[0-9]+`。
- `cutover_missing`：歸屬到某 worker 而切點檔沒有它（C-3），訊息只寫 worker 編號。
- `bad_shape`：清單或物件形狀不對（例如 report 的 `prs`、arch-delta 的 `tickets`、pr-meta 的 `prs` 不是陣列），或欄位缺、型別不對（report 的 PR 缺 `state`／`pr`／`merged_at`、arch-delta 的 `pr` 不是整數、切點檔的 worker 不是物件或缺 `skill_from`）。
- `bad_pr`：PR 字串不符 `owner/repo#N` → `pr must look like owner/repo#N`。
- `duplicate_pr`：arch-delta 同一票內同一個 PR 出現兩次（C-17）。
- `population_mismatch`：pr-meta 的 PR 集合不等於母體，或有重複列（C-17）。
- `no_reports`：`--reports` 目錄裡沒有任何 report → `no taskquality report in the window`。
- `config_mismatch`：有 report 的 `config_digest` 缺、空或不是字串（C-7）。
- `reconcile_mismatch`：票層比率與逐 PR 加總不符（C-5），訊息只寫 report 序號與指標名。

**隱私與輸出**

- `private_in_repo`：`--roster`、`--cutover`、`--pr-meta`、`--out`、`--md` 的路徑（或任一祖先）在 git worktree 內（C-13），訊息只寫旗標名。
- `write_failed`：`--out` 或 `--md` 寫不進去（父目錄不存在、無權限、磁碟滿），訊息固定是 `cannot write output`：不含路徑與系統錯誤字串，因為路徑可能帶有 repo 名（C-14）。`--out` 寫失敗時不寫 `--md`；`--md` 失敗時 `--out` 已經寫好。

## 3. 用法（可重跑的範例）

下面的指令就是範例輸出的來源。`reports`、`arch-delta` 在 repo 內，直接讀；私有的三份要先複製到 repo 外的工作目錄，因為 CLI 會拒絕 repo 內的私有路徑（C-13）。

```bash
mkdir -p <work>
cp docs/examples/skill-effect/pr-meta.json <work>/pr-meta.json
cp docs/examples/skill-effect/roster-synthetic.json <work>/roster.json
cp docs/examples/skill-effect/cutover-synthetic.json <work>/cutover.json
mcq-report skill-effect \
  --reports docs/examples/skill-effect/reports \
  --arch-delta docs/examples/skill-effect/arch-delta.json \
  --pr-meta <work>/pr-meta.json \
  --roster <work>/roster.json \
  --cutover <work>/cutover.json \
  --from 2026-11-21T00:00:00Z --to 2026-11-28T00:00:00Z \
  --out <work>/skill-effect.json --md <work>/skill-effect.md
```

`tests/test_skill_effect_cli.py` 會執行這一段（把 `<work>` 換成暫存目錄），並比對位元組與 `docs/examples/skill-effect/skill-effect.json`、`skill-effect.md`。

輸出同一輸入兩次位元組相同（C-10）：鍵排序、縮排 2、無生成時間。

## 4. 輸出

### 4.1 JSON（`mcq-skill-effect`，`schema_version` 2）

頂層鍵固定：`kind`、`schema_version`、`window`、`formula`、`groups`、`workers`、`summary`。

- `formula`：`config_digest_count`（窗內相異 `config_digest` 的個數；各 repo 的 CI 設定可以不同，所以不要求相同，缺、空或非字串才 exit 2 `config_mismatch`）與 `sample_min`（20，與 `table` 同一個常數）。
- `groups.with`、`groups.without`：各含 `n`、`null_by_reason`，以及五個指標（見 4.2）。
- `groups.shared` 和 `groups.unattributed`：只有 `{"n": k}`（共用 repo 與未列入 roster 的 repo）。不算比率，避免把無法歸屬的 PR 混進比較。
- `workers`：worker 編號 → 物件，**不含 repo 名**。無切點的 worker 只有 `{skill_from, n_with, n_without}`。有切點的 worker 另有 `config_changed`：窗內它的 PR 所屬票的 `config_digest` 只有一種時為 `false`，並帶上它**自己**切點前（`without`）與切點後（`with`）的指標（形狀同 `groups.with`）；超過一種時為 `true`，前後指標不輸出（同 repo 的設定變了，前後不可比）。
- `summary`：`merged_prs`、`with_n`、`without_n`、`shared_n`、`unattributed_n`、`unjoined_prs`、`duplicate_prs`，以及 `null_by_reason`（母體全部 PR 的加總）。`unjoined_prs` 包含母體外 arch 列，以及來自非勝出票、其 report 未列該 merged PR 的 arch 列；非勝出票 report 已列的重複 PR 對應 arch 列則忽略。票鍵以小寫判斷重複 report。

### 4.2 指標

| 指標 | 形狀 | 來源 |
|---|---|---|
| `first_review_pass` | 比率 `{n, num, den, null_rows, sample_sufficient}` | taskquality-report 逐 PR；`den` 只計非 `null` |
| `ci_first_green` | 比率（同上） | 同上 |
| `arch_delta`、`legacy_delta` | 數值 `{n, median, p90, sample_sufficient}` | arch-delta 逐 PR；`null` 不進分布 |
| `diff_lines` | 數值 | pr-meta 的 `additions + deletions`；任一為 `null` → 該 PR `null` |

- `sample_sufficient`：比率看 `den`，數值看 `n`，門檻都是 20。不足時數值的 `median`、`p90` 為 `null`。
- 中位數與 p90 用 nearest-rank，與 `table` 同一做法。

### 4.3 `null_by_reason`

每個 `null` 都有原因，計入對應的計數，不靜默丟掉：

- `no_arch_row`：母體的 merged PR 在 arch-delta 沒有列。
- `no_modules`、`fetch_failed`…：arch-delta 該 PR 的 `status`（沿用 156 的分類，本頁不重定義）。
- `report_null`：taskquality-report 的比率是 `null`（例如 `verdicts == 0` 的 PR 沒有審查一次過的判斷，或 CI 還在跑）。這是粗分類：報告內沒有逐項原因，要查細節回到 taskquality 的報告。
- `pr_meta_null`：pr-meta 的 diff 行數取不到。

### 4.4 Markdown

先列「主要比較（同 repo 切點前後）」：每個有切點且 `config_changed: false` 的 worker 一組兩列（切點前、切點後）；`config_changed: true` 的 worker 只寫一句說明。再列「參考（跨 repo 合計）」，段下固定寫「跨 repo 合計含設定差異，僅供參考。」，列為 `with`、`without`。每格寫 `num/den`（比率）或 `中位數 (n=…)`（數值）；不足的格子標「樣本不足」。限制段含一句「各 repo 的 CI／評分設定可能不同（見 config_digest_count），組間差異含設定差異。」最後一句固定是「本表只報數與 n，不做顯著性判斷。」

### 4.5 `unjoined_prs` 的意義

`unjoined_prs` 是 arch-delta 的列**接不上母體**的數量。接不上的列不併入母體（C-17 第 3 點），不是程式錯誤。

自 #211 起，`collect-arch-delta` 只算本票 report 的已合併 PR，用同一批 report 時通常為 0。例外：PR 所在的 repo 與票不同時，arch-delta 只留整數 `pr`、接合時用票的 `owner/repo` 組鍵，該列接不上。

**跨 repo 的 PR（已知限制，#217 裁定不修）**

- 何時發生：report 列了和票不同 repo 的已合併 PR。`task-quality-report.yml` 以 `--search-repo "$GITHUB_REPOSITORY"` 抓取，所以 `collect` 讀到的 report 不含這種 PR。`mcq-weekly run`（`search_repos` 是母體整個 repo 清單），或自行以 `taskquality fetch`（不帶 `--search-repo`，或帶 `--pr`）產生的 report 才可能含。
- 結果：該 PR 仍在母體，審查一次過、CI 首綠、diff 行數照算。與 PR 不同 repo 的票，其 arch 列計入 `unjoined_prs`。勝出票（多張票列同一 PR 時，票鍵小寫後字典序最小者）與 PR 不同 repo 時，該 PR 的 `arch_delta`、`legacy_delta` 為 `null`（`no_arch_row`）；此時即使另有與 PR 同 repo 的票也列了它，那張票的有效列仍被忽略，且不計入 `unjoined_prs`。同一張票另有同號的本 repo PR 時 exit 2 `duplicate_pr`。週表的 `code_quality` 不受影響。
- 前提：`--arch-delta` 與 `--reports` 必須出自同一批（同一個 `runs/<n>/` 的 `arch-delta.json` 與 `reports/`）。讀取端只核對 window，不檢查是否同批；不同批時，跨 repo 的 arch 列可能接到同號的本 repo PR，`unjoined_prs` 也看不出來。
- 何時重開：report 實際出現這種 PR 而需要它的 `arch_delta`，或 `collect` 開始收跨 repo 的 PR。

**用詞**：母體是各票 report 中 `state == merged` 的 PR；同一 PR 出現在多張票時，勝出票是其中小寫票鍵字典序最小者。

#### #211 之前產出的 arch-delta

以下只適用舊版產出的檔。舊版的票內 PR 是 snapshot 中已合併的 PR，含 report 以 `no_ticket_ref` 排除的，所以這些列會 unjoined。分兩類：

| 類別 | 判準 | 意義 |
|---|---|---|
| A | 該票 report 把此 PR 列為 `no_ticket_ref`，且此 PR 歸屬另一張票（母體內） | 非勝出票的列，依 C-17 第 3 點不接合 |
| B | 該票 report 把此 PR 列為 `no_ticket_ref`，且沒有任何票把它歸為 merged（母體外） | 母體外的 arch 列 |

**可重跑的分類**（用 report、arch-delta，並以 skill-effect 輸出的 `summary.unjoined_prs` 核對；都在 repo 外）：

1. 對 arch-delta 每票的每一列，用 `owner/repo`（取自票）加整數 `pr` 組成 PR 鍵。票鍵、arch 的鍵、report 的 `prs[].pr` 與 `excluded_prs[].pr` 一律正規化為小寫。
2. 若鍵在母體中、且列來自勝出票，或該票 report 已列此 merged PR，則這列不是 unjoined，略過。
3. 其餘列是 unjoined。若該票 report 的 `excluded_prs` 含此鍵且原因為 `no_ticket_ref`：鍵在母體中記 A，不在母體中記 B。
4. 其他情況記「其他」。A + B + 其他 必須等於 `summary.unjoined_prs`；「其他」應為 0，不為 0 時表示規則有漏，要回頭查。

第一次讀數（累積窗 2026-12-12～12-20，`merged_prs` 367）的 192 筆：A 154、B 38、其他 0。

## 5. 第一次讀數流程

1. 母體：從同一份 taskquality-report 目錄取出所有 `prs[]` 中 `state == merged` 的 `pr`，排序，PM 以一次性 `gh` 逐一取 `additions`、`deletions`、`base.sha`，寫成 4.1 格式的 pr-meta 檔，放 repo 外。（這一步是真機網路操作，須 PM 判斷是否需要本人單次授權。）
2. 準備 roster、cutover（PM 提供，repo 外）。
3. 跑 `mcq-report skill-effect`。
4. 看 `summary.with_n`、`without_n` 與各格的 `n`／`den`。低於 20 的格子會標「樣本不足」；若多數格子都不足，結論就寫「本期不足判讀」，不硬出數字。

建議用**累積窗**（切點前後各一個區間），單週只當週報附錄。單週的 `with`／`without` 樣本很可能低於門檻（設計 §9）。

## 6. 限制

- 不調整票的規模與類型；`with` 組若多是小票，數字會偏。Markdown 結尾固定寫一句這條限制（見設計 §4.4），但不依票的規模自動提醒。
- 時間、模型、任務與審查者可能改變；組間比較只能描述，不能歸因給技能（Markdown 結尾同樣有這句限制）。
- 共用 repo 無法歸到單一 worker；`shared` 只計數。
- 跨 repo 的 `with`／`without` 含各 repo 的設定差異（CI 設定不同），只作參考；要看技能前後請讀 `workers.<w>` 的同 repo 比較。窗內設定改過的 worker 沒有前後指標（`config_changed: true`）。
- arch-delta 只留整數 `pr`；同一票內跨 repo 的同號 PR 會 exit 2 `duplicate_pr`（C-17）；跨 repo 的 PR 列接不上（與號碼無關），計入 `unjoined_prs`（條件與影響見 §4.5，#217）。

roster、pr-meta 與輸出皆為 v2，與 v1 不相容；消費者應檢查 schema_version 並升級解析器。母體取窗口內票的 merged PR，不再按合併時間過濾；歸組仍按各 PR 的合併時間。

### Collecting PR metadata

Run `mcq-weekly collect-pr-meta --work <private-work-dir>` after a successful
weekly collection. It reads the published run's reports and writes private
`pr-meta.json` in the work directory. Optional `--from` and `--to` must be
provided together and match the run window. `--offline` makes no network calls;
`--min-remaining` controls the quota threshold. The command exits 3 and writes
a partial file if any PR could not be collected; the reader rejects a partial
population. Exit 2 indicates an input, privacy, or write error.

跨票共用的 merged PR 只計一次，取小寫票鍵字典序最小的票的 report 與 arch-delta 列；其他出現次數列於永遠輸出的 `summary.duplicate_prs`。去重前出現次數等於 `merged_prs + duplicate_prs`。此格式自 v0.14.0 起對外發佈，`schema_version` 為 2。
