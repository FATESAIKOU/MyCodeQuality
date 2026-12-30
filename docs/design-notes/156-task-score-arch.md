# #156 任務品質的程式碼分數納入架構品質：設計

- 作者：架構師（作者模式；需非作者審查者照 §9 架構清單審過，並由 協調者 向使用者說明後才實作）
- 狀態：設計第 7 版（依下游架構師對第 2 版的結構審查與對第 3、4、5、6 版的確認審查修訂，§13～§17），**未核准**。D-1、D-2、D-3 均已決（使用者 12-12：D-1 選甲、D-2 選項一、D-3 選項一）；設計仍須非作者審查者照 §9 審過。
- 依據：`FATESAIKOU/MyCodeQuality#156`；使用者 12-12 的答覆（原話經 協調者 轉述）：
  「每個任務的任務品質的程式碼分數變動也要包含架構分數（任務分數＝xxxx＋(After 程式碼品質－Before 程式碼品質)，程式碼品質＝(原本的那串)＋(架構品質)；數字越大品質越好，架構品質影響成數大概是整個程式碼品質數的一半）」；另「全體架構分數盡量在成本週報前出」。
- 現行基線：`origin/main` `77fe7eb`（`qmetrics` `REPO_SCHEMA_VERSION = 1`、`arch-score-v1`、`taskquality-report` `schema_version = 2`、`mcq-weekly-table` `schema_version = 2`）。
- 相關設計：[109 架構分數](109-architecture-score.md)、[11 任務品質](11-task-quality.md)、[120 collect-code](120-collect-code.md)。
- 公開文件：範例全部合成（`acme/widgets`）；下游讀取端只用「下游成本系統」稱呼。

## 0. 結論（先講）

1. **「任務分數」與「程式碼品質（原本的那串）」今天在 MCQ 沒有定義，下游讀取端也沒有。**（§1.1 逐項列出查過的位置。）今天存在的只有：taskquality 每票的 `clean`（布林或 `null`）與一組分項指標、`qmetrics repo` 的計數與比率、`arch_score`（0–100）。沒有任何一處把它們合成「一個數字」。**D-1 已決（使用者 12-12 選甲）**：「原本那串」＝`legacy-quality-v1`（由 `qmetrics repo` 既有六個比率等權合成的 0–100 分，§3.2）；本單只輸出 `code_quality`，**不輸出 `task_score`**（`xxxx` 不在本單）。
2. 程式碼品質＝`code-quality-v1`＝兩者加權（§4）；`task_score` 另案才定（§4.5）。
3. 每票的 Before／After：**逐個已合併 PR 取「合併 commit 的第一親」與「合併 commit」各一份 `qmetrics repo`（優先重用既有 `mcq-code--…` artifact，沒有才補算），逐 PR 的 Δ 相加**（§2.1）。不用「第一個 base 到最後一個 merge」：期間其他票的合併會混進來。
4. 數值：建議**候選 F3（以固定量綱常數把兩個 Δ 標準化後各占 0.5）**，不是把兩個原始 Δ 直接各乘 0.5（F1）。理由：arch 的 Δ 通常比 legacy 的 Δ 大、而且是整塊跳（一個循環拆掉就是一整格），F1 會讓架構實際占約七成而不是一半（§4.3 的合成數字）。**v1 用 k＝1、不夾值**（PM 裁定；D-1 甲之後不組任務分數，k 與夾值失去依據，task_score 另案時才定）。D-2 已決（使用者 12-12 選項一＝F3）；剩「`sL`、`sA` 凍結值由驗收實算定出」。D-3 已決（使用者 12-12 選項一）：結構性算不出 → 架構項 0 並標註，暫時性缺資料 → `partial`（§2.3）。
5. 介面：**只加不改**。不動 `taskquality-report`（它保持離線、純函式）；新增獨立檔 `mcq-task-arch-delta`（v1），`mcq-report table --arch-delta` 讀進來，週表（給了該旗標時）每列加選填鍵 `code_quality`；週表 `schema_version` 維持 2。**v1 不動 `mcq-weekly-compare`**：不新增指標、不改其 `schema_version`，`compare` 不納入 `code_quality`（§5.5；原因是對目前已知讀取端的觀察，該端的比較讀取以固定的指標名清單驗證，新增指標會被拒；§5.5、D-7、Q-9）。週表的新增鍵，對目前已知讀取端的觀察是多餘鍵被忽略（§1.1 末、§5.4）；升版到 3 則會被它的版本檢查拒絕（§6）。
6. 本單推翻 109 §7「不合併進任務品質分數」「不改既有 schema」兩條；§7 列出要同步修訂的文字。
7. 排程：兩條硬相依——全體架構週報早於成本週報；`collect` → `collect-arch-delta` → `table --arch-delta` 早於成本週報（§7）。這是對下游成本週報排程單的需求，不替它定時間。

## 1. 現況（我讀了什麼，附位置）

### 1.1 「任務分數」「程式碼品質」今天的定義：找不到

查過的位置與結果：

| 位置 | 內容 | 與本單的關係 |
|---|---|---|
| `docs/taskquality.md`、`src/taskquality/score.py` | 每票輸出 `clean`（`true`／`false`／`null`，`score.py:584-649`、輸出在 `:760`）與 `metrics`（一組計數與 `{num, den}` 比率） | **沒有單一分數**；`clean` 是布林 |
| `docs/design-notes/11-task-quality.md` §4.10、Q1（`:546`） | 「任務品質 A 分項＋`clean`（推薦）／B 加權合成分／C 只有 `clean`」；程式碼品質「`counts`＋`ratios`＋`findings`，不給單一分數（推薦）」 | 當時就**選了不給單一分數** |
| 同上 §3.4、`:451`、`:488`、Q8（`:554`） | 「程式碼品質是 repo 全體的分數，不掛到 ticket，不合成」；Q8「ticket 開工前後兩個 commit 的 `qmetrics repo` 差」選 A（不做） | 本單等於把 Q8 的 B 選項翻出來做 |
| `src/qmetrics/repo.py:208-241` | `qmetrics repo` 的 `counts`（八項）、`ratios`（六項 `{num, den}`）、`arch_score`（`arch-score-v1`，0–100，`src/qmetrics/arch_score.py:16-22,129-206`） | 唯一的「分數」是 `arch_score` |
| `src/qmetrics/metrics.py:328-338`（`qmetrics diff`） | 每個 base..head 的 `crossing_50`／`crossing_depth4`／`dup_windows`／`crossing_1000`／`ast_dup` 計數與 `smell_events`；`gate.py` 只把 `crossing_1000`、`ast_dup` 當閘門 | 是「計數」，不是分數 |
| 下游讀取端（外部，未公開；唯讀查閱其設計文件與程式，做字串搜尋） | 只找到與「任務分數」無關的項目（下游的其他指標，略），**沒有找到任何「任務分數」公式**。檢索規模、關鍵字與方式留在私有審查報告，不在公開文件列出 | **沒有找到任何「任務分數」公式** |

**下游讀取端對週表與 compare 的讀取方式（對目前已知讀取端的觀察，不是契約；讀取端可隨時改）：**

- 週表：目前已知的讀取程式只取週表的一部分既有欄位（下游讀取欄位，略），不拒未知鍵，只收 `schema_version` 1 與 2。
- 另有尚在設計中的下游文件，會讀週表的一組列層欄位與簡報用的品質欄（下游讀取欄位，略）。新增選填鍵對它們都不構成破壞（觀察）；但它們的範圍以其文件為準，不以本表為準。
- compare：目前已知讀取程式以固定的指標名稱清單與順序驗證 metrics（清單數量見 Q-9），缺、多、重複、順序不同一律拒絕，且註明增刪指標要升 `schema_version`。**MCQ 現行 `mcq-weekly-compare` 輸出已有 21 個指標**（#101 加入三個 CI 成本欄，`src/mcqreport/compare.py`）。所以「該端對 MCQ 現行 compare 輸出是否已不相容」是**未決事實**：可能是它讀的是較舊版的輸出、它並不實際讀 compare、或它已不相容。**這要由下游確認（Q-9）**，本設計不能把 #101 當作「新增指標不會壞」的證據。

**結論：這是推論（沒有看到使用者原話以外的來源）**：「xxxx」與「原本那串」可能尚未寫成文件（下游未定義）。**D-1 已由使用者 12-12 決定（甲）**：§3.2 的 `legacy-quality-v1` 為已決定義，本單不輸出 `task_score`。

### 1.2 取得 Before／After 所需的資料今天在哪

- 每票的 snapshot 有每個 PR 的 `head_sha` 與 `merge_commit_sha`（`src/taskquality/fetch.py:806-807`、`docs/taskquality.md:36-37`）。**沒有 base sha**，但 squash／merge 的合併 commit 第一親就是合併前的 main，`qmetrics diff --merge` 已經是這個做法（`src/qmetrics/cli.py:62-65`，`gitio.first_parent`）。
- `taskquality-report` 的 `prs[]` 不帶 `merge_commit_sha`（`score.py` 沒有輸出它）；要用就得讀 snapshot（artifact `mcq-task--…` 內有）。
- `mcq-code--<slug>--<target>--<日期>--<rev7>` artifact：`index.json` 有完整 `rev`，`qmetrics-repo.json` 有 `arch_score`、`counts`、`ratios`、`tool_version`；以 `push` 與每週排程產生，**以 commit 為鍵**（`docs/periodic.md:198`、`docs/design-notes/120-collect-code.md:112-160`）。
- **`collect-code` 現在每 repo 每 ISO 週最多保留 `candidate_cap`＝5 份候選**（`120` §3.1「修訂」；預設 `--max-candidates-per-week 5`）。它是為了「每週取一份代表」設計的；任務 Δ 需要的是「每個已合併 PR 的兩個 commit」，數量級不同。**所以任務 Δ 不能直接用 `collect-code` 的輸出**，要有自己的取得步驟（§2.2、§5）。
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

**合併方式的前提（依下游架構師審查，下游某 repo 的設定允許 rebase-merge，其他 repo 未查）**：squash 與 merge commit 下，第一親差只含該 PR（squash：合併 commit 的唯一親就是合併前 main；merge commit：第一親是合併前 main）。**rebase-merge 不成立**：N 個 commit 的 PR 被重放成 C1'…CN' 接到 main，`merge_commit_sha` 是 CN'，它的第一親是 C(N−1)'，不是合併前的 main，所以第一親差只含最後一個 commit，會**少算且不自知**（依 git 的 rebase 語意，已用本機模擬確認，見下）。單一 commit 的 rebase-merge 不受影響（CN'＝C1'，第一親就是合併前 main）。

**偵測（結構法，C-6）**：rebase 會保留每個 commit 的 (author, author date, subject)。令 N＝PR 的 commit 數（取自 `pulls/<n>/commits`，每頁 100 筆，一次呼叫即可判斷 N 是否超過上限）。**快轉合併（fast-forward，只允許 `--ff-only` 的 repo）的結果與 rebase 同形**（合併 commit 單親、N 個 commit 原樣接上），歸入同一路徑，不另立狀態。①合併 commit 的 `parents` 數 ≠ 1（merge commit）→ 直接判定不是 rebase、status 照 `ok`，**不需要列表比對**（無額外鏈查詢）；②`parents` 數 = 1 且 N > 1 → 才做結構比對：第一親鏈以「從合併 commit 起每步呼叫 `commits/<sha>` 取 `parents[0]`，共 N 步」取得（N 個 commit），與 PR 的 N 個 commit 的 (author, author date, subject) **對齊後**逐個完全相同 → `rebase_merged`（Δ 為 `None`），否則（squash：鏈上只有一個新 commit）`ok`；③N = 1 不偵測；④N 大於上限 `N_max`（**v1 取 50**）→ 不檢查、PR `status: "rebase_unchecked"`、Δ 照算（用第一親差，若實為 rebase 則少算），並在 `arch-delta.json` 的 `summary.rebase_unchecked_prs` 計數（見 §2.4 的理由與風險）。鏈在 N 步內走到無親（root）→ 視為非 rebase、`ok`。

**比對方向（M-2）**：從合併 commit 沿 `parents[0]` 取得的第一親鏈是**由新到舊**（`CN'`、`C(N−1)'`、…、`C1'`）；`pulls/<n>/commits` 的列表是**由舊到新**（`C1`、…、`CN`）。比對時必須把其中一邊反轉再逐項對齊（`鏈[i]` 對 `列表[N−1−i]`）；照字面「依序」同方向比對，rebase 的鏈與列表互為反序，**所有真正的 rebase 都會被判成 `ok`**（漏判，且不報錯）。**不用 numstat 的統計比對**：統計法對「同一行被連續改寫」的多 commit PR 會漏抓（PR 總和與最後一段差相等），已由審查者重現，且需要 git 操作。

**資料來源（GitHub API，不是 git 操作）**：PR 的 commit 列表取自 `pulls/<n>/commits`；合併 commit 的親數與第一親鏈取自 `commits/<sha>`，**逐步取回傳的 `parents[0]`**（不使用 `commits?sha=` 的列表順序：它是時間排序，不等於第一親鏈，merge commit 下會不一致，已由審查者本機模擬確認）。這是 v1 的 API 呼叫，成本與額度見 §2.4。任一步 API 取不到（失敗、被限流；限流中止後尚未處理的 PR 同）→ PR `status: "fetch_failed"`、Δ `None`，**不得當 `ok`**，且該票 `partial`、`code_quality: None`，**不是 0、不是 `ok`**（§2.3、C-5）。

**驗證（本機模擬，未對真實 GitHub 驗證）**：以臨時 git repo（PR 的每個 commit 都重寫同一行）模擬各種合併方式，用上述結構法判斷（審查者的模擬表；「列表順序 vs 第一親鏈」以 `git rev-list -n N` 近似 `commits?sha=`，屬推論）：

| 情境 | 合併 commit 的親數 | N | 結構法判定 | 列表順序 vs 第一親鏈 |
|---|---|---|---|---|
| rebase、2 個 commit、同一行連續改寫、main 未動 | 1 | 2 | `rebase_merged` | 一致 |
| rebase、2 個 commit、同一行連續改寫、main 已前進 | 1 | 2 | `rebase_merged` | 一致 |
| rebase、3 個 commit、main 已前進 | 1 | 3 | `rebase_merged` | 一致 |
| rebase、1 個 commit | 1 | 1 | `ok`（N＝1 不偵測，也不受影響） | 一致 |
| squash、2 個 commit、main 未動 | 1 | 2 | `ok` | 一致 |
| squash、3 個 commit、main 已前進 | 1 | 3 | `ok` | 一致 |
| squash、1 個 commit | 1 | 1 | `ok` | 一致 |
| 快轉（`--ff-only`）、2 個 commit | 1 | 2 | `rebase_merged`（與 rebase 同形） | 一致 |
| merge commit、2 個 commit、main 未動 | 2 | 2 | `ok`（兩個親，不比對） | **不一致** |
| merge commit、3 個 commit、main 已前進 | 2 | 3 | `ok`（兩個親，不比對） | **不一致** |

最後兩列說明為何不用列表順序、且 merge commit 不做列表比對。PR 內含 merge commit（例如「Update branch」）的 rebase 合併，N 與比對行為**未模擬**（推論：可能漏判為 `ok`，列為未驗風險，§10.3 (e)）。

**比對方向的本機驗證（本版新增；臨時 git repo，3 個 commit 的 PR、main 已前進，rebase 重放）**：PR 列表（舊→新）為 `c1、c2、c3`，第一親鏈（新→舊）為 `c3、c2、c1`；(author, author date, subject) 同方向逐項比對 → **不相同**（照字面實作會判 `ok`，漏判）；把一邊反轉對齊後 → **全部相同**，判 `rebase_merged`；同一個 PR 改以 squash 合併、同樣對齊比對 → 不相同，判 `ok`。（只用本機 git；真實 GitHub 的 API 順序與欄位未驗，見下。）

真實 GitHub 的 rebase-merge 是否保留 author date 與 subject 未驗（預期保留；若 API 回傳的 author date 與模擬不同，偵測要調整，列驗收 §10.3）。

### 2.2 每個點的 `f(commit)` 怎麼取得

**#255 修訂**：多 target 的完整規則及限制見 [255 設計](255-multi-target-delta.md)；下列歷史審查紀錄保持原樣。每個 target 各選最新未過期候選，前後 target 聯集至多一個時沿用原路徑；多個時集合須相同，否則不下載、兩維 `no_artifact`。各 target 的前後 `arch.modules` 平均作共同權重，對未捨入 Δ 加權平均；每個數須為正有限數，否則 `no_modules`。所有點的 tool/schema 版本必須一致；公式版本守衛只影響 arch。任一維缺值不做部分平均，暫時性失敗優先並使兩維皆缺值。候選清單寫入兩個 `source` 字串，依名稱排序逗號分隔。前提是 target 目錄互斥且清單完整，無法偵測兩邊同時缺失或重疊的 target；模組加權只是近似。

優先序（每個 commit 各自套用，結果記 `source`）：

1. **重用 code artifact**：用 `gh api` 列出 repo 的 artifact，名稱預篩 `…--<rev7>`，下載後只信 `index.json`（沿用 `120` §3.2 的 `verify_code_artifact`）。同一個 commit 同時是「前一個 PR 的 After」與「後一個 PR 的 Before」時只算一次（鏈：`after(P_k)` 常等於 `before(P_{k+1})`）。
2. **補算（第二階段，選配旗標，v1 不含）**：沒有 artifact → 以 `git fetch --depth 2`（取該 commit 與第一親）後在本機跑 `qmetrics repo --rev <sha>`。需要對目標 repo 的 `contents: read`；**這一點今天的排程的唯讀憑證 是否具備未驗**（`120` §7 只確認 `commits` API；列 §11 Q-2）。v1 只用 artifact（依下游架構師對 Q-2 的建議）；補算以選配旗標 `--compute-missing` 在第二階段加入，預設關。
3. 取不到 → 該 PR 的 Δ 為 `null`，原因 `no_artifact`／`fetch_failed`。

**可比性守衛（必要）**：兩個點的 `qmetrics-repo.json` 必須 `tool_version`、`schema_version` 全相同，否則兩者 Δ 皆不可比（`legacy_delta`、`arch_delta` 皆 `null`）。處理：v1（只用 artifact）→ 該 PR `null`，原因 `not_comparable`；有 `--compute-missing`（第二階段）時，不同版本的點用目前版本重算，仍無法才 `null`／`not_comparable`。artifact 是不同時間、不同 `qmetrics_ref` 產的，這個守衛不能省。**每個 PR 的 `tool_version` 記在該 PR 上**（兩個點相同；只有在 `tool_version`／`schema_version` 不同導致兩維度皆 `not_comparable` 時為 `null`；只有架構分公式版本不合時保留共用版本），不同 PR 可以是不同版本（§5.3）。

**公式版本還必須等於收集端的版本（#118；#229 修訂）**：除兩點彼此相同外，兩點的 `arch_score.formula_version` 也必須等於收集端的 `ARCH_VERSION`（即輸出的 `formula.arch`），否則**只把 `arch_delta` 設為 `null`（`arch_reason: "not_comparable"`），`legacy_delta` 仍照常計算**（`legacy-quality-v1` 只由 `ratios` 算出，與架構分公式無關；兩點的 `tool_version`、`schema_version` 仍須相同，否則兩者皆 `null`）。PR 層記 `status: "not_comparable"`、`note: "formula_mismatch"`、`tool_version` 保留兩點共用的版本（非 `null`）。沒有 `arch_score` 的報告不受此條限制。不新增狀態值或欄位，`arch-delta.json` 的 `schema_version` 維持 1，`mcq-weekly-table` 維持 2（下游讀者 `table`、`skill-effect` 皆不需升版或改鍵集合）。

**`legacy-quality-v1` 不在守衛的比對欄位內**：它由 `qmetrics-repo.json` 的 `ratios` 算出，沒有自己的版本欄；它的可比性靠 `tool_version` 間接保證（`ratios` 的定義變動必伴隨 `tool_version` 升版）。`legacy-quality-v1` 自身的公式（權重）改動則升其版本字串，並由輸出的 `formula` 區塊表達（§5.3）。

**已知副作用**：`qmetrics` 每次升版，跨越升版的 PR 會因 `tool_version` 不同而 `not_comparable`（v1 直接輸出 `null`；第二階段的補算可救回）；歷史回填同理。本單**不回填歷史週**，也不做跨版本換算；`not_comparable` 的比例列為驗收項（§10.3 (a)）。

### 2.3 不可算的情形（一律 `null`，不當 0，不進分母偽裝）

**#255 修訂**：多 target 缺少任一 target 的維度時，該維不做部分平均；暫時性失敗優先於結構性原因，任一維暫時性失敗則兩維皆置空並回票 `partial`。僅公式不合屬結構性，可保留 legacy 維度。詳見 [#255 設計](255-multi-target-delta.md)。

**先分兩類原因（H-1，PM 依 D-3 裁定）**：分界在「重試或補收資料後，結果會不會變」。**(i) 結構性、重試也不會變**：照 D-3，架構項貢獻 0，但**必須標註、不得靜默**。**(ii) 暫時性、重試可能變**：整票 `partial`、`code_quality: None`（不是 0、不是 `ok`），否則限流後的票會靜默變成 `ok` 加架構項 0，與 §2.1、§2.4 矛盾。

| PR `status` | 類別 | 理由 | 票層結果（該維度全部 PR 皆此類時） |
|---|---|---|---|
| `no_modules`、`not_applicable` | (i) 結構性 | 該 commit 本來就沒有架構分數 | arch 維度：架構項 0、`arch_status`＝原因、票 `status` 可為 `ok`（legacy 可算時） |
| `src_failures` | (i) | 同上（legacy 也不可算） | 兩維度皆不可算 → `code_quality: None`，票 `status`＝原因 |
| `not_comparable` | (i) | qmetrics 的 `tool_version`／`schema_version` 不同（兩維度皆 `null`），或只有架構分公式版本不合（#229，`note: "formula_mismatch"`，`legacy_delta` 仍算） | 兩維度皆 `None` → `code_quality: None`，票 `status`＝`not_comparable`；只有架構分公式不合時，票 `ok`＝全部已合併 PR 的 `legacy_delta` 可算、**且 `arch_delta` 全為 `None`（原因皆結構性）**、且無暫時性缺資料 → `code_quality` 有值（架構項 0、`arch_delta: null`、`arch_status` 取第一個 PR 的 arch 原因，該 PR 為公式不合時為 `not_comparable`），計入 `summary.arch_unavailable_by_reason`、週表 md 加註 `[arch0:<arch_status>]`（§5.4）；若有的 PR arch 可算、有的因公式不合為 `None` → 票 `partial`、`code_quality: null`、`partial_sum`（C-5、C-13） |
| `rebase_merged` | (i) | Δ 被刻意設為 `None`（不可信）；重跑不變 | 兩維度皆 `None`，票 `status`＝`rebase_merged` |
| `rebase_unchecked` | (i) 但 Δ 照算 | N > `N_max` 不檢查；Δ 用第一親差、視同可算（可能少算） | 不影響可算性；票層加 `flags: ["rebase_unchecked"]`、summary 計數，不得靜默（見下） |
| `fetch_failed`（含限流中止、其後未處理的 PR）、`no_artifact` | (ii) 暫時性 | 缺資料；補收或重跑後會變 | 整票 `partial`、`code_quality: None`、`partial_sum` |

**標註規則（結構性，不得靜默）**：票層 `arch_status` 為原因（非 `ok`）；`arch-delta.json` 與週表的 `summary.arch_unavailable_by_reason`（鍵＝原因字串，值＝票數；只列計數大於 0 的原因，無則 `{}`；鍵排序）統計「`code_quality` 非 `None` 但架構項為 0」的票，因此 md／summary 一眼可見有幾張票的架構項是 0 及原因。`code_quality` 為 `None` 的票（legacy 也不可算）由票層 `status`（原因）與 `code_quality_delta_null_rows` 呈現。`rebase_unchecked` 的 Δ 照算，所以不是架構項 0；票層加選填鍵 `flags`（字串陣列，無則省略；目前只有 `rebase_unchecked`），週表 md 在該票的 `code_quality` 儲存格後加註 `[rebase_unchecked]`。

每個點的 `arch_score.score` 為 `null` 時（`not_applicable`＝無 Python／無 `src`、`src_failures`、`arch.modules == 0`，見 `arch_score.py:147`），該 PR 的 `arch_delta` 為 `null`，原因照搬；`legacy_delta` 同理（`counts`／`ratios` 為 `null`）。**票層逐維度（legacy、arch 各自）判定**，只看該維度在各已合併 PR 的 Δ：

- **全可算**（每個已合併 PR 的該維度 Δ 都非 `null`）→ 該維度票 Δ＝總和。
- **同維度部分可算**（有的 PR 可算、有的 `null`）→ 該維度票 Δ 為 `null`，票 `status: "partial"`、`code_quality: null`，可算 PR 的和列於 `partial_sum`（供人看，不進分數）。理由：缺一段會讓分數偏向「沒看到的那段」，與其半對不如明說缺。
- **同維度全不可算，且原因都是結構性**（每個已合併 PR 的該維度 Δ 都 `null`，且沒有任何 PR 屬暫時性缺資料；原因見上表）→ 該維度票 Δ 為 `null`，原因取第一個 PR 的原因，處理照 §4.4：arch 維度 → 架構項貢獻 0、輸出 `arch_status`（票 `status` 仍可為 `ok`，這是 T4）；legacy 維度 → 整票 `code_quality: null`，票 `status` 同該原因。
- **任一已合併 PR 屬缺資料**（`fetch_failed`／`no_artifact`）→ 整票 `partial`、`code_quality: null`（不論其他 PR 是否可算、不論該維度是否全不可算）；可算 PR 的和列於 `partial_sum`（沒有可算 PR 則為 `null`）。這條優先於上面的「全不可算」條。
- 任一維度為「同維度部分可算」時整票 `partial`（優先於「全不可算」條）。
- 缺少時分數怎麼辦：§4.4。

### 2.4 額度與耗時（估計，標明推論）

**#255 修訂**：以下原估計以單 target 為基礎；多 target 共同集合大小 T 時，無快取最多下載 2T 份，較原多 2(T−1) 份，跨 PR 的 artifact ID 快取可去重。集合不一致不下載；列表仍每 repo 一次，PR／commit 查詢數不增加。T 無新增上限，實際成本依 target 數變動。

- 假設（無來源，待 §10.3 實測）一週約 400 張票、平均 1.3 個已合併 PR → 約 520 PR → 最多 1,040 個點；鏈式去重後估約 600–800 個（推論，未測；去重率取決於 repo 是否連續合併）。注意 `weekly-driver.md` 的 400 是下載次數，不是票數。
- **rebase 偵測的 API 呼叫（v1，本版重算）**：**判定 N 要對每個已合併 PR 查一次 `pulls/<n>/commits`**（不查就不知道 N；上一版只算了多 commit 的 PR，漏了其餘）。**另外每個已合併 PR 要查一次 `commits/<merge_sha>`**（取 base＝第一親，並讀親數；`pulls/<n>/commits` 回的是 PR 分支上的 commit，不含合併 commit 的親，上一版漏算這一項）。N 大於 1 且 ≤ `N_max`（50）的 PR，再做鏈查詢：merge commit（2 個親）0 次額外（上一次 `commits/<merge_sha>` 已見親數）；單親（squash、rebase、快轉都是單親）鏈共 N 步，**但第一步就是上述的 `commits/<merge_sha>`，不重複計**，額外只有 N−1 次。N > `N_max` 的 PR 不做鏈查詢（`rebase_unchecked`）。
  - 假設（無來源，待 §10.3 實測）：約 520 個已合併 PR；約三成多 commit（≈156 個）、平均 N＝3、全當單親（保守）。**估計**：520（`pulls/<n>/commits` 判定 N）＋520（`commits/<merge_sha>` 取 base 與親數）＋156×(3−1)（鏈的其餘步）＝520＋520＋312＝**1,352 次**，`--min-interval 3` 約 1,352×3÷60＝**67.6 分鐘**。（上一版寫 988 次、49.4 分鐘，漏算 base 查詢 520 次；更早 624 次、310 次。）
  - **上限（有 `N_max` 才成立）**：呼叫數 ≤ 2P＋Σ(min(Nᵢ, 50)−1)（P＝已合併 PR 數；和只對單親且 N>1 的 PR 取）。以同一組假設（156 個多 commit PR 全是單親且 N 全達上限）：2×520＋156×49＝1,040＋7,644＝**8,684 次，約 434.2 分鐘**（8,684×3÷60）。這是理論上限，不是預期值；實際由 `--min-remaining` 與限流立即中止（C-10）擋住，被擋的 PR 記 `fetch_failed`、票 `partial`，不會靜默算出分數。
  - **`N_max`＝50 的理由與風險（PM 裁定）**：沒有 N 的上限就沒有呼叫數上限（一個 40 commit 的 PR 就多 +37 次）。超過 50 個 commit 的 PR 預期極少見，且多半是長壽分支、常以 merge 或 squash 合併（推論，無來源，待 §10.3 (e) 實測）。風險：超過 50 個 commit 又被 rebase／快轉合併的 PR 不會被偵測，Δ 只含最後一個 commit 的變動（少算，不自知）；緩解：狀態 `rebase_unchecked` 讓它可見，`summary.rebase_unchecked_prs` 計數，§10.3 (e) 驗收時看比例。
  - **候選優化（不在 v1）**：`src/taskquality/fetch.py:703` 在 `collect` 時已對每個 PR 抓取 commit 列表，但 `fetch.py:806-815` 的 snapshot 只存 `head_sha` 與 `merge_commit_sha`；日後可在 snapshot 加選填鍵（commit 數與每個 commit 的 author／date／subject），`collect-arch-delta` 直接讀，省下 520 次 `pulls/<n>/commits`（N＝1 的 PR 也不必再查；N>1 時仍需逐 commit 欄位，不能靠 `commits` 計數取代）。這屬 snapshot 契約變更（§5.1「`taskquality` 零改動」不再成立），**另案**，v1 不做。
  - **以 `pulls/<n>` 取代 N 判定的結論（v1 不採用／日後優化）**：`pulls/<n>` 回應含 `commits` 計數與 `merge_commit_sha`，但現有 `fetch.py:631-664` 只在 `collect` 內讀它，snapshot 只存 `head_sha`、`merge_commit_sha`，`collect-arch-delta` 取不到；若在 `collect-arch-delta` 另查 `pulls/<n>` 仍是每 PR 一次，與 `pulls/<n>/commits` 呼叫數相同、無節省；且它不給 base（`base.sha` 是 PR 建立或最後同步時的 base 分支位置，不是合併 commit 的第一親，rebase／squash 後不可信），所以 `commits/<merge_sha>` 省不掉。**採「日後優化」**（與上一項同屬 snapshot 變更，另案）；v1 **照 1,352 次算，不放寬偵測**。
  - 額度處理：沿用 `--min-remaining`（§5.2、C-10）與限流立即中止（等價於呼叫數上限）；中止或單步取不到 → 該 PR `fetch_failed`（Δ `None`），票 `partial`、`code_quality: None`（§2.3）。計入 `collect-arch-delta` 的額度與耗時（§10.3 驗收）。
- 重用 artifact：每個點 1 次列表分頁（每 repo 每週 1 次，可快取）＋1 次下載（沿用 `--min-interval 3` 約 20 次／分）→ 700 次下載約 35 分鐘（加偵測估計約 103 分鐘）；**最壞情形**（1,040 個點全不去重、全下載）約 52 分鐘（加偵測估計約 120 分鐘）。（偵測的理論上限見上，不併入這兩個數字。）**這比 `collect-code` 的 10 分鐘大；它與全體架構週報沒有資料相依，只需兩者都早於成本週報**（§7）。
- 補算（第二階段選配）：每個點一次 `qmetrics repo`；單次耗時**未測**，列為驗收項目（§10.3）。v1 只下載 artifact，因此 v1 的 artifact 命中率直接決定可算比例，列為驗收項。
- 因此 `collect-arch-delta` 要自己有 `--min-interval`／`--min-remaining` 與 `--offline`，行為與 `collect-code` 相同（§5.2）。

## 3. 決定 B（上）：兩個品質量的定義

### 3.1 架構品質

`arch_quality(commit)` ＝ 該 commit 的 `arch_score.score`（`arch-score-v2`，0–100，數字越大越好，`null` 時不可算）。架構 Δ（每票）＝ §2 的逐 PR 差之和，單位是「分」。**不用水準（After 的分數本身）**：水準是 repo 全體的，同一個 repo 的每張票都會得到同一個大數，無法區分票的貢獻；用戶的公式也是 After−Before。

### 3.2 「原本那串」：`legacy-quality-v1`（D-1 已決，使用者 12-12 選甲）

使用者的「原本的那串」沒有文件，最接近的是 `qmetrics repo` 既有的六個比率（`repo.py:229-236`）：`long_files`、`long_functions`、`deep_functions`、`ast_dup_functions`、`complex_functions`、`dup_lines`，每個是 `{num, den}`，越小越好。

```
可算集合 S = { i | ratio_i 非 null 且 den_i > 0 }
legacy_quality(commit) = 100 × (1 − mean_{i∈S} ratio_i)      # S 為空 → null
ratio_i = num_i / den_i
```

以 C-1 為準：六項等權（實際為可算項的簡單平均）；den 為 0 或比率為 null 的項目不計，剩餘項目的平均即自動重新正規化。（`ratio_i ∈ [0,1]` 依賴 `num ≤ den`，實作的單元測試以斷言守住，並在 C-1 對越界輸入夾到 `[0,100]`。）

數字越大越好、範圍 0–100；與 `arch_score` 同方向與同量綱。**替代假設（Q-1）不採**：「那串」指 `qmetrics diff` 的閘門計數（`crossing_1000`、`ast_dup`）或 `smell_events` 的做法，已由 D-1 選甲排除；若使用者日後另給定義，`legacy_quality` 換成它並升版本字串（`legacy-quality-v2`），其餘（§4 的組合）不變。

### 3.3 為什麼 legacy 與 arch 用同一個 artifact

兩者都來自同一份 `qmetrics-repo.json`（`ratios`＋`arch_score`），一次下載或一次補算就得到兩個量；不增加額度。

## 4. 決定 B（下）：合成成「程式碼品質的 Δ」

**符號**：每票有 `ΔL`（legacy Δ，分）、`ΔA`（arch Δ，分）；`wL`、`wA` 是權重，`wL + wA = 1`，「架構約占一半」→ 預設 `wA = 0.5`。

### 4.1 候選 F1：原始 Δ 直接加權

```
ΔCQ = 0.5 × ΔL + 0.5 × ΔA
```

最簡單；但 `ΔA` 是整塊跳（`arch_score` 的 `cycle`、`coupling` 以模組數為分母；`cohesion` 權重 0.40，見 `arch_score.py:16-22`），典型量級比 `ΔL` 大，「占一半」只在名義上成立（§4.3）。

### 4.2 候選 F3（建議）：固定量綱常數標準化後各占一半（v1：k＝1、不夾值）

```
ΔCQ = k × ( wL × ΔL / sL  +  wA × ΔA / sA ),   k = 1,  wL = wA = 0.5
```

`sL`、`sA` 是**寫死的量綱常數**（單位：分）：其**取值**來自一次性的驗收實算（「一張典型票的 Δ 絕對值中位數」，只在 §10.3 的實算中出現，之後凍結成常數寫進程式；`combine` 永遠不從輸入批次計算中位數），且**有下限**：`s = max(s_frozen, floor)`，`floor` 為固定常數（建議 `floor_L = 0.05`、`floor_A = 0.10` 分，各約為對應分數 0–100 量綱上「可感知的最小變動」的量級；數值為建議，於 §10.3 實算後由使用者確認並凍結）。理由：多數票不改 ratios、也不動架構，實測中位數可以恰為 0（凍結值 0 合法，由 `max` 接住），無下限時 F3 會除以 0；下限同時避免「中位數極小導致單一小變動被放大成巨幅」。`sL`、`sA` 與 `floor` 都寫入輸出的 `formula`（§5.3）。「占一半」解讀為「典型票上兩邊貢獻的大小各占一半」。常數由本單的驗收實算（兩個真實 repo、一季的票）定一次，然後**凍結**，改常數＝升 `formula_version`。

- 為什麼不是歷史滾動校正（F2：每週按近 N 週的中位數重算 `sL`、`sA`）：同一張票今天算與下週算會不同分，週與週不能比，且不具決定性（輸入多了一個來源）。F2 不採用。
- **k 與夾值（PM 裁定）**：v1 用 `k = 1`、**不夾值**，取消原先的 `cap` 與 `clipped`（輸出與 C-4 都不再有）。原因：k 與 cap 的理由（把結果放到任務分數量級、防止一次大型整理壓倒任務分數）都建立在「會組成任務分數」上；D-1 已決為本單不輸出 `task_score`，它們失去依據，而日後改 k 或 cap 會升 `formula_version` 讓前後資料不能比。`formula.k` 保留並固定為 `1`，且**確實乘進公式**（`ΔCQ = k × (…)`；讓版本化的常數集合完整；非 1 就是另一個公式版本）。`task_score` 另案時，才在組合層定 k 與 cap。

### 4.3 合成數字示範（假設 `sL = 0.3`、`sA = 0.8`、`k = 1`、不夾值；以下數字都是合成的）

| 票 | `ΔL` | `ΔA` | F1：`0.5ΔL+0.5ΔA` | F1 中架構占比 | F3：`0.5ΔL/0.3+0.5ΔA/0.8` |
|---|---|---|---|---|---|
| T1 兩邊都小幅進步 | +0.30 | +0.80 | +0.55 | 73% | +1.0 |
| T2 legacy 進步、arch 退步 | +0.30 | −0.80 | −0.25 | 160%（符號相反） | 0.0 |
| T3 拆掉一個循環 | 0.00 | +4.00 | +2.00 | 100% | +2.5 |
| T4 legacy 退步、arch 結構性不可算（全部 PR 的 arch 都 `null`，原因為 `no_modules`／`not_applicable`，C-5 (b)） | −0.60 | `null` | −0.30（arch 貢獻 0） | — | −1.0（arch 貢獻 0） |
| T5 沒有變化 | 0.00 | 0.00 | 0.00 | — | 0.0 |
| T6 一次大型整理（不夾值，大值照實輸出） | +1.20 | +8.00 | +4.60 | 87% | +7.0 |
| T7 限流中止：票的所有 PR 都 `fetch_failed`（缺資料，C-5 (c)） | `null` | `null` | `null`（票 `partial`） | — | `null`（票 `partial`，**不是**只算 legacy 的值，也不是 0） |

讀法：T1 在 F1 下架構占 0.40/0.55＝73%，不是一半；F3 下 T1 的兩項各貢獻 +0.5，剛好一半。T2 顯示 F1 把「一個進步一個退步」算成淨退步，F3 算成持平（兩邊標準化後等大）。T4 顯示 `null` 的行為（§4.4）：它是 C-5 (b)（同維度全為**結構性**不可算）與 C-4 的測試案例；T7 是對照：同樣「算不出」，但原因是缺資料，所以整票 `partial`、`code_quality` 為 `null`，不走架構項 0（C-5 (c)）。T6 顯示不夾值：F3＝0.5×1.2/0.3＋0.5×8/0.8＝2.0＋5.0＝7.0，照實輸出。

### 4.4 `null`、零與缺值（建議）

- 兩個 Δ 都算得出：照上式。
- `ΔA` 為 `null` 且原因為結構性（§2.3；缺資料不在此列，那是整票 `partial`）：**架構項貢獻 0，不改權重**（不把 `wL` 提到 1），輸出 `arch_status` 說明原因。理由：改權重會讓「架構算不出」的票的分數量級與別票不同，且有獎勵或處罰「算不出」的副作用；貢獻 0 對「算不出」不加獎也不加懲。**注意這不是單向保守**：F3 下 `ΔA` 缺失使這張票的進步幅度與退步幅度**都縮小**（只剩 legacy 一半的貢獻），對稱收縮，而非偏向某一方。**這與 `arch-score-v2` 內部「缺項重新正規化」的做法不同**（那是單一分數內部、為了 0–100 的可比；這裡是 Δ 的加總，沒有 0–100 的要求）。權重不改為 D-3 已決（使用者 12-12 選項一）。
- `ΔL` 為 `null`（`src_failures`、無 Python，兩項通常同時不可算）：整個 `code_quality` 為 `null`（`status` 同原因）。本單不輸出任務分數（D-1 已決）。
- **常數守衛**：`sL`、`sA` 取自傳入 `constants` 的已凍結值，再取 `max(s_frozen, floor)`（不從輸入批次計算中位數），輸出的 `formula.scales` 為已套下限後的值。只拒絕 `floor ≤ 0`、凍結值為負數或非有限值（`nan`／`inf`），一律以錯誤拒絕（不產生 `inf`／`nan`）；**凍結值恰為 0 合法**，照 `max` 處理（結果＝`floor`）。
- `ΔA`＝0 且 `ΔL`＝0：`0`，狀態 `ok`（量到了、沒變，和 `null`（沒量到）不同）。
- 方向：數字越大越好；`ΔCQ > 0` 品質變好。

### 4.5 與任務分數的接法（D-1）

**D-1 已決（使用者 12-12 選甲）**：本單只輸出 `code_quality`，不輸出 `task_score`。使用者的式子是 `任務分數 = xxxx + (After程式碼品質 − Before程式碼品質)`；MCQ 提供括號那一項（`code_quality.delta`），`xxxx` 沒有定義、不在本單。`task_score` 另案：由定義 `xxxx` 的那一方組合，或另開單定義（可能的來源：`clean` 與各分項指標）；本設計的輸出介面不需改（只多一個頂層組合欄），屆時才定 k 與夾值。

## 5. 決定 C：介面與版本

### 5.1 不動 `taskquality-report`

`taskquality` 保持離線、純函式、只依 snapshot（`docs/design-notes/11` §4）。arch Δ 需要連網取 artifact 或 git，不放進去。`taskquality-report` `schema_version` 維持 2，**零改動**。

### 5.2 新模組與新檔（切割）

- `src/mcqweekly/collect_arch_delta.py`（新）：讀各票 snapshot（已被 `collect` 取到的 `mcq-task--` artifact 快取）中屬於本票 report 已合併者（#211）的 PR，取 `merge_commit_sha`；對每個 PR 取兩個點的 `qmetrics-repo.json`（§2.2）；呼叫 `qmetrics` 的純函式（見下）算 `ΔL`、`ΔA`、組合；輸出 `arch-delta.json`。唯一做 I/O 與 gh 呼叫的模組；沿用 `_artifacts.py` 與 `pacing.py`。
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
  "window": {"from": "2026-12-04T00:00:00Z", "to": "2026-12-11T00:00:00Z"},
  "formula": {
    "code_quality": "code-quality-v1",
    "legacy": "legacy-quality-v1",
    "arch": "arch-score-v2",
    "weights": {"legacy": 0.5, "arch": 0.5},
    "scales": {"legacy": 0.3, "arch": 0.8},
    "scale_floors": {"legacy": 0.05, "arch": 0.10},
    "k": 1
  },
  "qmetrics": {"tool_versions": ["0.9.0"]},
  "summary": {"arch_unavailable_by_reason": {}, "rebase_unchecked_prs": 0},
  "tickets": [
    {
      "ticket": "acme/widgets#310",
      "status": "ok",
      "code_quality": {"delta": 1.0, "legacy_delta": 0.3, "arch_delta": 0.8,
                        "arch_status": "ok"},
      "prs": [
        {"pr": 311, "base": "<40 碼 sha>", "head": "<40 碼 sha>", "source": ["artifact:src", "artifact:src"],
         "tool_version": "0.9.0", "legacy_delta": 0.3, "arch_delta": 0.8, "status": "ok"}
      ]
    }
  ]
}
```

規則：

- **#255 source**：多 target 每邊列出字典序候選名稱，以 `artifact:` 開頭並用逗號分隔，空邊為 `none`；取得清單後即使下載失敗或限流也保留。這是候選清單，非成功下載保證。外部若將冒號後視為單一 target，須先確認相容性；schema 仍為 1。
- 不含時間戳；鍵排序、縮排 2、結尾換行；同輸入位元組相同。
- `window` 與輸入的 `collect` 同值（`from`／`to`，同 `taskquality-report` 的 `window`）；`mcq-report table --arch-delta` 用它做週別守衛（C-8）。
- `base` 是合併 commit 的第一親，`head` 是合併 commit（完整 40 碼小寫十六進位）；`formula` 區塊記下所有常數（含 `scales`、`scale_floors`、`weights`、`k`），**讀的人不需要看程式就知道怎麼算的**。
- **`tool_version` 在每個 PR 上**（兩個點相同，§2.2 守衛保證；只有在 `tool_version`／`schema_version` 不同導致兩維度皆 `not_comparable` 時為 `null`，只有架構分公式版本不合時保留共用版本）；頂層 `qmetrics.tool_versions` 是檔內各 PR 非 `null` 的 `tool_version` 去重後排序的集合（供人看，不做判斷）。
- 頂層 `summary.rebase_unchecked_prs`：檔內 `status` 為 `rebase_unchecked` 的 PR 數（整數，無則 0；§2.1 ④）。
- 頂層 `summary.arch_unavailable_by_reason`：物件，鍵＝票層 `arch_status`（非 `ok`）的原因、值＝`code_quality` 非 `null` 而架構項為 0 的票數；只列大於 0 者，無則 `{}`（§2.3，D-3 的標註）。
- 票層選填鍵 `flags`（字串陣列）：目前只有 `rebase_unchecked`（該票有 PR 的 `status` 為 `rebase_unchecked`）；無則省略。
- PR 層 `status`：`ok`、`no_artifact`、`fetch_failed`、`not_comparable`、`src_failures`、`no_modules`、`not_applicable`、`rebase_merged`、`rebase_unchecked`（§2.1、C-6；`rebase_unchecked` 的 Δ 照算、視同可算）。票層 `status`：`ok`、`partial`、`no_merged_pr`，或 legacy 維度全為結構性不可算時取該 PR 層原因（含 `not_comparable`、`rebase_merged`）。任何 PR 為暫時性缺資料（`fetch_failed`／`no_artifact`）→ 票 `partial`（§2.3）。票層 `code_quality` 於票層 `status != ok` 時為 `null`；票層 `status == ok` 而 `arch_status != ok`（arch 全不可算，§2.3 第三條）時，`code_quality` 有值、架構項貢獻 0。
- 數值輸出：沿用既有 JSON 數字（`arch_score` 已是浮點、`round_half_up(..., 2)`）；`delta` 取 `round_half_up(x, 2)`，`legacy_delta`／`arch_delta` 取 4 位，避免 `-0.0`（輸出 `0.0`）。

### 5.4 週表（`mcq-weekly-table`，`schema_version` 維持 2）

**條件式鍵（決定，D-4 的一部分）**：沒給 `--arch-delta` 時，輸出與今天**位元組完全相同**（無 `code_quality`、無新的 summary 鍵、無 `formula`、`render_md` 無新欄）。給了之後：每列新增 `code_quality`（取自 `arch-delta.json` 的票層物件；該票不在檔內 → `null`）；`render_md` 多一欄，欄名固定為 `code_quality`；`summary` 新增 `code_quality_delta`、`code_quality_delta_null_rows`、`arch_delta_sum`、`legacy_delta_sum`、`arch_unavailable_by_reason`（由各列 `code_quality.arch_status` 非 `ok` 者計數，格式同 §5.3）；`render_md` 的 `code_quality` 儲存格於 `arch_status` 非 `ok` 時加註 `[arch0:<原因>]`，有 `flags` 時加註 `[<flag>]`；頂層新增 `formula`（取自檔內，一律存在）。**`--arch-delta` 的 `window` 與週表的 `window` 不同 → exit 2，不輸出**（防止併入別週的檔）。所以頂層鍵集合是「兩種固定形」，由旗標決定，同一個旗標下集合固定；這與 #80 驅動加的條件式頂層鍵（`failed_tickets` 等）同型。

**`summary` 加總規則（固定，同輸入位元組相同）**：`code_quality_delta`、`arch_delta_sum`、`legacy_delta_sum` 都只加總 **`code_quality` 非 `null` 的列**（`arch_delta` 於 `arch_status != ok` 的列為 `null`，不計入 `arch_delta_sum`）；`code_quality_delta_null_rows` ＝ `code_quality` 為 `null` 的列數。加總以十進位精確運算加總各列已輸出的值（`delta` 為 2 位、`legacy_delta`／`arch_delta` 為 4 位），最後各自 `round_half_up` 到 2、4、4 位；不夾值，所以三者之間沒有夾值造成的不一致（逐列捨入的差異除外，不要求 `code_quality_delta` 等於另兩者的加權組合）。

**為什麼不採「`formula` 一律存在、無檔時為 null」**：那會改變既有黃金檔與所有未用新旗標的輸出位元組，與 C-8 及 §5.6 的「舊輸出位元組不變」衝突；因此二選一取條件式，並在 §6 列入 `docs/weekly-table.md`（頂層鍵集合描述：「v1→v2 頂層鍵集合相同」一條與頂層鍵說明）的修訂。

**不升版理由（建議，D-4）**：(1) 只加選填鍵，既有鍵與語意不動；先例是 #101（三個 CI 成本欄以選填方式加入同一版）；(2) 對目前已知讀取端的觀察（§1.1 末，不是契約）：它不拒多餘鍵，且只收 `schema_version` 1 與 2——**升到 3 會讓它整批拒絕，需要它先改程式並換 pin**；(3) `compare` 對混版直接拒絕，升版會切斷與歷史週表的前後對照。**代價**：「同一版」不再保證欄位集合相同，所以可比性要靠輸出內 `formula` 的完整相等判斷（§5.6；compare 本版不做，見 §5.5）。若使用者要升版，需先與下游架構師排好「讀取端先收 3、再換 pin」的順序（比照該端處理 v2 的方式）。

### 5.5 `mcq-report compare`：v1 不納入 `code_quality`（H-1）

**決定（PM 裁決）：`mcq-weekly-compare` 本版不動**——`metrics` 不新增指標、輸出 `schema_version` 維持 1、`mcq-report compare` 的程式與輸出位元組不變。`code_quality` 的跨週對照在 v1 由「看兩份週表的 summary」做，不由 compare 自動比。

**理由（觀察，不是契約）**：目前已知讀取端以固定名稱清單驗證 compare 的 metrics，新增一個指標就會被整份拒絕；若只在有 `--arch-delta` 時才輸出新指標，輸出形狀隨旗標變，同樣會被拒。MCQ 現行 compare 輸出已有 21 個指標（#101），該端認固定清單（數量見 Q-9）——現況是否已不相容要由下游確認（§1.1 末、Q-9），所以 #101 不能當先例。

**後續另案（需與下游同步升版）**：compare 要納入 `code_quality_delta`／`arch_delta_sum`，須另開單，觸發條件為 (a) 下游確認其讀取端對 compare 的處理方式（實際讀取、版本、指標清單）且 (b) 與它排好「讀取端先收新指標清單／新 `schema_version`，再換 MCQ 輸出」的順序。屆時的形狀草案（不在本單做）：兩邊 summary 都有值、`*_null_rows` 皆 0、兩邊 `formula` 完全相同才給 `delta`，否則 `delta: null` 並帶 `formula_mismatch`；並升 `mcq-weekly-compare` 的 `schema_version`。見 D-7。

**PR-3 與下游的關係**：本修訂後 PR-3（§10.1）只改 `mcq-report table`（與文件、範例），**不涉及 compare，也不需要任何跨 repo 順序**；週表新增鍵對目前已知讀取端的觀察是被忽略（§1.1、§5.4）。若使用者改決定升週表到 3 或納入 compare，才需要跨 repo 順序（讀取端先、MCQ 後，比照該端處理 v2 的方式）。

### 5.6 版本標記

- `code_quality.formula_version`＝`code-quality-v1`；`legacy-quality-v1`、`arch-score-v2` 各自的版本在 `formula` 內。任何常數（`weights`、`scales`、`scale_floors`、`k`）改動，或兩個子公式改動，都升對應版本字串；可比性以輸出的 `formula` 完整相等判斷（compare 本版不做，後續另案用它，§5.5）。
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

## 7. 排程

要求兩條**硬**相依（前者完成、通過後才能起後者；兩條互相獨立）：

- **(i) 全體架構週報早於成本週報**：各 repo 的 `code-quality-report`（`push` 與週一 cron 產生 artifact）→ `mcq-weekly collect-code`（約 10 分鐘，`weekly-driver.md` 額度估計）→ `mcq-report arch-weekly`。這是「全體架構分數在成本週報前出」的要求。
- **(ii) 任務 Δ 鏈早於成本週報**：`mcq-weekly collect`（任務 artifact，約 21 分鐘）→ `mcq-weekly collect-arch-delta`（§2.4 估 35 分鐘上下，加偵測估計約 103 分鐘，未測）→ `mcq-report table --arch-delta …`（純函式，秒級）→ 成本週報消費週表。**`collect-arch-delta` 必須與 `collect` 在同一個工作目錄（同一個 `--work`、同一個 job）**：它的輸入是 `collect` 取到的任務快照（§5.2），不是 `collect-code` 或 `arch-weekly` 的輸出。

**選配（不列為要求）**：(i) 與 (ii) 之間沒有資料相依。`collect-code` 與 `collect-arch-delta` 若共用同一個 `--work`，後者可重用前者已下載的 code artifact 快取而省下載；各自獨立的 job（工作目錄不共用）也完全可行，只是多下載。

需求（寫給下游排程單的 reviewer，原樣可轉）：(a) 排程要表達 (i)、(ii) 兩條相依（不是同時啟動）；(b) `collect-arch-delta` 要求的 gh 權限：對各目標 repo 讀 Actions artifact（已有）；補算（第二階段選配，§2.2）才要讀 commit／contents（Q-2）；(c) 時間窗不由 MCQ 決定；MCQ 只保證各步驟在同一個 `--work` 下可 `--offline` 重跑、輸出位元組穩定；(d) **下游自行處理**：週表 job 現有的時間上限是否容得下 `collect`（約 21 分鐘）加 `collect-arch-delta`（估 35～52 分鐘，加偵測估計約 103～120 分鐘，未測），以及是否拆 job 或調整時段，依下游架構師審查的觀察需要下游另開單調整，MCQ 不替它定。

## 8. 需要決定的事

**要使用者（經 協調者）決定：**

- **D-1：`xxxx` 與「原本那串」的定義——已決（使用者 12-12 選甲）**：`legacy-quality-v1` 為六比率等權的 0–100 分；本單只輸出 `code_quality`，不輸出 `task_score`（§1.1、§3.2、§4.5）。
- **D-2：公式與量綱——已決（使用者 12-12，選項一）**：「先換算成同一把尺再各占一半」＝F3 標準化（§4.2）；k＝1、不夾值（PM 裁定）；`sL`、`sA` 的凍結值由驗收實算定出（兩個真實 repo 一季票的 Δ 絕對值中位數），然後凍結；`task_score` 另案時才定 k 與夾值。
- **D-3：架構項算不出時——已決（使用者 12-12，選項一）**：「架構那一半當 0、其餘照算並標註原因」。適用範圍依原因分兩類（§2.3 表）：結構性、重試也不會變的原因 → 架構項貢獻 0、權重不變，且必須在票層（`arch_status`）與 summary（`arch_unavailable_by_reason`）標註；暫時性、重試可能變的原因（`fetch_failed`、限流中止、`no_artifact`）→ 整票 `partial`、`code_quality: None`（不取貢獻 0）。

**架構師的判斷點（需 PM 逐條決定）：**

- **D-4：週表不升版、新鍵條件式**（§5.4，建議）／升到 3（需下游讀取端先收 3）。含「頂層鍵集合：條件式（建議，保位元組）／`formula` 一律存在且為 null（會改所有輸出位元組）」。
- **D-5：A2（逐 PR 加總）**（§2.1，建議）。這是歸因規則，改變它會改變分數的意義。A1 的汙染風險只在**同一時段有多張票合併進同一 repo 的主線**時成立（高頻 repo 幾乎必然，低頻 repo 可能沒有）；A2 在兩種情形下都不受影響，代價是每 PR 兩個點，所以以「不依賴 repo 頻率」為由建議 A2，而不是「A1 一定汙染」。
- **D-6：同維度部分可算時整票為 `null`（`partial`）**（§2.3，建議）／把可算部分當作結果。
- **D-7：compare 是否納入 `code_quality`、是否與如何升版**（§5.5）。選項：(甲) **本 PR 序列不做；待下游確認其讀取端對 MCQ 現行 compare 輸出（21 個指標）的相容性後另案（建議，PM 已裁決）**；(乙) 現在就升 `mcq-weekly-compare` schema 並新增指標，與下游同步（需先排跨 repo 順序）；(丙) 另立獨立比較檔，不動 compare。
- **作者提議、PM 未指示的項目**：`collect-arch-delta` 新子命令、`mcq-task-arch-delta` 新 kind、`qmetrics/code_quality.py` 新模組、`scale_floors` 下限、`rebase_merged` 的偵測做法（結構法，C-6）與其 API 呼叫成本、補算旗標 `--compute-missing`（第二階段）。都由 PM 決定是否納入。（`cap` 夾值已依 PM 裁定取消。）

## 9. 契約與架構清單（給實作與非作者審查者）

### 9.1 模組切割與依賴方向

| 模組 | 職責 | 不做 |
|---|---|---|
| `qmetrics/code_quality.py` | 由 `qmetrics-repo.json` 算 `legacy_quality`、`arch_quality`、逐 PR Δ、多 target 加權合併、票 Δ（純函式） | 不讀檔、不連網、不讀時鐘 |
| `mcqweekly/collect_arch_delta.py` | 取 snapshot 的合併 commit、取兩個點的各 target repo 報告、檢查集合與失敗（v1 只用 artifact；補算為第二階段）、寫 `arch-delta.json` | 不定義公式（呼叫 `qmetrics.code_quality`）；不寫週表 |
| `mcqreport/table.py` | 把 `arch-delta.json` 併進週表 | 不連網、不重算 Δ；`compare.py` 不動（D-7） |
| `taskquality/*` | 不變 | 不得 import `qmetrics.code_quality` |

依賴：`mcqweekly → qmetrics`、`mcqreport → qmetrics`、`taskquality` 不依賴它們；無環；與 109 §10.5 一致，總圖不需改。

### 9.2 SOLID 檢查

- S：公式（純）、取得（I/O）、呈現（表）三個責任各在一個模組；符合。
- O：新增常數集合與版本字串即可換公式，不改 `collect_arch_delta`；符合。
- L：不適用（無繼承）。
- I：`table.build_table` 只收一個選填 dict；`compare` 不動；符合。
- D：`collect_arch_delta` 的 `gh` 呼叫經既有 `Pacer` 注入、git 呼叫（僅第二階段補算）經 `invoke_runner` 注入，測試用替身；v1 模式零 git 操作；`code_quality` 不依賴任何 I/O；符合。

### 9.3 被捨棄的方案

- 把 `code_quality` 放進 `taskquality-report`：會讓離線純函式依賴網路與 repo 狀態，且需升 `schema_version`（下游會拒收 3）；捨棄。
- 以 `qmetrics diff --merge`（既有）取 Δ：它給的是計數（`crossing_*`、`ast_dup`）而非 `arch_score`；且沒有 `arch_score` 的 Δ；捨棄（但 `legacy` 的替代假設 Q-1 仍可用它）。
- 重用 `collect-code` 的輸出：`candidate_cap`＝5 的截斷不符需求（§1.2）；捨棄，只重用它的驗證與快取函式。
- 用歷史滾動校正常數（F2）：不可重現；捨棄。
- 在 `mcq-weekly-compare` 新增 `code_quality` 指標（含只在有旗標時輸出）：對目前已知讀取端的觀察會被其固定指標清單拒絕；本版捨棄，後續另案（D-7）。

### 9.4 契約（可驗收，實作報告逐條對測試名稱）

每條契約後的「改壞例」＝把實作改成該樣子時，哪條測試應轉紅（驗證測試有咬合）。

- **C-1**：`legacy_quality(report)`：六個比率中 `den>0` 的項目等權平均後 `100×(1−mean)`，結果夾在 `[0,100]`；全部 `den` 為 0 或比率為 `null` → `None`；`counts`／`ratios` 為 `null`（`src_failures`）→ `None`。*改壞例*：把 `den＝0` 的項目當比率 0 計入平均 → 「den 為 0 的項目不計」測試轉紅。
- **C-2**：`arch_quality(report)`：回 `arch_score.score`；`arch_score.score` 為 `null` → `None`。*改壞例*：`null` 時回 0 → 「null 傳遞」測試轉紅。
- **C-3**：多 target 逐份沿用以下 `pr_delta`，全部點再套用跨 target 版本守衛與模組加權合併（[#255](255-multi-target-delta.md)）。`pr_delta(before, after)`：兩份報告的 `tool_version`、`schema_version` 任一不同 → `status: "not_comparable"`、兩個 Δ 皆 `None`、`tool_version: None`；兩者相同但 `arch_score.formula_version` 彼此不同或不等於 `ARCH_VERSION`（#118、#229）→ **`legacy_delta` 照算**、`arch_delta: None`、`arch_reason: "not_comparable"`、`tool_version` 為共用版本（`status` 依既有規則：若 `legacy_delta` 本身也算不出，取 `legacy_reason`〔例如 `src_failures`〕，否則取 `arch_reason` 即 `not_comparable`）；其餘情形 `legacy_delta = L(after)−L(before)`、`arch_delta = A(after)−A(before)`，任一邊 `None` → 該 Δ `None` 並帶原因。註：`legacy_reason`／`arch_reason` 為內部欄位，`arch-delta.json` 的 PR 項不輸出。*改壞例*：拿掉 `tool_version` 比對 → 「版本不同不可比」測試轉紅；公式版本不合時把 `legacy_delta` 也清成 `None` → 「只有架構分公式不合仍算 `legacy_delta`」測試轉紅。
- **C-4**：`combine(deltas, constants)`（F3，k＝1，不夾值）：`s_L = max(constants.sL, floor_L)`、`s_A = max(constants.sA, floor_A)`（`sL`、`sA` 為凍結常數，不由輸入批次計算；同一張票的結果與同批其他票無關）；`floor ≤ 0`，或凍結值為負數或非有限值 → 以錯誤拒絕（不輸出 `inf`／`nan`）；**凍結值恰為 0 → 不拒絕，`s＝floor`**；`delta = k × (wL×ΔL/s_L + wA×ΔA/s_A)`（`k＝formula.k＝1`；不夾值，輸出無 `clipped`）；`ΔA` 為 `None` 時架構項為 0（權重不變）、`arch_status` 為原因；`ΔL` 為 `None` → `code_quality` 為 `None`；`ΔL`＝`ΔA`＝0 → `0.0`、`status: ok`（不是 `null`）。對應 §4.3：T1＝+1.0、T2＝0.0、T3＝+2.5、T4＝−1.0（arch 貢獻 0）、T6＝+7.0（不夾）。*改壞例*：凍結值 0 時直接用 0 當分母 → 「凍結值 0 → 以 floor 計」測試轉紅；`ΔA` 為 `None` 時把權重改給 legacy（T4 變 −2.0）→ T4 測試轉紅。
- **C-5**：多 target PR 先合併，暫時性缺資料使兩維均缺失；以下票層規則不變（[#255](255-multi-target-delta.md)）。票層合成，逐維度（legacy、arch）各自判定；原因分類以 §2.3 表為準（(i) 結構性：`not_applicable`、`no_modules`、`src_failures`、`not_comparable`、`rebase_merged`；(ii) 暫時性：`fetch_failed`〔含限流中止〕、`no_artifact`）。可測行為三條，加通用規則：**(a) 全可算**：每個已合併 PR 的該維度 Δ 都非 `None` → 票 Δ＝各 PR 之和（`rebase_unchecked` 視同可算，票加 `flags`）。**(b) 結構性不可算 → 架構項 0＋標註**：該維度所有 PR 的 Δ 都 `None`、原因皆 (i)、且無 (ii) → arch 維度：票 Δ `None`、`arch_status`＝第一個 PR 的原因、`combine` 令架構項為 0、票 `status` 仍 `ok`（T4）、計入 `summary.arch_unavailable_by_reason`；legacy 維度：`code_quality: None`、票 `status`＝該原因（兩維度皆不可比的 `not_comparable`〔`tool_version`／`schema_version` 不同〕與 `rebase_merged` 兩個 Δ 同時 `None`，走此路，票 `status` 即標註；只有架構分公式不合、legacy 可算者見 C-13）。**(c) 暫時性缺資料 → partial**：任一已合併 PR 屬 (ii)（不論其他 PR）→ 票 `status: "partial"`、`code_quality: None`（**不是 0**）、`partial_sum` 為可算 PR 之和（無則 `None`），**不得走 (b)**。通用：同維度部分可算（有的 PR 可算、有的為 `None`）→ `partial`、`code_quality: None`、`partial_sum`；優先序 (c) 先於 (b)，「部分可算」先於 (b)。沒有已合併 PR → `no_merged_pr`、`None`；未合併 PR 不計。測試：arch 全 `no_modules`、legacy 可算 → `ok`＋架構項 0＋`arch_unavailable_by_reason` 計 1（T4）；單一 PR 為兩維度皆 `not_comparable` → 票 `status: "not_comparable"`、`code_quality: None`；單一 PR 為 `rebase_merged` → 同；一個 PR 兩維度皆 `not_comparable`、另一個 `ok` → `partial`；整票所有 PR 皆 `fetch_failed`（限流中止）→ `partial`、`code_quality: None`（T7）；一個 PR `no_artifact`、另一個 `ok` → `partial`；`rebase_unchecked` → Δ 照算、`flags` 含 `rebase_unchecked`。*改壞例*：任一 PR 的 Δ 為 `None` 就一律 `partial`（第 2 版的寫法）→ (b) 與 T4 測試轉紅；「全不可算」也當 0 加總 → 「部分可算 → partial」測試轉紅；**把 `fetch_failed`／`no_artifact` 當結構性（走架構項 0）→ 「限流中止 → `partial`」與 T7 測試轉紅**；**把兩維度皆 `not_comparable`／`rebase_merged` 當暫時性（票 `partial`）→ 兩條單 PR 測試轉紅（票 `status` 應為原因）**；(b) 路徑不寫 `arch_unavailable_by_reason`（靜默 0）→ T4 的 summary 斷言轉紅；`rebase_unchecked` 不加 `flags` → 對應測試轉紅。
- **C-6**：多 target 以前後集合相等為前提，依平均模組數加權；集合不等為 `no_artifact`（[#255](255-multi-target-delta.md)）。Before／After 的點取自 snapshot 的 `merge_commit_sha` 與其第一親；鏈式相同 commit 只取一次；每個 PR 的 `source` 逐點記錄。**v1 模式（預設，只用 artifact）**：取不到 artifact → `no_artifact`；兩維度皆 `not_comparable`（`tool_version`／`schema_version` 不同）直接輸出 `null`（Δ `None`、原因 `not_comparable`；只有架構分公式版本不合者見 C-13）；**零 git 操作、零補算**（只有 `gh api` 呼叫；rebase 偵測的 API 呼叫屬於 v1，見下）。**補算模式（第二階段，選配旗標 `--compute-missing`，預設關）**：取得順序 artifact → 補算 → `no_artifact`／`fetch_failed`；`tool_version` 不同的點用目前版本重算。**rebase-merge 偵測（結構法，§2.1）**：①合併 commit 的 `parents` 數 ≠ 1（merge commit）→ `ok`，零額外鏈查詢；②`parents` 數 = 1 且 PR commit 數 N > 1 → 第一親鏈以「從合併 commit 起每步 `commits/<sha>` 取 `parents[0]`，共 N 步」取得，與 PR 的 N 個 commit 的 (author, author date, subject) **反轉其一對齊後**逐項完全相同 → `status: "rebase_merged"`、Δ `None`（鏈為新→舊、`pulls/<n>/commits` 為舊→新，§2.1「比對方向」）；不相同（squash）→ `ok`；鏈在 N 步內走到無親 → 非 rebase、`ok`；③N＝1 不偵測；④N > `N_max`（50）→ 不檢查（零鏈查詢）、`status: "rebase_unchecked"`、Δ 照算、`summary.rebase_unchecked_prs` 計數。快轉合併與 rebase 同形，同路徑判 `rebase_merged`。資料來源為 GitHub API（`pulls/<n>/commits`、`commits/<sha>`），任一步取不到 → `fetch_failed`、Δ `None`，不得當 `ok`。測試：merge commit（2 親、N＝2、main 未動）→ `ok` 且鏈查詢次數為 0；單親 N>1 squash → `ok`；單親 rebase（**測試資料的鏈與列表必為互逆順序**，例如 3 個 commit、鏈 `c3,c2,c1`、列表 `c1,c2,c3`）→ `rebase_merged`；快轉（單親、N＝2）→ `rebase_merged`；N＝51 → `rebase_unchecked`、鏈查詢次數為 0、`summary.rebase_unchecked_prs` 為 1；N＝50 → 照常偵測；鏈查詢失敗 → `fetch_failed`；鏈走到無親 → `ok`。*改壞例*：**比對時鏈與列表不反轉（照字面同方向「依序」比對）→ 「單親 rebase（鏈與列表互逆）→ `rebase_merged`」測試轉紅（所有 rebase 會被判 `ok`，漏判）**；**拿掉 `N_max` 或 `N_max` 後仍做鏈查詢 → 「N＝51 → `rebase_unchecked` 且零鏈查詢」測試轉紅**；v1 預設模式下呼叫了 `git` 或補算 → 「預設零 git 操作」測試轉紅；把 squash 也標 `rebase_merged` → 「squash 單親多 commit 仍 ok」測試轉紅；把 merge commit 也標 `rebase_merged` → 「merge commit 仍 ok」測試轉紅；不偵測 → 「rebase-merge 多 commit → `rebase_merged`」測試轉紅；**改回統計法（比對 numstat／PR 總和）→ 「2 個 commit、同一行連續改寫、rebase → `rebase_merged`」測試轉紅**；偵測資料取不到仍當 `ok` → 「偵測 API 失敗 → `fetch_failed`」測試轉紅；**merge commit 也去做鏈查詢或把「鏈對不上」當 `fetch_failed` → 「merge commit（2 親）→ `ok` 且零額外鏈查詢」測試轉紅；用 `commits?sha=` 列表順序代替逐步取 `parents[0]` → 「單親 rebase → `rebase_merged`」與鏈查詢呼叫序列測試轉紅**。
- **C-7**：`arch-delta.json`：頂層鍵集合固定：`kind`、`schema_version`、`window`、`formula`、`qmetrics`（內為排序後的 `tool_versions` 集合）、`summary`（內為 `arch_unavailable_by_reason`〔物件，§5.3〕與 `rebase_unchecked_prs`〔整數〕）、`tickets`；每個 PR 有自己的 `tool_version`；`formula` 區塊含全部常數（`weights`、`scales`、`scale_floors`、`k`；`scales` 為套下限後的值）；無時間戳；鍵排序、縮排 2、結尾換行；同輸入位元組相同。*改壞例*：頂層放單一 `tool_version`、或漏 `window` → 黃金檔測試轉紅；輸出加時間戳 → 「同輸入位元組相同」轉紅。
- **C-8**：`mcq-report table`：沒給 `--arch-delta` → 輸出（JSON 與 `table.md`）位元組與升級前完全相同（無 `code_quality`、無新 summary 鍵、無 `formula`、md 無新欄）；給了 → 每列 `code_quality`（缺票 → `null`）、summary 五個新鍵（含 `arch_unavailable_by_reason`，由各列 `arch_status` 非 `ok` 者計數；其餘四個只加總 `code_quality` 非 `null` 的列；十進位精確加總已輸出的值後 `round_half_up` 到 2、4、4 位；`*_null_rows` 計數）、頂層 `formula`（一律存在）、`table.md` 多一欄且欄名固定為 `code_quality`（`arch_status` 非 `ok` 的儲存格加註 `[arch0:<原因>]`、有 `flags` 加註 `[<flag>]`）；**`--arch-delta` 的 `window` 與週表的 `window` 不同 → exit 2，不輸出任何檔**；`schema_version` 仍 2；`taskquality-report` 不是 `schema_version` 2 → 仍 exit 2（不變）。*改壞例*：`arch_status` 非 `ok` 的列不加註或不計入 `arch_unavailable_by_reason` → 對應測試轉紅；拿掉條件式、讓 `formula` 一律輸出 → 黃金檔（無旗標）測試轉紅；不檢查 `window` → 「別週的檔 → exit 2」測試轉紅；`table.md` 欄名改動 → 欄名測試轉紅。
- **C-9**：`mcq-report compare` 不變：對既有的黃金檔與範例輸出位元組不變，`metrics` 指標清單與 `schema_version`（1）不變；對含 `code_quality` 鍵與頂層 `formula` 的週表輸入（新）照常比較、新鍵被忽略、指標清單仍同現行；不因新鍵而 `bad_table`。*改壞例*：compare 多輸出一個指標 → 黃金檔／指標清單測試轉紅。
- **C-10**：`collect-arch-delta` 額度與離線：與 `collect-code` 同旗標與語意（`--min-interval`、`--min-remaining`、`--offline` 零 `gh` 呼叫、限流立即中止；`rate_limited` 只是執行層級的記錄〔日誌與 exit code〕，**不是 PR `status` 列舉的值**，被中止而未處理的 PR 其 `status` 為 `fetch_failed`，C-5 (c)）；失敗隔離（一個 PR 失敗不中斷其他票）；exit code 沿用 `120` §4.1；必須與 `collect` 在同一個 `--work` 才能讀到任務快照，讀不到 → 明確錯誤（不靜默輸出空檔）。*改壞例*：`--offline` 仍呼叫 `gh` → 零呼叫測試轉紅；一個 PR 失敗就中止 → 失敗隔離測試轉紅。
- **C-11**：隱私：輸出與日誌不含 token、私人路徑；公開範例與測試資料全為合成；`tests/test_public_names.py` 通過。*改壞例*：範例檔放入私有名稱或路徑 → `test_public_names` 轉紅。
- **C-12**：`taskquality` 套件不 import `qmetrics.code_quality`、`taskquality-report` 的輸出位元組不變。*改壞例*：`taskquality` import `qmetrics.code_quality` → 匯入檢查轉紅。
- **C-13（#229 部分可比：只有架構分公式版本不合）**：(a) **PR 層**：守衛只留在 `pr_delta`，收集端拿掉 `foreign_formula` 早退；兩點 `tool_version`、`schema_version` 相同，但 `arch_score.formula_version` 彼此不同或不等於收集端 `ARCH_VERSION` 時，`legacy_delta` 照算、`arch_delta: null`、`arch_reason: "not_comparable"`、`tool_version` 為共用版本，`arch_reason == "not_comparable"` 且 `tool_version` 非 `null` 時由收集端設 `note: "formula_mismatch"`（這也涵蓋一點沒有 `formula_version`、另一點有的情形）。若 `legacy_delta` 本身也算不出，沿用既有 `status` 規則（`status`＝`legacy_reason`，例如 `src_failures`；`arch_reason` 仍為 `not_comparable`）。若同時 N > `N_max` 且 `legacy_delta` 可算，`status` 為 `rebase_unchecked`、`note: "formula_mismatch"` 保留、`arch_reason` 不變，票加 `flags: ["rebase_unchecked"]` 並計入 `summary.rebase_unchecked_prs`。註：`legacy_reason`／`arch_reason` 為內部欄位，`arch-delta.json` 的 PR 項不輸出。(b) **票層**：票 `ok`＝全部已合併 PR 的 `legacy_delta` 可算、**且 `arch_delta` 全為 `None`（原因皆結構性）**、且無暫時性缺資料 → `code_quality` 有值（`delta` 由 legacy 項單獨算出、架構項貢獻 0、`arch_delta: null`、`arch_status` 取第一個 PR 的 arch 原因；`no_modules` 在前、公式不合在後時 `arch_status` 為 `no_modules`，summary 計在 `no_modules`，否則為 `not_comparable` 並計入 `summary.arch_unavailable_by_reason["not_comparable"]`）。有的 PR arch 可算、有的因公式不合為 `None` → 票 `partial`、`code_quality: null`、`partial_sum`（PM 裁定沿用既有規則，不改 `combine()`）。(c) **週表**：`table.md` 該列 `code_quality` 儲存格加註 `[arch0:<arch_status>]`、底部註記列出原因；`summary.legacy_delta_sum` 計入該列、`summary.arch_delta_sum` 不計入該列。(d) **相容性與實作範圍**：`arch-delta.json` 的 `schema_version` 維持 1、`mcq-weekly-table` 維持 2，下游讀者（`table`、`skill-effect`）不需升版。實作需同步 `README.md`、`docs/weekly-driver.md`（現寫兩個 Δ 皆 null），並預期更新 `tests/test_code_quality.py`、`tests/test_collect_arch_delta.py` 的既有斷言，另加混合票與 `N > N_max`＋公式不合測試。*改壞例*：收集端仍在呼叫 `pr_delta` 前就因 `foreign_formula` 早退並把兩者設 `None` → PR 層 `legacy_delta` 有值測試轉紅；混合票（一 PR 可比、一 PR 公式不合）不回 `partial` → 混合票測試轉紅；公式不合且 `N > N_max` 未標 `rebase_unchecked` 或遺失 `note` → 對應測試轉紅；票層不計入 `arch_unavailable_by_reason` 或 `table.md` 不加註 `[arch0:<arch_status>]` → 週表呈現測試轉紅；兩點 `tool_version` 不同時仍輸出 `legacy_delta` → 「`tool_version` 不同兩者皆 `null`」測試轉紅。

### 9.5 測試策略

| 層 | 驗什麼 | 替身 |
|---|---|---|
| 單元（`qmetrics/code_quality.py`） | C-1～C-5：權重變動、`null` 路徑、零 Δ、不可比 | 手寫的 `qmetrics-repo.json` 合成物 |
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

`sL`、`sA` 要在 D-2 決定後才能寫入（k 固定 1、不夾值，已裁定）。若使用者要先看數字：先以「只輸出 `legacy_delta`、`arch_delta` 兩個原始 Δ」的版本（F1/F3 的輸入）跑兩個真實 repo 一季的票，得到 Δ 分布，再決定常數（這個「先量」也是驗收的一部分）。

### 10.3 驗收

- 兩個真實專案 repo 實算（公開文件只寫「N 個專案 repo」）：一季內的票，記錄 (a) 可算比例與各 `status` 的分布（含 `not_comparable` 的比例，§2.2 已知副作用），(b) `ΔL`、`ΔA` 的絕對值中位數（定 `sL`、`sA`），(c) 每個點的補算耗時與 artifact 命中率（驗證 §2.4 的估計），(d) 全部合成後的任務層級 `code_quality.delta` 分布。
- (e) `rebase_merged` 比例、偵測 API 的額外呼叫數與耗時；對一個真實 rebase-merge 的 PR 確認 author date 與 subject 在合併後的第一親鏈上保留（§2.1 的驗證只是本機模擬）。
- 同一份輸入重跑兩次位元組相同；`--offline` 重跑零 `gh` 呼叫。
- 對照：一張人工檢查過的票（手算兩個點的 `qmetrics repo`）與工具輸出一致。

## 11. 給下游架構師的問題（可直接轉）

| # | 問題 | 建議預設 |
|---|---|---|
| Q-1 | 「任務分數＝xxxx＋(After 程式碼品質−Before 程式碼品質)」中的 `xxxx`、以及「原本那串」，下游有沒有已存在的定義？ | **已答（D-1 甲，使用者 12-12）**：用 §3.2 的 `legacy-quality-v1`；本單不輸出 `task_score` |
| Q-2 | 任務 Δ 的補算需要讀目標 repo 的 commit 與內容（`git fetch --depth 2`）。排程使用的唯讀憑證是否具備？ | **v1 只用 artifact**（採下游架構師建議）：缺的記 `no_artifact`、`not_comparable` 輸出 `null`；補算是第二階段選配旗標 |
| Q-3 | 各目標 repo 的合併方式是 squash／merge commit，還是有 rebase-merge？是否有 PR 會直接 push 到 main 而不經 PR？ | 依下游審查，下游某 repo 允許 rebase-merge（其他 repo 未查）：多 commit 的 rebase-merge 以結構法偵測並標 `rebase_merged`（C-6）；假設都經 PR；不符的票在實算中以 `status` 標出 |
| Q-4 | 讀取端是否打算讀週表新增的 `code_quality` 鍵？若是，**誰**組合最終任務分數、承載在週表哪個欄位或另一個檔？是否接受「週表不升版、新鍵為選填且只在給了 `--arch-delta` 時出現、`formula` 在頂層」？ | 接受；讀取端另開單時只加選填讀取，不改既有檢查 |
| Q-5 | 讀取端若要比較兩週的 `code_quality_delta`（v1 compare 不提供，D-7），是否接受「兩邊 `formula` 完全相同才可比」的規則？ | 接受 |
| Q-6 | 下游何時需要第一版數字（「全體架構分數盡量在成本週報前出」只給了相對順序）？成本週報排程能否表達「全體架構週報 → 成本週報」與「任務快照 → 任務 Δ → 週表 → 成本週報」兩條相依（§7；兩條互相獨立）？任務 Δ 一步估 35 分鐘（加偵測約 103 分鐘，未測），排程上限是否容得下？ | 能；不能就把任務 Δ 拆成獨立 job，下游成本週報以「該檔存在與否」分支（沒有就 `code_quality` 全 `null`、週報照出） |
| Q-7 | 假設的週量級（約 400 次下載、票量待實測），下游是否有「單一 job 時間上限」或「`gh` 額度共用」的限制，會影響 `--min-interval 3` 的假設？ | 沿用 `--min-interval 3`、`--min-remaining 2500` |
| Q-8 | （已取消）原問「`cap` 夾值是否可接受」。PM 裁定 v1 不夾值（§4.2） | `task_score` 另案時才問 k 與夾值 |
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

## 13. 審查回應表（第二輪：下游架構師結構審查，head `2624997`）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| H-1 C-5 與 C-4／T4 矛盾（partial 讓 arch-null 路徑走不到） | 高 | partial 限定同維度部分可算；同維度全不可算照 C-4（arch 貢獻 0＋`arch_status`；legacy 整票 `null`）；C-5 三條可測；T4 成為測試案例 | §2.3、§4.3、C-4、C-5 |
| H-2 rebase-merge 歸因說法錯 | 高 | 改正 §2.1；C-6 加偵測，新 status `rebase_merged`；第 3 版加過「統計不一致」條件，第 4 版改為結構法（見 §14 H-A） | §2.1、§5.3、C-6 |
| M-1 排程相依 | 中 | §7 改成兩條硬相依；步驟 1→2 改選配；`collect-arch-delta` 須與 `collect` 同工作目錄；時段／timeout 影響寫「下游自行處理」 | §7、C-10 |
| M-2 `arch-delta.json` 無 `window` | 中 | 頂層加 `window`；C-8 加 window 不同 → exit 2；C-7 鍵集合同步 | §5.3、§5.4、C-7、C-8 |
| M-3 單一頂層 `tool_version` | 中 | 選 (a)：每個 PR 記 `tool_version`，頂層為排序集合 | §2.2、§5.3、C-7 |
| M-4 C-4 凍結值 0 矛盾 | 中 | 只拒 `floor ≤ 0`、凍結值負數／非有限；凍結值 0 照 `max`；刪重複句 | §4.2、§4.4、C-4 |
| M-5 D-1 已決、K／cap | 中 | D-1 改已決；PM 裁定 K＝1、不夾值，取消 cap 與 `clipped`（`formula.k` 保留固定為 1）；D-2 只剩 F3／F1 與 `sL`、`sA` 凍結 | §0、§4.2–§4.5、§8、Q-1、Q-8 |
| M-6 C-6 沒涵蓋只用 artifact | 中 | v1 只用 artifact；補算為第二階段選配旗標；兩種模式皆有測試契約；`not_comparable` v1 直接 `null` | §2.2、C-6 |
| L-1 `*_sum` 加總規則 | 低 | 寫明加總列與十進位精確加總、捨入位數；不夾值後三者不再不一致 | §5.4、C-8 |
| L-2 `render_md` 欄無契約 | 低 | C-8：無旗標 `table.md` 位元組不變；有旗標欄名固定 | §5.4、C-8 |
| L-3 契約缺改壞例 | 低 | C-1…C-12 每條加一個改壞例 | §9.4 |
| L-4 下游 compare 既有不相容 | 低 | 下游自己的事；與 D-7 甲一致，不動 compare | §5.5 |
| L-5 floor 重複句 | 低 | 併入 M-4 | C-4 |

## 14. 審查回應表（第三輪：非作者確認審查，head `93c2982`）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| H-A 統計法對同一行連續改寫的多 commit rebase 漏抓 | 高 | 改結構法：第一親鏈最後 N 個 commit 與 PR 的 N 個 commit 比對 (author, author date, subject)；刪除「統計不一致」條件；本機模擬貼於 §2.1「驗證」；C-6 改壞例加「2 個 commit、同一行連續改寫、rebase」 | §2.1、C-6 |
| H-B C-6 零 git 與 numstat 矛盾、資料來源未定義 | 高 | 資料來源寫明為 GitHub API（非 git 操作）；列為 v1 的 API 呼叫並納入 §2.4；C-6 改為「零 git 操作、零補算」；資料取不到 → `fetch_failed`、Δ `None`、不得當 `ok` | §2.1、§2.4、C-6、§10.3 |
| M-A 公開文件含下游內部欄位名與檢索關鍵字 | 中 | 一律改寫為「下游讀取欄位（略）」「下游未定義」；細節留私有審查報告 | §1.1、§4.5 |
| M-B `formula.k` 未入公式 | 中 | 公式寫成 `ΔCQ = k × (…)`，C-4 同步 | §4.2、C-4 |
| L-A…L-H | 低 | 刪孤兒 `legacy_items`；補版本號 `legacy-quality-v2`；刪殘留「夾值」；Q-2 改列 §11；§2.3→§2.1；§9.1 補算標第二階段；§13 前補空行；collect-code 的 K 改稱 `candidate_cap` | §3.2、§9.1、§9.5、§12–13、§1.2 |

## 15. 審查回應表（第四輪：確認審查，head `0f69c2f`）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| 中-1 merge commit 的第一親鏈取得方式不成立（列表順序≠第一親鏈） | 中 | 合併 commit 非單親 → 直接 `ok`、零鏈查詢；單親且 N>1 才逐步取 `parents[0]` 共 N 步比對；N＝1 不偵測；鏈走到無親 → `ok`；取不到 → `fetch_failed`；§2.4 額度重算（上限 624 次、約 +31 分鐘，原估 310 次）；C-6 補測試與改壞例；審查者模擬表併入 §2.1（本機模擬、未對真實 GitHub 驗證） | §2.1、§2.4、§7、C-6 |
| 低-2 `## 7` 標題缺失 | 低 | 補回 `## 7. 排程`；§0、§2.2、§2.4、§5.4、§6、§10 的「§7」引用對得上 | §7 |
| 低-3 M-A 語意殘留 | 低 | §1.1 第 34 列改「下游的其他指標，略」；全檔再搜尋無下游內部指標類型描述 | §1.1 |
| 低-4 §9.2 D 與 C-6 不一致 | 低 | 註明 git 呼叫僅第二階段、v1 零 git | §9.2 |
| 低-5 §8 D-2 被動過（K→k） | 低 | **更正紀錄**：§8 D-2 與 §10.2 的 `K` 已改為 `k`（字母大小寫，與 §4.2 的 PM 裁定一致，不影響語意）；owner summary 的 D-2／D-3 白話段未改 | §8、§10.2 |
| 低-6 §4.3 列序 | 低 | T6 移到 T5 之後 | §4.3 |

## 16. 審查回應表（第五輪：確認審查，head `901755e`）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| 高-1 `fetch_failed` 落入 C-5(3) 變成 `ok`＋架構項 0，與 §2.1、§2.4 矛盾 | 高（PM 裁定） | 原因分兩類：缺資料（`fetch_failed`、`no_artifact`）與結構性不可算；C-5(3) 只適用結構性；缺資料一律票 `partial`、`code_quality: None`；新增 C-5(4)、T7、測試（限流中止後的票 → `partial`）與改壞例；§2.1、§2.4、§4.4、§8 D-3 同步 | §2.1、§2.3、§2.4、§4.3、§4.4、§5.3、§8、C-5 |
| 中-1 額度漏算判定 N；「上限」無上限 | 中 | 重算：520 次判定 N＋468 次鏈＝988 次、約 49.4 分鐘（原 624 次、31.2 分鐘）；`N_max`＝50（PM 裁定），超過 → `rebase_unchecked`、Δ 照算、`summary.rebase_unchecked_prs`；真上限 8,320 次（理論值）；寫明理由與風險；候選優化（snapshot 加選填鍵）列為另案；§7 時間同步（66→84、83→101 分） | §2.1、§2.4、§5.3、§7、C-6、C-7 |
| 中-2 比對方向未寫明 | 中 | 寫明鏈新→舊、列表舊→新，反轉其一對齊；C-6 加測試資料須互逆與改壞例；臨時 git repo 驗證貼於 §2.1 | §2.1、C-6 |
| 低-1 §1.1 仍列下游讀取欄位 | 低 | 第 38 行改中性寫法；「18 個」只留在 Q-9；全檔 grep（**更正**：當時 §5.5 仍有「18 個」，第八輪才改為固定清單） | §1.1 |
| 低-2 §15 低-5 紀錄不符；D-2／D-3 白話段 | 低 | 更正紀錄；白話段只存在 owner summary，本版逐字沿用、不改動；設計內 D-2／D-3 條目與其一致 | §15、§8 |
| 低-3 過期 owner summary | 低 | 不屬公開 repo；於報告提醒 PM 歸檔 | — |
| 低-4 §2.4 用語 | 低 | 改為「多 commit 的 PR」並重算 | §2.4 |
| 低-5 快轉合併未列 | 低 | §2.1 判定表加一列，歸入 rebase 同路徑；C-6 加測試 | §2.1、C-6 |

## 17. 審查回應表（第六輪：確認審查，head `0b350e9`；D-2／D-3 已決）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| D-2、D-3 使用者已決（12-12，皆選項一） | — | §8 改「已決」、§0／標頭同步；公式與規則未變，只改標記與文字 | §0、§8 |
| 高-A `not_comparable`／`rebase_merged` 被歸結構性後會靜默成 ok＋架構項 0 | 高（PM 裁定依 D-3） | 維持結構性（重試不會變），但必須標註：票 `arch_status`、`summary.arch_unavailable_by_reason`、票 `flags`、md 加註；並指出這兩者的 Δ 兩維度同時為 `None`，實際走 `code_quality: None`＋票 `status`＝原因，不會靜默得到 0；原因分類與歸屬寫成 §2.3 表；C-5 改為三條可測（全可算／結構性→0＋標註／暫時性→partial）與改壞例 | §2.3、§5.3、§5.4、C-5、C-7、C-8 |
| 低 引用 `arch_score.py:136-137` | 低 | 改 `:147`（已對 origin/main 核對） | §2.3 |
| 低 C-10 `rate_limited` 不在列舉 | 低 | 明寫為執行層級記錄，PR `status` 為 `fetch_failed`（不加進列舉） | C-10 |
| 低 `rebase_unchecked` 票層不可見 | 低 | Δ 照算；票層選填 `flags`、md 加註、summary 計數 | §2.3、§5.3 |
| 低 公開檔措辭 | 低 | 「使用者」「協調者」「排程的唯讀憑證」改中性（使用者、協調者、排程的唯讀憑證）；全檔 grep | 全檔 |

## 18. 審查回應表（第七輪：確認審查，head `153c658`）

| 審查發現 | 嚴重度 | 處理 | 章節 |
|---|---|---|---|
| 中-1 額度漏算每個已合併 PR 的 `commits/<merge_sha>`（取 base 與親數） | 中 | 補上；與鏈的第一步合併計（不重複），重算：520＋520＋156×(3−1)＝1,352 次、約 67.6 分鐘；上限 2P＋Σ(min(N,50)−1)＝8,684 次、約 434.2 分鐘；§7 與 Q-6 時間同步（84→103、101→120 分）；以 `pulls/<n>` 取代 N 判定：v1 不採用，列日後優化（snapshot 契約，另案），不放寬偵測 | §2.4、§7、Q-6 |
| 低 §5.5「18 個」；§16 紀錄與實際不符 | 低 | §5.5 改「固定清單（數量見 Q-9）」；§16 低-1 加更正 | §5.5、§16 |

量測範圍旗的設計見 [#256](256-out-of-scope.md)。
