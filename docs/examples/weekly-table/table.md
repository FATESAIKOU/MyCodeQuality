# 每週表（mcq-weekly-table）

窗：2026-11-21T00:00:00Z ～ 2026-11-28T00:00:00Z；單數：3

| 單 | 模型 | 角色 | 成本 | 審查輪數 | 一次過 | CI 首綠 | 未審先合 | 無 CI 合併 | 首審過期（Q-8） | 7 天內修正（Q-9） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acme/widgets#101 | vendor/model-x、vendor/model-y | impl、review | 160000 | 1 | 1/1 | 1/1 | 0 | 0 | 0 | 0 |
| acme/widgets#102 | — | — | — | 2 | 0/1 | 1/1 | 0 | 0 | 0 | 0 |
| acme/widgets#103 | — | — | — | 0 | — | 1/1 | 1 | 0 | — | 0 |
| 合計 | vendor/model-x、vendor/model-y | impl、review | 160000 | 中位 —、P90 —（樣本不足） | 1/2（樣本不足） | 3/3（樣本不足） | 1 | 0 | 0 | 0 |

> 不完整：2 項（見 table.json 的 incomplete_reasons）
