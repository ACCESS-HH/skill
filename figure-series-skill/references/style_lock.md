# 样式锁定（Style Lock）

“风格统一”不是把图交给模型说“请统一风格”，而是先把可验证的目标样式固定下来，再让每张图
（以及新增/替换图）都按照同一份配置生成。`series_forge.py` 将目标样式写入 `style_config.json` /
`style_lock.json`，后续新增/替换图必须复用它们。

## 优先级

从高到低：

1. plan 的 `style_overrides` / `style.overrides`（最明确的人工决定）；
2. `style.json` 中可识别的样式字段；
3. `reference` 图（默认第一张系列图，可用 `reference: true` 指定）的有效样式；
4. 参考图的多数色/多数字体等统计值；
5. 仅在目标与参考都没有定义时才使用脚本默认值。

不要把“多数色”当作目标样式：如果 `style.json` 明确给出了颜色或字体，必须服从它；多数统计只用于
`style.json` 未提供该字段时的回退。

## 自动识别的样式字段

脚本接受常见的宽松结构（不要求固定 schema），例如：

```json
{
  "palette": {"primary": "#2F5D8A", "secondary": "#D9822B", "tertiary": "#3F8F73"},
  "background": "#FBFCFE",
  "text_color": "#26303A",
  "font_family": "Source Sans 3",
  "font_size": 16,
  "font_weight": "normal",
  "title_font_size": 30,
  "title_font_weight": "bold",
  "stroke_width": 2,
  "connector_width": 2.5,
  "connector_color": "#4B5563",
  "connector_dasharray": "none",
  "canvas": {"width": 1100, "height": 640},
  "objects": {
    "sample_tube": {"fill": "#2F5D8A", "stroke": "#1D3B57"},
    "incubator": {"fill": "#D9822B", "stroke": "#8A4B12"}
  }
}
```

也会尝试识别嵌套写法，如 `visual_style.colors`、`typography.fontFamily`、`lines.strokeWidth`、
`objects`/`components`/`assets` 等。无法识别的字段不会丢失：`style_config.json` 的 `raw_style`
保留完整原始 JSON；但**仅保留原始值不会自动作用到图稿**，此时必须在 `style_overrides` 中显式补上。

常用覆盖键：

- `palette`（颜色数组）与 `palette_named`（角色名 → 颜色）
- `background`、`text_color`
- `font_family`、`font_size`、`font_weight`
- `title_font_size`、`title_font_weight`、`label_font_size`
- `stroke_width`、`connector_width`、`connector_color`
- `connector_dasharray`、`connector_linecap`、`connector_linejoin`
- `marker`：`{width, height, refX, refY}`
- `object_styles`：对象/素材键 → `{fill, stroke, stroke_width}`（也接受直接给主色）
- `canvas`：`{width, height}`

## 有效样式计算（含 CSS）

`analyze` 不是只读元素上的 `fill`/`font-family` 属性。它会把 SVG `<style>` 的规则按标签、class、id、
属性和后代/子代作用域匹配到元素，再与 presentation attributes、inline style 按 CSS 优先级合并；
支持 `:root` 自定义属性、`var(--name, fallback)` 继承/回退、常见命名颜色、`rgb()` 与 `hsl()`。
restyle 会把锁定后的颜色/字体/描边/连接线写进内联样式或目标属性，所以旧 `<style>` 规则不会把已锁定的
颜色“赢回去”。复杂伪类、兄弟组合器和外部 `!important` 不在完整浏览器 CSS 引擎范围内；遇到这些情况
用 `style_overrides` 或排查具体元素，不要假设脚本会像浏览器一样处理所有 CSS。

## 样式锁包含什么

`style_config.json` 中至少有：

- `palette` / `shape_palette` / `palette_named`：目标调色板及角色色；`shape_palette` 会排除背景色，
  避免物件被映射成背景色；
- `background`、`text_color`：背景与正文颜色；
- `font_family`、`font_size`、`font_weight`、`title_font_size`、`title_font_weight`、`label_font_size`：
  字体与文字层级；
- `stroke_width`、`connector_width`、`connector_color`、`connector_dasharray`、`connector_linecap`、
  `connector_linejoin`、`marker`：轮廓与连接线；
- `object_styles`：对象/素材键的配色与描边；优先来自 `style.json` 的 `objects`，否则从参考图中
  同一对象的多数主色/描边推导；
- `canvas`：画布尺寸与参考 viewBox；
- `image_model_prompt`：给生图模型的共享风格描述（见 `image_model.md`）。

## 对象画法与跨图一致

同一对象（通过 `id` / `data-object` / `data-name` / `data-asset` / 有意义的 class 识别）在不同图里
会被统一到同一对象样式：

- 参考图/`style.json` 中该对象的主填充色、描边色被提取为目标；
- 其他图中同一对象的主色、描边被归一；
- 没有对象 id 的装饰性形状使用最近 `shape_palette` 颜色；
- 连接线独立于对象样式：统一连接线颜色、宽度、虚线、端点和箭头；
- 文字独立于对象填充：统一字体族、字号层级与文字颜色。

`verify` 的 `style_audit.object_consistency` 会检查同一对象键在不同图里的 fill 集合是否一致；
`backgrounds` 检查背景；`font_families`/`font_sizes`/`stroke_widths` 检查整体一致性；
`non_palette_colors` 检查是否有不在目标调色板/对象角色/连接线/背景/文字颜色里的颜色。

## 需要特别注意的情况

1. **`style.json` 有层级/角色**：若目标是“标题 30、正文 16、标签 14”，但 `style.json` 只写了
   `font_size: 16`，应在 plan 中显式写 `title_font_size`/`label_font_size`，并确保图中标题/标签
   有可识别的 class/id（如 `title`、`label`、`caption`）。脚本根据对象/元素 class/id 中的
   `title|heading|header|figtitle` 与 `caption|label|legend|note` 应用对应字号。
2. **字体名不可用**：SVG 只是声明字体族，最终渲染取决于运行环境的字体。目标字体在本地不存在时，
   预览会回退到可用字体；这不是“已统一”的充分条件。交付前检查目标字体是否安装（例如运行环境中有
   对应字体文件 / `fc-list`），或按任务允许的替代字体写进 `style_overrides`。不要悄悄换字体。
3. **渐变/图案/引用**：`fill="url(#...)"` 等不会被强制映射为纯色；如目标样式要求纯色，需在计划中
   决定是否保留渐变、并在 `result.json` 记录。隐藏的渐变/纹理可能造成 `style_audit` 与视觉不一致。
4. **文字被转成路径**：如果输入 SVG 的文本是 `<path>`，脚本无法读取/替换标签。必须用生图/矢量重建
   流程重建可编辑文字；在结果中标注“原图文本为路径”。
5. **画布尺寸不同**：`style_config.canvas` 记录参考画布；`restyle` 保留各图原有 viewBox（内容保持），
   跨图比例不一致时应在 `result.json` 记录；`compose` 使用锁定画布尺寸。
6. **对象样式不完整**：`style.json` 只写了主色、没有描边时，脚本会从参考图推导描边或使用调色板
   最近色；如果任务对描边/线宽有明确要求，请写 `object_styles.stroke` / `stroke_width`。

## 验证样式

运行：

```bash
python3 scripts/series_forge.py verify --case /input/case.json --result /app/output/result.json
```

重点看：

- `style_audit.font_families` 是否只有一个目标字体族；
- `font_sizes` 是否都在 `target_sizes` 内（标题/标签层级是否正确）；
- `stroke_widths` 是否都在 `target_stroke_widths` 内；
- `non_palette_colors` 是否为空（允许目标调色板、角色色、背景、文字、连接线、对象样式色）；
- `object_consistency` 是否通过；
- `backgrounds` 是否一致。

`style_audit` 只是结构与颜色层面的自动检查；**字体观感、图标画法、对齐、间距、字号是否易读**
仍必须由 Agent 通过视觉检查确认。
