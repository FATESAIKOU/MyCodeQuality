# Task Quality (`taskquality`) 規格與說明

`taskquality` 是針對單一工單（ticket）執行過程品質的量測工具。它與程式碼全域指標（`qmetrics repo`）互不依賴，不引入 `qmetrics`、不用浮點數、不讀系統時鐘、計算階段不連網，完全採確定性演算法產出結果。

本工具提供三大子命令：
- `taskquality fetch --ticket OWNER/REPO#N [--search-repo OWNER/REPO ...] [--pr OWNER/REPO#N ...] --out SNAPSHOT.json`：唯一連網之子命令，透過 GitHub API 取得工單候選 PR 及其審查、CI 等資訊，產出確定性快照檔。
- `taskquality score --snapshot SNAPSHOT.json [--input INPUT.json] [--config CONFIG.json] [--json]`：讀取快照與外部輸入，依慣例設定計算品質指標並輸出報告。
- `taskquality defaults`：印出內建預設的 config JSON，可供自訂設定時複製與修改。

---

## 1. 快照格式（Snapshot）

快照（Snapshot）由取得層（`fetch`）抓取 GitHub 資料後產出，作為 `score` 的主要輸入。快照檔不含抓取時刻、帳號；但含 PR 標題／本文／留言第一行，私有 repo 的快照不要 commit 到公開 repo。

**快照如何離開 runner（artifact 公開範圍）**：`task-quality-report.yml` 會把整個 `mcq-task` 目錄（含 `taskquality-snapshot.json`，即上面的 PR 標題、PR 本文、留言第一行）上傳成 GitHub Actions artifact。**公開 repo 上，這個 artifact 視同公開**：任何已登入 GitHub 的使用者都能下載（保留期內；repo 管理者可刪除）。私有 repo 的 artifact 只有能讀該 repo 的人能下載；但跨 repo 彙總（`mcq-weekly collect`）會以唯讀身分把這些 artifact 讀走，寫入彙總端的 `--work` 目錄與週表，所以彙總端要自行確保發佈面不公開。code artifact（qmetrics 輸出）含函式名、路徑與行數，同理。

```json
{
  "kind": "taskquality-snapshot",
  "schema_version": 1,
  "ticket": "acme/widgets#11",
  "ticket_labels": [
    {"at": "2030-01-02T02:00:00Z", "action": "labeled", "label": "status:in-progress"}
  ],
  "prs": [
    {
      "id": "acme/widgets#21",
      "title": "Add widget cache",
      "body": "Closes #11",
      "state": "closed",
      "draft": false,
      "created_at": "2030-01-02T03:00:00Z",
      "merged_at": "2030-01-02T05:00:00Z",
      "closed_at": "2030-01-02T05:00:00Z",
      "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "merge_commit_sha": "2222222bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "comments": [
        {"id": 501, "created_at": "2030-01-02T04:00:00Z", "first_line": "審查：vendor/model-x 結論：要修（head 0000000）"},
        {"id": 502, "created_at": "2030-01-02T04:50:00Z", "first_line": "審查：vendor/model-x 結論：可以 merge（head 1111111）"}
      ],
      "reviews": [
        {"id": 601, "submitted_at": "2030-01-02T04:55:00Z", "state": "APPROVED", "commit_id": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
      ],
      "ci_runs": [
        {"run_id": 9001, "workflow": "ci", "event": "pull_request", "head_sha": "0000000ccccccccccccccccccccccccccccccccc", "run_attempt": 1, "created_at": "2030-01-02T03:01:00Z", "status": "completed", "conclusion": "failure", "jobs": []},
        {"run_id": 9002, "workflow": "ci", "event": "pull_request", "head_sha": "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "run_attempt": 1, "created_at": "2030-01-02T04:41:00Z", "status": "completed", "conclusion": "success", "jobs_total_count": 3,
         "jobs": [
           {"status": "completed", "conclusion": "success", "started_at": "2030-01-02T04:41:10Z", "completed_at": "2030-01-02T04:43:10Z"},
           {"status": "completed", "conclusion": "failure", "started_at": "2030-01-02T04:41:15Z", "completed_at": "2030-01-02T04:42:16Z"},
           {"status": "completed", "conclusion": "success", "started_at": "2030-01-02T04:41:20Z", "completed_at": "2030-01-02T04:41:50Z"}
         ]}
      ]
    }
  ]
}
```

### 欄位說明
- `kind`: 固定為 `"taskquality-snapshot"`。
- `schema_version`: 目前為 `1`。
- `ticket`: 工單識別，格式為 `owner/repo#number`。
- `ticket_labels`（選填；`fetch` 一律輸出，沒有事件時為 `[]`）: 工單的標籤加上／移除事件，每筆為 `{"at", "action", "label"}`。
  - `action`: `"labeled"` 或 `"unlabeled"`。
  - 依 (`at`, `action`, `label`) 排序；**不含操作者**。
  - 沒有這個鍵的舊快照照常計算（`score` 的輸出不變）。
- `prs`: 陣列，依 PR 識別 `(owner/repo, number)` 排序。
  - `id`: PR 識別，格式為 `owner/repo#number`。
  - `title`, `body`: PR 標題與內文。
  - `state`: `"open"` 或 `"closed"`。是否已合併由 `merged_at` 判定。
  - `created_at`, `merged_at`, `closed_at`: ISO 8601 UTC 時刻字串（`YYYY-MM-DDTHH:MM:SSZ`）。未發生為 `null`。
  - `head_sha`: 40 碼十六進位字串。
  - `comments`: 留言清單，只存第一行 `first_line`。
  - `reviews`: GitHub 正式 Review 清單。`state` 包含 `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED`, `DISMISSED`。
  - `ci_runs`: Actions 執行記錄，包含 `run_id`, `workflow`, `head_sha`, `run_attempt`, `status`, `conclusion`。新 `fetch` 另寫選填的 `jobs` 與 `jobs_total_count`：
    - `jobs`（選填；舊快照沒有）：該 attempt 的 job 清單。每個 job **只有** `status`、`conclusion`、`started_at`、`completed_at` 四個鍵；不存 job `id`、名稱、runner、labels 或 steps。`status` 是非空字串；`conclusion` 可為 `null`；兩個時間可為 `null`，格式為 ISO 8601 UTC（允許小數秒，`score` 計算時截到整秒，快照存原樣）。job 以 id 升冪排序後再拿掉 id，所以快照位元組與 API 回傳順序無關。沒有 job 時是 `[]`。
    - `jobs_total_count`（選填）：jobs 分頁各頁 `total_count` 的最大值（非負整數）。它只當完整性交叉檢查，不是成本的一部分；所有頁都沒有可用值時不寫這個鍵。
    - 兩個鍵都**可缺**；`schema_version` 仍為 `1`。舊工具忽略未知鍵，新工具把缺 `jobs` 視為「沒有可信的 job 資料」（見 §4 成本指標）。

---

## 2. 外部輸入檔格式（External Input）

外部輸入檔（`--input`）由導入方或使用方的成本管理模組產生，提供無法從 GitHub 公開資料取得的執行資訊（例如 token 用量、模型費用、內部會話計數或審查結果覆寫）。

```json
{
  "kind": "taskquality-input",
  "schema_version": 1,
  "ticket": "acme/widgets#11",
  "started_at": "2030-01-02T02:00:00Z",
  "usage": [
    {
      "pr": "acme/widgets#21",
      "role": "impl",
      "provider": "vendor",
      "model": "model-y",
      "input_tokens": 120000,
      "output_tokens": 8000,
      "cache_read_tokens": 90000,
      "cache_write_tokens": null,
      "cost_micro_usd": 410000
    }
  ],
  "counters": {
    "compactions": 2,
    "sessions": 3
  },
  "prs": {
    "acme/widgets#21": {
      "verdicts": [
        {"at": "2030-01-02T04:00:00Z", "role": "審查", "model": "vendor/model-x", "verdict": "fail", "head": "0000000"},
        {"at": "2030-01-02T04:50:00Z", "role": "審查", "model": "vendor/model-x", "verdict": "pass", "head": "1111111"}
      ],
      "rework": false
    }
  }
}
```

### 欄位說明
- `kind`: 固定為 `"taskquality-input"`。
- `schema_version`: 目前為 `1`。
- `ticket`: 必須與快照的 `ticket` 完全一致，否則視為 `ticket_mismatch` 工具錯誤。
- `started_at`（選填）: 開工時刻（UTC）。未提供時，若 config 有 `started_label`（config v2）且快照有該標籤的 `labeled` 事件，改採該標籤最早一次的時刻（`cycle_basis: "ticket_label"`）；再沒有，才採最早建立的 PR `created_at`。
- `usage`（選填）: Token 與成本記錄陣列。各 token 與 `cost_micro_usd` 均為非負整數（避免浮點數；費用單位為微美元 micro-USD，即百萬分之一美元）。每項可再帶兩個選填鍵：
  - `weighted_micro_units`: 非負整數或 `null`（加權單位，微單位）。`null` 表示該項未計價（例如免費模型），不是 0。只要任何一項帶有此鍵（值可為 `null`），報告的 `by_model`、`by_role_model`、`totals` 會多出 `weighted_micro_units` 與 `weighted_null_rows` 兩鍵（見下）。
  - `agent`（選填，字串或 `null`）: 存在且非 `null` 時必須是非空字串；`null` 視同沒帶。這是輸入方的識別資訊，**不進任何輸出**：報告、`warnings`、`missing` 與錯誤訊息都不會出現它的值（錯誤訊息只指出鍵名）。
- `counters`（選填）: 名稱與非負整數的對應物件，原樣輸出至報告。
- `prs.<id>.verdicts`（選填）: 覆寫特定 PR 的審查結論序列。若存在（包含空陣列），該 PR 的 `verdicts_source` 記為 `"input"`；若給定 `null`，則該 PR 審查各項輸出為 `null`，原因為 `input_null`。
- `prs.<id>.rework`（選填）: 布林值或 `null`，覆寫特定 PR 的返工推斷結果，`rework_source` 記為 `"input"`。

---

## 3. 設定格式（Config）

`--config` 定義了工單關聯、審查結論擷取正規式、返工關鍵字等慣例。執行 `taskquality defaults` 可取得內建預設值：

```json
{
  "kind": "taskquality-config",
  "schema_version": 1,
  "ticket_ref_keywords": ["closes", "close", "closed", "fixes", "fix", "fixed", "resolves", "resolve", "resolved", "refs", "ref"],
  "verdict_sources": ["comments"],
  "github_review_role": "審查",
  "verdict_pattern": "^(?P<role>\\S*審查)：(?P<model>[^（）\\s]+(?: (?!結論：)[^（）\\s]+)*)(?:(?:（(?P<note>[^）]*)） ?)| )結論：(?P<verdict>[^（]+?)(?:（[^）]*）)?（(?:(?![0-9a-f]{7})(?!head )[^）;；])*head (?P<head>[0-9a-f]{7,40})(?:[；;，,][^）]*)?）",
  "review_roles": ["審查"],
  "pass_verdicts": ["可以 merge", "通過"],
  "fail_verdicts": ["要修", "要退回", "要退回設計"],
  "rework_keywords": ["修正", "fix", "fixes", "follow-up", "revert"],
  "ci_workflows": null,
  "ci_green_conclusions": ["success", "neutral", "skipped"]
}
```

### config v2（`schema_version: 2`）

新增兩個選填鍵；只有用了新鍵的 config 才需要寫成 v2。

- `started_label`（字串，非空）: 開工標籤。沒有 `input.started_at` 時，取快照中該標籤**最早一次** `labeled` 的時刻，報告的 `cycle_basis` 為 `"ticket_label"`。快照沒有 `ticket_labels`，或找不到該標籤，就往下採 PR `created_at`（`"first_pr_created"`）。標籤常在開單後幾秒內加上，所以它是近似的開工時刻。
- `ci_required`（布林，預設 `true`）: `false` 時 `clean` 不看「每個合併的 PR 都要有 CI run」這一條。沒有 CI run 的合併 PR 仍計入 `prs_without_ci`，`ci_first_green` 仍為 `null`（`no_ci_runs`）；CI 失敗仍使 `clean` 為 `false`；CI 還沒跑完（`ci_incomplete`）仍使 `clean` 為 `null`。
- 版本規則（v3 起有修訂，見下節）：
  - v2 起 `schema_version` 接受 `1` 與 `2`；v3 起接受 `3`，見下節。
  - v2 必須有 v1 的所有必填鍵。
  - **v1 config 出現 `ci_required` 或 `started_label` 是 `config_bad_shape`（exit 2）。** 這是刻意收緊：v1 過去會靜靜忽略未知鍵，現在帶新鍵的 v1 檔直接報錯，避免版本不一致時算出不同的 `clean`。其他未知鍵仍被忽略。
  - 錯誤訊息的版本文字在 v3 起改為 `schema_version=1, 2 or 3`（見 config v3 小節）。
- `cycle_basis` 的值現在可能是：`"input_started_at"`、`"ticket_label"`、`"first_pr_created"`，或 `null`。

### config v3（`schema_version: 3`）

新增四個選填鍵，讓團隊改用自己的架構審查用語（#140）。只有寫了新鍵的 config 才需要寫成 v3；不寫新鍵時行為與 v1／v2 完全相同。

| 鍵 | 型別 | 缺省（＝現行預設） | 驗證（不符即 `config_bad_shape`，exit 2） |
|---|---|---|---|
| `structure_note_markers` | 字串陣列；`[]` 關閉此規則 | `["架構", "結構"]` | 每個元素是非空白字串（trim 後非空）；最多 16 個元素、每個元素最多 64 字 |
| `arch_role_prefixes` | 字串陣列；`[]` 關閉架構分派 | 內建文法：`["架構", "結構", "架構師"]`；自訂文法：`[]` | 每個元素非空、**不含任何空白字元**（`" 架構"`、`"架 構"` 會被拒絕，因為角色擷取以 `\S*` 開頭，含空白的元素永遠不會命中）；最多 16 個元素、每個元素最多 64 字 |
| `arch_role_suffix` | 非空字串 | `"審查"` | trim 後非空、**不含任何空白字元**、最多 64 字；以 `re.escape` 組進角色擷取，正則特殊字元（如 `.`）當字面字元 |
| `arch_verdict_pattern` | 字串 | 內建文法：內建的架構 pattern；自訂文法：無 | 最多 512 字；必須可編譯（否則 `bad_pattern`）；必須有具名群組 `role`、`verdict`、`head`（`model`、`note` 可省略）；`model` 缺省時架構行的 `model` 為 `""` |

- **版本規則**：`schema_version` 接受 `1`、`2` 與 `3`；錯誤訊息的版本文字為 `schema_version=1, 2 or 3`。v1 或 v2 config 出現任一新鍵是 `config_bad_shape`（訊息 `config key K requires schema_version=3`）。v3 須有 v1 的所有必填鍵，並接受 v2 的鍵。`taskquality defaults` 仍印出 `schema_version: 1` 且不含新鍵。
- **交叉規則**：自訂 `verdict_pattern`（與內建字串不相等）且 `arch_role_prefixes` 非空時，必須同時有 `arch_verdict_pattern`；否則 `config_bad_shape`（`arch_role_prefixes needs arch_verdict_pattern with a custom verdict_pattern`）。內建文法加 `arch_role_prefixes` 而不寫 `arch_verdict_pattern` 是合法的，使用內建的架構 pattern。`taskquality score` 在載入 config 後立即檢查此規則（exit 2）。
- **哪個行為由鍵決定、哪個守衛仍看文法**：
  - 架構角色行的判斷、架構 pattern 分派、角色名擷取、`structure_note` 規則：由上表的鍵決定（鍵缺席時依文法填上缺省值）。
  - **結論白名單守衛（`unrecognized_verdict`）仍只看是否為內建文法**，不由任何新鍵開啟或關閉。因此自訂文法加了 `arch_*` 鍵，守衛也不會開啟。
- **已知差異（只在 `review_roles` 含 `架構審查` 時出現）**：預設 `review_roles` 為 `["審查"]`，架構行不計入任何指標，不論文法為何，結果相同。若把 `架構審查` 加進 `review_roles`：
  - 內建文法下，結論不在 `pass_verdicts`／`fail_verdicts` 的架構行被守衛攔下，計入 `unparsed_verdict_lines` 與 `unrecognized_verdict`，不進審查序列 V。
  - 自訂文法加了 `arch_*` 鍵時，守衛不作用，同一行會進 V（`verdict` 為 `other`），使審查計數與 `first_review_pass`、`fix_rounds`、`approved_head_stale` 依位置變成 `null`（`unrecognized_verdict`）。
  - 這是已知限制，由 `tests/test_arch_config.py` 鎖定兩種結果。
- **不防 ReDoS**：`arch_verdict_pattern` 與 `verdict_pattern` 同樣對每則留言的第一行做 `match`，信任等級相同（config 由 repo 維護者提供）。長度上限（512 字）只用來擋誤貼或過大的值，**不保證 pattern 不會災難性回溯**。
- **角色比對與仍寫死的部分**：角色擷取是 `^(\S*<suffix>)：`，分隔的全形冒號 `：` 與 `VERDICT_LINE_PREFIX_RE`（`unparsed` 判斷）仍寫死，不受新鍵影響；自訂 suffix 不是「審查」時，該角色行對 `unparsed` 的計數不作用。
- **digest**：新鍵存在時才進 `config_digest`（與 `ci_required`、`started_label` 相同）。明寫了預設值的 config 與省略的 config 行為相同，但 digest 不同；這是 config 文字不同，不做正規化。
- **`mcq-weekly` 彙整端**：彙整端只接受它支援的 config 版本。使用 config v3 的 repo，其彙整端（mcq-weekly）需先升級到含 #140 的版本，否則舊版會拒絕該 artifact（`config_schema_mismatch` 或 `files_bad_shape`）。未使用新鍵的 repo 不受影響。

### 雜湊計算（`config_digest`）
- 針對 18 個既定認得的鍵（含 `ci_required`、`started_label`，以及 config v3 的四個選填鍵，只有存在時才雜湊），依 `json.dumps(filtered, sort_keys=True, separators=(",", ":"), ensure_ascii=True)` 序列化後計算 SHA-256。
- 輸出格式為 `"sha256:" + 64碼小寫十六進位`。

---

## 4. 報告格式（Report）

`taskquality score --json` 產出之報告結構如下。報告的 `schema_version` 目前為 `2`（0.7.1 以前為 `1`）：鍵集合與 v0.7.1 相同，但指標值的語義變了（白名單、守衛、放寬、架構角色），同一份輸入前後可能算出不同值，兩版不可直接比。`mcq-report table` 只收 `schema_version` 2 的報告。

```json
{
  "clean": false,
  "config_digest": "sha256:…",
  "counters": {
    "compactions": 2,
    "sessions": 3
  },
  "excluded_prs": [
    {
      "pr": "acme/widgets#30",
      "reason": "no_ticket_ref"
    }
  ],
  "kind": "taskquality-report",
  "metrics": {
    "approved_head_stale": 0,
    "ci_billable_minutes": 5,
    "ci_first_green": {
      "den": 1,
      "num": 0
    },
    "ci_jobs_incomplete": 0,
    "ci_runner_seconds": 211,
    "cycle_basis": "input_started_at",
    "cycle_seconds": 10800,
    "first_review_head_stale_prs": 1,
    "fix_rounds": 1,
    "nonstandard_verdict_lines": 0,
    "post_merge_verdicts": 0,
    "prs_closed_unmerged": 0,
    "prs_merged": 1,
    "prs_open": 0,
    "prs_without_ci": 0,
    "re_reviews": 1,
    "review_first_pass": {
      "den": 1,
      "num": 0
    },
    "rework_prs": 0,
    "structure_note_verdicts": 0,
    "unparsed_verdict_lines": 0,
    "unreviewed_merged_prs": 0
  },
  "missing": [
    {
      "field": "usage.by_model[vendor,model-y].cache_write_tokens",
      "reason": "input_null"
    },
    {
      "field": "usage.totals.cache_write_tokens",
      "reason": "input_null"
    }
  ],
  "prs": [
    {
      "approved_head_stale": false,
      "ci_first_green": false,
      "ci_first_head": "0000000ccccccccccccccccccccccccccccccccc",
      "ci_runs": 2,
      "created_at": "2030-01-02T03:00:00Z",
      "first_review_head_stale": true,
      "first_review_pass": false,
      "fix_rounds": 1,
      "merged_at": "2030-01-02T05:00:00Z",
      "nonstandard_verdict_lines": 0,
      "post_merge_verdicts": 0,
      "pr": "acme/widgets#21",
      "re_reviews": 1,
      "rework": false,
      "rework_source": "derived",
      "state": "merged",
      "structure_note_verdicts": 0,
      "unparsed_verdict_lines": 0,
      "verdicts": 2,
      "verdicts_source": "comments"
    }
  ],
  "schema_version": 2,
  "status": "complete",
  "ticket": "acme/widgets#11",
  "tool_version": "0.18.0",
  "usage": {
    "by_model": [
      {
        "cache_read_tokens": 90000,
        "cache_write_tokens": null,
        "cost_micro_usd": 410000,
        "input_tokens": 120000,
        "model": "model-y",
        "output_tokens": 8000,
        "provider": "vendor"
      }
    ],
    "by_role_model": [
      {
        "cache_read_tokens": 90000,
        "cache_write_tokens": null,
        "cost_micro_usd": 410000,
        "input_tokens": 120000,
        "model": "model-y",
        "output_tokens": 8000,
        "provider": "vendor",
        "role": "impl"
      }
    ],
    "totals": {
      "cache_read_tokens": 90000,
      "cache_write_tokens": null,
      "cost_micro_usd": 410000,
      "input_tokens": 120000,
      "output_tokens": 8000
    }
  },
  "warnings": []
}
```

### 每票 CI runner 成本（`ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete`）
報告的 `metrics` 多這三個鍵（舊報告沒有；這是加鍵，`schema_version` 仍為 2）。它們只描述「該票的 PR 花了多少 CI runner 時間」，**不影響 `clean`、`prs_without_ci`、`ci_first_green` 或任何既有指標**，人類可讀摘要也不加新行（要看新指標用 `--json` 或週表）。

- **範圍**：該票所有 PR（`prs[]` 的來源）中，`event == "pull_request"` 的 run，**所有 attempt**、**所有 workflow**、**所有 job**。`config` 的 `ci_workflows` 只屬於 `ci_first_green`，不是成本口徑。open／closed／merged PR 都算；只算快照內的 PR（`--search-repo` 範圍外的 PR 不在快照，不會被算到）。
- **去重身份**：`(repo.lower(), run_id, run_attempt)`。同一張票裡同一個身份只算一次，跨 PR 共用；同一 `run_id` 在不同 repo 是不同 run，各自算。副本內容（四鍵 job 清單多重集合、`status`、`event`）必須一致；任一副本缺 `jobs`、或副本之間不一致（例如 `status`／`event` 不同、一份空一份有 job）→ 無法判斷，三欄皆 `null` 並記三筆 `ci_jobs_missing`，不挑其中一筆。
- **公式**：`ci_runner_seconds` 是每個可算 job 的 `completed_at − started_at` 整數秒加總；`ci_billable_minutes` 是**每個 job 先進位到分鐘再加總**（`(秒數 + 59) // 60`，不是把總秒數進位；兩個 30 秒 job 是 2 分鐘）。小數秒先**截到整秒**（丟掉小數、不四捨五入）再比較與相減。零秒（同一秒）可算，是 0。
- **可算的 job**：`conclusion != "skipped"`、`status == "completed"`、兩個時間都不是 `null`、且截成整秒後結束不早於開始。`cancelled`／`neutral` 等只要時間完整就照算。**`skipped` 一律以 0 計**（即使 API 給了時間；這是 下游成本系統 的假設，不是 GitHub 帳單），且不算 incomplete。
- **不可算的 job**（`queued`／未完成／缺時間／時間反轉）：不進秒數與分鐘，`ci_jobs_incomplete` 各加 1；**不會讓整欄變 `null`**，可算的部分照算。這是下界加計數。
- **run 層的 1（對 下游成本系統「欄名＝job 數」的延伸）**：每個去重後的 run 再依下列規則最多貢獻一筆（取最大值，不重複相加）：
  - `event` 未知（缺、`null`、空字串或非字串）→ 整個 run 的 job 不計，`ci_jobs_incomplete` 加 1（優先於其他加計）。已知非 PR（例如 `push`）→ 整個 run 排除，不加 1。
  - `event == "pull_request"` 且 `status != "completed"` → 至少 1（API 之後可能長出新 job）。
  - `event == "pull_request"` 且有 `jobs_total_count` 且大於 `len(jobs)` → 至少 1，取 `max(1, jobs_total_count - len(jobs))`（回應自相矛盾或分頁沒收齊）。兩者同時成立取最大值，不是相加。
- **`completed` 且 `jobs: []` 的 0 是明寫的假設，不是證明**：run metadata 與 jobs 是兩個先後請求，可能因競態或 API 不一致而拿到空陣列。沒有 `total_count` 可交叉檢查時，設計選擇把空陣列當「真的沒有 job」（否則所有正常無 job 的 run 都會被誤報為未知）；若 `jobs_total_count > len(jobs)`，改用上面的差額。`total_count < len(jobs)` 不觸發加計。
- **缺值**：只有「舊快照／混合／同 run 衝突」才讓三欄 `null` 並記三筆 `metrics.ci_*` 的 `ci_jobs_missing`。完全沒有 PR run（含沒有 PR）是 `0／0／0`，不是 `null`。`ci_jobs_incomplete` 的 0 只代表這批納入的 run 都 completed、job 都算得出來，不代表工單已結束或 CI 已綠。
- **這是估計，不是 GitHub 帳單**：不乘 runner 倍率、不含 queue 時間與 storage／artifact 費用。
- **與 `ci_first_green` 的差別**：`ci_first_green` 仍只看 `run_attempt == 1`、套 `ci_workflows`、只比第一個 head 上的 run；新指標是該票所有 PR run 的成本，兩者可以同時存在（attempt 2 的 workflow 會增加成本，但不改變 `ci_first_green`）。`ci_runs` 的 PR 層計數也不變。

### 提示（`warnings`）
`warnings` 是只加不改的提示：不影響任何指標、`clean`、`missing` 或 `config_digest`，人看的摘要（不帶 `--json`）會以 `warning: <代碼>` 一行一個印出。字串依字典序排序、去重；沒有觸發時是 `[]`。目前有三種：

- `unparsed_verdict_lines: N verdict-like line(s) did not produce a usable verdict (pattern mismatch or conclusion not in pass_verdicts/fail_verdicts)`：工單已合併 PR（merged PR）留言中，有 N 筆第一行符合 `^\S*審查：` 但沒有可用結論：整行不符合 `verdict_pattern`，或結論字不在 `pass_verdicts`／`fail_verdicts`（與 metrics 的加總範圍一致，只看 comments 來源）。留言的實際文字不會出現在提示裡。
- `unrecognized_verdict: N verdict line(s) …`：審查行中有 N 筆的結論字是 `other` 而且進入了審查序列。內建文法下，留言的結論字不在清單裡會變成 `unparsed`（見上一行），所以這個提示只會在 `--input` 覆寫 `verdict: "other"`、或自訂 `verdict_pattern` 時出現。**結論字的實際文字不會出現在提示裡**。處理：若那是團隊慣用的通過字（例如只寫「可以」），在自己的 config 的 `pass_verdicts` 加上它；若是要修的字，加進 `fail_verdicts`。不要靠改內建預設。
- `ci_workflows_unmatched: <名稱>`：config 的 `ci_workflows` 有一項，與快照中任何 CI run 的 workflow 名稱都不相等（通常是改名，或寫錯）。這一項因此對不上任何 run，PR 會靜靜地變成 `no_ci_runs`。快照裡一筆 CI run 都沒有時不提示（那是 `no_ci_runs` 本來的訊息）；`ci_workflows` 是 `null` 時也不提示。若只差大小寫，訊息改為 `ci_workflows_unmatched: <名稱> (case differs from an existing workflow name)`，並不列出實際名稱。比對範圍是整個快照的 CI run（包括被排除的 PR 與 `run_attempt` 不是 1 的 run）：警告只抓「名稱在整個快照裡都對不到」；工單本身沒有符合的 run 時，仍由 `missing` 的 `no_ci_runs` 反映。處理：把 config 的名字改成 GitHub Actions 顯示的 workflow `name:` 一字不差的寫法。

### 審查行解析與新欄位（N37）
- **合併前結論序列過濾**：對已合併（`merged`）的 PR，結論序列 V 只採計 `at ≤ merged_at`（同一秒算在內）；`at > merged_at` 的審查行另外計入 PR 層的 `post_merge_verdicts`，不進入一次通過、修訂輪數、重審、approved_head_stale 或未審先合的判斷。`open` 與 `closed_unmerged` PR 不進行時間過濾。`--input` 覆寫的 `verdicts` 亦同樣適用此過濾規則。
- **結構審查註記排除**：若 config 的 `verdict_pattern` 定義了名為 `note` 的擷取群組，且 `role` 屬於 `review_roles`，當 `note` 內容含有「架構」或「結構」字樣時，該審查行不進入 V，改計入 `structure_note_verdicts`。若 pattern 未包含 `note` 群組，此規則不作用。「架構」「結構」是預設值，可由 config v3 的 `structure_note_markers` 覆寫（`[]` 關閉），見 config v3 小節。
- **結論白名單與守衛（1a）**：內建文法下，可計入角色（`review_roles`，預設 `審查`）的留言結論字必須在 `pass_verdicts`／`fail_verdicts` 內；不在清單裡的行不進 V、計入 `unparsed_verdict_lines`，並讓合併前有這種行的 PR 的審查各項與 `clean` 變成 `null`（`unrecognized_verdict`）。合併後才貼的這類行不觸發守衛。pattern 形狀失敗（例如 `要修（head abc1234說明）`）維持舊行為，不觸發守衛。自訂 `verdict_pattern`（與內建字串不相等）不套用白名單與守衛，維持 v0.7.1 行為。`unrecognized_verdict_lines` 是內部計數，不出現在報告頂層、`metrics` 或 `prs`，也不發 warning。
- **架構／結構角色行（93 commit 2）**：角色以「架構」「結構」「架構師」開頭且以「審查」結尾（例如 `架構審查：…`）的行，用架構 pattern，模型欄可省略（`model=""`）；這類行不計入一般審查指標（`counts_as_review=false`），也不觸發守衛。`資料結構審查` 這類只是含字樣的角色仍走一般 pattern。沒有新的指標鍵。以上是內建文法的預設值；config v3 的 `arch_role_prefixes`／`arch_role_suffix`／`arch_verdict_pattern` 存在時依鍵（見 config v3 小節）。
- **head 括號內補充說明容忍**：pattern 的 head 段支援 `（head (?P<head>[0-9a-f]{7,40})(?:[；;][^）]*)?）`，當 head 後接全形或半形分號時，容忍括號內之補充說明，補充說明不進任何指標。此類解析成功但屬非標準寫法之審查行，計入 PR 層的 `nonstandard_verdict_lines`。
- **指標加總與新欄位**：
  - PR 層：`nonstandard_verdict_lines`、`post_merge_verdicts`、`structure_note_verdicts`、`unparsed_verdict_lines`。
  - metrics 層：上述四者在 `merged` PR 的加總值。
  - 無上述情形時，新欄位數值皆為 0。

### 首審過期與 CI run 數（N10b）
- **`first_review_head_stale`**（PR 層）：已合併、有審查結論（V 非空）、快照有 `head_sha` 時，合併前第一筆結論（`V[0]`）的 head 不是 PR `head_sha` 的前綴 → `true`，是 → `false`；其餘（未合併、V 為空或 `null`、快照無 `head_sha`）→ `null`。只看 head，不看結論是通過或要修。
- **`first_review_head_stale_prs`**（metrics）：已合併 PR 中 `first_review_head_stale` 為 `true` 的數目。
- **`ci_runs`**（PR 層）：該 PR 計入的 CI run 數，與 `prs_without_ci` 同一套篩選（`run_attempt == 1`，並符合 config 的 `ci_workflows`）。已合併且 `ci_runs == 0` 即計入 `prs_without_ci`。

### 工單狀態（`status`）
- `no_prs`: 快照中無屬於本工單的 PR。
- `in_progress`: 仍有 `state == "open"` 的 PR。
- `no_merged_pr`: 無 open PR，且亦無已合併的 PR（全部為 `closed_unmerged`）。
- `complete`: 無 open PR，且至少有一個 PR 已合併。

### 判定旗標（`clean`）
當且僅當 `status == "complete"` 時進行是非判定。必須滿足以下七項條件：
1. `unreviewed_merged_prs == 0`
2. `prs_without_ci == 0`
3. `review_first_pass.num == review_first_pass.den`
4. `fix_rounds == 0`
5. `approved_head_stale == 0`
6. `ci_first_green.num == ci_first_green.den`
7. `rework_prs == 0`

- **短路判定**：若任一條件確定不成立，`clean` 立即判定為 `false`（不論其他項是否為 `null`）。
- **全部成立**：若全數成立，`clean` 為 `true`。
- **未定**：若無不成立條件，但有條件因依賴項為 `null` 而無法判斷，則 `clean` 為 `null`，並在 `missing` 記錄每個判不出的原因。

---

## 5. 缺值行為（Missing Values）

工具不補 0、不自動猜測數值。當鍵不存在或值為 `null` 時，報告一律輸出 `null`，並於 `missing` 陣列登錄原因。

### 缺值原因代碼（`reason`）
- `input_missing`: 外部輸入檔案未提供（或整個鍵未給定）。
- `input_null`: 外部輸入檔案顯式給予 `null`。
- `no_verdict`: PR 無任何合格的審查結論。
- `unrecognized_verdict`: 審查結論字不可用：留言的結論字不在 `pass_verdicts`／`fail_verdicts`（白名單失敗，內建文法）。合併前有這種行的 PR，其審查各項（`review_first_pass`、`fix_rounds`、`approved_head_stale`、`first_review_head_stale`）與 ticket 的 `review_first_pass`、`fix_rounds`、`approved_head_stale`、`first_review_head_stale_prs`、`clean` 為 `null`，理由都是這個代碼。`--input` 覆寫的 `other` 不走守衛：只讓 `first_review_pass`、`fix_rounds`、`approved_head_stale`、`clean` 為 `null`（同樣理由），`first_review_head_stale` 與 `first_review_head_stale_prs` 照舊計算。
- `no_ci_runs`: PR 無符合條件的 attempt 1 CI 記錄。
- `ci_incomplete`: 首個 head 上的 CI 尚未全部完成。
- `ci_jobs_missing`: 沒有可信的 job 時間資料（舊快照、有 run 缺 `jobs` 的混合快照、或同一 `(repo, run_id, run_attempt)` 的副本互相衝突），因此 `ci_runner_seconds`、`ci_billable_minutes`、`ci_jobs_incomplete` 三欄皆為 `null`。有數字的下界（未完成 job／run）不是缺值，不會記這個代碼。
- `pr_open`: 仍有 PR 處於開啟狀態，工單尚未結束。
- `no_merged_pr`: 工單無已合併之 PR。
- `bad_interval`: 結束時刻早於起始時刻。

### 欄位路徑（`field`）表示法
- PR 層級：`prs[owner/repo#number].欄位`（例如 `prs[acme/widgets#21].fix_rounds`）。
- 工單指標層級：`metrics.欄位`（例如 `metrics.review_first_pass`）。
- 用量層級：`usage.by_model[provider,model].欄位` 或 `usage.totals.欄位`。

### 用量分項（`usage`）
- `usage.by_model`：依 `(provider, model)` 分組，按此排序。
- `usage.by_role_model`：依 `(role, provider, model)` 分組，按此排序；每列鍵為 `role`、`provider`、`model` 加各 token 鍵。null 的傳遞規則與 `by_model` 相同，但 `by_role_model` 不新增 `missing` 項目（`by_model` 與 `totals` 已經報了）。
- 加權兩鍵（只在輸入有任何項目帶 `weighted_micro_units` 時出現）：
  - `weighted_micro_units`: 該組中非 `null` 值之和；組內全部為 `null`（或該組沒有任何項目帶此鍵）時為 `null`。`null` 表示未計價，不是 0。
  - `weighted_null_rows`: 該組中值為 `null` 或沒帶此鍵的項目數（整數）。
  - 加權不進 `missing`，也不影響 `clean`。
- 沒有任何項目帶 `weighted_micro_units` 時，這兩鍵不出現，輸出與加入此功能前相同（除了多出的 `by_role_model`）。
- 整體缺值：若整個區塊未提供，標示至該層級（如 `usage`, `counters`, `clean`）。
- 說明性欄位（`merged_at`, `ci_first_head`, `cycle_basis`）為 `null` 時不在 `missing` 中列出。

---

## 6. 工具錯誤與 Exit Code

- 正常結束回傳碼為 `0`。
- 發生工具錯誤時回傳碼為 `2`，標準錯誤（stderr）輸出單行錯誤訊息：
  ```
  taskquality: error <code>: <message>
  ```
  標準輸出（stdout）為空。

### 錯誤代碼一覽
- `bad_arguments`: 指令列引數解析錯誤或缺少必要選項。
- `file_unreadable`: 檔案無法讀取（不存在或無權限）。
- `file_not_json`: 檔案非合法的 JSON 格式。
- `snapshot_bad_shape`: 快照結構錯誤、缺少必要欄位、或 kind/schema 不符。
- `input_bad_shape`: 外部輸入結構錯誤或 kind/schema 不符。
- `config_bad_shape`: 設定結構錯誤、缺少必要欄位、或來源定義不合法。
- `ticket_mismatch`: 快照之工單號與外部輸入之工單號不相符。
- `bad_time`: 時間字串不符合 UTC ISO 8601（`YYYY-MM-DDTHH:MM:SSZ`）格式。
- `bad_pattern`: 設定檔中之正規表示式編譯失敗。
- `gh_unavailable`: 系統中找不到 `gh` 執行檔。
- `gh_failed`: `gh` API 或子程序呼叫失敗。
- `not_found`: 工單（issue）或指定之 PR 不存在。
- `rate_limited`: 限流重試 3 次後仍被拒絕。
- `incomplete_pagination`: 分頁資料未完整讀取即中斷。
- `out_unwritable`: `--out` 輸出檔案路徑無法寫入。

---

## 7. 工單快照抓取（`taskquality fetch`）

`taskquality fetch` 為 `taskquality` 工具中唯一連網的子命令。它經由 `gh api` 呼叫 GitHub API，抓取指定 ticket 的候選 PR，並將各 PR 的詳細資訊、留言、正式 Review 及 GitHub Actions 執行記錄完整收錄至快照 JSON。

### 命令列參數
- `--ticket OWNER/REPO#N`（必填）：目標工單識別碼，例如 `acme/widgets#11`。
- `--search-repo OWNER/REPO`（選填，可重複指定）：篩選候選 PR 之儲存庫。若提供，則僅保留來自這些 repo 的候選 PR；未提供則不限制。
- `--pr OWNER/REPO#N`（選填，可重複指定）：顯式指定要抓取的 PR。以此選項指定的 PR 一定會納入快照，不受 `--search-repo` 之過濾影響。
- `--out SNAPSHOT.json`（必填）：快照輸出檔案路徑。上層目錄必須已存在（若不存在回報 `out_unwritable`，不自動建立目錄）。寫入時採同目錄暫存檔搭配原子 rename；若中途有任何錯誤或抓取失敗，先關閉暫存檔再 unlink 刪除，絕不留下殘缺檔案或覆寫現存檔案。

### 存取的 GitHub API
1. **候選 PR 清單**：
   - GraphQL API：查詢 `repository(owner, name).issue(number).timelineItems(itemTypes: [CONNECTED_EVENT, CROSS_REFERENCED_EVENT])`，取來源為 PullRequest 的項目（`__typename == "PullRequest"`）。以 `pageInfo.endCursor` 分頁抓取全頁。
2. **PR 基本資訊**：
   - REST API：`GET /repos/{owner}/{repo}/pulls/{number}`，取得標題、本文、狀態、草稿狀態、建立／合併／關閉時刻、head SHA 與 merge commit SHA。快照輸出之 PR 識別碼依 API 回傳的規範 repo 寫法（`base.repo.full_name`）結合 PR 號碼，並依 (owner/repo 小寫, number) 去重。
3. **PR 留言**：
   - REST API：`GET /repos/{owner}/{repo}/issues/{number}/comments`（以 `--paginate` 分頁）。留言僅保留第一行（`first_line`），不存作者或帳號資訊。
4. **GitHub 正式 Review**：
   - REST API：`GET /repos/{owner}/{repo}/pulls/{number}/reviews`（以 `--paginate` 分頁）。僅存已提交之審查狀態（`APPROVED` 等）與提交時刻，不存 Review 內文與作者。
5. **PR Commits**：
   - REST API：`GET /repos/{owner}/{repo}/pulls/{number}/commits`（以 `--paginate` 分頁），記錄該 PR 所屬的所有 commit SHA。
6. **Actions 執行記錄（Workflow Runs）**：
   - REST API：`GET /repos/{owner}/{repo}/actions/runs?event=pull_request&branch={head_ref}`（以 `--paginate` 分頁）。過濾條件為：`pull_requests[].number == number` 或 run 的 `head_sha` 屬於 PR 的 commit SHA（此機制使 fork PR 亦能正確對應 CI run）。
   - **補漏規則（rebase 後的空關聯 run，#247）**：上述兩條皆未命中且 PR `head.ref` 非空時，若 run 的 `pull_requests` 明確為空陣列 `[]`、`event == "pull_request"`、`head_branch` 與 PR `head.ref` 逐字相同（區分大小寫）、`head_repository.id` 與 PR `head.repo.id` 為相同正整數（不含布林），且 `created_at` 落在目標 PR 的含端點區間 `[created_at, merged_at 或 closed_at]`（open PR 無結束時間視為 `[created_at, +∞)`；`merged_at` 非空但無效時不 fallback 到 `closed_at`），則延遲查詢同一 base repo 的競爭 PR（`GET /repos/{owner}/{repo}/pulls?head=<owner>:<ref>&state=all&per_page=100`，`--paginate`，單次 fetch 內依 `(base_repo, head_owner, head_ref)` 快取）。若該 run 時間同時落在任何同來源、同分支之其他 PR 的含端點區間，視為歧義不補入。
   - **診斷與限制**：無法判定歸屬的可能候選（`missing_data` 或 `ambiguous_pr`）會於 stderr 輸出一行 `ci_match_skipped: <PR id> run <run id>: <reason>`（依 `(PR id, run id 排序鍵, reason)` 排序去重，`unknown` 排最後），不寫入快照也不改 exit code。一般 PR 無補漏候選時不會發出競爭 PR 查詢。已知限制：重開 PR 僅取最初建立至最終合併／關閉之整段區間、同秒邊界重疊不猜、不處理分支改名、不跨 base repo 查競爭 PR，且受 GitHub workflow runs 篩選查詢 1,000 筆上限限制。
   - **清單完整性檢查與第二來源補抓（#248）**：
     - 抓取 `/repos/{owner}/{repo}/actions/runs?event=pull_request&branch={head_ref}`（`--paginate`）時改以每頁核對 `workflow_runs` 與 `total_count`（若存在須為非負整數，排除布林），並依整數 `id` 去重。形狀錯誤、壞 JSON、空回應或 `gh` 非 0 → `incomplete_pagination`。
     - `max_total > 1000` 且 `unique >= 1000` 時不重試不失敗，於 stderr 印出 `ci_runs_capped: <output_pr_id> total_count=<max_total> fetched=<unique> (cap=1000)` 並略過第二來源補抓。
     - `max_total <= 1000` 且 `unique != max_total`，或 `max_total > 1000` 且 `unique < 1000` 時，最多重試 **2 次**（共 3 次，退避 `[2, 5]` 秒），用盡仍不符則拋 `incomplete_pagination` 且不寫／不覆寫快照。
     - 當 `max_total <= 1000` 或 `None` 且 `head_ref` 非空、`head.repo.id` 為正整數時，會額外以 GraphQL 查詢 `pullRequest.commits → checkSuites(first: 50)` 取得 `event == "pull_request"` 之 run ID 集合；若與主清單有差集，逐筆呼叫 `GET /repos/{pr_repo}/actions/runs/{id}` 補抓。
     - 補抓時僅當 `event == "pull_request"`、`head_branch == head_ref`（區分大小寫）且 `head_repository.id == pr_head_repo_id` 時加入主清單並於 stderr 印出 `ci_runs_backfilled: <output_pr_id> run <id>`。分支／repo 不同或 404 靜默忽略；其他非 0 或壞 JSON 拋 `gh_failed`。
     - GraphQL 限流照既有 `rate_limited` 路徑；其他非限流失敗（非 0、`errors`、缺 `pullRequest`、`bad_shape`、`suites_overflow`）不阻擋流程，於 stderr 印出 `ci_runs_unverified: <output_pr_id>: <reason>` 後照主清單繼續。完整且無補抓／降級時輸出位元組與 stderr 不變、schema 不升版。
7. **重跑 Attempt 補齊**：
   - REST API：若 workflow run 之 `run_attempt > 1`，呼叫 `GET /repos/{owner}/{repo}/actions/runs/{id}/attempts/{k}`（$k = 1 \dots \text{run\_attempt}-1$）補齊先前的 attempt 記錄。
8. **Job 時間（Jobs）**：
   - REST API：`GET /repos/{owner}/{repo}/actions/runs/{id}/attempts/{k}/jobs?per_page=100`（以 `gh api --paginate` 分頁）。對該 PR 已展開的每一筆 `ci_run`（含以 attempt metadata 補齊的 attempt 1..n）各抓一次；每筆以自己的 `(repo.lower(), run_id, run_attempt)` 查 fetch 層的共用表，**單次 fetch 內同一個 attempt 只做一次邏輯呼叫**（跨 PR 共用；分頁與重試另計，不重複計次）。快照只留 `status`、`conclusion`、`started_at`、`completed_at` 四欄。
   - 每頁必須是物件且 `jobs` 是陣列；`total_count` 若存在必須是非負整數。各頁 `total_count` 取最大值寫入 `jobs_total_count`；所有頁都沒有可用值時不寫。同一個 job `id` 出現兩次、頁形狀不對、`gh` 非 0 或 JSON 壞 → `incomplete_pagination`（訊息含 `run_id`、`attempt`；`gh api --paginate` 對整次巡覽只有單一結束狀態，不承諾頁碼）。單一 job 缺 `id`、`status` 或型別錯 → `gh_failed`。
   - 任何 jobs 失敗都**整張快照不寫**（原子寫入），不跳過壞的 job 存部分資料；成本是加總，寧可下次重抓，也不要產出低估的成本。
   - fetch 成功結束時在 stderr 印一行固定前綴的 `jobs calls: N`（N＝本次 fetch 的 jobs 邏輯呼叫數，cache miss 才算；分頁與重試不重複計）。這一行不寫入快照、不改 stdout。

### 分頁與限流處理
- **分頁**：REST 請求使用 `gh api --paginate`，GraphQL 迴圈檢查 `pageInfo.hasNextPage` 與 `endCursor`。任何 REST 分頁呼叫或 GraphQL 分頁中途回傳非 0 狀態碼，一律視為工具錯誤（`incomplete_pagination`），不寫出快照（僅單頁端點失敗使用 `gh_failed`）。
- **限流偵測與重試**：當指令執行回傳非 0 且（stderr 包含 `(HTTP 429)`、或 exit code 為 429、或 stderr 包含 `(HTTP 403)` / exit code 為 403 且訊息包含 `rate limit`（不分大小寫）），或 GraphQL 回應中包含 `errors[].type == "RATE_LIMITED"`，均視為觸發限流。若回應帶有 `Retry-After` 或 `x-ratelimit-reset` 標頭文字則依其等待，若無標頭則固定等待 60 秒（單次睡眠上限 60 秒）。最多自動重試 3 次（共 4 次請求）；若重試用盡仍被限流，則拋出 `rate_limited` 工具錯誤。
