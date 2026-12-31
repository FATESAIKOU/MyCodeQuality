# #259 統計豁免設計

## 規則與資料流

- 列舉 PR 時加取 `mergedBy`、`headRefName`；快照分別存 `merged_by`（從物件取 `login` 字串，不用 `is_bot` 推斷或改寫）與 `head_ref`。缺值、空字串或型別不符均視為無法命中。保留原始 login，交規則函式處理大小寫；`app/github-actions` 等形式不做自行轉換。
- 快照版本不升。舊快照缺任一欄位時不呼叫此函式、沿用原分類；要取得新豁免須線上重收，單靠 `--offline` 重放舊快照不會補資料。
- 每筆依序：既有 `excluded` 命中優先；排除判定不確定仍為 `unverified`；檔案抓取失敗、不完整、筆數與 `changed_files` 不符或數量無效仍為 `unverified`。然後才嘗試統計豁免；命中直接建立記錄並跳過其他檢查（包括 PR/CI 抓取錯誤、歷史模型與 `evaluate_pr`）。不命中則沿用原有缺資料及一般判定流程。
- 使用規則 repo 可選的 `stats_exemption(repo, merged_by, base_ref, head_ref, pr_files, changed_files, rules_data)`；`pr_files` 傳原始完整 REST 物件清單，不傳抽出的路徑。函式缺席視為不命中；回 `None` 視為不命中，回 id 則豁免；呼叫拋例外標該筆 `unverified: evaluate_error`。空字串或非字串回傳值標為 `unverified: evaluate_error`。不要把此可選介面加入必要介面驗證。
- 規則函式負責 repo、合併者、base、head、檔案數、每筆檔案狀態及路徑等條件；呼叫端不複製規則。統計豁免不改合併放行規則。
- 分類器在 `excluded`／`unverified` 之後、驗證 checks 之前處理 `stats_exemption`，不憑空建立 checks；原本兩類豁免仍需所有計入檢查非 fail。每 repo 與整體 `exempt_total` 均包含新類，維持總數恆等式與排序。
- JSON 一律輸出 `exemptions.stats_exemption`（無資料為 `[]`）；每筆沿用既有豁免共通欄位並加 `exemption_id`。Markdown 豁免清單也呈現規則 id。報告 `schema_version` 不升，下游應容忍新鍵。

## 輸出例子（合成資料，節錄）

```json
{"exemptions":{"data_only_pr":[],"bot_owner_approval":[],"stats_exemption":[{"repo":"acme/data","pr":17,"merged_at":"2030-01-02T00:00:00Z","head_ref_oid":"abc123","exemption_id":"scheduled_data"}]}}
```

## 契約（各為一個轉紅測試）

- **C-1**：完整清單與規則命中時，即使 PR／CI 資料有錯或一般檢查會 fail，仍只進統計豁免；不呼叫 `evaluate_pr` 或歷史模型載入；JSON、Markdown、各層 `exempt_total` 及總數恆等式均正確。
- **C-2**：以真實 `mergedBy` 物件形狀（例如 `{"login":"app/github-actions","is_bot":true}`）收集並重放，驗證傳入 login、head、原始 REST 清單及數量；對合成規則逐一改變 repo、合併者、base、head、檔案狀態、路徑或數量時均不命中，並走一般分類。
- **C-3**：同時符合呼叫端排除與統計規則時只列 excluded；排除判定不確定或檔案缺失、截斷、數量不一致時列 unverified，均不呼叫統計函式。
- **C-4**：舊規則模組缺函式、規則表缺欄位、以及舊快照缺 `merged_by` 或 `head_ref` 時不命中，既有分類不變且新清單為空；新版快照離線重放結果一致。
- **C-5**：統計函式拋例外只將該 PR 標為 `unverified`／`evaluate_error`，其他 PR 繼續處理；既有兩類豁免遇 fail 仍不豁免。

## 修改範圍

- `src/mcqweekly/collect_compliance.py`：`_list_repo_merged_prs`、收集快照的函式與 `_evaluate_snapshot`，增加欄位、完整性閘門、可選規則呼叫及短路。
- `src/mcqweekly/compliance.py`：`ComplianceRecord`、`classify_and_build_report`、Markdown renderer，新增 id、獨立分類、總數及顯示。
- 擴充 merge-compliance 的收集、離線重放、分類與渲染測試，覆蓋 C-1～C-5。
- 更新 `docs/weekly-driver.md` 的 merge-compliance 一節：優先序、新鍵與 id、舊規則兼容、舊快照需重收及下游兼容；提醒仍命中 excluded 的 PR 不會自動轉成豁免，須由使用者調整設定。
- `docs/design-notes/222-merge-compliance.md` 加一行指向本設計，指出此處更新了分類順序與輸出契約。
