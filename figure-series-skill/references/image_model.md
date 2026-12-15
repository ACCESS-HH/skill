# 生图模型使用协议（新增 / 替换图）

本 Skill 的默认路线是“矢量优先”，但**新增或替换图稿**确实可能需要生图模型：新的科学插画、纹理、
无法由给定素材组合出来的对象、或案例明确要求图像生成时。这里给出可执行、可验收的调用协议。

`draft-plan` 会把 `output_contract.required_files` 中缺失的 `series_*` 图自动加入为
`mode: "image"` 占位（`auto_planned: true`，inspect 中见 `new_figure_hints`）。首次 `apply` 会生成
`image_model_requests.json` 并保持 `partial`；这不是最终交付。按本协议生成后把 `generated_svg`
（优先）或 `generated_image` 写入对应 figure，再重跑 `apply`。

核心目标不是“生成一张好看的图”，而是**生成一张属于同一系列、内容正确、可用且尽量可编辑的图**。
因此，文字、对象数量、素材身份、布局方向和科学关系必须由 Agent 逐项核对；不要让扩散模型替代事实决策。

## 0. 什么时候调用，什么时候不调用

| 情况 | 推荐 |
| --- | --- |
| 已有 SVG 系列统一色彩/字体/线宽/箭头 | **不要用生图模型重绘整图**；用 `restyle` |
| 给定素材替换已有对象 | 用 `restyle` + `use_assets`/`replace_assets`；不重绘素材 |
| 给定素材组成新增流程图/结构图 | 用 `compose`；素材、标签、数量都可控 |
| 需要新的科学插画、复杂机理、纹理、风格化绘制 | 调用生图模型 |
| 已有图稿是位图或不可解析的复杂 SVG | 用图像工具/重建；明确不可编辑限制 |
| 案例明确要求调用生图模型 | 调用；但仍用本协议做参考、核对和矢量收尾 |

如果任务只是“风格统一”，把已有 SVG 交给生图模型重画通常会损失标签准确性、对象数量和可编辑性；
本 Skill 不会把这种做法作为默认。

## 1. 调用前必须准备

1. 先对已有图运行 `apply`，得到：
   - `style_sheet.svg` / `style_sheet.png`（可交给模型作风格参考）；
   - `figures/*.svg` 与 `figures/*.png`（已统一的系列参考图）；
   - `style_prompt.txt`（共享风格描述）；
   - `asset_map.json` 与素材文件（对象参考）；
   - **`image_model_requests.json`**：为 `mode=image` 的必需新图生成的请求文件，含 prompt、style/  
     参考文件、素材参考、对象/标签、目标输出、验收项和下一步。优先按该文件的请求调用工具，不要
     忽略它。若任务能用给定素材 compose，应优先改 plan 为 `compose`，而不是用生图模型重画。
2. 从任务/案例中写出**内容规格**（不能凭感觉）：
   - 图的目标/用途；
   - 必须出现的对象、素材、数量、关系/箭头方向；
   - 标签精确拼写（含大小写、单位、上下标）；
   - 布局方向、面板顺序、画布比例；
   - 允许与不允许改动的内容。
3. 发现运行时实际暴露的图像生成/编辑工具和 schema（不要假设工具名；读取工具列表和
   `/input/environment/resources.yaml` 等环境说明）。确认它支持：
   - 参考图（reference images）？多张？
   - 图像编辑/掩码/图生图？
   - 种子/随机性？输出格式 PNG/SVG？
   - 尺寸/比例？
   - 能否传入 SVG 作为参考？
4. 工具若只支持文生图，仍尽量提供结构参考（已统一的系列图/风格板/素材图）；不要只写一句“统一风格”。

## 2. 保持一致性的调用规则

- **同一模型、同一版本、同一比例**：整个系列使用同一图像模型和画幅比例；不要一张图换一个模型。
- **同一份风格提示**：使用 `style_prompt.txt` 中的共享风格描述，不要针对不同图重写风格语言。
- **同一组参考**：建议固定传：
  1. 至少一张已统一的系列图（风格 + 对象线条/字体感觉）；
  2. `style_sheet.png` 或 `style_sheet.svg`（调色板/字体/线宽）；
  3. 相关素材文件（指定对象身份与画法）；
  4. 若可传多张，再加一张结构最接近的参考图。
- **固定随机种子**：支持 seed 时，同一批图/同一系列使用同一 seed；需要变化时优先通过内容/参考图调整，
  而不是随机换风格。把 seed、模型、prompt、参考图记入结果（`image_model` 或 `work/image_calls.json`）。
- **图文分离**：对文字准确性要求高的图，优先让模型生成不含标签/仅含图形的画面，再用矢量层叠加
  精确标签；或者生成完整图后逐字核对。不要把文字正确性交给模型。
- **图生图/编辑优先**：如果任务只是替换系列中的某个对象/某张图的一部分，使用图像编辑/重绘区域/
  掩码，保留区域外像素；不要重新生成整张图。
- **单次只做一件事**：新增一张图就生成一张图；不要一次生成拼图后再裁切。
- **控制尝试次数**：每张图建议 2–3 次以内；先修正 prompt/参考图，再考虑换 seed；不要消耗完运行预算。

## 3. Prompt 模板

`style_prompt.txt` 已经包含共享风格描述；下面给出逐图 prompt 的推荐结构。将 `{}` 内容替换为实际内容。

```text
You are creating ONE figure in an established scientific figure series.
The series must look like it was produced by the same designer with the same style system.

=== STYLE LOCK (match exactly) ===
{style_prompt.txt 内容}
Palette: {palette}
Background: {background}
Font: {font_family}; body {font_size}; title {title_font_size}
Text color: {text_color}
Strokes: {stroke_width}; connectors: {connector_width}, {connector_color}, dash {connector_dasharray}, caps {connector_linecap}
Object drawing: flat/clean vector-like scientific illustration, consistent outlines and icon style; no photorealistic rendering; no gradients/textures unless present in the series.

=== FIGURE JOB ===
Figure id: {id}
Purpose/content: {从 task.md 摘录}
Layout orientation: {left-to-right / top-to-bottom / grid/panels; exact order: ...}
Canvas/aspect ratio: {W}:{H}; preserve margins and whitespace similar to references.
Number of objects/nodes: {N}; relationships: {edges/arrows with directions}.

=== CONTENT CHECKLIST (must all appear, no extras) ===
- {object/asset 1} × {count} — label: "{exact label}"
- {object/asset 2} × {count} — label: "{exact label}"
- ...
- Arrows/connectors: {from -> to, direction, label}
- Titles/captions: "{exact title}" / "{exact caption}"

=== ASSETS AND REFERENCES ===
Use the provided assets; do not redesign or replace them:
- {asset key}: {asset file / reference image}
- Style reference: {style_sheet.png}; series reference: {figures/series_a.png}; structure reference: {...}
Keep the same object shapes/proportions/orientation shown in the assets.

=== NEGATIVE CONSTRAINTS ===
Do not add, remove, duplicate, merge or reinterpret objects or nodes.
Do not change the number of objects, arrows, panels or labels.
Do not invent labels, numbers, units, legends or annotations.
Do not change the palette, background, font style, stroke weight or icon style.
Do not use a different aspect ratio.
No watermarks, no extra signatures, no unrelated decorations.
Keep all text legible and spelled exactly as given.

=== OUTPUT ===
One PNG image (or SVG if the tool supports it), {W}×{H} or 2× resolution, {background} background, same aspect ratio as the reference series. If the tool returns text-free artwork, leave the label areas blank for vector overlay.
```

注意：模板里的“content checklist”必须来自案例任务，不要自己补齐或改写字段。如果任务给出的标签很少，
就不要擅自增加标题、图例或说明。

### 具体示例（本仓库合成案例的 `series_c`）

```text
You are creating ONE figure in an established scientific figure series.
Match the established style exactly.

STYLE LOCK:
Clean flat vector scientific illustration; white/very light background #FBFCFE; palette #2F5D8A, #D9822B, #3F8F73, #39424E, #8A94A0; DejaVu Sans; body 16/title 30; dark text #26303A; 2 px shape outlines; 2.5 px connectors #4B5563; solid lines; subtle rounded corners; no shadows/gradients/textures.

FIGURE JOB:
A single left-to-right lab workflow with exactly 3 objects in this order: sample tube → incubator → microplate reader.
Horizontal row, two right-pointing arrows between consecutive objects.
Title: "Lab workflow: sample preparation".
Caption: "Series C — composed from the reusable asset relation".

CONTENT CHECKLIST:
- Sample tube × 1, label "Sample Tube"
- Incubator × 1, label "Incubator"
- Microplate reader × 1, label "Microplate reader"
- 2 arrows: sample tube → incubator; incubator → microplate reader.
- No other objects/labels.

ASSETS:
Use the provided sample_tube.svg, incubator.svg, plate_reader.svg. Keep their shapes and proportions; recolor/style consistently with the style lock.

REFERENCES:
style_sheet.png; figures/series_a.png; figures/series_b.png; the three asset SVG/PNGs.

NEGATIVE:
No extra objects, labels, arrows, background shapes or decorative elements; no missing objects; no palette/font/stroke changes; no change of direction/order; no watermarks.

OUTPUT:
1100×640, light background #FBFCFE, same aspect ratio as references.
```

同样的内容如果由 `compose` 生成，结果会直接是矢量可编辑的；生图版本应只用于任务确实要求
“插画/图像生成”或无法由素材编排的场景。

## 4. 调用后逐项验收

对每张模型输出，至少检查：

- **标签**：拼写、大小写、单位、上下标、换行；是否多/少/错/乱码；是否与任务清单逐字一致；
- **对象与素材**：对象数量、种类、彼此关系、素材身份（是否明显不是给定素材的形状）、是否多出/缺失对象；
- **布局**：左右/上下方向、面板顺序、节点数、箭头方向；是否改变构图；
- **风格**：背景、调色板、字体感觉、描边宽度、图标画法、圆角/阴影/纹理是否与参考一致；
  有没有突然变成照片写实/3D/不同描边/不同字体；
- **可读性**：裁切、重叠、过小文字、留白不足；
- **可编辑性**：模型输出 SVG 还是 PNG？若为 PNG，是否只有位图；案例是否允许？
- **水印/无关元素**：是否有模型水印、额外标注、随机图形。

不通过时：
1. 先修正 prompt 中的具体问题（例如标签拼错、对象数错、方向错、风格漂移）；
2. 指定更紧的参考/结构约束，或使用图像编辑/掩码只改出错区域；
3. 若标签是主要问题时，改为无文字生成 + 矢量叠加；
4. 仍不可控则改用 `compose`/手工矢量重建，并记录限制。

## 5. 模型输出如何接入交付

- **SVG 输出**：保存为 `/app/work/generated/<id>.svg`；在对应 `mode: "image"` 的 figure 中写
  `"generated_svg": "/app/work/generated/<id>.svg"`，再重跑 `apply`；脚本会把它当作外部 SVG 重新套
  共享样式、纳入 `style_audit` 与契约检查。也可以在 plan 中新增 `mode: "external"` 条目并设
  `source_svg`（`generated_svg` 是其别名）。
- **PNG 输出 + 案例要求可编辑 SVG**：不要直接把 PNG 塞进文件冒充完全可编辑图。优先使用模型输出
  作为对象/视觉参考，用 `compose` 或 SVG 重建对象、标签、连接；若必须保留模型原创画面，可在
  SVG 中把它作为参考层并叠加可编辑文字/标注，明确说明哪些部分不可编辑。
- **PNG 输出回填**：在对应 `mode: "image"` figure 中写
  `"generated_image": "/app/work/generated/<id>.png"`（或 `mode: "external"` + `source_png`）。
  脚本会复制 PNG 并把位图以 **data URI** 嵌入 self-contained SVG（不再引用本机 `file://`），但仍
  标记为 `partial`，因为嵌入位图不是完全可编辑的矢量科学内容；记录该限制，不能声称它是完整矢量。
  提交前应核对最终文件是否满足任务对可编辑 SVG 的要求。
- **结果记录**：建议在 `plan.image_model`（或 `result_extra`）记录：工具名、模型、seed、prompt 文件、
  参考图列表、输出文件、重试次数；脚本会把它写进 `result.json` 的 `image_model` 字段。

## 6. 如果运行环境没有生图工具

不要伪造“生图模型调用”。检查环境说明/工具列表；如果确认没有可用图像生成工具：

- 已有图：用 `restyle` + `compose` 完成可交付部分；
- 确实无法由矢量/素材完成的新图：保留 `mode: "image"` 的占位并运行 `apply`，产出
  `image_model_requests.json`，在 `result.json` 中记录 `status: "partial"` 和未完成原因；
- 不要把位图当作矢量，不要把未生成的图/占位图当作完成；
- 在 `report.md` / `uncertainties` 里说明需要什么工具或素材。

**判准**：交付物是否准确包含任务指定的对象/素材/标签/数量/方向、是否与系列风格一致、是否可编辑、
是否诚实。不要为了“看起来像用了生图模型”而牺牲这些。
