# Figure plan 字段说明

Plan = **数据来源 + 数据准备 + 标签/主题 + 一个或多个 figure + 每个 panel 的图表规格 + 导出/契约选项**。

## 1. 顶层

```json
{
  "schema_version": "research-figure-plan/1",
  "case_id": "CASE-ID",
  "source": {"path": "data.csv"},
  "data_prep": {
    "missing_tokens": ["", "NA", "N/A", "NaN", "null", "missing", "-999"],
    "duplicates": {"action": "flag", "key": []},
    "outliers": {"action": "flag", "method": "iqr", "threshold": 1.5}
  },
  "labels": {
    "petal_length": {"label": "Petal length", "unit": "cm"},
    "species": {"label": "Species"}
  },
  "accessibility": {"colorblind": true, "grayscale": true, "patterns": true},
  "include_code": true,
  "figures": []
}
```

| 字段 | 说明 |
|---|---|
| `schema_version` | `research-figure-plan/1`。 |
| `case_id` | 写入结果；省略时从 `case.json` 的 `case_id/caseId/id/task_id` 取。 |
| `source` | 数据来源；见 §2。 |
| `data_prep` | 缺失/重复/异常策略；不写则默认只标记、不删除。 |
| `labels` | 列名→`{label, unit}` 或字符串。`unit` 键存在但为空字符串表示显式无量纲；完全省略 unit 表示“来源未提供单位”，引擎会提示。 |
| `accessibility` | 色盲/灰度/图案冗余开关，默认全 true。 |
| `include_code` | 是否把引擎与可移植 plan 复制到输出 `code/`，默认 true。 |
| `figures` | 非空 figure 列表。 |
| `result_extra` | 可选，补充 `output_contract` 字段；支持 `{{summary.rows_after_prep}}`、`{{figures}}`、`{{captions}}` 等占位符。 |
| `result_template_path` | 可选，额外结果 JSON 模板路径。 |
| `limits` | 可选，额外放进结果的限制文本。 |
| `case_data` | 运行时由 `/input/case.json` 提供；无需写入 plan。 |

## 2. `source`

### CSV/TSV
```json
{"path": "data.csv"}
{"path": "data.tsv", "delimiter": "\t"}
```
编码自动尝试 UTF-8/BOM、CP1252、GB18030、Latin-1；分隔符自动探测，也可显式指定。

### SQLite
```json
{"kind": "sqlite", "path": "study.sqlite", "query": "SELECT \"group\", y, x FROM measurements"}
{"kind": "sqlite", "path": "study.sqlite", "table": "measurements"}
```
只允许只读 `SELECT`/`WITH`。字段名保留字要加双引号。`inspect` 会列表和字段。查询只选择所需列时，重复检测基于已加载列，可能在缺失值情况下把不同原始行视为重复；如按业务主键去重，请在 `duplicates.key` 写明，或查询更多列。

### JSON / case.json 内嵌表
```json
{"path": "data.json", "format": "json", "json_path": "rows"}
{"kind": "case_json", "json_path": "data.rows"}
{"kind": "case_json", "json_path": "data.csv_text", "format": "csv"}
```
`json_path` 支持 `a.b[0].c` 或 `/a/b/0/c`。

### Excel
```json
{"path": "data.xlsx", "format": "xlsx", "sheet": 0}
```
需要 openpyxl。

## 3. `data_prep`

与 `stat_core.prepare_data` 相同的语义：

| 字段 | 说明 |
|---|---|
| `missing_tokens` | 作为缺失的字符串集合；常见默认值包括空串、NA、N/A、NaN、null、missing、ND、-999 等。 |
| `duplicates.action` | `flag`（默认，只报告）、`drop`。 |
| `duplicates.key` | 去重键；省略时对已加载表的全部列做完全相同判断。 |
| `duplicates.keep` | `first`/`last`，默认 first。 |
| `outliers.action` | `flag`（默认，只标记）、`exclude`、`winsorize`。 |
| `outliers.method` | `iqr`（默认，threshold=1.5）或 `robust_z`（常用 threshold=3.5）。 |
| `outliers.columns` | 要检查的数值列；省略时为所有数值列。 |

**不插补。** 每个 panel 用它所需的变量做 complete-case；`n_used`、`n_excluded` 与每个 panel 的排除数量写入 `result.json`。默认 outlier/duplicate 不改变图形数据；只有显式 action 才改变。

## 4. `figures[]`

```json
{
  "id": "Figure1",
  "title": "Iris morphology across three species",
  "rationale": "Why this figure type/encoding fits the question.",
  "theme": "report",
  "size": {"width_mm": 160, "height_mm": 140},
  "layout": {"rows": 2, "cols": 2, "share_x": false, "share_y": false},
  "panel_labels": ["A", "B", "C", "D"],
  "export": {"formats": ["svg", "pdf", "png"], "dpi": 300, "svg_text_as_path": true},
  "caption": {"title": "", "text": "", "notes": ""},
  "panels": []
}
```

| 字段 | 说明 |
|---|---|
| `id` | 唯一图 ID；用于文件/图注前缀。 |
| `title` | 图标题；默认在图中显示（取决于主题 `title_in_figure`），并进入图注。 |
| `rationale` | 图型选择理由；会进入结果/报告和 QA；缺失会被提示。 |
| `theme` | `nature` / `science` / `cell` / `report` / `screen` 或对象；见 `journal_export.md`。 |
| `size` | `width_mm`、`height_mm`；可放主体或 `export`。默认由主题给出。 |
| `layout` | `rows`/`cols`/`share_x`/`share_y`；panel 多于单元格会报错。 |
| `panel_labels` | 显式面板标签；省略时多 panel 自动 A/B/C。 |
| `export.formats` | `svg`、`pdf`、`png`、`tif`/`tiff`、`jpg`。默认 `["svg","pdf","png"]`。 |
| `export.dpi` | 位图 dpi；默认主题值；出版要求 ≥300。 |
| `export.svg_text_as_path` | 默认 true，把 SVG 文字转为路径以保证字形；false 则保留文本并依赖字体。 |
| `caption` | 字符串覆盖或 `{title,text,notes}`；`text` 优先，notes 追加。未提供时自动生成完整图注。 |
| `filename` | 可选，输出文件基名；省略用图 ID 的安全化版本。 |
| `show_title` | 是否把图标题画进图（默认由主题决定）。 |
| `panels` | 一个或多个 panel；至少一个。 |

## 5. `panels[]`

每个 panel 至少包含 `chart` 和 `data`。通用字段：

| 字段 | 说明 |
|---|---|
| `id` | 面板 ID。 |
| `chart` | 图型，见 §6。 |
| `question` | 该 panel 回答的问题；进报告/结果。 |
| `data` | 变量角色：`x`、`y`、`hue`、`size`、`id`、`variables`、`z`。 |
| `labels` | panel 级覆盖；可含 `x`/`y`/`legend` 字符串或按列映射。 |
| `filters` | `{列: 值或列表}`，在完整个案之前筛选。 |
| `order` | `{"x":[...], "hue":[...]}` 固定类别顺序。 |
| `x_scale`/`y_scale` | `log`/`log10`（连续变量）。非正值时报错，不静默改数据。 |
| `limits` | `{"x":[lo,hi], "y":[lo,hi]}`；要保留零基线时慎用。 |
| `title` | panel 标题。 |
| `significance` | 统计标注，见 §7。 |
| `annotations` | 预留；当前以 error/significance/n 标签和参考线为主。 |
| `legend`/`legend_loc` | 是否显示图例/位置。 |
| `show_n` | 在 x 刻度显示 n（单系列 bar/box/violin）。 |
| `points` | 叠加原始观测（bar/box/violin）。 |
| `point_size`、`point_alpha` | 点大小/透明度。 |
| `error` | bar/line 的误差线定义：`sd`、`se`、`ci`/`confidence_interval`、`iqr`、`range`、`none`。bar 默认 `ci`；line 默认 none。 |
| `accessibility` | panel 级色盲/灰度/图案开关。 |
| `hue_type` | `categorical`/`continuous`；默认 scatter/line 中数值 hue 且唯一值>8 时连续。 |

### 6. 支持的 chart 类型

| chart | 需要/常用 | 行为 |
|---|---|---|
| `bar` | `x`, `y`；可选 `hue` | `summary`（默认 mean；也支持 median/sum/count）、`error`、`points`、`bar_width`；y 轴从 0 起（除非显式 limits）。`hue` 分组。 |
| `box` | `x`（连续 y） | 原始分布；中位数/IQR；whisker 1.5×IQR；`points`、`show_n`；hue 分组；单系列可统计标注。 |
| `violin` | `x`, `y` | KDE 小提琴；中位数标记；`points`；hue 分组。 |
| `scatter` | `x`, `y`；可选 `hue`/`size` | 数值点；`regression`（整体/按 hue 分组 OLS）；`identity`、`hline`/`vline`、`show_stats`；连续 hue 加 colorbar。 |
| `line` | `x`（数值/日期）, `y`；可选 `hue` | 每个 x/hue 的均值连接；`error`、`markers`、`line_style`；日期自动轴。 |
| `histogram` | `x`；可选 `hue` | 共享 bin；`bins`、`density`；hue 用图案/颜色/图例。 |
| `ecdf` | `x`；可选 `hue` | 经验累积分布。 |
| `corr_heatmap` | `data.variables` | Pearson/Spearman 相关矩阵；-1..1 色标；数值标注；n。 |
| `heatmap` | `data.x`,`data.y`,`data.z` | 长表透视热图；色标；可选数值标注。 |
| `stacked_bar` | `x`,`y`,`hue` | 构成；`summary` 默认 sum；`normalize` 0–100%。 |
| `paired` | `x`（两个水平）,`y`,`id` | 配对点/连线；配对 t/Wilcoxon 描述。 |

颜色、标记、误差与统计细节见 `chart_selection.md`。图型不匹配数据时应在 `suggest` 后修改，而不是硬套造成误导。

## 7. `significance`

```json
"significance": {
  "enabled": true,
  "method": "auto",
  "correction": "holm",
  "pairs": "all",
  "show": "stars",
  "alpha": 0.05
}
```

- `method`：`auto`、`student`、`welch`、`mannwhitney`、`anova`、`welch_anova`、`kruskal`；auto 根据各组正态性和方差齐性选择。
- `correction`：`holm`、`fdr_bh`、`bonferroni`、`none`；用于 pairwise p 值。
- `pairs`：`all`、`adjacent`、`reference`（配 `reference` 水平）或 `[[A,B],...]`。超过 6 组时 auto 只显示相邻比较并警告。
- `show`：`stars`、`p`、`both`。
- 统计标注适用于单一 x 分组（无 hue）的 bar/box；hue 分组时当前不画括号并会在结果中提示；scatter 不适合显著性括号，会提示改用比较面板。
- 支持两样本/多组；统计量、原始 p、校正 p 和检验方法写入 `statistics` 与图注。不要声称未计算的检验。

## 8. 主题/导出字段

详见 `journal_export.md`。常用：

```json
"theme": "nature",
"size": {"width_mm": 89, "height_mm": 70},
"export": {"formats": ["svg","pdf"], "dpi": 600}
```

## 9. 输出契约

`case.json` 的 `output_contract` 若存在，`run` 会把契约写入 `result.output_contract`，并检查 `required_fields`/`required_files`。`result_extra` 可以补充：

```json
"result_extra": {
  "cleaned_rows": "{{summary.rows_after_prep}}",
  "figure_count": "{{summary.figures_total}}",
  "custom_note": "figure plan reviewed by analyst"
}
```

`{{...}}` 精确占位符返回原对象；字符串内占位符变文本。支持路径如 `{{summary.rows_after_prep}}`、`{{figures}}`、`{{captions}}`、`{{data_quality}}`。缺字段/文件会把状态降为 partial 并进入 `contract_gaps`/`uncertainties`。
