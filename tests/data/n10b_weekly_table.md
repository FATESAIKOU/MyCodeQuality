# 每週表（mcq-weekly-table）

窗：2030-01-01T00:00:00Z ～ 2030-01-08T00:00:00Z；單數：20

| 單 | 模型 | 角色 | 成本 | 審查輪數 | 一次過 | CI 首綠 | 未審先合 | 無 CI 合併 | 首審過期（Q-8） | 7 天內修正（Q-9） | CI 秒 | CI 計費分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| acme/widgets#101 | vendor/model-x、other/model-y | impl、review | 40 | 1 | 0/1 | 1/1 | 0 | 0 | 0 | 0 | 100 | 2 |
| acme/widgets#102 | vendor/model-x、other/model-y | impl、review | 40 | 2 | 1/1 | 1/1 | 0 | 0 | 0 | 0 | 200 | 4 |
| acme/widgets#103 | vendor/model-x、other/model-y | impl、review | 40 | 3 | 0/1 | 2/2 | 1 | 0 | 1 | 1 | 300 | 6 |
| acme/widgets#104 | — | — | — | 0 | — | 0/1 | 1 | 0 | 0 | 0 | 400 | 8 |
| acme/widgets#105 | vendor/model-x、other/model-y | impl、review | 40 | 1 | 0/1 | — | 0 | 1 | 0 | 0 | 500 | 10 |
| acme/widgets#106 | vendor/model-x、other/model-y | impl、review | 40 | 5 | 2/2 | 2/2 | 0 | 0 | 2 | 0 | 600（未完成 1） | 12 |
| acme/widgets#107 | vendor/model-x、other/model-y | impl、review | 40 | — | — | 1/1 | 0 | 0 | 0 | 0 | — | — |
| acme/widgets#108 | vendor/model-x、other/model-y | impl、review | — | 0 | — | 0/1 | 1 | 0 | 0 | 0 | 800 | 16 |
| acme/widgets#109 | vendor/model-x、other/model-y | impl、review | 40 | 3 | 0/2 | 2/2 | 0 | 0 | 2 | 1 | 900 | 18 |
| acme/widgets#110 | vendor/model-x、other/model-y | impl、review | 40 | 2 | 1/1 | — | 0 | 1 | 0 | 0 | 1000 | 20 |
| acme/widgets#111 | vendor/model-x、other/model-y | impl、review | 40 | 3 | 0/1 | 1/1 | 0 | 0 | 0 | 0 | 1100 | 22 |
| acme/widgets#112 | — | — | — | 1 | 1/1 | 0/2 | 1 | 0 | 1 | 0 | 1200（未完成 1） | 24 |
| acme/widgets#113 | vendor/model-x、other/model-y | impl、review | 40 | 1 | 0/1 | 1/1 | 0 | 0 | 0 | 0 | 1300 | 26 |
| acme/widgets#114 | vendor/model-x、other/model-y | impl、review | 40 | 2 | 1/1 | 1/1 | 0 | 0 | 0 | 0 | 1400 | 28 |
| acme/widgets#115 | vendor/model-x、other/model-y | impl、review | 40 | 3 | 0/1 | — | 1 | 2 | 1 | 1 | 1500 | 30 |
| acme/widgets#116 | — | — | — | 0 | — | 0/1 | 1 | 0 | 0 | 0 | 1600 | 32 |
| acme/widgets#117 | vendor/model-x、other/model-y | impl、review | 40 | 1 | 0/1 | 1/1 | 0 | 0 | — | 0 | — | — |
| acme/widgets#118 | vendor/model-x、other/model-y | impl、review | 40 | 5 | 2/2 | 2/2 | 0 | 0 | 2 | 0 | 1800（未完成 1） | 36 |
| acme/widgets#119 | vendor/model-x、other/model-y | impl、review | 40 | 3 | 0/1 | 1/1 | 0 | 0 | 0 | 0 | 1900 | 38 |
| acme/widgets#120 | — | — | — | — | — | — | 0 | 0 | 0 | — | 2000 | 40 |
| 合計 | vendor/model-x、other/model-y | impl、review | 600 | 中位 —、P90 —（樣本不足） | 8/18（樣本不足） | 16/21 | 6 | 4 | 9 | 3 | 18600（未完成 3） | 372 |
> CI 成本：2 列沒有 job 時間資料（舊快照或資料不全），總計只含其餘列。
