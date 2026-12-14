---
name: multistep-data-analysis
description: >-
  Use when a research task asks for an end-to-end, reproducible multi-step
  analysis of tabular scientific data: read case.json/task.md and a data
  dictionary or output contract, audit and clean CSV/TSV/JSON/Excel/SQLite
  inputs without silent imputation, run assumption-aware descriptive and
  inferential analyses, generate publication-quality figures, execute
  read-only SQLite queries, and assemble a report whose numbers are traced to
  the same run. Produces result.json with all original output-contract fields
  plus stage results, plans, logs, code and verification evidence. 适用于科研
  数据的导入/字段对齐、清洗、统计检验、可视化、SQL 查询、报告数字回填和
  可复核证据；不适用于实验设计/因果推断、PDF/OCR 表格抽取或复杂混合模型。
---

# Analysis Forge — 多步骤科研数据分析

本 Skill 把「数据导入 → 口径/字段检查 → 清洗 → 统计假设与推断 → 图表 → 报告 → 复算证据」串成一条可执行的流程。它不是一个只输出结论的黑盒：每一步的输入、规则、结果、失败和限制都保留可回查的文件。

**核心入口：** `scripts/analysis_forge.py`  
**底层引擎：** `scripts/science_clean.py`（清洗/审计）、`scripts/stats_analysis.py`（统计）、`scripts/stat_core.py`（共享统计核心）、`scripts/figure_forge.py`（图表）。

## 适用与边界

**适用：**
- 科研表格（CSV/TSV/JSON/Excel/SQLite）的字段核对、缺失/重复/异常处理、显式清洗；
- 描述统计、组间/配对比较、方差/分布假设检查、相关、回归、列联表、效应量、CI、多重比较；
- 按数据形态选图、可视化、图注、色觉/灰度可读性、SVG/PDF/≥300 dpi 导出；
- SQLite 只读查询、查询结果导出与 schema 记录；
- 把阶段结果合并成一份可回到原始数据行、代码和阶段的报告与 `result.json`。

**不适用 / 不要假装适用：**
- 实验设计、随机化、因果识别；观察性数据的关联不能写成因果；
- PDF/OCR 表格抽取（如题面给 PDF，先用运行环境可用的工具提取为工作区 CSV，记录页码/表号并检查抽取结果；本 Skill 不内置 OCR）；
- 复杂混合模型、生存分析、多重插补、贝叶斯层次模型；这些需在阶段计划外实现并保留独立代码/证据，不能套用近似结果；
- 图像/显微照片、三维模型、交互仪表盘。

## 不可违反的规则

1. **先读再算。** 必读 `/input/case.json`、`/input/task.md`；若有 `environment/resources.yaml`、数据字典、清洗工单、`output_contract` 也读。不要在没看实际表头/单位/字段语义时写计划。
2. **保持口径链。** 清洗输出是后续统计/图表的唯一数据源，除非明确写 `use_cleaned: false` 或 `source_override`；报告中的数字必须来自同一次运行，不能手工另抄一份。
3. **不静默改数据。** 缺失、无效值、重复、异常、越界、查询失败都必须记录在阶段结果、审计/变更文件、`uncertainties` 和 `limitations` 中。清洗引擎不允许插补；只有工单/任务明确要求时才删除/置空/盖帽，并记录原始值。
4. **先检查假设，再选统计方法。** 写明分组/配对/时间结构、单位、样本量、有效观测和各分析排除行数；不能因为两列是数值就套 t 检验。
5. **图和数字必须可追溯。** 图表计划写明图型选择和编码；每个数值轴有变量名和单位（或显式“无量纲”）；误差线定义、n、检验/校正、p 值、色标范围和图注要完整。不得编造显著性、误差线或图像。
6. **输出契约是硬约束。** 最终 `result.json` 必须包含原始 `output_contract` 的全部字段和 `case_id`；必要时用 `contract_map`（字段）和 `file_map`（文件）引用真实阶段结果，不能手改结果绕过检查。
7. **阶段契约与最终契约分离。** Analysis Forge 把阶段引擎的输出契约置空，避免子阶段因为缺少“其他阶段的字段”而误报 partial；原始 `case.json.output_contract` 由总流程最后统一检查。阶段自己的验证仍在 `<out>/<stage>/result.json`。
8. **失败要显式。** 阶段失败、契约缺字段/文件、查询错误、缺字体、空表、缺列、类型不符、权限问题、零方差、样本不足都必须保留在 `status=partial/failed`、`contract_gaps`、`uncertainties` 和报告里；不要用一份漂亮的截图替代可复算结果。
9. **只提交可运行 Skill，不交预制答案。** 不把示例输出冒充固定案例结果；示例必须明确标“示例/非官方”。不能在提交包中写账号密码、PAT、API Key。
10. **资源限制。** Skill 最多 50 个 UTF-8 文本文件；单文件 ≤500KB；总计 ≤2MB；无符号链接。运行时产物可以是二进制（图/数据库导出），但 Skill 包只放文本。

## 目录

| 路径 | 用途 |
|---|---|
| `scripts/analysis_forge.py` | 总编排：inspect / run / verify；串联阶段、合并结果、报告、契约、清单和验证 |
| `scripts/science_clean.py` | 保守清洗、逐单元格审计、质量报告（纯标准库；xlsx 需 openpyxl） |
| `scripts/stats_analysis.py` | 统计 CLI（调用共享核心 `stat_core.py`；pandas/numpy，SciPy 可选） |
| `scripts/stat_core.py` | 共享统计/数据读取/检查核心；也是 `stats_analysis.py` 的实现 |
| `scripts/figure_forge.py` | 图表引擎：inspect/suggest/run/verify；matplotlib |
| `references/pipeline_plan_schema.md` | **本 Skill 的工作流计划完整字段**（必读） |
| `references/clean_plan_schema.md` | 清洗阶段计划字段 |
| `references/cleaning_playbook.md` | 清洗条款映射、常见坑、人工审核清单 |
| `references/analysis_plan_schema.md` | 统计阶段计划字段与支持的检验 |
| `references/method_selection.md` | 方法选择/假设/效应量/CI/常见误用 |
| `references/reporting_checklist.md` | 统计结果解释和交付前自查 |
| `references/figure_plan_schema.md` | 图表阶段计划字段 |
| `references/chart_selection.md` | 图型选择决策树与误用 |
| `references/encoding_accessibility.md` | 视觉编码、色觉/灰度、可访问性 |
| `references/caption_statistics.md` | 误差线、n、统计标注、图注模板 |
| `references/journal_export.md` | 主题、尺寸、dpi、SVG/PDF/字体 |
| `references/qa_checklist.md` | 图表交付前自查 |
| `references/output_contract_template.md` | 合并结果字段、契约映射、输出文件 |
| `references/data_dictionary_template.csv` / `missing_codes.csv` / `unit_conversions.csv` | 字典/缺失码/单位参考 |
| `examples/` | 公开 Iris 的**示例**输入、阶段计划、工作流、模板和示意输出（非正式案例） |

依赖：Python 3.10+、pandas、numpy、matplotlib；SciPy、Pillow、openpyxl 可选。运行时环境通常由 `scientific-python` 提供。清洗引擎读 CSV/TSV/JSON 只需标准库；Excel 需 openpyxl。

## 快速开始（官方运行环境）

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
mkdir -p "$WORK" "$OUT"

# 1) 读取 case/task/契约；每个底层引擎的候选/字典/表结构都汇总到工作区
python3 "$SKILL_DIR/scripts/analysis_forge.py" inspect \
  --case /input/case.json --work "$WORK"

# 2) 读 /input/task.md、数据字典/工单和 output_contract，决定需要的阶段
#    - 清洁计划参考 references/clean_plan_schema.md
#    - 统计计划参考 references/analysis_plan_schema.md
#    - 图表计划参考 references/figure_plan_schema.md
#    - 工作流计划参考 references/pipeline_plan_schema.md
#    每个阶段计划必须以实际列名、单位、分组/配对设计和任务为准，不能照抄示例变量。

# 3) 写 stage plans 和 workflow plan，再运行整条链
python3 "$SKILL_DIR/scripts/analysis_forge.py" run \
  --case /input/case.json --plan "$WORK/workflow_plan.json" \
  --out "$OUT" --work "$WORK"

# 4) 重新核对阶段结果、报告、哈希和最终契约
python3 "$SKILL_DIR/scripts/analysis_forge.py" verify \
  --case /input/case.json --result "$OUT/result.json" \
  --out "$WORK/pipeline_verification_recheck.json"
```

运行后先看终端输出的：

```text
case_id: ...
status: completed|partial|failed
verification_passed: true|false
stages: clean=completed, stats=completed, figures=completed
```

`result.json` 已写出不代表完成：只有 `status=completed` 且 `verification_passed=true` 才是完整交付。`partial`/`failed` 时按 `contract_gaps`、`uncertainties`、阶段日志和阶段 `verification` 定位。

## 多步骤设计

一个工作流是一条有依赖的流水线，不是“每个引擎各跑一次再随便拼”。推荐顺序：

1. **clean**：读取原始表，按实际数据字典/工单设置列映射、缺失码、单位、QC、去重和异常规则；输出 `cleaned.csv` 与审计。
2. **stats**：默认 `use_cleaned: true`，对清洗后的数据做描述/比较/相关/回归/列联表；每个分析对自身变量做完整观测，记录排除行数，保留假设检查、效应量和多重校正。
3. **figures**：默认 `use_cleaned: true`，把统计问题和数据形态对应到图型；写出图、图注、绘图数据和代码。没有 clean 阶段时可从原表/查询结果作图，但要明确写 `use_cleaned: false` 或 `source_override`。
4. **sql**（按需）：只读查询数据库，写查询结果 CSV、列名/行数、错误、schema、数据库哈希；需要在查询结果上继续分析时，后续阶段用 `source_override` 指向该 CSV。
5. **report**：`analysis_forge.py` 自动汇总清洗质量报告、统计报告、图注、SQL 结果、证据和限制。需要特定格式时写 Markdown 模板；数字通过占位符从同一次运行回填。

### 用 `inspect` 确认输入，而不是猜

`inspect` 会：

- 读取 case/task/输出契约、候选 CSV/JSON/SQLite/字典/工单；
- 调用底层引擎的 inspect，把候选表、字段、行数、SQLite schema、输出契约候选集中在 `work/pipeline_profile.json`；
- 打印 `required_fields` 和 `required_files`，供你写阶段计划。

如果实际文件、列名或字典与计划不一致，阶段应失败或给出数据质量标记；不要为了让程序跑通而改 task 或编造列。

## 阶段 1：清洗（clean）

使用 `science_clean.py` 的计划格式（完整字段见 `references/clean_plan_schema.md`）。要点：

- **默认保守**：缺失/无效置空并记录；QC 越界只标记；统计离群只标记；去重只有在计划给出真实主键和动作时才执行。
- **不插补**：清洗引擎没有插补实现。输出空值/原值，审计保留。
- **缺失语义**：`missing_tokens`（如 `ND`, `<LOD`, 空字符串, sentinel）可附原因；真值 0 不应当缺失码。
- **单位/类型**：需要时使用列级 `unit` 与 `parse`；没有依据不猜因子。
- **去重**：确实需要时给出真实键（含批次/日期等区分字段）和 `keep`；没有明确要求时只 `action: "flag"`。
- **异常**：`anomalies` 永远是标记；任务要求删除/盖帽必须在计划/工单中有明确依据，并在报告中交代。
- **输出**：`cleaned.csv`、`raw_snapshot.csv`、`audit.csv`、`changes.csv`、`record_status.csv`、`quality_report.json/md`、`issue_counts.csv`、`rules_applied.json`、`result.json`、`verification.json`。

如果任务只做清洗，可以只运行 clean 阶段；但最终契约仍由总流程核对。若还需统计/图表，后续阶段默认消费清洗表。

## 阶段 2：统计（stats）

使用 `stats_analysis.py` 的计划格式（`references/analysis_plan_schema.md`），支持：

- `describe`：分组/总体描述、n、均值/SD/SE/CI/中位数/IQR/极值/偏度/峰度；
- `compare`：两组的 Student/Welch/Mann-Whitney，多组的 ANOVA/Welch ANOVA/Kruskal，配对 t/Wilcoxon；自动或显式方法，效应量与 95% CI，事后 Holm/BH/Bonferroni；
- `correlate`：Pearson/Spearman（auto 按正态性），成对 n、r/rho、CI、raw/adjusted p；
- `regress`：OLS，哑变量、R²/adj R²、整体 F、系数/CI/HC3、VIF、残差/影响点；
- `crosstab`：列联表、χ²、期望频数、Cramér's V、2×2 Fisher/OR。

写计划前必须确定：结局/预测变量、独立/配对、分组水平、单位、样本量、缺失/删除机制、假设、是否多重比较。不要一次对所有列盲目跑所有检验。`describe` 和 `compare` 的输出通常已进入 report/CSV；报告解释不能超出设计。

## 阶段 3：图表（figures）

使用 `figure_forge.py` 的计划格式（`references/figure_plan_schema.md`）。要点：

- 先回答“图要说明什么”，再选图型：分布、比较、相关、趋势、构成、多变量；无序分类比较不用饼图；连续分布不要只画均值柱；时间趋势不用并列柱。
- 每个 panel 定义 `data`（x/y/hue/id/分面）、`labels`、误差线、显著性、图注；图上的每个元素在 `figure_data/`、`figure_map/`、`result.json` 中可追溯。
- 默认色觉友好配色 + 形状/线型/hatch 冗余；灰度/CVD 模拟差异、图例、轴名、单位、n、显著性、面板编号、导出 dpi/尺寸和第 3 方不可见字重处理必须通过检查。
- 示例/生产计划可以使用 SVG/PDF/PNG/JPEG/TIFF；注意选中的图要满足 output_contract 的文件名/路径。

## 阶段 4：SQL（可选）

在 workflow `stages` 中加 `engine: "sql"`，提供 `database` 与 `queries`；见 `references/pipeline_plan_schema.md` 第 4 节。只读 SELECT/WITH；失败保留错误、schema/数据库哈希，不静默用空结果替代。查询结果 CSV 可用于后续阶段（`source_override`）或单独报告。

## 阶段 5：报告、契约与证据

- 自动报告：工作流摘要 → 清洗质量报告 → 统计报告 → 图表/图注 → SQL → 证据/复现 → 限制/不确定。子阶段的原生报告被嵌入，数字来自同一次运行。
- 自定义报告：`report.template_path`，支持 `{{result...}}`、`{{stats...}}`、`{{reports.clean}}` 等；未解析的占位符会导致 `partial`，不要交付。
- 最终 `result.json` 包含原始 `output_contract`、`case_id`、阶段完整结果、阶段与最终验证、`contract_gaps`、日志/代码/清单、`outputs` 哈希。
- 重点保留：原始快照、清洗规则/变更、阶段计划和代码、报告、`verification.json`、`workflow_plan.json`、`workflow_manifest.json`、`run.log`、`source_snapshot`/`cleaned.csv`。

## 输出契约适配（务必先看）

1. 用 `inspect` 看 `required_fields`、`required_files`；
2. 确保最终 `result.json` 存在所有字段；常见字段自动提供，不常见字段用 `contract_map` 从真实结果引用；
3. 文件缺失时优先在阶段输出中同名查找（wrapper 会自动查找/复制），复杂文件名用 `file_map`；
4. 清洗/统计/图表阶段自己的计划可以先不处理全局契约（wrapper 会清空阶段契约），最终契约由 wrapper 检查；
5. 修正计划并重跑整个工作流，不要手改 `result.json`、报告或验证文件。

## 失败与恢复

| 情况 | 期望行为 |
|---|---|
| case.json/task.md 缺失 | 立即报错，不创建伪造数据 |
| 空表/只有表头/全列缺失 | 阶段结果保留空表/0 行、质量信息和不确定性；不要编造 |
| 计划列名不存在 | 阶段失败/标记；按 inspect 的实际表头修计划 |
| 类型不符/编码错误 | 保留原始/错误；不静默转换 |
| SQL 只读查询失败 | 保留 SQL、错误、schema 和退出状态；阶段 partial/failed |
| 样本不足/零方差/共线 | 检验/回归不可估计时失败或警告；不要补假 p 值 |
| 缺字体/缺 matplotlib/导出失败 | 记录并降级可用格式；不能假称图已正确生成 |
| 契约缺字段/文件 | `contract_gaps` + `partial`；用 contract_map/file_map 修复后重跑 |
| 报告模板占位符错误 | 报告显示 `[UNRESOLVED: ...]` 且最终 partial；修模板或映射后重跑 |

## 结束前自查

- [ ] `case_id` 与 `status`、`summary`、原始 `output_contract` 全部在 `result.json`；
- [ ] 每个阶段的状态、验证、输入/输出、排除/缺失规则可追溯；必需阶段 completed；
- [ ] 所有声明的契约字段和文件存在；没有 `{{...}}` 或 `[UNRESOLVED: ...]` 占位；
- [ ] 数字、统计量、p 值、n、误差定义、图注与报告一致；没有手改结果；
- [ ] 清洗不插补、不静默删除；异常/重复/缺失决策有依据；
- [ ] 图型匹配数据；图有单位、图例/色标、面板编号、可访问性检查；
- [ ] SQL 只读、错误/schema 保留；没有连接凭据或私密信息写入结果；
- [ ] 代码、计划、日志、哈希、验证、示例说明与实际版本一致；
- [ ] 没有把公开示例冒充官方固定案例，也没有编造官方得分。

## 示例

`examples/` 是一个公开 Iris 的**多步骤示例**（非官方固定案例）：

- 3 个阶段：clean → stats → figures；stats/figures 通过 `use_cleaned: true` 消费清洗表；
- stats：describe、compare、correlate、regress；
- figures：2×2 多面板；
- 一个模板报告：`{{clean.summary.rows_out}}`、`{{stats.analyses[1].primary_test.p|:.3g}}` 等数字由同一次运行回填；
- `examples/output/` 只保留示意输出的一部分文件以保持提交包全是文本；具体运行会生成完整阶段证据。

## 运行约束

运行时工作目录为 `/app/work`，最终输出在 `/app/output`；不要覆盖输入文件。Skill 自身保持在 50 个文本文件 / 500KB 单个 / 2MB 总量 / 无符号链接的限制内。示例中的输出和数字都是公开演示数据，不是官方隐藏案例结果。每次案例的具体输出以实际运行生成的 `result.json` 和阶段证据为准。
