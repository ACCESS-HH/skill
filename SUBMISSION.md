# 提交说明 — 科研数据可视化

## 好任务

科研可视化真正难的不是“把图画出来”，而是让图在投稿/报告中**既好看又可信**：先处理缺失、重复和异常，再判断图型与数据结构是否匹配，决定位置/长度/颜色/形状/大小/分面，补上单位、误差线、n、统计检验、图注和面板编号，最后按目标尺寸、字体、矢量/≥300 dpi 和色彩可读性导出。链条上任何一环错误，图仍可能“漂亮”，但读者对数据的理解已被改变。

本题用 UCI Concrete（1030 行）、Iris（150 行，Bezdek-corrected）、Wine（178 行）和真实 SQLite 查询作为固定案例；平台对照基础 Agent 与加载 Skill 的 Agent。它值得做，是因为它考察的是“图上的每个元素能否回到源数据、图注能否独立读懂、换人和换机器能否复跑”，而不仅是一次绘图技巧展示。本题要求制作可加载 Skill，不要求提交预制答案；本地题包 `datasets: []`，没有可下载的固定数据。

## 好作品

**Figure Forge** 是一个可被 Agent 调用的可视化工作流（入口 `SKILL.md`，主引擎 `scripts/figure_forge.py`，复用已验证的 `scripts/stat_core.py`），输入为 CSV/TSV/JSON/Excel/SQLite 和 figure plan，输出实际图件 + 图注 + 数据/代码/验证证据。

**核心流程：**

1. `inspect` 读取 `/input/case.json`、`task.md`、数据字典、CSV/JSON/Excel/SQLite 表/查询、`output_contract`；
2. `suggest` 按变量类型和任务文本生成**待复核**图型草稿（不把它当最终答案）；
3. 分析者/Agent 写 `figure_plan.json`：来源、数据准备、标签/单位、主题、尺寸、导出、每个 panel 的图型/变量/编码/误差/显著性/图注；
4. `run` 生成图表、图注、绘图数据表、可移植 plan、代码和 `result.json`；
5. `verify` 重新核对导出图、dpi/尺寸、字体嵌入、图注、标签、p 值、哈希和输出契约。

**支持的图型：** 柱、箱、小提琴、散点、折线、直方图、ECDF、相关热图、一般热图、堆叠柱、配对图；多 panel（A/B/C）及共享轴。  
**视觉/标注：** 位置、长度、颜色/连续色标、形状、线型、大小、分面；SD/SEM/95% CI/IQR/range 误差线；回归线/趋势；参考线；显著性括号；n 标注；图注自动生成。  
**可访问性：** Okabe–Ito/Paul Tol 配色，marker/line style/hatch 冗余；对分类颜色做灰度亮度差和 protanopia/deuteranopia/tritanopia 模拟的 CIELAB ΔE 检查。  
**导出：** SVG（默认文字转路径）、PDF（TrueType 子集嵌入）、PNG/JPEG/TIFF（≥300 dpi）；Nature/Science/Cell/report/screen 主题；物理尺寸以 mm 计；中文字体自动探测并警告缺失。  
**证据：** `source_snapshot.csv`、`cleaned_data.csv`、`figure_data/`、`figure_map/`、`figure_plan.json`、`code/`、`result.json`、`captions.md`、`report.md`、`verification.json`、`run.log`。  
**边界：** 不做实验设计/因果推断；不插补、不静默删异常；图像/显微照片/三维模型不在范围；自动检查不替代投稿前人工审核。

## 好效果

**本环境没有官方 3 个隐藏固定案例的答案或官方白板/得分，因此不声称任何官方分数。** 以下为可复跑的内部验证（公开示例数据；平台最终以相同输入/工具条件下基础 Agent 与加载 Skill 的对照为准）。

- **公开 Iris 多面板示例**（`examples/`，150 行、4 panels、160×140 mm、300 dpi、report 主题）实际生成：
  - A：petal_length × species 箱线图，原始点、n=50/组；Levene/Brown–Forsythe 方差齐性 p≈3.1e-8 后自动使用 Welch ANOVA（p≈2.7e-66），事后 Welch 比较用 Holm 校正；
  - B：petal_length × sepal_length 散点图，物种颜色+形状，按组 OLS 拟合；
  - C：petal_width × species 直方图，共享 bin、颜色+hatch、图例；
  - D：四个变量 Pearson 相关热图（-1..1 色标、数值标注、colorbar）；
  - 结果 `status=completed`，`verification_passed=true`；A–D 面板编号、坐标/单位、图例、n、误差/统计定义和图注齐全；重复行和 sepal_width 的 IQR 异常点仅标记未删除；
  - 可访问性检查：分类颜色的灰度亮度最小差≈0.011，由于 scatter 有 marker、hist 有 hatch 冗余而通过；模拟色觉最差 ΔE≈16.05；检查结果写入 `result.json`。
- **复跑与导出：** `code/reproduce.py` 用源快照重新生成示例图，复跑 `status=completed`；SVG 两次独立运行字节一致；PDF 字体嵌入和 PNG 300 dpi/像素尺寸通过验证。
- **可靠性测试（临时数据）**：SQLite 查询源、中文列名/日期/缺失/重复表均成功生成图并通过验证；未插补，缺失/重复/异常均有记录。
- **统计核心**：t/F/χ²/正态临界值与标准值对照通过（如 t=2,df=10 双侧 p=0.07339；F=3.35,df=2,27 p=0.05017；χ²=5.991,df=2 p=0.05001）；本提交在画图之外提供可审计的统计标注输入，而不是用“p 看起来小”直接写星号。
- **相对一般绘图的增量**：强制从数据字典/语义出发选图型；图上每个视觉元素绑定 `figure_data`/`figure_map`；自动图注同时包含 n、误差定义、检验和校正；可访问性有数值检查和冗余编码；输出带源快照、可移植 plan、代码、复跑脚本和契约校验。未运行官方基础 Agent 对照，故不声称具体增益数值；只陈述内部可复跑证据。

### GitHub 与提交

- GitHub 公开作品目录：[https://github.com/ACCESS-HH/skill/tree/main/weekly-skill](https://github.com/ACCESS-HH/skill/tree/main/weekly-skill)。该仓库包含多个作品，因此直接链接到本题作品目录；该目录内容与本提交包 `weekly-skill/` 对应，`GITHUB_URL.txt` 第一行即该链接。
- 提交文件只包含文本资源（Python/JSON/Markdown/CSV/SVG）；示例故意只用 SVG，避免在 Skill 包中引入二进制文件。运行时输出可以是二进制图件。
- 未写入账号密码、PAT 或 API Key。
