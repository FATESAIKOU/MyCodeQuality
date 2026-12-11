# #139 caller 漂移偵測：`mcq-report drift` 與 `mcq-weekly collect-callers` 設計

- **狀態**：設計草案（對應 `origin/main` `c804e7f`）
- **相關文件**：
  - [docs/periodic.md](../periodic.md) §6（呼叫端範例、作者閘門與私有 repo）、§8（pin 完整 SHA 的升版流程）
  - [docs/design-notes/109-architecture-score.md](109-architecture-score.md) §10（`arch-weekly`：離線輸入與輸出風格）
  - [docs/design-notes/120-collect-code.md](120-collect-code.md)（`collect-code`：gh 讀取、節流、私有 `--work`、exit code）
  - `.github/workflows/quality-report.yml`（MCQ 自己的呼叫端範本）、`tests/test_workflows.py`（範本一致性測試）

本設計**不修改**任何既有設計文件；實作 PR 才改 `docs/weekly-driver.md`、`docs/periodic.md`（見 §9）。

---

## 0. 目標、非目標與決策摘要

**問題**：各專案 repo 的呼叫端 `.github/workflows/quality-report.yml` 靠人工複製與 pin。調查已看到：pin 有多種版本（code job 與 task job 不同、仍有舊入口 workflow、其他固定版本）、部分 task job 缺作者閘門或角色清單不同；沒有任何自動偵測。

**目標**：MCQ 內提供**唯讀、零寫入**的工具（可掛週排程）：讀各 repo 的 workflow 檔，與範本、最新 tag 及一份「政策」比對，輸出決定性的漂移報告。**不開 issue、不改任何 repo、不替專案端執行任何邏輯。**

**非目標**：不修正 caller（各 repo 修正由營運面另派）；不放寬私有 repo 的 task 作者閘門（接受每日 schedule 補收，沿用 periodic.md「作者閘門與私有 repo」的現狀）；不實作排程 workflow（§8 只寫接口）；不評估 workflow 運算式的語意（只做 §2.4 的閘門辨識）。

| # | 決定 | 一句理由 |
|---|---|---|
| D1 | 離線比對放 `mcqreport.drift`（純函式，`mcq-report drift`）；讀取層放 `mcqweekly.collect_callers`（`mcq-weekly collect-callers`，一站式，`--collect-only` 只收不比）；`mcqweekly` import `mcqreport`，反向不成立 | 與 `arch-weekly`／`collect-code` 完全同型，邊界已被測試守住 |
| D2 | 自寫最小 YAML 子集解析器 `mcqreport.wfparse`（行式、縮排感知）；超出子集一律 `unparseable`，不猜 | stdlib 無 YAML；只需讀少數欄位；「失敗要明說」比「容忍所有 YAML」重要 |
| D3 | 解析範圍限定在「檔案文字含 MCQ repo 名」的 workflow；只解讀 `uses:` 指向 MCQ 的 job | 不碰與 MCQ 無關的檔案內容，隱私與誤報都最小 |
| D4 | 「允許的 pin 政策」用 `pin_groups`（哪些 job 種類必須同 pin）＋`allowed_pins`＋`max_behind` 表達；預設群組 `[["code","task"]]`，營運面政策可設成 `[]` 以接受 code／task 不同 pin | 不把「不同」直接當錯，又保留預設嚴格 |
| D5 | 落後 commit 數由**讀取層**用 `gh api compare` 取得（每個**不同的** pin 一次），寫進快照；離線引擎只讀快照 | 引擎不連網；額度與 pin 種類成正比，不與 repo 數成正比 |
| D6 | 政策檔 `mcq-caller-policy` v1（JSON）；覆寫與白名單（waiver）必須附理由；被豁免的發現仍列在報告、不計入 exit code | 「合理客製」可見、可稽核 |
| D7 | 報告與快照只落地於 git 樹外的 `--work`（一站式強制 `private_location`）；報告只含 repo 名、檔名、job id、SHA、角色、cron、runs-on、數字與代碼，**不含 workflow 原文**；不另做匿名化版本 | 公開文件與公開 fixture 只用合成資料；私有內容不外流的最小面積 |
| D8 | exit code：0 無漂移且全部讀取成功；3 有漂移或有 repo 讀取失敗（報告已產出）；2 用法／輸入錯誤 | 沿用 `collect-code` |

---

## 1. 架構切分與相依方向

```text
 gh（contents: read）                              政策檔／範本
      │                                                  │
      ▼                                                  ▼
 mcqweekly.collect_callers  ── 寫快照目錄 ──▶  mcqreport.drift  ──▶  mcq-caller-drift JSON ＋ Markdown
 （讀取層；節流、快取、私有 work）   <snap>/        （純函式；stdlib only）
      │                                                  │
      └──────────────── 都用 ───────────────▶  mcqreport.wfparse（行式解析）
```

### 1.1 模組

| 模組 | 職責 | 不做什麼 |
|---|---|---|
| `src/mcqreport/wfparse.py`（新） | `parse_workflow(text) -> Doc`：最小 YAML 子集 → 巢狀 `dict`／`list`／`str`／`None`；`ParseError(code, line)` | 不連網、不讀檔、不認識 MCQ |
| `src/mcqreport/drift_policy.py`（新） | `load_policy(path)`、`resolve(policy, repo)`（defaults＋覆寫）；schema 驗證 | 不比對 |
| `src/mcqreport/drift.py`（新） | `extract_jobs(doc, mcq_repo)`、`analyze_gate(if_text)`、`check_repo(...)`、`build_drift(snapshot, policy, template)`、`render_md(report)` | 不連網、不讀時鐘、不 import `mcqweekly`／`qmetrics`／`taskquality` |
| `src/mcqreport/cli.py`（改） | 新增 `drift` 子指令 | — |
| `src/mcqweekly/collect_callers.py`（新） | 列目錄、取檔、取最新 ref、取 compare、寫快照、發佈 `runs/<NNN>/`，一站式串 `mcqreport.drift` | 不解讀漂移（只用 `wfparse` 取出 pin 以決定要 compare 哪些 SHA） |
| `src/mcqweekly/cli.py`（改） | 新增 `collect-callers` 子指令 | — |

### 1.2 相依方向（無環）

`mcqreport.cli → drift → {wfparse, drift_policy, common, names}`；`mcqweekly.collect_callers → {mcqreport.drift, mcqreport.wfparse, mcqreport.common, mcqreport.names, mcqweekly.pacing, safety, fsio, repos, shared, _artifacts（僅 `_install_manifest`、`_tighten`）}`。`mcqreport` 不 import `mcqweekly`、`qmetrics`、`taskquality`。`mcqreport.drift` 內自行驗證 `--repos`（沿用 109 §10.5.1 已接受的小重複，並以測試對齊 `mcqweekly.repos.load_repos` 的規則）。

### 1.3 被捨棄的方案

- **方案 B：caller 內加 check job**（每個 repo 自驗）。捨棄：要改每個 repo 的 caller（本單的問題本身就是 caller 靠人工複製）、每個 repo 自己有 workflow 權限的風險面、無法跨 repo 比較版本分布。
- **整合進 `mcq-report` 且自己呼叫 gh**。捨棄：違反 `mcqreport` 不連網的邊界。
- **讀取層直接帶比對邏輯**。捨棄：離線重算（換政策重跑）與 fixture 測試需要純函式；`mcqweekly` 已依賴 `taskquality`，把比對放進去會讓它難以單獨測。
- **引入 PyYAML**。捨棄：執行期相依；且 PyYAML 對 `on:` 解成布林 `True`、對 `>-` 等行為不是這個工具要的語意。PyYAML 只留在**測試**當對照組（§10，`pyproject.toml` 已有 dev 相依）。

---

## 2. 解析方式

### 2.1 範圍：只讀 MCQ caller

1. 取檔後先做**文字預掃**：檔案原文（小寫比對）不含 `policy.mcq_repo`（小寫）者，標 `ignored`（`role: "ignored"`）：不解析、不讀其內容、不報任何 finding。
2. 含 MCQ repo 名者才 `parse_workflow`。解析失敗 → `role: "unparseable"` ＋ finding `unparseable`（error）。
3. 解析成功後，只看 `jobs.<id>` 中 `uses` 值符合 `^<mcq_repo>/\.github/workflows/(code-quality-report|task-quality-report|quality)\.ya?ml@(.+)$`（repo 名大小寫無關）的 job；其他 job 一概不看。`kind`：`code-quality-report` → `code`；`task-quality-report` → `task`；`quality` → `legacy`（舊入口）。指向 MCQ 的 `uses:` 但檔名不在清單 → finding `unknown_entry`（warn）。
4. 另取頂層 `on`（鍵 `on` 或 `"on"`）的觸發事件名集合與 `schedule[].cron`、頂層 `permissions`；這些不屬於 MCQ job，但屬於 caller 檔的結構，供 §3 使用。

### 2.2 支援的 YAML 子集（`wfparse`）

行式、縮排感知；所有純量一律是 `str`（不做型別推斷；`true`、`1` 都是字串），空值與 `~`／`null` 是 `None`。

| 支援 | 說明 |
|---|---|
| 區塊映射 | `key: value`、`key:` 後接縮排子節點；鍵可用單／雙引號 |
| 區塊序列 | `- item`、`- key: v`（其後同縮排的鍵屬於同一個映射） |
| 純量 | 純文字、單引號（`''` 跳脫）、雙引號（`\"`、`\\`、`\n`、`\t`、`\uXXXX`） |
| 區塊純量 | `\|`、`>`，含 chomping（`-`、`+`）與縮排指示；`>` 折行為單一空格、`\|` 保留換行。內容行**不再解析**（`#`、`:`、`{{ }}` 皆原樣） |
| 單行流式集合 | `[a, "b"]`、`{}`、`{a: b}`；一層，元素為純量 |
| 註解 | 行尾 ` #...` 與整行 `#`；引號內、區塊純量內的 `#` 不是註解；`${{ ... }}` 內的 `#` 視為純量內容 |
| 文件標記 | 開頭一個 `---`、BOM、CRLF |

**不支援即拒絕**（`ParseError`，永不猜）：

| `code` | 情況 |
|---|---|
| `empty_file` | 空檔或只有註解／空白 |
| `too_large` | 超過 256 KiB（`MAX_BYTES`）；讀取層在列目錄的 `size` 就先判，不取檔 |
| `too_many_lines` | 超過 5000 行 |
| `bad_utf8` | 無法以 UTF-8 解碼 |
| `tab_indent` | 縮排含 Tab |
| `bad_indent` | 縮排不一致、子節點縮排不深於父節點、序列項與映射混用 |
| `duplicate_key` | 同一映射內鍵重複（含重複的 job id） |
| `unsupported_syntax` | 錨點 `&`、別名 `*`、標籤 `!`、合併鍵 `<<`、複雜鍵 `?`、巢狀序列 `- - x`、第二個文件 `---`／`...`、多行流式集合 |
| `bad_scalar` | 引號未閉合、跳脫無效 |
| `too_deep` | 巢狀深度超過 20 |
| `not_a_mapping` | 根節點不是映射 |

**容忍的格式變化**（全部有 fixture，§10）：`>-`／`|` 多行 `if:`；單／雙引號與無引號混用；行尾與行間註解；2／4 空格縮排；序列項縮排與鍵同層（`key:` 下 `- a` 不縮排）或再縮一層；`on` 以 `"on"` 引號寫；CRLF。

### 2.3 欄位擷取（`drift.extract_jobs`）

每個 caller job 擷取 `ref`（`uses` 的 `@` 後；整段到行尾、去引號）、`with.qmetrics-ref`、`with.runs-on`、`if`（折行後以單一空格正規化）、`permissions`（`dict`；`{}` 或缺）、`with` 的鍵集合。每個欄位缺或型別不符（例如 `permissions` 不是映射）→ 該欄位為 `None`，並產生 `field_malformed`（warn）；缺必要欄位不當作通過。

### 2.4 閘門辨識（`drift.analyze_gate`）

這不是運算式求值，是對範本那種寫法的**保守辨識**：

1. 把正規化後的 `if` 切成頂層 `||` 子句（括號深度、`'...'` 字串感知；`''` 為跳脫）。
2. 含 `github.event_name == 'issues'` 的子句稱「issues 子句」。每個 issues 子句必須同時含 `contains(fromJSON('[...]'), github.event.issue.author_association)`，其中 `[...]` 是 JSON 字串陣列，取出的角色集合記為 `roles`。
3. 結果 `state`：
   - `ok`：所有 issues 子句都有閘門；`roles` 為各子句角色集合的交集。
   - `missing`：caller 有 `on.issues` 觸發，而 `if` 缺、或某個 issues 子句不含 `author_association`。
   - `unrecognized`：`if` 提到 `author_association` 但寫法不符第 2 點（例如逐一 `==` 比較）；**不通過**，產生 warn；可由政策以 `if_digests` 白名單（§4.2）明確接受。
   - `not_applicable`：caller 沒有 `on.issues`，或 `if` 完全沒有 issues 子句（此 job 不會被 issue 事件觸發）。
4. 與範本比：範本的 `roles` 同樣以此函式取得（取不到 `ok` → exit 2 `bad_template`）。`roles` 與範本（或政策覆寫）集合不同 → `gate_roles_differ`。

---

## 3. 漂移類別與嚴重度

嚴重度：`error`（要修）、`warn`（要看）、`info`（事實揭露，不計入漂移）。每個 finding 結構：`{code, severity, file, job, detail, waived, waiver_reason}`；`file`／`job` 不適用時為 `null`；`detail` 只含 §0 D7 允許的短值。

| 代碼 | 嚴重度 | 判定 |
|---|---|---|
| `read_failed` | error | repo 層級：列目錄或取檔失敗（`detail.reason` 見 §5.5）；該 repo 其餘檢查略過 |
| `no_caller` | error | 無任何檔含 MCQ 引用，而 `expected_jobs` 非空 |
| `unparseable` | error | 含 MCQ 引用的檔超出子集或壞檔（`detail.parse_code`、`detail.line`）；含空檔、超大、重複 job id、`caller_file` 政策指名的空檔 |
| `unknown_entry` | warn | `uses:` 指向 MCQ 但不是已知入口檔名 |
| `legacy_entry` | error | 有 `kind == legacy` 的 job（舊入口 `quality.yml`）；若政策 `legacy: "allow"` 降為 info |
| `job_missing` | error | `expected_jobs` 中的 kind 沒有任何 job |
| `job_unexpected` | warn | 有政策沒預期的 kind（例如只收 task 的 repo 出現 code job；legacy 不算，由 `legacy_entry` 管） |
| `pin_not_full_sha` | error | `uses` 的 ref 不是 40 碼小寫 hex（浮動 ref、tag、短 SHA、空） |
| `qmetrics_ref_not_sha` | warn | `with.qmetrics-ref` 不是 40 碼小寫 hex（docs 允許 tag，故 warn） |
| `input_missing` | error | task／code job 缺 `with.qmetrics-ref`（reusable workflow 必填、無預設） |
| `ref_mismatch` | error | 同一 job 的 `uses` ref 與 `qmetrics-ref` 皆為 40 碼 SHA 而不相等（periodic §8：兩者要同版）；一邊不是 SHA 時不比，由上兩條負責 |
| `pin_split` | warn | 同 repo 內，`pin_groups` 的同一組 kind 的 `uses` ref 不相同；`detail` 列各 job 的 ref |
| `pin_not_allowed` | error | 政策 `allowed_pins` 非空，且某 job 的 ref 不在其中 |
| `pin_behind` | warn | 該 job 的 ref 落後最新 ref 超過 `max_behind`（見 §3.1） |
| `pin_not_ancestor` | error | compare 顯示 ref 不在最新 ref 的祖先鏈（`diverged`／`behind`）或 compare 404（未知 commit） |
| `behind_unknown` | info | 沒有該 ref 的 compare 資料（離線快照缺、讀取層該次 compare 失敗） |
| `gate_missing` | error | task job 閘門狀態 `missing`（§2.4）；政策 `gate.mode == "not_required"` 時降為 info |
| `gate_roles_differ` | error | 閘門 `ok` 但 `roles` 與期望不同；`detail` 列 `missing`、`extra` 角色。缺 `OWNER`／`MEMBER`／`COLLABORATOR` 任一為 error；只多或少 `CONTRIBUTOR`／其他為 warn |
| `gate_unrecognized` | warn | 閘門狀態 `unrecognized` 且 `if` 的摘要不在 `if_digests` |
| `if_differs` | info | `if` 與範本同 kind 的 `if` 正規化後不同（事實揭露；已由上面更具體的代碼處理者不重複） |
| `cron_differs` | warn | `on.schedule` 的 cron 集合與範本不同，且不在政策 `cron_allow`（每個 cron 字串逐一判） |
| `cron_if_mismatch` | error | job `if` 內 `github.event.schedule == '<X>'` 的 `<X>` 不在 `on.schedule` 中（periodic §6：逐字相同，否則排程時 job 被跳過） |
| `runs_on_differs` | warn | `with.runs-on` 與範本（缺＝`ubuntu-latest`）不同，且不在政策 `runs_on` 白名單（比對前去除外層空白與引號差異） |
| `permissions_excess` | error | job `permissions` 有範本沒有的鍵、或任何 `write`／`read-all`／`write-all` |
| `permissions_missing` | error | job `permissions` 缺範本同 kind 所需的 `read` 鍵（呼叫端授權不足，reusable workflow 啟動即失敗） |
| `permissions_toplevel` | warn | 頂層 `permissions` 不是空映射（範本為 `{}`） |
| `field_malformed` | warn | 見 §2.3 |

「同 kind 的範本 job」：以範本檔的 `code`／`task` job 為準（範本即 `quality-report.yml` 的最新版）；`legacy` 沒有範本，只報 `legacy_entry`。

### 3.1 落後計數（`pin_behind`）

最新 ref：讀取層 `--latest-ref`（tag 或 40 碼 SHA）→ 解析成 40 碼 SHA，寫入快照 `latest.ref`；`latest.name` 為 tag 名或 `null`。

- 由來：`gh api repos/<mcq_repo>/compare/<pin>...<latest> --jq '{status,ahead_by,behind_by}'`，每個**不同**的 40 碼 pin 一次（也含 `qmetrics-ref`）。`behind = ahead_by`（最新比 pin 多出的 commit 數）；`status == "identical"` 時 0；`diverged`／`behind` → `not_ancestor`；404／422 → `unknown_pin`。
- 取捨：不用「每 repo 一次」，因為 pin 的種類遠少於 repo 數；結果以 pin 為鍵存入 `snapshot.behind`，離線引擎零連網。
- 不選純離線 `--behind` 資料檔：需要人先算，易與快照不同步；但**離線 `mcq-report drift` 仍可手寫快照**（含 `behind`）供測試，§4.1。
- `max_behind` 預設 50（commit 數；整數或 `{"code": n, "task": n}`）。這是個「別落太遠」的粗閾值，不是版本政策；預設值待決（§11）。

---

## 4. 輸入／輸出介面

### 4.1 離線：`mcq-report drift`

```text
mcq-report drift \
  --snapshot <dir> \
  --policy <policy.json> \
  --out <drift.json> \
  [--md <drift.md>] \
  [--template <quality-report.yml>] \
  [--fail-on warn|error]
```

| 參數 | 必填 | 預設 | 說明 |
|---|---|---|---|
| `--snapshot` | 是 | — | 快照目錄（§4.3） |
| `--policy` | 是 | — | 政策檔（§4.2）。不提供預設政策，避免隱含營運決定 |
| `--out` | 是 | — | 輸出 `mcq-caller-drift` JSON |
| `--md` | 否 | — | Markdown 報告 |
| `--template` | 否 | 快照內的 `template/quality-report.yml` | 覆寫範本檔（可用本地 checkout 的範本） |
| `--fail-on` | 否 | `warn` | 達到此嚴重度（含以上、未豁免）算漂移 → exit 3 |

不讀系統時鐘；輸出不含時間戳；同輸入位元組相同。

### 4.2 政策檔 `mcq-caller-policy` v1

```json
{
  "kind": "mcq-caller-policy",
  "schema_version": 1,
  "mcq_repo": "FATESAIKOU/MyCodeQuality",
  "defaults": {
    "expected_jobs": ["code", "task"],
    "pin_groups": [["code", "task"]],
    "allowed_pins": [],
    "max_behind": 50,
    "legacy": "forbid",
    "gate": {"mode": "required", "roles": null},
    "runs_on": [],
    "cron_allow": [],
    "if_digests": [],
    "waivers": []
  },
  "repos": {
    "acme/widgets": {"pin_groups": []},
    "acme/gadgets": {
      "expected_jobs": ["task"],
      "runs_on": ["[\"self-hosted\",\"linux\"]"],
      "waivers": [{"code": "cron_differs", "job": "task", "reason": "staggered schedule to spread API use"}]
    }
  }
}
```

規則：

- `kind`／`schema_version` 嚴格（`schema_version` 為整數 `1`，排除 `bool`）；**未知鍵一律 `bad_policy`**（防打字錯誤被默默忽略）。
- `mcq_repo` 必填，`OWNER/REPO`（與 `repos.check_repo` 同規則，自行實作）。
- `defaults` 可省略（省略等於上表預設值，`max_behind` 50、`legacy` `forbid`）；`repos.<name>` 的每個鍵**整個取代**同名預設（不深度合併；`gate` 例外：`mode`、`roles` 各自可單獨覆寫）。
- `expected_jobs`：`["code"]`、`["task"]`、`["code","task"]` 或 `[]`；`[]` 表示此 repo 預期沒有 caller（有也不報 `job_unexpected`；沒有也不報 `no_caller`），列的 `status` 為 `excluded`。
- `pin_groups`：kind 清單的清單，同組的 job 必須同 `uses` ref。`[]` 表示 code 與 task 可不同 pin（營運面對 task 可落後的表達）；各 job 仍各自受 §3 的 pin 檢查與 `max_behind` 約束。
- `allowed_pins`：40 碼小寫 SHA 白名單；非空時所有 job 的 ref 必須在內（凍結版本用）。
- `gate.roles`：`null` 用範本；否則是角色陣列（例如私有 repo 需要不同清單時）。
- `if_digests`：`if` 正規化文字的 sha256 hex 清單，明確接受該寫法（供 `unrecognized` 與 `if_differs`）。
- `waivers[]`：`{code, job?, file?, reason}`；`reason` 非空必填。符合者的 finding 仍列出，`waived: true`、帶 `waiver_reason`，不計入漂移與 exit code。`code` 必須是 §3 的已知代碼。
- 政策 `repos` 的鍵必須都在快照的 repo 清單內，否則 exit 2 `bad_policy`（抓打字錯誤）。
- **政策檔含 repo 名，只放在私有位置（營運面的私有 repo／`--work` 旁），不進本 repo**；公開 repo 內只有合成 fixture 政策。

### 4.3 快照目錄（讀取層的輸出、引擎的輸入）

```text
<snap>/
  snapshot.json                  # kind "mcq-caller-snapshot", schema_version 1
  template/quality-report.yml    # 最新 ref 的範本（讀取層從 MCQ repo 取）
  files/<owner>__<repo>/<name>   # 各 repo 的 workflow 檔原文（0600）
```

`snapshot.json`（鍵排序、不含時間戳）：

```json
{
  "kind": "mcq-caller-snapshot",
  "schema_version": 1,
  "mcq_repo": "FATESAIKOU/MyCodeQuality",
  "latest": {"ref": "<40 碼 sha>", "name": "v1.2.3"},
  "behind": {"<40 碼 sha>": {"status": "ok", "behind_by": 12}},
  "template": {"path": "template/quality-report.yml", "sha256": "<hex>"},
  "repos": [
    {"repo": "acme/widgets", "status": "ok", "error": null,
     "files": [{"name": "quality-report.yml", "path": "files/acme__widgets/quality-report.yml",
                "size": 1520, "sha256": "<hex>", "status": "ok"}]}
  ]
}
```

- `repos[].status`：`ok`、`read_failed`（`error` 為 §5.5 代碼）。`files[].status`：`ok`、`too_large`（未取檔，無 `path`）、`read_failed`。
- `behind.<sha>.status`：`ok`、`not_ancestor`、`unknown_pin`、`unavailable`。
- 驗證（違者 exit 2 `bad_snapshot`）：`kind`／版號；repo 清單格式、去重（大小寫無關）、小寫排序；`path` 為安全相對路徑（拒絕絕對路徑、`..`、symlink；同 109 C-9）；`sha256`／`size` 與實檔相符；`behind` 的鍵為 40 碼小寫 hex。目錄內未列管的檔不讀。

### 4.4 輸出 JSON：`mcq-caller-drift` v1

```json
{
  "kind": "mcq-caller-drift",
  "schema_version": 1,
  "mcq_repo": "FATESAIKOU/MyCodeQuality",
  "latest": {"ref": "<sha>", "name": "v1.2.3"},
  "template_sha256": "<hex>",
  "policy_sha256": "<hex>",
  "fail_on": "warn",
  "repos": [
    {
      "repo": "acme/widgets",
      "status": "ok",
      "files": [{"name": "quality-report.yml", "role": "caller", "sha256": "<hex>"}],
      "jobs": [
        {"file": "quality-report.yml", "job": "code", "kind": "code",
         "uses_ref": "<sha>", "qmetrics_ref": "<sha>",
         "behind": 12, "behind_status": "ok",
         "gate": null, "runs_on": null, "permissions": {"contents": "read"}}
      ],
      "schedule": ["17 3 * * 1", "41 2 * * *"],
      "findings": []
    }
  ],
  "summary": {
    "repos": 1, "ok": 1, "read_failed": 0, "excluded": 0, "with_drift": 0,
    "distinct_pins": 1,
    "pins": [{"ref": "<sha>", "jobs": 2, "behind": 12}],
    "by_code": {"gate_missing": 0, "...": 0},
    "by_severity": {"error": 0, "warn": 0, "info": 0},
    "waived": 0,
    "incomplete": false
  }
}
```

- `status`：`ok`、`read_failed`、`excluded`。`files[].role`：`caller`、`legacy`、`ignored`、`unparseable`。`jobs[].gate` 為 task job 的 `{"state","roles","matches_template","if_sha256"}`，其餘 kind 為 `null`。
- **決定性**：`repos` 依 `repo.lower()`；`files` 依 `name`；`jobs` 依 `(file, job)`；`findings` 依 `(severity 排序 error<warn<info, code, file, job)`；`pins` 依 `ref`；`by_code` 含 §3 的全部代碼並補 0；序列化用 `common.render_json`；不含時間戳、不含 workflow 原文、不含任何 token 或路徑以外的環境資訊。
- `with_drift`：至少有一個**未豁免**且嚴重度 ≥ `fail_on` 的 finding 的 repo 數。`incomplete`：有 `read_failed` repo。
- Markdown（`render_md`）：摘要表（repo 數、漂移數、pin 分布與落後數、各代碼計數）＋逐 repo 的 finding 表（代碼、嚴重度、位置、關鍵 detail）；`waived` 另列一節；位元組決定性。

### 4.5 Exit code 與錯誤碼

- **`0`**：所有 repo 讀取成功，且沒有未豁免、嚴重度 ≥ `--fail-on` 的 finding。
- **`3`**：報告已產出，但有漂移，或有 repo `read_failed`（`summary.incomplete`）。單一 repo 讀取失敗不使整體失敗（與 `arch-weekly` 同）。
- **`2`**：用法／輸入錯誤，stderr 單行 `mcq-report: error <code>: <msg>`（一站式為 `mcq-weekly: error …`），**不寫任何輸出檔**、不動既有 `out.json`。
- 錯誤碼（exit 2）：`bad_arguments`、`bad_policy`、`bad_snapshot`、`bad_template`（範本無法解析或閘門辨識不到 `ok`）、`bad_repos`、`bad_latest_ref`、`unreadable`、`bad_json`、`unsafe_path`、`private_in_repo`、`no_run`（`--offline` 無可用快照）、`write_failed`、`chmod_failed`；`gh_unavailable`（找不到 `gh`）。（`unparseable` 是**列內 finding**，不是 exit 2。）

---

## 5. 讀取層：`mcq-weekly collect-callers`

```text
mcq-weekly collect-callers \
  --repos <repos.json> \
  --policy <policy.json> \
  --latest-ref <tag-or-sha> \
  --work <目錄> \
  [--collect-only] \
  [--offline] \
  [--fail-on warn|error] \
  [--max-files-per-repo 20] \
  [--min-interval 3] \
  [--min-remaining 2500]
```

- `--repos`：既有 `mcq-weekly-repos` v1（`repos.load_repos`），可與 `collect`／`collect-code` 共用同一份。
- `--policy`：同 §4.2（讀取層要 `mcq_repo`）。
- `--latest-ref`：**必填**。tag 名或 40 碼 SHA；讀取層不猜「最新」（tag 的排序語意不明確；由排程呼叫端以它的發佈慣例傳入）。
- `--max-files-per-repo`：整數 `1`–`50`，預設 20；列目錄的 `.yml`／`.yaml` 檔超過時該 repo `read_failed`（`too_many_files`），不截斷默默放行。
- `--collect-only`：只寫快照（`runs/<NNN>/snapshot/`），不比對、不切換 `out.json`；exit 依讀取結果（全成功 0、有 repo 失敗或 rate limit 3）。
- `--offline`：零 `gh`；使用 `out.json` 指向的最近一次 run 的快照重跑引擎（例如換了政策重算），新 run 目錄 `runs/<NNN>/` 只有 `drift.json`、`drift.md`、`run.json`（`run.json.snapshot_from` 指向來源 run）；沒有 `out.json` → exit 2 `no_run`。

### 5.1 `gh` 呼叫（全部唯讀）

| 目的 | 指令（argv，不經 shell） | 權限 |
|---|---|---|
| 列 workflow 目錄 | `gh api repos/{repo}/contents/.github/workflows` | 該 repo `contents: read` |
| 取檔原文 | `gh api -H "Accept: application/vnd.github.raw+json" repos/{repo}/contents/{path}`（二進位 runner，不解碼） | 同上 |
| 解析最新 ref | `gh api repos/{mcq_repo}/commits/{latest_ref} --jq .sha`（`latest_ref` 非 40 碼 SHA 時） | 公開 repo 讀取 |
| 取範本 | 同「取檔」，對 `{mcq_repo}`、`ref={latest_sha}`、path `.github/workflows/quality-report.yml` | 公開 repo 讀取 |
| 落後計數 | `gh api repos/{mcq_repo}/compare/{pin}...{latest} --jq '{status,ahead_by,behind_by}'` | 公開 repo 讀取 |

- 讀取的是各 repo **預設分支**的 workflow（`contents` 不帶 `ref`）；不在預設分支的 caller 看不到（已知限制，文件載明）。
- **權限最小集合：各專案 repo 僅 `contents: read`**（對 MCQ 公開 repo 的三個呼叫不需額外授權）。**不需要** `actions`、`issues`、`pull-requests`、`workflows` 或任何寫入權限（「`workflows`」是寫 workflow 檔的權限，本工具用不到）。注意：現有彙總身分（`collect` 用）只授予 `actions: read`／`issues: read`，要跑本工具需**新增 `contents: read`**，屬營運面授權變更，不在 MCQ 內。
- 只列 `type == "file"` 且名稱 `.yml`／`.yaml` 的項目；`size > 256 KiB` 的標 `too_large` 不取。
- 404 的列目錄（沒有 `.github/workflows`）＝該 repo 沒有 workflow：`status: ok`、`files: []`（引擎再依政策報 `no_caller`）；403／其他非 2xx → `read_failed`（`list_failed`；401／403 權限不足以 stderr 無關的計數形式回報）。

### 5.2 額度估計（10 個 repo；冷快取）

| 項目 | 呼叫數 |
|---|---|
| 列目錄 | 10 |
| 取檔（每個 repo 的 `.yml`／`.yaml` 檔數 F；典型 3–6，上限 20） | 10×F → 典型 30–60，最壞 200 |
| 解析 latest（1）＋範本（1） | 2 |
| compare（不同的 40 碼 pin 數 P；已見約 4–5） | P |
| **合計（典型）** | **約 50–80 次 REST**；最壞約 220 |
| **暖快取重跑** | 10 次列目錄＋P（取檔以 git blob sha 命中快取 0 次） |

`--min-interval 3` 下典型約 2.5–4 分鐘；遠低於 `--min-remaining 2500` 門檻。

### 5.3 快取與私有 work 目錄

```text
<work>/
  blobs/<git-blob-sha>          # 內容定址；讀入前重算 git blob sha1 驗證，壞則丟棄重抓
  runs/<NNN>/
    snapshot/                    # 完整、可單獨交給 `mcq-report drift --snapshot`（檔案為複製，非 symlink）
    drift.json  drift.md         # --collect-only 時省略
    run.json                     # gh_calls, gh_api_calls, cache_hits, repo 失敗代碼, exit_code …（無時間戳）
  out.json                       # {"current":"runs/<NNN>"}，原子切換（--collect-only 時不建立／不切換）
```

沿用 `safety.private_location`（`--work` 在任何 git 工作樹內 → exit 2 `private_in_repo`，在任何 `gh` 呼叫前）、`fsio`（目錄 0700、檔案 0600、拒絕 symlink、`replace_atomically`）、`shared.next_run_dir`、`pacing.Pacer`（`stop_on_rate_limit=True`，每次 `gh` 受 `--min-interval` 與 `ensure_quota` 約束；`RateLimitStop`／`QuotaStop` 立即中止，已完成的 repo 照常發佈，其餘 repo 記 `read_failed`／`rate_limited`、`quota_unknown`，exit 3）。stderr 只印代碼與計數，不印 repo 路徑內容、不印 workflow 原文。

### 5.4 隱私邊界（決定）

- **快照含私有 repo 的 workflow 原文，報告含私有 repo 的名稱與版本分布** → 兩者都只落地在 git 樹外的 `--work`，不進任何 git 樹、不上傳為 artifact；排程 workflow（§8）若要把報告留存，只能放排程所在的**私有** repo 的 artifact，不放公開 repo。
- **不分「公開報告」與「內部報告」**：報告只含代碼與短值（§4.4），不含 workflow 原文；匿名化版本（`repo` 換 `repo-NN`）列為可選項（§11），預設不做，理由：沒有對外發佈的需求，多一種輸出多一個測試面。
- 公開 repo 內的 fixture、測試、文件一律只用合成資料：`acme/*` 名稱、`1111…` 之類合成 SHA；對真實 repo 的驗收只在公開文件寫「N 個專案 repo」。
- 不讀憑證；`gh` 登入由呼叫環境處理。

### 5.5 讀取失敗代碼（`read_failed` 的 `detail.reason`）

`list_failed`、`fetch_failed`、`too_many_files`、`rate_limited`、`quota_unknown`、`blob_mismatch`（回應的 blob sha 與內容不符）、`bad_listing`（列目錄回應形狀不對）。

---

## 6. 讀取流程與引擎流程（偽碼，非實作）

```text
collect-callers:
  驗證參數與 --work（任何 gh 前）→ 載入 repos、policy
  resolve latest sha（1 次）→ 取範本（1 次）
  for repo in repos（小寫排序）:
      list（失敗→read_failed，繼續下一個）
      for 檔 in 列表: too_large→標記；blob 快取命中→讀；否則取檔→驗 blob sha→存快取
  用 wfparse 從已取檔取出 40 碼 pin 的集合（解析失敗者略過；引擎會報 unparseable）
  for pin in sorted(pins): compare（1 次/pin）
  寫快照 → run 目錄；--collect-only 結束
  引擎：build_drift → 寫 drift.json/md → 原子切換 out.json → exit
drift（純函式）:
  驗證快照與政策 → 解析範本 → 逐 repo：ignored/unparseable/jobs → §3 檢查 → 套 waivers → 彙總
```

---

## 7. 模組內部介面（簽名）

```python
# mcqreport/wfparse.py
MAX_BYTES = 256 * 1024
class ParseError(Exception): code: str; line: int | None
def parse_workflow(data: bytes | str) -> dict: ...

# mcqreport/drift_policy.py
def load_policy(path: str) -> dict: ...                  # 驗證後的完整 policy
def resolve(policy: dict, repo: str) -> dict: ...        # defaults 疊上 repos[repo] 覆寫

# mcqreport/drift.py
def extract_jobs(doc: dict, mcq_repo: str) -> list[dict]: ...
def analyze_gate(if_text: str | None, has_issues_trigger: bool) -> dict: ...   # {"state","roles"}
def check_repo(repo_entry, files_text, template, rules, latest, behind) -> dict: ...
def build_drift(snapshot_dir: str, policy: dict, template_text: str, fail_on: str) -> dict: ...
def render_md(report: dict) -> str: ...

# mcqweekly/collect_callers.py
def run_collect_callers(repos_path, policy_path, latest_ref, work, *, collect_only, offline, fail_on,
                        max_files_per_repo, min_interval, min_remaining,
                        runner, bytes_runner, sleeper, time_func) -> int: ...
```

---

## 8. 排程整合（未來接口，**本單不含 workflow**）

- 與中央週表同型的 weekly workflow：獨立 workflow 或同 workflow 的獨立 job；步驟：安裝 MCQ（pin 完整 SHA）→ 組 `repos.json`、`policy.json`（來自私有位置）→ `mcq-weekly collect-callers --latest-ref <當週的 release tag> --work "$RUNNER_TEMP/mcq-callers-work" …` → 把 `runs/<NNN>/drift.md` 寫進 job summary、`drift.json` 作為**私有** repo 的 artifact。
- exit 3 讓 job 變紅即「有漂移」的訊號；**工具本身不開 issue、不 comment、不寫任何 repo**。要通知由排程端另做，不在本設計。
- 讀取身分：GitHub App 或 fine-grained PAT，對各目標 repo 只授予 `contents: read`（與 §5.1 一致；與 `collect` 使用的身分不同或另加權限，營運面決定）。
- `--latest-ref` 由排程端傳入（例如發佈流程寫入的 tag）；排程 cron 與 `collect-code`／`collect` 錯開，各用獨立 `--work`（同 120 §8 第 3 點）。
- 本單**不新增** `.github/workflows/` 檔；`tests/test_workflows.py` 不受影響。

---

## 9. 文件更新（實作 PR 內做）

- `docs/weekly-driver.md`：新增 `collect-callers` 一節與子命令最小權限表的一列（`contents: read`；compare 只讀公開 MCQ）。
- `docs/periodic.md` §8：升版流程末尾加一句「可用 `mcq-weekly collect-callers` 檢查各 repo 是否已升版」並連到 weekly-driver。
- README 的指令清單加一行。
- 不改 109／120 等既有設計文件。

---

## 10. 契約、測試與實作切分

### 10.1 契約（每條皆需有自動化測試；實作報告逐條對到測試名）

| 編號 | 契約內容（輸入 → 輸出或錯誤） |
|---|---|
| **C-1** | `wfparse.parse_workflow`：支援子集（§2.2）內的每個範例（含 `>-`、`\|`、單／雙引號、註解、2／4 空格縮排、序列同縮排、`"on"` 鍵、CRLF、BOM）→ 與 PyYAML `safe_load` 的結果（純量轉字串後）相同；範本與 periodic.md 呼叫端範例亦相同。 |
| **C-2** | 輸入含 §2.2「不支援」任一項（錨點、別名、標籤、合併鍵、`?`、巢狀序列、第二文件、多行流式集合、Tab、深度 21、5001 行、257 KiB、壞 UTF-8、空檔、重複鍵）→ `ParseError` 且 `code` 為表內對應值；**不回傳部分結果**。 |
| **C-3** | 任意位元組輸入（隨機、截斷、對 fixture 逐字元突變；固定種子）→ 只可能回傳 dict 或 `ParseError`，不出現其他例外、不逾時（單檔 < 1 秒）。 |
| **C-4** | 檔案原文不含 `mcq_repo`（大小寫無關）→ `role: "ignored"`，**不呼叫 `parse_workflow`**（測試以替身驗證）、不產生 finding（含該檔本身是壞 YAML 時）。 |
| **C-5** | 含 `mcq_repo` 的壞檔／空檔／超大檔／重複 job id → `role: "unparseable"` 與 `unparseable` finding（`detail.parse_code` 對應 C-2），repo 其餘檔照常檢查，不 traceback。 |
| **C-6** | `extract_jobs` 只回傳 `uses` 指向 `mcq_repo` 入口的 job；`kind` 對應 code／task／legacy；`uses` 指向 MCQ 但檔名未知 → `unknown_entry`；其他 job 不出現在輸出。 |
| **C-7** | pin 檢查：`uses` ref 為短 SHA／tag／`main`／空 → `pin_not_full_sha`；`qmetrics-ref` 非 SHA → `qmetrics_ref_not_sha`；缺 → `input_missing`；兩者皆 SHA 而不同 → `ref_mismatch`；全合規 → 無這四碼。 |
| **C-8** | `pin_groups == [["code","task"]]` 且兩 job 的 `uses` ref 不同 → `pin_split`（detail 列兩 ref）；`pin_groups == []` 同樣輸入 → 無 `pin_split`；`allowed_pins` 非空且 ref 不在內 → `pin_not_allowed`。 |
| **C-9** | 落後：快照 `behind[ref].status == "ok"` 且 `behind_by > max_behind` → `pin_behind`；`≤` → 無 finding（報告列 `behind` 數字）；`not_ancestor`／`unknown_pin` → `pin_not_ancestor`；快照無該 ref 資料 → `behind_unknown`（info）；`max_behind` 支援整數與 per-kind 物件。 |
| **C-10** | `analyze_gate`：範本寫法 → `ok` 且 `roles` 為 4 角色；`if` 缺或 issues 子句無 `author_association`（如 `github.event_name == 'issues' \|\| …`）且有 `on.issues` → `missing`；用 `author_association == 'OWNER'` 等其他寫法 → `unrecognized`；無 `on.issues` → `not_applicable`；折行（`>-`）與單行寫法結果相同。 |
| **C-11** | 閘門與政策：`missing` → `gate_missing`（error；`gate.mode == "not_required"` 時為 info）；`ok` 但 `roles` 與範本不同 → `gate_roles_differ`（缺 OWNER／MEMBER／COLLABORATOR → error，僅差 CONTRIBUTOR → warn；detail 列 `missing`／`extra`）；`gate.roles` 覆寫時以覆寫為準；`unrecognized` 且 `if` 摘要在 `if_digests` → 無 `gate_unrecognized`，否則 warn。 |
| **C-12** | `expected_jobs`：缺的 kind → `job_missing`；多出的 kind → `job_unexpected`；`expected_jobs == []` → repo `status: "excluded"`、無 `no_caller`／`job_unexpected`；無任何含 MCQ 引用的檔且 `expected_jobs` 非空 → `no_caller`。 |
| **C-13** | `kind == legacy` 的 job → `legacy_entry`（error；`legacy: "allow"` → info）；其 pin 仍列入 `summary.pins`。 |
| **C-14** | `runs_on_differs`／`cron_differs`／`cron_if_mismatch`／`permissions_*`：偏離範本且不在政策白名單 → 對應代碼；在白名單 → 無；`if` 內 cron 不在 `on.schedule` → `cron_if_mismatch`；job 權限含 `write` 或多出鍵 → `permissions_excess`；缺所需 `read` → `permissions_missing`；頂層 `permissions` 非 `{}` → `permissions_toplevel`。 |
| **C-15** | waiver：符合 `{code, job?, file?}` 的 finding `waived: true` 且帶 `waiver_reason`，不計入 `with_drift` 與 exit code，仍出現在 `findings` 與 `summary.waived`；缺 `reason`、未知 `code` → exit 2 `bad_policy`。 |
| **C-16** | 政策驗證：`kind`／`schema_version`（非整數 1、`true`、`1.0` → 拒）、未知鍵、`repos` 中不在快照內的 repo、`allowed_pins` 非 40 碼小寫 hex、`mcq_repo` 非 `OWNER/REPO` → exit 2 `bad_policy`，不寫輸出。 |
| **C-17** | 快照驗證：缺 `snapshot.json`、錯 `kind`／版號、`path` 為絕對路徑或含 `..` 或 symlink、`sha256`／`size` 不符、repo 重複／未排序 → exit 2 `bad_snapshot`；單一 repo `status: "read_failed"` → 該列 `status: "read_failed"`＋`read_failed` finding，整體 exit 3、報告照出。 |
| **C-18** | 輸出：同輸入連跑兩次，JSON 與 Markdown 位元組相同；無時間戳；`repos`、`files`、`jobs`、`findings`、`pins` 依 §4.4 排序；`by_code` 含全部代碼並補 0；輸出不含 workflow 原文（以含特徵字串的 fixture 斷言輸出中找不到）。 |
| **C-19** | exit code：無未豁免漂移且無 `read_failed` → 0；有 finding ≥ `--fail-on` 或有 `read_failed` → 3 且 `--out` 已寫；`--fail-on error` 時僅 warn → 0；參數／政策／快照／範本錯 → 2（stderr 單行 `mcq-report: error <code>: …`）且不寫 `--out`。 |
| **C-20** | **驗收**：對 fixture callers 目錄，`mcq-report drift` 偵測出 (a) code 與 task 的 pin 分裂、(b) task job 缺作者閘門；各以 `pin_split`／`gate_missing` 出現在對應 repo 列。 |
| **C-21** | 讀取層呼叫集合：任何一次執行發出的 `gh` argv 只包含 §5.1 的五種形狀（斷言 argv 集合；不含 `-X`、`--method`、`-f`、`--field`、`--input`、`POST`／`PATCH`／`DELETE`）；`--collect-only`、`--offline` 時分別不比對、零 `gh`。 |
| **C-22** | 讀取層隔離與快取：`--work` 在 git 工作樹內 → exit 2 `private_in_repo`、0 次 `gh`；單一 repo 列目錄失敗 → 該 repo `read_failed`、其餘照跑、exit 3；暖快取重跑取檔呼叫為 0；快取檔內容被竄改（blob sha 不符）→ 丟棄重抓；`size > 256 KiB` 不取檔、標 `too_large`。 |
| **C-23** | 節流與限流：所有 `gh` 呼叫（`rate_limit` 除外）受 `Pacer` 節流；rate limit／`QuotaStop` 立即中止、已完成 repo 的快照與報告照出、其餘記 `read_failed`、exit 3。 |
| **C-24** | 離線與發佈：`--offline` 零 `gh`、使用 `out.json` 的快照，位元組與線上同政策的結果相同；無 `out.json` → exit 2 `no_run`；發佈失敗不動舊 `out.json`；一站式 `--collect-only` 產出的快照可直接交給 `mcq-report drift`。 |
| **C-25** | 邊界：`mcqreport` 不 import `mcqweekly`／`qmetrics`／`taskquality`（沿用既有邊界測試並涵蓋新模組）；`mcqreport` 新模組不 import `datetime.now`／`time` 時鐘呼叫；範本自身經 `drift`（以其自身為快照、對應政策）得到零 finding（範本與工具的一致性鎖）。 |

### 10.2 測試計畫

**fixtures**（`tests/fixtures/callers/`，全合成：`acme/widgets` 等名稱、`1111…`／`2222…` 合成 SHA；每個 repo 一個子目錄＋`snapshot.json`）：

| fixture | 內容 | 預期（要點） |
|---|---|---|
| `ok` | 與範本一致，pin 為 latest | 無 finding |
| `pin_split` | code 與 task 的 ref 不同（後者較舊） | 預設政策 `pin_split`；政策 `pin_groups: []` 時無 |
| `short_sha` | `uses` 與 `qmetrics-ref` 為 7 碼 | `pin_not_full_sha` |
| `floating_ref` | `@main` | `pin_not_full_sha` |
| `ref_mismatch` | `uses` 與 `qmetrics-ref` 不同 SHA | `ref_mismatch` |
| `gate_missing` | task `if: github.event_name == 'issues' \|\| …` | `gate_missing` |
| `gate_roles_diff` | 角色少 `CONTRIBUTOR`／多一個 | `gate_roles_differ`（warn／依角色） |
| `gate_unrecognized` | `author_association == 'OWNER'` 寫法 | `gate_unrecognized`；加 `if_digests` 後消失 |
| `task_only` | 只有 task job | 預設 `job_missing`；`expected_jobs: ["task"]` 無 |
| `legacy_entry` | 另有 `quality.yml` 呼叫舊入口 | `legacy_entry` |
| `unparseable_anchor` | caller 含 `&anchor`／`*alias` | `unparseable` |
| `empty_file` | `quality-report.yml` 0 位元組（`caller_file` 政策） | `unparseable`（`empty_file`） |
| `huge` | 快照標 `too_large`（不放實檔） | `unparseable`（`too_large`） |
| `dup_job` | 兩個同名 job id | `unparseable`（`duplicate_key`） |
| `odd_indent` | 4 空格縮排、序列同縮排、`"on"`、`>-` 折行、行尾註解、CRLF | 與 `ok` 同結果 |
| `unrelated` | 無 MCQ 引用的壞 YAML | `ignored`、無 finding |
| `runs_on_custom` | `with.runs-on: ["self-hosted","linux"]` | `runs_on_differs`；白名單後無 |
| `cron_drift` | cron 與 `if` 內字串不一致／與範本不同 | `cron_if_mismatch`／`cron_differs` |
| `perm_excess` | 多 `issues: write` | `permissions_excess` |
| `read_failed` | 快照標 `read_failed` | 列 `read_failed`、exit 3 |

**層級**：
1. 純函式單元測試：`wfparse`（C-1～C-3）、`analyze_gate`（C-10）、`extract_jobs`、`check_repo` 的各代碼（C-6～C-15）。
2. 對照測試：C-1 以 PyYAML（測試專用；`pytest.importorskip` 不需，已是 dev 相依）對照；`parse_workflow` 與 PyYAML 對範本、periodic.md 範例、全部 `ok` 類 fixture 結果相同。
3. fuzz 式（C-3）：固定種子 `random.Random(139)`，對每個 fixture 做截斷、位元組突變、行重排、縮排增減各數百次；只斷言「只出現 dict 或 `ParseError`」與時限；不引入 hypothesis。
4. CLI 測試（C-16～C-20）：`mcq-report drift` 走 `main(argv)`，檢查 exit code、stderr 單行格式、輸出位元組。
5. 讀取層測試（C-21～C-24）：沿用 `FakeGh`（文字與二進位 runner）、假時鐘、假 sleeper，零網路；`tests/test_weekly_collect_callers.py`。
6. 邊界與一致性鎖（C-25）。

驗收門檻（覆蓋率、CI 時限）由 PM 定。

### 10.3 實作切分建議（3 個 PR，依序）

1. **PR-1：`wfparse`**（`src/mcqreport/wfparse.py`、`tests/test_wfparse.py`、fixtures 的 YAML 子集部分）：C-1～C-3。無 CLI、無行為變更。
2. **PR-2：引擎與 CLI**（`drift_policy.py`、`drift.py`、`mcq-report drift`、fixtures 與政策、`tests/test_drift.py`）：C-4～C-20、C-25 的離線部分。此 PR 結束時已可對手工快照使用，驗收 C-20 即在此。
3. **PR-3：讀取層與一站式**（`collect_callers.py`、`mcq-weekly collect-callers`、`tests/test_weekly_collect_callers.py`、文件更新 §9）：C-21～C-24、C-25 的邊界部分。

PR-1 與 PR-2 可由不同實作者；PR-3 依賴 PR-1／PR-2 的介面。排序由 PM 定。

### 10.4 真實驗收步驟（不寫進公開文件的細節只在營運面留存）

1. 在 git 工作樹外建立 `repos.json`（N 個專案 repo）與 `policy.json`；先用保守政策（`pin_groups: []`、`legacy: "forbid"`、必要的 waiver）。
2. `mcq-weekly collect-callers --repos … --policy … --latest-ref <最新 tag> --work <樹外私有目錄> --collect-only`；記下 `run.json` 的 `gh_calls`（預期 §5.2 的範圍：N=10 約 50–80）與耗時。
3. 同一 `--work` 重跑一次（暖快取）：取檔呼叫應為 0（只剩列目錄＋compare）。
4. 跑完整比對；人工逐列核對報告與實際 workflow 檔：pin 分布與已知的分裂種數一致、已知缺閘門的 repo 出現 `gate_missing`、已知的舊入口出現 `legacy_entry`；沒有 traceback。
5. `--offline` 換一份政策重算，位元組可重現。
6. 確認任何 repo 在驗收前後無寫入（由 repo 端 audit／push 事件確認；本工具 argv 已有 C-21 守住）。
7. 驗收紀錄與公開文件只寫「N 個專案 repo」與計數，不寫名稱。

---

## 11. 需要決定的事

| # | 事項 | 選項 | 建議 |
|---|---|---|---|
| 1 | 預設 `pin_groups` | A：`[["code","task"]]`（預設嚴格，營運面政策再放寬）／B：預設 `[]` | **A**。現況 code／task 不同 pin 已被裁示可接受，由營運面政策檔以 `pin_groups: []` 表達；預設嚴格讓新 repo 不會默默分裂 |
| 2 | `max_behind` 預設與 `--fail-on` 預設 | 預設 50 與 `warn`／預設較大（如 200）／`--fail-on error` | **50＋`warn`**；上線初期可先 `--fail-on error` 看一輪實際分布再收緊 |
| 3 | 取檔範圍 | A：取所有 `.yml`／`.yaml`（上限 20，含文字預掃）／B：只取政策指名的檔 | **A**：目的就是找出未知的舊入口；成本約每 repo 多 2–3 次呼叫 |
| 4 | 讀取層與範本的來源 | A：範本取自最新 ref（本設計）／B：範本取自政策指定的 pin | **A**；B 可日後以 `--template` 覆寫達成 |
| 5 | 報告匿名化版本（`repo`→`repo-NN`） | 不做（本設計）／做 | **不做**；出現對外發佈需求再加（schema 已有 `repo` 欄，可無破壞擴充） |
| 6 | 政策檔存放位置 | 營運面私有 repo／`--work` 旁／本 repo | **營運面私有 repo**；本 repo 只放合成範例 |
| 7 | 新增 `contents: read` 授權 | 擴充現有彙總身分／另開一個只讀身分 | 營運面決定；建議**另開只讀身分**，不擴大 `collect` 的身分 |
| 8 | waiver 沒有到期日 | 不做／加 `until`（需 `--as-of` 輸入，因工具不讀時鐘） | v1 **不做**；之後以 `--as-of` 增補，與 `arch-weekly` 不讀時鐘的原則一致 |
| 9 | 一站式命名 | `collect-callers`（與 `collect-code` 對稱）／`check-callers` | **`collect-callers`** |
| 10 | 預設分支以外的 caller | 不處理（本設計，文件載明）／加 `--ref` | **不處理**；等實際需求 |

### 風險與未決（由誰決定）

- 閘門辨識（§2.4）只認範本寫法；若各 repo 合理地改寫（例如 `github.event.issue.user.type == 'Bot'`），會報 `gate_unrecognized`（warn），需由營運面以 `if_digests` 逐案接受——**這是刻意的 fail-loud**；是否要擴充辨識規則，由 PM 看首輪結果後決定。
- `contents` API 取到的是預設分支；範本檔名／入口檔名若日後改名，`drift` 的 §2.1 清單要同步（以 C-25 的範本自檢鎖住範本，入口清單改動屬契約變更，需架構師審）。
- compare API 對極舊 pin 可能回 404／422，記為 `unknown_pin`（視為 error）；是否需要降級為 warn，待首輪實測。
- 現有彙總身分只授權 `actions`／`issues` read；未新增 `contents: read` 前，本工具對私有 repo 會得到 403 `read_failed`，不能驗收（#7，營運面）。
