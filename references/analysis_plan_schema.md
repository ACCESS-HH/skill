# 统计分析计划（analysis plan）字段说明

引擎通过一个 JSON 计划读取数据并执行一组显式分析。计划 = **数据来源 + 准备规则 + 分析列表 + 输出契约**。

## 顶层

```json
{
  "schema_version": "stats-analysis-plan/1",
  "case_id": "case-id",
  "source": {"path": "data.csv"},
  "alpha": 0.05,
  "data_prep": {
    "missing_tokens": ["", "NA", "N/A", "NaN", "null", "-999"],
    "duplicates": {"action": "flag"},
    "outliers": {"action": "flag", "method": "iqr", "threshold": 1.5}
  },
  "analyses": [],
  "outputs": {},
  "result_extra": {},
  "limitations": []
}
```

| 字段 | 说明 |
|---|---|
| `schema_version` | 建议 `"stats-analysis-plan/1"`。 |
| `case_id` | 写入 `result.json`；省略时从 `case.json` 找 `case_id/caseId/id/task_id`。 |
| `source` | 数据来源对象，见下。 |
| `alpha` | 默认显著性水平，默认 0.05；单个 analysis 可覆盖。 |
| `data_prep` | 数据准备与审计规则；不指定则只做缺失标记、重复标记、异常标记，不删除。 |
| `analyses` | 非空分析列表，见下。 |
| `outputs` | 自定义输出文件名，见 §5。 |
| `result_extra` | 补充 `output_contract` 要求的顶层字段；支持 `{{...}}` 占位符。 |
| `result_template_path` | 额外结果字段的 JSON 模板路径（同样支持占位符）。 |
| `limitations` | 字符串或列表，合并进 `result.json.limitations`。 |
| `result_status` | 可选 `"partial"`/`"failed"`，用于主动声明未完成状态。 |

## 1. `source`

### CSV/TSV/文本
```json
{"path": "data.csv", "format": "csv", "delimiter": ",", "encoding": "auto"}
```
`path` 可相对 plan 目录、case.json 目录或当前目录；编码自动尝试 UTF-8/BOM、CP1252、GB18030、Latin-1。支持带引号字段、分号/制表符、BOM。

### SQLite
```json
{"kind": "sqlite", "path": "study.sqlite", "query": "SELECT \"group\", y, x FROM measurements"}
```
或
```json
{"kind": "sqlite", "path": "study.sqlite", "table": "measurements"}
```
只允许只读 `SELECT`/`WITH`；查询结果作为数据表。SQLite 字段名是 SQL 标识符，保留字要加双引号。`inspect` 会列出表、行数、字段名和类型。

### JSON 文件/内嵌表
```json
{"path": "data.json", "format": "json", "json_path": "data.rows"}
{"kind": "case_json", "json_path": "cases[0].table"}
{"kind": "case_json", "json_path": "cases[0].csv_text", "format": "csv"}
```
`case_json` 从 `/input/case.json` 解析记录数组或 CSV 文本。`json_path` 支持 `a.b[0].c` 或 `/a/b/0/c`。

### Excel
```json
{"path": "data.xlsx", "format": "xlsx", "sheet": 0}
```
需要 openpyxl。

## 2. `data_prep`

| 字段 | 说明 |
|---|---|
| `missing_tokens` | 被视为缺失的字符串集合；默认包含空串、NA/N/A/NaN/null/missing/ND/not detected/-999 等。 |
| `duplicates.action` | `flag`（默认，只报告）、`drop`（按 `key` 或全列删除）。 |
| `duplicates.key` | 用于去重的列；省略时用全列完全相同。 |
| `duplicates.keep` | `first`/`last`，默认 first。 |
| `outliers.action` | `flag`（默认，只标记，不删除）、`exclude`（从后续分析删除）、`winsorize`（盖帽到 IQR 界）。 |
| `outliers.method` | `iqr`（默认，threshold=1.5）或 `robust_z`（threshold=3.5 常见）。 |
| `outliers.columns` | 要检查的数值列；省略时所有数值列。 |

**重要**：引擎不做均值/中位数/回归插补。每个 analysis 对其自身变量做 complete-case，并在 `data_use.excluded_from_analysis` 记录排除行数。默认 outlier 只标记，不改变分析；如果工单要求剔除/盖帽，必须显式写并说明。

## 3. `analyses[]`

每个分析都有 `id`（结果引用）、`type`、`question`（可选）。支持：

### `describe`
```json
{"id":"D1","type":"describe","variables":["y","x"],"group_by":["group"]}
```
输出每个数值变量的 n、mean、SD、SE、均数 95% CI、median、Q1/Q3、IQR、min/max、skew、kurtosis；分类变量输出 levels/counts；有分组时按组输出。

### `compare`
```json
{"id":"C1","type":"compare","outcome":"y","group":"group",
 "design":"independent","method":"auto","correction":"holm","alpha":0.05}
```
- `outcome`：数值变量。
- `group`：分组变量（2–20 个非缺失水平）。
- `design`：`independent` 或 `paired`。
- `paired_by`：配对设计的受试者/配对标识（长表）。
- `method`：`auto`（默认）、`student`、`welch`、`mannwhitney`、`anova`、`welch_anova`、`kruskal`、`paired_t`、`wilcoxon`。
- `correction`：`holm`（默认）、`fdr_bh`、`bonferroni`、`none`；用于事后比较。
- `alpha`：可覆盖顶层。

auto 决策：先对各组做正态性，再做 Levene/Brown-Forsythe；两组按正态性+方差齐性 → Student/Welch/Mann-Whitney；多组按正态性+方差齐性 → ANOVA/Welch ANOVA/Kruskal。配对先对差值做正态性 → paired t/Wilcoxon。

输出：各组描述、假设检查、主检验（method/statistic/df/p）、效应量（Hedges' g + bootstrap CI / eta² + bootstrap CI / epsilon² / rank-biserial / Cohen's dz + bootstrap CI）、均值/中位数差及 CI、事后比较（raw + adjusted p、效应量、CI）、解释、图。

### `correlate`
```json
{"id":"R1","type":"correlate","variables":["x","y","z"],"method":"auto","correction":"holm"}
```
- `method`：`auto`、`pearson`、`spearman`；auto 根据两变量正态性选择。
- 输出每对的 n、r/rho、95% CI、raw p、adjusted p、效应量大小、两种方法对照。所有成对比较默认 Holm 校正。

### `regress`
```json
{"id":"G1","type":"regress","outcome":"y","predictors":["x","group"],
 "categorical":["group"],"alpha":0.05,"robust":"HC3"}
```
- 连续 predictors 自动转数值；`categorical` 或 object 列自动哑变量（drop first）。
- `robust`：`none`（默认）或 `HC3`；无论设置如何，系数表同时给出 classical 和 HC3 的 SE/CI/p，供敏感性核对。
- 输出 n、R²、adj R²、整体 F/df/p、RMSE、系数（estimate/SE/t/p/95% CI/标准化系数）、VIF、Breusch-Pagan、残差正态性、Cook's D 最大值/影响点数量、解释和图（首个连续预测变量）。
- 共线导致秩亏时该分析失败，不会静默丢弃协变量；请减少 predictors 或先合并变量。

### `crosstab`
```json
{"id":"T1","type":"crosstab","row":"group","col":"response"}
```
输出列联表、Pearson χ²/df/p、expected-count 最小值、Cramér's V、2×2 Fisher exact p、OR + 95% CI（Haldane 修正）和解释。稀疏表按文档建议改用 Fisher 或合并类别。

## 4. 效应量、CI 与多重比较

- Hedges' g：小样本偏差校正的标准化均值差；默认 2000 次 bootstrap 95% 百分位 CI，固定 seed=20261214。
- Cohen's dz：配对均值差 / 差值 SD；bootstrap 95% CI。
- eta²：ANOVA 解释比例；bootstrap 95% CI；同时给出 omega²。
- epsilon²：Kruskal-Wallis 效应量。
- rank-biserial：Mann-Whitney / 配对秩检验方向性效应量。
- Pearson/Spearman：Fisher z 近似 95% CI。
- 组均值：单样本 t 临界值的 95% CI；均值差/配对差：相应 t 分布 95% CI。
- 回归系数：t 分布 95% CI；HC3 也给出。
- 事后/多对相关：p 值调整（默认 Holm），同时保留 raw p。

## 5. `outputs`

```json
{
  "result_json": "result.json",
  "report_md": "report.md",
  "analysis_results": "analysis_results.csv",
  "assumption_checks": "assumption_checks.csv",
  "coefficients": "coefficients.csv",
  "posthoc": "posthoc.csv",
  "data_quality": "data_quality.json",
  "cleaned_data": "cleaned_data.csv",
  "verification": "verification.json"
}
```
所有名字必须是相对路径、互不重复、不越出输出目录。若 `output_contract` 指定了其他文件名，把对应键改成契约名；引擎会按这些名字生成/复制并在 `verification` 中检查。图表自动写入 `figures/<analysis-id>.svg`，SVG 是文本格式、可直接在浏览器/PPT 中查看。

## 6. 输出契约适配

若 `case.json` 有 `output_contract`（或 plan 提供），引擎会：

1. 把契约对象写入 `result.json.output_contract`；
2. 为 `required_fields` / `result_fields` / `required_keys` / JSON Schema `properties` 中缺失的顶层字段创建占位并报告 `contract_gaps`；
3. 自动补 `cleaned_rows`、`missing_cells`、`analysis_count`、`completed_analyses` 等常见标量别名；
4. 递归合并 `result_extra` 与 `result_template_path`，支持 `{{summary.rows_after_prep}}`、`{{analyses}}`、`{{effect_sizes}}` 等；
5. 检查 `required_files`；缺失文件会使状态变为 partial。

示例：

```json
"output_contract": {
  "required_files": ["result.json", "report.md", "analysis_results.csv", "verification.json"],
  "required_fields": ["case_id", "status", "summary", "analyses", "effect_sizes", "assumptions", "verification"]
},
"result_extra": {
  "cleaned_rows": "{{summary.rows_after_prep}}",
  "analysis_count": "{{summary.analyses_total}}",
  "analysis_verdict": "见 result.json；统计显著不等于因果。"
}
```

`verification` 和 `outputs` 在本流程后段生成，适配器会视为延迟字段，不误报缺失。

## 7. 结果结构（`result.json`）

```json
{
  "schema_version": "stats-analysis-result/1",
  "case_id": "...",
  "status": "completed|partial|failed",
  "summary": {"rows_input": 150, "rows_after_prep": 150, "analyses_total": 2, "analyses_completed": 2, "analyses_failed": 0, "methods": ["Welch ANOVA"]},
  "analyses": [ { "id":"A2","type":"compare","status":"completed","n_total":150,
                  "primary_test":{"method":"Welch ANOVA","statistic":...,"df":2,"df2":...,"p":...},
                  "effect_size":{"name":"eta squared","value":..., "ci_low":..., "ci_high":..., "magnitude":"very large"},
                  "groups":[...], "assumptions":[...], "posthoc":[...], "figure":{...},
                  "interpretation":"..."} ],
  "effect_sizes": [...],
  "assumptions": [...],
  "data_quality": {...},
  "sources": {...},
  "uncertainties": [...],
  "limitations": [...],
  "outputs": {...},
  "provenance": {...},
  "verification": {"passed": true, "checks": [...]}
}
```

`status` 仅在所有声明的 analysis 完成、契约字段/文件齐全、内部校验通过时为 `completed`；否则 `partial`/`failed`。失败分析保留 `error`，不伪造数值。
