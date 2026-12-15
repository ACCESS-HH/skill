---
name: scientific-figure-series
description: >
  科研系列图风格统一与素材复用：处理多张现有/新增/替换的科研图稿以及
  style.json、assets_map.json、terms.csv；锁定配色、字体、字号、线宽、箭头、背景和对象画法，
  保留科学内容、标签、布局方向与节点数量，输出可编辑 SVG、PNG 预览以及可复用的样式与素材配置，
  自动为必需但输入中不存在的新图生成 image-model 请求，并在生图后回填、重跑和核对。支持 CSS
  作用域选择器/变量/HSL 与对象标签回退绑定。Use when a task requires a consistent series of
  scientific figures, reusable object/asset mapping and style configuration, editable SVG plus PNG
  previews, or image-model generation that keeps content and layout aligned with an existing series.
---

# Series Forge — 科研系列图的素材复用与风格统一

> **v1.1**：新增必需新图的自动识别与 `image_model_requests.json` 闭环、素材与系列同目录时的
> 自动区分、嵌套/多形态 `assets_map` 解析、对象标签回退绑定、CSS 作用域选择器/CSS 变量/HSL
> 色彩解析，以及更完整的输出契约字段/文件名别名。

这个 Skill 把“系列图风格统一”拆成**样式锁定（style lock）**、**内容锁定（content lock）**、
**素材/术语复用**、**可编辑交付与验证**四件事。它既能处理已有 SVG 系列，也能：

- 用给定素材替换已有对象，同时保留原来的标签、位置和箭头；
- 用给定素材编排新增图；
- 指导运行时生图模型生成真正需要新绘制的图稿，并用矢量层锁定标签、节点数和布局方向。

核心原则：**科学内容、标签、对象/节点数量、布局方向和关系优先于视觉润色**。  
如果输入是已有 SVG，优先做确定性的矢量编辑；只有确实需要新图像内容时才调用生图模型。

## 输入与输出（以运行环境为准）

- 输入：`/input/case.json`、`/input/task.md`，以及任务附带的 `style.json`、`series_*.svg`、
  `assets_map.json`、素材 SVG、`terms.csv` 等。实际路径可能位于 `/input` 下任意子目录，必须递归发现，
  **不要假设固定文件名或固定图数**。
- 工作目录：`/app/work`；输出目录：`/app/output`。
- 本 Skill 文件在运行时的实际目录以环境为准；下文用 `<skill-dir>` 表示。
- 最终必须把结果放在 `/app/output`，并让 `result.json` 包含 `case_id` 与案例 `output_contract`
  要求的全部字段/文件。脚本会自动读写并报告 `contract_gaps`；不要用猜测替代检查。
- 包内只放纯文本文件（`.md`、`.py`、`.json`、`.svg`、`.csv` 等）；运行期生成的 PNG 可以放在输出目录，
  不要把 PNG/PDF 等二进制文件作为提交的 Skill 包内容。

## 快速开始

```bash
SKILL_DIR=/path/to/this/skill

# 1) 发现实际输入、样式、素材、术语、输出契约
python3 "$SKILL_DIR/scripts/series_forge.py" inspect \
  --case /input/case.json --work /app/work --json

# 2) 生成可编辑的起始计划（会重排样式、按匹配素材替换对象；为必需但缺失的新图加 image 占位）
python3 "$SKILL_DIR/scripts/series_forge.py" draft-plan \
  --case /input/case.json --work /app/work --out /app/work/plan.json

# 3) 阅读 inspect 输出和 task.md / case.json / output_contract，再编辑 plan.json：
#    - 哪些图保留，哪些图新增/替换；check new_figure_hints 与 required_files；
#    - 是否使用素材、对象与素材的对应关系；
#    - 新图用 compose 还是生图模型；draft-plan 会把 required_files 里缺失的 series_* 图
#      作为 mode=image 占位，但必须在 apply 后按 image_model_requests.json 完成生成；
#    - 输出文件名与 output_contract 对齐。

# 4) 生成图稿、预览、样式配置、素材映射、result.json、report.md
python3 "$SKILL_DIR/scripts/series_forge.py" apply \
  --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work --json

# 5) 若 status=partial 且 /app/output/image_model_requests.json 存在：
#    这不是最终交付。按请求文件与 references 调用运行时图像生成/编辑工具，逐项核对后把
#    generated_svg（优先，可编辑矢量）或 generated_image 写入对应 figure，再重跑 apply。
#    例：在 plan 的该 figure 中添加
#      "generated_svg": "/app/work/generated/series_c.svg"
#    或 "generated_image": "/app/work/generated/series_c.png"
#    pending 的 image 图在生成/回填前不能计为完成，也不要提前 verify 后就结束。

# 6) 复核样式一致性、内容保持、素材、契约与 PNG
python3 "$SKILL_DIR/scripts/series_forge.py" verify \
  --case /input/case.json --result /app/output/result.json
```

`apply` 不传 `--plan` 时会自动发现输入并生成计划（包含所需的 image 占位）；仍建议先用
`draft-plan` 审阅，尤其是需要新增/替换图的案例。`image_model_requests.json` 里的请求不是建议
清单，而是尚未完成的交付项：调用图像工具、核对、回填并重跑后状态才可能变为 `completed`。

## 必须遵守的顺序

1. **先读任务，再动图。** 读 `task.md`、`case.json`（尤其 `output_contract`）、输入清单和实际文件。
   先确认哪些图必须保留、哪些要新增/替换、必须出现哪些对象/素材/数量、哪些标签不能改、哪些术语要统一。
2. **先锁样式，再重绘。** 用 `style.json` 作为目标样式；其中没有定义的项用参考图（默认第一张，
   可在 plan 中用 `reference: true` 指定）推导，并在 `style_config.json` 里记录来源。
   若 `style.json` 的结构无法自动识别，在 plan 的 `style_overrides` 中显式给出
   `palette`、`font_family`、`font_size`、`stroke_width` 等，不要忽略它。
3. **先锁内容，再改视觉。** 不得改变科学内容、标签（术语映射除外）、对象/节点数量、布局方向、
   箭头方向和对象关系。不要为了“更好看”增删文字、对象或连接。
4. **素材优先使用给定文件。** 禁止用自己画的近似图替换案例提供的素材，也不要只把 `assets_map`
   写进结果而不画出来。需要新图时，用 `compose` 把给定素材编排进新图，或按 `references/image_model.md`
   调用运行时生图模型。
5. **交付必须可编辑、可复用、可审计。** 图稿保留 `<text>` 与矢量形状，另给 PNG 预览；
   `style_config.json`、`asset_map.json`、`terms_applied.json`、`figure_manifest.json` 可被后续新增/替换图继续使用；
   `result.json` 如实记录状态、验证结果、不确定项和限制。

## 四种图稿模式（写在 plan.figures 中）

| mode | 用途 | 输入 | 产物 |
| --- | --- | --- | --- |
| `restyle` | 保留原有内容和布局，统一风格；可配合素材替换 | `input` 原始 SVG | 新 SVG + PNG |
| `compose` | 从给定素材/对象编排一张新增图 | `objects`、`edges`、`layout` | 可编辑 SVG + PNG |
| `external` | 接收生图模型或外部工具产出的 SVG/PNG，再统一复核/样式化 | `source_svg`（或 `source_png`，可用 `generated_svg`/`generated_image` 别名） | 被纳入系列校验的图 |
| `image` | 必需但输入中不存在、需要生图模型新绘制的图；首次 apply 会生成请求，工具产出后回填 `generated_svg`/`generated_image` 并重跑 | `prompt` / 内容规格 / `references` | 生图请求 → 生成后回填的图 |

已有 SVG 的默认路径是 `restyle`。新图若能用给定素材和节点关系表达，优先 `compose`，这样标签、数量、
素材身份和可编辑性最可控；只有真正需要新绘制的科学插画、纹理或无法由现有素材组合出来的对象时，才调用
生图模型。调用协议见 [`references/image_model.md`](references/image_model.md)。

`draft-plan` 会把 `output_contract.required_files` 中缺失的 `series_*` 图片识别为新图，并自动加入
`mode: "image"` 占位（`auto_planned: true`，同时写入 `plan.notes`）。不要静默删掉这些占位：能由给定素材
组成就改成 `compose`，确实需要新绘制就保留 `image` 并按请求文件完成生成。`inspect` 的
`new_figure_hints` 也会列出这些必需新图。

### 素材替换

图条目默认采用 `use_assets: "matching"`：如果 `assets_map` 的键与图中对象 id/class/data-object 匹配，
该对象会被对应素材 SVG 替换，标签、箭头和对象位置保持不变。你应检查任务是否真的要求替换：

- 只想保留原对象：设 `use_assets: false`；
- 只替换部分对象：`use_assets: ["sample_tube", "incubator"]`；
- 对象 id 与素材键不同：用 `replace_assets` 显式映射，例如
  `{"old_object_id": "sample_tube"}`；或用 `replace_assets: [{"object": "...", "asset": "..."}]`；
- 需要新增图：优先用 `compose`，不要把新图硬塞进 `restyle`。

没有稳定对象 id 或对象是复杂路径时，素材替换会跳过并记录 `bbox_unavailable`；此时改用 `compose`
或用图像工具/手工矢量重建，并在 `result.json` 标注。对象组没有 id/class 时，脚本会尝试用组内标签
（如 "Sample Tube" ↔ `sample_tube`）回退定位并赋予稳定 id；匹配方式记录在 `asset_replacements[].match`。

`assets_map.json` 的值和 SVG 素材可以与 `series_*.svg` 放在同一目录（官方输入即可能如此）；发现逻辑
会按 `series_*` 命名、`assets_map` 引用和目录关系区分系列与素材，不会把 `sample_tube.svg` 之类误当成
另一张系列图。嵌套的按图/按素材映射、列表条目和 `.svg/.png` 引用也会被解析。素材目录/映射命名与系列
同名时，务必检查 `case_profile.json.series_detection` 与 `inspect` 输出的 `series`/`assets`。

### 新增图（compose）示意

```json
{
  "id": "series_c",
  "mode": "compose",
  "title": "Lab workflow: sample preparation",
  "caption": "Series C — composed from the reusable asset relation",
  "layout": {
    "type": "row",
    "canvas": [1100, 640],
    "connect_sequence": true,
    "margin": 80,
    "gap": 90,
    "node_height": 260,
    "top": 180,
    "bottom": 110
  },
  "objects": [
    {"id": "sample_tube", "asset": "sample_tube", "label": "Sample Tube"},
    {"id": "incubator", "asset": "incubator", "label": "Incubator"},
    {"id": "plate_reader", "asset": "plate_reader", "label": "Microplate reader"}
  ],
  "output_svg": "figures/series_c.svg",
  "output_png": "figures/series_c.png"
}
```

`layout.type` 支持 `row` / `column` / `grid`；也可以给每个对象显式 `x/y/w/h`。`edges` 省略且
`connect_sequence: true` 时按对象顺序连接。`box: true` 可给节点加圆角卡片；`box` 默认仅在无素材时启用。
任务若指定了对象/素材数量、朝向、左右/上下流程、面板顺序或标签，必须逐项写进 `objects`、`layout`
和 `edges`，再运行 `apply` 逐项核对。

## 样式抽取与“对象画法”规则

脚本使用的默认优先级（从高到低）：

1. plan 中显式的 `style_overrides` 与 `object_styles`；
2. `style.json` 中可识别的调色板、背景、正文/标题字号、字体、字重、描边、连接线、对象角色；
3. `reference` 图（默认第一张，可用 `reference: true` 指定）中同一对象的配色/描边、标题字号/字重；
4. 只对无法归类的元素使用最近调色板颜色。

画法是**按对象统一**的：同一个对象 id 在不同图里的主色、描边、字号角色保持一致；连接线统一
颜色、宽度、虚线、端点和箭头大小；背景与画布统一；标题/正文/标签使用锁定字体和字号层级。

如果 `style.json` 的键名不在脚本的通用识别范围内，`style_config.json` 中会保留 `raw_style`；
Agent 应在 plan 中显式写出 `style_overrides`，并用 `verify` 的结果确认。详见
[`references/style_lock.md`](references/style_lock.md)。

SVG 内的 `<style>` 规则也参与有效样式计算：支持标签/`.class`/`#id`/属性选择器、后代与直接子代
作用域、CSS `:root` 变量、`var(--x, fallback)` 继承/回退，以及命名颜色与 `rgb()`/`hsl()`；
`restyle` 会把目标样式写入内联样式/属性，避免旧 CSS 类覆盖。复杂伪类/兄弟选择器不是完整浏览器
CSS 引擎，必要时通过 `style_overrides` 或显式颜色处理。对象组没有 id/class 时，素材替换可按组内
标签回退定位并赋予稳定 id（`asset_replacements[].match = "label_ancestor"`），以便后续对象样式统一。

## 生图模型的使用边界（必须了解）

- **优先使用已有素材和矢量编辑**：能由给定素材、现有 SVG、术语映射、排版规则完成的内容，不要交给
  扩散模型，以免丢失标签、对象数量和科学关系。
- **需要新图时走 `image_model_requests.json` 闭环**：`draft-plan` 会为输入中不存在、但
  `output_contract.required_files` 要求的 `series_*` 图加 `mode: "image"` 占位；`apply` 会为这些
  图生成 `image_model_requests.json` 并保持 `partial`。这不是最终交付：要按请求文件调用工具，
  把结果写成 `generated_svg`（优先）或 `generated_image`，再重跑 `apply`。
- **需要新绘制时调用运行时暴露的图像生成/编辑工具**（不要假设工具名；按实际工具 schema 发现，例如
  `generate_image` / `image_generation` / `image_edit` 等）。先读取 `style_sheet.svg`、
  已统一的 `figures/*.svg`、`style_prompt.txt` 和 `asset_map.json`，再构造 prompt。
- **同系列一致性**：保持同一模型、同一比例、同一背景、同一风格提示；同一批生成使用相同随机种子
  （若工具支持），并把风格/参考图一起传入。不要一张图一种画风。
- **文字、节点数的最终决定权在矢量层。** 生图模型可能拼错标签或改变节点数；生成后必须逐项核对。
  如果模型只返回 PNG 而案例要求可编辑 SVG，用矢量方式重建标签/对象/连接（例如 `compose` 或 SVG 叠加），
  不要把只有嵌入位图的 SVG 当作可编辑图稿交付。若只能交付位图，必须在 `result.json` 中写明限制。
- **使用素材**：把给定素材文件作为参考/输入，不要用生图模型重新“发明”素材外观；若任务指定了对象与数量，
  在生成后逐个核对。
- 完整的提示词模板、参考图顺序、图像编辑/替换、重试和验收方法见
  [`references/image_model.md`](references/image_model.md)。

## 验收与交付

完成 `apply` 后必须：

1. **先处理 image 占位**：如果 `draft-plan` 加过 `mode=image` 占位，或 `apply` 输出
   `status=partial` + `image_model_requests.json`，先按请求文件生成并用 `generated_svg` /
   `generated_image` 回填，再重跑 `apply`；不要将这个中间态提交为完成。若任务其实能用给定素材
   `compose`，就把占位改为 `compose`，不要为已有素材凭空调用生图模型。
2. **看图**：打开/预览每张输出 PNG，核对标签、对象数量、左右/上下方向、箭头方向、间距、裁切、重叠、
   素材是否确实是案例给定素材、是否出现额外文字/对象；脚本只能算颜色/字体/结构，不能代替视觉检查。
   可用 `read_image` 或运行时视觉工具。
3. **跑 `verify`**：确认 `style_consistency`、`object_consistency`、内容保持、PNG、契约字段/文件通过；
   任何未通过项都要修复或如实写入 `uncertainties` / `limitations`。
4. **对齐 `output_contract`**：检查 `result.json` 是否含 `case_id` 与所有要求字段；要求文件是否都存在。
   若要求不同的文件名/目录，修改 plan 的 `output_svg` / `output_png` 重新运行；脚本会把常见别名
   （如 `assets_map.json` ↔ `asset_map.json`、`style.json` ↔ `style_config.json`、`manifest.json` ↔
   `figure_manifest.json`）补齐到合同路径，按图 id 补齐图片名，并记录仍存在的 `contract_gaps`。
5. **保留复用配置**：`style_config.json`、`asset_map.json`、`terms_applied.json`、`figure_manifest.json`
   必须随输出保留；后续新增/替换图继续使用它们，不要重新定义风格。`image_model_requests.json` 只表示
   尚未完成的请求；完成后应消失（或不再列出 pending 图）。
6. **诚实交付**：`status` 只能是 `completed` / `partial` / `failed`；不要把未验证、缺失或不完整的交付标成完成。
   文件、字段、验证结果和限制以 `result.json` + `verification.json` + `report.md` 为准。

详细交付与复用规则见 [`references/verification_and_delivery.md`](references/verification_and_delivery.md)。

## 常见失败与回退

- **无法解析 SVG / 输入不是 SVG**：若输入是位图或复杂绘图，转用工具/生图模型，但不能冒充可编辑 SVG；
  在计划中说明并记录限制。
- **没有本地 PNG 渲染器**：脚本依次尝试 cairosvg、rsvg-convert、Inkscape、ImageMagick、Edge/Chrome；
  若仍失败，使用运行时截图/浏览器/图像工具把输出 SVG 转成 PNG，同时保留 SVG；`result.json` 会记录
  `png_preview` 限制。
- **`style.json` 字段不认识**：保留 raw style，手工写 `style_overrides`；不要静默忽略目标风格。
- **对象 id 缺失/素材无法匹配**：不要猜素材；检查 `asset_replacements[].match` 是否出现
  `label_ancestor`。仍无法匹配时用 `compose` 或显式 `replace_assets` 映射，或调用生图模型，并在结果中
  记录未匹配素材；不要用系列素材文件冒充未知对象。
- **素材被误当成系列图/系列图漏掉**：检查 `case_profile.json.series_detection` 和 `inspect` 输出；
  官方输入可能把 `sample_tube.svg` 等素材与 `series_*.svg` 放在同一目录。脚本优先按 `series_*`
  命名并用 `assets_map` 排除素材；若自定义命名不适用，在 plan 中手动指定 `figures`，不要直接删素材。
- **`status=partial` 且出现 `image_model_requests.json`**：这是等待生图模型的中间态。按请求文件与
  `references` 调用工具，把 `generated_svg`/`generated_image` 写回 plan 对应 figure，重跑 `apply`；
  若没有生图工具，保留 pending 并如实记录，不要把它算作完成。
- **生图结果文字错/数量错**：优先用矢量层修正标签与结构；无法修复则重试或降级，不要提交错误标签。
- **PNG 包装不是可编辑矢量**：`apply` 会将 `generated_image`/`source_png` 包成 self-contained SVG（内嵌
  data URI，不再引用本机 `file://`），但仍标为 `partial`。需要可编辑交付时请改用 `generated_svg`
  或重建矢量对象/标签。
- **输出契约要求特殊字段**：读取 `output_contract`，在 plan 的 `contract_map` 中把字段映射到结果路径，
  或修改脚本生成的 `result.json` 前先运行 `verify`；不要删掉案例要求字段。脚本也提供常见字段别名
  （`style_lock`、`styles`、`assets_map`、`asset_mapping`、`figure_files`、`image_files` 等）。

## 包内文件

- `scripts/series_forge.py`：发现输入、抽取样式、重绘、素材替换、compose、PNG、验证、契约字段与报告生成。
- `references/`：工作流、计划 schema、样式锁定、素材/术语、生图模型、验证交付与排障细节。
- `examples/`：自备合成案例（输入、`restyle_assets` 与 `compose` 计划），用于无网络自测；
  示例输出只使用合成数据，不包含任何官方隐藏案例。
- `SUBMISSION.md`：挑战提交说明（好任务 / 好作品 / 好效果）。
- `GITHUB_URL.txt`：公开仓库链接（首行）。

更细的步骤、字段说明与示例见 [`references/`](references/) 与 [`README.md`](README.md)。
