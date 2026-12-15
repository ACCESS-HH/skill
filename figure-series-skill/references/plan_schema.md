# 计划（plan）字段说明

`series_forge.py draft-plan` 会写出一份可编辑的 `plan.json`。它不是案例交付物，而是 Agent 告诉
脚本“哪些图保留、哪些图新增/替换、如何复用素材、如何对齐输出契约”的工作文件。结构如下：

```json
{
  "schema_version": "figure-series-plan/1",
  "case_id": "案例 id",
  "style": {
    "source": "/path/to/style.json",
    "overrides": {}
  },
  "style_overrides": {},
  "assets_map": "/path/to/assets_map.json",
  "terms": "/path/to/terms.csv",
  "terms_map": {},
  "use_assets": "matching",
  "figures": [],
  "image_model": {"seed": 20261214, "same_seed_all_figures": true},
  "result_extra": {},
  "contract_map": {}
}
```

路径可以是绝对路径，或相对于 `case.json` 所在目录；建议输入写绝对路径，输出写相对
`--out` 目录的路径。

## 顶层字段

| 字段 | 说明 |
| --- | --- |
| `style.source` | 目标样式 JSON；省略时使用发现的 `style.json`。 |
| `style.overrides` / `style_overrides` | 手工覆盖目标样式；优先级最高。两者均可用，推荐顶层 `style_overrides`。 |
| `assets_map` | 素材映射 JSON；省略时使用发现的 `assets_map.json`。 |
| `terms` | 术语 CSV；省略时使用发现的 `terms.csv`。 |
| `terms_map` | 额外的“旧词 → 新词”映射；会合并到 CSV 解析结果。 |
| `use_assets` | 顶层默认的素材复用策略；单图可覆盖。可为 `false`、`true`/`"matching"`、或素材键数组。 |
| `figures` | 图稿清单；推荐用 `draft-plan` 生成后编辑。 |
| `image_model` | 生图模型元数据（模型、seed、参考图等），会原样写入结果；不替代实际调用。 |
| `result_extra` | 额外写入 `result.json` 的字段；不覆盖已有字段。适合承接案例的少量自定义字段。 |
| `contract_map` | 把案例要求字段映射到本脚本结果里的值。值可为字面量，或 `{{点分路径}}` 占位符。 |
| `notes` | Agent 审阅提示（`draft-plan` 会写自动新图占位等提醒）；不参与执行。 |

`contract_map` 示例（把案例要求的 `deliverables` 映射到输出文件清单）：

```json
{
  "contract_map": {
    "deliverables": "{{output_files}}",
    "style_spec": "{{style}}",
    "figure_count": 3
  }
}
```

`{{...}}` 是受支持的最小子集：按 `result` 中的点分路径取值，不支持表达式。值不是 `{{...}}` 时按字面量写入。
如果字段仍无法解析，会记录在 `contract_gaps` 中。

## 图稿条目

每个 `figures[]` 条目至少有 `id` 和 `mode`；可用字段：

| 字段 | 适用模式 | 说明 |
| --- | --- | --- |
| `id` | 全部 | 图稿 id；也用来生成默认输出名。 |
| `mode` | 全部 | `restyle`（默认）、`compose`、`external`、`image`（必需新图占位/待生图）。 |
| `input` | restyle/external | 输入 SVG 路径（应保留的图稿）。 |
| `source_svg` | external | 外部工具/生图模型产出的 SVG；会重新过一遍样式与验证。 |
| `source_png` | external | 只有位图时的兜底；会记为 `partial` 并在 SVG 中以 data URI 嵌入位图，**不是**可编辑图稿。 |
| `generated_svg` | image/external | 工具产出 SVG 的回填路径；image 模式借此完成生成环节，优先于 `generated_image`。 |
| `generated_image` | image/external | 工具产出 PNG/JPEG 的回填路径；apply 会复制 PNG 并生成 self-contained SVG，状态仍为 `partial`。 |
| `prompt` / `image_prompt` | image | 新图的内容提示；显式给出时优先，否则由任务、`content`、`objects`、风格和 `task.md` 合成。 |
| `references` | image | 该图附加参考文件（相对/绝对路径）；全局风格板、参考图和素材会自动加入 `image_model_requests.json`。 |
| `auto_planned` | image | `draft-plan` 根据缺失的必需输出新图自动加占位时为 true；需审阅并替换/生成。 |
| `output_svg` | 全部 | 输出 SVG 相对路径；默认 `figures/<id>.svg`。 |
| `output_png` | 全部 | 输出 PNG 相对路径；默认与 SVG 同名 `.png`。若设为 `false` 则不出预览。 |
| `png_width` / `png_height` | 全部 | 指定预览像素尺寸；未给出时用 viewBox 尺寸。 |
| `reference` | restyle | 设为 `true` 表示该图作为样式/对象角色的参考（默认第一张）。 |
| `use_assets` | restyle | 覆盖顶层策略；`false`、`"matching"`、或素材键数组。 |
| `replace_assets` | restyle | 显式对象 → 素材映射。支持 `{"object_id": "asset_key"}` 或 `[{"object":"...","asset":"..."}]`。 |
| `replace_objects` | restyle | `replace_assets` 的别名。 |
| `title` / `caption` | compose | 新图标题/图注。 |
| `layout` | compose | 布局规格，见下。 |
| `objects` / `nodes` | compose | 对象清单，见下。 |
| `edges` | compose | 连接线；`from`/`to` 为对象 id，可带 `label`。 |
| `connect_sequence` | compose | 省略 `edges` 时是否按对象顺序自动连接。 |

### compose 的 objects

每个对象：

```json
{
  "id": "sample_tube",
  "asset": "sample_tube",
  "label": "Sample Tube",
  "box": false,
  "x": 100,
  "y": 200,
  "w": 240,
  "h": 260
}
```

- `asset` 可以是 `assets_map` 的键、素材文件名、素材路径；也接受 `asset_key` / `asset_path`。
- `label` 是图中必须逐字出现的文字；`name` 作为别名。
- 省略 `x/y` 时按 `layout.type` 自动排列；给出 `x/y/w/h` 则按坐标排版。
- `box` 默认：无素材时 `true`（绘制圆角卡片），有素材时 `false`。可单独覆盖。
- 对象 id 最好与 `style.json` / 素材键一致，便于应用对象样式与后续核对。

### compose 的 layout

```json
{
  "type": "row",
  "canvas": [1100, 640],
  "margin": 80,
  "gap": 90,
  "top": 180,
  "bottom": 110,
  "node_height": 260,
  "node_width": 260,
  "cols": 2,
  "box": false,
  "connect_sequence": true,
  "title": "...",
  "caption": "..."
}
```

- `type`: `row`（默认）/ `column` / `grid`。
- `connect_sequence: true` 且未写 `edges` 时按对象顺序画箭头；写了 `edges` 则以 `edges` 为准。
- 节点顺序、左右/上下方向、对象数量、箭头方向必须由任务描述逐项决定，不要默认“横向更自然”。
- 任务没有要求流程箭头时，不要自行添加边；`connect_sequence` 默认关闭。

### external

```json
{
  "id": "series_d",
  "mode": "external",
  "source_svg": "/app/work/generated/series_d.svg",
  "output_svg": "figures/series_d.svg",
  "output_png": "figures/series_d.png"
}
```

若外部产物只有 PNG：

```json
{
  "id": "series_d",
  "mode": "external",
  "source_png": "/app/work/generated/series_d.png",
  "output_png": "figures/series_d.png"
}
```

第二种情况会把位图嵌入 SVG，状态会降为 `partial`；除非案例明确允许位图，否则应回到矢量重建。
`generated_svg`/`generated_image` 是 `source_svg`/`source_png` 的便捷别名，可直接写在 `image` 或
`external` figure 上。

### image / 必需新图占位

`draft-plan` 会读 `output_contract.required_files`：如果其中要求某张 `series_*` 图片，但输入中没有对应
SVG 系列文件，且任务文本表明要新增/生成图，则自动加入：

```json
{
  "id": "series_c",
  "mode": "image",
  "output_svg": "figures/series_c.svg",
  "output_png": "figures/series_c.png",
  "auto_planned": true,
  "reason": "required output figure is not present among the input SVGs..."
}
```

首次 `apply` 会：
- 将有生成内容的图（如已完成图）正常输出；
- 对这些 image 占位保持 `status: "pending"`，并在输出目录写 `image_model_requests.json`（含 prompt、
  参考文件、素材、对象、标签、画布、目标输出和验收项）；
- 将整体 `status` 保持为 `partial`，在 `result.json`/`report.md` 记录 pending，不把它们算作完成。

按请求文件调用运行时图像工具后，在**同一 figure** 写：

```json
{
  "generated_svg": "/app/work/generated/series_c.svg"
}
```

（若只得到位图，则 `generated_image`。）重跑 `apply`：`generated_svg` 走外部 SVG 样式化并尝试纳入
`completed`（并重新进入 style/contract/verify 检查）；`generated_image` 会被嵌入 self-contained SVG，
但仍只是 `partial`。若不适用，
可以把占位改成 `compose` 或删掉（前提是 `output_contract` 不真的要求它）。

## 样式覆盖（style_overrides）

```json
{
  "style_overrides": {
    "palette": ["#1F4E79", "#C55A11", "#548235", "#7F6000"],
    "background": "#FFFFFF",
    "text_color": "#1A1A1A",
    "font_family": "Source Sans 3",
    "font_size": 16,
    "font_weight": "normal",
    "title_font_size": 30,
    "title_font_weight": "bold",
    "label_font_size": 16,
    "stroke_width": 2,
    "connector_width": 2.5,
    "connector_color": "#4B5563",
    "connector_dasharray": "none",
    "connector_linecap": "butt",
    "connector_linejoin": "miter",
    "object_styles": {
      "sample_tube": {"fill": "#1F4E79", "stroke": "#12324F"},
      "incubator": {"fill": "#C55A11", "stroke": "#7A350A"}
    },
    "marker": {"width": "10", "height": "10", "refX": "8", "refY": "4"}
  }
}
```

可覆盖的键以 `series_forge.py` 的 `build_style_lock` 为准；上面列出的是最常用项。`object_styles` 会
覆盖由参考图推导的对象样式；`marker` 会统一箭头的大小与定位。

## 案例交付契约

优先读 `case.json` 的 `output_contract`，让 `required_fields` / `required_files` 对齐案例要求，而不是对齐
这份文档。`draft-plan` 默认输出 `figures/<stem>.svg` 与 `figures/<stem>.png`；若契约要求别的路径，
修改 `output_svg` / `output_png`，并把 `style_config.json`、`asset_map.json` 等必要文件路径写进要求的
位置（脚本还会在缺文件时按 basename 尝试补齐，并报告 `contract_gaps`）。

`apply` 的 `--json` 输出会给出 `status`、`summary`、`contract_gaps`、`image_model_requests` 与
pending 图；`verify` 会重新核对字段、文件、样式、内容与 PNG。把它们作为交付前的最后一道门。

常见合同别名已在脚本中处理：`assets_map.json` ↔ `asset_map.json`、`style.json` ↔ `style_config.json`、
`style_lock.json`、`terms.json` ↔ `terms_applied.json`、`manifest.json` ↔ `figure_manifest.json`；
`required_fields` 还接受 `assets_map`、`style_lock`、`styles`、`asset_mapping`、`image_files`、
`figure_files`、`output_files` 等常见写法。仍无法满足的字段/文件会进入 `contract_gaps`，不要当成满足。
