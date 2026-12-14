# 误差线、样本量、统计标注与图注

## 1. 误差线先定义，再画图

误差线类型不是装饰；必须在 plan 的 `error.type` 和图注中一致。支持：

| type | 含义 | 图注写法 |
|---|---|---|
| `sd` | 样本标准差（ddof=1） | mean ± standard deviation (SD) of observations |
| `se` | 均值标准误 | mean ± standard error of the mean (SEM) |
| `ci` / `confidence_interval` | 均值的双侧 95% CI（按指定 level；默认 95%） | mean with 95% confidence interval (CI) |
| `iqr` | 四分位距（Q3−Q1） | median and interquartile range (IQR) |
| `range` | min–max | range |

- 默认：bar 用 `ci`；line 不画误差线；box/violin 用箱/密度/原始点，不使用误差线。若要改变，必须在 plan 显式写明。
- 误差线是**均值的不确定性**时，不要把 SEM 写成 SD；不要把 95% CI 写成 95% 个体范围。
- 图注要包含“误差线表示什么”和“n”。本引擎会把组 n/系列 n 与误差定义写进图注；如果自定义图注覆盖，仍应保留这些信息。

## 2. 样本量

- `bar`/`box`/`violin`：caption 写各组 n；`show_n` 会把 n 放到 x 刻度。
- `line`：caption 写各系列 n；重复 x 的均值/误差按每个 x 分组计算。
- `scatter`/`histogram`/`ECDF`：caption 写 panel 完整个案 n；hist 按 hue 写各组 n。
- `corr_heatmap`/`heatmap`：写完整案例 n；若同时排除缺失，需在 data quality 中说明。
- 每个 panel 的 `n_used`、`n_excluded` 在 `result.json` 中保留，图注/面板描述也会说明排除行数。不得只报总数而不提缺失。

## 3. 可用的统计标注

`significance` 支持（见 plan schema）：

- 两组独立：auto 根据正态性/方差齐性选择 Student t、Welch t 或 Mann-Whitney；也可显式指定。
- 多组：auto 根据假设选择单因素 ANOVA、Welch ANOVA 或 Kruskal-Wallis；pairwise 再按主检验选择对应两两检验。
- 配对：`paired` 图用配对 t 或 Wilcoxon（基于差值正态性）。
- 相关：`corr_heatmap` 支持 Pearson/Spearman；显著性与样本量在报告中；热图本身不画括号。
- 多重比较：`holm`（默认）、`fdr_bh`、`bonferroni`、`none`；结果中同时保留 raw 与 adjusted p。
- `show`：`stars`、`p`、`both`；auto 默认 `stars`。多组超过 6 类时 auto 只做相邻比较并警告；也可显式指定 pair/reference。
- 假设检查与检验统计量写入 `result.json.figures[].panels[].statistics`；检验方法会进图注。
- 注意：单个 panel 内多 hue 分组的显著性括号当前不画（会提示改用单系列比较图或箱线图）；scatter 也不画显著性括号（改用比较 panel）。不要强行在图上标一个未计算的 p。

### 显著性显示的注意事项

- 不要在 n<3 的组上做不可靠检验；引擎会记录/跳过。
- Mann-Whitney 用秩；不要把它描述为均值差检验。
- 统计显著 ≠ 实际重要，也不是因果。图注用 "evidence of a difference/association" 而非 "proves"。
- 样本量小/多重比较/缺失/异常会影响结论；这些须进入图注或 `uncertainties`。

## 4. 图注应包含什么

自动图注包含（按适用情况）：

1. 图标题和 panel 编号；
2. 每个 panel 的图型、x/y 变量及单位、分组/hue 编码；
3. 点/线/柱的含义（原始点、均值、中位数、拟合线等）；
4. 误差线定义；
5. 每组/每系列/每 panel 的 n 和排除行数；
6. 统计检验方法、p 值/显著性阈值、多重比较校正；
7. 颜色/形状/hatch 或连续色标范围；
8. 数据来源、重复/异常标记、无插补声明；
9. 必要的限制（观察性、样本量、异常值、图型边界）。

图注应能**独立于正文**读懂；方法、单位和“误差线是什么”不能只写在正文。

## 5. 模板示例

**箱线图：**
> Figure 2. Petal length by species. Box plots show the distribution of petal length (cm) for each species; boxes mark the median and interquartile range (IQR), whiskers extend to 1.5×IQR, and individual observations are overlaid (n=50 per species). Pairwise comparisons use Welch t-tests with Holm adjustment; * p<0.05, ** p<0.01, *** p<0.001, ns p≥0.05. One-way Welch ANOVA p<0.0001. No values were imputed.

**柱图：**
> Figure 3. Mean compressive strength by curing age. Bars show the mean compressive strength (MPa); error bars are 95% confidence intervals of the mean; individual observations are overlaid; the y-axis starts at zero (n=...). No values were imputed.

**散点：**
> Figure 4. Relationship between cement content and compressive strength. Each point is one mixture; colour/marker encode curing age; fitted lines are ordinary least squares fits by age. Missing values were excluded per panel; no values were imputed. These are associations, not causal effects.

**热图：**
> Figure 5. Pearson correlations among variables (n=... complete cases). Cells show correlation coefficients; the colour scale spans −1 to 1. No values were imputed.

**多面板：**
> Figure 1. A: ...; B: ...; C: ...; D: .... Data source: ...; no values were imputed.

实际 caption 由 `caption_statistics` 自动生成；`caption.text` 可用于覆盖，但应保留 n、单位、误差线/统计定义。

## 6. 自变量、观察性与因果边界

- 回归线/组间差异是统计关联；横断面数据不能写因果，除非设计支持。
- 不要用“证明有效/导致/影响”等因果词描述观察性图。
- Skill 不负责完整统计推断/效应量；若题目要求效应量，需在 plan/caption 中通过外部计算明确补充，不能留空或编造。
