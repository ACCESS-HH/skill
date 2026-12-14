# 示例：Iris 形态多面板图（非官方固定案例）

> **这是公开方法示例，不是组织方固定案例、白板或官方评分依据。**  
> 数据是 UCI Iris 的 150 行 Bezdek-corrected 快照；示例图/结果只用于展示 Figure Forge 的接口、编码、图注和证据。

## 文件

| 文件 | 说明 |
|---|---|
| `iris.csv` | 150 行：`sepal_length, sepal_width, petal_length, petal_width, species` |
| `case.json` | 示例 case_id、任务描述、输出契约 |
| `task.md` | 示例任务说明 |
| `plan.json` | 2×2 多面板的实际 figure plan |
| `output/` | 引擎实际运行结果：SVG、图注、报告、数据、代码、验证 |

## 复跑

```bash
# 在 Skill 根目录
python3 scripts/figure_forge.py inspect --case examples/case.json --work /tmp/iris-viz-work
python3 scripts/figure_forge.py run \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/iris-viz-work
python3 scripts/figure_forge.py verify --result examples/output/result.json
```

## 示例包含什么

- **A**：petal_length × species 箱线图；原始点、n=50/组、Welch ANOVA、Holm pairwise 显著性括号；
- **B**：petal_length × sepal_length 散点图；颜色+形状编码 species，按组 OLS 拟合；
- **C**：petal_width × species 直方图；共享 bin、图例、颜色 + hatch；
- **D**：四个测量变量的 Pearson 相关热图；-1..1 色标、数值标注、colorbar；
- 160×140 mm，report 主题，A–D 面板编号，单位、n、误差/统计定义，自动图注；
- 输出 `result.json`、`report.md`、`captions.md`、`figure_plan.json`、`data_quality.json`、`source_snapshot.csv`、`cleaned_data.csv`、`figure_data/`、`figure_map/`、`code/`、`verification.json`、`run.log`。

## 实际运行摘要

最终示例（以 `output/result.json` 为准）：

- `status=completed`，`verification_passed=true`；1 张图、4 个 panels；
- A 的方差齐性检验不满足（Levene/Brown–Forsythe p≈3.1e-8），引擎自动使用 Welch ANOVA（p≈2.7e-66），事后 Welch 比较用 Holm 校正；
- 图上每组 n=50；重复行（2 行标记）和 sepal_width 的 4 个 IQR 异常点仅标记、未删除；
- 可访问性：分类颜色使用 Okabe–Ito，scatter 有 shape 冗余、hist 有 hatch 冗余；模拟色觉最差 ΔE≈16.05；灰度亮度最小差≈0.011，因冗余编码被判为通过；
- 示例故意只导出 SVG（文本），以保证 Skill 提交包不含二进制；把 `export.formats` 加入 `pdf`/`png` 即可（已在临时测试中对 300 dpi PNG、PDF 字体嵌入进行验证）。

> 本示例的 150 行与数据快照来自公开 UCI；它是方法验证，不代表官方隐藏案例结果。
