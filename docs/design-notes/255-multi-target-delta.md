# #255 多 target 的 PR 變動設計

## 規則
- 一個 PR 仍只產一列；target 由 before／after artifact 名解析，兩邊各取該 target 的最新非過期項，排序依名稱。兩邊 target 聯集至多一個時完整沿用現行分支，輸出逐位元組不變（含只有一邊有單一 target 與兩邊皆無候選）。
- 多 target 路徑先看兩邊集合的聯集；一邊獨有的 target 不猜測為 0：不下載、兩維度 null，`status` 與兩個內部 reason 均為 `no_artifact`。因此恰一個共同 target 加一個單邊 target 也走此規則；這改變舊版會忽略單邊 target 的行為。
- 集合相同時，每個 target 的兩份依既有驗證與 `pr_delta` 算各維度；全體點的 `tool_version` 和 `schema_version` 分別都須一致，否則兩維度 null、`not_comparable`、`tool_version: null`。公式版本守衛仍按 `pr_delta`，只影響 arch。相同版本可為現有程式允許的 null；不增新的驗證規則。
- 權重為該 target 前後 `arch.modules` 的算術平均，並對全部 target 正規化；每維 PR Δ = Σ(權重 × 該 target 的未四捨五入 Δ) / Σ權重。必須每個 target 前後 modules 均為正的有限數，否則兩維度 null／`no_modules`；同一組權重用於兩維。取數、型別不合法依現行 artifact 驗證失敗處理，不能當 0。合併後才按現行 `_pr_out` 格式捨入；票層 `combine`、固定尺度和權重不變。
- 例：三份模組數固定為 8、1、1，Δ 分別 +1、0、0，平均權重方案得 +0.8。直接相加得 +1，若三份均 +1 又得 +3，因拆分而放大；只取變動份亦得 +1，忽視未變部分。等權平均得 +1/3，低估大份變動；模組加權也只是近似，不等於把原始檔合成後重算非線性分數，target 拆分和模組組成改變仍可能影響結果。若三份同為 +1，加權結果仍 +1，可與同尺度單 target Δ 比較，但不保證完全消除拆分偏差。
- 每維只要任一 target 的該維 Δ 缺失，整個 PR 該維為 null，不做部分 target 平均；內部 reason 依優先序 `fetch_failed` > `no_artifact` > 結構性原因，同級取 target 字典序第一個；單 target 的 before 優先規則不變。下載／驗證逐 target 收集失敗以判定優先序；限流或配額中止立即停止，PR 兩維 `fetch_failed` 並沿用後續 PR 中止規則。`ArtifactFail` 映射沿用 `pr_guarded`（含 `artifact_invalid` note）。
- 暫時性缺資料任一維存在時，兩維都設 null 並使用同一暫時性 reason，使現有 `combine` 必定回票 `partial`、`code_quality: null`。結構性原因按維保留：例如只 arch 的公式不合則 legacy 可算、arch null／`not_comparable`；票層沿用既有結構性 arch 標註與 0 貢獻，並非將缺失 target 當數值 0。PR `status` 依現行 legacy reason 優先、其次 arch reason、否則 `ok`；成功及僅公式不合仍沿用 `rebase_unchecked` 與 `formula_mismatch` 規則。

## 輸出、成本與位置
- 多 target 的 `source` 保留兩個字串（before、after）：各邊非空寫 `artifact:` 加該邊所有候選 target，名稱按字典序以逗號相接；空集合寫 `none`。例：`["artifact:a,b","artifact:a"]`。`code_artifact_pattern` 的 `[A-Za-z0-9._-]+` 不含逗號，分隔無歧義。這是候選清單，不宣稱下載成功；成功合併才是實際使用清單。已取得清單後即使下載失敗、驗證失敗或限流也保留兩邊清單；清單取得前失敗沿用原狀。內部各維 reason 不寫出，失敗 target 細節不另加欄。
- 沿用 `mcq-task-arch-delta` schema 1，不新增任何鍵；本 repo 的 table 不讀 PR 列，skill-effect 不讀 `source`。未知外部讀者若將 `artifact:` 後視為單一 target 或嚴格驗證值，仍可能誤讀或拒絕，須告知來源與分數口徑變更並確認相容性。
- `qmetrics.code_quality` 放純函式（每 target 結果與 weights 合併）；`mcqweekly.collect_arch_delta` 負責集合、下載、例外與來源；不改 `pr_delta` 和 `combine` 的單 target／票層契約。不改 workflow、arch-weekly。#256 日後可依既有狀態和 target 資訊另做量測範圍標示；本方案不先判定是否在量測範圍。
- 列表依舊每 repo 一次分頁、PR／commit 查詢不增加；無快取且 T 個共同 target 的兩點最多下載 2T 份，原單份 2 次，增加最多 2(T−1) 次／PR；artifact ID 快取跨 PR 去重，命中則無下載。單邊集合不一致時不下載。額度、節流、離線缺快取和中止沿用既有機制；T 無新增上限，實際成本隨 target 數增加。
- 限制：artifact 沒有完整受測檔案清單，無法通用地偵測重疊 target 或未產出的 target；前提為各 target 受測目錄互斥且兩點清單完整。即使兩邊集合相等，兩邊同時遺失某 target 也無法發現；不做跨 target import 重建。新增／移除 target 即使是有意變更仍顯示 `no_artifact`，等待資料或後續設計處理。
- 實作同 PR 更新 `156-task-score-arch.md` §2.2、§2.3、§2.4、§5.3、§9.1、§9.4 的 C-3／C-5／C-6 與其 multi_target 舊敘述；同步 `docs/weekly-driver.md` 的 collect-arch-delta／週表說明。歷史審查紀錄不重寫，新增指向本設計的修訂註記。

## 契約（每條至少一個轉紅測試）
- C-1：三 target 前後齊全、模組數 8／1／1、Δ +1／0／0 → 該維 PR Δ 0.8，且票用原固定尺度；三份均 +1 → +1，未變份不可忽略。
- C-2：兩邊僅同一 target（包含成功、缺資料、版本不合、公式不合與 rebase 情形）用改前 golden 比完整 JSON 位元組；兩邊皆無候選亦同。
- C-3：before 有 a、b，after 只有 a（以及方向相反；另測無共同 target）→ PR 兩維 null／`no_artifact`，票 `partial`；`source` 為 `["artifact:a,b","artifact:a"]`（反向相反），不進部分平均。
- C-4：三 target 中一份下載或驗證失敗映射 `no_artifact` 或 `fetch_failed` → 兩維 null、票 partial；同時存在兩種時 `fetch_failed` 優先；限流中止後續 PR 沿用既有行為。
- C-5：同一 target 前後版本不合，或各 target 各自前後相同但彼此 tool/schema 版本不同 → 兩維 null／`not_comparable`、版本 null；僅一份 arch 公式不合 → legacy 加權、arch null／`not_comparable`，票層標註沿用原規則。
- C-6：一份任一點 modules 為 0 → 兩維 null／`no_modules`，不把它當 0 或略過；其他結構性缺失依維傳 reason，無部分平均；結構性與暫時性同時存在時暫時性優先。
- C-7：多 target 成功與下載／驗證失敗、限流時 `source` 恆為兩個字串，字典序列出各邊候選；空邊為 `none`，且 `a-b`、`a--b` 等合法名稱可無歧義拆回；無新增鍵、schema 1。餵現有 table 與 skill-effect 驗證可讀，離線快取重跑位元組一致。
