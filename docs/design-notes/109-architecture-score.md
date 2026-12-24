# #109 架構分數：內聚（聚合）＋耦合合成分數與改善流程設計（第六版）

- 狀態：第六版，已依維護者 2026-12-08 22:05 JST 核准指示修訂（定位為背景指標、週算分涵蓋所有可算 repo、不自動開單）；待確認。
- 範圍：純設計文件，**不含**實作程式碼、**不含**真實 repo 實算數據。
- 依據：`FATESAIKOU/MyCodeQuality#109`、內部交接檔（未公開）、現行程式基線 `88a3752`（`qmetrics 0.9.0`、`REPO_SCHEMA_VERSION = 1`）、`rev110-report.md`～`rev110d-report.md`、維護者 12-08 22:05 JST 指示。
- 核心原則：**100% 確定性靜態分析（stdlib `ast` only，無 LLM／無 AI）**、**Pin 版本可重現**、**向後相容（additive schema）**。

---

## 0. 決策摘要

| 項目 | 設計結論 |
|---|---|
| 1. 內聚指標 | 採用 **LCOM4（連通分量數）**，同時支援 **Class 層**（含 `@classmethod` 與 `@staticmethod` 工具類群組，排除純 DTO／存取器類別）與 **Module 層**（對齊 `metrics.funcs` 模組層級 def 範圍）。正規化內聚分 $C_{\text{unit}} = 1 - \frac{\text{LCOM4} - 1}{|V| - 1} \in [0, 1]$（$|V| \ge 2$）；$|V| < 2$ 時為 `null`。 |
| 2. 合成分數公式 | $\text{arch\_score.score} \in [0, 100]$（越高越健康，最終以 `Decimal` `ROUND_HALF_UP` 至小數 2 位）：**內聚 40% ＋ 循環依賴 20% ＋ 扇出耦合 20% ＋ 認知複雜度護欄 20%**；任何維度為 `null` 時對其餘非 `null` 維度依原權重比例重正規化，並將實際有效權重寫入 `weights`。 |
| 3. 版本釘選 | 固定常數 `SCORE_FORMULA_VERSION = "arch-score-v2"` 寫入 `qmetrics-repo.json`；搭配 `index.json`（格式不變）的 `qmetrics_ref`（強制 40 碼 commit SHA）、`python_version`、`rev` 共同構成可重現四元組。 |
| 4. 介面擴充 | `qmetrics repo --json` 維持 `REPO_SCHEMA_VERSION = 1`（additive），所有回傳分支（含 `src_failures` 早退與 `applicable=false`）皆新增頂層 `arch_score` 物件；文字摘要統一名為 `arch_score:`。 |
| 5. 最差模組清單 | 每個模組計算確定性 `score`（0–100，**越高越健康**）與字母序 `reasons[]`，以未四捨五入原始值過濾（`< 100.0`）並依 `(raw_score ASC, in_cycle DESC, fan_out DESC, complex_functions DESC, path ASC)` 排序輸出 Top $N$（預設 5）。 |
| 6. 每週算分與週報 | 複用週一 `quality-report.yml`（呼叫 reusable `code-quality-report.yml`）產出快照；週報涵蓋所有可算 Python repo（不能算者列原因、不當失敗）；僅在 `(qmetrics_ref, python_version, formula_version)` 完全相同時計算 `delta_vs_prev_week`。**不自動開單**，PR-3 併入 `mcq-report` 子指令輸出週報彙總與 `worst_modules` 供每期檢討；最低實算驗收為至少兩個真實 repo（`FATESAIKOU/MyCodeQuality` 與第二個團隊內 Python repo）。 |

---

## 1. 現況與問題定位（基線 `88a3752`）

1. **`qmetrics repo`（`src/qmetrics/repo.py`）已有能力**：
   - 檔案／函式大小與重複：`long_files`（>1000 行）、`long_functions`（>50 行）、`deep_functions`（巢狀 $\ge 4$）、`ast_dup_functions`、`dup_windows`、`dup_lines`。
   - 認知複雜度（`src/qmetrics/cognitive.py`）：每個 scoring unit 計算認知複雜度，由 `src/qmetrics/repo.py:7` 定義 `COMPLEX_THRESHOLD = 15` 判定 `complex_functions` 並計入 `findings[]`。
   - 模組／套件耦合（`src/qmetrics/imports.py`）：
     - 使用 Tarjan SCC 計算模組級循環依賴（`cycles`、`modules_in_cycles`、`findings` 中的 `import_cycle`）。
     - 計算跨套件耦合 `ca`、`ce` 與 `instability`（$I = \frac{C_e}{C_a + C_e}$）輸出於 `arch.packages[]`。
     - 內部已計算每個模組的 `adj`（出邊）與 `fan_in`（入邊），但僅彙整輸出 `max_fan_in` 與 `max_fan_out`。
2. **現況缺口**：
   - **無內聚指標**：無法辨識「職責過多、方法／函式彼此無關」的上帝類別或大雜燴模組。
   - **無合成分數**：缺乏單一可追蹤趨勢的架構健康分數，也無 `formula_version` 釘選機制。
   - **無模組級明細與最差模組清單**：`arch` 只有全域最大值與 package 層數據，無法直接定位「該修哪幾個 `.py` 模組」。
   - **無跨 repo 週報彙總**：現有 `.github/workflows/code-quality-report.yml` 標註為 *Report only*，僅產出單一 repo 快照，缺乏跨 repo 架構分數與最差模組週報彙總（本設計不自動開單，改供每期檢討人工引用，見 §6.2）。

---

## 2. 內聚指標設計（LCOM4，確定性 AST）

### 2.1 為什麼選 LCOM4

- 傳統 LCOM1 / LCOM2 容易因「單一輔助方法」或「方法數膨脹」產生負值截斷或極端值；LCOM3 在含建構子或純存取器時容易失真。
- **LCOM4**（Hitz & Montazeri, 1995）將一個單元內的方法／函式視為無向圖節點，若兩個節點存取同一狀態（屬性／模組符號）或彼此直接呼叫則連邊；**無向圖的連通分量數 $k$** 即為 LCOM4：
  - $k = 1$：所有元件屬於同一職責團塊（高內聚）。
  - $k \ge 2$：可拆分為 $k$ 個互不相關的子群（低內聚）。
- Python 專案同時存在 **OOP 類別**、**Static 工具類別** 與 **純函式模組**，因此本設計同時定義 **Class 層（含實例／類別方法與 Static 群組）** 與 **Module 層 LCOM4**。

### 2.2 Class 層 LCOM4 規則（`class_lcom4`，含 H1 與 M1 修正）

對模組 AST 中每個 `ast.ClassDef`（不進入函式內部的區域類別）：

#### A. 實例與類別方法單元（Instance / Class Methods）
1. **節點集合 $V_{\text{cls}}$**：
   - 納入直接定義在 `class` body 內的 `FunctionDef` / `AsyncFunctionDef`，包含 `@property` 與 `@classmethod`。
   - **排除**：
     - `__init__`、`__new__` 與 `__init_subclass__`（建構子通常初始化全部實例屬性，若納入會人為將不相關的業務方法黏成 $k=1$，掩蓋上帝類別）。
     - 其他 dunder 特殊方法（名稱符合 `__*__`，如 `__repr__`、`__eq__`、`__hash__`、`__len__`）。
     - `@staticmethod`（改由下方 B 節「Static 方法群組」處理，避免不綁定 `self`/`cls` 的工具方法永遠孤立卻又不致成為盲區）。
2. **純資料容器（DTO / 存取器類別）豁免規則（H1、N1、N3、中-1、低-1、低-4、低-5、nit-2 定案）**：
   - **單一屬性存取器（Accessor）定義**：方法屬於以下任一者，且其 body 內無任何語句層級的分支／迴圈控制流（無 `If`/`For`/`AsyncFor`/`While`/`Try`/`TryStar`/`Match`），不含 §9 裁決 2、4 禁止的節點與呼叫，僅對單一實例屬性（`self.<attr>`）做讀取、賦值或刪除。運算式層級的 `IfExp`、`BoolOp`、同步推導式與 `:=` 不算控制流（§9 裁決 4）：
     - 帶有 `@property`（或 `@<name>.setter` / `@<name>.deleter`）裝飾器；或
     - 方法名以 `get_` / `set_` 開頭。
   - **純建構工廠（Factory）定義（低-4、nit-2、v5 低-1 定案）**：`@classmethod` 或 `@staticmethod` 滿足其 body 內無分支／迴圈控制流（無 `If`/`For`/`AsyncFor`/`While`/`Try`/`Match`）、無 `ast.Global` / `ast.Nonlocal`、無對本類別其他方法或 `self` 的呼叫，且其最後（或唯一）陳述式為 `return cls(...)` 或 `return <ClassName>(...)`（允許於前序區域變數賦值或直接在 `return` 引數內呼叫標準函式解析，如 `data = json.loads(s); return ClassName(**data)` 或 `return ClassName(**json.loads(s))`）。
   - **判定集合（嚴格寫回 $V_{\text{cls}}$，中-1 定案）**：
     - 令 $V_{\text{inst}} = \{u \in V_{\text{cls}} \mid u \text{ 不帶 } \texttt{@classmethod}\}$（即 $V_{\text{cls}}$ 中所有實例方法與 `@property`，已天然排除 `__init__`、`__new__`、`__init_subclass__`、dunder 及 `@staticmethod`）。
     - 令 $V_{\text{factory}} = \{u \in V_{\text{cls}} \mid u \text{ 為純建構工廠}\}$。
     - **豁免條件**：若 $|V_{\text{inst}}| \ge 1$ 且 $V_{\text{inst}}$ 內**所有方法**皆為「單一屬性存取器」，且 $V_{\text{cls}} \setminus (V_{\text{inst}} \cup V_{\text{factory}}) = \emptyset$（即 $V_{\text{cls}}$ 中除了存取器與純建構工廠外無其他方法）：
       - **若 $|V_{\text{cls}}| \ge 2$ 且未豁免前 $\text{LCOM4} == 1$**（例如僅有 `get_value` / `set_value` 共享同一 `self._cache`，N3、低-1 定案）：保留 `lcom4 = 1`、`cohesion = 1.0`（不轉成 `null`，避免移出平均反而拉低所屬模組分數）。
       - **其餘情況**（包含 $|V_{\text{cls}}| < 2$，或未豁免前 $\text{LCOM4} > 1$，例如多個獨立屬性 getter ＋ 0～多個純建構工廠）：豁免為 **`lcom4 = null`、`cohesion = null`**（不懲罰 DTO，不拉低分數、不進入 `worst_modules`）。
   - **非 DTO 類別之工廠處理（低-5 明說）**：純建構工廠僅於上述 DTO 豁免判定時忽略；對於**非 DTO** 的一般類別（例如含業務方法與 `@classmethod from_cfg` 的 `Service`），所有 $V_{\text{cls}}$ 節點（含工廠）照常參與 LCOM4 計算（工廠視為獨立責任）。
   - **手算對照範例**：
     - `Point`（`__init__` ＋ 5 `@property`）：$V_{\text{inst}}$ 5 個存取器、$V_{\text{cls}} \setminus V_{\text{inst}} = \emptyset$、$|V_{\text{cls}}|=5, k=5 > 1$ → `null`（H1）。
     - `PointRow`（同 ＋ `@classmethod from_row`）：$V_{\text{inst}}$ 5 個存取器、$V_{\text{factory}} = \{\text{from\_row}\}$、$|V_{\text{cls}}|=6, k=6 > 1$ → `null`（N1）。
     - `Cache`（`get_value` ＋ `set_value` 共享 `_cache`）：$|V_{\text{cls}}|=2 \ge 2, k=1$ → 保留 `1.0`（N3、低-1）。
     - `Service`（3 個業務方法 ＋ `@classmethod from_cfg`）：非 DTO，$V_{\text{cls}}=4, k=2 \implies C = 1 - (2-1)/(4-1) = 0.67$（低-5）。
3. **一般類別連邊與計算（高-1 補回）**：
   - 若 $|V_{\text{cls}}| < 2$，該單元 `lcom4 = null`、`cohesion = null`。
   - 對每個方法 $u \in V_{\text{cls}}$，取其第一個參數名稱為 `recv_name`（實例方法通常為 `self`，`@classmethod` 通常為 `cls`；若無參數則無接收者屬性）。
   - **共用屬性邊**：在方法 $u$ 的 AST 內（不進入巢狀 `ClassDef`），收集所有 `ast.Attribute(value=ast.Name(id=recv_name), attr=a)` 的 `a`（含 `Load`／`Store`／`Del`，排除直接作為 `ast.Call.func` 呼叫的方法名稱，避免與呼叫邊語義重疊）。若兩方法共享至少一個屬性名 $a$，連邊 $(u, v)$。
   - **方法互叫邊**：若方法 $u$ 內出現 `ast.Call(func=ast.Attribute(value=ast.Name(id=recv_name), attr=v))` 且 $v \in V_{\text{cls}}$（$v \ne u$），連邊 $(u, v)$。
   - 求 $(V_{\text{cls}}, E_{\text{cls}})$ 之連通分量數 $k \ge 1$（本規則亦同時作為上述第 2 點 DTO 豁免判定時「未豁免前 LCOM4」之計算依據）。

#### B. Static 方法群組單元（M1、N1、低-2 定案）
- **背景**：若工具類別大量使用 `@staticmethod`，完全排除會使其成為盲區。
- **節點集合 $V_{\text{static}}$**：該 `ClassDef` body 內所有帶有 `@staticmethod` 的方法（**若該類別依 §2.2.A 符合 DTO 豁免條件且所有 `@staticmethod` 皆為純建構工廠，則僅將此靜態群組豁免為 `null`，不影響 §2.2.A 實例單元既已保留的 `1.0` 結果**，修正低-2）。若 $|V_{\text{static}}| < 2$，此群組不計（`null`）。
- **無向邊集合 $E_{\text{static}}$**：
  - **類別內互叫邊**：方法 $u$ 內呼叫 `<ClassName>.<v>(...)` 且 $v \in V_{\text{static}}$（$v \ne u$），連邊 $(u, v)$。
  - **共用類別／模組符號邊**：收集方法 $u$ 讀取該 `ClassDef` 頂層定義之類別常數／屬性（`<ClassName>.<attr>`）或模組自有符號 $R(u)$（見 §2.3），若兩方法共享任一符號，連邊。
- 求 $(V_{\text{static}}, E_{\text{static}})$ 之連通分量數 $k \ge 1$，作為該類別的獨立靜態內聚單元納入模組聚合。

### 2.3 Module 層 LCOM4 規則（`module_lcom4`，含 M7 定案）

1. **「模組頂層」範圍與節點集合 $V_{\text{mod}}$（M7 定案）**：
   - 對齊現行 `metrics.funcs` / `cognitive._units`（見 `tests/test_unit_keys.py`）：納入所有**不位於任何 `ClassDef` 或其他 `FunctionDef`/`AsyncFunctionDef` 內部**的函式定義（包含位於模組頂層任何複合陳述句如 `if`/`try`/`with`/`for`/`while`/`match` 內的 `def`）。
   - 若出現同名多個條件分支定義（如 `if X: def f` / `else: def f`），依 `metrics.funcs` 同樣以 `(name, k)` 區分節點身份。
   - 若 $|V_{\text{mod}}| < 2$，該模組頂層單元 `module_lcom4 = null`。
2. **模組自有符號集合 $S_{\text{mod}}$**：
   - 模組非類別／非函式作用域內定義的名稱：`Assign`、`AnnAssign`（目標為 `ast.Name`）、`ClassDef.name`。
   - **排除** `import` / `from ... import` 帶入的外部符號與 Python 內建名稱。
3. **無向邊集合 $E_{\text{mod}}$ 與 `R(u)` 嚴格 scoping 規則（M7、N2、N6 定案）**：
   - **直接呼叫邊（N6 定案）**：函式 $u$ 內（不跨越巢狀 `FunctionDef`/`AsyncFunctionDef`/`ClassDef`/`Lambda`）出現 `ast.Call(func=ast.Name(id=v))` 且 `(v, *)` 存在於 $V_{\text{mod}}$（且 $v$ 不在 $u$ 的區域遮蔽集合 $L(u)$ 內），則**連向 $V_{\text{mod}}$ 中所有同名節點 `(v, k)`**（`k = 0, 1, ...`；排除自環）。原因：靜態分析無法判定執行期分支，保守連向所有同名節點最確定且與順序無關。
   - **區域遮蔽集合 $L(u)$**：包含 $u$ 的所有參數（`posonlyargs`、`args`、`vararg`、`kwonlyargs`、`kwarg`），以及 $u$ body 內（**不跨越巢狀 `FunctionDef`/`AsyncFunctionDef`/`ClassDef`/`Lambda`**）所有綁定目標（`Assign`、`AnnAssign`、`AugAssign`、`For`/`AsyncFor` target、`With`/`AsyncWith` optional_vars、`ExceptHandler` name、`NamedExpr` target、comprehension target、`Import`/`ImportFrom` alias）。
     - 若名稱在 $u$ 內有 `ast.Global` 宣告，則**從 $L(u)$ 移除**（視為全域互動）。
     - 若名稱在 $u$ 內有 `ast.Nonlocal` 宣告，僅屬外層封閉函式作用域，**保留於 $L(u)$**（不視為模組級共用狀態）。
   - **符號讀取集合 $R(u)$（N2 對稱修正、低-3 說明）**：收集 $u$ body 內（**同樣不跨越巢狀 `FunctionDef`/`AsyncFunctionDef`/`ClassDef`/`Lambda`**）所有 `ast.Name`（`ctx` 為 `ast.Load`；若名稱在 `ast.Global` 宣告中，則 `ast.Store` 與 `ast.Del` 亦納入）且名稱 $\notin L(u)$ 的集合，與 $S_{\text{mod}}$ 取交集：$R(u) = \text{Names}(u) \setminus L(u) \cap S_{\text{mod}}$。（取捨說明：巢狀 `def`/`lambda` 內部的讀取不歸屬外層函式，closure 讀取模組狀態屬於已知 false negative，列為後續 scope-aware 解析之改進項。）
   - 若 $R(u) \cap R(v) \ne \emptyset$，連邊 $(u, v)$。
4. 求 $(V_{\text{mod}}, E_{\text{mod}})$ 之連通分量數 $k \ge 1$。

### 2.4 正規化內聚分與確定性聚合（含 M7 精度規則）

- **單元正規化內聚分**（$|V| \ge 2$）：
  $$C_{\text{unit}} = 1 - \frac{\text{LCOM4} - 1}{|V| - 1} \in [0.0, 1.0]$$
- **模組層級聚合（`module_cohesion`，中-2 定案）**：
  - 收集該模組所有 **`cohesion is not None`（非 `null`）** 的可計算單元（包含 §2.2.A 保留 `1.0` 之成對存取器類別、非 DTO 類別實例單元、未豁免之靜態單元、以及 $|V_{\text{mod}}| \ge 2$ 的頂層函式單元），按 AST 出現行號升冪排列。
  - 若無任何 `cohesion is not None` 之可計算單元（例如純 `__init__.py` re-export 檔、全部單元皆豁免為 `null` 的純 DTO 檔、單函式檔）：該模組 `module_cohesion = null`、`lcom4_max = null`。
  - 否則依單元排序逐一累加：
    $$\text{module\_cohesion} = \frac{\sum_i |V_i| \cdot C_{\text{unit}, i}}{\sum_i |V_i|}, \quad \text{lcom4\_max} = \max_i(\text{LCOM4}_i)$$
  - *手算驗證（N3 / 中-2）*：`Cache`（`get_value`/`set_value` 保留 `cohesion = 1.0`, $|V|=2$）與 2 個不相關頂層函式（`cohesion = 0.0`, $|V|=2$）同模組時，兩單元皆非 `null`，聚合為 $(2 \times 1.0 + 2 \times 0.0) / (2 + 2) = 0.50$。
- **Repo 層級內聚分 $C_{\text{score}}$（0–100 尺度）**：
  - 對所有 `module_cohesion is not None` 的模組 $M_{\text{coh}}$，依 `path` 升冪排列並以 $W_m = \sum_i |V_i|$ 加權累加：
    $$C_{\text{score}} = 100 \times \frac{\sum_{m \in M_{\text{coh}}} W_m \cdot \text{module\_cohesion}_m}{\sum_{m \in M_{\text{coh}}} W_m}$$
  - 若 $M_{\text{coh}} = \emptyset$，則 `components.cohesion = null`。
- **數值精度與進位（M7、N5、中-3 定案）**：所有中間運算以雙精度浮點（依固定排序鍵累加）保持完整精度；輸出 JSON 欄位時使用 Python `decimal.Decimal` 的 `ROUND_HALF_UP` 進位（不使用 `round()` 的 banker's rounding）：
  - `arch_score.raw_score` 與 `worst_modules[].raw_score` **保留原始未進位浮點數**（供下游門檻精確比較）；
  - `arch_score.weights` 欄位進位至**小數 4 位**（`Decimal("0.0001")`）；
  - 其餘所有分數、分項與 `worst_modules` 數值欄位進位至**小數 2 位**（`Decimal("0.01")`）。

---

## 3. 合成分數公式、權重與理由（`arch-score-v2`）

### 3.1 四個維度與權重（H2 定案：單一 Normative 公式）

| 維度 | 鍵名 | 名義權重 | 單一 Normative 公式（皆為 0–100，越高越健康） | 設計理由 |
|---|---|---|---|---|
| 1. 內聚度 | `cohesion` | **40%** | $C_{\text{score}}$（見 §2.4）；若無可測內聚單元則為 `null`。 | #109 核心目標「高聚合（內聚）」；與耦合並列架構兩大支柱。 |
| 2. 無循環依賴 | `cycle` | **20%** | $100 \times \left(1 - \frac{\text{modules\_in\_cycles}}{\text{modules}}\right)$（僅於 $\text{modules} > 0$ 時計算）。 | 複用 `imports.py` Tarjan SCC；循環依賴是最致命的架構耦合缺陷，直接破壞分層與獨立測試。 |
| 3. 扇出耦合 | `coupling` | **20%** | $100 \times \frac{1}{|M|} \sum_{m \in M} \max\left(0,\ 1 - \frac{\max(0,\ \text{fan\_out}_m - 4)}{12 - 4}\right)$（依 `path` 升冪累加；`FAN_OUT_OK = 4`、`FAN_OUT_CAP = 12`）。 | 連續平滑懲罰過度依賴外部模組的「神模組」（God Module）。 |
| 4. 複雜度護欄 | `complexity` | **20%** | 若 `cognitive_units > 0`：$100 \times \left(1 - \frac{\text{complex\_functions}}{\text{cognitive\_units}}\right)$；若 `cognitive_units == 0` 則為 `null`。 | 複用 `cognitive.py` 與 `repo.py` `COMPLEX_THRESHOLD = 15`。防止把所有邏輯塞進單一巨型函式來刷高內聚與低耦合分數。 |

### 3.2 為什麼耦合分不用「平均 Instability $I$」直接扣分？

現行 `imports.py` 已計算 package 層的 $I = \frac{C_e}{C_a + C_e}$。依據 Robert C. Martin 的穩定依賴原則（SDP），**高 $I$（接近 1.0）對 CLI 入口、應用程式層或葉節點模組而言是完全正常且健康的**；不健康的是「循環依賴」與「單一模組對外扇出過高」。因此 `coupling` 採用連續平滑扇出懲罰（`FAN_OUT_OK = 4` 不扣分、`FAN_OUT_CAP = 12` 降為 0），而 `arch.packages[].instability` 仍保留原樣輸出供人工判讀。

**關於 `modules` 分母包含 `__init__.py`（M4 說明）**：沿用 `imports.py` 的 `arch.modules` 作為分母，以確保 `modules_in_cycles / modules` 與既有 `arch` 欄位口徑一致；而純 re-export / 空 `__init__.py` 在內聚維度自然為 `null`，不會稀釋或拉高 `cohesion`。

### 3.3 Fail-closed 守衛與一般化 `null` 重正規化（H2、M3、M8、L4 定案）

1. **Fail-closed 條件（以下任一成立時，`arch_score.raw_score = null`、`arch_score.score = null`、`components` 全 `null`、`weights` 全 `0.0`、`worst_modules = []`）**：
   - `applicable == false`（`src` 無 `.py` 檔案）。
   - `src_failures` 非空（即 `src` 存在 AST 解析失敗檔案，對齊 `repo.py:53-71` 的早退條件；**僅 `tests_failures` 發生時不阻斷 `arch_score` 計算**，修正 M8）。
   - `arch.modules == 0`（例如 `--src .` 僅含一個無模組名的 root `__init__.py`，修正 L4）。
2. **一般化重正規化公式（M3 定案）**：
   - 令名義權重為 $w_{\text{nom}} = \{\text{cohesion}: 0.40,\ \text{cycle}: 0.20,\ \text{coupling}: 0.20,\ \text{complexity}: 0.20\}$。
   - 令 $D_{\text{valid}} = \{d \mid \text{raw\_components}[d] \ne \text{null}\}$。
   - 若 $D_{\text{valid}} = \emptyset$，回傳 `raw_score = null`、`score = null`、`weights` 全 `0.0`。
   - 否則 $W_{\text{sum}} = \sum_{d \in D_{\text{valid}}} w_{\text{nom}}[d]$，每個維度的實際有效權重為：
     $$w_{\text{eff}}[d] = \begin{cases} \frac{w_{\text{nom}}[d]}{W_{\text{sum}}}, & d \in D_{\text{valid}} \\ 0.0, & d \notin D_{\text{valid}} \end{cases}$$
   - 合成總分（`raw_score` 保留未四捨五入原始值，`score` 以 `ROUND_HALF_UP` 進位至 2 位）：
     $$\text{raw\_score} = \sum_{d \in D_{\text{valid}}} w_{\text{eff}}[d] \cdot \text{raw\_components}[d], \quad \text{score} = \text{round\_half\_up}(\text{raw\_score},\ 2)$$
   - JSON 中的 `weights` 輸出實際套用的有效權重（四捨五入至小數 4 位），確保消費端可驗證 `sum(weights[d] * components[d]) ≈ score`。

### 3.4 版本釘選與欄位落點（L2 定案）

1. **公式版本常數**：`SCORE_FORMULA_VERSION = "arch-score-v2"` 定義於 `qmetrics` 套件（`v1`→`v2`：§9 裁決 4）。任何權重、門檻（`FAN_OUT_OK`、`FAN_OUT_CAP`、`COMPLEX_THRESHOLD`）或 LCOM4 規則變更，**必須**遞增版本（如 `"arch-score-v3"`）。
2. **可重現四元組與檔案落點（不改動 `index.json` schema）**：
   - **`qmetrics-repo.json` 記錄**：`rev`、`python_version`、`tool_version`、`arch_score.formula_version`。
   - **`index.json` 記錄**（沿用 `src/mcqreport/index.py` 現有格式，不增刪欄位）：`qmetrics_ref`、`python_version`、`rev`。
   - **可重現性稽核要件**：正式比對與每週算分時，`qmetrics_ref` **必須為完整 40 碼 commit SHA**（不可使用可移動的 git tag）。

---

## 4. 最差模組清單與模組計分（`worst_modules`）

### 4.1 單一模組健康分（0–100，越高越健康，修正 M2、L1、L3）

對 `imports.py` 識別出的每個內部模組 $m$（對應唯一 `.py` 檔案 `path`）：
- `m_cohesion`：若 `module_cohesion` 非 `null` 為 `100.0 * module_cohesion`，否則 `100.0`（不懲罰無可測單元模組）。
- `m_cycle`：`0.0` 若 `in_cycle == true`，否則 `100.0`。
- `m_coupling`：$100.0 \times \max\left(0,\ 1 - \frac{\max(0,\ \text{fan\_out}_m - 4)}{12 - 4}\right)$。
- `m_complexity`：若該模組的認知計分單元數 `cog_units_m > 0`，為 $100.0 \times (1 - \text{complex\_functions}_m / \text{cog\_units}_m)$；否則 `100.0`。

以未進位原始值合成：
$$\text{raw\_score}_m = 0.40 \cdot m_{\text{cohesion}} + 0.20 \cdot m_{\text{cycle}} + 0.20 \cdot m_{\text{coupling}} + 0.20 \cdot m_{\text{complexity}}$$
輸出欄位 `raw_score = raw_score_m`（保留原始浮點精度）與 `score = round_half_up(raw_score_m, 2)`，與頂層 `arch_score.score` 同方向（**0–100，越高越健康**）。

### 4.2 原因標籤 `reasons[]`（字母升冪排序，L1 定案）

依下列固定條件產生後，按**字母升冪排序**：
- `"complex_functions"`：`complex_functions > 0`
- `"high_fan_out"`：`fan_out > 4`
- `"in_cycle"`：`in_cycle == true`
- `"low_cohesion"`：`module_cohesion is not None and module_cohesion < 0.7`

### 4.3 過濾、排序與截斷（L3 定案）

- **過濾**：使用未四捨五入的 `raw_score_m < 100.0` 進入候選（避免 `99.996` 進位成 `100.00` 後漏掉）。
- **排序鍵**：
  1. `raw_score` 升冪（越不健康排越前）
  2. `in_cycle` 降冪（`True` 優先）
  3. `fan_out` 降冪
  4. `complex_functions` 降冪
  5. `path` 升冪（最終 tie-breaker）
- 取前 `top_n`（預設 `5`）輸出。

---

## 5. 介面設計（CLI 與 JSON Schema）

### 5.1 `qmetrics repo` CLI 擴充（L4 統一名稱）

- 維持既有參數：`--repo`、`--rev`、`--src`、`--tests`、`--json`。
- 新增選填參數：`--top-modules N`（非負整數，預設 `5`；`0` 表示 `worst_modules` 輸出空陣列 `[]`）。
- **純文字輸出（未帶 `--json`）**統一名為 `arch_score:`：
  ```text
  arch_score: 78.50 (arch-score-v2; cohesion=82.50, cycle=100.00, coupling=62.50, complexity=65.00)
  worst_modules (top 5):
    39.50  src/pkg/god_module.py  [complex_functions, high_fan_out, in_cycle, low_cohesion]  lcom4=3 fan_out=9 complex=2
  ```
  若 `score` 為 `null`，顯示 `arch_score: unknown (arch-score-v2)`。

### 5.2 `qmetrics repo --json` Schema（Additive，維持 `REPO_SCHEMA_VERSION = 1`）

在**所有**回傳分支（含 `applicable=false` 與 `src_failures` 早退，修正 M8）新增頂層 `arch_score` 鍵。

以下範例數值皆依 §3.3 與 §4.1 算式精確驗算（M2 修正）：
- 頂層算式：`0.40 * 82.5 + 0.20 * 100.0 + 0.20 * 62.5 + 0.20 * 65.0 = 33.0 + 20.0 + 12.5 + 13.0 = 78.50`
- 模組算式（`cohesion = 40.0`、`in_cycle = true`、`fan_out = 9` → `m_coupling = 37.5`、`functions = 10` 中 `cog_units_m = 10` 且 `complex_functions = 2` → `m_complexity = 80.0`）：
  `0.40 * 40.0 + 0.20 * 0.0 + 0.20 * 37.5 + 0.20 * 80.0 = 16.0 + 0.0 + 7.5 + 16.0 = 39.50`

```json
{
  "kind": "qmetrics-repo",
  "schema_version": 1,
  "tool_version": "0.10.0",
  "python_version": "3.12",
  "git_version": "2.43.0",
  "rev": "88a3752...",
  "arch_score": {
    "formula_version": "arch-score-v2",
    "raw_score": 78.5,
    "score": 78.5,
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
        "raw_score": 39.5,
        "score": 39.5,
        "cohesion": 40.0,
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

- 欄位定義（L1 補齊）：`functions` 為該模組於 `metrics.funcs(tree)` 的函式總數；`cohesion` 為 `0.0–100.0`（或 `null`）；`worst_modules` 元素依 `sort_keys=True` 序列化。

---

## 6. 每週算分與每期檢討流程

### 6.1 每週算分與涵蓋範圍（M5 修正＋12-08 範圍擴大）

1. **涵蓋範圍（所有可算 repo）**：
   - 週算分與週報彙總**盡量涵蓋所有可算的 repo**：凡具備 Python 原始碼且 `qmetrics` 可執行的 repo 一律納入計算（不再只以兩個 repo 為目標）。
   - 若個別 repo 無法算出分數（例如無 Python 原始碼 `not_applicable`、尚無對應 `code` artifact `missing_artifact`、或發生 `src_failures`），於週報中明確列出該 repo 之具體原因並標記 `score = null`，**不當成整體週報失敗**。
2. **各 Repo 端（每週一 UTC 03:17）**：
   - 複用既有 `.github/workflows/quality-report.yml`（`cron: "17 3 * * 1"`）呼叫 `code-quality-report.yml@<40-char-sha>`，產出 `qmetrics-repo.json` 與 `index.json` artifact。
3. **中央彙總端週報選取規則（M5 定案）**：
   - 週期窗口採用 **ISO 週**（UTC 週一 `00:00:00Z` 至下週一 `00:00:00Z`，左閉右開）。
   - 同一 repo 同一 ISO 週若有多筆 `code` artifact，依 `(committed_at DESC, artifact_created_at DESC, artifact_name ASC)` 取第一筆為該週代表。
   - **`delta_vs_prev_week` 計算守衛**：僅當 §10.4.1 所列三個條件全部成立時才相減（`ROUND_HALF_UP` 至 2 位）並標記 `delta_status = "comparable"`：(1) 本週與緊鄰前一 ISO 週皆存在有效 `score`（非 `null`）且兩週 `provenance` 皆非 `null`；(2) 兩週的 `(qmetrics_ref, python_version, formula_version)` 完全相同；(3) 兩週的 `qmetrics_ref` 皆為完整 40 碼小寫 hex SHA。否則 `delta_vs_prev_week = null`，並依情境標記 `delta_status` 為 `"not_comparable"` 或 `"missing_prev_week"`。

### 6.2 不自動開單的決定與每期檢討流程

- **決定（不自動開單）**：本設計**不實作自動開單**、不設自動開單門檻與節流機制、不使用自動開單標籤，亦不需任何跨 repo `issues: write` 憑證或 GitHub App（原跨 repo 憑證問題隨之消除）。
- **理由**：架構分數的修正屬於每一期要檢討的 issue；應在每期檢討中觀察到開發成本變高或速度下降時，再由人工決定開單修正，避免僅憑靜態分數自動開單產生噪音。
- **每期檢討引用方式**：PR-3 僅負責產出跨 repo 週報彙總與各 repo `worst_modules` 清單，供每期檢討會議與各 repo PM 人工引用追蹤。

---

## 7. 與任務品質計算（成本控制線）的關係

- **定位**：架構分數屬於**任務品質的背景指標**，不直接驅動開單。
- **並列呈現**：在每週報表中，架構分數與 `worst_modules` 清單會與任務品質報表（如 `taskquality`／`mcq-report` 週表之每票 CI／成本欄）**並列呈現**，供每期檢討時對照「分數低的模組或 repo 是否對應任務成本變高、開發速度下降」；讓團隊與 PM 有意識到即可，**不在程式或資料層新增耦合**。
- **明確不做什麼**：
  1. **不合併進任務品質分數**：`taskquality` 與 `mcq-report` 既有的任務品質計算公式完全不納入 `arch_score`。
  2. **不改動既有 schema 欄位**：不修改任務品質報告、週表或 `index.json` 的任何既有欄位與語意。
  3. **不自動觸發開單或阻塞流程**：不以 `arch_score` 自動開立改善單，亦不作為 PR 或工單的自動阻塞閘門。

> **#156 部分推翻（加註）**：第 1 點「不在資料層新增耦合」與第 2 點「不改動週表既有欄位」，對 `mcq-weekly-table` 的一處已不成立：#156 PR-3 起，週表（`mcq-report table --arch-delta`）新增選填鍵 `code_quality`（內含架構品質的 Δ）與頂層 `formula`，只在給旗標時出現；既有欄位與語意不變。`mcq-weekly arch-weekly`（全體架構週報）的輸出仍獨立。第 3 點（不自動開單）不變。見 `docs/design-notes/156-task-score-arch.md` §6。

---

## 8. 實作切分與驗收計畫

### 8.1 建議 PR 切分（待設計核准後執行）

1. **PR-1（內聚指標）**：新增 `src/qmetrics/cohesion.py`（Class LCOM4 含 DTO 豁免、`@classmethod`、`@staticmethod` 群組，及 Module LCOM4），附合成單元測試。
2. **PR-2（合成分數與介面）**：新增 `src/qmetrics/arch_score.py`（`arch-score-v1` 公式與 `worst_modules`），整合至 `imports.py`、`repo.py`、`cli.py`，更新 `docs/periodic.md` 與黃金測試。
3. **PR-3（週報彙總與 `worst_modules`）**：併入 `mcq-report` 子指令（例如 `mcq-report arch-weekly`），產出所有可算 repo 的週報彙總（分數、`delta_vs_prev_week`、`worst_modules`，無法算者列原因不當失敗），供每期檢討引用；**不含**自動開單與跨 repo 憑證設定。

### 8.2 驗收標準

1. **週報實算與最低雙 Repo 門檻**：
   - 週報可對所有可算的 Python repo 實算出分數與 `worst_modules` 清單（不能算的 repo 列出原因、不當成失敗）。
   - 最低驗收門檻為至少兩個真實 repo 完成實算與驗證：**`FATESAIKOU/MyCodeQuality`** 與第二個團隊內 Python repo（由 PM 於實作驗收時指名，不寫入公開文件）。
2. **檢討對照與分數變化可見性**：
   - 週報可清楚列出各 repo 分數、`delta_vs_prev_week` 與 `worst_modules`；人工依每期檢討開立之改善完成後，其分數變化可從週報前後週對照中看出（PR-3 CI 層以 synthetic 前後週 fixture 驗證分數與 `worst_modules` 變化可見）。

---

## 9. 裁決紀錄（PR-1／PR-2 實作審查遺留議題）

本節針對 PR-1（`cohesion.py`）與 PR-2（`arch_score.py`）實作審查遺留的三項設計細節進行架構裁決。公式權重與其他規則維持不變。

### 裁決 1：Class body 複合陳述句內的 `def`（PR-1 審查低-3）

- **問題**：`class` body 複合陳述句內（例如 `if X:`、`try:` 底下）定義的 `def` 是否計入 Class LCOM4 節點？現行實作依 §2.2.A.1「直接定義在 `class` body 內」不計入。
- **選擇**：**維持現狀（不計入）**。維持 §2.2.A.1 規則，僅納入直接定義在 `class` body 內的 `FunctionDef` / `AsyncFunctionDef`；複合陳述句內的 `def` 不計入 $V_{\text{cls}}$ 與 $V_{\text{static}}$。
- **理由**：
  1. 類別內的條件式方法定義（如版本相容性分支 `if ...: def foo` / `else: def foo`）通常代表同一邏輯方法在不同環境下的替代實作；若比照模組層納入所有分支節點，會人為膨脹 $|V_{\text{cls}}|$ 並產生重複或孤立節點，扭曲 LCOM4 計算。
  2. 維持直接定義於 `class` body 的規則與 §2.2.A.1 設計字面完全一致，亦無需在類別層引入 `(name, k)` 節點身分複雜度。
- **對現有實作與測試的影響**：
  - `src/qmetrics/cohesion.py`：**無需修改**（現行 `analyze_class` 僅遍歷 `cls_node.body` 直接子節點，已符合裁決）。
  - `src/qmetrics/arch_score.py`：**無需修改**。
  - 測試與後續單：**不需要**開立 PR-1 後續修正單（若日後補防迴歸測試，可於 `tests/test_cohesion.py` 補單一案例確認 `if X:` 內 `def` 不計入即可）。

### 裁決 2：單一屬性存取器（DTO 豁免）setter 右值限制（PR-1 審查 N-1）

- **原樣引用（PR-1 複審報告 #115 發現 2、3、4）**：
  > ### 2. warning｜N-1 規則的「不呼叫本類別方法」範圍未定義，會導致結果分歧（null vs 0.67）
  > - 位置：裁決 2（「不呼叫本類別方法」）；`cohesion.py:157-171`（`_collect_receiver_attrs_and_calls` 只認 `<recv>.method(...)`）。
  > - 建議：裁決明寫「右值與方法體內不得出現 `<ClassName>.<attr>(...)` 或 `<recv>.<attr>(...)` 呼叫」，並補一個 `Box` 型的測試。
  >
  > ### 3. warning｜N-1 規則未定義 `await`／`yield`／增量賦值，會分歧
  > - 位置：裁決 2 的「無控制流」列舉（沿用 §2.2.A.2 的 `If/For/AsyncFor/While/Try/Match`）；`cohesion.py:186-230` 的 `AugAssign` 落入 `else: return False`。
  > - 建議：裁決明列 `Await`、`Yield`、`YieldFrom` 與 `AugAssign` 的處理，三者各給一句結論。
  >
  > ### 4. nit｜反射讀取 `self` 不會被「右值不引用接收者」擋下
  > - 位置：裁決 2 的「右值表達式不引用接收者」檢查（子樹內找 `ast.Name(id=recv)`）。
  > - 影響：裁決 2 的理由之一是「防止 setter 讀取其他實例屬性」，但透過 `vars()`／`locals()`／`getattr` 仍可讀到整個實例狀態。風險低，只要裁決把「字面引用」的範圍說清楚即可。
- **問題**：現行 `_is_single_attr_accessor` 對 `Assign`／`AnnAssign` 的右值僅限 `ast.Name | ast.Constant`，導致 `self._x = value.strip()`、`self._x = int(v)` 等合法 setter 所屬類別被判成非 DTO；同時需明確界定「不呼叫本類別方法」的呼叫形式與 `await`／`yield`／`AugAssign` 等語法邊界。
- **選擇**：**放寬 setter 右值限制並寫死邊界規則**。針對 `Assign`／`AnnAssign` 形式的 setter，取消「右值僅限 `ast.Name | ast.Constant`」的限制，放寬為同時滿足以下條件：
  1. **無控制流與非同步／產生器暫停**：方法體內不含 `If`、`For`、`AsyncFor`、`While`、`Try`、`Match`，且不包含 `ast.Await`、`ast.Yield`、`ast.YieldFrom` 與 `ast.Lambda`。
  2. **不呼叫本類別方法（寫死範圍）**：方法體與右值內不得出現以下任一呼叫：
     - `self.<m>(...)`（或第一參數 `recv_name` 之 `<recv_name>.<m>(...)`）：**算（禁止）**，無論 `<m>` 是否為 $V_{\text{cls}}$ 成員。
     - `<ClassName>.<m>(...)`（以當前 `ast.ClassDef.name` 直接呼叫同類別之 `@staticmethod`／`@classmethod`／方法，如 `Box.norm(v)`）：**算（禁止）**。
     - 外部／參數／內建函式／自由名稱呼叫（如 `v.strip()`、`int(v)`，以及在實例存取器內出現的 `cls.<m>(...)`）：**不算本類別方法呼叫（允許）**。因實例存取器（`v_inst`）的第一參數為實例接收者 `self`（`recv_name`），`cls` 在其中並非類別接收者而是未定義之自由／外部名稱（`@classmethod` 已於 `v_cls`／`v_factory` 分流，不會進入 `_is_single_attr_accessor`），故不另設 `cls` 特例。
     - `super`、`__class__` 與非同步推導式：見裁決 4（禁止）。
  3. **單一屬性目標且右值不字面引用接收者**：僅允許單一目標 `Assign`（`len(targets) == 1`）或 `AnnAssign`，目標須為 `self.<attr>`（`ast.Attribute(value=ast.Name(id=recv_name))`），且右值 AST 子樹內不含 `ast.Name(id=recv_name)`（此為靜態字面 AST 檢查，不追蹤 `vars()`／`locals()` 等執行期反射）。
  4. **getter（`Return`）維持不變**：僅接受裸 `self.<attr>`，確保 computed getter（如 `return self._a + 1`）仍被拒絕。
- **語法逐項判定表（延伸 §2.2 的控制流列舉）**：
  - `await`（`ast.Await`，如 `self._x = await load(v)`）：**非 setter** — `await` 會暫停協程執行並引入非同步控制流轉移，違反無控制流與同步資料存取器語義。
  - `yield` / `yield from`（`ast.Yield` / `ast.YieldFrom`，如 `self._x = yield v`）：**非 setter** — 會將函式轉變為 generator（未迭代即不生效）並引入控制流暫停／恢復。
  - `AugAssign`（`ast.AugAssign`，如 `self._x += v`）：**非 setter** — 同時讀取並修改 `self._x`，屬於狀態累積運算而非純賦值，維持現行拒絕。
  - 鏈式賦值（多目標 `ast.Assign`，如 `self._x = self._y = v`）：**非 setter** — §2.2.A.2 僅允許寫入單一實例屬性，`len(stmt.targets) != 1` 維持拒絕。
  - 解構賦值（如 `self._x, self._y = v` 或 `(self._x,) = v`）：**非 setter** — 目標為 `Tuple`／`List` 而非單一 `self.<attr>`，不符合單一屬性目標檢查。
  - `lambda`（`ast.Lambda`，如 `self._x = lambda y: y + 1`）：**非 setter** — 定義延遲執行的匿名函式（且可能閉包捕捉狀態），不視為純資料 setter。
  - 右值字面引用 `self`（如 `self._x = self._y` 或 `self._x = f(self)`）：**非 setter** — 右值 AST 子樹含 `ast.Name(id=recv_name)`，可能讀取其他實例屬性或暴露接收者。
  - 反射讀取 `self`（如 `self._x = vars()["self"]`）：**靜態檢查已知邊界（不追蹤反射）** — 本規則採靜態 AST 字面引用檢查（子樹不含 `ast.Name(id=recv_name)`），維持確定性且不實作執行期反射追蹤。
- **可手算範例（DTO 判定結果）**：
  1. **`Box`（呼叫 `Box.norm(v)` → 非 DTO，`0.67`）**：含 `@staticmethod def norm(v): return v.strip()`（歸入 $V_{\text{static}}$，$|V_{\text{static}}|=1 < 2$ → 靜態群組 `null`），以及 `set_a(self, v): self._a = Box.norm(v)`、`get_a`、`set_b(self, v): self._b = v`、`get_b`。因 `set_a` 呼叫 `<ClassName>.norm(v)` 屬呼叫本類別方法，判為非存取器；$V_{\text{cls}}=4$、連通分量 $k=2$（`{set_a, get_a}` 與 `{set_b, get_b}`）→ $C = 1 - (2-1)/(4-1) = \mathbf{0.67}$。
  2. **`PointNorm`（呼叫外部 `v.strip()` 與 `int(v)` → DTO 豁免，`null`）**：`set_a(self, v): self._a = v.strip()`、`get_a`、`set_b(self, v): self._b = int(v)`、`get_b`。無控制流、未呼叫本類別方法、右值無 `self`；$V_{\text{inst}} = V_{\text{cls}}$（4 個皆為存取器），$k=2 > 1$ → 符合 DTO 豁免，**`lcom4 = null, cohesion = null`**。
  3. **`SelfCallBox`（呼叫 `self._clean(v)` → 非 DTO，`0.67`）**：`_clean(self, v): return v.strip()`、`set_a(self, v): self._a = self._clean(v)`、`get_a`、`get_b`。`set_a` 呼叫 `self._clean(v)` 且右值含 `self`，`_clean` 亦非存取器；$V_{\text{cls}}=4$、連通分量 $k=2$（`{set_a, _clean, get_a}` 與 `{get_b}`）→ $C = 1 - (2-1)/(4-1) = \mathbf{0.67}$。
- **理由**：
  1. §2.2.A.2 的設計目的為「不懲罰純資料 DTO」，放寬非接收者、無控制流的輕量正規化（如 `value.strip()`、`int(v)`）可避免合法 DTO 被誤判，同時拒絕 `Await`／`Yield`／`YieldFrom`／`AugAssign`／`Lambda` 等帶有控制流或副作用之語法。
  2. 將 `self.<m>()` 與 `<ClassName>.<m>()` 一律納為「呼叫本類別方法」，可確保實例方法若依賴同類別靜態／類別輔助方法時，與字面規則一致地計入內聚計算，不因呼叫語法差異產生 `null` 與 `0.67` 分歧；同時 `cls` 在實例存取器內不具類別接收者語義，視為外部名稱處理，避免與 `<recv_name>.<m>()` 偵測路徑矛盾。
- **對現有實作與測試的影響**：
  - **需要開立 PR-1 後續修正單**。
  - `src/qmetrics/cohesion.py`：修改 `_is_single_attr_accessor`（及相關輔助檢查），改為：(a) 拒絕含 `ast.Await`、`ast.Yield`、`ast.YieldFrom`、`ast.Lambda` 之存取器；(b) 拒絕體內出現 `self.<m>()` 或 `<ClassName>.<m>()` 呼叫；(c) 將 `Assign`（`len(targets) == 1`）／`AnnAssign` 對 `stmt.value` 的 `isinstance(..., (ast.Name, ast.Constant))` 檢查，改為檢查 `stmt.value` AST 子樹內不含 `ast.Name(id=recv_name)`。
  - `src/qmetrics/arch_score.py`：**無需修改**。
  - `tests/test_cohesion.py`：新增正例測試（`self._x = value.strip()`、`self._x = int(v)` 豁免為 `null`）與反例測試（`Box.norm(v)` 應為 `0.67`、`await`／`yield`／`self._x += v`／`lambda`／`self._x = self._y` 均不得豁免），並確認既有 computed getter 拒絕測試維持通過。

### 裁決 3：Repo 層內聚聚合重複實作（PR-2 審查低-6）

- **原樣引用（PR-2 審查報告低-6）**：
  > ### 低-6　repo 層內聚聚合與 PR-1 的 `cohesion.aggregate_repo_cohesion` 重複實作
  > `arch_score.py:88-100` 自己寫了一次 §2.4 的加權平均；`cohesion.py:653-663` 已經有 `aggregate_repo_cohesion`，現在只剩 `tests/test_cohesion.py:279` 在用（等於 PR-1 的 helper 在本 PR 變成只有測試在呼叫）。公式目前等價（我逐行比對過），但兩份會漂移。**交架構師**：請決定 canonical 是哪一份（建議 `arch_score` 改用 helper，或刪掉 helper 並把測試移到 `arch_score` 上），我不替 PM 選。
- **原樣引用（複審報告 #115 發現 1）**：
  > ### 1. warning｜裁決 3 宣稱「輸出完全等價」不成立（會讓 `raw_score` 位元不同）
  > - 位置：`docs/design-notes/109-architecture-score.md`（裁決 3「輸出完全等價」）；`src/qmetrics/cohesion.py:659-663`（`aggregate_repo_cohesion` 用 `sum(...)`）；`src/qmetrics/arch_score.py:151-160`（現行內聯 `+=`）。
  > - 證據：照裁決 3 的做法，把 `compute_arch_score` 的內聯迴圈換成 `aggregate_repo_cohesion(...)`。我用與 `arch_score.py` 內聯迴圈逐行相同的寫法，對 20000 組隨機輸入（路徑排序、約 25% 為 `null`、權重 1–40）與 `aggregate_repo_cohesion` 比對 `repr()`：**3361 / 20000 不同**（只差最後一個 ULP，例如 `87.33314710146169` vs `87.33314710146168`）。
  > - 原因（已單獨驗證）：CPython 3.12.3 的內建 `sum()` 對浮點數使用補償加總；逐項 `+=` 則不補償。同樣的 20000 組中，「逐項 `+=`」與「`sum()`」本身就有 5934 組不同。
- **選擇**：**以 `cohesion.aggregate_repo_cohesion` 搭配 `math.fsum` 為唯一 canonical 實作**。`src/qmetrics/cohesion.py` 的 `aggregate_repo_cohesion` 將 `weighted_sum` 改用 `math.fsum(...)` 累加；`src/qmetrics/arch_score.py` 移除內聯 `+=` 迴圈，改為直接呼叫 `cohesion.aggregate_repo_cohesion`。
- **理由**：
  1. **跨版本確定性精度**：Python 標準庫 `math.fsum` 保證全精度補償加總（不依賴 CPython 3.12+ 才啟用的 `sum()` 浮點補償，亦不受逐項 `+=` 誤差累積影響），可讓 repo 層聚合在任何支援的 Python 版本下位元一致。
  2. **職責分層與消除重複**：§2.4 的 repo 層內聚加權平均集中於 `cohesion.py`，`arch_score.py` 僅專注於四維度合成分數、重正規化與 `worst_modules` 組裝，消除兩份實作漂移風險。
- **`raw_score` 差異範圍、§4.3 影響與實算驗證（不再宣稱「輸出完全等價」）**：
  - **差異範圍**：將 `arch_score.py` 現行內聯 `+=` 切換為 `math.fsum`（或 `sum()`）後，因浮點累加補償差異，`raw_cohesion` 與 `arch_score.raw_score` 允許 **1 至數個 ULP（約 $10^{-14}$ 量級）** 的末位浮點差異，不得宣稱與舊有 `+=` 實作「位元完全等價」。
  - **是否影響 §4.3 過濾與五鍵排序**：**完全不影響**。§4.3 的過濾（`raw_score_m < 100.0`）與五鍵排序皆作用於**單一模組**的 `worst_modules[].raw_score`，與 repo 層級 `raw_cohesion`／`arch_score.raw_score` 無關。
  - **既有黃金測試與本 repo 實算對照**：
    - 於本 repo（`d33e34b`）實測 `cohesion.py`：`sum()` 得 `85.96252687334704`、`math.fsum` 得 `85.96252687334704`（兩者相等），現行內聯 `+=` 得 `85.96252687334706`（差 1 ULP）。
    - 本 repo `qmetrics repo --json` 實算：`arch_score.raw_score` 為 `90.03506849558532`、進位 `score` 為 **`90.04`**（`components.cohesion` 為 **`85.96`**）；單獨切換為 `math.fsum` 不改變 `score`（仍 **`90.04`**）。#116 同時放寬 setter（裁決 2）後，本 repo 實算由 main 的 **`90.04`**（`components.cohesion` **`85.96`**）變為 **`90.12`**（`components.cohesion` **`86.11`**），為放寬 setter 所致的預期變動。
    - `tests/test_arch_score.py` 既有黃金測試（2 模組手算 `raw_score == 39.5` 與 `< 100.0` 過濾）亦不受影響。
- **對現有實作與測試的影響**：
  - **需要開立 PR-2 後續修正單**。
  - `src/qmetrics/cohesion.py`：於 `aggregate_repo_cohesion` 將 `weighted_sum` 改用 `math.fsum(m.weight * m.module_cohesion for _, m in computable if m.module_cohesion is not None)`。
  - `src/qmetrics/arch_score.py`：於 `compute_arch_score` 中匯入並呼叫 `cohesion.aggregate_repo_cohesion([(m["path"], cohesion_by_path[m["path"]]) for m in sorted_modules])` 取得 `raw_cohesion`，移除內聯計算 `coh_weighted_sum`／`coh_total_weight` 的迴圈。
  - `tests/test_cohesion.py`、`tests/test_arch_score.py`：維持既有測試（修正後應全部通過），並可補單一 ULP／排序不變測試確認與 `aggregate_repo_cohesion` 一致。

---

### 裁決 4：運算式層級分支、`super`、`__class__` 與非同步推導式（#118）

- **不禁止**：`IfExp`、`BoolOp`、同步的 list／set／dict／generator 推導式、`NamedExpr`。右值已禁止引用接收者與呼叫本類別方法，這些運算式不引入方法間共用狀態。同步推導式與 `:=` 無控制流；複雜度只計 `IfExp`（R9）與 `BoolOp`（R11），推導式不計分。
- **禁止 `super`**：存取器 body 內任何 `ast.Name(id="super")`（含 `super().<m>()`、`super().<attr>` 與別名 `(s := super)()`）。`super()` 隱含傳入接收者。
- **禁止 `__class__`**：存取器 body 內任何 `ast.Name(id="__class__")`，與 `<ClassName>.<m>()` 一致處理。
- **禁止非同步推導式**：任一 `ast.comprehension.is_async` 為真；理由同 `await`（暫停協程）。
- 以上只影響存取器判定：不新增 LCOM4 邊，純工廠規則不變。
- **已知界線**（靜態字面檢查，以下仍可取得豁免）：以類別名引用方法但不直接呼叫（如 `list(map(C.norm, v))`）；以父類名呼叫（如 `Base.norm(v)`）；`builtins.super()`；`vars()`／`locals()`／`getattr` 反射。語句層級的 `if` 使方法失去存取器資格，三元運算式不會。名為 `super` 的參數被引用時同樣被拒（字面檢查）。
- 本裁決使公式版本升為 `arch-score-v2`（§3.4）。

## 10. PR-3 週報彙總（`mcq-report arch-weekly`）介面設計

本節定義 PR-3 的 CLI 介面、資料輸入來源、選取規則、輸出 schema、Markdown 並列呈現、模組切分、錯誤處理、契約與測試／驗收計畫。`mcqreport` 維持 **stdlib only**、**不連網**、**不讀系統時鐘**、**不匯入 `qmetrics` 或 `taskquality`**。

### 10.1 現況盤點與資料流定位（為什麼不直接由 `mcq-report` 呼叫 `gh`）

- 現行 `src/mcqweekly/collect.py` 僅收集 **任務品質 artifact**（`mcq-task--...`），**尚未**收集 `code` artifact（`mcq-code--...` 與內含的 `qmetrics-repo.json`）。
- 依 `mcq-report` 架構邊界（對齊 `mcq-report table` 與 `docs/periodic.md` §5），`mcq-report` 不直接連網或呼叫 `gh`；資料進入路徑切分為兩層：
  1. **PR-3 本體（`mcq-report arch-weekly`，純離線計算）**：從本地已下載／解壓的 code artifact 目錄（含 `artifacts.json` 清單與各子目錄內的 `index.json`、`qmetrics-repo.json`）讀取資料並產出週報。
  2. **外部收集層（短期由排程／驗證腳本下載，中期由 `mcqweekly` 後續單整合）**：由呼叫端透過 `gh` 下載 `mcq-code--...` artifact、記錄 `committed_at`／`artifact_created_at`／`artifact_name` 至 `artifacts.json` 後交給 `mcq-report arch-weekly`。（`mcqweekly` 新增 `collect-code` 屬後續獨立擴充單，不阻塞 PR-3。）

### 10.2 子指令名稱與 CLI 參數

```text
mcq-report arch-weekly \
  --repos <repos.json> \
  --week <YYYY-Www> \
  --artifacts <dir> \
  --out <arch-weekly.json> \
  [--prev <prev-arch-weekly.json>] \
  [--md <arch-weekly.md>] \
  [--task-table <mcq-weekly-table.json>]
```

| 參數 | 必填 | 說明與設計理由 |
|---|---|---|
| `--repos` | 是 | `mcq-weekly-repos`（`schema_version: 1`）JSON 檔，定義週報應涵蓋的 repo 全集，使無 artifact 的 repo 可明確標記 `missing_artifact` 而非靜默消失。 |
| `--week` | 是 | 目標 ISO 週（`YYYY-Www`，如 `2026-W49`）。由 `datetime.date.fromisocalendar` 轉為 UTC 週一 `00:00:00Z` 至下週一 `00:00:00Z`（左閉右開）。**不提供預設值、不讀系統時鐘**，因此不需要 `--now`。 |
| `--artifacts` | 是 | 已解壓 code artifact 的本地目錄（含 `artifacts.json` manifest 與各 artifact 子目錄）。 |
| `--out` | 是 | 輸出 `mcq-arch-weekly` JSON 檔案路徑（`render_json` 確定性序列化）。 |
| `--prev` | 否 | 上一 ISO 週的 `mcq-arch-weekly` JSON 檔。若提供，須驗證其 `window.iso_week` 為 `--week` 的緊鄰前一 ISO 週；若省略，則嘗試從 `--artifacts` 依相同選取規則解析前一 ISO 週。 |
| `--md` | 否 | 輸出人可讀的 Markdown 週報（含各 repo 分數表與 `worst_modules` 清單）。 |
| `--task-table` | 否 | 選填的同週 `mcq-weekly-table` JSON（`schema_version` 1 或 2）。**唯讀不寫回**，僅於 `--md` 輸出時與架構分數週報**並列呈現**（見 §10.4.3）。 |

### 10.3 輸入目錄佈局、Repo 清單與同週多筆選取規則

#### 10.3.1 Repo 清單來源（`--repos`）
- 採用與 `mcqweekly/repos.py` 相同之 `mcq-weekly-repos` `schema_version: 1` 格式：`{"kind": "mcq-weekly-repos", "schema_version": 1, "repos": ["OWNER/REPO", ...]}`。
- 驗證每個項目符合 `OWNER/REPO`（`names.split_repo`）、不可為空清單、不可有大小寫無關重複（違者 exit 2 `bad_repos`）；`mcqreport` 內自行實作此驗證，不跨套件 import `mcqweekly`（見 §10.5.1）。

#### 10.3.2 輸入目錄佈局（`--artifacts`）
- 因 `index.json`（§3.4）刻意不含時間戳與 artifact 名稱，`<artifacts_dir>` 須提供 `artifacts.json`（`kind: "mcq-code-artifacts"`, `schema_version: 1`）記載 metadata，各筆指向對應子目錄：
  ```text
  <artifacts_dir>/
    artifacts.json
    <artifact_dir_1>/
      index.json          # mcq-report-index (report="code")
      qmetrics-repo.json  # qmetrics repo --json 輸出
    <artifact_dir_2>/
      ...
  ```
- `artifacts.json` 每筆 entry 欄位：
  - `repo`（非空 `OWNER/REPO` 字串，須符合 `names.split_repo`，如 `"acme/widgets"`）
  - `artifact_name`（非空字串，如 `"mcq-code--acme.widgets--repo--20261201--1234567"`）
  - `committed_at`（嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`）
  - `artifact_created_at`（嚴格 UTC `YYYY-MM-DDTHH:MM:SSZ`）
  - `path`（相對於 `<artifacts_dir>` 的安全相對路徑；禁止絕對路徑、`..` 與 symlink）

#### 10.3.3 窗口歸屬與同 repo 同週多筆選取（§6.1 第 3 點）
1. **Manifest 全檢範圍**：讀取 `artifacts.json` 時，先對**所有** entry 進行格式（欄位存在與型別、`repo` 為合法 `OWNER/REPO`、`committed_at`/`artifact_created_at` 嚴格 UTC 格式）與 `path` 安全性檢查（拒絕絕對路徑、`..` 與 symlink）；任一 entry 違規即 exit 2 `bad_manifest`。以 `entry["repo"]`（大小寫無關）與 `committed_at` 篩選：窗外或不在 `--repos` 清單內的 entry **只做到此層檢查**，不讀取也不驗證其 `index.json` 與 `qmetrics-repo.json` 的 `sha256`。
2. **窗口歸屬**：以 `committed_at`（對齊 `docs/periodic.md` §4，code artifact 日期取 committer date）判斷是否落入目標 ISO 週 `[from, to)`。
3. **排序取一**：對落入目標窗口且 `entry["repo"]` 在 `--repos` 清單內的候選（大小寫無關），依 §6.1 第 3 點排序為每個 `(repo, week)` 取第一筆代表：
   `(committed_at DESC, artifact_created_at DESC, artifact_name ASC)`
4. **先選後驗與 `index.json` 交叉核對**：選出代表後，讀取 `<path>/index.json` 確認 `kind == "mcq-report-index"`、`schema_version == 1`、`report == "code"`，並確認 `index.json` 的 `repo` 與 `entry["repo"]` 一致（大小寫無關；若不一致則 exit 2 `bad_manifest`）；接著驗證 `index.json` 的 `files[]` 中 `qmetrics-repo.json` 之 `sha256` 與內容。若代表之 `index.json`（除 `repo` 不一致外）或 `qmetrics-repo.json` 缺漏／損壞，該 repo 直接記為 `invalid_artifact`（`score = null`），**不靜默退回較舊 commit**。

### 10.4 輸出設計：JSON Schema、Markdown 呈現與任務品質週表並列

#### 10.4.1 `mcq-arch-weekly` JSON Schema（`schema_version: 1`）

```json
{
  "kind": "mcq-arch-weekly",
  "schema_version": 1,
  "tool_version": "0.10.0",
  "window": {
    "iso_week": "2026-W49",
    "from": "2026-11-30T00:00:00Z",
    "to": "2026-12-07T00:00:00Z"
  },
  "repos": [
    {
      "repo": "acme/widgets",
      "status": "ok",
      "null_reason": null,
      "score": 78.5,
      "raw_score": 78.5,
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
      "worst_modules": [],
      "provenance": {
        "qmetrics_ref": "1111111111111111111111111111111111111111",
        "python_version": "3.12",
        "formula_version": "arch-score-v2",
        "rev": "abcdef1234567890abcdef1234567890abcdef12",
        "committed_at": "2026-12-01T02:10:00Z",
        "artifact_name": "mcq-code--acme.widgets--repo--20261201--abcdef1"
      },
      "prev_week_score": 75.2,
      "delta_vs_prev_week": 3.3,
      "delta_status": "comparable",
      "delta_reason": []
    }
  ],
  "summary": {
    "total_repos": 1,
    "scored_repos": 1,
    "null_repos": 0,
    "null_by_reason": {
      "invalid_artifact": 0,
      "missing_artifact": 0,
      "no_modules": 0,
      "not_applicable": 0,
      "src_failures": 0
    },
    "comparable_deltas": 1,
    "mean_score": 78.5,
    "min_score": 78.5,
    "max_score": 78.5,
    "incomplete": false
  }
}
```

- **`repos[]` 排序**：依 `repo.lower()` 升冪排列。
- **`status` 與 `null_reason` 定義**：
  - `"ok"`（`null_reason: null`）：成功取得非 `null` 之 `arch_score.score`。
  - `"missing_artifact"`：本週無該 repo 之 `code` artifact。
  - `"not_applicable"`：`qmetrics-repo.json` 中 `applicable == false`。
  - `"src_failures"`：`qmetrics-repo.json` 中 `parse_failures` 含 `scope == "src"` 失敗。
  - `"no_modules"`：`applicable == true` 且無 `src_failures`，但 `arch_score.score` 為 `null`（例如 `arch.modules == 0` 或所有維度皆 `null`）。
  - `"invalid_artifact"`：選中之 `index.json`／`qmetrics-repo.json` 缺漏、JSON 毀損、`sha256` 不符或必要欄位型別錯誤。
- **非 `ok` 列的欄位規則**（`weights` 統一為 `null`，不沿用 `qmetrics` `null_result()` 的 `0.0`）：

| `status` | `null_reason` | `score` / `raw_score` | `components` | `weights` | `worst_modules` | `provenance` | `prev_week_score` |
|---|---|---|---|---|---|---|---|
| `"ok"` | `null` | `float`（四捨五入至 2 位） | 四維度物件 | 四維度權重物件 | 模組清單（可為 `[]`） | 完整來源物件（6 欄） | 前週有效 `score`（`float`）或 `null` |
| `"no_modules"` | `"no_modules"` | `null` | `null` | `null` | `[]` | 完整來源物件（`index.json`、`qmetrics-repo.json`、`artifacts.json` 已驗證者） | 同上 |
| `"not_applicable"` | `"not_applicable"` | `null` | `null` | `null` | `[]` | 完整來源物件（`index.json`、`qmetrics-repo.json`、`artifacts.json` 已驗證者） | 同上 |
| `"src_failures"` | `"src_failures"` | `null` | `null` | `null` | `[]` | 完整來源物件（`index.json`、`qmetrics-repo.json`、`artifacts.json` 已驗證者） | 同上 |
| `"missing_artifact"` | `"missing_artifact"` | `null` | `null` | `null` | `[]` | `null` | 同上 |
| `"invalid_artifact"` | `"invalid_artifact"` | `null` | `null` | `null` | `[]` | `null`（代表 artifact 驗證失敗，不採信其來源） | 同上 |

- **數值表示與進位規則**：
  - JSON 內所有分數、差值與統計數值（`score`、`raw_score`、`components.*`、`delta_vs_prev_week`、`prev_week_score`、`mean_score`、`min_score`、`max_score`）一律以 `Decimal` 運算、`ROUND_HALF_UP` 至小數 2 位後轉為 `float(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))`（因 `render_json` 使用 `json.dumps(..., allow_nan=False)`，不接受 `Decimal`），以 `float` 經 `json.dumps` 輸出（如 `78.5`、`3.3`，整數值為 `100.0` 形式）。
  - `mean_score`：以 `Decimal` 精確加總所有 `status == "ok"` repo 之 `score` 後除以 `Decimal(scored_repos)`，以 `ROUND_HALF_UP` 進位至小數 2 位再轉 `float(...)`；`scored_repos == 0` 時為 `null`。
- **`delta_vs_prev_week` 計算守衛（§6.1 第 3 點）**：
  - `delta_status == "comparable"` 僅在以下條件**全部成立**時觸發：
    1. 本週與緊鄰前一 ISO 週皆有有效 `score`（非 `null`）且兩週 `provenance` 皆非 `null`；
    2. 兩週的 `(qmetrics_ref, python_version, formula_version)` 完全相同；
    3. 兩週的 `qmetrics_ref` 皆為完整 40 碼小寫 hex SHA（§3.4）。
  - 計算使用 `Decimal(str(curr_score)) - Decimal(str(prev_score))` 並以 `ROUND_HALF_UP` 進位至小數 2 位，再轉 `float(...)`（避免浮點尾差）。
  - **守衛優先序**：
    1. 先檢查本週 `score`：若本週 `score` 為 `null`（即 `status != "ok"`），一律判定 `delta_vs_prev_week = null`、`delta_status = "not_comparable"`、`delta_reason` 包含 `"curr_score_null"`；前週 `missing_artifact` 一律視為「無前週紀錄」（不論來源是 `--prev` 或 `--artifacts` 自動解析，故不列 `prev_score_null`），其餘前週若存在且 `prev_row.score == null` 或 `prev_row.provenance == null`，亦同時包含 `"prev_score_null"`，不再判定為 `missing_prev_week`。
    2. 本週 `score` 非 `null` 時，若無緊鄰前一 ISO 週紀錄（無 `--prev` 且 `--artifacts` 無前週該 repo 紀錄，或前週該 repo 為 `missing_artifact`）→ `delta_vs_prev_week = null`、`delta_status = "missing_prev_week"`、`delta_reason = []`。
    3. 當 `prev_row` 存在但 `prev_row.provenance` 為 `null`（即前週為 `invalid_artifact`；前週 `missing_artifact` 一律視為無前週紀錄：本週 `null` 時依第 1 點不列 `prev_score_null`，本週非 `null` 時依第 2 點走 `missing_prev_week`）→ 不對 `prev_row.provenance` 取欄位，直接判定 `delta_vs_prev_week = null`、`delta_status = "not_comparable"`、`delta_reason = ["prev_score_null"]`。
    4. 其餘不可比情況（`prev_row.score` 為 `null`、三元組不同、或非 40 碼 SHA）→ `delta_vs_prev_week = null`、`delta_status = "not_comparable"`，並於 `delta_reason` 列出具體原因（如 `qmetrics_ref_differs`、`python_version_differs`、`formula_version_differs`、`non_40char_qmetrics_ref`、`prev_score_null`）。
- **`summary` 欄位定義**：
  - `total_repos`：`repos[]` 總筆數（等於 `--repos` 清單去重後數量）。
  - `scored_repos`：`repos[]` 中 `status == "ok"` 的筆數。
    （v2 見 #174：`scored_repos` → `scored_rows`，`null_repos` → `null_rows`，以列計；`total_repos` 改為 distinct repo 數。）
  - `null_repos`：`repos[]` 中 `status != "ok"`（`score == null`）的筆數（滿足 `total_repos == scored_repos + null_repos`）。
  - `null_by_reason`：五種 `null_reason`（`invalid_artifact`、`missing_artifact`、`no_modules`、`not_applicable`、`src_failures`）各自對應的 `repos[]` 筆數統計，五鍵一律輸出（無該類原因時為 `0`）。
  - `comparable_deltas`：`repos[]` 中 `delta_status == "comparable"` 的筆數。
  - `mean_score`：所有 `status == "ok"` repo 之 `score` 的算術平均（定義同上段）；`scored_repos == 0` 時為 `null`。
  - `min_score`：所有 `status == "ok"` repo 之 `score` 最小值（2 位小數 `float`）；`scored_repos == 0` 時為 `null`。
  - `max_score`：所有 `status == "ok"` repo 之 `score` 最大值（2 位小數 `float`）；`scored_repos == 0` 時為 `null`。
  - `incomplete`：`null_repos > 0` 時為 `true`，否則為 `false`。

#### 10.4.2 Markdown 呈現（`render_md`）
1. **標題與摘要**：ISO 週與 UTC 窗口、可算／總 repo 數、平均分／最低分／最高分（所有數值於 Markdown 一律以 `:.2f` 固定輸出 2 位小數，如 `78.50`）。
2. **跨 Repo 架構分數總表**：每 repo 一列（`Repo | 分數 | 週變化 | 狀態／說明 | 內聚 | 無循環 | 扇出 | 複雜度 | formula / qmetrics_ref`）；`null` 值顯示 `—`，分數與 `delta_vs_prev_week` 皆固定 2 位小數且 `delta_vs_prev_week` 帶正負號（如 `+3.30`、`-1.20`），不可比或缺失於「狀態／說明」欄標示原因。
3. **最差模組清單（`worst_modules`）**：依 repo 順序展開各 `status == "ok"` repo 之 `worst_modules`（`score`、`path`、`reasons`、`lcom4_max`、`fan_out`、`complex_functions`）；若為空則標註「無低於 100 分之模組」。

#### 10.4.3 與任務品質週表並列但不合併（§7）

> **#156 部分推翻（加註）**：下面「資料層零耦合」一條，由 #156 PR-3 起只對 `mcq-arch-weekly` 的 JSON 成立（它不內嵌週表資料）；`mcq-weekly-table` 在給 `--arch-delta` 時多選填的 `code_quality` 與頂層 `formula`，既有欄位不變。
- **資料層零耦合**：`mcq-arch-weekly` JSON 不內嵌 `mcq-weekly-table` 資料，亦不修改 `mcq-weekly-table`、`taskquality-report` 或 `index.json` 的任何欄位與 schema。
- **報告層同窗口並列**：當 CLI 傳入 `--task-table <mcq-weekly-table.json>` 時，`render_md` 驗證該表為 `mcq-weekly-table`（`schema_version` 1 或 2）後，於同一份 Markdown 中**前後並列**輸出：
  - 先複用 `table.render_md(task_table)` 輸出任務品質週表（不重複實作）；
  - 若 `task_table["window"]` 與 `arch_weekly["window"]` 的 `from`/`to` 不一致，於架構分數章節前加註明顯警告行；
  - 接續輸出架構分數週報與 `worst_modules` 清單，供每期檢討對照。

### 10.5 模組切分與錯誤處理

#### 10.5.1 `src/mcqreport/` 模組切分
- **新增 `src/mcqreport/arch_weekly.py`**（純函式為主，無時鐘、stdlib only）：
  - `parse_iso_week(week_str)`：解析 `YYYY-Www` 為 UTC 窗口，並計算前一 ISO 週字串。
  - `select_repo_artifact(candidates, window)`：實作窗口篩選與 `(committed_at DESC, artifact_created_at DESC, artifact_name ASC)` 選取。
  - `validate_code_artifact(artifacts_dir, entry)`：驗證 `index.json`、`qmetrics-repo.json` 之 `sha256` 與欄位型別，回傳標準化資料或 `("invalid_artifact", detail)`。
  - `compute_delta(curr_row, prev_row)`：實作 §6.1 第 3 點守衛與 `Decimal` `ROUND_HALF_UP` 相減。
  - `load_repos(path)`／`canonical_repos(repos)`：於 `mcqreport/arch_weekly.py` 內自行實作 `--repos` 驗證（`mcq-weekly-repos` v1、非空清單、`names.split_repo`、大小寫無關去重與小寫排序，違者 exit 2 `bad_repos`），**不 import `mcqweekly`**（因 `mcqweekly/repos.py` 依賴 `taskquality`）；此小重複為明確接受之邊界取捨，並於測試中對齊兩者規則。
  - `build_arch_weekly(repos, artifacts, window, prev_report=None)`：主建構函式。
  - `render_md(report, task_table=None)`：Markdown 渲染與並列輸出。
- **修改 `src/mcqreport/cli.py`**：新增 `arch-weekly` 子指令與 `_run_arch_weekly(args)`。
- **複用既有模組（避免重複）**：複用 `common.py`（`ToolError`、`parse_utc`、`read_json_file`、`read_json_bytes`、`render_json`）、`names.py`（`split_repo`、`repo_slug`、`REV_RE`）、`table.py`（`render_md`、`DASH`）。

#### 10.5.2 錯誤處理與 Exit Code 約定
- **`EXIT_OK = 0`**：週報成功產出。**個別 repo 無法算分**（`missing_artifact`、`not_applicable`、`src_failures`、`no_modules`、`invalid_artifact`）皆記於 `repos[]` 與 `summary.null_by_reason`，**不使整體失敗**（對齊 §6.1 第 1 點）。
- **`EXIT_TOOL_ERROR = 2`**（stderr 單行 `mcq-report: error <code>: <msg>`）：僅於全域輸入無法產出合法週報時觸發：
  - `bad_arguments` / `bad_week`（無效 `--week`）、`bad_repos`（清單格式或重複錯）、`bad_artifacts_dir` / `missing_manifest` / `bad_manifest`（缺 `artifacts.json`、格式錯、路徑含 `..` 或 symlink、`index.json` 的 `repo` 與 `entry["repo"]` 不一致）、`bad_prev_report`（`--prev` 檔案不可讀／整檔非 JSON／非 `mcq-arch-weekly` v1／非緊鄰前週）、`bad_task_table`（`--task-table` 檔案不可讀／整檔非 JSON／非 `mcq-weekly-table` v1/v2）、`unreadable` / `bad_json`（其餘輸入檔）。

### 10.6 契約編號（C-1 – C-9）

| 編號 | 契約內容（皆須有對應自動化測試） |
|---|---|
| **C-1** | `--week YYYY-Www` 嚴格解析為 UTC 週一 `00:00:00Z` 至下週一 `00:00:00Z`（左閉右開），不讀系統時鐘；非法格式 exit 2。 |
| **C-2** | `--repos` 清單內所有 repo 皆出現在 `repos[]`（依小寫排序）；無本週 artifact 者標記 `status="missing_artifact"`, `score=null`，整體 exit 0。 |
| **C-3** | 同 repo 同 ISO 週多筆候選嚴格依 `(committed_at DESC, artifact_created_at DESC, artifact_name ASC)` 選取第一筆；窗外紀錄不納入。 |
| **C-4** | 驗證選中代表之 `index.json`（`kind`/`schema_version`/`report`）與 `qmetrics-repo.json` `sha256`，且 `index.json` 的 `repo` 須與 `artifacts.json` 的 `repo` 一致（大小寫無關，否則 exit 2 `bad_manifest`）；單一 repo artifact 損壞標記 `invalid_artifact`（`score=null`），不影響其他 repo（exit 0）。 |
| **C-5** | `null_reason` 精確區分 `not_applicable`、`src_failures`、`no_modules`、`missing_artifact`、`invalid_artifact` 五類。 |
| **C-6** | `delta_vs_prev_week` 僅在兩週皆非 `null`、`(qmetrics_ref, python_version, formula_version)` 完全相同且 `qmetrics_ref` 為 40 碼 SHA 時計算（`ROUND_HALF_UP` 2 位）；否則依情境標記 `missing_prev_week` 或 `not_comparable`。 |
| **C-7** | `summary` 依 §10.4.1 定義正確統計各項計數（含 `null_by_reason` 五鍵補 0、`comparable_deltas`）與 `mean_score`/`min_score`/`max_score`（`scored_repos == 0` 時皆為 `null`）及 `incomplete`；同輸入產生位元組相同的 JSON 與 Markdown。 |
| **C-8** | 傳入 `--task-table` 時，Markdown 並列呈現任務品質週表與架構分數週報，不修改 `mcq-weekly-table` 既有欄位或 schema。 |
| **C-9** | `artifacts.json` 所有 entry（含窗外與非 `--repos`）一律檢查格式（含 `repo` 為合法 `OWNER/REPO`）與 `path` 安全性（拒絕絕對路徑、`..` 與 symlink，exit 2 `bad_manifest`）；窗外與非 `--repos` entry 只做到此層，不做 `index.json`／`sha256` 驗證。 |

### 10.7 測試計畫與實作／驗收步驟

#### 10.7.1 測試計畫（`tests/test_arch_weekly.py`，Synthetic Fixtures）
1. **前後週變化可見測試**：兩週 synthetic fixture（含分數上升／下降與 `worst_modules` 項目增減），驗證 `delta_vs_prev_week` 與 Markdown 呈現皆可見。
2. **Delta 守衛三態測試**：覆蓋 `comparable`、`missing_prev_week`、`not_comparable`（分別測試 `qmetrics_ref` 不同、`python_version` 不同、`formula_version` 不同、非 40 碼 SHA、任一側 `score=null`、`prev_row.provenance=null`，以及本週 `score=null` 且前週為 `missing_artifact` 時優先判定 `not_comparable`；前週 `missing_artifact` 一律視為無前週紀錄，不論來源是 `--prev` 或 `--artifacts` 自動解析，故 `delta_reason` 為 `["curr_score_null"]`，不列 `prev_score_null`；前週有列但 `score`／`provenance` 為 `null`（`invalid_artifact`、`no_modules` 等）才列 `prev_score_null`）。
3. **五種 `null_reason` 全覆蓋**：`not_applicable`、`src_failures`、`no_modules`、`missing_artifact`、`invalid_artifact`（含 `sha256` 竄改），並驗證非 `ok` 列之 `weights` 為 `null`、`worst_modules` 為 `[]`、`provenance` 規則一致，且當全部 repo 皆 `null`（`scored_repos == 0`）時 `mean_score`／`min_score`／`max_score` 為 `null`、`null_by_reason` 五鍵含 0、`incomplete` 為 `true`。
4. **同週多筆選取與跨週邊界**：3 筆同週候選驗證三鍵排序；測試週一 `00:00:00Z` 與上週日 `23:59:59Z` 邊界歸屬。
5. **壞輸入與容錯**：單 repo 損壞維持 exit 0；全域壞參數／壞 manifest（含窗外 entry `path` 含 `..`、`repo` 格式不合法，以及 `artifacts.json` 與 `index.json` 的 `repo` 不一致）／錯週 `--prev` 皆 exit 2 且 stderr 單行錯誤碼；驗證不在 `--repos` 清單內之 entry 不讀取其 `index.json`；驗證 `--week` 至少 3 個非法樣本（如 `2026-W53`、`2026-49`、`2026-W00`）皆 exit 2 且 stderr 單行 `bad_week`。
6. **並列呈現與無時鐘測試**：傳入 synthetic `mcq-weekly-table` 驗證 `--md` 並列輸出且不改動輸入檔。
7. **`repos[]` 完整性與排序（C-2）**：斷言輸出 `repos[]` 長度等於 `--repos` 清單長度、含 `missing_artifact` 仍列出，且依 `repo.lower()` 升冪排序；並驗證 `--repos` 驗證規則與 `mcqweekly.repos.load_repos` 一致。
8. **確定性位元組測試（C-7）**：同一輸入連續執行兩次，斷言 `--out` JSON 與 `--md` Markdown 的輸出位元組（bytes）完全相同。

#### 10.7.2 實作切分建議
- **單一 PR 即可完成 PR-3**：範圍集中於 `src/mcqreport/arch_weekly.py`、`src/mcqreport/cli.py`、`tests/test_arch_weekly.py` 與對應文件更新。`mcqweekly` 自動抓取 `mcq-code--...` artifact 另開後續單，不阻塞 PR-3。

#### 10.7.3 兩個真實 Repo 驗收實算步驟（§8.2）
1. 建立 `repos.json`，納入 **`FATESAIKOU/MyCodeQuality`** 與**第二個團隊內 Python repo**（由 PM 於實作驗收時指名，不寫入公開文件）。
2. 對兩個 repo 分別執行 `qmetrics repo --json` 產出 `qmetrics-repo.json`，並以 `mcq-report index --report code ...` 產出 `index.json`。
3. 依 §10.3.2 組成 `<artifacts_dir>/artifacts.json` 與各子目錄。
4. 執行 `mcq-report arch-weekly --repos repos.json --week <YYYY-Www> --artifacts <artifacts_dir> --out arch-weekly.json --md arch-weekly.md`（可選加 `--task-table` 驗證並列呈現）。
5. 驗收確認：兩個真實 repo 皆產出 `status: "ok"` 之有效分數與 `worst_modules` 清單，無未預期 `null`；若提供前後兩週快照，可正確驗證 `delta_vs_prev_week` 與 `worst_modules` 變化。

