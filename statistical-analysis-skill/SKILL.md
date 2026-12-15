---
name: statistical-analysis
description: >-
  Use when a task asks for statistical analysis or interpretation of research data:
  descriptive statistics, hypothesis tests, assumption checks, effect sizes,
  confidence intervals, correlation, regression, categorical association,
  multiple comparisons, and reproducible result/report evidence. Reads CSV/TSV/
  JSON/SQLite inputs and produces result.json plus analysis, assumption,
  coefficient and post-hoc tables, figures, and logs. 适用于科研数据的描述统计、
  推断统计、效应量与置信区间、回归、相关、列联表、多重比较和结果解释。
---

# 统计分析与结果解读

本 Skill 把「真实科研数据 → 可复跑统计计划 → 假设检查 → 推断/效应量/区间 → 结果解释与证据」串成一条可核查的流程。核心引擎是 `scripts/stats_analysis.py`（pandas/numpy；若环境有 SciPy，会使用 Shapiro-Wilk 等精确实现，无 SciPy 时使用内置分布函数和明确标注的回退）。

**适用**：CSV/TSV/JSON/Excel/SQLite 表格的描述统计、组间比较、配对比较、相关、线性回归、列联表、效应量、置信区间、多重比较和科研解释。  
**不适用**：替代实验设计/因果识别、凭空补数据、把观察性关联写成因果、伪造软件状态或统计显著。

## 不可违反的规则

1. **先读题面、字段语义、数据字典和输出契约，再选方法。** 说明分组/配对/时间结构、单位、样本量、缺失机制和允许的结论边界。不要看到两列数值就直接套 t 检验。
2. **不插补。** 引擎对每个分析使用其变量上的完整观测；缺失/无效值保留在数据质量报告和审计中，并记录每次分析排除了多少行。除非题面明确要求且说明了方法，不填补、不删除。
3. **先检查假设，再决定参数/非参数方法。** 至少检查分布（Shapiro-Wilk；无 SciPy 时 Jarque-Bera）、方差齐性（Levene/Brown-Forsythe、Bartlett）和设计结构（独立/配对、组数、样本量）。假设不满足时选择 Welch/非参数/稳健方法，并把假设结果留在结果中。
4. **p 值不够。** 每个关键比较必须同时报告：样本量、效应量、效应量的 95% CI（或可解释的区间）、检验统计量/自由度、p 值和检验方向。区间解释为估计的不确定性，不是个体取值范围。
5. **多重比较必须交代。** 多组事后比较、多个相关/多个终点要使用 Holm/BH 等校正（默认 Holm），同时保留 raw p 和 adjusted p。不要通过反复换方法凑显著性。
6. **统计显著 ≠ 实际重要，更不是因果。** 结果解释要说明效应量大小、区间宽度、设计限制和残余不确定性；观察性数据不能写“导致”。
7. **保留可复现证据。** 保存 plan、数据来源/哈希、清洗规则、每个分析的 n/排除行数、统计表、代码/引擎版本、运行日志和结果校验；不得手改报告数字使其与输出不一致。
8. **不提交预制答案。** 只用实际输入文件计算；案例没给的数据/软件状态不编造；失败/不适用时输出诚实 partial/failed 和可人工接管位置。

## 目录

| 路径 | 用途 |
|---|---|
| `scripts/stats_analysis.py` | 数据/数据库探查、分析执行、报告和验证 |
| `references/analysis_plan_schema.md` | plan.json 完整字段、支持的检验、输出契约适配 |
| `references/method_selection.md` | 方法选择决策树、假设、效应量、CI、常见误用 |
| `references/reporting_checklist.md` | 结果解释和交付前自查清单 |
| `references/output_contract_template.md` | result.json/输出字段与 `result_extra` 示例 |
| `examples/` | 公开 Iris 数据的**示例**（明确非正式案例） |
| `tests/selftest.py` | 合成数据的 26 项回归检查（来源推荐、契约、SQLite、CI、复核） |

依赖：Python 3.10+、pandas、numpy。SciPy、openpyxl 可选；无 SciPy 时使用内置分布函数与明确标注的回退。提交的脚本不依赖私有文件或作者机器路径。

## 快速开始（官方运行环境）

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
mkdir -p "$WORK" "$OUT"

# 1) 读取 case.json，发现 CSV/JSON/SQLite、表结构和输出契约候选
python3 "$SKILL_DIR/scripts/stats_analysis.py" inspect \
  --case /input/case.json --work "$WORK"

# 2) 阅读 /input/task.md、case.json、数据字典、输出契约，写分析计划
#    可复制 examples/plan.json 后修改变量、设计与输出契约
#    plan 的 source 指向实际数据文件或 SQLite 查询

# 3) 执行所有分析并生成结果/证据
python3 "$SKILL_DIR/scripts/stats_analysis.py" run \
  --case /input/case.json --plan "$WORK/analysis_plan.json" \
  --out "$OUT" --work "$WORK"

# 4) 重验输出/哈希/契约
python3 "$SKILL_DIR/scripts/stats_analysis.py" verify \
  --result "$OUT/result.json" --out "$WORK/verification_recheck.json"
```

运行 `run` 后先看终端输出的 `status`、失败的 analysis 和 `CHECK FAILED`。不要只因为程序退出或生成了 `result.json` 就认为分析完成。

## 执行步骤

### 1. 读输入与契约

必读 `/input/case.json`、`/input/task.md`，如存在 `environment/resources.yaml` 也读。用 `inspect` 确认：

- 实际数据文件/内嵌 JSON 表/SQLite 表结构与行数；
- `case_id`、`output_contract` 的必需文件和字段；
- 数据字典中的字段语义、单位、缺失码、主键/批次/受试者/时间结构；
- 本案例真正问的统计问题（描述？比较？相关？回归？分类关联？配对？）。

`inspect` 写出 `$WORK/case_profile.json`，并给出 `recommended_source`。文件标记 `EXAMPLE/INTERFACE`（如 `synthetic-public-interface`）或 `metadata` 时不要自动当作案例数据；当真实数据文件/SQLite 存在时自动推荐会跳过它们。最终以 `task.md` 和 `case.json` 的明确说明为准。若 CSV 有重复列名、SQLite 有保留字（如 `group`），查询/引用时按实际 schema 加引号；不要让程序“猜”字段。

若输出契约单独保存为 JSON 文件，可在 plan 中写 `"output_contract_path": "…"`（或直接写 `"output_contract": {…}`）；引擎也会在没有嵌入契约时自动识别唯一的 `*contract*.json`（排除 example/template）。若契约是 Markdown，需要把字段/文件要求抄进 plan 的 `output_contract` 或 `result_extra`。

### 2. 写分析计划

每个分析指定 `type`、变量、设计、方法和校正。不要一次性对全表跑所有检验；只回答问题需要的分析。示例：

```json
{
  "schema_version": "stats-analysis-plan/1",
  "case_id": "CASE-ID",
  "source": {"path": "data.csv"},
  "units": {"y": "unit as stated in task/data dictionary"},
  "analyst_notes": ["case-specific practical context, units and limitations"],
  "data_prep": {
    "missing_tokens": ["", "NA", "N/A", "NaN", "-999"],
    "duplicates": {"action": "flag"},
    "outliers": {"action": "flag", "method": "iqr", "threshold": 1.5}
  },
  "analyses": [
    {"id": "D1", "type": "describe", "variables": ["y"], "group_by": ["group"]},
    {"id": "C1", "type": "compare", "outcome": "y", "group": "group",
     "design": "independent", "method": "auto", "correction": "holm"},
    {"id": "R1", "type": "regress", "outcome": "y", "predictors": ["x", "group"],
     "categorical": ["group"], "robust": "HC3"}
  ]
}
```

支持 `describe` / `compare` / `correlate` / `regress` / `crosstab`。详细字段和所有方法见 `references/analysis_plan_schema.md`。

- 如果任务书/数据字典给出单位，把变量→单位写入 `plan.units`；case 级研究解释、实际意义和限制写入 `plan.analyst_notes`；单个分析可加 `unit`/`interpretation_note`。引擎会把它们带入 result、report 和 `descriptive_statistics.csv`，并与自动统计量区分。
- 对 `output_contract` 的文件名/字段要求，引擎会自动递归识别并建立同义文件别名（如 `cleaned.csv`、`stats.csv`、`descriptives.csv`）；最好仍把实际契约文件名写进 `plan.outputs`，并把额外顶层字段写进 `result_extra`。

### 3. 按设计选择方法

- **两组独立**：先检查各组分布和方差齐性。都近似正态且方差齐 → Student t；方差不齐 → Welch t；小样本且明显非正态 → Mann-Whitney。auto 会按此选择；工单指定方法时可显式覆盖。
- **多组独立**：都近似正态且方差齐 → 单因素 ANOVA；方差不齐但近似正态 → Welch ANOVA；非正态/小样本 → Kruskal-Wallis。显著后做事后比较并校正。
- **配对**：对差值检查分布；近似正态 → 配对 t；否则 Wilcoxon。`paired_by` 要给出真实受试者/配对标识。
- **相关**：近似双变量正态 → Pearson；否则 Spearman。报告 r/rho、n、CI、raw 和 adjusted p。
- **回归**：根据设计指定 outcome/predictors/covariates；分类预测变量会做哑变量。报告 R²/adj R²、整体 F、系数与 CI、VIF、残差诊断、HC3 稳健区间（如指定）。不要用回归系数暗示因果。
- **列联表**：检查期望频数；稀疏 2×2 优先 Fisher exact；报告 Cramér's V 和适用的 OR/CI。

所有自动选择的假设检查、p 值、效应量和 CI 都会进入 `result.json` 及对应的 CSV：描述统计在 `descriptive_statistics.csv`，检验/扁平结果在 `analysis_results.csv`，假设检查在 `assumption_checks.csv`，事后比较在 `posthoc.csv`，回归系数在 `coefficients.csv`。

### 4. 解释与报告

- `result.json` 是主结果；`report.md` 是人读版本。必须区分统计显著与实际意义，说明效应量大小、CI 宽度、样本量和设计限制。
- 对观察性数据写“associated with / evidence of a difference”，不要写“causes / proves”。
- 报告每个分析的实际 n；缺失/重复/异常的处理和排除数量不能藏在脚注里。
- 若自动选择的是 Welch/Kruskal/非参数方法，解释为什么，以及参数方法的假设为何不满足。
- 把单位和 case 级实际意义写进 `plan.units` 与 `plan.analyst_notes`（或 analysis 的 `interpretation_note`）；不要只复制引擎的通用解释。
- 如果 `output_contract` 要求额外顶层字段，在 plan 里用 `result_extra`（支持 `{{summary.rows_after_prep}}` 等占位符）或 `result_template_path`；不要手改报告绕过检查。

### 5. 失败与边界

- **样本量不足/零方差/全列缺失**：该分析应失败或标记为不可估计；不要把 p 值写出来，也不要用均值填缺失。
- **多重比较**：默认 Holm；若题面指定 FDR/Bonferroni，通过 `correction` 设置并说明；若指定 Tukey/Games-Howell/Dunn，应在引擎计划外另行补算并说明。不要只在显著时校正。
- **SQLite 失败**：保留查询语句、schema、错误和退出状态；只允许只读 SELECT/WITH；不猜表结构。
- **SciPy 不可用**：引擎仍会运行，但会在 `provenance.scipy_available` 和相关假设检验中标注回退方法；解释时说明。
- **输出契约要求额外文件/字段**：可在 plan.outputs 改文件名；额外文件生成后重跑 `run`，让验证/契约检查覆盖它们。`verification_passed=false` 时结果只能是 `partial`/`failed`。

## 结束前自查

1. 每个分析都有 n、方法、统计量/df、p、效应量、CI、假设/限制；
2. 多组/多个比较有 raw 与 adjusted p，校正方法明确；
3. 没有插补；排除行数已记录；
4. `result.json`、`report.md`、`analysis_results.csv`、`descriptive_statistics.csv`、`assumption_checks.csv`、`coefficients.csv`、`posthoc.csv`、`data_quality.json`、`verification.json` 存在且内部一致；
5. `result.json.case_id` 与 `output_contract` 必需字段齐全；无未解析 `{{...}}` 占位符；
6. 报告/表格中的单位、`analyst_notes`、效应量 CI 与实际分析一致；非参数效应量也报告 CI；
7. 结论没有超出数据设计（尤其是横断面/观察性数据）。

案例要求的额外图表/数据库查询结果应保留在同一输出目录，并在计划/报告中说明来源；不得用预制答案冒充实际运行。
