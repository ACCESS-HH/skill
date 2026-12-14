# Statistical Analysis Skill — 使用与方法说明

版本：**1.0.0**（计划格式 `stats-analysis-plan/1`；结果格式 `stats-analysis-result/1`）

这是一个供 Agent 调用的「统计分析与结果解读」Skill。它把科研数据处理成**显式计划 → 数据/假设检查 → 选择检验 → 效应量与置信区间 → 结果解释 → 机械验证**的可复跑流程，重点避免以下常见错误：

- 看到两列数值就直接套 t 检验，不检查独立/配对结构、正态性和方差齐性；
- 把缺失当 0、把重复当新增样本、把异常值直接删除；
- 只报 p 值，不报效应量、置信区间和实际意义；
- 多组/多个终点不校正，通过反复换方法凑显著；
- 报告数字与 `result.json`/代码输出不一致，无法复跑。

## 1. 文件结构

```text
├── SKILL.md                         # Agent 入口
├── README.md                        # 本文件
├── SUBMISSION.md                    # 好任务 / 好作品 / 好效果
├── requirements.txt                 # pandas/numpy 必需，SciPy/Excel 可选
├── scripts/
│   └── stats_analysis.py            # 数据/数据库探查、分析、报告、验证
├── references/
│   ├── analysis_plan_schema.md      # plan 全部字段
│   ├── method_selection.md          # 方法决策树/假设/效应量/解释
│   ├── reporting_checklist.md       # 交付前自查
│   └── output_contract_template.md  # result.json 与契约适配
└── examples/
    ├── README.md
    ├── case.json / task.md / iris.csv / plan.json
    └── output/                      # 实际运行生成的示例输出
```

## 2. 依赖与安装

- Python 3.10+
- **pandas、numpy**（必需）
- 可选：**scipy**（获得 Shapiro-Wilk、精确 Tukey 等；无 SciPy 时引擎使用内置 t/F/χ² 分布函数和 Jarque-Bera/Levene 替代，并在结果中标注回退）
- 可选：openpyxl（.xlsx 输入）
- 无网络请求、无随机未记录性；bootstrap 固定 seed `20261214`。

```bash
python3 -m pip install pandas numpy
# 可选：
python3 -m pip install scipy openpyxl
```

作为 Skill 使用时，把本目录安装为 `/skills/weekly-skill`（或 Skill 扫描目录）；入口为 `SKILL.md`。

## 3. 运行方式

```bash
# 探查 /input/case.json 和输入目录，写 case_profile.json
python3 scripts/stats_analysis.py inspect --case /input/case.json --work /app/work

# 按 case/task/契约写 analysis_plan.json 后执行
python3 scripts/stats_analysis.py run \
  --case /input/case.json --plan /app/work/analysis_plan.json \
  --out /app/output --work /app/work

# 重新核对输出/哈希/契约
python3 scripts/stats_analysis.py verify \
  --result /app/output/result.json --out /app/work/verification_recheck.json
```

`run` 的输出可能为 `completed` / `partial` / `failed`。**只有所有声明的分析完成、契约字段/文件齐全、内部验证通过才是 completed。**

## 4. 输入

- `case.json`（含 case_id、任务说明、数据/字典/输出契约）和 `task.md`；
- CSV/TSV/文本、JSON、Excel；或实际 SQLite 数据库（只读 SELECT/WITH）；
- 数据字典中的字段语义、单位、缺失码、主键/批次/配对/时间结构。

`inspect` 会输出文件清单、CSV 行/列/缺失、SQLite 表/字段/行数、`output_contract` 候选和 JSON 内嵌表候选。

## 5. 计划

支持五类分析：`describe`、`compare`、`correlate`、`regress`、`crosstab`。一个计划可包含多个分析；每个分析记录自己的完整案例 n、假设检查、方法、统计量、效应量、CI、raw/调整 p 和解释。

关键约定：

- **不插补**；缺失/无效值保留在质量报告中，每个分析按自身变量 complete-case，并记录排除行数。
- 默认只**标记**异常与重复，不删除；只有 plan 明确指定才剔除/盖帽/winsorize。
- 比较方法：两组独立按正态性/方差齐性选择 Student/Welch/Mann-Whitney；多组选择 ANOVA/Welch ANOVA/Kruskal-Wallis；配对按差值分布选择 paired t/Wilcoxon。
- 事后/多对比较默认 Holm；可指定 BH/Bonferroni/none。
- 效应量：Hedges' g、Cohen's dz、eta²/omega²、epsilon²、rank-biserial、Pearson r/Spearman rho、Cramér's V、OR；默认给 95% CI（相关用 Fisher z，效应量用固定 seed bootstrap）。
- 回归：OLS + 系数/CI/标准化系数/VIF/Breusch-Pagan/残差正态/Cook's D；可选 HC3。秩亏直接失败，不静默丢协变量。
- 分类关联：χ²、期望频数、Cramér's V；2×2 给 Fisher exact 和 OR/CI。

完整字段见 `references/analysis_plan_schema.md`。

## 6. 输出

| 文件 | 内容 |
|---|---|
| `result.json` | 主结果：case_id、status、summary、analyses、effect_sizes、assumptions、data_quality、uncertainties、limitations、outputs、provenance、verification；有 output_contract 时也复制契约 |
| `report.md` | 人读报告：方法、n、统计量/df/p、效应量/CI、假设、事后、系数、解释、限制 |
| `analysis_results.csv` | 每个分析/每对相关/每个模型的扁平结果表 |
| `assumption_checks.csv` | 正态性/方差齐性/回归诊断等 |
| `coefficients.csv` | 回归系数（classical 与 HC3） |
| `posthoc.csv` | 事后比较：raw/调整 p、效应量/CI |
| `data_quality.json` / `data_quality_columns.csv` | 行数、列缺失/类型/唯一值、重复/异常、清洗记录 |
| `cleaned_data.csv` | 经过声明的数据准备后供分析的表（含 `_row_id`） |
| `figures/*.svg` | 组间箱线图、散点图；SVG 为文本，可直接预览/嵌入 |
| `run.log` / `verification.json` | 运行日志、逐项校验与 result.json 的 sha256 |

`verification.json` 检查：case_id、分析完成数、p 值范围、CI 包含点估计、输出文件存在、契约文件、报告文件。失败时状态为 partial/failed。

## 7. 适用条件与限制

**适用**：独立/配对组比较、多组比较、相关、线性回归、列联表、描述统计与结果解释；CSV/JSON/SQLite 等表格。  
**不适用**：实验设计/样本量估算、因果识别、复杂混合模型/纵向模型/生存分析/多重插补、机器学习预测、论文写作和出版级排版（这些需要专门方法或人工确认）。

引擎不会把观察性关联解释成因果；不会用插补填缺失；不会自动删除异常值；不会掩盖失败分析。若题面要求复杂模型（混合效应、GEE、生存、路径分析、多重插补等），Agent 应在 Skill 计划外用环境已有工具显式实现，并保留代码/版本/敏感性分析，而不是硬套本引擎的近似。

## 8. 示例

`examples/` 使用公开的 **Bezdek-corrected Iris 快照**（明确标注为示例，不是正式案例）。运行：

```bash
python3 scripts/stats_analysis.py run \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/iris_work
```

示例实际选择 Welch ANOVA（正态性可接受但方差齐性不满足），p≈2.7e-66，eta²≈0.941（bootstrap 95% CI≈0.929–0.956），三组事后比较经 Holm 校正均显著；重复行仅标记未删除，sepal_width 异常点仅标记。详细数字以 `examples/output/result.json` 为准。

## 9. 验证与维护

- 版本 1.0.0（2026-12）；计划/结果 `schema_version` 见 JSON。
- 引擎使用内部 t/F/χ²/正态分布实现；若环境有 SciPy，则 Shapiro-Wilk 和 Tukey 等优先用 SciPy，并在 `provenance.scipy_available` 记录。仅依赖 pandas/numpy 也可以运行核心流程。
- 修改引擎后重跑 `examples/` 并确认 `verification_passed=true`；不要在 Skill 目录提交 `__pycache__` 或私人凭证。
- 数据字典、单位换算/变量映射应由案例实际材料提供；示例中的数据是公开快照，不构成官方答案。
