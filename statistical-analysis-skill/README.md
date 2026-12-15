# Statistical Analysis Skill — 使用与方法说明

版本：**1.1.0**（计划格式 `stats-analysis-plan/1`；结果格式 `stats-analysis-result/1`）

这是一个供 Agent 调用的「统计分析与结果解读」Skill。它把科研数据变成可复核的流程：

**输入检查 → 明确写入的 analysis plan → 数据/假设检查 → 检验选择 → 效应量与置信区间 → 结果解释 → 机械核验与证据文件**。

重点避免以下常见错误：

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
├── GITHUB_URL.txt                   # 公开作品目录链接
├── requirements.txt                 # pandas/numpy 必需，SciPy/Excel 可选
├── scripts/
│   └── stats_analysis.py            # 数据/数据库探查、分析、报告、验证
├── references/
│   ├── analysis_plan_schema.md      # plan 全部字段
│   ├── method_selection.md          # 方法决策树/假设/效应量/解释
│   ├── reporting_checklist.md       # 交付前自查
│   └── output_contract_template.md  # result.json 与契约适配
├── examples/
│   ├── README.md                    # 示例说明
│   ├── case.json / task.md / iris.csv
│   ├── plan.json
│   └── output/                      # 实际运行生成的示例输出
└── tests/
    └── selftest.py                  # 26 项合成数据、契约与 SQLite 回归检查
```

## 2. 依赖与安装

- Python 3.10+
- **pandas、numpy**（必需）
- 可选：**scipy**（Shapiro-Wilk 等精确分布实现；无 SciPy 时使用内置 t/F/χ²/正态函数与明确标注的回退）
- 可选：openpyxl（.xlsx 输入）
- 无网络请求；bootstrap 使用固定 seed `20261214`；所有输入读取均为只读（SQLite 使用 `mode=ro`，仅允许 SELECT/WITH）。

```bash
python3 -m pip install pandas numpy
# 可选：
python3 -m pip install scipy openpyxl
```

## 3. 运行方式

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
mkdir -p "$WORK" "$OUT"

# 1) 探查输入、数据/数据库结构、输出契约候选，写 case_profile.json
python3 "$SKILL_DIR/scripts/stats_analysis.py" inspect \
  --case /input/case.json --work "$WORK"

# 2) 按 case/task/契约写 analysis_plan.json 后执行
python3 "$SKILL_DIR/scripts/stats_analysis.py" run \
  --case /input/case.json --plan "$WORK/analysis_plan.json" \
  --out "$OUT" --work "$WORK"

# 3) 重新核对输出文件哈希、契约字段/文件与契约别名
python3 "$SKILL_DIR/scripts/stats_analysis.py" verify \
  --result "$OUT/result.json" --out "$WORK/verification_recheck.json"

# 4) 可选：运行随包回归检查（合成数据，不访问网络）
python3 "$SKILL_DIR/tests/selftest.py"
```

`run` 的输出可能为 `completed` / `partial` / `failed`。**只有所有声明的分析完成、契约字段/文件齐全、内部验证通过才是 completed。** `verify` 返回非零表示复核失败。

**资源接口注意：** `inspect` 会给文件打 `EXAMPLE/INTERFACE`、`metadata`、`referenced` 标记，并给出 `recommended_source`。`synthetic-public-interface` 是接口示例，不是正式案例数据；当真实数据文件或 SQLite 存在时，自动推荐/缺省来源会跳过示例与元数据。最终仍应以 `/input/task.md`、`case.json` 的明确说明为准。

## 4. 输入

- `case.json`（含 case_id、任务说明、数据/字典/输出契约）和 `task.md`；
- CSV/TSV/文本、JSON、Excel；或实际 SQLite 数据库（只读 SELECT/WITH）；
- 数据字典中的字段语义、单位、缺失码、主键/批次/配对/时间结构。

`inspect` 输出文件清单、CSV 行/列/缺失、SQLite 表/字段/行数、`output_contract` 候选、JSON 内嵌表候选、`recommended_source`；文件清单会标出示例接口与元数据。

## 5. 计划

支持五类分析：`describe`、`compare`、`correlate`、`regress`、`crosstab`。一个计划可包含多个分析；每个分析记录自己的完整案例 n、假设检查、方法、统计量、效应量、CI、raw/调整 p 和解释。

关键约定：

- **不插补**；缺失/无效值保留在质量报告中，每个分析按自身变量 complete-case，并记录排除行数。
- 默认只**标记**异常与重复，不删除；只有 plan 明确指定才剔除/盖帽/winsorize。
- 比较方法：两组独立按正态性/方差齐性选择 Student/Welch/Mann-Whitney；多组选择 ANOVA/Welch ANOVA/Kruskal-Wallis；配对按差值分布选择 paired t/Wilcoxon。
- 事后/多对比较默认 Holm；可指定 BH/Bonferroni/none。
- 效应量：Hedges' g、Cohen's dz、η²/ω²、ε²、rank-biserial、matched-pairs rank-biserial、Pearson r/Spearman ρ、Cramér's V、OR；除 ω² 外的区间均以固定 seed bootstrap/Fisher z 给出（详见 §6）。
- 回归：OLS + 系数/CI/标准化系数/VIF/Breusch-Pagan/残差正态/Cook's D；可选 HC3。秩亏直接失败，不静默丢协变量。
- 分类关联：χ²、期望频数、Cramér's V + bootstrap CI；2×2 给 Fisher exact 和 OR/CI。
- **单位与叙事（可选但建议）**：plan 顶层 `units`（变量 → 单位）、`analyst_notes`（case 级研究解释/实际意义/单位说明）；analysis 级 `unit`、`interpretation_note`。引擎会把这些写入 result、报告和描述统计表，不会伪装成自动计算结果。
- 分析解释严格区分统计显著与实际重要性、关联与因果，并保留假设检查、排除/n、不确定性与限制。

完整字段见 `references/analysis_plan_schema.md`。

## 6. 效应量、CI 与复算

- 组均值/均值差/配对差：t 分布 95% CI；非参数中位数差：重抽样 percentile 95% CI。
- Hedges' g / Cohen's dz：固定 seed bootstrap 百分位 CI；η²：bootstrap CI（ω² 为点估计）；ε²、rank-biserial、matched-pairs rank-biserial：1000–2000 次 bootstrap 百分位 CI。
- Pearson/Spearman：Fisher z 近似 CI；OR：Haldane 修正的 log-OR CI；Cramér's V：行重抽样 bootstrap CI。
- 事后比较/多对相关保留 raw 与 adjusted p；Welch 事后使用 Welch t，ANOVA 事后使用 pooled t，Kruskal 事后使用 Mann-Whitney/Holm。
- 所有区间均为估计不确定性，不是个体取值范围；报告明确单位、方向与 CI 含义。
- bootstrap 结果在 `result.json` 中记录 `reps/seed`，便于复算。

## 7. 输出

| 文件 | 内容 |
|---|---|
| `result.json` | 主结果：case_id、status、summary、analyses、effect_sizes、assumptions、data_quality、sources、uncertainties、limitations、rules、provenance、outputs、verification；有 output_contract 时也复制契约 |
| `report.md` | 人读报告：来源/哈希、数据准备、逐组描述统计、方法、n、统计量/df/p、效应量/CI、假设、事后、系数、解释、限制、 analyst notes |
| `analysis_results.csv` | 每个分析/每对相关/每个模型的扁平结果表（describe 另有下表） |
| `descriptive_statistics.csv` | 描述统计明细：描述分析与比较分析的分组均值、SD、中位数、分位数、均值 CI、偏度/峰度与单位 |
| `assumption_checks.csv` | 正态性/方差齐性/回归诊断等 |
| `coefficients.csv` | 回归系数（classical 与 HC3） |
| `posthoc.csv` | 事后比较：raw/调整 p、效应量/CI、估计值/CI |
| `data_quality.json` / `data_quality_columns.csv` | 行数、列缺失/类型/唯一值、重复/异常、清洗记录 |
| `cleaned_data.csv` | 经过声明的数据准备后供分析的表（含 `_row_id`） |
| `figures/*.svg` | 组间箱线图、散点图、回归诊断图；SVG 为文本，可直接预览/嵌入 |
| `run.log` / `verification.json` | 运行日志；逐项校验、契约字段/文件和 result.json 的 sha256 |

`verification.json` 检查：case_id、分析完成数、p 值范围、CI 包含点估计、输出文件、契约字段、契约文件、契约文件别名完整性，以及篡改检测（`verify` 重新核对）。失败时状态为 partial/failed。

## 8. 输出契约适配

1. 从 case.json/plan 中递归提取 `required_fields`/`fields`/`properties`/`required` 与 `required_files`/`outputs` 等声明（不会把嵌套 JSON Schema 字段误当作顶层字段）。若契约单独保存为 JSON，可使用 `output_contract_path`；没有嵌入时也会识别唯一的 `*contract*.json`（排除 example/template）；Markdown 契约需由 Agent 提取字段/文件要求写入 plan。
2. 复制契约对象到 `result.output_contract`，对缺失顶层字段先建占位并记录 `contract_gaps`；支持 `result_extra` 与 `result_template_path` 做显式映射。
3. 自动填充 `cleaned_rows`、`missing_cells`、`analysis_count`、`completed_analyses`、`effect_sizes`、`assumptions` 等常见别名。
4. 对明显同义的契约文件名自动建立显式别名（如 `cleaned.csv` → `cleaned_data.csv`、`assumptions.csv` → `assumption_checks.csv`、`stats.csv` → `analysis_results.csv`、`descriptives.csv` → `descriptive_statistics.csv`），并记录映射与哈希；未知文件名仍如实报告缺失。
5. `verify` 会重新核对契约字段/文件、别名哈希与结果结构；不会用“手改报告”掩盖契约缺口。

## 9. 示例与自测

`examples/` 使用公开的 **Bezdek-corrected Iris 快照**（明确标注为示例，不是正式案例）。运行：

```bash
python3 scripts/stats_analysis.py run \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/iris_work
```

示例实际选择 Welch ANOVA（正态性可接受但方差齐性不满足），p≈2.7e-66，η²≈0.941（bootstrap 95% CI≈0.929–0.956），三组事后比较经 Holm 校正均显著；重复行仅标记未删除，异常点仅标记。详细数字以 `examples/output/result.json` 为准。

`tests/selftest.py` 实际通过 **26 项**检查：运行与验证、case_id/units/notes、契约文件与字段别名、描述统计表与单位、Mann-Whitney 效应量/中位数差 CI、SQLite 查询、外部 `output-contract.json` 自动识别、来源推荐跳过接口示例、`verify` 篡改检测。示例中的数据集仅用于方法展示，不构成官方答案。

开发阶段另用公开 UCI Concrete（1030 行）、Iris（150 行 Bezdek 版本）、Wine（178 行）和真实 SQLite 查询做过本地冒烟测试，并与 SciPy/NumPy 独立复算核对 ANOVA、回归、相关、列联表和各新 CI；这些公开数据**不放入提交 Skill**，也不声称官方得分。

## 10. 适用条件与限制

**适用**：独立/配对组比较、多组比较、相关、线性回归、列联表、描述统计、SQLite 查询与结果解释；CSV/TSV/JSON/Excel/SQLite 等表格。

**不适用**：实验设计/样本量估算、因果识别、复杂混合模型/纵向模型/生存分析/多重插补、机器学习预测、论文写作和出版级排版（这些需要专门方法或人工确认）。

引擎不会把观察性关联解释成因果；不会用插补填缺失；不会自动删除异常值；不会掩盖失败分析。若题面要求复杂模型（混合效应、GEE、生存、路径分析、多重插补等），Agent 应在 Skill 计划外用环境已有工具显式实现，并保留代码/版本/敏感性分析，而不是硬套本引擎的近似。ANOVA 事后默认 pairwise t/Holm；若工单明确要求 Tukey/Games-Howell/Dunn，应由 Agent 在计划外补算并说明。

## 11. 版本与维护

- 版本 **1.1.0**（2026-12）：新增来源推荐与接口示例过滤、递归契约/别名适配、描述统计表、非参数与 Cramér's V CI、单位/分析者注记、二次 verify 复核；保留 1.0.0 的默认方法选择与数值计算。
- 修改引擎后：运行 `tests/selftest.py`、重跑 `examples/`，确认 `verification_passed=true`；删除任何 `__pycache__` 和临时文件。不要在 Skill 目录提交私人凭证或未授权数据。
- 示例中的 Iris 数据和输出是公开方法示范；正式效果以平台在相同输入/工具条件下运行基础 Agent 与本 Skill 的对照为准。
