# #130 `run.json` 的 `list_failed` 診斷欄位

- **狀態**：已定稿並實作（對應 `docs/weekly-driver.md` 的「`list_failed` 的診斷欄位（#130）」）
- **相關文件**：
  - [docs/weekly-driver.md](../weekly-driver.md)（`run.json` 佈局與退出碼）
  - [docs/design-notes/120-collect-code.md](120-collect-code.md) §4（`collect-code` 的 `run.json` 診斷鍵）

本檔記錄 #130 的形狀、契約與被捨棄的方案。行為面的取捨在審查時由 PM 裁定（見 §4）。

---

## 1. 決定的形狀

`collect` 與 `collect-code` 的 `run.json`，只在**至少一個 repo 的 artifact 列表失敗、且不是 `--offline`** 時有這個頂層鍵：

```json
"list_errors": {
  "acme/widgets": {"kind": "exit_nonzero", "exit_code": 1,    "summary": "HTTP 403"},
  "acme/lib":     {"kind": "bad_output",   "exit_code": null, "summary": "bad_json"},
  "acme/tool":    {"kind": "runner_error", "exit_code": null, "summary": "gh_unavailable"}
}
```

- 全成功、或 `--offline`：整個鍵**不存在**（不是 `{}`）。選填鍵「非空才寫」有前例（`collect-code` 的 `targets_skipped`）。
- 鍵是 repo 的原樣拼法：與 `--repos` 清單的拼法逐字相同；每鍵恰一筆；不轉小寫（`load_repos` 已擋大小寫重複）。
- 每個值**恰三鍵**：`kind`、`exit_code`、`summary`。

| `kind` | 何時 | `summary` 值域 | 判定來源 |
|---|---|---|---|
| `runner_error` | `invoke_runner` 拋 ToolError（gh 起不來、runner 自己炸） | `gh_unavailable`｜`gh_failed` | 例外自己的 `code`；其他 code 一律折成 `gh_failed` |
| `exit_nonzero` | gh 結束碼 ≠ 0 | `HTTP <nnn>`｜`network`｜`auth`｜`other` | **只掃 stderr** |
| `bad_output` | `parse_artifact_pages` 拋 ToolError | `bad_json`｜`bad_shape`｜`bad_time`｜`bad_output` | 例外自己的 `code`；不在前三者 → `bad_output` |

`exit_nonzero` 的 `summary` 判定（依序，第一個成立就用）：

1. stderr 命中 `HTTP(?:/\d(?:\.\d)?)?\s*(\d{3})`（不分大小寫）且數字 100–599 → `HTTP <nnn>`，例如 `HTTP 403`。這個式子同時吃真實格式 `(HTTP 404)`、測試假資料 `HTTP 403 Forbidden`、代理的 `HTTP/1.1 407`。
2. 否則命中網路關鍵字（逐字、小寫比對）：`could not resolve host`、`dial tcp`、`i/o timeout`、`connection refused`、`connection reset`、`tls handshake`、`proxyconnect`、`temporary failure in name resolution` → `network`。
3. 否則命中驗證關鍵字：`authentication failed`、`bad credentials`、`requires authentication`、`invalid token` → `auth`。
4. 否則 `other`。

限流不會走到這裡：`stop_on_rate_limit` 讓 Pacer 先拋 `RateLimitStop`，`_artifacts.list_artifacts` 原樣往上丟。

介面：

```python
# src/mcqweekly/_artifacts.py
def gh_failure_summary(stderr: str) -> str:
    """純函式，只做 §1 的判定表；任何輸入都回封閉詞彙之一，不拋例外。"""

def list_artifacts(counting, repo: str) -> tuple[list[dict] | None, str | None, dict | None]:
    """第三值：成功 None；失敗 {"kind": str, "exit_code": int | None, "summary": str}。"""
```

不變量：

- `items is None` ⟺ `reason == "list_failed"` ⟺ 第三值不是 `None`。
- `reason` 的**值與時機不變**（兩個呼叫端拿到的 `err` 仍逐字是 `"list_failed"`），所以 `repo_reasons`／`incomplete_reasons`／exit code 不可能被這次改動改到——不是靠測試，是靠形狀。
- 三個呼叫端同步改：`collect.run_collect` 與 `collect_code._collect_online` 取第三值，`collect_arch_delta._Engine._listing` 丟棄（`items, err, _list_record = ...`），它的 listing 快取維持 `{"items", "error"}`。

## 2. 契約 C-1 … C-9

| 編號 | 契約 | 測試 |
|---|---|---|
| **C-1** | 當至少一個 repo 的 artifact 列表失敗且非 `--offline`，`run.json` 有頂層鍵 `list_errors`；其值為物件，每個值恰含 `kind`、`exit_code`、`summary` 三鍵，不多不少。全部成功或 `--offline` 時該鍵不存在（`"list_errors" not in run`），不是 `{}`。`run.json` 其餘鍵與 `schema_version` 不變。 | `test_c130a`（collect）、`test_c130d`（全成功）、`test_c130g`（collect-code 全成功） |
| **C-2** | `set(list_errors)` == 該次執行中 `list_artifacts` 回 `"list_failed"` 的 repo 集；每個鍵與 `--repos` 清單的拼法逐字相同；每 repo 恰一筆。**母體**（`gh issue list`）失敗造成的 `list_failed` 不產生條目——所以線上的 `collect` 中「`table.json` 的 `incomplete_reasons` 有 `list_failed` 而 `list_errors` 沒有」＝ 母體查詢失敗；`--offline` 一律沒有條目（`collect` 的離線重放遇到 manifest 沒有這個 repo 的條目時也記 `list_failed`）。 | `test_c130a` 的鍵集斷言；`test_fix2_issue_list_failure_takes_no_artifact_even_when_one_is_published` 的 `"list_errors" not in run` |
| **C-3** | 每次列表失敗恰有一個 `kind`，值在三者之內，對應固定：例外 → `runner_error`；`code != 0` → `exit_nonzero`；`parse_artifact_pages` 的 ToolError → `bad_output`。`RateLimitStop`／`QuotaStop` 造成的停止**不產生任何條目**，該 repo 的 `repo_reasons` 仍是 `rate_limited`／`quota_unknown`。 | `test_c130b`（bad_output）、`test_c130f`（runner_error）、`test_c130h`（限流）、`test_c130i`（兩種停止都由 `list_artifacts` 原樣往上丟）、既有限流與壞 JSON 測試 |
| **C-4** | `kind == "exit_nonzero"` 時 `exit_code` 等於該次 gh 的結束碼，型別 `int`（bool 不算），可為負；其他 kind 為 `null`。 | `test_c130a` 用 1、2、-9 三個值參數化 |
| **C-5** | `summary` 只能是 §1 表的值域之一（逐字、大小寫一致），單行 ASCII，長度 ≤ 16，無控制字元；`exit_nonzero` 的判定**只看 stderr**（stdout 不看、不存）；任何輸入都不拋例外（空字串 → `other`；`(HTTP 403)` 與 `HTTP 403` 都 → `HTTP 403`；`HTTP/1.1 407` → `HTTP 407`）。 | `test_gh_failure_summary_vocabulary`（`tests/test_artifacts_module.py`，表格化）、`test_c130j`（stdout 有 HTTP 碼也不算） |
| **C-6** | listing 的 stderr 含合成憑證樣式（`ghp_`＋36 字、`github_pat_`＋30 字、`Authorization: Bearer <32 字>`、`https://x-access-token:<32 字>@github.com/…?token=<32 字>`、40 字亂數）時，`run.json` 全文不含這些假值、不含其前 8 個字元，也不含 `ghp_`、`github_pat_`、`Bearer`、`x-access-token` 這些標記。 | `test_c130c` |
| **C-7** | 同一輸入下 `table.json`、`table.md`、`incomplete_reasons`、`repo_reasons`、`failed`、`exit_code`、stderr 與改動前相同；全成功時 `run.json` 與改動前逐位相同（新欄只在失敗時出現）。`list_errors` 不參與 exit code 計算。 | 既有全套 + `test_c130d`（鍵集） |
| **C-8** | `--offline` 零 gh 呼叫，且 `run.json` 沒有 `list_errors`（即使上次線上執行有失敗）；離線重放的 `repo_reasons`／table 不變。 | `test_c130e`（collect）、`test_c130l`（collect-code） |
| **C-9** | manifest（`lists`）、`artifacts.json`、`arch-weekly.json`／`arch-weekly.md`、`table.*`、`out.json` 不含此欄；`collect-arch-delta` 的 `run.json` 沒有此鍵、listing 快取仍是 `{"items", "error"}`。 | `test_c130k`（collect）、`test_c130m`（collect-code）、既有 `tests/test_collect_arch_delta.py` + `test_c130_listing_cache_keeps_only_items_and_error` |

## 3. 被捨棄的方案

1. **`list_artifacts_detailed` 新函式 ＋ 保留 `list_artifacts` 當二值包裝**：保住既有 arity，代價是多一個名字、一個只做 arity 轉接的 2 行函式，而且真正需要的兩個呼叫端都要改。改三值只多改一個呼叫端（arch-delta 丟棄），`tests/test_artifacts_module.py` 的重新匯出身份測試也不動。選三值。
2. **遮蔽後的原文尾巴**（黑名單式）：遮罩清單漏一種樣式就外洩，而 `run.json` 會跟著那一輪的輸出被複製、被上傳；測試本質上是在測一個 regex 清單的完備性，下一位加一個 provider，清單與測試一起漏；而三個 kind 裡只有 `exit_nonzero` 需要知道是哪一種失敗，那個答案就是 HTTP 狀態或「網路／驗證」。白名單式讓「憑證不得寫入」由構造保證（C-6）。代價是失去 DNS 主機名、TLS 細節這類原文；對 #130 的用途（分辨 403／404／500／網路／驗證、決定下一步找誰）足夠。
3. **獨立 `http_status` 欄位**：`summary` 已帶 `HTTP <nnn>`，再加一欄等於兩處真相，且多一個欄位要測。不加。
4. **寫進 manifest**（讓 `--offline` 也看得到上次失敗原因）：manifest 是輸入快取，混入診斷會多出「舊 manifest 沒有這個鍵」與「離線要不要回映」兩條規則，換來的是重放時的歷史原因——#130 要的是「這次為什麼失敗」，那個資訊屬於真的發了 gh 的那一次。不採。
5. **只留 `kind` ＋ `exit_code`，`summary` 連 HTTP 都不留**：同一個 exit 1 會分不出 403／404／500，診斷力不足，等於沒解決 #130。不採。
6. **只改 `collect`**：`collect-code` 是架構週報唯一的入口，跳過它等於留一半黑箱；且兩個呼叫端共用同一個 `list_artifacts`，一起改的邊際成本近零。

## 4. 未決

| 編號 | 內容 | 誰決定 |
|---|---|---|
| R-1 | 白名單式 vs 遮蔽後的原文尾巴 | **PM**（已裁定白名單式；見 §3 第 2 點） |
| R-2 | `summary` 要不要再加 HTTP 原因短語或 `auth`／`forbidden` 這種標籤 | PM（建議不要：`HTTP 403` 已經足夠且可 grep，多一層分類會漂） |
| R-3 | `list_failed` 字串仍與母體失敗共用。本單後可由有無條目區分，但字串沒分。改名（例如 `population_failed`）不在本單——會動 `repo_reasons`、`incomplete_reasons` 與下游讀者 | PM（建議另開單，不急） |
| R-4 | `summary` 是給人看的；機器判斷只能用 `kind` 與 `exit_code` | 已寫進本檔 §1 與 `docs/weekly-driver.md` |
| R-5 | `runner_error` 在生產只有 `gh_unavailable`／`gh_failed` 兩種；其他 ToolError code 只有測試注入可達，一律折成 `gh_failed` | 已定（C-3） |
| R-6 | **未驗**：`run.json` 在排程上是否會被當 artifact 上傳或外流 | 不影響設計：C-6 以「不得出現」處理 |
