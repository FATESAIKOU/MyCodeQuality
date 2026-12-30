# #256：量測範圍判定（r2，設計，未實作）

## 規則
- 沿用 first-parent/base 與 merge/head 的分數、可比性、rebase、失敗與彙總規則；路徑標記不取代量測，不掩蓋失敗。
- 使用兩端所有已驗證且配對的 `qmetrics-repo.json` 的 `src` 聯集，依 `metrics.prefix_of` 與區分大小寫的 `.py` 匹配；`tests` 不計。任一 target 命中即在範圍內，兩端 src 不同亦取聯集。
- 檢查每筆 `filename`，rename 另檢查 `previous_filename`，刪除檢查刪除路徑；搬入、搬出均命中。API 不足以判定檔案模式時 `.py` 命中保守視為在範圍內，包括可能的 symlink。
- 完整清單、合法路徑/狀態、rename 舊名齊全且所有 target 兩端可驗證、src 可用，未命中才為範圍外；缺證據為未知。可信 src 和可用路徑已確定命中時可判在範圍內。無 PR 為未知。
- 沿用既有 commit JSON 與離線 cache，不加 API；`files` 缺失、形狀不合法或長度 >= 300 視為不完整，不能判範圍外。GitHub 文件說超過 300 檔分頁、最多 3000 檔；現有 cache 不存 Link，保守將恰 300 檔也視為未知。patch 缺失不影響判定，不抓後續頁。
- 只有票的 `code_quality` 非 null 才寫範圍旗：任一 PR 確定在範圍內則不標；否則任一未知標 `scope_unknown`；否則每張 PR 均範圍外標 `out_of_scope`。兩旗互斥，可與原有 `rebase_unchecked` 共存。null 票不寫這兩個範圍旗。
- 範圍外 PR 保留既有實算值，可算時通常為 0；缺資料仍 null，不補造 0。標記不改分數、合計、排名或 partial 規則。輸出為 0 可能是四捨五入的 0。

## 下游介面
- arch-delta schema 1 不變；`tickets[].flags` 是選填字串陣列，範圍值僅 `out_of_scope`、`scope_unknown`；原有 `rebase_unchecked` 不變。`tickets[].code_quality` 的四鍵不變。週表有分數的列沿用 `rows[].code_quality.flags`；週表 JSON 不增任何鍵。例：`{"ticket":"owner/repo#1","code_quality":{"delta":0,"legacy_delta":0,"arch_delta":0,"arch_status":"ok"},"flags":["out_of_scope"]}`（arch-delta ticket 節錄）。
- 舊檔缺旗代表未判定，不能當成在範圍內；新檔無範圍旗也可能是有 PR 在範圍內或票無分數，須同看 `code_quality`。即使標旗，分數、合計、排名仍沿用舊口徑。舊 `_arch_index` 接受 ticket flags，但 arch-delta 頂層或 code_quality 加鍵會被拒絕；消費方應忽略不認識的旗。
- Markdown 僅在表有 `formula`（有 arch-delta）時，由現有列分組：repo 取 `ticket` 的 `owner/repo`，合併 PR 的列以 `prs_merged` 為非 bool 正整數辨認；每個 repo 至少一列符合，且該 repo 所有符合列的 `code_quality` 均為 null，才於表後一行列出「沒有程式碼分數的 repo：…」，repo 去重、按名稱排序並做 Markdown 跳脫。沒有合併 PR 的列不參與；任一符合列有分數就不列該 repo。只描述本表本次，不推測原因。
- `prs_merged` 是既有列欄位；缺失、null 或不合法不能證明有合併 PR，該列不參與判定。`merged_prs` 是可選且可能缺失的完整 PR 身分清單，不是必要條件。此處 repo 指票所在 repo，跨 repo PR 仍歸票所在 repo，非逐 PR 的 repo 分數；資料不足的舊列可能使說明不完整。

## 契約與轉紅測試
- C-1：有效量測內 `.py` 的兩維和票分數均為 0 時無範圍旗；原 `rebase_unchecked` 可共存；把已命中判成範圍外則紅。
- C-2：只有 docs/tests 變更且票有分數，標 `out_of_scope`；PR 保留實算值，合計、排名不變；移除旗或補造分數則紅。
- C-3：多 target 任一 src 命中、rename 搬入/搬出與刪除均在範圍內；混合內外、混合內與未知均不標；否則外加未知標 `scope_unknown`；錯誤優先順序則紅。
- C-4：有分數且無命中時，清單缺失、滿 300、rename 缺舊名、target 或 src 未驗證、離線 cache 證據不足均標 `scope_unknown`；null 票不寫範圍旗，舊檔缺旗不能推論在範圍內。
- C-5：有 arch-delta 時，只有本表有合併 PR 且其相關列全為 null 的票所在 repo，出現在 Markdown 說明中；驗證排序去重、混有分數時排除、缺合併數及無 arch-delta 時不誤報，並比較週表 JSON 鍵與原版一致。
- C-6：多 target 有效 `arch:null` 且 src parse failure，結果與單 target 同為 `src_failures` 而非 `no_artifact`；壞 shape 仍 `no_artifact`、暫時失敗仍 `fetch_failed`，舊 `_arch_index` 接受新旗。

## 模組、限制
- `mcqweekly.collect_arch_delta`：解析清單及驗證後 src、形成 PR 內部範圍判定；提取一個 ArtifactFail 分類 helper 與一個 PR 結果列組裝 helper，保留順序與異常隔離；修 multi-target 的 src failure 優先處理，再進 module guard。
- `qmetrics.code_quality`：彙整票層 scope flags，不改公式；`mcqreport.table`：僅由現有列渲染 Markdown 說明。測試放現有 collector、table 與多 target 測試。
- GitHub commit JSON 在公開樣本觀察為 first-parent diff，文件未明保證；超限採保守判定。現有資料無法證明 repo 從未配置量測；Markdown 只描述本次結果。
- 不改分數公式、量測 workflow、其他語言；發布須等 2027-01-01 週報出刊。
