# #109 架構分數：內聚（聚合）＋耦合合成分數與改善流程設計（第五版）

- 狀態：第五版，已依第四版複審報告（`rev110d-report.md`，高 1／低 1）修訂；待複審與 PM（`mycodequality-pm-w1`）核准。
- 範圍：純設計文件，**不含**實作程式碼、**不含**真實 repo 實算數據。
- 依據：`FATESAIKOU/MyCodeQuality#109`、`/home/worker/work/MyCodeQuality-team/ARCH-HANDOFF.md`、現行程式基線 `88a3752`（`qmetrics 0.9.0`、`REPO_SCHEMA_VERSION = 1`）、`rev110-report.md`、`rev110b-report.md`、`rev110c-report.md`、`rev110d-report.md`。
- 核心原則：**100% 確定性靜態分析（stdlib `ast` only，無 LLM／無 AI）**、**Pin 版本可重現**、**向後相容（additive schema）**。

---

## 0. 決策摘要

| 項目 | 設計結論 |
|---|---|
| 1. 內聚指標 | 採用 **LCOM4（連通分量數）**，同時支援 **Class 層**（含 `@classmethod` 與 `@staticmethod` 工具類群組，排除純 DTO／存取器類別）與 **Module 層**（對齊 `metrics.funcs` 模組層級 def 範圍）。正規化內聚分 $C_{\text{unit}} = 1 - \frac{\text{LCOM4} - 1}{|V| - 1} \in [0, 1]$（$|V| \ge 2$）；$|V| < 2$ 時為 `null`。 |
| 2. 合成分數公式 | $\text{arch\_score.score} \in [0, 100]$（越高越健康，最終以 `Decimal` `ROUND_HALF_UP` 至小數 2 位）：**內聚 40% ＋ 循環依賴 20% ＋ 扇出耦合 20% ＋ 認知複雜度護欄 20%**；任何維度為 `null` 時對其餘非 `null` 維度依原權重比例重正規化，並將實際有效權重寫入 `weights`。 |
| 3. 版本釘選 | 固定常數 `SCORE_FORMULA_VERSION = "arch-score-v1"` 寫入 `qmetrics-repo.json`；搭配 `index.json`（格式不變）的 `qmetrics_ref`（強制 40 碼 commit SHA）、`python_version`、`rev` 共同構成可重現四元組。 |
| 4. 介面擴充 | `qmetrics repo --json` 維持 `REPO_SCHEMA_VERSION = 1`（additive），所有回傳分支（含 `src_failures` 早退與 `applicable=false`）皆新增頂層 `arch_score` 物件；文字摘要統一名為 `arch_score:`。 |
| 5. 最差模組清單 | 每個模組計算確定性 `score`（0–100，**越高越健康**）與字母序 `reasons[]`，以未四捨五入原始值過濾（`< 100.0`）並依 `(raw_score ASC, in_cycle DESC, fan_out DESC, complex_functions DESC, path ASC)` 排序輸出 Top $N$（預設 5）。 |
| 6. 每週算分與開單 | 複用週一 `code-quality-report.yml` 產出快照；僅在 `(qmetrics_ref, python_version, formula_version)` 完全相同時計算 `delta_vs_prev_week`；開單門檻待 Shadow Run 校準，跨 repo 憑證歸屬與 PR-3 驗收範圍列為 **待 PM／PMO 決定**。 |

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
   - **無「依分數開改善單」流程**：現有 `.github/workflows/code-quality-report.yml` 標註為 *Report only*，沒有門檻觸發與 PM 派單閉環。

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
   - **單一屬性存取器（Accessor）定義**：方法屬於以下任一者，且其 body 內無任何分支／迴圈控制流（無 `If`/`For`/`AsyncFor`/`While`/`Try`/`Match`），僅對單一實例屬性（`self.<attr>`）做讀取、賦值或刪除：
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

## 3. 合成分數公式、權重與理由（`arch-score-v1`）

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

1. **公式版本常數**：`SCORE_FORMULA_VERSION = "arch-score-v1"` 定義於 `qmetrics` 套件。任何權重、門檻（`FAN_OUT_OK`、`FAN_OUT_CAP`、`COMPLEX_THRESHOLD`）或 LCOM4 規則變更，**必須**遞增版本（如 `"arch-score-v2"`）。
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
  arch_score: 78.50 (arch-score-v1; cohesion=82.50, cycle=100.00, coupling=62.50, complexity=65.00)
  worst_modules (top 5):
    39.50  src/pkg/god_module.py  [complex_functions, high_fan_out, in_cycle, low_cohesion]  lcom4=3 fan_out=9 complex=2
  ```
  若 `score` 為 `null`，顯示 `arch_score: unknown (arch-score-v1)`。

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
    "formula_version": "arch-score-v1",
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

## 6. 每週算分與依分數開改善單流程

### 6.1 每週算分與可比較性規則（M5 修正）

1. **各 Repo 端（每週一 UTC 03:17）**：
   - 複用既有 `.github/workflows/quality-report.yml`（`cron: "17 3 * * 1"`）呼叫 `code-quality-report.yml@<40-char-sha>`，產出 `qmetrics-repo.json` 與 `index.json` artifact。
2. **中央彙總端週報選取規則（M5 定案）**：
   - 週期窗口採用 **ISO 週**（UTC 週一 `00:00:00Z` 至下週一 `00:00:00Z`，左閉右開）。
   - 同一 repo 同一 ISO 週若有多筆 `code` artifact，依 `(committed_at DESC, artifact_created_at DESC, artifact_name ASC)` 取第一筆為該週代表。
   - **`delta_vs_prev_week` 計算守衛**：僅當「本週與緊鄰前一 ISO 週皆存在有效 `score`（非 `null`）」**且**「兩週的 `(qmetrics_ref, python_version, formula_version)` 完全相同」時才相減（`ROUND_HALF_UP` 至 2 位）；否則 `delta_vs_prev_week = null`，並標記 `delta_status` 為 `"not_comparable"` 或 `"missing_prev_week"`。

### 6.2 依分數開改善單流程（含 M4、M6、L3 修正）

1. **確定性觸發門檻（暫定基準，待 Shadow Run 校準，M4）**：
   - 現況推估中大型 repo 單一模組缺陷對總分稀釋較大（如 36 個模組時單一模組最多影響 `coupling`/`cycle` 約 `0.56` 分）。本版訂定以下初始門檻，並建議 **PR-3 先以 Shadow Run 實算至少 2 週（或雙 repo 歷史點）後由 PM 核定微調**：
     - **條件 A（整體過低，中-3 修正）**：`arch_score["raw_score"] is not None and arch_score["raw_score"] < 70.0`
     - **條件 B（顯著退化，nit-1 修正）**：`delta_vs_prev_week is not None and delta_vs_prev_week <= -3.0`（僅於同版本可比較時觸發；使用輸出之 `delta_vs_prev_week` 比較）
     - **條件 C（單一模組嚴重劣化，N4、中-3 修正）**：`len(worst_modules) > 0 and worst_modules[0]["raw_score"] < 60.0`（條件 A、C 均直接讀取 artifact 新增之 `raw_score` 欄位，避免進位誤差漏觸發）
   - 若 `arch_score.score is None`（`src_failures` 或 `modules == 0`），不觸發架構改善單，改發資料／語法異常通知。
2. **節流與去重**：
   - 開單前查詢目標 repo 是否已有帶 label `arch-improvement` 且 `open` 的 issue；若已有則僅追加週報追蹤留言，不重複開單。
3. **跨 Repo 開單憑證與執行身分【待 PM／PMO 決定】（M6）**：
   - 現有 `quality-report.yml` 僅有 `contents: read`／`issues: read`，無跨 repo 寫入權限。建議下列選項交 **PM／PMO 決定**：
     - **選項 A（架構師建議）**：由 PMO 中央排程使用細粒度 GitHub App，僅對 `repos.json` 白名單 repo 授予 `issues: write`（與 `contents: read`），憑證存於中央排程 secret，不進任何 repo。
     - **選項 B**：由各 repo 自己的 workflow 加上 `issues: write` 權限本地執行開單（無跨 repo token 爆炸半徑，但開單與節流邏輯分散於各 repo）。

---

## 7. 實作切分與驗收計畫（含 M9 待決項）

### 7.1 建議 PR 切分（待設計核准後執行）

1. **PR-1（內聚指標）**：新增 `src/qmetrics/cohesion.py`（Class LCOM4 含 DTO 豁免、`@classmethod`、`@staticmethod` 群組，及 Module LCOM4），附合成單元測試。
2. **PR-2（合成分數與介面）**：新增 `src/qmetrics/arch_score.py`（`arch-score-v1` 公式與 `worst_modules`），整合至 `imports.py`、`repo.py`、`cli.py`，更新 `docs/periodic.md` 與黃金測試。
3. **PR-3（週報彙總與開單流程）**：工具歸屬待下列 M9 決議後實作與補齊文件。

### 7.2 驗收計畫與待決項【待 PM 決定】（M9）

1. **PR-3 彙總工具歸屬（待 PM 決定）**：
   - **選項 A（架構師建議）**：整合進 `mcq-report`（例如新增 `mcq-report arch-weekly` 子指令），沿用既有 JSON/Markdown 輸出與錯誤碼慣例。
   - **選項 B**：整合進 `mcq-weekly` 或獨立腳本。
2. **雙 Repo 實算驗收對象（待 PM 決定）**：
   - 已知第一個 repo 為 `FATESAIKOU/MyCodeQuality`。因 `repos.json` 位於使用方私有目錄，第二個 repo 需由 PM 指定：
     - **選項 A（架構師建議）**：PM 指名第二個團隊內 Python repo（例如 `MyCodeControl` 或 `repos.json` 內另一專案）執行 `qmetrics repo --json` 驗證 `arch_score` 與 `worst_modules`。
     - **選項 B**：若無第二個獨立 Python repo，改以 `FATESAIKOU/MyCodeQuality` 的兩個歷史 `rev` 加上 synthetic multi-package fixture 驗證。
3. **改善閉環與 PR-3 合併門檻（待 PM 決定）**：
   - **架構師建議**：PR-3 的 CI 合併門檻以 synthetic fixture 測試（含模擬重構前後分數上升案例）全部通過為準；真實 repo 開單與重構後分數上升驗證列為 **#109 整張工單的結案驗收**，避免 PR-3 被外部人工重構進度阻塞。
