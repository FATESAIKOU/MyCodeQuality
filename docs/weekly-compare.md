# 每週表前後對照：`mcq-report compare`

把兩份 `mcq-weekly-table`（每週表）並排比較，輸出每個指標的前、後數值與變化。只讀兩個輸入檔，不連網、不讀時鐘。

範例都用合成資料（單是 `acme/widgets#N`）。可執行的範例（兩組週表、`mcq-report compare` 的輸出）在 `docs/examples/weekly-compare/`，測試會釘住位元組。

## 用法

```
mcq-report compare <before.json> <after.json> --out <compare.json> [--md <compare.md>]
```

- `before.json`、`after.json`：`mcq-weekly-table`，`schema_version` 1 或 2。其他 kind 或版本 → exit 2。**兩份必須同版**：1 對 2 → exit 2 `bad_schema_version`（訊息含兩邊版號），不輸出 compare 檔（混版沒有共同基準，不輸出「不可比」文件）。
- `--out`：必填，寫入 `mcq-weekly-compare` JSON（鍵排序、縮排 2、結尾換行；同輸入位元組相同）。
- `--md`：選填，寫一張人看的 Markdown 表，一個指標一列。

錯誤時 exit 2，stderr 一行：`mcq-report: error <code>: <訊息>`。`bad_kind`、`bad_schema_version`、`bad_table`（缺欄位、型別不對）、`bad_json`、`unreadable`。

## 輸出

```json
{
  "kind": "mcq-weekly-compare",
  "schema_version": 1,
  "tool_version": "<mcq-report 版本>",
  "before": {"window": {"from": "...", "to": "..."}, "tickets": 20, "schema_version": 1},
  "after": {"window": {"from": "...", "to": "..."}, "tickets": 20, "schema_version": 1},
  "metrics": [ ... ],
  "warnings": []
}
```

- `before`／`after` 的 `schema_version` 記下輸入週表的版號（同版，1 或 2）。輸出 `schema_version` 是 2（見下面「輸出版本與指標名單」）。
- `tool_version`＝mcq-report 版本（產生這份比較的工具，不是兩份週表的版本；兩份週表各自的版本在 `before`／`after` 的 `schema_version` 裡，見「新舊不可直接比」）。
- `tickets` 同時在 `before`／`after` 與 `metrics` 的計數欄，兩處同值；`metrics` 那一筆是為了和其他計數欄一起逐欄比。

`metrics` 的順序固定，依序是：計數欄、三個 CI 成本欄、比率欄、分布欄、`flags`（三張逐 PR 清單的筆數，再加 `flags_null_prs`）。每個 summary 欄位都在內（`usage_by_role_model` 不是數值欄，不比）。

| 類別 | 欄位 | 形狀 |
|---|---|---|
| 計數（必需） | `tickets`、`prs_merged`、`review_rounds`、`fix_rounds`、`unreviewed_merged_prs`、`prs_without_ci`、`unparsed_verdict_lines`、`post_merge_verdicts`、`first_review_head_stale_prs`、`fix_prs_within_7d` | `{"name","before","after","delta"}` |
| 計數（選填，#101） | `ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete` | `{"name","before","after","delta"}`；被抑制時另有 `delta_reason` |
| 比率 | `review_first_pass`、`ci_first_green` | `{"name","before":{num,den},"after":{num,den},"delta_ratio"}` |
| 分布 | `review_rounds_dist`、`cycle_seconds_dist` | `{"name","before":{n,median,p90},"after":{…},"delta_median","delta_p90"}` |
| flags | `flags.merged_without_review`、`flags.merged_without_ci`、`flags.verdict_format_mismatch`、`flags_null_prs` | 計數欄；清單值是筆數（不比內容）；`flags_null_prs` 是 verdicts 為 null 的 PR 數 |

三個 CI 成本欄排在 `fix_prs_within_7d` 之後、`review_first_pass` 之前，不是整個 `metrics` 陣列的尾端。

## 輸出版本與指標名單

- **v2（21 個，現行）**：`metrics` 依序是下面這 21 個名稱。
  1. `tickets`
  2. `prs_merged`
  3. `review_rounds`
  4. `fix_rounds`
  5. `unreviewed_merged_prs`
  6. `prs_without_ci`
  7. `unparsed_verdict_lines`
  8. `post_merge_verdicts`
  9. `first_review_head_stale_prs`
  10. `fix_prs_within_7d`
  11. `ci_runner_seconds`
  12. `ci_billable_minutes`
  13. `ci_jobs_incomplete`
  14. `review_first_pass`
  15. `ci_first_green`
  16. `review_rounds_dist`
  17. `cycle_seconds_dist`
  18. `flags.merged_without_review`
  19. `flags.merged_without_ci`
  20. `flags.verdict_format_mismatch`
  21. `flags_null_prs`
- **v1（18 個，歷史，已不再產生）**：v2 去掉 `ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete` 三個 CI 欄，其餘 18 個名稱與順序相同。
- **規則**：`metrics` 的清單（名稱與順序）是契約；任何增、刪、改序都必須升輸出 `schema_version`。
- 下游讀取端只接受已知版本：`schema_version` 1 必須恰好 18 個指標、2 必須恰好 21 個指標；不做「≥2 自動放行」。
- 已輸出「標 1 卻有 21 個指標」的舊檔不合格式，需用 v2 重跑。

## 規則

- **計數**：`delta = after − before`。兩邊任一是 null → `delta` 是 null。十個必需的 summary 計數欄鍵必須存在（值可以是 null）；鍵缺少 → `bad_table`。現行 `mcq-report table` 產的表，這十欄都是整數（`tickets` 是列數；其餘九欄列是 null 的不計入，另記在 `<欄>_null_rows`）。
- **CI 成本欄（選填，#101）**：`ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete` 與它們的 `<欄>_null_rows` 都是選填。缺鍵或 `null` 不算 `bad_table`；有值時必須是非負整數，其他型別（字串、負數、布林）→ `bad_table`。舊 v1／v2 表沒有這三欄，仍可比較。
- **必要證據**：對每個成本欄，一邊的證據是該邊 `summary` 的 `key`、`key + "_null_rows"`、`ci_jobs_incomplete`、`ci_jobs_incomplete_null_rows` 四個值都是非 null 的整數。缺任何一個 → 該邊證據不足，`delta` 是 null，`delta_reason` 加上 `before_evidence_missing`／`after_evidence_missing`（兩邊都不足就兩個都加，排序去重）；**不是** `bad_table`，也不要求三欄成對出現。
- **覆蓋率抑制**：兩邊證據齊全後，若該欄在任一張表的 `summary.<key>_null_rows > 0`，或任一張表的 `summary.ci_jobs_incomplete > 0`，`delta` 是 null，`delta_reason` 加上對應的 `before_null_rows`／`after_null_rows`／`before_incomplete_jobs`／`after_incomplete_jobs`（排序去重）。`ci_jobs_incomplete` 欄本身也套同一規則（兩個下界的「未知數」不能直接相減）。只有兩邊都無 null 列且 `ci_jobs_incomplete` 都是 0 時，才有 `delta = after − before`，且不加 `delta_reason`。
- **同版不是完整性保證**：`schema_version` 相同只代表形狀規則相同，不代表兩張表的覆蓋率一樣；可比性由上面的必要證據、`_null_rows` 與 `ci_jobs_incomplete` 決定。
- **flags**：表頂層的 `flags` 有三張逐 PR 清單，只比筆數（清單長度）；另有 `flags_null_prs`（數字，不是清單）。舊表沒有 `flags`，或其中某張清單、`flags_null_prs` 缺漏，該計數是 null，**不是 0**。
- **比率**：兩邊的 `den` 都 ≥ 20 才算 `delta_ratio`＝`after_num/after_den − before_num/before_den`。結果是字串，四捨五入到小數 4 位（恰好在中間時遠離 0 進位，例如 `0.01875` → `"0.0188"`、`-0.01875` → `"-0.0188"`），用精確分數運算，位元組不受浮點影響。任一邊 `den` < 20 → `delta_ratio` 是 null，並加 `"conclusion": "sample_insufficient"`。
- **分布**（`median`、`p90`）：兩邊 `n` 都 ≥ 20 才給 `delta_median`、`delta_p90`。否則兩者都是 null，並加 `"conclusion": "sample_insufficient"`。
- **樣本門檻 20**：樣本不足時不下結論。Markdown 的「說明」欄寫「樣本不足，不下結論」。
- **新舊不可直接比**：輸入的週表版號（`before.schema_version`、`after.schema_version`）必須相同；混版（例如 1 與 2）直接拒絕，exit 2 `bad_schema_version`，不產生輸出（版號 2 的指標語義與版號 1 不同，數字不可直接相減）。同版之後，兩邊 rows 的 `config_digest` 集合不同 → `warnings` 含 `config_digest_differs`；`tool_version` 集合不同 → 含 `tool_version_differs`。這兩個只是警告，不會擋下輸出；Markdown 會把它寫在表的上方。
- **週表不完整**：任一邊的表頂層 `incomplete` 為 true → `warnings` 含 `before_incomplete` 或 `after_incomplete`（或兩個都有）；Markdown 另寫一行「週表不完整」。舊表沒有 `incomplete` 鍵，視為 false。這只是警告，不會擋下輸出。

`warnings` 永遠存在，沒有問題時是空陣列；內容已排序。

## Markdown 怎麼讀

```
| 指標 | 前 | 後 | 變化 | 說明 |
|---|---|---|---|---|
| prs_merged | 30 | 33 | +3 |  |
| review_first_pass | 1/19 | 4/20 | — | 樣本不足，不下結論 |
```

- `—` 表示 null（這一邊沒有值，或變化無法計算）。
- 比率的前、後欄是 `num/den`；變化欄是 `delta_ratio`。
- 分布的前、後欄是「中位、p90（n=）」。
- 計數變化前面加正負號（`+3`、`-1`、`+0`）。
- 三個 CI 成本欄被抑制時（必要證據不足或覆蓋不全），「說明」欄顯示「不可比（證據不全）」，變化欄是「—」。舊表（例如 `docs/examples/weekly-compare/` 的 v1 範例）重產後，這三列就是 `null` 加這個說明，示範舊表相容。

## 注意

- 比較兩週時，先看 `warnings`。出現任何警告，表示兩週用的設定或工具版本不同，數字不能直接當成「變好」或「變差」。
- 樣本不足的指標，即使有數字也不要解讀。
- 這個指令只比兩份表，不篩選單、不重算指標；窗（`window`）是產生表的人決定的。
- 週表的 `code_quality`（#156，只在給了 `--arch-delta` 時有）不在 compare 內：compare 仍只比既有的指標，兩份表含新鍵與頂層 `formula` 時照常比較、新鍵被忽略；納入 compare 另案。
