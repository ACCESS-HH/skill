---
name: scientific-visualization
description: >-
  Use when a research task asks for publication-oriented data visualization:
  choosing a chart for the data/structure, mapping variables to position, length,
  colour, shape, size or facets, adding units and error-bar definitions, reporting
  sample sizes and statistical annotations, writing standalone captions, checking
  colour-vision/grayscale accessibility, and exporting vector or >=300 dpi figures.
  Reads CSV/TSV/JSON/Excel/SQLite inputs and produces figure files, a reproducible
  plan, plotting data/code, captions, result.json and verification evidence.
  适用于科研数据的图表选型、视觉编码、标注与图注、可读性检查、发表级导出和可复核证据。
---

# Figure Forge — 科研数据可视化

把「原始数据 → 数据口径 → 图表选择 → 视觉编码 → 标注/图注 → 发表级导出 → 可复核证据」做成一条可执行流程。核心引擎：`scripts/figure_forge.py`（matplotlib + pandas/numpy；统计/数据清洗复用 `scripts/stat_core.py`）。

**适用**：CSV/TSV/JSON/Excel/SQLite 表格的柱/箱/小提琴/散点/折线/直方图/ECDF/相关热图/一般热图/堆叠柱/配对图；分组比较、分布、相关、时间趋势、构成；期刊/报告规格导出；图注与统计标注。
**不适用**：实验设计、因果推断、复杂混合模型/生存分析、图像/显微照片排版、三维建模、互动仪表盘、论文全文写作。遇到这类任务应明确边界，不要用近似图冒充完整结果。

## 不可违反的规则

1. **先读题面、数据字典、字段语义、单位和 `output_contract`，再选图。** 不要看到数值列就默认柱状图；先确认数据类型（连续/分类/时间/多变量）、观测单位、独立/配对/重复结构、比较目的（分布、比较、相关、趋势、构成）和可用的图表要求。
2. **图型必须匹配数据结构。** 无序分类比较不用饼图；时间趋势不用并列柱；连续分布不用只有均值柱；多变量关系优先散点/热图；分类过多拆面板或合并，不要硬塞。参考 `references/chart_selection.md`。
3. **不插补、不静默删除。** `figure_forge` 只在数据准备阶段标记缺失、重复和异常；每个 panel 按自身变量完整个案处理并记录排除行数。不得用 0/均值填补缺失，不得未说明就删除重复/异常。
4. **图上的每个视觉元素必须对应源数据。** 位置、长度、颜色、形状、大小、分面映射必须在 `result.json` 的 `encodings`/`figure_data`/`figure_map` 中可追溯。不得手改导出图或图注数字使其与结果不一致。
5. **标注必须完整。** 每个数值坐标轴有变量名和单位或显式“无量纲”；有图例/色标；误差线写清 SD/SEM/95% CI/IQR；多组比较写清 n、检验方法、校正方法；多个 panel 有 A/B/C 面板编号。图注必须可脱离正文读懂。
6. **统计标注不能编造。** 只有计划启用 `significance` 时才添加；使用声明的方法、原始/校正 p 值和假设检查。显著性不是实际重要性，也不是因果证明；观察性图写关联，不写因果。
7. **可读性与可访问性。** 默认使用 Okabe–Ito 等色觉友好配色，并用形状/线型/图案作为第二编码；检查灰度亮度和色觉模拟差异。字体缺失、中文缺字、类别过多必须报告，不能假装渲染成功。
8. **发表级导出。** 目标为矢量（SVG/PDF）或 ≥300 dpi 位图；物理尺寸（mm）、字体嵌入/转曲、中文字体、字号下限、面板编号、白底和边距要符合目标。默认主题见 `references/journal_export.md`。
9. **保留可复现证据。** 输出包括 plan、源数据快照、清洗表、图数据表、绘图代码、图注、结果、校验与日志。不得只给“建议使用什么图”的文字而不生成图。
10. **诚实处理失败。** 数据缺失、样本不足、零方差、非法 log 轴、字体缺失、导出失败、SQLite 查询失败、输出契约缺字段/文件都要明确说明；无法完成时输出 partial/failed 和失败原因，不伪造图像或数值。

## 目录

| 路径 | 用途 |
|---|---|
| `scripts/figure_forge.py` | 主引擎：inspect / suggest / run / verify / themes |
| `scripts/stat_core.py` | 已验证的数据读取、清洗、正态/方差检查、检验和多重比较核心 |
| `references/figure_plan_schema.md` | figure plan 全部字段、图表类型、来源和契约适配 |
| `references/chart_selection.md` | 图型选择决策树、编码原则、常见误用 |
| `references/encoding_accessibility.md` | 位置/长度/颜色/形状/大小/分面、色盲/灰度与 QA |
| `references/caption_statistics.md` | 误差线定义、n、检验、显著性标记和图注模板 |
| `references/journal_export.md` | 主题、栏宽、dpi、字体、SVG/PDF/PNG、中文字体 |
| `references/qa_checklist.md` | 交付前逐项自查 |
| `references/output_contract_template.md` | result.json 字段、别名、输出契约适配 |
| `examples/` | 公开 Iris 多面板示例（明确标注非正式案例）；输入、计划、实际输出和代码 |

依赖：Python 3.10+、pandas、numpy、matplotlib；SciPy 可选（用于精确检验/Shapiro/Levene，缺失时有 `stat_core` 回退并标注）；Pillow 可选（JPEG/TIFF 和图像检查）；openpyxl 可选（xlsx）。运行时环境通常由 `scientific-python` 提供 matplotlib/SciPy。

## 快速开始（运行时路径）

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
mkdir -p "$WORK" "$OUT"

# 1) 读 /input/case.json、task.md、数据/字典/输出契约候选
python3 "$SKILL_DIR/scripts/figure_forge.py" inspect \
  --case /input/case.json --work "$WORK"

# 2) 可选：用启发式生成“待复核草稿计划”，不会自动当成最终答案
python3 "$SKILL_DIR/scripts/figure_forge.py" suggest \
  --case /input/case.json --work "$WORK" --plan-out "$WORK/suggested_plan.json"

# 3) 阅读输入和输出契约，按题目/数据字典写/修改 figure plan
#    （字段见 references/figure_plan_schema.md 和 examples/plan.json）

# 4) 生成图、图注、结果、数据/代码/校验
python3 "$SKILL_DIR/scripts/figure_forge.py" run \
  --case /input/case.json --plan "$WORK/figure_plan.json" \
  --out "$OUT" --work "$WORK"

# 5) 重新核对导出图、图注、哈希和契约
python3 "$SKILL_DIR/scripts/figure_forge.py" verify \
  --result "$OUT/result.json" --out "$WORK/verification_recheck.json"
```

`run` 后必须检查终端输出的 `status` 和所有 `CHECK FAILED`。`result.json` 存在不代表完成：`status` 为 `completed` 才表示所有声明的图、文件和内部验证通过；`partial`/`failed` 要如实保留。

## 运行步骤

### 1. inspect：确认真实输入与边界

用 `inspect` 看：

- `/input/case.json` 的 `case_id`、任务文本、输出契约（required fields/files）和字段字典；
- `task.md` 的要求、题目目标期刊/报告约束、图表要素；
- CSV/TSV/JSON/Excel 的真实列名、类型、缺失和行数；SQLite 的表、字段、行数和只读查询；
- 是否存在 `environment/resources.yaml`，以及本地无法下载的固定数据（如实记录，不编造数据或软件状态）。

`inspect` 写 `$WORK/case_profile.json`。不要在未查看数据字典的情况下猜单位、分组含义或缺失码。

### 2. 选择图型与视觉编码

先写清图要回答的问题，再选图。最低限度在 plan 里的 `rationale` 或 `question` 中说明：

- 为什么选这个图（分布/比较/相关/趋势/构成/多变量）；
- 为什么不选看起来顺手的替代（如无序分类不用饼图、小样本不用只显示均值柱、有配对结构不拆成独立两组）；
- x/y/hue/size/分面各编码什么，误差线是什么，显著性检验是什么；
- 目标读者/期刊规格（栏宽、字体、矢量或位图、dpi）。

`references/chart_selection.md` 与 `references/encoding_accessibility.md` 有决策表。`suggest` 只是基于变量类型和任务关键词的草稿，必须人工/Agent 复核。

### 3. 写 figure plan

最小 plan 见 `references/figure_plan_schema.md` 和 `examples/plan.json`。支持的数据来源：

```json
{"source": {"path": "data.csv"}}
{"source": {"kind": "sqlite", "path": "study.sqlite", "query": "SELECT \"group\", y, x FROM measurements"}}
{"source": {"kind": "case_json", "json_path": "data.rows"}}
```

`query` 只允许只读 SELECT/WITH；SQLite 字段名是 SQL 标识符，保留字加双引号。实际数据/字典优先于计划里的猜测。用 `labels` 明确变量名与单位；单位未知时保留 `unit` 缺省并看 `unit_unknown` 警告，不要编造。

### 4. 运行与解释

`run` 会：

- 加载并审计数据（不插补；重复/异常只标记，除非 plan 明确触发动作）；
- 按 panel 做完整个案，记录每图/每 panel 的 `n_used`、`n_excluded`；
- 生成 SVG/PDF/PNG/JPEG/TIFF 中请求的格式、物理尺寸、dpi、字体和主题；
- 生成图注、`figure_data/`、`figure_map/`、`source_snapshot.csv`、`cleaned_data.csv`、`figure_plan.json`；
- 复制引擎和可移植 plan 到 `code/`，写 `reproduce.py`，可重新生成图；
- 写 `result.json`、`report.md`、`captions.md`、`data_quality.json`、`verification.json`、`run.log`。

详细字段和限制见 `references/`。图注自动生成时包含 panel 描述、n、误差定义、统计方法/阈值、数据来源、重复/异常标记和无插补声明；如果提供 `caption.text`，该文本优先，但仍会补上数据来源/无插补等基本信息（除非已包含）。

### 5. 输出契约适配

若案例的 `output_contract` 要求额外字段/文件：

- 先看 `inspect` 的 `output_contract` 和 `required_fields`/`required_files`；
- plan 里用 `result_extra` 映射字段（支持 `{{summary...}}` 占位符）、`result_template_path` 提供模板；必需的图文件名用 `figures[].filename`/`export.formats`；
- 引擎会检查合同，缺字段/文件会把状态标为 partial 并加入 `contract_gaps`/`uncertainties`；
- 不要把 `result.json` 手改后再提交；修正 plan 后重跑并重新验证。

### 6. verify 与失败处理

`verify` 会重查 manifest 哈希、图像 dpi/尺寸、SVG/PDF 头、PDF 字体嵌入、图注、标签、显著性 p 值和输出契约。失败时要定位具体 panel 并修正；无法在预算内修正时保留 partial 并说明。

常见情况：

- **样本不足/零方差/全缺失**：panel 失败或统计检验不可估计；不要输出伪造结果。
- **类别过多**：拆成多 panel 或合并；避免一张图硬塞超过约 8 个颜色系列。
- **log 轴有非正值**：报错，不要截断/改数据回避。
- **中文/CJK 缺字体**：引擎会警告并尝试已安装中文字体；没有时必须在结果/报告中标注，不能假称字体正确。
- **SQLite 查询失败**：保留 SQL、schema 错误和退出状态；不猜表结构。
- **导出格式/字体/权限失败**：保留错误、重试或降级为可用矢量格式，并如实记录。
- **matplotlib 缺失**：运行环境不满足 Skill 依赖；不要编造图像文件。

## 结束前自查

1. 每张图是否回答题目、图型是否适合数据类型/结构，并在 plan 中写明理由；
2. 每个数值轴有变量名和单位或缺省声明，每个系列有图例，色标有标签和范围；
3. 误差线定义、n、统计方法、多重比较、p 阈值、样本排除都进入图注/结果；
4. 面板编号、字号、字体、灰度/色盲冗余和导出 dpi/尺寸通过检查；
5. 原始快照、清洗表、绘图数据、plan、代码、图注、结果和校验齐全且内部一致；
6. 没有伪造数值、没有插补、没有把观察性关联写成因果、没有把示例当官方隐藏案例。

所有长内容在 `references/`；运行前优先读你要改的那几个字段，不要只依赖一份摘要。
