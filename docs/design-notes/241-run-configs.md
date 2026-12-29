# #241 設計：`mcq-weekly run --configs`

- Issue：FATESAIKOU/MyCodeQuality#241
- 作者：`mycodequality-arch-w1-3`（專案架構師）
- 狀態：設計定稿（一個 PR 做完，不含自動從 GitHub 抓設定檔）

## 背景

`mcq-weekly run` 是 artifact 拿不到時的備援路徑，目前一律以內建 `DEFAULT_CONFIG` 計分（`src/mcqweekly/run.py:180`）；`collect` 則使用各 repo 打包在 artifact 內的 `taskquality-config`（`src/mcqweekly/collect.py:218`、`381`）。若兩者設定不同，備援產出的週表分數就無法直接頂替 `collect`。

## 1. 命令列介面

在 `mcq-weekly run`（`src/mcqweekly/cli.py:144-151`）新增一個選填參數：

- `--configs <path>`（預設 `None`）：指向一個 JSON 檔，指定各 repo 的 `taskquality-config`。
- 未帶 `--configs` 時，所有行為與輸出檔案（`reports/*.json`、`table.json`、`table.md`、`run.json`、`out.json`）必須與現在位元組相同。

`run_weekly()` 對應新增選填參數 `configs_path: str | None = None`（預設 `None`，相容既有呼叫端）。

## 2. 檔案格式

```json
{
  "kind": "mcq-weekly-run-configs",
  "schema_version": 1,
  "configs": {
    "owner/repo-a": {
      "kind": "taskquality-config",
      "schema_version": 3,
      "ticket_ref_keywords": ["..."],
      "verdict_sources": ["comments"],
      "github_review_role": "...",
      "verdict_pattern": "...",
      "review_roles": ["..."],
      "pass_verdicts": ["..."],
      "fail_verdicts": ["..."],
      "rework_keywords": ["..."],
      "ci_workflows": null,
      "ci_green_conclusions": ["success", "neutral", "skipped"]
    }
  }
}
```

規則：

- 頂層必須是 JSON object，且只允許 `kind`、`schema_version`、`configs` 三個鍵（多餘頂層鍵視為錯誤，避免拼字錯誤如 `"config"` 被悄悄忽略）。
- `kind` 必須為 `"mcq-weekly-run-configs"`，`schema_version` 必須為整數 `1`（沿用 `mcqweekly.repos.is_v1`）。
- `configs` 必須是 JSON object（允許 `{}`，代表全部 repo 照舊用 `DEFAULT_CONFIG`）。
- `configs` 的每個鍵必須通過 `mcqweekly.repos.check_repo(repo, "bad_configs")`（`OWNER/REPO` 規則與 `population.repos` 相同）。
- `configs` 的每個值直接交由既有的 `taskquality.formats.validate_config(cfg)` 驗證（支援 schema v1 / v2 / v3，不重複寫驗證規則）。

## 3. repo 名稱比對

- **大小寫不敏感**：`configs` 的鍵以 `repo.lower()` 正規化，與 `population["repos"]` 及每張單的 `owner_repo.lower()` 比對。
- **重複鍵拒絕**：若 `configs` 內出現大小寫不同但正規化後相同的兩個鍵（例如 `Owner/Repo` 與 `owner/repo`），以 exit 2 拒絕，不可後蓋前。
- **未知 repo 拒絕**：`configs` 中任一鍵若不在 `population["repos"]` 內，以 exit 2 拒絕。
- **未指定 repo**：出現在 `population["repos"]` 但不在 `configs` 中的 repo，照舊使用 `DEFAULT_CONFIG`。

## 4. 錯誤碼與檢查時機

所有錯誤皆透過 `ToolError` 在 CLI 層轉為 exit 2，且 **不可悄悄退回 `DEFAULT_CONFIG`**：

| 錯誤情境 | 錯誤碼 | exit |
|---|---|---|
| 檔案讀不到 / 非 UTF-8 / 非合法 JSON | 沿用 `read_json_file`（`file_unreadable` / `file_not_json`） | 2 |
| 頂層非 object、`kind`/`schema_version` 錯、缺或非 object `configs`、多餘頂層鍵、`OWNER/REPO` 不合法、大小寫重複鍵 | `bad_configs` | 2 |
| `configs` 內 repo 不在 `population["repos"]` | `unknown_config_repo` | 2 |
| 任一 repo 的 config 值未通過 `validate_config` | 原樣傳遞（`config_bad_shape` / `bad_pattern`） | 2 |

**檢查時機**：在 `run_weekly()` 中，緊接 `load_population(population_path)` 之後、`ensure_private_dir(work_dir, ...)` 與建立 `Pacer` 之前呼叫 `load_run_configs(configs_path, population)`。因此無論是一般模式、`--offline`、`--refetch`，或 `population["tickets"]` 為空，只要 `--configs` 有誤：

1. 不會發出任何 `gh` 呼叫（`gh_calls == 0`）。
2. 不會建立或覆寫 `runs/<n>/` 與 `out.json`。

## 5. 是否受 `safety.private_location` 限制

**決定：不限制。**

理由：

- `safety.private_location` 保護的是私有產出（`--work`、`--out`）與私有成本匯出（`--costs`），避免工單內容與花費資料誤落入 git worktree。
- `taskquality-config` 不是產出，內容只有計分規則設定（關鍵字、正則、角色名、workflow 名），屬於各 repo 本身就會版控或隨公開 artifact 上傳的設定檔。
- 這也與既有 `run --population`、`collect --repos`、`merge-compliance --config` 的作法一致；且允許設定檔位於 repo 內方便測試與版控備援設定。

## 6. 產出與邊界

- 本 PR 不在 `run.json` 新增欄位，保持未帶 `--configs` 時位元組不變，並控制 diff 在單一 PR 內。
- 單張單在 `score_ticket(snapshot, input_data, repo_config)` 執行階段若仍拋出 `TOOL_ERRORS`，維持既有行為記為 `failed_record(ticket, "score", e.code)`（exit 3）。

## 7. 契約與轉紅測試

| 編號 | 契約 | 轉紅測試 |
|---|---|---|
| C-1 | 未帶 `--configs` 時，輸出與既有行為位元組相同 | 同一份 population / snapshot / costs，比較不帶 `--configs` 與原基線的 `reports/*.json`、`table.json`、`table.md`、`run.json` 位元組完全相等 |
| C-2 | 帶 `--configs` 時，同一份 snapshot 算出的報告與 `collect` 用同一份 config 算出的相同 | 構造一份與 `DEFAULT_CONFIG` 不同的 config（例如不同 `pass_verdicts` 或 `review_roles`），分別跑 `run --configs` 與 `collect`（或直接 `score_ticket`），斷言報告內容完全相同且與 `DEFAULT_CONFIG` 不同 |
| C-3 | `population.repos` 中未列於 `--configs` 的 repo 照舊用 `DEFAULT_CONFIG` | population 含 A、B 兩個 repo，`--configs` 只列 A，斷言 A 用自訂 config、B 用 `DEFAULT_CONFIG` |
| C-4 | repo 名稱大小寫不敏感比對；大小寫重複鍵拒絕 | 測試 `--configs` 用 `OWNER/Repo` 匹配 `owner/repo` 可成功；同時列 `Owner/Repo` 與 `owner/repo` 回 exit 2 且錯誤碼為 `bad_configs` |
| C-5 | 外殼或檔案無效時在發 `gh` 之前 exit 2，且不寫出 `runs/` 與 `out.json` | 缺檔、壞 JSON、錯誤 `kind`、`schema_version: 2`、多餘頂層鍵、`configs` 非 object、無效 repo 字串，皆斷言 exit 2、假 `runner` 呼叫次數為 0、`work/out.json` 不存在 |
| C-6 | 任一 repo 的 config 未通過 `validate_config` 時在發 `gh` 之前 exit 2，不退回內建設定 | 缺必填鍵或非法 `verdict_pattern` 正則，斷言 exit 2（`config_bad_shape` / `bad_pattern`）、`gh` 呼叫次數為 0 |
| C-7 | `--configs` 含不在 `population.repos` 的 repo 時在發 `gh` 之前 exit 2 | 包含 `population.tickets` 為空的情況，斷言 exit 2（`unknown_config_repo`）、`gh` 呼叫次數為 0 |
| C-8 | `--configs` 位於 git worktree 內時允許讀取（不被 `private_location` 拒絕） | 在暫存 git repo 內建立合法 configs 檔並執行 `run --offline --configs`，斷言不被 `private_in_repo` 拒絕 |

## 8. 不在範圍／後續建議

- **不做**：自動從 GitHub 抓取各 repo 的 `taskquality-config`。
- **後續建議**：若後續覺得手動維護備援 `--configs` 檔容易漂移，可另開一張單，提供一個獨立指令（或明確 opt-in 步驟）從各 repo 的預設分支或指定 ref 拉取 `taskquality-config` 並產生 `mcq-weekly-run-configs` 檔案，再交給 `run --configs` 使用，維持 `run` 本身的離線與可預期性。
