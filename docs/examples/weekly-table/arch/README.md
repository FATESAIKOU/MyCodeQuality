# 週表 `--arch-delta` 範例（#156 PR-3）

這裡是 `mcq-report table --arch-delta` 的範例：輸入是一組合成的 taskquality-report（`reports/`）與一份合成的 `mcq-task-arch-delta`（`arch-delta.json`），輸出是 `table.json` 與 `table.md`。全部是合成資料：單是 `acme/widgets#N`，PR 號碼與 commit sha 都是假的。

| 檔 | 內容 |
| --- | --- |
| `reports/*.json` | 四張最小的 taskquality-report（只放表會讀的鍵：`metrics` 與 `prs`）。 |
| `arch-delta.json` | 合成的 `mcq-task-arch-delta`（`schema_version` 1），window 與下面的表相同。 |
| `table.json` | `mcq-report table --arch-delta` 的輸出。每列有 `code_quality`；summary 多五個鍵；頂層多 `formula`。 |
| `table.md` | `table.json` 的 Markdown：多一欄 `code_quality`，架構項 0 的列加註 `[arch0:<原因>]`，有 flags 的列加註 `[<flag>]`。 |

各列看到的情境：

- `acme/widgets#201`：架構與程式碼 Δ 都算得出；PR 是 `rebase_unchecked`，所以列有 flag `rebase_unchecked`。
- `acme/widgets#202`：架構項算不出（`no_modules`），架構項貢獻 0，列加註 `[arch0:no_modules]`；`arch_unavailable_by_reason` 計 1。
- `acme/widgets#203`：有一個 PR 是限流中止（`fetch_failed`），整票 `partial`，`code_quality` 為 `null`。
- `acme/widgets#204`：不在 `arch-delta.json` 內，`code_quality` 為 `null`。

重新產生（在 repo 根目錄，用 `src` 直接跑）：

```
PYTHONPATH=src python3 -m mcqreport.cli table --reports docs/examples/weekly-table/arch/reports --from 2026-11-21T00:00:00Z --to 2026-11-28T00:00:00Z --arch-delta docs/examples/weekly-table/arch/arch-delta.json --out docs/examples/weekly-table/arch/table.json --md docs/examples/weekly-table/arch/table.md
```

`tests/test_table_arch_examples.py` 重跑同一條指令並比對位元組，也檢查 `arch-delta.json` 的數字與 `qmetrics.code_quality.combine` 一致。
