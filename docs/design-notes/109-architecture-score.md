# #109 架構分數：內聚（聚合）＋耦合合成分數與改善流程設計

- 狀態：第一版，待非作者審查與 PM（`mycodequality-pm-w1`）核准。
- 範圍：純設計文件，**不含**實作程式碼、**不含**真實 repo 實算數據。
- 依據：`FATESAIKOU/MyCodeQuality#109`、`/home/worker/work/MyCodeQuality-team/ARCH-HANDOFF.md`、現行程式基線 `88a3752`（`qmetrics 0.9.0`、`REPO_SCHEMA_VERSION = 1`）。
- 核心原則：**100% 確定性靜態分析（stdlib `ast` only，無 LLM／無 AI）**、**Pin 版本可重現**、**向後相容（additive schema）**。

---

## 0. 決策摘要

| 項目 | 設計結論 |
|---|---|
| 1. 內聚指標 | 採用 **LCOM4（連通分量數）**，同時支援 **Class 層** 與 **Module 層**（純函式模組不會變盲區）。正規化內聚分 $C_{\text{unit}} = 1 - \frac{\text{LCOM4} - 1}{N - 1} \in [0, 1]$（$N \ge 2$）；$N < 2$ 時為 `null`。 |
| 2. 合成分數公式 | $\text{ArchitectureScore} \in [0, 100]$（越高越好，四捨五入至小數 2 位）：**內聚 40% ＋ 循環依賴 20% ＋ 扇出耦合 20% ＋ 認知複雜度護欄 20%**。 |
| 3. 版本釘選 | 固定常數 `score_formula_version = "arch-score-v1"`，搭配 `tool_version`、`qmetrics_ref`（commit SHA/tag）、`python_version`、`rev` 一起寫入報告與 `index.json`，確保跨週可重現。 |
| 4. 介面擴充 | `qmetrics repo --json` 維持 `REPO_SCHEMA_VERSION = 1`（additive），新增頂層 `arch_score` 物件（含 `score`、`components`、`weights`、`worst_modules`）。 |
| 5. 最差模組清單 | 每個模組計算確定性 `module_score`（0–100，越低越差）與 `reasons[]` 標籤，依 `(score ASC, in_cycle DESC, fan_out DESC, complex_functions DESC, path ASC)` 排序輸出 Top $N$（預設 5）。 |
| 6. 每週算分與開單 | 複用週一 `code-quality-report.yml` 產出各 repo 快照；中央彙總週表後，依確定性門檻（`score < 70`、週降幅 `>= 5`、或最差模組 `< 60`）開改善單交各 repo PM，並以單一 open 單節流防洗版。 |
| 7. 驗收規劃 | 實作完成後於至少兩個 repo（如 `FATESAIKOU/MyCodeQuality` 與另一目標 Python repo）實算分數與最差模組清單，並完成至少一張改善單驗證分數提升。 |

---

## 1. 現況與問題定位（基線 `88a3752`）

1. **`qmetrics repo`（`src/qmetrics/repo.py`）已有能力**：
   - 檔案／函式大小與重複：`long_files`（>1000 行）、`long_functions`（>50 行）、`deep_functions`（巢狀 $\ge 4$）、`ast_dup_functions`、`dup_windows`、`dup_lines`。
   - 認知複雜度（`src/qmetrics/cognitive.py`）：每個 scoring unit 計算認知複雜度，超過 `COMPLEX_THRESHOLD = 15` 計入 `complex_functions` 與 `findings[]`。
   - 模組／套件耦合（`src/qmetrics/imports.py`）：
     - 使用 Tarjan SCC 計算模組級循環依賴（`cycles`、`modules_in_cycles`、`findings` 中的 `import_cycle`）。
     - 計算跨套件耦合 `ca`、`ce` 與 `instability`（$I = \frac{C_e}{C_a + C_e}$）輸出於 `arch.packages[]`。
     - 內部已計算每個模組的 `adj`（出邊）與 `fan_in`（入邊），但僅彙整輸出 `max_fan_in` 與 `max_fan_out`。
2. **現況缺口**：
   - **無內聚指標**：無法辨識「職責過多、方法／函式彼此無關」的上帝類別或大雜燴模組。
   - **無合成分數**：缺乏單一可追蹤趨勢的架構健康分數，也無 `score_formula_version` 釘選機制。
   - **無模組級明細與最差模組清單**：`arch` 只有全域最大值與 package 層數據，無法直接定位「該修哪幾個 `.py` 模組」。
   - **無「依分數開改善單」流程**：現有 `.github/workflows/code-quality-report.yml` 標註為 *Report only*，沒有門檻觸發與 PM 派單閉環。

---

## 2. 內聚指標設計（LCOM4，確定性 AST）

### 2.1 為什麼選 LCOM4

- 傳統 LCOM1 / LCOM2 容易因「單一輔助方法」或「方法數膨脹」產生負值截斷或極端值；LCOM3 在含建構子或純存取器時容易失真。
- **LCOM4**（Hitz & Montazeri, 1995）將一個單元內的方法／函式視為無向圖節點，若兩個節點存取同一狀態（屬性／模組符號）或彼此直接呼叫則連邊；**無向圖的連通分量數 $k$** 即為 LCOM4：
  - $k = 1$：所有元件屬於同一職責團塊（高內聚）。
  - $k \ge 2$：可拆分為 $k$ 個互不相關的子群（低內聚）。
- Python 專案常同時存在 **OOP 類別** 與 **純函式模組**（例如 `qmetrics/metrics.py`、`mcqweekly/repos.py`），若只算 Class LCOM 會使大量模組變成 `null`。因此本設計同時定義 **Class 層 LCOM4** 與 **Module 層 LCOM4**。

### 2.2 Class 層 LCOM4 規則（`class_lcom4`）

對模組 AST 中每個 `ast.ClassDef`（不含巢狀於函式內的區域類別）：

1. **節點集合 $V_{\text{cls}}$**：
   - 納入直接定義在 `class` body 內的 `FunctionDef` / `AsyncFunctionDef`。
   - **排除**：
     - `__init__` 與 `__new__`（建構子通常初始化全部實例屬性，若納入會人為將不相關的方法黏成 $k=1$，掩蓋上帝類別）。
     - 其他 dunder 特殊方法（名稱符合 `__*__`，如 `__repr__`、`__eq__`、`__hash__`、`__len__`）。
     - 帶有 `@staticmethod` 或 `@classmethod` 裝飾器的方法（不綁定 `self` 實例狀態）。
   - `@property` 方法**納入**（通常存取 `self._x`，屬於實例狀態介面）。
   - 若 $|V_{\text{cls}}| < 2$，該類別 `lcom4 = null`、`cohesion = null`（不懲罰資料容器、單方法類別或策略介面）。
2. **無向邊集合 $E_{\text{cls}}$**：
   - 設該方法的第一個參數名稱為 `self_name`（通常為 `self`；若無參數則無 `self` 屬性）。
   - **共用實例屬性邊**：在方法 AST 內（不進入巢狀 `ClassDef`），收集所有 `ast.Attribute(value=ast.Name(id=self_name), attr=a)` 的 `a`（排除已知屬於 $V_{\text{cls}}$ 的方法呼叫本身，避免與呼叫邊重複計義但效果等價）。若兩方法共享至少一個屬性名 $a$，則連邊。
   - **方法互叫邊**：若方法 $u$ 內出現 `ast.Call` 且其 `func` 為 `ast.Attribute(value=ast.Name(id=self_name), attr=v)`，且 $v \in V_{\text{cls}}$（$v \ne u$），則連邊 $(u, v)$。
3. **計算**：使用 BFS / Union-Find 求 $(V_{\text{cls}}, E_{\text{cls}})$ 之連通分量數 $k \ge 1$。

### 2.3 Module 層 LCOM4 規則（`module_lcom4`）

對每個 `.py` 模組的頂層函式（針對非 OOP 模組或含大量頂層函式的模組）：

1. **節點集合 $V_{\text{mod}}$**：
   - 納入模組頂層 `FunctionDef` / `AsyncFunctionDef`（不進入 `ClassDef`）。
   - 若 $|V_{\text{mod}}| < 2$，該模組頂層 `module_lcom4 = null`（不懲罰單一入口檔、`__init__.py`、純設定檔）。
2. **模組自有符號集合 $S_{\text{mod}}$**：
   - 模組頂層定義的變數、常數與類別名稱：`Assign`、`AnnAssign`（取 `target` 為 `ast.Name` 者）、`ClassDef.name`。
   - **排除** `import` / `from ... import` 帶入的外部符號與 Python 內建名稱（共用 `import json` 或 `len` 不代表業務內聚）。
3. **無向邊集合 $E_{\text{mod}}$**：
   - **直接呼叫邊**：函式 $u$ 內出現 `ast.Call(func=ast.Name(id=v))` 且 $v \in V_{\text{mod}}$（$v \ne u$），連邊 $(u, v)$。
   - **共用模組符號邊**：收集函式 $u$ 內非區域參數/非區域賦值遮蔽的 `ast.Name` 讀取集合 $R(u) \cap S_{\text{mod}}$（註：若函式內有 `global x` 或直接讀取模組常數/類別 `x`，皆屬之）。若 $R(u) \cap R(v) \ne \emptyset$，連邊 $(u, v)$。
4. **計算**：求 $(V_{\text{mod}}, E_{\text{mod}})$ 之連通分量數 $k \ge 1$。

### 2.4 正規化內聚分與模組聚合

- **單元正規化內聚分**（$|V| \ge 2$）：
  $$C_{\text{unit}} = 1 - \frac{\text{LCOM4} - 1}{|V| - 1} \in [0.0, 1.0]$$
  - 理由：
    - $\text{LCOM4} = 1 \implies 1.0$（完全內聚）。
    - $\text{LCOM4} = |V|$（每個方法完全孤立）$\implies 0.0$（完全無內聚）。
    - 相較於 $1/\text{LCOM4}$，此公式在 $|V|$ 較大且僅分裂為 2 群時（例如 20 個方法分成 2 群，$C=0.947$ vs 2 個方法完全孤立，$C=0.0$）能更合理反映「分裂嚴重程度」。
- **模組層級聚合（`module_cohesion`）**：
  - 收集該模組所有可計算單元（各個 $|V_{\text{cls}}| \ge 2$ 的類別，以及 $|V_{\text{mod}}| \ge 2$ 的頂層函式群）。
  - 若無任何可計算單元：該模組 `cohesion = null`、`lcom4_max = null`。
  - 若有 $\ge 1$ 個可計算單元：以節點數 $|V_i|$ 加權平均：
    $$\text{module\_cohesion} = \frac{\sum_i |V_i| \cdot C_{\text{unit}, i}}{\sum_i |V_i|}$$
    並記錄 `lcom4_max = max(LCOM4_i)`。
- **Repo 層級內聚分 $C_{\text{score}}$**：
  - 對所有 `module_cohesion is not None` 的模組，以模組權重 $W_m = \sum_i |V_i|$（該模組可測內聚節點總數）加權平均後乘以 100：
    $$C_{\text{score}} = 100 \times \frac{\sum_{m \in M_{\text{coh}}} W_m \cdot \text{module\_cohesion}_m}{\sum_{m \in M_{\text{coh}}} W_m}$$
  - 若全 repo 沒有任何可測內聚單元（$M_{\text{coh}} = \emptyset$），則 `components.cohesion = null`。

---

## 3. 合成分數公式、權重與理由（`arch-score-v1`）

### 3.1 四個維度與權重

| 維度 | 鍵名 | 權重 | 公式（皆為 0–100，越高越好） | 設計理由 |
|---|---|---|---|---|
| 1. 內聚度 | `cohesion` | **40%** | $C_{\text{score}}$（見 §2.4） | #109 核心目標「高聚合（內聚）」；與耦合並列架構兩大支柱。 |
| 2. 無循環依賴 | `cycle` | **20%** | $100 \times \left(1 - \frac{\text{modules\_in\_cycles}}{\max(\text{modules}, 1)}\right)$ | 複用 `imports.py` Tarjan SCC；循環依賴是最致命的架構耦合缺陷，直接破壞分層與獨立測試。 |
| 3. 扇出耦合 | `coupling` | **20%** | $100 \times \left(1 - \frac{\text{high\_fan\_out\_modules}}{\max(\text{modules}, 1)}\right)$ 或平均正規化扇出（見 §3.2） | 量測模組對外部模組的過度依賴（神模組/耦合過密）。 |
| 4. 複雜度護欄 | `complexity` | **20%** | $100 \times \left(1 - \frac{\text{complex\_functions}}{\max(\text{cognitive\_units}, 1)}\right)$ | 複用 `cognitive.py`（門檻 `>15`）。防止「把所有邏輯塞進單一巨型函式」讓 `LCOM4=null`、`fan_out=0` 來刷高分數。 |

### 3.2 為什麼耦合分不用「平均 Instability $I$」直接扣分？

現行 `imports.py` 已計算 package 層的 $I = \frac{C_e}{C_a + C_e}$。但依據 Robert C. Martin 的穩定依賴原則（SDP），**高 $I$（接近 1.0）對 CLI 入口、應用程式層或葉節點模組而言是完全正常且健康的**；不健康的是：
1. **循環依賴**（由 `cycle` 維度 20% 嚴格懲罰）。
2. **單一模組扇出過高（High Fan-Out）**：一個模組直接 import 過多內部模組（預設門檻 `FAN_OUT_THRESHOLD = 8`，或超過內部模組總數的上限），代表職責集中、對變更高度脆弱。

因此 `coupling` 維度採用**連續平滑懲罰**（避免 0/1 門檻跳變）：
$$\text{Coupling}_{\text{score}} = 100 \times \frac{1}{|M|} \sum_{m \in M} \max\left(0,\ 1 - \frac{\max(0,\ \text{fan\_out}_m - F_{\text{ok}})}{F_{\text{cap}} - F_{\text{ok}}}\right)$$
其中固定常數（寫死於 `arch-score-v1`）：
- `FAN_OUT_OK = 4`（扇出 $\le 4$ 個內部模組不扣分，符合一般協調模組合理需求）。
- `FAN_OUT_CAP = 12`（扇出 $\ge 12$ 個內部模組時該模組耦合分降為 0）。
- 若 $|M| = 0$，視為 `100.0`（或 `applicable=false` 整體為 `null`）。

> 註：現有 `arch.packages[].instability` 仍保留原樣輸出，供人工架構師判讀分層方向（是否穩定套件反向依賴不穩定套件），不直接混入 `arch-score-v1` 扣分。

### 3.3 合成計算與缺值（`null`）處理

- **Fail-closed 守衛**：
  - 若 `applicable == false`（`src` 無 `.py` 檔案）或 `parse_failures` 非空：
    - `arch_score.score = null`
    - `components` 四欄皆 `null`
    - `worst_modules = []`
- **正常合成**：
  - 若 `components.cohesion` 有值：
    $$\text{score} = \text{round}\big(0.40 \cdot \text{cohesion} + 0.20 \cdot \text{cycle} + 0.20 \cdot \text{coupling} + 0.20 \cdot \text{complexity},\ 2\big)$$
  - 若 `components.cohesion` 為 `null`（全 repo 無任何 $\ge 2$ 方法/函式的類別或模組，例如極小型純腳本 repo），**不捏造 100 分**，改將其餘三個非 null 維度依原權重比例重新正規化（即各佔 $0.20 / 0.60 = 1/3$）：
    $$\text{score} = \text{round}\left(\frac{\text{cycle} + \text{coupling} + \text{complexity}}{3},\ 2\right)$$
  - 同理，若 `cognitive_units == 0` 導致 `complexity` 為 `null`，亦對非 null 維度依原權重比例重正規化。

### 3.4 版本釘選與可重現性（Pinning）

1. **公式版本常數**：`SCORE_FORMULA_VERSION = "arch-score-v1"` 定義於 `qmetrics` 套件內。任何權重、門檻（`FAN_OUT_OK`、`FAN_OUT_CAP`、`COMPLEX_THRESHOLD`）或 LCOM4 規則變更，**必須**遞增版本（如 `"arch-score-v2"`）。
2. **可重現四元組**：一份架構分數必須同時記錄 `(rev, qmetrics_ref, python_version, score_formula_version)`：
   - `rev`：目標 repo 完整 40 碼 commit SHA。
   - `qmetrics_ref`：CI caller workflow（`.github/workflows/code-quality-report.yml`）所 pin 的 `FATESAIKOU/MyCodeQuality` 完整 commit SHA 或 tag。
   - `python_version`：執行環境 Python minor version（`3.12`），因 stdlib `ast` 節點細節隨 Python 小版號固定。
   - `score_formula_version`：`"arch-score-v1"`。
3. **確定性保證**：所有字典鍵輸出 `sort_keys=True`，所有陣列（`worst_modules`、`reasons`、`warnings`）皆有明確 tie-breaker 排序，不使用任何隨機數、時間戳記或 LLM。

---

## 4. 最差模組清單與模組計分（`worst_modules`）

### 4.1 單一模組健康分 `module_score`（0–100，越低越差）

對 `imports.py` 識別出的每個內部模組 $m$（對應唯一 `.py` 檔案 `path`）：
- `m_cohesion`：若 `module_cohesion` 非 `null` 為 `100 * module_cohesion`，否則 `100.0`。
- `m_cycle`：`0.0` 若 `in_cycle == true`，否則 `100.0`。
- `m_coupling`：$100 \times \max\left(0,\ 1 - \frac{\max(0,\ \text{fan\_out}_m - 4)}{12 - 4}\right)$。
- `m_complexity`：若該模組含可計認知複雜度函式數 `cog_units_m > 0`，為 $100 \times (1 - \text{complex\_funcs}_m / \text{cog\_units}_m)$；否則 `100.0`。

$$\text{module\_score}_m = \text{round}\big(0.40 \cdot m_{\text{cohesion}} + 0.20 \cdot m_{\text{cycle}} + 0.20 \cdot m_{\text{coupling}} + 0.20 \cdot m_{\text{complexity}},\ 2\big)$$

### 4.2 原因標籤 `reasons[]`（排序輸出）

依下列固定條件產生（只列實際觸發的異常標籤）：
- `"in_cycle"`：`in_cycle == true`
- `"low_cohesion"`：`module_cohesion is not None and module_cohesion < 0.7`（或 `lcom4_max >= 2` 且 `module_cohesion < 0.7`）
- `"high_fan_out"`：`fan_out > 4`
- `"complex_functions"`：`complex_functions > 0`

### 4.3 排序與截斷

只有 `module_score < 100.0` 的模組才進入「最差模組候選」（若全 repo 皆 100.0 分，則 `worst_modules = []`）。候選模組依下列確定性鍵排序後取前 `top_n`（預設 `5`）：
1. `module_score` 升冪（分數越低越優先）
2. `in_cycle` 降冪（`True` 優先）
3. `fan_out` 降冪
4. `complex_functions` 降冪
5. `path` 升冪（字典序 tie-breaker）

---

## 5. 介面設計（CLI 與 JSON Schema）

### 5.1 `qmetrics repo` CLI 擴充

- 維持既有參數：`--repo`、`--rev`、`--src`、`--tests`、`--json`。
- 新增選填參數：`--top-modules N`（非負整數，預設 `5`，控制 `worst_modules` 輸出筆數；`0` 表示不輸出清單）。
- **純文字輸出（未帶 `--json`）**新增段落：
  ```text
  architecture_score: 78.45 (arch-score-v1; cohesion=82.50, cycle=100.00, coupling=62.50, complexity=65.00)
  worst_modules (top 5):
    54.00  src/pkg/god_module.py  [in_cycle, low_cohesion, high_fan_out]  lcom4=3 fan_out=9 complex=2
  ```
  若為 `null` 則顯示 `architecture_score: unknown (arch-score-v1)`。

### 5.2 `qmetrics repo --json` Schema（Additive，維持 `REPO_SCHEMA_VERSION = 1`）

在既有回傳 JSON 頂層新增 `arch_score` 鍵（不更動既有 `totals`、`counts`、`ratios`、`findings`、`arch` 之任何欄位與語意）：

```json
{
  "kind": "qmetrics-repo",
  "schema_version": 1,
  "tool_version": "0.10.0",
  "python_version": "3.12",
  "git_version": "2.43.0",
  "rev": "88a3752...",
  "arch_score": {
    "formula_version": "arch-score-v1",
    "score": 78.45,
    "components": {
      "cohesion": 82.5,
      "cycle": 100.0,
      "coupling": 62.5,
      "complexity": 65.0
    },
    "weights": {
      "cohesion": 0.4,
      "cycle": 0.2,
      "coupling": 0.2,
      "complexity": 0.2
    },
    "worst_modules": [
      {
        "module": "pkg.god_module",
        "path": "src/pkg/god_module.py",
        "score": 54.0,
        "cohesion": 0.4,
        "lcom4_max": 3,
        "in_cycle": true,
        "fan_in": 2,
        "fan_out": 9,
        "complex_functions": 2,
        "functions": 10,
        "reasons": ["complex_functions", "high_fan_out", "in_cycle", "low_cohesion"]
      }
    ]
  }
}
```

- `imports.analyze()` 需回傳內部 per-module 統計（`fan_in`、`fan_out`、`in_cycle`），供 `repo.py` 組合 `arch_score`；原有 `arch` 字典維持向後相容。

---

## 6. 每週算分與依分數開改善單流程

### 6.1 每週算分流程

1. **各 Repo 端（每週一 UTC 03:17）**：
   - 複用既有 `.github/workflows/quality-report.yml`（`cron: "17 3 * * 1"`）呼叫 `code-quality-report.yml@<pinned_sha>`。
   - 產出 `qmetrics-repo.json`（含 `arch_score`）與 `index.json`（含 `qmetrics_ref`、`python_version`、`rev`）作為 GitHub Actions artifact 保存。
2. **中央彙總端（`mcq-weekly` / PMO 週報排程）**：
   - 讀取 `repos.json`（沿用 `kind: "mcq-weekly-repos"`, `schema_version: 1`），拉取各 repo 最新一筆週報 `code` artifact 中的 `qmetrics-repo.json` 與 `index.json`。
   - 產出週報彙總表 `arch-weekly-summary.json` 與 Markdown 摘要：
     - 欄位：`repo`、`rev`、`qmetrics_ref`、`formula_version`、`score`、`delta_vs_prev_week`、`cohesion`、`cycle`、`coupling`、`complexity`、`worst_module`（Top 1 路徑與分數）。

### 6.2 依分數開改善單流程（交各 repo PM）

1. **確定性觸發門檻**（任一條件成立即觸發）：
   - **條件 A（整體過低）**：`arch_score.score < 70.0`
   - **條件 B（顯著退化）**：`arch_score.score - prev_week_score <= -5.0`
   - **條件 C（單一模組嚴重劣化）**：`worst_modules[0].score < 60.0`
   - 若 `arch_score.score is None`（例如 `parse_failures`），改開資料/語法修復單或通知異常，不當作分數退化。
2. **節流與去重（防止每週重複洗版）**：
   - 開單前查詢該 repo 是否已有帶 label `arch-improvement` 且狀態為 `open` 的 issue。
   - **若已有 open 單**：不開新單，改於該 issue 下方貼一則週報追蹤留言（附上本週最新分數與 `worst_modules` 變化）。
   - **若無 open 單**：自動開立新 issue，指派／標記交由該 repo PM 分派。
3. **改善單固定模板**：
   - 標題：`[ArchScore] 架構分數改善：<top_worst_module>（Repo 分數 <score>）`
   - 內文必含：
     - 可重現基線：`repo`、`rev`、`qmetrics_ref`、`python_version`、`formula_version`
     - 總分與四維分項（`cohesion`、`cycle`、`coupling`、`complexity`）
     - `worst_modules` Top 3 表格（模組路徑、分數、`lcom4_max`、`in_cycle`、`fan_out`、`complex_functions`、`reasons`）
     - **驗收條件**：重構 PR 合併後，於新 `rev` 使用相同 `qmetrics_ref` 與 `formula_version` 重跑 `qmetrics repo`，目標模組分數或 repo `arch_score.score` 須有可量化上升（且不新增 `import_cycle`）。

---

## 7. 實作切分與驗收計畫

### 7.1 建議 PR 切分（待設計核准後執行）

1. **PR-1（內聚指標）**：新增 `src/qmetrics/cohesion.py`（Class LCOM4 與 Module LCOM4），附完整合成單元測試（涵蓋 `__init__` 排除、`@staticmethod` 排除、多連通分量、純函式模組、單函式模組 `null` 邊界）。
2. **PR-2（合成分數與介面）**：新增 `src/qmetrics/arch_score.py`（`arch-score-v1` 公式與 `worst_modules`），整合至 `imports.py`、`repo.py`、`cli.py`，更新 `docs/periodic.md` 與黃金測試。
3. **PR-3（週報彙總與開單流程）**：於 `mcq-report` / `mcq-weekly`（或對應週報工具）補齊跨 repo `arch_score` 彙總與開單腳本／文件，並完成雙 repo 實算驗收。

### 7.2 驗收標準（對應 #109）

1. **雙 Repo 實算**：在至少兩個真實 repo（例如 `FATESAIKOU/MyCodeQuality` 本身與另一納入 `repos.json` 的 Python repo）執行 `qmetrics repo --json`，產出有效 `arch_score` 與 `worst_modules` 清單，且同 `(rev, qmetrics_ref, python_version)` 重跑兩次輸出位元組完全一致。
2. **改善閉環**：依實算結果對其中一個 repo 的最差模組開立改善單，完成重構 PR 後重跑 `qmetrics repo`，可觀測到分數改善。
