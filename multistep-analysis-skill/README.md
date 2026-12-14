# Analysis Forge — 多步骤科研数据分析 Skill

版本：**1.0.0**（工作流计划格式 `multistep-analysis-workflow/1`；合并结果格式 `multistep-analysis-result/1`）

Analysis Forge 把科研表格分析的完整链条串起来：**导入与字段核对 → 保守清洗与审计 → 假设检查与统计推断 → 选择图型并导出 → SQLite 只读查询 → 报告数字回填 → 可复核结果**。它不是又一次“画一张图”：每一步都有结构化计划、阶段结果、日志、复核和可追溯的源数据/代码。

## 为什么不是普通的分析脚本

真实科研分析经常在同一张表上做多步操作，任何一步口径偏离都会传到报告：

- 缺失值是否被误当 0、重复记录是否无名删除、异常值是标记还是删除；
- 组间比较用了什么方法、是否做了假设检查、是否校正多重比较、效应量和 CI 是什么；
- 图的数据来自原始表还是清洗表，图上每个点/柱/色标是否能回到源行；
- 报告数字能否由 `result.json` 回算，失败/查询错误/无法解释的项是否被保留。

本 Skill 让这些变成**显式阶段**和**可检查的输出**，而不是分散在一次性脚本里的隐含选择。

## 目录

```text
├── SKILL.md                         # Agent 入口（必读）
├── README.md                        # 本文件
├── SUBMISSION.md                    # 好任务 / 好作品 / 好效果
├── GITHUB_URL.txt                   # 公开作品目录
├── requirements.txt
├── scripts/
│   ├── analysis_forge.py            # 工作流编排：inspect / run / verify
│   ├── science_clean.py             # 清洗、字段审计、质量报告
│   ├── stats_analysis.py            # 统计 CLI（调用 stat_core.py）
│   ├── stat_core.py                 # 数据/统计核心
│   └── figure_forge.py              # 图表引擎
├── references/
│   ├── pipeline_plan_schema.md      # 工作流计划（必读）
│   ├── clean_plan_schema.md
│   ├── cleaning_playbook.md
│   ├── analysis_plan_schema.md
│   ├── method_selection.md
│   ├── reporting_checklist.md
│   ├── figure_plan_schema.md
│   ├── chart_selection.md
│   ├── encoding_accessibility.md
│   ├── caption_statistics.md
│   ├── journal_export.md
│   ├── qa_checklist.md
│   ├── output_contract_template.md
│   ├── data_dictionary_template.csv
│   ├── missing_codes.csv
│   └── unit_conversions.csv
└── examples/
    ├── case.json / task.md / iris.csv
    ├── workflow_plan.json
    ├── report_template.md
    ├── plans/clean_plan.json / stats_plan.json / figure_plan.json
    ├── README.md
    └── output/                      # 公开示例的示意输出（节选，非官方固定案例）
```

## 安装与依赖

```bash
python3 -m pip install pandas numpy matplotlib
# 可选：
python3 -m pip install scipy pillow openpyxl
```

- Python 3.10+。
- 必需：`pandas`、`numpy`、`matplotlib`；清洗引擎对 CSV/TSV/JSON 只依赖标准库。
- `scipy` 用于精确 Shapiro-Wilk/Tukey/HC3 等统计与部分假设检查；缺失时统计核心有回退并标注（`stats_analysis.py` 的 `provenance.scipy_available`）。图引擎的 PDF/PNG/JPEG/TIFF 依赖 `matplotlib`、`Pillow`；xlsx 输入需 `openpyxl`。
- 评分运行时通常由 `scientific-python` 资源提供这些库。离线环境没有某个库时，阶段会明确失败或在结果中记录 fallback/缺失，不能伪造图或数值。

Skill 作为资源安装时，目录应为 `/skills/weekly-skill`，入口 `SKILL.md`。

## 快速开始

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output

python3 "$SKILL_DIR/scripts/analysis_forge.py" inspect \
  --case /input/case.json --work "$WORK"

# 阅读 task.md、case.json、数据字典/工单、output_contract，写：
#   $WORK/clean_plan.json / stats_plan.json / figure_plan.json
#   $WORK/workflow_plan.json
python3 "$SKILL_DIR/scripts/analysis_forge.py" run \
  --case /input/case.json --plan "$WORK/workflow_plan.json" \
  --out "$OUT" --work "$WORK"

python3 "$SKILL_DIR/scripts/analysis_forge.py" verify \
  --case /input/case.json --result "$OUT/result.json" \
  --out "$WORK/pipeline_verification_recheck.json"
```

运行后检查终端输出的 `status`、`stages` 和 `verification_passed`。只有 `status=completed` 且 `verification_passed=true` 才是完整交付；partial/failed 需按 `contract_gaps`、阶段结果和日志定位。

## 阶段

| 阶段 | 引擎 | 输入 | 输出 | 备注 |
|---|---|---|---|---|
| `clean` | `science_clean.py apply` | stage plan + 数据 | `cleaned.csv`, `raw_snapshot.csv`, `audit.csv`, `changes.csv`, `record_status.csv`, quality report, engine result | 不插补；缺失/无效/重复/异常必须显式处理；审计可追溯 |
| `stats` | `stats_analysis.py run` | stage plan，默认消费清洗表 | `analysis_results.csv`, `assumption_checks.csv`, `coefficients.csv`, `posthoc.csv`, `data_quality.json`, engine result/report | 支持 describe/compare/correlate/regress/crosstab；假设检查、效应量/CI、校正 |
| `figures` | `figure_forge.py run` | stage plan，默认消费清洗表 | 图文件、`figure_data/`、`figure_map/`、`captions.md`、engine result | 图型选择、编码、误差线、显著性、图注、可访问性/导出自查 |
| `sql` | 内置 | 数据库路径 + 只读查询 | 查询 CSV、列名/行数/预览/错误/schema、数据库哈希 | 只读 SELECT/WITH；可把结果交给后续阶段（`source_override`） |
| 报告 | Analysis Forge | 全部阶段结果 | `report.md`、`captions.md`、`workflow_manifest.json`、`result.json` | 自动报告或模板回填；最终契约统一检查 |

阶段级输出契约会被 wrapper 置空，避免子阶段因缺少其他阶段字段而误报；最终 `result.json` 仍检查原始 `case.json.output_contract` 的全部字段与文件。

## 示例（公开 Iris，非官方固定案例）

`examples/workflow_plan.json` 串联 clean → stats → figures，报告使用 `examples/report_template.md` 的占位符回填数字；`examples/output/` 只保留示意输出的一部分（为了满足提交包限制）。

在示例运行中（公开 Iris 快照，150 行）：

- clean：输出 150 行；0 缺失；精确重复行被标记（未静默删除）；33 个 IQR/robust-z 异常候选被标记（未删除）；
- stats：描述统计 + Petal length × species 比较；Welch ANOVA（p≈2.69e-66），效应量 eta²≈0.941（95% CI 0.929–0.956）；
- figures：2 个 panel（箱线图 + 物种着色散点图），SVG 导出；
- steps status=completed，最终 `verification_passed=true`；模板报告里的 p、效应量、行数和面板数均从同一次运行解析。

运行示例：

```bash
python3 "$SKILL_DIR/scripts/analysis_forge.py" run \
  --case "$SKILL_DIR/examples/case.json" \
  --plan "$SKILL_DIR/examples/workflow_plan.json" \
  --out /tmp/analysis-forge-example --work /tmp/analysis-forge-example-work
python3 "$SKILL_DIR/scripts/analysis_forge.py" verify \
  --case "$SKILL_DIR/examples/case.json" \
  --result /tmp/analysis-forge-example/result.json
```

示例是方法演示，不是组织方固定案例，也不是官方评分依据。完整运行会生成所有阶段输出；包内 `examples/output/` 只是节选。

## 创新点

1. **阶段级契约隔离 + 最终统一契约**：三个异构引擎各自产生的 partial/contract 检查不会互相误伤；最终按原 case 契约逐字段/文件核对。
2. **真正的数据口径链**：清洗输出驱动后续统计/图表；`use_cleaned` 和 `source_override` 在计划/代码中可见，且把实际解析阶段计划保存下来。
3. **报告数字回填**：报告可以由 Markdown 模板 + `{{...}}` 占位符从阶段结果解析，报告与 `result.json` 同源；自动报告直接嵌入各阶段原生报告。
4. **只读 SQL 阶段**：查询结果、错误、schema、数据库哈希和行数预览保留；查询结果可继续喂给 stats/figures。
5. **可复核清单**：每个文件有 bytes/sha256，阶段/最终验证分层保留，`workflow_manifest.json` 记录实际命令、返回码、计划和错误。
6. **失败透明**：缺失数据库、坏查询、列缺失、空表、样本不足、类型错误、缺字体等都有显式状态，不用一份“看起来完整”的答案掩盖。

## 边界与注意

- 这是**科研数据分析工作流**，不替代实验设计、随机化或因果识别；观察性数据结论只能写关联/evidence of difference。
- 清洗引擎不做插补；没有依据的自动删除/置空/盖帽不做。
- 统计引擎支持常见参数/非参数检验、相关、OLS、列联表；复杂混合模型、生存分析、多重插补、因果模型需要额外自定义阶段/脚本，不能套用近似结果。
- 不内置 PDF/OCR 表格抽取；PDF 输入需先在环境中抽取并记录页码/表号、检查抽取误差。
- 不处理图像/显微照片排版、三维建模、交互仪表盘。
- 自动统计/图件/可访问性检查是辅助，不是投稿前人工审核的替代。目标期刊/报告规范仍需核对。

## 测试记录（自查，不是官方分数）

本机用公开 Iris 和临时 SQLite 数据验证：

- 三阶段 clean→stats→figures：`status=completed`，`verification_passed=true`；报告模板 p/效应量/行数回填成功；
- 4 analysis / 4 panel 的完整版本也跑通；包内示例为了体积使用 2 analysis / 2 panel 的节选；
- SQL 阶段：SELECT/WITH、结果 CSV、schema、只读错误处理、缺失数据库失败路径；
- `file_map`、`contract_map`、自定义报告模板、`verify`、无清洗 stage 的 plan 解析、文件哈希检查；
- 没有官方隐藏案例结果或官方分数，不声明官方白板/基础 Agent 的对比数值。

## 常见问题

- **能否跳过清洗直接统计？** 可以：省略 clean 阶段或对 stats/figures 写 `use_cleaned: false`；但必须说明数据源和缺失/重复/异常口径。
- **可以只做其中一个阶段吗？** 可以；wrapper 仍会核对最终输出契约。只做清洗时不会凭空生成图或统计。
- **SQL 查询直接写统计可以吗？** 可以，把 SQL 查询写到 `sql` 阶段，后续 stats/figures 用 `source_override` 指向 `sql/<query>.csv`。
- **报告模板缺字段会怎样？** 未解析占位符进入 `report_template_missing`，最终状态 `partial`；修模板或映射后重跑。
- **输出目录里有旧文件？** wrapper 会重建自己的 stage 子目录并覆盖已知输出，但不一定删除上一轮的所有自定义文件；建议每次用新的 out 目录或先确认。重新运行后以新的 `result.json`/`workflow_manifest.json` 为准。
