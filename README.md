# Figure Forge — 科研数据可视化 Skill

版本：**1.0.0**（计划格式 `research-figure-plan/1`；结果格式 `research-figure-result/1`）

Figure Forge 把科研数据变成**可复核、可发表的图件**：先审计数据口径，再根据数据类型/分析目的选择图型，显式定义视觉编码、颜色/形状/图案、误差线和统计标注，生成可独立阅读的图注，检查色觉/灰度可读性，并按目标主题输出 SVG/PDF/≥300 dpi PNG。输出同时保留 plan、源数据快照、绘图数据表、代码和验证，便于他人逐元素复算。

## 1. 为什么不是“画张图”

常见失败包括：把无序分类比较画成饼图；时间序列用并列柱；截断柱图基线；对数轴当线性读；颜色在灰度/色觉障碍下不可分；只写“p<0.05”却不说明检验/误差线/n；图注脱离正文读不懂；导出分辨率低、中文缺字；代码/数据/结果不一致。Figure Forge 把这些问题变成显式字段和自动检查。

适用：CSV/TSV/JSON/Excel/SQLite 表格的分布、组间比较、相关、趋势、构成、多面板和期刊/报告导出。  
不适用：显微图像排版、三维建模、交互仪表盘、复杂纵向/混合模型、实验设计或因果推断。

## 2. 目录

```text
├── SKILL.md                         # Agent 入口
├── README.md                        # 本文件
├── SUBMISSION.md                    # 好任务 / 好作品 / 好效果
├── requirements.txt
├── scripts/
│   ├── figure_forge.py              # 主引擎
│   └── stat_core.py                 # 复用已验证的数据/统计核心
├── references/
│   ├── figure_plan_schema.md
│   ├── chart_selection.md
│   ├── encoding_accessibility.md
│   ├── caption_statistics.md
│   ├── journal_export.md
│   ├── qa_checklist.md
│   └── output_contract_template.md
└── examples/
    ├── case.json / task.md / iris.csv / plan.json
    ├── README.md
    └── output/                      # 实际生成的示例（4 panel、SVG、代码、图注、校验）
```

## 3. 安装与依赖

```bash
python3 -m pip install pandas numpy matplotlib
# 可选：
python3 -m pip install scipy pillow openpyxl
```

- Python 3.10+。
- `matplotlib`、`pandas`、`numpy` 必需；`scipy` 用于精确 Shapiro/Levene/检验，缺失时 `stat_core` 有回退并标注；Pillow 用于 JPEG/TIFF 和图像检查；openpyxl 用于 xlsx。评测运行时的 `scientific-python` 资源通常已经提供 matplotlib/SciPy。
- Skill 本身不联网；源数据/快照/代码都在本地。

作为 Skill 安装时把本目录放到 `/skills/weekly-skill`，入口是 `SKILL.md`。

## 4. 快速开始

```bash
# 1. 探查 /input/case.json 和输入，写 case_profile.json
python3 scripts/figure_forge.py inspect --case /input/case.json --work /app/work

# 2. 可选：按变量类型和任务文本生成待复核草稿（不是最终答案）
python3 scripts/figure_forge.py suggest \
  --case /input/case.json --work /app/work --plan-out /app/work/suggested_plan.json

# 3. 复核数据字典/输出契约，写 figure_plan.json 后运行
python3 scripts/figure_forge.py run \
  --case /input/case.json --plan /app/work/figure_plan.json \
  --out /app/output --work /app/work

# 4. 重新检查
python3 scripts/figure_forge.py verify --result /app/output/result.json
```

提示：`suggest` 只会选一个草稿图型；多 panel/具体期刊要求必须由 Agent/分析者读题后写 plan。示例 plan 在 `examples/plan.json`。

## 5. 功能

- **数据**：CSV/TSV/JSON/Excel/SQLite；自动编码/分隔符/表结构发现；缺失、重复、异常审计；不插补。
- **统计**：复用 `stat_core` 的 Shapiro/Levene、Student/Welch t、Mann-Whitney、ANOVA/Welch ANOVA、Kruskal-Wallis、配对/Wilcoxon、Pearson/Spearman、OLS/回归、Holm/BH/Bonferroni。图注/统计表里记录方法、p、n 和校正。
- **图表**：bar、box、violin、scatter、line、histogram、ECDF、corr_heatmap、一般 heatmap、stacked_bar、paired；多 panel A/B/C。
- **编码**：位置/长度/颜色/色标/形状/线型/大小/分面；误差线 SD/SE/95% CI/IQR/range；回归线；参考线；连续色标；显著性括号。
- **可访问性**：Okabe–Ito、Paul Tol 等配色；markers/linestyles/hatches 冗余；灰度亮度差与 protanopia/deuteranopia/tritanopia 模拟的 CIELAB ΔE 检查。
- **标注/图注**：轴标目、单位或缺省声明、图例、色标、n、统计方法、误差定义、面板说明、数据来源、重复/异常标记、无插补声明。
- **导出**：SVG（默认文字转路径）、PDF（TrueType 子集嵌入）、PNG/JPEG/TIFF（≥300 dpi）；report/nature/science/cell/screen 主题；物理尺寸（mm）。
- **证据**：`source_snapshot.csv`、`cleaned_data.csv`、`figure_data/`、`figure_map/`、`figure_plan.json`、`code/`（含可移植 plan 和 `reproduce.py`）、`result.json`、`captions.md`、`report.md`、`verification.json`、`run.log`。
- **契约**：读取 `output_contract` 的 required fields/files；常见字段别名和 `result_extra` 占位符；缺少时诚实 partial。

## 6. 示例：Iris 形态 2×2 多面板

`examples/plan.json` 用公开 UCI Iris（150 行，Bezdek corrected；**非官方固定案例**）实际生成：

- A：petal_length × species 箱线图（原始点、n=50/组、Welch ANOVA、Holm pairwise、显著性括号）；
- B：petal_length × sepal_length 散点图（物种颜色+形状、按组 OLS 拟合）；
- C：petal_width × species 直方图（共享 bin、颜色+hatch+图例）；
- D：四个测量变量的 Pearson 相关热图（-1..1 色标、数值标注、colorbar）；
- 160×140 mm、report 主题、300 dpi、A–D 面板编号、单位、n、图注、代码、源快照、验证。
- 结果：`status=completed`，`verification_passed=true`；Iris 示例中重复行与 sepal_width 的异常点只标记不删除；可访问性检查给出分类颜色的灰度亮度差和模拟 CVD ΔE（有 marker/hatch 冗余）。

复跑：

```bash
python3 scripts/figure_forge.py run \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/iris-viz-work
```

示例 plan 故意只用 SVG（文本）以免在 Skill 包中引入二进制；把 `export.formats` 改为 `["svg","pdf","png"]` 即可得到全部格式（已在临时测试中验证）。

## 7. 验证与测试

内部测试（不是官方隐藏案例/官方分数）：

- 公开 Iris 多面板：4 panels，软件包结果/导出/图注/验证全部通过；SVG 在两个独立运行中字节一致。
- 公开/临时额外测试：SQLite 查询源、中文列名/日期/缺失/重复、CSV+SQLite、SVG/PDF/PNG 输出、JPEG/TIFF 代码路径、`reproduce.py` 复跑、输出契约字段/文件。
- 统计函数：与标准 t/F/χ²/正态临界值对照（t=2,df=10 双侧 p=0.07339；F=3.35,df=2,27 p=0.05017；χ²=5.991,df=2 p=0.05001）。
- 示例数据中的重复/异常/缺失处理都会进入 `data_quality.json` 和 `result.json.uncertainties`，不会静默删改。

## 8. 重要边界

- 图上的统计检验由 `stat_core` 计算；它支持常见参数/非参数检验和校正，但不是完整统计建模平台。需要混合效应、GEE、生存分析、多重插补、因果识别时，应在计划外显式实现并保留证据；不要硬套。
- 图像/显微照片/地图/比例尺/三维模型不在本 Skill 支持范围；不得伪造 scale bar 或图像层。
- 自动图注/统计/可访问性检查是辅助，不是投稿前人工审核的替代；最终需以目标期刊的规范核对。
- 示例与测试数据的结果不等于官方隐藏案例结果；未运行官方白板/基础 Agent 对照，不声称官方分数。
- 英文术语/中文标签共存时注意字体覆盖；无 CJK 字体会在结果中警告，不能假称中文已正确显示。

## 9. 公开作品目录

本题作品的公开 GitHub 目录：[https://github.com/ACCESS-HH/skill/tree/main/weekly-skill](https://github.com/ACCESS-HH/skill/tree/main/weekly-skill)。该仓库包含多个作品，因此使用目录链接；本包根目录的 `GITHUB_URL.txt` 第一行与该链接一致。
