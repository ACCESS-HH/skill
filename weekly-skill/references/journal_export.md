# 主题、尺寸与发表级导出

## 1. 内置主题

| theme | 基础字号 | 单/默认宽 | 默认高 | 默认 dpi | 图内标题默认 | 适用 |
|---|---|---|---|---|---|---|
| `nature` | 7 pt | 89 mm | 70 mm | 600 | 否 | Nature 类单栏；双栏请显式设 width≈183 mm height≈... |
| `science` | 8 pt | 120 mm | 85 mm | 600 | 否 | Science/AAAS 风格；按实际栏宽覆盖 |
| `cell` | 8 pt | 85 mm | 67 mm | 600 | 否 | Cell 单栏风格；按栏宽覆盖 |
| `report` | 10 pt | 160 mm | 110 mm | 300 | 是 | 报告/预印本/组会，图内标题可读 |
| `screen` | 11 pt | 180 mm | 115 mm | 300 | 是 | 屏幕演示，浅网格 |

- 通过 `theme` 选择；图级 `size`/`export` 可覆盖。不同期刊的精确栏宽/字号以投稿指南为准，不要只凭主题名。
- `title_in_figure` 默认：期刊主题 false（图题通常进图注），report/screen true。可用 `show_title` 覆盖。
- 中文字体自动检测：优先 `Noto Sans CJK SC`、`Source Han Sans SC`、`Microsoft YaHei`、`SimHei`、`Noto Sans SC` 等；如果找不到会写 `font_fallback` 警告。字体名/版式必须在 `provenance` 中保留。

## 2. 尺寸

- 使用 `size: {width_mm, height_mm}`。最终 PNG 的像素尺寸应约等于 mm/25.4×dpi；引擎的 QA 检查这一点。
- 不要靠 `bbox_inches="tight"` 自动裁剪改变有效栏宽；图应在声明的物理尺寸内完成布局。
- 多 panel 时高度默认按行数增加；最好显式设置。面板间距由 constrained layout 控制；文本不裁切。
- 建议打印/投稿前以最终尺寸查看最小字号、刻度线和标签是否重叠。

## 3. 导出格式

| 格式 | 用途 | 注意 |
|---|---|---|
| `svg` | 矢量；浏览器/LaTeX/Word/Illustrator | 默认 `svg_text_as_path=true`，文字转路径，字形不依赖接收方字体；保留 plan/caption 作为可搜索文本。否则依赖字体。 |
| `pdf` | 投稿/LaTeX；矢量 | 引擎设置 `pdf.fonttype=42`，嵌入 TrueType 子集；QA 检查 `/FontFile`。 |
| `png` | 工作图、文档、投稿补充 | 默认 300 dpi，Nature 等主题 600；QA 检查 dpi 与像素尺寸。 |
| `tif`/`tiff` | 部分期刊要求 | 需 Pillow；LZW 压缩，dpi 元数据；QA 检查。 |
| `jpg` | 网页/预览 | 有损；不推荐用于线图/小字。 |

通过 `export: {formats: ["svg","pdf","png"], dpi: 600}` 指定。SVG/PDF 是矢量，不受位图 dpi 限制；但仍有物理尺寸要求。`dpi` 同时用于 PNG/JPEG/TIFF。

## 4. 字号与线宽

- 主题给出基础/小号/标签/标题/图例/面板字号。不要低于约 5–6 pt（期刊小字）；report 主题保持在 8.5 pt 以上。
- 线宽/刻度线/边框与字号随主题变化。关闭顶/右边框、网格可读、图例不压数据。
- 长类别标签自动旋转（>16 字符默认 30°）；可用 `x_tick_rotation` 控制。`show_n` 时注意标签宽度。

## 5. 字体与特殊字符

- 普通拉丁文建议 Arial/Helvetica/Liberation Sans/DejaVu Sans；中文至少覆盖目标字符集。
- Unicode 负号关闭自动替换；`mg/L`、`µ`、`°C`、上下标和数学符号需人工核对。
- PDF 使用 TrueType 子集；SVG 默认文字转路径；PNG 依赖渲染时字体。
- 如果目标期刊要求所有文字为可编辑文本，设 `svg_text_as_path=false` 并检查字体嵌入/可用性；这是有意的取舍，不是默认缺陷。
- 不要在图中放与数据无关的标题/水印/敏感信息。

## 6. 输出中的代码与复现

- `code/figure_forge.py`、`code/stat_core.py`、`code/figure_plan_portable.json` 和 `code/reproduce.py` 会随输出复制。
- `reproduce.py` 用源快照 `source_snapshot.csv` + case 快照 + 可移植 plan 重渲染到 `reproduced/`；不依赖原输入数据库是否仍存在。
- `source_snapshot.csv` 是加载到的原始表；`cleaned_data.csv` 是声明的数据准备结果。两者与 `figure_data/` 一起支持逐元素核对。
- SVG 已去除日期元数据，重复运行可得到字节一致的 SVG（在相同引擎/字体/数据下）。PDF 可能包含文档元数据/子集化差异；图形内容与数据表应可复核，不要只凭文件哈希判断科学一致性。
- 输出包只允许在 Skill 资源中提交文本；运行时可以输出 PDF/PNG 等二进制产物。Skill 示例故意只用 SVG（文本）以避免提交二进制。

## 7. 投稿前人工确认

1. 目标期刊的栏宽、字号、线宽、字体、图注格式和文件格式；
2. 字体已嵌入（PDF）或文字已转路径（SVG）；
3. 灰度打印/色觉模拟/最小字号/图例与数据不重叠；
4. 所有面板、单位、误差线、n、统计标注和图注一致；
5. 导出文件打不开/被裁切/中文字形缺失时，优先修复 plan/字体，不要用后期修图掩盖。
