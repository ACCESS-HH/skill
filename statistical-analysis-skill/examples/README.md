# 示例：Iris 贝兹德克校正版（非正式案例）

> **本目录是方法示例，不是官方固定案例、不是白板答案，也不是平台评分证据。**  
> 数据为公开的 UCI Iris 150 行 Bezdek-corrected 快照；只用于演示完整调用和结果审查。

## 文件

| 文件 | 说明 |
|---|---|
| `iris.csv` | 150 行；`sepal_length,sepal_width,petal_length,petal_width,species` |
| `case.json` | 示例 case_id、任务说明、输出契约 |
| `task.md` | 示例任务书 |
| `plan.json` | 包含描述统计 + 三组比较的实际计划；演示 `units` 与 `analyst_notes` |
| `output/` | 由 `stats_analysis.py` 实际运行生成的结果、报告、描述统计表、SVG 图和校验 |
| `../tests/selftest.py` | 合成数据回归检查（不在 examples 内） |

## 复跑

```bash
# 在 stats-skill 根目录
python3 scripts/stats_analysis.py inspect \
  --case examples/case.json --work /tmp/iris_work
python3 scripts/stats_analysis.py run \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/iris_work
python3 scripts/stats_analysis.py verify \
  --result examples/output/result.json --out /tmp/iris_verify.json
```

## 示例实际做了什么

- 对四个测量变量按 species 做描述统计；
- 检查 petal_length 三组分布的正态性与方差齐性；
- 由于方差齐性不满足（Levene/Brown-Forsythe p≈3.1e-8），auto 选择 **Welch ANOVA**；
- 报告 η² 及 bootstrap 95% CI；
- 对三组做 Welch 两两比较，Holm 校正，报告 raw/调整 p、Hedges' g 及 95% CI；
- 保留完整数据质量审计：重复行仅标记（未删除），sepal_width 的 4 个 IQR 异常点仅标记（未删除）；
- 写入 Iris 测量单位（cm）到 `plan.units`，并写入一条 `analyst_notes`，演示单位与实际意义说明；
- 生成 `result.json`、`report.md`、`analysis_results.csv`、`descriptive_statistics.csv`、`assumption_checks.csv`、`coefficients.csv`、`posthoc.csv`、`data_quality.json`、`cleaned_data.csv`、`figures/A2.svg` 和 `verification.json`。

## 参考数值（以 `output/result.json` 为准）

- 输入 150 行；完成 2 个 analysis；`status=completed`，`verification_passed=true`。
- Welch ANOVA：F≈1828.09，df=(2, 78.07)，p≈2.69e-66。
- η²≈0.9414，bootstrap 95% CI≈[0.9291, 0.9557]。
- 三组事后 Welch 比较（Holm）均显著；具体 p、效应量与 CI 见 `output/posthoc.csv`。
- 正态性检查（无 SciPy 时 Jarque-Bera 回退）三组 p 均>0.05；方差齐性 p≈3.1e-8，因此不使用等方差 ANOVA。
- 重复行标记 2 行（一对完全重复）；sepal_width 异常标记 4 个；未在分析中删除。
- 示例 `descriptive_statistics.csv` 为每个 species 输出 4 个测量变量的 n、均值、SD、分位数、均值 CI、偏度、峰度与单位；`report.md` 也有对应逐组描述。

> 数据集仅用于方法展示。正式评估以平台注入的 3 个固定案例和外部 Harbor 验证器为准。
