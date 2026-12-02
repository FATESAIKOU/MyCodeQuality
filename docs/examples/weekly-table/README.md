# 每週表 v2 範例（`mcq-weekly collect` 形狀）

這裡是可執行的 v2 週表範例，用來核對「真的 `mcq-weekly collect` 產出的表長什麼樣」（換 pin 前先比形狀用）。全部是合成資料：單是 `acme/widgets#N`、模型是 `vendor/model-x`／`vendor/model-y`，沒有真實 repo、單號或 PR 文字。

| 檔 | 內容 |
| --- | --- |
| `table.json` | 完整範例：3 列（正常、provisional、審查指標被白名單守衛打成 `null`），另有 1 張 failed、1 張 `no_artifact`、1 張 artifact 在 c/d 母體外（只進 `notes`）；`incomplete` 為 `true`、`incomplete_reasons` 2 項。 |
| `table.md` | `table.json` 的 Markdown（`render_md` 的輸出；有舊快照列時，合計列後多一行 `> CI 成本：…`；不完整時結尾再多一行 `> 不完整：…`，那一行由 collect 加，不是 `render_md` 的一部分）。 |
| `table-small.json` | 簡短範例：2 列（正常、provisional），`incomplete` 為 `false`、`incomplete_reasons` 空。 |
| `table-small.md` | `table-small.json` 的 Markdown。 |

## 怎麼產生的

不是手寫，也不是手改 JSON：`tests/weekly_table_examples.py` 用假 gh（artifact 清單、artifact zip、`gh issue list`）與合成 snapshot／config／成本輸入，真的跑 `mcqweekly.collect` 的完整路徑，再取它發佈的 `runs/001/table.json` 與 `table.md` 原樣寫出。所以 `failed_tickets`、`provisional_tickets`、`notes`、`incomplete` 都是 collect 自己的後處理產生的，與生產輸出同形。

重新產生（可編輯安裝的 venv 直接用第二行；否則用第一行）：

```
PYTHONPATH=src python3 tests/weekly_table_examples.py
python3 tests/weekly_table_examples.py
```

驗證範例仍與程式產出一致（重新跑一次 collect 並比對位元組）：

```
python -m pytest -q tests/test_table_examples.py
```

## 各檔看到的情境

`table.json`：

- `acme/widgets#101`：正常單，1 個已合併 PR、一次審查就過、CI 首綠；有成本檔（`usage` 兩個角色）；快照有 job 時間（181 秒、4 計費分）。
- `acme/widgets#102`：provisional（artifact 是 `prov`），計入 `provisional_tickets`，一次過 0/1、修正 1 輪；快照有 `jobs`（空陣列，成本 0）。
- `acme/widgets#103`：審查行結論「再看看」不在 `pass_verdicts`／`fail_verdicts` 白名單 → 守衛讓 `review_first_pass`、`fix_rounds`、`first_review_head_stale_prs` 為 `null`（`clean` 也是 `null`，週表不輸出 `clean`）；`unparsed_verdict_lines` 為 1。它的快照是**沒有 `jobs` 的舊快照**，所以 CI 成本三欄是 `null`，Markdown 的合計列後有 `> CI 成本：1 列…` 註記。
- `acme/widgets#104`：artifact 的 snapshot sha256 不符 → `failed_tickets` 一筆（`stage: verify`、`code: file_sha256`），`incomplete_reasons` 也有對應的 `verify:file_sha256`。
- `acme/widgets#105`：已關單但沒有 artifact → `incomplete_reasons` 的 `no_artifact`，`notes` 多一行說明。
- `acme/widgets#106`：有 artifact 但 label 不含 `層級:c`／`d`（不在 c/d 母體）→ 不收、不進列，只在 `notes` 記「1 ticket with artifacts were outside the c/d population and skipped」。

`table-small.json`：`acme/widgets#201`（正常、有成本、job 時間 90 秒／2 計費分）與 `acme/widgets#202`（provisional、兩個 30 秒 job → 60 秒／2 計費分），表完整。

## v1 → v2 的差異

- 頂層鍵集合相同（`kind`、`schema_version`、`tool_version`、`window`、`incomplete`、`incomplete_reasons`、`rows`、`summary`、`flags`、`failed_tickets`、`provisional_tickets`、`notes`）；只有 `schema_version`（v2 是 2）、`tool_version`（v2 是 `0.8.0`）與值不同。
- 值可能不同是刻意的：0.8.0 放寬內建審查行文法、加入白名單守衛（結論不在白名單時相關指標為 `null`）與架構／結構角色，同一份輸入在 0.7.1 與 0.8.0 下可能算出不同數字，`config_digest` 也會變。**v1 與 v2 的數字不要直接相比**（`mcq-report compare` 混版會 exit 2 `bad_schema_version`）。這與 `README.md` 的 0.8.0 release note 一致。
- `failed_tickets`／`provisional_tickets`／`notes` 是 0.7.0 加的（`schema_version` 當時沒升），v2 只是沿用；`mcq-report table` 單獨跑不會有這三個鍵，只有 `mcq-weekly collect` 會加。
