# 示例：公开 Iris 多步骤分析（非官方固定案例）

> **这是公开方法示例，不是组织方固定案例、白板或官方评分依据。**
> 数据是 UCI Iris 的 150 行 Bezdek-corrected 公开快照；输出用于展示接口、阶段依赖、报告回填和证据结构。

## 文件

| 路径 | 说明 |
|---|---|
| `iris.csv` | 150 行公开 Iris 快照 |
| `case.json` | 示例 case_id、任务、输出契约 |
| `task.md` | 示例任务说明 |
| `plans/clean_plan.json` | 保守清洗计划（不插补；重复/异常只标记） |
| `plans/stats_plan.json` | describe + compare 两个统计阶段 |
| `plans/figure_plan.json` | 两 panel：箱线图 + 物种着色散点图 |
| `workflow_plan.json` | clean → stats → figures；stats/figures 消费清洗表；报告模板和契约映射 |
| `report_template.md` | 数字回填模板：`{{...}}` 从同一次运行解析 |
| `output/` | 实际运行的**节选示意输出**（10 个文件），不是全部 78+ 产物 |

## 运行

```bash
SKILL_DIR=/path/to/multistep-analysis-skill

python3 "$SKILL_DIR/scripts/analysis_forge.py" inspect \
  --case "$SKILL_DIR/examples/case.json" \
  --work /tmp/analysis-forge-example-work

python3 "$SKILL_DIR/scripts/analysis_forge.py" run \
  --case "$SKILL_DIR/examples/case.json" \
  --plan "$SKILL_DIR/examples/workflow_plan.json" \
  --out /tmp/analysis-forge-example \
  --work /tmp/analysis-forge-example-work

python3 "$SKILL_DIR/scripts/analysis_forge.py" verify \
  --case "$SKILL_DIR/examples/case.json" \
  --result /tmp/analysis-forge-example/result.json \
  --out /tmp/analysis-forge-example-work/verification_recheck.json
```

## 示例实际结果（公开示例，非官方）

本次 `output/result.json`：

- `status=completed`，`verification_passed=true`；
- 清洗：150 行输入/输出；0 缺失；1 个精确重复组被标记但未删除；33 个 IQR/robust-z 异常候选被标记，未删除；
- 统计：2 个分析（describe、compare）；Welch ANOVA p≈2.69e-66；eta²≈0.941（95% CI 0.929–0.956）；
- 图：1 张图、2 个 panel（box + scatter）；SVG 导出；
- 轮转：clean→stats→figures 均 `completed`；stats/figures 的实际 source 被改写为 clean 输出，并记录在阶段警告和解析后的 stage plan 中；
- 报告：模板中的行数、p、效应量、CI、图数/panel 数和 `primary_p_value` 均从同一次运行解析，没有手工填数；
- 输出只节选 10 个关键文件；实际运行还会生成每个 stage 的 result、审计/变更、图数据/映射、代码、workflow manifest 等。

公开示例只用于展示，不代表任何官方固定案例结果；正式评分由平台注入 3 个案例后运行。
