# #156 任務品質的程式碼分數納入架構品質：設計

- 作者：架構師（作者模式；需非作者審查者照 §9 架構清單審過，並由 PMO 向本人說明後才實作）
- 狀態：設計第 2 版（依第一輪審查修訂，§12），**未核准**。有 3 項要本人決定（§8 的 D-1、D-2、D-3），它們不決定就不能開工。
- 依據：`FATESAIKOU/MyCodeQuality#156`；本人 12-12 的答覆（原話經 PMO 轉述）：
  「每個任務的任務品質的程式碼分數變動也要包含架構分數（任務分數＝xxxx＋(After 程式碼品質－Before 程式碼品質)，程式碼品質＝(原本的那串)＋(架構品質)；數字越大品質越好，架構品質影響成數大概是整個程式碼品質數的一半）」；另「全體架構分數盡量在成本週報前出」。
- 現行基線：`origin/main` `77fe7eb`（`qmetrics` `REPO_SCHEMA_VERSION = 1`、`arch-score-v1`、`taskquality-report` `schema_version = 2`、`mcq-weekly-table` `schema_version = 2`）。
- 相關設計：[109 架構分數](109-architecture-score.md)、[11 任務品質](11-task-quality.md)、[120 collect-code](120-collect-code.md)。
- 公開文件：範例全部合成（`acme/widgets`）；下游讀取端只用「下游成本系統」稱呼。

## 0. 結論（先講）

1. **「任務分數」與「程式碼品質（原本的那串）」今天在 MCQ 沒有定義，下游讀取端也沒有。**（§1.1 逐項列出查過的位置。）今天存在的只有：taskquality 每票的 `clean`（布林或 `null`）與一組分項指標、`qmetrics repo` 的計數與比率、`arch_score`（0–100）。沒有任何一處把它們合成「一個數字」，更沒有「任務分數＝xxxx＋(After−Before)」。`11-task-quality.md` 還明文說程式碼品質不掛到票（§3.4、Q8）。所以「xxxx」與「原本那串」**必須由本人（經 PMO／下游架構師）定義**，這是本單第一個、也是最重要的決定（D-1）。
2. 本設計給出**假設版本**，讓決定可以是「同意／改這幾處」：`xxxx`＝任務的過程分（本單不定義，先不輸出總分）；「原本那串」＝`legacy-quality-v1`（由 `qmetrics repo` 既有六個比率合成的 0–100 分，§3.2）；程式碼品質＝`code-quality-v1`＝兩者加權（§4）。
3. 每票的 Before／After：**逐個已合併 PR 取「合併 commit 的第一親」與「合併 commit」各一份 `qmetrics repo`（優先重用既有 `mcq-code--…` artifact，沒有才補算），逐 PR 的 Δ 相加**（§2.3）。不用「第一個 base 到最後一個 merge」：期間其他票的合併會混進來。
4. 數值：建議**候選 F3（以固定量綱常數把兩個 Δ 標準化後各占 0.5，再乘 K）**，不是把兩個原始 Δ 直接各乘 0.5（F1）。理由：arch 的 Δ 通常比 legacy 的 Δ 大、而且是整塊跳（一個循環拆掉就是一整格），F1 會讓架構實際占約七成而不是一半（§4.3 的合成數字）。要本人決定的是量綱常數與 K（D-2）。
5. 介面：**只加不改**。不動 `taskquality-report`（它保持離線、純函式）；新增獨立檔 `mcq-task-arch-delta`（v1），`mcq-report table --arch-delta` 讀進來，週表（給了該旗標時）每列加選填鍵 `code_quality`；週表 `schema_version` 維持 2。**v1 不動 `mcq-weekly-compare`**：不新增指標、不改其 `schema_version`，`compare` 不納入 `code_quality`（§5.5；原因是對目前已知讀取端的觀察，該端的比較讀取以固定的指標名清單驗證，新增指標會被拒；§5.5、D-7、Q-9）。週表的新增鍵，對目前已知讀取端的觀察是多餘鍵被忽略（§1.1 末、§5.4）；升版到 3 則會被它的版本檢查拒絕（§6）。
6. 本單推翻 109 §7「不合併進任務品質分數」「不改既有 schema」兩條；§7 列出要同步修訂的文字。
7. 排程：全體架構週報（`collect-code`＋`arch-weekly`，約 10 分鐘）必須先於「任務 Δ 計算」與成本週報；這是對下游成本週報排程單的需求，不替它定時間（§7）。

## 1. 現況（我讀了什麼，附位置）

### 1.1 「任務分數」「程式碼品質」今天的定義：找不到

查過的位置與結果：

| 位置 | 內容 | 與本單的關係 |
|---|---|---|
| `docs/taskquality.md`、`src/taskquality/score.py` | 每票輸出 `clean`（`true`／`false`／`null`，`score.py:584-649`、輸出在 `:760`）與 `metrics`（`review_first_pass`、`fix_rounds`、`ci_first_green` 等計數與 `{num, den}` 比率） | **沒有單一分數**；`clean` 是布林 |
| `docs/design-notes/11-task-quality.md` §4.10、Q1（`:546`） | 「任務品質 A 分項＋`clean`（推薦）／B 加權合成分／C 只有 `clean`」；程式碼品質「`counts`＋`ratios`＋`findings`，不給單一分數（推薦）」 | 當時就**選了不給單一分數** |
| 同上 §3.4、`:451`、`:488`、Q8（`:554`） | 「程式碼品質是 repo 全體的分數，不掛到 ticket，不合成」；Q8「ticket 開工前後兩個 commit 的 `qmetrics repo` 差」選 A（不做） | 本單等於把 Q8 的 B 選項翻出來做 |
| `src/qmetrics/repo.py:208-241` | `qmetrics repo` 的 `counts`（八項）、`ratios`（六項 `{num, den}`）、`arch_score`（`arch-score-v1`，0–100，`src/qmetrics/arch_score.py:16-22,129-206`） | 唯一的「分數」是 `arch_score` |
| `src/qmetrics/metrics.py:328-338`（`qmetrics diff`） | 每個 base..head 的 `crossing_50`／`crossing_depth4`／`dup_windows`／`crossing_1000`／`ast_dup` 計數與 `smell_events`；`gate.py` 只把 `crossing_1000`、`ast_dup` 當閘門 | 是「計數」，不是分數 |
| 下游讀取端（外部，未公開；唯讀查閱其設計文件與程式，做字串搜尋：任務分數、品質分數、code_quality、task_score、Before／After） | 只找到：`rework_score`（返工指標加總，不是任務分數）、模型的外部評測分數表（模型的分數，不是任務的）。檢索規模與方式見審查報告，不在公開文件列出 | **沒有找到任何「任務分數」公式** |

**下游讀取端對週表與 compare 的讀取方式（對目前已知讀取端的觀察，不是契約；讀取端可隨時改）：**

- 週表：目前的讀取程式只取 `kind`、`schema_version`、`window`、`summary.tickets`、`rows[].ticket`／`closed_at`、`incomplete`、`flags`，不拒未知鍵，只收 `schema_version` 1 與 2。
- 另有尚在設計中的下游文件，會讀 `rows[].status`、`fix_rounds`、`unreviewed_merged_prs`、`prs_without_ci`、`review_first_pass`、`ci_first_green`、`ticket`，以及週報簡報會讀表的品質欄。新增選填鍵對它們都不構成破壞（觀察）；但它們的範圍以其文件為準，不以本表為準。
- compare：目前已知讀取程式以固定的 18 個指標名稱與順序驗證 metrics，缺、多、重複、順序不同一律拒絕，且註明增刪指標要升 `schema_version`。**MCQ 現行 `mcq-weekly-compare` 輸出已有 21 個指標**（#101 加入三個 CI 成本欄，`src/mcqreport/compare.py`）。所以「該端對 MCQ 現行 compare 輸出是否已不相容」是**未決事實**：可能是它讀的是較舊版的輸出、它並不實際讀 compare、或它已不相容。**這要由下游確認（Q-9）**，本設計不能把 #101 當作「新增指標不會壞」的證據。

**結論：這是推論（沒有看到本人原話以外的來源）**：「xxxx」與「原本那串」可能存在於本人腦中、簡報模板或尚未寫成文件的口頭設計。若下游架構師另有文件，請提供；本設計的 §3.2、§4 是在沒有它時的假設，標為「假設」。

### 1.2 取得 Before／After 所需的資料今天在哪

- 每票的 snapshot 有每個 PR 的 `head_sha` 與 `merge_commit_sha`（`src/taskquality/fetch.py:806-807`、`docs/taskquality.md:36-37`）。**沒有 base sha**，但 squash／merge 的合併 commit 第一親就是合併前的 main，`qmetrics diff --merge` 已經是這個做法（`src/qmetrics/cli.py:62-65`，`gitio.first_parent`）。
- `taskquality-report` 的 `prs[]` 不帶 `merge_commit_sha`（`score.py` 沒有輸出它）；要用就得讀 snapshot（artifact `mcq-task--…` 內有）。
- `mcq-code--<slug>--<target>--<日期>--<rev7>` artifact：`index.json` 有完整 `rev`，`qmetrics-repo.json` 有 `arch_score`、`counts`、`ratios`、`tool_version`；以 `push` 與每週排程產生，**以 commit 為鍵**（`docs/periodic.md:198`、`docs/design-notes/120-collect-code.md:112-160`）。
- **`collect-code` 現在每 repo 每 ISO 週最多保留 K＝5 份候選**（`120` §3.1「修訂」；預設 `--max-candidates-per-week 5`）。它是為了「每週取一份代表」設計的；任務 Δ 需要的是「每個已合併 PR 的兩個 commit」，數量級不同。**所以任務 Δ 不能直接用 `collect-code` 的輸出**，要有自己的取得步驟（§2.2、§5）。
- 週表：`mcq-report table` 只收 `taskquality-report` `schema_version 2`（`docs/weekly-table.md` §1），輸出頂層鍵固定、同輸入位元組相同；摘要／compare 對選填欄的先例是 #101 的三個 CI 成本欄（`docs/weekly-compare.md`「CI 成本欄（選填，#101）」）。
- 週表量級：`docs/weekly-driver.md:59` 的「約 400」是**一週的下載次數**，不是票數；票量與每票已合併 PR 數（§2.4 的 1.3）在 repo 內沒有來源，本設計把它們當**假設**，在驗收（§10.3）實測。

## 2. 決定 A：每票的 Before／After 架構品質

### 2.1 單位：逐 PR 的 Δ，不是整票的 base→last-merge

| 選項 | 做法 | 問題 |
|---|---|---|
| A1 | 該票第一個 PR 的 base → 最後一個 PR 的 merge commit，算一次 Δ | 期間其他票合併進 main 的變動全部算進這張票；高頻 repo 幾乎必然汙染 |
| **A2（建議）** | 每個**已合併** PR：Δ＝`f(合併 commit)` − `f(合併 commit 的第一親)`；票的 Δ＝各 PR 的 Δ 之和 | 歸因乾淨（squash／merge 下，第一親差只含該 PR）；代價是每 PR 兩個點 |
| A3 | A2 但只取最後一個 PR | 漏掉多 PR 票的前段改動 |

**理由**：任務分數要回答「這張票的工作讓品質變好還是變壞」；A2 是唯一能把別張票排除的做法。多 PR 票的 PR 逐個加總，被 revert 的 PR 也照算（先負後正，相加歸零）。未合併（`open`、`closed_unmerged`）的 PR 不算；票沒有已合併 PR → `arch_delta` 為 `null`，狀態 `no_merged_pr`。

**假設（待驗，列在 §8 Q-3）**：合併方式為 squash 或 merge commit，沒有 rebase-merge。rebase-merge 時 `merge_commit_sha` 只是最後一個 commit，第一親差仍然是整個 PR 的總和，所以對單一 PR 仍成立；但若一個 PR 內有多個 commit，不影響結果（我們只看合併前後兩個點）。

### 2.2 每個點的 `f(commit)` 怎麼取得

優先序（每個 commit 各自套用，結果記 `source`）：

1. **重用 code artifact**：用 `gh api` 列出 repo 的 artifact，名稱預篩 `…--<rev7>`，下載後只信 `index.json`（沿用 `120` §3.2 的 `verify_code_artifact`）。同一個 commit 同時是「前一個 PR 的 After」與「後一個 PR 的 Before」時只算一次（鏈：`after(P_k)` 常等於 `before(P_{k+1})`）。
2. **補算**：沒有 artifact（過期、當時沒跑、被 K 截掉不相關——本流程不截）→ 以 `git fetch --depth 2`（取該 commit 與第一親）後在本機跑 `qmetrics repo --rev <sha>`。需要對目標 repo 的 `contents: read`；**這一點今天的中央排程唯讀 App 是否具備未驗**（`120` §7 只確認 `commits` API；列 §8 Q-2）。
3. 兩種都不行 → 該 PR 的 Δ 為 `null`，原因 `no_artifact`／`fetch_failed`。

**可比性守衛（必要）**：兩個點的 `qmetrics-repo.json` 必須 `tool_version`、`schema_version` 與 `arch_score.formula_version` 全相同，否則 Δ 不可比。處理：不同 → 該點用目前版本重算（需要補算能力）；仍無法 → `null`，原因 `not_comparable`。因為 artifact 是不同時間、不同 `qmetrics_ref` 產的，這個守衛不能省。

**`legacy-quality-v1` 不在守衛的比對欄位內**：它由 `qmetrics-repo.json` 的 `ratios` 算出，沒有自己的版本欄；它的可比性靠 `tool_version` 間接保證（`ratios` 的定義變動必伴隨 `tool_version` 升版）。`legacy-quality-v1` 自身的公式（權重）改動則升其版本字串，並由輸出的 `formula` 區塊表達（§5.3）。

**已知副作用**：`qmetrics` 每次升版，跨越升版的 PR 會因 `tool_version` 不同而 `not_comparable`（補算可救回，但需要補算能力，Q-2）；歷史回填同理。本單**不回填歷史週**，也不做跨版本換算；`not_comparable` 的比例列為驗收項（§10.3 (a)）。

### 2.3 不可算的情形（一律 `null`，不當 0，不進分母偽裝）

每個點的 `arch_score.score` 為 `null` 時（`not_applicable`＝無 Python／無 `src`、`src_failures`、`arch.modules == 0`，見 `arch_score.py:136-137`），該 PR 的 `arch_delta` 為 `null`，原因照搬。票層：

- 所有已合併 PR 都有值 → 票 Δ＝總和，`status: "ok"`。
- 部分 PR 為 `null` → **整票 `arch_delta` 為 `null`**，`status: "partial"`，並列出可算的 PR 的和於 `partial_sum`（供人看，不進分數）。理由：缺一段會讓分數偏向「沒看到的那段」，與其半對不如明說缺。
- 全部 `null` → `null`，`status` 取第一個原因。
- 缺少時分數怎麼辦：§4.4（建議：架構部分貢獻 0 並標狀態，不改權重）。

### 2.4 額度與耗時（估計，標明推論）

- 假設（無來源，待 §10.3 實測）一週約 400 張票、平均 1.3 個已合併 PR → 約 520 PR → 最多 1,040 個點；鏈式去重後估約 600–800 個（推論，未測；去重率取決於 repo 是否連續合併）。注意 `weekly-driver.md` 的 400 是下載次數，不是票數。
- 重用 artifact：每個點 1 次列表分頁（每 repo 每週 1 次，可快取）＋1 次下載（沿用 `--min-interval 3` 約 20 次／分）→ 700 次下載約 35 分鐘；**最壞情形**（1,040 個點全不去重、全下載）約 52 分鐘。**這比 `collect-code` 的 10 分鐘大，且它必須排在全體架構週報之後**（§7）。
- 補算：每個點一次 `qmetrics repo`；單次耗時**未測**，列為驗收項目（§10.3）。
- 因此 `collect-arch-delta` 要自己有 `--min-interval`／`--min-remaining` 與 `--offline`，行為與 `collect-code` 相同（§5.2）。

## 3. 決定 B（上）：兩個品質量的定義

### 3.1 架構品質

`arch_quality(commit)` ＝ 該 commit 的 `arch_score.score`（`arch-score-v1`，0–100，數字越大越好，`null` 時不可算）。架構 Δ（每票）＝ §2 的逐 PR 差之和，單位是「分」。**不用水準（After 的分數本身）**：水準是 repo 全體的，同一個 repo 的每張票都會得到同一個大數，無法區分票的貢獻；用戶的公式也是 After−Before。

### 3.2 「原本那串」：`legacy-quality-v1`（**假設**）

本人的「原本的那串」沒有文件，最接近的是 `qmetrics repo` 既有的六個比率（`repo.py:229-236`）：`long_files`、`long_functions`、`deep_functions`、`ast_dup_functions`、`complex_functions`、`dup_lines`，每個是 `{num, den}`，越小越好。

```
可算集合 S = { i | ratio_i 非 null 且 den_i > 0 }
legacy_quality(commit) = 100 × (1 − mean_{i∈S} ratio_i)      # S 為空 → null
ratio_i = num_i / den_i
```

以 C-1 為準：六項等權（`weights.legacy_items` 各 1/6 的名義，實際為可算項的簡單平均）；den 為 0 或比率為 null 的項目不計，剩餘項目的平均即自動重新正規化。（`ratio_i ∈ [0,1]` 依賴 `num ≤ den`，實作的單元測試以斷言守住，並在 C-1 對越界輸入夾到 `[0,100]`。）

數字越大越好、範圍 0–100；與 `arch_score` 同方向與同量綱，這是它被選來當假設的主因。**替代假設（Q-1）**：「那串」指 `qmetrics diff` 的閘門計數（`crossing_1000`、`ast_dup`，必須為 0 才過）或 `smell_events`；那是「計數變化」，要定義懲罰函數才成分數。若是它，`legacy_quality` 改由 Δ 計數按權重相減，其餘（§4 的組合）不變。

### 3.3 為什麼 legacy 與 arch 用同一個 artifact

兩者都來自同一份 `qmetrics-repo.json`（`ratios`＋`arch_score`），一次下載或一次補算就得到兩個量；不增加額度。

## 4. 決定 B（下）：合成成「程式碼品質的 Δ」

**符號**：每票有 `ΔL`（legacy Δ，分）、`ΔA`（arch Δ，分）；`wL`、`wA` 是權重，`wL + wA = 1`，「架構約占一半」→ 預設 `wA = 0.5`。

### 4.1 候選 F1：原始 Δ 直接加權

```
ΔCQ = 0.5 × ΔL + 0.5 × ΔA
```

最簡單；但 `ΔA` 是整塊跳（`arch_score` 的 `cycle`、`coupling` 以模組數為分母；`cohesion` 權重 0.40，見 `arch_score.py:16-22`），典型量級比 `ΔL` 大，「占一半」只在名義上成立（§4.3）。

### 4.2 候選 F3（建議）：固定量綱常數標準化後各占一半，再乘 K

```
ΔCQ = K × ( wL × ΔL / sL  +  wA × ΔA / sA ),   wL = wA = 0.5
```

`sL`、`sA` 是**寫死的量綱常數**（單位：分）：其**取值**來自一次性的驗收實算（「一張典型票的 Δ 絕對值中位數」，只在 §10.3 的實算中出現，之後凍結成常數寫進程式；`combine` 永遠不從輸入批次計算中位數），且**有下限**：`s = max(s_frozen, floor)`，`floor` 為固定常數（建議 `floor_L = 0.05`、`floor_A = 0.10` 分，各約為對應分數 0–100 量綱上「可感知的最小變動」的量級；數值為建議，於 §10.3 實算後由本人確認並凍結）。理由：多數票不改 ratios、也不動架構，實測中位數可以恰為 0，無下限時 F3 會除以 0；下限同時避免「中位數極小導致單一小變動被放大成巨幅」。`sL`、`sA` 與 `floor` 都寫入輸出的 `formula`（§5.3）；`K` 把結果放到本人想要的任務分數量級。「占一半」解讀為「典型票上兩邊貢獻的大小各占一半」。常數由本單的驗收實算（兩個真實 repo、一季的票）定一次，然後**凍結**，改常數＝升 `formula_version`。

- 為什麼不是歷史滾動校正（F2：每週按近 N 週的中位數重算 `sL`、`sA`）：同一張票今天算與下週算會不同分，週與週不能比，且不具決定性（輸入多了一個來源）。F2 不採用。
- 上下限（飽和）：`ΔCQ` 夾在 `[−cap, +cap]`（建議 `cap`＝`K × 5`；`K＝10` 時為 50），防止一次大型整理壓倒一切；夾住時輸出 `clipped: true`。是否要夾由本人決定（D-2）。

### 4.3 合成數字示範（假設 `sL = 0.3`、`sA = 0.8`、`K = 10`、`cap = 50`（＝`K×5`，建議值）；以下數字都是合成的）

| 票 | `ΔL` | `ΔA` | F1：`0.5ΔL+0.5ΔA` | F1 中架構占比 | F3：`10×(0.5ΔL/0.3+0.5ΔA/0.8)` | F3 夾 ±50 |
|---|---|---|---|---|---|---|
| T1 兩邊都小幅進步 | +0.30 | +0.80 | +0.55 | 73% | +10.0 | +10.0 |
| T2 legacy 進步、arch 退步 | +0.30 | −0.80 | −0.25 | 160%（符號相反） | 0.0 | 0.0 |
| T3 拆掉一個循環 | 0.00 | +4.00 | +2.00 | 100% | +25.0 | +25.0（未達 cap） |
| T6 一次大型整理（示範 cap 觸發） | +1.20 | +8.00 | +4.60 | 87% | +70.0 | +50.0（`clipped`） |
| T4 legacy 退步、arch 不可算 | −0.60 | `null` | −0.30（arch 貢獻 0） | — | −10.0（arch 貢獻 0） | −10.0 |
| T5 沒有變化 | 0.00 | 0.00 | 0.00 | — | 0.0 | 0.0 |

讀法：T1 在 F1 下架構占 0.40/0.55＝73%，不是一半；F3 下 T1 的兩項各貢獻 +5.0，剛好一半。T2 顯示 F1 把「一個進步一個退步」算成淨退步，F3 算成持平（兩邊標準化後等大）。T4 顯示 `null` 的行為（§4.4）。T6 顯示 cap 觸發：F3 原值 10×(0.5×1.2/0.3＋0.5×8/0.8)＝10×(2.0＋5.0)＝70.0，夾到 `+50.0` 並輸出 `clipped: true`；`legacy_delta`／`arch_delta` 仍是未夾的 1.2、8.0。

### 4.4 `null`、零與缺值（建議）

- 兩個 Δ 都算得出：照上式。
- `ΔA` 為 `null`（§2.3）：**架構項貢獻 0，不改權重**（不把 `wL` 提到 1），輸出 `arch_status` 說明原因。理由：改權重會讓「架構算不出」的票的分數量級與別票不同，且有獎勵或處罰「算不出」的副作用；貢獻 0 對「算不出」不加獎也不加懲。**注意這不是單向保守**：F3 下 `ΔA` 缺失使這張票的進步幅度與退步幅度**都縮小**（只剩 legacy 一半的貢獻），對稱收縮，而非偏向某一方。**這與 `arch-score-v1` 內部「缺項重新正規化」的做法不同**（那是單一分數內部、為了 0–100 的可比；這裡是 Δ 的加總，沒有 0–100 的要求）。要不要改成重新正規化列為 D-3。
- `ΔL` 為 `null`（`src_failures`、無 Python，兩項通常同時不可算）：整個 `code_quality` 為 `null`（`status` 同原因），任務分數不加這一段（見 D-1 對 xxxx 的處理）。
- **常數守衛**：`sL`、`sA` 取自傳入 `constants` 的已凍結值，再取 `max(s_frozen, floor)`（不從輸入批次計算中位數），輸出的 `formula.scales` 為已套下限後的值；`floor` 必須 > 0，否則 `combine` 以錯誤拒絕（不產生 `inf`／`nan`）。
- `ΔA`＝0 且 `ΔL`＝0：`0`，狀態 `ok`（量到了、沒變，和 `null`（沒量到）不同）。
- 方向：數字越大越好；`ΔCQ > 0` 品質變好。

### 4.5 與任務分數的接法（D-1）

使用者的式子是 `任務分數 = xxxx + (After程式碼品質 − Before程式碼品質)`。MCQ 能確定提供的是括號那一項（`code_quality.delta`），`xxxx` 沒有定義。**建議：本單只輸出 `code_quality`，不輸出 `task_score`。** `task_score` 由「定義 xxxx 的那一方」組合；若本人要 MCQ 組合，另開單定義 `xxxx`（可能的來源：`clean`、`review_first_pass`、`ci_first_green` 等），本設計的輸出介面不需改（只多一個頂層組合欄）。

## 5. 決定 C：介面與版本

### 5.1 不動 `taskquality-report`

`taskquality` 保持離線、純函式、只依 snapshot（`docs/design-notes/11` §4）。arch Δ 需要連網取 artifact 或 git，不放進去。`taskquality-report` `schema_version` 維持 2，**零改動**。

### 5.2 新模組與新檔（切割）

- `src/mcqweekly/collect_arch_delta.py`（新）：讀各票 snapshot（已被 `collect` 取到的 `mcq-task--` artifact 快取）的已合併 PR，取 `merge_commit_sha`；對每個 PR 取兩個點的 `qmetrics-repo.json`（§2.2）；呼叫 `qmetrics` 的純函式（見下）算 `ΔL`、`ΔA`、組合；輸出 `arch-delta.json`。唯一做 I/O 與 gh 呼叫的模組；沿用 `_artifacts.py` 與 `pacing.py`。
- `src/qmetrics/code_quality.py`（新，純函式、無 I/O）：`legacy_quality(repo_report) → float|None`、`arch_quality(repo_report) → float|None`、`pr_delta(before_report, after_report) → dict`、`combine(deltas, constants) → dict`。放在 `qmetrics` 是因為它只讀 `qmetrics-repo.json` 的形狀；`mcqweekly`、`mcqreport` 向它取（依賴方向 `mcqweekly → qmetrics`、`mcqreport → qmetrics`，無環，與現行 `arch_weekly` 讀 `qmetrics-repo` 一致）。
- `src/mcqreport/table.py`：`build_table` 多收選填的 `arch_delta: dict | None`；`render_md` 多一欄。仍不做 I/O、不連網。
- `mcq-report table --arch-delta <arch-delta.json>`：新選填旗標，與 `--population` 同型。
- `mcq-report compare`：**v1 不改**（§5.5）。
- 不改：`mcq-report arch-weekly`（全體架構週報仍獨立：它是 repo 層水準，本單是票層 Δ；兩者共用 `qmetrics-repo.json` 但各自輸出，不互相輸入）。

### 5.3 `arch-delta.json`（新，`kind: "mcq-task-arch-delta"`，`schema_version: 1`）

```json
{
  "kind": "mcq-task-arch-delta",
  "schema_version": 1,
  "formula": {
    "code_quality": "code-quality-v1",
    "legacy": "legacy-quality-v1",
    "arch": "arch-score-v1",
    "weights": {"legacy": 0.5, "arch": 0.5},
    "scales": {"legacy": 0.3, "arch": 0.8},
    "scale_floors": {"legacy": 0.05, "arch": 0.10},
    "k": 10,
    "cap": 50
  },
  "qmetrics": {"tool_version": "0.9.0"},
  "tickets": [
    {
      "ticket": "acme/widgets#310",
      "status": "ok",
      "code_quality": {"delta": 10.0, "clipped": false, "legacy_delta": 0.3, "arch_delta": 0.8,
                        "arch_status": "ok"},
      "prs": [
        {"pr": 311, "base": "<40 碼 sha>", "head": "<40 碼 sha>", "source": ["artifact", "computed"],
         "legacy_delta": 0.3, "arch_delta": 0.8, "status": "ok"}
      ]
    }
  ]
}
```

規則：

- 不含時間戳；鍵排序、縮排 2、結尾換行；同輸入位元組相同。
- `base` 是合併 commit 的第一親，`head` 是合併 commit（完整 40 碼小寫十六進位）；`formula` 區塊記下所有常數（含 `scales`、`scale_floors`、`weights`、`k`、`cap`），**讀的人不需要看程式就知道怎麼算的**；`qmetrics.tool_version` 記兩個點使用的版本（§2.2 守衛保證相同）。
- `status`：`ok`、`partial`、`no_merged_pr`、`not_applicable`、`no_artifact`、`fetch_failed`、`not_comparable`、`src_failures`、`no_modules`。票層 `code_quality` 於 `status != ok` 時為 `null`。
- 數值輸出：沿用既有 JSON 數字（`arch_score` 已是浮點、`round_half_up(..., 2)`）；`delta` 取 `round_half_up(x, 2)`，`legacy_delta`／`arch_delta` 取 4 位，避免 `-0.0`（輸出 `0.0`）。

### 5.4 週表（`mcq-weekly-table`，`schema_version` 維持 2）

**條件式鍵（決定，D-4 的一部分）**：沒給 `--arch-delta` 時，輸出與今天**位元組完全相同**（無 `code_quality`、無新的 summary 鍵、無 `formula`）。給了之後：每列新增 `code_quality`（取自 `arch-delta.json` 的票層物件；該票不在檔內 → `null`）；`summary` 新增 `code_quality_delta`（非 `null` 列的 `delta` 之和）、`code_quality_delta_null_rows`、`arch_delta_sum`、`legacy_delta_sum`；頂層新增 `formula`（取自檔內，一律存在）。所以頂層鍵集合是「兩種固定形」，由旗標決定，同一個旗標下集合固定；這與 #80 驅動加的條件式頂層鍵（`failed_tickets` 等）同型。

**為什麼不採「`formula` 一律存在、無檔時為 null」**：那會改變既有黃金檔與所有未用新旗標的輸出位元組，與 C-8 及 §5.6 的「舊輸出位元組不變」衝突；因此二選一取條件式，並在 §6 列入 `docs/weekly-table.md`（頂層鍵集合描述：「v1→v2 頂層鍵集合相同」一條與頂層鍵說明）的修訂。

**不升版理由（建議，D-4）**：(1) 只加選填鍵，既有鍵與語意不動；先例是 #101（三個 CI 成本欄以選填方式加入同一版）；(2) 對目前已知讀取端的觀察（§1.1 末，不是契約）：它不拒多餘鍵，且只收 `schema_version` 1 與 2——**升到 3 會讓它整批拒絕，需要它先改程式並換 pin**；(3) `compare` 對混版直接拒絕，升版會切斷與歷史週表的前後對照。**代價**：「同一版」不再保證欄位集合相同，所以可比性要靠輸出內 `formula` 的完整相等判斷（§5.6；compare 本版不做，見 §5.5）。若本人要升版，需先與下游架構師排好「讀取端先收 3、再換 pin」的順序（比照該端處理 v2 的方式）。

### 5.5 `mcq-report compare`：v1 不納入 `code_quality`（H-1）

**決定（PM 裁決）：`mcq-weekly-compare` 本版不動**——`metrics` 不新增指標、輸出 `schema_version` 維持 1、`mcq-report compare` 的程式與輸出位元組不變。`code_quality` 的跨週對照在 v1 由「看兩份週表的 summary」做，不由 compare 自動比。

**理由（觀察，不是契約）**：目前已知讀取端以固定名稱清單驗證 compare 的 metrics，新增一個指標就會被整份拒絕；若只在有 `--arch-delta` 時才輸出新指標，輸出形狀隨旗標變，同樣會被拒。MCQ 現行 compare 輸出已有 21 個指標（#101），該端認 18 個——現況是否已不相容要由下游確認（§1.1 末、Q-9），所以 #101 不能當先例。

**後續另案（需與下游同步升版）**：compare 要納入 `code_quality_delta`／`arch_delta_sum`，須另開單，觸發條件為 (a) 下游確認其讀取端對 compare 的處理方式（實際讀取、版本、指標清單）且 (b) 與它排好「讀取端先收新指標清單／新 `schema_version`，再換 MCQ 輸出」的順序。屆時的形狀草案（不在本單做）：兩邊 summary 都有值、`*_null_rows` 皆 0、兩邊 `formula` 完全相同才給 `delta`，否則 `delta: null` 並帶 `formula_mismatch`；並升 `mcq-weekly-compare` 的 `schema_version`。見 D-7。

**PR-3 與下游的關係**：本修訂後 PR-3（§10.1）只改 `mcq-report table`（與文件、範例），**不涉及 compare，也不需要任何跨 repo 順序**；週表新增鍵對目前已知讀取端的觀察是被忽略（§1.1、§5.4）。若本人改決定升週表到 3 或納入 compare，才需要跨 repo 順序（讀取端先、MCQ 後，比照該端處理 v2 的方式）。

### 5.6 版本標記

- `code_quality.formula_version`＝`code-quality-v1`；`legacy-quality-v1`、`arch-score-v1` 各自的版本在 `formula` 內。任何常數（`weights`、`scales`、`k`、`cap`）改動，或兩個子公式改動，都升對應版本字串；可比性以輸出的 `formula` 完整相等判斷（compare 本版不做，後續另案用它，§5.5）。
- `qmetrics` 的 `REPO_SCHEMA_VERSION` 不動（只讀既有鍵）。`qmetrics` 的 `__version__` 因新增模組而升小版本（由實作 PR 決定，與 `mcqreport.__version__` 的規則一致）。
- 舊報告相容：缺 `code_quality` ＝ `null`；`mcq-report table` 不給 `--arch-delta` 時輸出位元組與今天完全相同（`test_table_examples.py` 的黃金檔不變）。

## 6. 要同步修訂的既有文字與相容性

| 位置 | 動作 |
|---|---|
| `docs/design-notes/109-architecture-score.md` §7 第 1、2 點（`:308-309`）與 §10.4.3 標題「並列但不合併」（`:604`）及其「資料層零耦合」一條 | 註明「由 #156 部分推翻：週表新增選填鍵 `code_quality`（內含 `arch_delta`），`arch-weekly` 輸出仍獨立」；第 3 點（不自動開單）不變 |
| `docs/design-notes/11-task-quality.md` §3.4（`:10`）、`:24`、`:451`、`:488`、Q8（`:554`）、`:559` | 加註「#156：任務層級的程式碼品質 Δ 改由週表的 `code_quality` 提供；`taskquality-report` 本身仍不含程式碼品質」 |
| `docs/weekly-table.md` §1.1、§1.2、§1.3，以及「v1→v2 頂層鍵集合相同」一條與頂層鍵說明（約 `:96-110`） | 新增 `--arch-delta`、列鍵、summary 鍵、頂層 `formula`；明寫頂層鍵集合為條件式（給了 `--arch-delta` 才有 `formula`；沒給時位元組與今天相同），與 #80 的條件式頂層鍵並列說明 |
| `docs/weekly-compare.md` | **不改**（v1 不納入 `code_quality`，D-7）；至多加一句「`code_quality` 不在 compare 內，後續另案」 |
| `docs/weekly-driver.md` | 新增 `collect-arch-delta` 與額度估計 |
| `docs/periodic.md` | 一句交叉引用 |
| README 的 Release notes | 新版說明（只加不改） |
| `tests/vectors`、`tests/fixtures`、`docs/examples/weekly-table/` | 新增合成範例，不改既有檔；舊檔位元組必須不變。`docs/examples/weekly-compare/` 不動 |
| `taskquality-report` | **不改**（`schema_version` 2、`SCHEMA_VERSION` 常數不動） |
| `mcq-weekly-table` | **不升版**（D-4）；`mcqreport` 新增選填鍵，`__version__` 小版本升 |
| `mcq-weekly-compare` | **完全不動**：指標清單、`schema_version`（1）、輸出位元組都不變 |
| 下游讀取端 | 對目前已知讀取端的觀察：週表多餘鍵被忽略（§1.1 末、§5.4）；compare 不動，故無影響。若要讀 `code_quality`，由它那端另開單；compare 的擴充需與它同步升版（D-7、Q-9） |

## 7. 決定 D：排程順序（對下游成本週報排程單的需求，不替它定時間）

要求的相依鏈（前者完成、通過後才能起後者）：

1. **全體架構週報**：各 repo 的 `code-quality-report`（`push` 與週一 cron 產生 artifact）→ `mcq-weekly collect-code`（約 10 分鐘，`weekly-driver.md` 額度估計）→ `mcq-report arch-weekly`。**這是「全體架構分數在成本週報前出」的要求。**
2. **任務 Δ**：`mcq-weekly collect`（任務 artifact，約 21 分鐘）→ `mcq-weekly collect-arch-delta`（§2.4 估 35 分鐘上下，未測）。它可以重用步驟 1 已下載的 code artifact 快取（同一個 `--work`）；只要快取共用，步驟 1 先跑會讓它的下載更少。
3. **週表**：`mcq-report table --arch-delta …`（純函式，秒級）。
4. 成本週報消費週表。

需求（寫給下游排程單的 reviewer，原樣可轉）：(a) 排程要表達步驟 1 → 3 的相依（不是同時啟動）；(b) 步驟 2 要求的 gh 權限：對各目標 repo 讀 Actions artifact（已有）＋讀 commit／contents（補算時，`§8` Q-2）；(c) 時間窗不由 MCQ 決定；MCQ 只保證各步驟在同一個 `--work` 下可 `--offline` 重跑、輸出位元組穩定。

## 8. 需要決定的事

**要本人（經 PMO）決定：**

- **D-1：`xxxx` 與「原本那串」的定義**（§1.1、§3.2、§4.5）。選項：(甲) 同意本設計假設：`legacy-quality-v1` 為六比率等權、本單只輸出 `code_quality`、不輸出 `task_score`（建議）；(乙) 「那串」另有定義（請給：由哪些指標、怎麼加權、0–100 或別的量綱），`legacy-quality-v1` 改成它；(丙) 要 MCQ 一併輸出 `task_score`，請另給 `xxxx` 的定義（可另開單，不阻擋本單）。
- **D-2：公式與量綱**（§4）。選項：F1（直接 0.5／0.5）／**F3 標準化（建議）**。若 F3：`sL`、`sA`、`K`、`cap` 的取值方式（建議：在驗收實算中以兩個真實 repo 一季票的 Δ 絕對值中位數定 `sL`、`sA`，然後凍結；`K` 與 `cap` 由本人依想要的任務分數量級定）；「約一半」要解讀為「典型票上兩項貢獻各占一半」（F3），還是「權重名義上各 0.5」（F1）。
- **D-3：`ΔA` 為 `null` 時**（§4.4）。選項：**貢獻 0、權重不變（建議）**／把權重重新正規化到 legacy 上／整個 `code_quality` 為 `null`。

**架構師的判斷點（需 PM 逐條決定）：**

- **D-4：週表不升版、新鍵條件式**（§5.4，建議）／升到 3（需下游讀取端先收 3）。含「頂層鍵集合：條件式（建議，保位元組）／`formula` 一律存在且為 null（會改所有輸出位元組）」。
- **D-5：A2（逐 PR 加總）**（§2.1，建議）。這是歸因規則，改變它會改變分數的意義。A1 的汙染風險只在**同一時段有多張票合併進同一 repo 的主線**時成立（高頻 repo 幾乎必然，低頻 repo 可能沒有）；A2 在兩種情形下都不受影響，代價是每 PR 兩個點，所以以「不依賴 repo 頻率」為由建議 A2，而不是「A1 一定汙染」。
- **D-6：partial 整票為 `null`**（§2.3，建議）／把可算部分當作結果。
- **D-7：compare 是否納入 `code_quality`、是否與如何升版**（§5.5）。選項：(甲) **本 PR 序列不做；待下游確認其讀取端對 MCQ 現行 compare 輸出（21 個指標）的相容性後另案（建議，PM 已裁決）**；(乙) 現在就升 `mcq-weekly-compare` schema 並新增指標，與下游同步（需先排跨 repo 順序）；(丙) 另立獨立比較檔，不動 compare。
- **作者提議、PM 未指示的項目**：`collect-arch-delta` 新子命令、`mcq-task-arch-delta` 新 kind、`qmetrics/code_quality.py` 新模組、`cap` 夾值、`scale_floors` 下限。都由 PM 決定是否納入。

## 9. 契約與架構清單（給實作與非作者審查者）

### 9.1 模組切割與依賴方向

| 模組 | 職責 | 不做 |
|---|---|---|
| `qmetrics/code_quality.py` | 由 `qmetrics-repo.json` 算 `legacy_quality`、`arch_quality`、逐 PR Δ、票 Δ、組合（純函式） | 不讀檔、不連網、不讀時鐘 |
| `mcqweekly/collect_arch_delta.py` | 取 snapshot 的合併 commit、取兩個點的 repo 報告（artifact 優先、補算其次）、寫 `arch-delta.json` | 不定義公式（呼叫 `qmetrics.code_quality`）；不寫週表 |
| `mcqreport/table.py` | 把 `arch-delta.json` 併進週表 | 不連網、不重算 Δ；`compare.py` 不動（D-7） |
| `taskquality/*` | 不變 | 不得 import `qmetrics.code_quality` |

依賴：`mcqweekly → qmetrics`、`mcqreport → qmetrics`、`taskquality` 不依賴它們；無環；與 109 §10.5 一致，總圖不需改。

### 9.2 SOLID 檢查

- S：公式（純）、取得（I/O）、呈現（表）三個責任各在一個模組；符合。
- O：新增常數集合與版本字串即可換公式，不改 `collect_arch_delta`；符合。
- L：不適用（無繼承）。
- I：`table.build_table` 只收一個選填 dict；`compare` 不動；符合。
- D：`collect_arch_delta` 的 gh 與 git 呼叫經既有 `Pacer`／`invoke_runner` 注入，測試用替身；`code_quality` 不依賴任何 I/O；符合。

### 9.3 被捨棄的方案

- 把 `code_quality` 放進 `taskquality-report`：會讓離線純函式依賴網路與 repo 狀態，且需升 `schema_version`（下游會拒收 3）；捨棄。
- 以 `qmetrics diff --merge`（既有）取 Δ：它給的是計數（`crossing_*`、`ast_dup`）而非 `arch_score`；且沒有 `arch_score` 的 Δ；捨棄（但 `legacy` 的替代假設 Q-1 仍可用它）。
- 重用 `collect-code` 的輸出：K＝5 的截斷不符需求（§1.2）；捨棄，只重用它的驗證與快取函式。
- 用歷史滾動校正常數（F2）：不可重現；捨棄。
- 在 `mcq-weekly-compare` 新增 `code_quality` 指標（含只在有旗標時輸出）：對目前已知讀取端的觀察會被其固定指標清單拒絕；本版捨棄，後續另案（D-7）。

### 9.4 契約（可驗收，實作報告逐條對測試名稱）

- **C-1**：`legacy_quality(report)`：六個比率中 `den>0` 的項目等權平均後 `100×(1−mean)`，結果 `[0,100]`；全部 `den` 為 0 或比率為 `null` → `None`；`counts`／`ratios` 為 `null`（`src_failures`）→ `None`。
- **C-2**：`arch_quality(report)`：回 `arch_score.score`；`arch_score.score` 為 `null` → `None`。
- **C-3**：`pr_delta(before, after)`：兩份報告的 `tool_version`、`schema_version`、`arch_score.formula_version` 任一不同 → `status: "not_comparable"`、兩個 Δ 皆 `None`；否則 `legacy_delta = L(after)−L(before)`、`arch_delta = A(after)−A(before)`，任一邊 `None` → 該 Δ `None` 並帶原因。
- **C-4**：`combine(deltas, constants)`（F3）：`s_L = max(constants.sL, floor_L)`、`s_A = max(constants.sA, floor_A)`（`sL`、`sA` 為凍結常數，不由輸入批次計算；凍結值或 floor ≤ 0 → 拒絕，不得除以 0；同一張票的結果與同批其他票無關）；`floor` ≤ 0 → 以錯誤拒絕（不輸出 `inf`／`nan`）；`delta = K×(wL×ΔL/s_L + wA×ΔA/s_A)`，`ΔA` 為 `None` 時架構項為 0（權重不變）、`arch_status` 為原因；`ΔL` 為 `None` → `code_quality` 為 `None`；`|delta| > cap` → 夾到 `±cap` 且 `clipped: true`；`ΔL`＝`ΔA`＝0 → `0.0`、`clipped: false`、`status: ok`（不是 `null`）。
- **C-5**：票層合成：各已合併 PR 的 `legacy_delta`、`arch_delta` 分別相加；任一已合併 PR 的任一 Δ 為 `None` → 該票 `status: "partial"`、`code_quality: None`、`partial_sum` 列可算部分；沒有已合併 PR → `no_merged_pr`、`None`。未合併 PR 不計。
- **C-6**：Before／After 的點取自 snapshot 的 `merge_commit_sha` 與其第一親；鏈式相同 commit 只取一次；取得順序 artifact → 補算 → `no_artifact`；每個 PR 的 `source` 逐點記錄。
- **C-7**：`arch-delta.json`：頂層鍵集合固定（見 §5.3）；`formula` 區塊含全部常數（`weights`、`scales`、`scale_floors`、`k`、`cap`；`scales` 為套下限後的值）；無時間戳；鍵排序、縮排 2、結尾換行；同輸入位元組相同。
- **C-8**：`mcq-report table`：沒給 `--arch-delta` → 輸出位元組與升級前完全相同（無 `code_quality`、無新 summary 鍵、無 `formula`）；給了 → 每列 `code_quality`（缺票 → `null`）、summary 四個新鍵（`null` 列不進和，`*_null_rows` 計數）、頂層 `formula`（一律存在）；`schema_version` 仍 2；`taskquality-report` 不是 `schema_version` 2 → 仍 exit 2（不變）。
- **C-9**：`mcq-report compare` 不變：對既有的黃金檔與範例輸出位元組不變，`metrics` 指標清單與 `schema_version`（1）不變；對含 `code_quality` 鍵與頂層 `formula` 的週表輸入（新）照常比較、新鍵被忽略、指標清單仍同現行；不因新鍵而 `bad_table`。
- **C-10**：`collect-arch-delta` 額度與離線：與 `collect-code` 同旗標與語意（`--min-interval`、`--min-remaining`、`--offline` 零 `gh` 呼叫、限流立即中止並記 `rate_limited`）；失敗隔離（一個 PR 失敗不中斷其他票）；exit code 沿用 `120` §4.1。
- **C-11**：隱私：輸出與日誌不含 token、私人路徑；公開範例與測試資料全為合成；`tests/test_public_names.py` 通過。
- **C-12**：`taskquality` 套件不 import `qmetrics.code_quality`、`taskquality-report` 的輸出位元組不變。

### 9.5 測試策略

| 層 | 驗什麼 | 替身 |
|---|---|---|
| 單元（`qmetrics/code_quality.py`） | C-1～C-5：權重變動、`null` 路徑、夾值、零 Δ、不可比 | 手寫的 `qmetrics-repo.json` 合成物 |
| 整合（`collect_arch_delta`） | C-6、C-7、C-10：有／無 base artifact、鏈式去重、補算、`no_artifact`、多 PR、限流、`--offline` | 沿用 `tests/test_weekly_collect_code.py` 的 gh 替身與假 zip；補算以假 `qmetrics` 執行器 |
| 表與 compare | C-8、C-9：無旗標位元組不變、有旗標的鍵、compare 對新週表輸入的指標清單與輸出不變 | `docs/examples/weekly-table/*` 合成新範例；compare 用既有黃金檔加一份含新鍵的合成週表 |
| 黑箱與公開 | C-11、C-12 | `tests/test_public_names.py`、匯入檢查 |

驗收門檻由 PM 定；我建議至少：C-1～C-12 全綠、既有 `tests/test_table_examples.py`、`tests/test_compare_examples.py` 位元組不變（compare 的黃金檔完全不更新）。

## 10. 實作切分與驗收

### 10.1 PR 切分（建議順序，PM 定排序）

1. **PR-1**：`qmetrics/code_quality.py`＋單元測試（C-1～C-5）。純函式，無介面影響，可獨立合併。
2. **PR-2**：`mcqweekly/collect_arch_delta.py`＋`arch-delta.json` 格式（C-6、C-7、C-10、C-11、C-12）。依賴 PR-1。
3. **PR-3**：`mcq-report table --arch-delta`＋合成範例＋文件同步（§6 的表）（C-8、C-9）。依賴 PR-1、PR-2 的檔案格式。**不涉及 compare，也不涉及下游讀取端，無跨 repo 順序**（§5.5）。
4. **PR-4（文件）**：109／11 的註記與 Release notes；可併入 PR-3。

### 10.2 `formula` 常數的取得（PR-2 之前的前置）

`sL`、`sA`、`K`、`cap` 要在 D-2 決定後才能寫入。若本人要先看數字：先以「只輸出 `legacy_delta`、`arch_delta` 兩個原始 Δ」的版本（F1/F3 的輸入）跑兩個真實 repo 一季的票，得到 Δ 分布，再決定常數（這個「先量」也是驗收的一部分）。

### 10.3 驗收

- 兩個真實專案 repo 實算（公開文件只寫「N 個專案 repo」）：一季內的票，記錄 (a) 可算比例與各 `status` 的分布（含 `not_comparable` 的比例，§2.2 已知副作用），(b) `ΔL`、`ΔA` 的絕對值中位數（定 `sL`、`sA`），(c) 每個點的補算耗時與 artifact 命中率（驗證 §2.4 的估計），(d) 全部合成後的任務層級 `code_quality.delta` 分布。
- 同一份輸入重跑兩次位元組相同；`--offline` 重跑零 `gh` 呼叫。
- 對照：一張人工檢查過的票（手算兩個點的 `qmetrics repo`）與工具輸出一致。

## 11. 給下游架構師的問題（可直接轉）

| # | 問題 | 建議預設 |
|---|---|---|
| Q-1 | 「任務分數＝xxxx＋(After 程式碼品質−Before 程式碼品質)」中的 `xxxx`、以及「程式碼品質＝(原本的那串)＋(架構品質)」的「原本那串」，下游有沒有已存在的定義（文件、簡報模板、口頭設計）？若有，請給出組成與量綱 | 沒有就用 §3.2 的 `legacy-quality-v1`（六比率等權、0–100）；本單不輸出 `task_score` |
| Q-2 | 任務 Δ 的補算需要讀目標 repo 的 commit 與內容（`git fetch --depth 2`）。中央排程使用的唯讀憑證是否具備？若沒有，是否可以只用 artifact（沒有就 `no_artifact`、不補算）？ | 只用 artifact，缺的記 `no_artifact`；補算作為第二階段 |
| Q-3 | 各目標 repo 的合併方式是 squash／merge commit，還是有 rebase-merge？是否有 PR 會直接 push 到 main 而不經 PR？ | 假設都經 PR 且第一親＝合併前 main；不符的票在實算中以 `status` 標出 |
| Q-4 | 讀取端是否打算讀週表新增的 `code_quality` 鍵？若是，**誰**組合最終任務分數、承載在週表哪個欄位或另一個檔？是否接受「週表不升版、新鍵為選填且只在給了 `--arch-delta` 時出現、`formula` 在頂層」？ | 接受；讀取端另開單時只加選填讀取，不改既有檢查 |
| Q-5 | 讀取端若要比較兩週的 `code_quality_delta`（v1 compare 不提供，D-7），是否接受「兩邊 `formula` 完全相同才可比」的規則？ | 接受 |
| Q-6 | 下游何時需要第一版數字（「全體架構分數盡量在成本週報前出」只給了相對順序）？成本週報排程能否表達「全體架構週報 → 任務 Δ → 週表 → 成本週報」的相依（§7）？任務 Δ 一步估 35 分鐘（未測），排程上限是否容得下？ | 能；不能就把任務 Δ 拆成獨立 job，下游成本週報以「該檔存在與否」分支（沒有就 `code_quality` 全 `null`、週報照出） |
| Q-7 | 假設的週量級（約 400 次下載、票量待實測），下游是否有「單一 job 時間上限」或「`gh` 額度共用」的限制，會影響 `--min-interval 3` 的假設？ | 沿用 `--min-interval 3`、`--min-remaining 2500` |
| Q-8 | `cap` 夾值是否可接受？若「分數」之後要被排名或比較，夾值會讓大型整理的票失去鑑別力 | 先夾（`K×5`）並輸出 `clipped`，不改原始 Δ 欄位（`legacy_delta`／`arch_delta` 永遠是未夾的值） |
| Q-9 | 下游讀取端是否實際讀取 `mcq-weekly-compare` 輸出？若讀，它目前 pin 的 MCQ 版本、以及它以固定 18 個指標名驗證的清單，是否與 MCQ 現行輸出（21 個指標，#101 的三個 CI 成本欄）對得上？若已不相容，是否要同步升 compare schema？ | 下游先確認是否實際讀 compare；在確認前 MCQ 本單不動 compare（D-7 甲） |

## 12. 審查回應表（第一輪，審查報告編號對照）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| compare 新指標會被下游固定指標清單拒絕 | 高 | v1 不動 compare：不加指標、不改 `schema_version`；compare 擴充列後續另案；新增 D-7、Q-9；補觀察事實 | §0-5、§1.1 末、§5.5、§6、§9.3、C-9、D-7、Q-9 |
| §4.3 夾值示範與建議（cap＝K×5）不一致 | 中 | 示範改用 cap＝50；T3 不夾；新增 T6 示範 cap 觸發 | §4.2、§4.3 |
| 正規化常數可為 0 | 中 | `s＝max(s_frozen, floor)`（常數，不由批次計算）；`floor` 常數與理由；`floor ≤ 0` 拒絕；寫入 `formula.scale_floors`；C-4 擴充 | §4.2、§4.4、§5.3、C-4、C-7 |
| 頂層鍵固定與條件式 `formula` 矛盾 | 中 | 採條件式（保位元組），明寫兩種固定形；§6 列入 `docs/weekly-table.md` 修訂 | §5.4、§6、C-8 |
| 「讀取端只取子集」列表不完整 | 中 | 改為對目前已知讀取端的觀察、非契約；補列設計中文件讀的欄位 | §1.1 末 |
| PR-3 跨 repo 順序 | 中 | PR-3 不涉及 compare 與讀取端，無跨 repo 順序；改決策時才需要 | §5.5、§10.1 |
| 歷史 `tool_version` 跨版 `not_comparable`、是否回填歷史週 | 中（缺決定） | 寫為已知副作用；不回填、不換算；比例列驗收項。未另立 D 編號（PM 裁決 D 清單為 D-1…D-7），若 PM 要升為決定請指示 | §2.2、§10.3 |
| 缺問題：誰算最終分數／承載欄位／發佈時程／pin 與指標清單 | 中 | 併入 Q-4、Q-6，新增 Q-9 | §11 |
| 「保守」用詞 | 低 | 改為對稱收縮、非單向保守 | §4.4 |
| §3.2 公式與 C-1 不一致 | 低 | 改寫為可算集合平均，以 C-1 為準 | §3.2 |
| 「400 票」來源 | 低 | 註明 400 為下載次數；票量與 1.3 為假設；列最壞約 52 分鐘 | §1.2、§2.4 |
| §1.1 下游檢索規模描述 | 低 | 改為「外部，未公開」，檢索規模移到報告 | §1.1 |
| D-5 的 A1 論證 | 低 | 精確化：只在同期多票合併時成立 | D-5 |
| `legacy-quality-v1` 不在守衛內 | 低 | 明寫靠 `tool_version` 間接保證 | §2.2 |
| num≤den 未逐項證 | 低 | 以實作斷言與 C-1 夾值守住 | §3.2 |
