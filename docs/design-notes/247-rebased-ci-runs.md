# #247 設計：rebase 後的 PR CI run 歸屬

- Issue：FATESAIKOU/MyCodeQuality#247
- 作者：openai/gpt-6.1-terra、google/gemini-helium-medium
- 狀態：PM 已裁定縮小範圍；一個實作 PR

## 背景與配對規則

現行 fetch 在 base repo 查詢 `event=pull_request`、目前 head branch，以 run 的 `pull_requests` 包含 PR number 或 `head_sha` 在目前 PR commits/head 內配對（`src/taskquality/fetch.py:702-732`）。兩條原規則對有效資料的執行順序、判斷與結果完全不動，包括 run 關聯另一 PR 但 SHA 命中本 PR 的現有行為；`pull_requests` 缺 key 維持現況（舊規則視同不命中），`pull_requests` 為 `null` 或非陣列時舊規則視為不命中、不拋錯，交由新規則判 `missing_data`。新規則只處理兩條都未命中的 run。

PR `head.ref` 必須為非空字串才評估新規則；若 PR `head.ref` 缺失或為空字串，不評估新規則、不查競爭 PR、不輸出診斷。補漏候選必須同時符合：`pull_requests` 是明確存在的空陣列；`event` 明確為 `pull_request`；`head_branch` 與 PR `head.ref` 逐字相同、區分大小寫；run `head_repository.id` 與 PR `head.repo.id` 為相同的有效正整數（布林值不算）；run 清單回應的 `created_at` 落在目標 PR `[created_at, merged_at 或 closed_at]`，兩端包含。open PR 沒有結束時間時區間為 `[created_at, +∞)`；closed PR 若沒有有效結束時間則不推定。所有日期解析重用 `formats.parse_iso_utc`（`src/taskquality/formats.py:65`），捕獲 `ToolError` 轉為 `missing_data` 診斷、不冒成 `bad_time`。合併時間優先於關閉時間；若 `merged_at` 非空但無效，不 fallback 到 `closed_at`，直接不推定並記 `missing_data`。這使用 run 清單的建立時間，不以完成時間判斷；合併前已建立、合併後才完成仍可計入。若缺少或無法解析必要欄位，該 run 不按新規則計入並輸出診斷；非空陣列且關聯其他 PR 不進新規則、不印診斷。

重開 PR 照 PM 裁定，只用從最初建立到最終合併／關閉的一段；中途關閉期間也在區間中。這可能誤納入該期間的 run，是此簡化的已知限制。run 在開啟或關閉／合併同秒可計入；若同一秒也落在競爭 PR 的含端點區間，視為歧義，不補入。

## 競爭 PR 與查詢成本

僅當目標 PR `head.ref` 非空且有符合上述條件的補漏候選時，查詢同一 base repo 的 `pulls?head=<owner>:<ref>&state=all&per_page=100`，URL encode 參數並使用 `gh api --paginate`（此查詢可見同一 base repo 下所有 `base.ref` 的 PR，不查別的 base repo）。owner 取目標 PR `head.repo.owner.login`；缺失時不查、不補入並診斷。只查一次（一次含分頁的查詢；同一次 fetch 可按 base repo、head owner/ref 快取）；排除目標自身，對結果用 `head.repo.id` 和 `head.ref` 再確認同來源同分支，不能只憑 owner/ref 斷定。其他 PR 的區間按同一含端點規則計算；候選時間落在任何一個競爭區間則排除並診斷。若返回的可能競爭 PR 缺必要 ID、ref 或時間，不能排除它的競爭可能時，相關候選不補入並診斷；明確不同來源或不同 ref 則不構成競爭。查詢失敗、分頁失敗或回應格式不合法按現有 fetch 分頁錯誤路徑報錯，不把失敗當空清單，不覆寫既有快照。

一般 PR 沒有補漏候選時新增 API 呼叫 **0 次**；有候選時新增一次競爭 PR 分頁查詢，實際 HTTP 請求數等於頁數；新補入的 run 仍可能依既有流程產生 attempt 與 jobs 請求。一次 fetch 的快取不跨次持久化。舊 attempts、jobs、去重及排序維持既有流程，不新增 attempt 查詢以判定時間。

## 診斷、相容性與限制

採最小 stderr 診斷：每個無法歸屬的可能補漏 run 輸出一行 `ci_match_skipped: <PR id> run <run id>: <reason>`；`<PR id>` 使用 `output_pr_id`（`src/taskquality/fetch.py:650`），`reason` 為 `missing_data` 或 `ambiguous_pr`，按 `(output_pr_id, run id 排序鍵, reason)` 排序去重，其中有效整數 run id 由小到大排在前、`unknown` 排在最後。無可用 run id 時以 `unknown` 顯示。僅對 PR `head.ref` 非空、兩條舊規則未命中、空關聯或關聯欄缺失／無效、其他已知欄位不矛盾的可能候選診斷；明確不同 event、branch、repo ID 或時間超出區間，以及非空陣列關聯其他 PR 的 run 靜默排除。診斷不寫快照或報告、不改 exit code；既有輸出及沒有需診斷候選的 stderr 保持不變。已知符合第三條但競爭查詢失敗時照上述錯誤處理。

snapshot schema v1、report schema 和工具版本本單均不變；新 fetch 只可能多出符合條件的既有格式 ci_runs，舊快照不含漏掉的 run，離線重算位元組不變，須線上 `--refetch` 才能嘗試補回。stderr 是抓取當次的提示，不會在日後離線重算時保留。

現有 run 查詢依目前 branch 和 event 分頁，GitHub 對篩選查詢有 [1,000 筆上限](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-repository)；本單不切分時間、不處理分支改名、不查別的 base repo 的競爭 PR、不處理 GitHub 已刪除或無法取得的 run。重開 PR 中間關閉、同秒相鄰 PR、歷史改名、跨 base repo 競爭及查詢範圍之外的候選，可能導致漏算或誤算，無法保證所有資料合併前後完全一致。[force-push timeline](https://docs.github.com/en/graphql/reference/pulls#headrefforcepushedevent) 的前後 SHA 可提供部分較直接證據，但額外需要每 PR 至少一次、可能多頁的查詢，且不包含所有歷史；本單不抓 timeline。

## 契約與轉紅測試

| 編號 | 契約 | 轉紅測試 |
|---|---|---|
| C-1 | 無競爭、資料齊全的 rebase PR，在合併前後取得同樣的 runs | 假 API 在合併前以 PR 關聯提供舊、新 head，合併後將舊 run 關聯清空並從 commits 移除；斷言兩次 run id/attempt 集合與 CI 計分相同 |
| C-2 | 分支先後重用時各算各的，邊界重疊則不猜 | 兩個同 head PR 的不重疊區間各放一個舊 head run，分別 fetch 各只計自己的 run；再令兩區間相接且 run 在相接秒，兩邊均排除並輸出 `ambiguous_pr` |
| C-3 | 既有兩條配對與一般輸出完全不變 | 固定原有測試快照逐位元組比對；包括關聯另一 PR 但 SHA 命中目標仍按原規則計入，且無補漏候選時不查競爭 PR、不新增 stderr |
| C-4 | 同名 fork 不混淆，同一來源同分支對同一 base repo、不同 base 分支的重疊 PR 不猜 | 同 ref 不同 repo ID 的 run 不補入；同 repo ID、同 ref、同 base repo、不同 `base.ref` 的兩個 PR 時間重疊時空關聯候選排除並診斷；非空陣列關聯其他 PR 且 SHA 不命中不補入且不印診斷 |
| C-5 | 含端點與重開規則明確 | 無競爭時在 PR created、merged/closed 同秒的候選可計入，區間外不計；重開 PR 中途關閉期間的候選依整段區間處理；合併前建立、合併後完成仍計入 |
| C-6 | 缺資料或競爭查詢失敗不靜默誤算 | 涵蓋缺 run/PR repo ID、時間、owner、`merged_at` 非空但無效（不 fallback 到 `closed_at`）、`pull_requests` 缺 key／`null`／字串／物件（不拋錯），以及可能競爭 PR 欄位缺漏時不補入；斷言完整 stderr 行使用 `output_pr_id`、排序為整數 run id 由小到大且 `unknown` 最後、去重正確；競爭查詢失敗、壞 JSON 或後頁失敗回既有 fetch 錯誤且不覆寫檔案 |
| C-7 | 舊快照重算不變，補漏才有額外查詢 | 舊快照離線重算的報告位元組相同且無新警告；新 fetch 無候選時競爭查詢 0 次，有多個候選時只做一次含多頁查詢並保留既有 attempts/jobs 去重 |

## PR 切分

一個 PR 完成第三條規則、延遲競爭查詢、stderr 診斷、同步更新 `docs/taskquality.md`（fetch 配對說明與限制）與上述測試；不改 CI 計分公式、schema、timeline、run 分頁策略或其他 event。

## 模組切割（#247 跟進：CI 1000 行閘門）

新增 `src/taskquality/ci_match.py`：只放第三條規則的純判定與診斷格式化，僅依賴 `taskquality.formats`，由 `fetch.py` 單向匯入（不得反向匯入）。對外介面：

- `positive_int(value) -> int | None`
- `evaluate_rule3_candidates(unmatched_runs, pr_data, head_ref, pr_head_repo_id, output_pr_id) -> (candidates, diagnostics)`
- `resolve_rule3_with_competing(candidates, competing_prs, pr_num, head_ref, pr_head_repo_id, output_pr_id) -> (accepted_runs, diagnostics)`
- `missing_data_diagnostics(candidates, output_pr_id) -> diagnostics`（owner 缺失時將候選記為 `missing_data`）
- `emit_ci_match_diagnostics(diagnostics) -> None`（排序去重後寫 stderr）
- 型別別名 `Diagnostic`、`Diagnostics`；`_parse_iso_optional`、`_pr_time_window`、`_in_time_window`、`_run_id_display` 維持模組私有。

留在 `fetch.py`：`gh api` 呼叫（含競爭 PR 查詢與 URL）、`competing_prs_cache` 快取與 key、`execute_with_retry`／`incomplete_pagination`／`parse_paginated_json` 錯誤路徑、owner 擷取、`ci_match_diagnostics` 累積與檔尾輸出。行為與 stderr 位元組不變；搬移後 `fetch.py` 約 900 行（原 1,124 行）。
