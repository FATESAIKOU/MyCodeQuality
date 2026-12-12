# 172 drift：entry kind 的單一事實來源

狀態：設計草案 r1。基準：`origin/main` 6b0ddf6。引用格式「路徑:行號」，皆為對該 commit 讀過的檔案。承接 `165-legacy-entry-drift.md` D-1。

## 1. 問題

kind 的判定拆在兩處，字面互相矛盾：

- `src/mcqreport/drift_rules.py:26-27`：`# "quality" is provisional: drift.py's _job_of demotes it to "legacy" when the job has no with.qmetrics-ref (#165 D-1).` 與 `ENTRY_KIND = {"code-quality-report": "code", "task-quality-report": "task", "quality": "quality"}`。
- `src/mcqreport/drift.py:397-398`：`matched = ENTRY_RE.fullmatch(name)`、`kind = ENTRY_KIND[matched.group(1)] if matched else None`；`:411-412`：`if kind == "quality" and job["qmetrics_ref"] is None and "with" not in job["malformed"]:` → `job["kind"] = "legacy"`。

「`quality.yml` 缺 `qmetrics-ref` 即 legacy」只活在 `_job_of`；`ENTRY_KIND["quality"]` 與事實相反。

外部使用者（已 grep `src tests docs`）：`ENTRY_KIND` 只在 `drift.py:22`（import）與 `:398`；tests 無任何引用。`KINDS` 在 `drift_rules.py:146,219` 與 `tests/test_drift_quality165.py:270`（鎖定值 `("code", "task", "legacy", "quality")`）。`ENTRY_KIND` 不在輸出，也不是文件化的公開名。

## 2. 決定與替代案

### D-1 在 `drift_rules` 提供 `kind_of`，移除 `ENTRY_KIND`（建議）

判定規則集中成一個純函式；檔名→基底 kind 的表改為模組私有 `_ENTRY_BASE`，不再出口。`_job_of` 只呼叫它。

- 替代案 K-A：`ENTRY_KIND["quality"]` 改中性值（如 `None`／`"quality?"`），`_job_of` 照舊降級。缺點：規則仍分兩處，只是字面不再說謊；新增一個中性值要每個讀者都知道特判。
- 替代案 K-B：把判定整段搬進 `drift.py` 的 `_job_of` 並刪 `ENTRY_KIND`。缺點：`drift_rules` 擁有 `KINDS` 與全部依 kind 的規則，kind 的定義卻在擷取層；規則層無法獨立測。
- 選 D-1：規則與 `KINDS` 同模組，純函式可單測；`_job_of` 不再含 kind 語意。

## 3. 介面

放在 `src/mcqreport/drift_rules.py`，取代 `:26-27`：

```python
_ENTRY_BASE = {"code-quality-report": "code", "task-quality-report": "task", "quality": "quality"}

def kind_of(entry_stem: str | None, qmetrics_ref: str | None, with_malformed: bool) -> str | None:
    """Single source of a job's kind. None for an unknown entry file (unknown_entry).

    code / task follow the file name. quality.yml is "quality" when `qmetrics_ref is not None` (an empty string
    still counts as present), or when `with` is malformed (unparseable already reports it; no legacy_entry on top);
    otherwise "legacy" (#165 D-1).
    """
```

- 現行行為（M-1）：判準是 `is not None`，不是 truthiness。`drift.py:411` 的 `job["qmetrics_ref"] is None` 才降級；`_with_fields` 在 `drift.py:364-367` 只擋「非 None 且非字串」，所以 `""` 會原樣寫入 `qmetrics_ref`。對 main（6b0ddf6）實跑 `extract_jobs`（`quality.yml` 入口）的原樣結果（`(kind, qmetrics_ref, malformed)`）：`with: {qmetrics-ref: ""}` → `('quality', '', [])`；`qmetrics-ref: null` → `('legacy', None, [])`；無 `with` → `('legacy', None, [])`；`qmetrics-ref: "abc"` → `('quality', 'abc', [])`；`qmetrics-ref: 7` → `('quality', None, ['with'])`。實作必須保持：空字串 → quality（改成 `if not qmetrics_ref` 會讓 C-2b 轉紅）。

- 呼叫者：僅 `drift._job_of`。`entry_stem` 是 `ENTRY_RE.fullmatch(name)` 的 `group(1)`（未匹配傳 `None`）。回傳值必屬 `KINDS` 或 `None`。
- `_job_of` 改動（L-2；main 原文：`:397` `matched = ENTRY_RE.fullmatch(name)`、`:398` `kind = ENTRY_KIND[matched.group(1)] if matched else None`、`:400` literal 含 `"kind": kind`、`:404` `if kind is None:` → `return job`、`:410` `_with_fields(body, job)`、`:411-412` 事後降級）：
  - `:398` 刪除；literal 的 `"kind"` 初值為 `None`（鍵位置與順序不變，輸出鍵序不變）。
  - 提早 return 條件改為 `if matched is None:`（行為不變：未匹配入口即回 `kind` 為 `None` 的 job）。
  - `_with_fields(body, job)` 之後一次定案：`job["kind"] = kind_of(matched.group(1), job["qmetrics_ref"], "with" in job["malformed"])`；刪除 `:411-412`。因 `qmetrics_ref` 要等 `_with_fields` 才有值，literal 內不可呼叫 `kind_of`。
  - 其後 `_permissions_of` 與 `job["kind"] == "quality"` 的 permissions 檢查（`:414`）讀到的是定案後的 kind，與現行相同。
- 依賴方向不變：`drift` → `drift_rules`，無新環。`drift.py:22` 的 import 以 `kind_of` 取代 `ENTRY_KIND`。

## 4. 可驗契約

- C-1：`kind_of("code-quality-report", None, False) == "code"`；`"task-quality-report"` → `"task"`（與 `qmetrics_ref`、`with_malformed` 無關）。
- C-2：`kind_of("quality", "<sha>", False) == "quality"`。
- C-2b：`kind_of("quality", "", False) == "quality"`（空字串算有鍵；main 實跑 `('quality', '', [])`）。另在 `tests/test_drift_kind172.py` 加整合案例：`extract_jobs` 對 `with: {qmetrics-ref: ""}` 的 `quality.yml` 入口得 `kind == "quality"`，讓 `_job_of` 與 `kind_of` 兩端都被鎖住。改壞驗證：把判準改成 truthiness（`not qmetrics_ref`）C-2b 與該整合案例必須轉紅（審查實測 main 上既有 `test_drift_quality165.py` 43 條不會轉紅，故需新測試）。
- C-3：`kind_of("quality", None, False) == "legacy"`。
- C-4：`kind_of("quality", None, True) == "quality"`（`with` 型別錯誤不疊 `legacy_entry`；對應 `drift.py:411` 的現行條件）。
- C-5：`kind_of(None, …) is None`；任何輸入的回傳值都在 `KINDS ∪ {None}`。
- C-6：行為不變：既有測試（含 `tests/test_drift_quality165.py`、`tests/test_drift.py`、`tests/test_drift_rules2b.py`、`tests/test_drift_review139p2a.py`）一字不改即通過；drift 輸出（schema 2）逐位元不變。
- C-7（L-1）：`src/` 與 `tests/` 不再有 `ENTRY_KIND` 符號（grep 為空）；`drift._job_of` 不含 `"legacy"` 字面。`docs/design-notes/141-legacy-entry.md:26,44,56,110` 與 `165-legacy-entry-drift.md:9,19,34,98` 的 `ENTRY_KIND` 是歷史敘述，不改。

測試策略：C-1…C-5（含 C-2b）為 `drift_rules.kind_of` 的純函式單測（新檔 `tests/test_drift_kind172.py`，無替身）；C-6 靠既有套件；C-7 以測試內 grep `src/` 與 `tests/` 實作（測試檔自身排除）。

## 5. PR 切分

單一 PR：`drift_rules.py`（函式、移除常數）、`drift.py`（import 與 `_job_of`）、新測試。改動小且互相耦合。

## 6. 風險與未驗

- 風險：repo 外有人 `from mcqreport.drift_rules import ENTRY_KIND`。`ENTRY_KIND` 未文件化、不在輸出；本設計把移除視為可接受（待 PM 決，見報告）。若要保守，可保留一版 `ENTRY_KIND` 並標 deprecated，但會留下兩個事實來源，不建議。
- 未驗：repo 外消費者（只 grep 了本 repo）；`tests/test_public_names.py` 是否把 `drift_rules` 名稱納入檢查（實作 PR 須跑）。
