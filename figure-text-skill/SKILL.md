---
name: scientific-figure-text
description: >
  科研图稿文字修正与中英双语排版：读取原图、目标标签及其位置/对象说明、准确替换文字或
  中英对照表与字体要求，只修改目标标签，生成案例要求的语言版本（中文/英文/中英双语）、
  标签核对结果和满足 output_contract 的 result.json。优先对 SVG 做确定性矢量改字；对
  位图/PDF 或已转曲文字，通过运行时生图/图像编辑模型完成，并逐项核对文字与非目标图形。
  Use when a task requires accurate scientific labels, numeral/unit/symbol corrections,
  bilingual layout, preserved non-target graphics, label verification, or an image-model
  editing workflow for raster scientific figures.
---

# Figure Text Forge — 科研图稿文字修正与中英双语排版

这个 Skill 把“改标签”拆成四个可执行问题：

1. **改什么**：哪些目标标签、哪些错字/数字/单位/科学符号，正确文字是什么；
2. **改成哪种语言**：中文、英文或中英双语，语言顺序和字体是什么；
3. **怎么改**：SVG 走确定性矢量层；位图/PDF/文字已转曲时调用运行时生图或图像编辑模型；
4. **怎么证明改对**：逐标签核对、非目标图形/文字保持检查、字号换行/遮挡检查、契约检查。

核心原则：**目标文字准确、语言版本严格符合、目标标签清楚且不遮关键内容、非目标图元原样**。
任何“看起来更好看”但改变科学内容、增删标签、删除限定语、换错语言或改动非目标图形的操作都不做。

> 目标输出语言由**案例输入**决定（`case.json` / 案例专属 `task.md`），绝不根据对话提示词语言、
> 题目标题的“中英双语”字样或通用评分说明猜测。通用题目描述可能列举“中文、英文或双语”作为
> 可选范围，那不是本案例的目标语言。若输入明确给出 `target_language`，以它为准。

## 不可违反的规则

1. **语言严格匹配**
   - 目标语言为 `en`：只输出对应英文版本；不要把英文标签改成中文，也不要生成多余的中文版本。
   - 目标语言为 `zh`：只输出中文版本；不要额外加英文。
   - 目标语言为 `bilingual`：按指定顺序输出中文和英文（默认 `zh` 在上、`en` 在下；若案例有
     明确顺序则用案例顺序）。
   - 不要为了“更完整”生成未要求的语言版本。若案例明确要求两个独立版本，为它们分别建立
     figure 条目，而不是把两种语言混进一个本应单语的标签。
2. **只用给定文字/对照表，不自行翻译或发明**
   - 输入给出“准确的替换文字”“目标语言版本”或“已确认的中英对照表”；只使用这些字符串。
   - 不翻译未给出译文的术语，不推断新的科学表述，不为了缩短标签而删掉限定语、单位、剂量、
     时间、温度、统计符号或数字。
   - 不得自行添加科学结论、误差、样本量或图注。
3. **只动目标标签**
   - 不改动非目标文字、图形、颜色、箭头、连线、布局方向、图例、坐标轴、对象数量和关系。
   - SVG 矢量路线会保留非 `<text>` 元素的属性/结构，并用结构签名比较；不要改用“整张重画”
     来代替改字，除非输入本来就是位图/转曲图片。
4. **必须给出实际产物**
   - 实际更新后的图稿（案例要求的语言版本）、标签核对结果、`result.json`；不是建议、草稿或
     仅说明“应该怎么改”。
5. **图像模型结果必须核对**
   - 位图/PDF 路线必须真正调用运行时提供的生图/图像编辑模型；模型生成后要逐项核对目标标签
     和所有非目标图元。未核对就填 `visual_verified: true` 是不允许的。
6. **如实报告**
   - 标签未找到、目标文字缺失、语言版本不满足、字体缺失、PNG/图像工具不可用、契约字段/文件
     缺失，都要写入 `result.json` 的 `uncertainties` / `limitations` / `label_check` / `contract_gaps`，
     不得假装完成或伪造核对结果。

## 运行环境与入口

- 运行时：
  - 输入：`/input/case.json`、`/input/task.md`，以及输入目录中的 SVG/PNG/PDF、标签表、字体说明等。
  - 工作目录：`/app/work`。
  - 输出目录：`/app/output`。
  - 运行时 Skills 挂载目录：`/skills/weekly-skill`（本 Skill）。下面用 `$SKILL_DIR` 表示它。
- 入口工具：`scripts/text_forge.py`。仅依赖 Python 标准库；PNG 预览/格式转换会尝试使用
  cairosvg、rsvg-convert、Inkscape、ImageMagick、Chrome/Edge 或 Pillow（可用则用）。
- 支持文本输入格式：JSON、CSV/TSV、YAML（若运行环境有 PyYAML）。目标/源标签可用列名或
  常见字段别名表达；不要依赖固定文件名。
- 输出契约：脚本会读取 `output_contract`，写入所需字段/文件，并报告 `contract_gaps`。

## 快速开始（推荐顺序）

```bash
SKILL_DIR=/skills/weekly-skill
CASE=/input/case.json
WORK=/app/work
OUT=/app/output

# 1. 发现输入：图、标签表、语言、字体、像素/矢量类型、output_contract
python3 "$SKILL_DIR/scripts/text_forge.py" inspect \
  --case "$CASE" --work "$WORK" --json

# 2. 生成可编辑的草稿 plan.json
python3 "$SKILL_DIR/scripts/text_forge.py" draft-plan \
  --case "$CASE" --work "$WORK" --out "$WORK/plan.json"

# 3. 阅读 task.md、case.json、output_contract 和 plan.notes，然后审阅/修改 plan
#    重点：target_language、figures 输出名、labels 的目标文字/位置/字体、
#    是否有多语言版本、位图是否需要 edited_image。
#    可加 --language en|zh|bilingual|source 或编辑 plan 来纠正自动判断。

# 4. 应用计划：生成图稿、标签核对、字体配置、manifest、result.json
python3 "$SKILL_DIR/scripts/text_forge.py" apply \
  --case "$CASE" --plan "$WORK/plan.json" --out "$OUT" --work "$WORK"

# 5. 独立复核（退出码 0 表示通过）
python3 "$SKILL_DIR/scripts/text_forge.py" verify \
  --case "$CASE" --result "$OUT/result.json"

# 6. 打开实际输出的 SVG/PNG（位图为模型产物）做视觉核对，必要时修改 plan 重跑。
```

> **如果 `inspect` 显示输入是 PNG/JPEG/PDF，或 SVG 中没有可编辑的 `<text>`**：不要停在第一次
> `apply`。走下面的“路径 B”：第一次 `apply` 生成 `image_edit_requests.json` 并保持 partial；
> 调用运行时图像模型、目视核对、把结果写入 `edited_image`/`visual_verified` 后重跑 `apply`。
> 只有第一次 `apply` 而不调用模型，不构成完成。

`inspect` 给出 `case_id`、任务材料、语言证据/语言候选、标签候选（label candidates）、
术语候选、字体候选、输出契约字段/文件、SVG 图的每个 `text` 元素（id/text/x/y/字号/可见性）
以及位图/PDF 图清单。**不要**只看文件名就开始改图。

### 先读什么，怎么判断

1. 读 `task.md` 的**案例专属部分**和 `case.json`。判断目标输出语言：
   - 优先看 `case.json` 中 `target_language` / `output_language` / `language_version` /
     `language`（以及常见同义字段）。
   - 如仅有 `task.md`，看案例专属指令，例如“请输出英文版本”“目标语言：中文”
     “请制作中英双语版本”。通用题面/评分说明中列举多种语言、或说“可能要求中文/英文/双语”，
     **不是**本案例目标语言。
   - 不要从你当前对话的语言、系统提示语言或案例标题的语言猜测。
   - 若 `plan.notes` 说明语言是从任务文本、标签列或默认值推断的，必须对照案例专属字段确认；
     必要时直接设置 plan 的 `target_language` 或 `draft-plan --language`。
2. 核对图的性质：
   - `.svg` 且文本仍是 `<text>/<tspan>`：走**矢量路径**（优先，精确且能保证非目标图元不变）。
   - `.png/.jpg/.webp/.pdf` 或 SVG 中文字已转为路径：走**图像编辑/生图模型路径**。
   - 同时存在 SVG 原图和 PNG 参考图：修改 SVG，PNG 作为参考或预览，不要把参考位图当作原图重画。
3. 核对标签表：
   - 行/对象里有目标标签 id、当前文本、正确文本、中文/英文、位置或 bbox、字体要求；
   - 可选择 `--map` 指定候选，或在 plan 中直接写 `labels` / `terms`。
   - `labels` 是整标签替换；`terms` 是词/子串级统一修正。不要混用导致同一标签被两个表冲突修改。
4. 核对 `output_contract` 的 `required_fields` 和 `required_files`：这会决定输出文件名/路径、
   `result.json` 字段、是否要求 PNG/CSV/特定字体文件。脚本会自动对齐常见字段名/文件名，但不
   应假设它一定认识所有自定义字段；必要时用 `result_extra`、`contract_map` 或修改 `outputs`。

## 计划（plan）里最重要的字段

完整 schema 见 `references/plan_schema.md`。最小要点：

```json
{
  "target_language": "bilingual",
  "language_order": ["zh", "en"],
  "font": {
    "zh_family": "Microsoft YaHei",
    "en_family": "Arial",
    "zh_size": 14,
    "en_size": 13,
    "line_height": 1.2
  },
  "figures": [
    {
      "id": "figure",
      "mode": "svg",
      "input": "/input/figure.svg",
      "source_svg": "/input/figure.svg",
      "output_svg": "figures/figure_bilingual.svg",
      "output_png": "figures/figure_bilingual.png"
    }
  ],
  "labels": [
    {
      "id": "label_1",
      "source": "Temp",
      "zh": "温度",
      "en": "Temperature",
      "element_id": "label_1",
      "target_language": "bilingual",
      "max_width": 160,
      "max_height": 80,
      "min_font_size": 8,
      "auto_fit": false,
      "font_size": 14,
      "vertical_anchor": "center"
    }
  ],
  "terms": [{"source": "Temperture", "target": "Temperature"}]
}
```

- **目标语言的确定**：顶层 `target_language` 或每个 figure/label 的 `target_language`。
  没有显式 case 字段时，`draft-plan` 可能根据标签列或案例专属说明推断，并在 `notes` 中提醒；
  此时必须人工确认。
- **标签定位**：
  - `id` / `label_name` / `element_id`：匹配 SVG 文本元素的 id、`data-label`、class 或祖先组 id。
  - `source`：当前文本；支持 NFC/空白归一化后精确匹配。
  - `position` / `bbox` / `x` / `y`：用于**查找原标签**的位置提示。
  - `match`：`auto`（默认）、`exact`、`substring`、`contains`、`term`、`regex`、`position`、`id`。
    - `exact` / `auto` 优先精确定位；`substring` 适合词级替换，但会保留原标签其它文字。
    - 若一个标签有中文/英文目标字段（`zh`/`en`），默认不走自动子串，避免把整标签翻译误当成词替换。
    - 找不到时先看 `id`/`position` 是否足够，再改 `match`；不要硬改无关的标签。
  - **输出位置**：若要移动标签，用 `target_x` / `target_y` / `target_position`（不是查找用的
    `x`/`y`/`position`）。默认保持原锚点/中心，只调整换行和字号。
- **换行/适配**：
  - `max_width`：按绘制宽度近似换行（拉丁按词、CJK 按字）；`max_height` + `min_font_size` +
    `auto_fit: true` 允许在必要时缩小字号以适配区域。没有要求时不要随意缩放。
  - `line_height`（默认 1.2）、`vertical_anchor`（默认 `center`，可 `top`/`bottom`/`below`）、
    `text_anchor`、`letter_spacing`。
  - 输入表格中的 `max_width`/`font_size` 会被保留；如没有，默认不凭空加约束。
- **字体**：顶层 `font.family` 可用于所有目标；`zh_family`/`en_family` 与 `zh_size`/`en_size`
  可分开控制中文/英文行。只对目标标签设置字体；非目标标签保持原字体。字体名必须在运行环境
  可用；不可用时记录限制/改用可用字体，不要静默忽略字体要求。
- **`terms`**：可给 list、from→to 映射或 CSV 路径；`terms_apply_to` 默认 `non_target`。
  - 若采用 `all`，词表也会在目标标签的每一行上应用；若无需修改目标标签内部词，使用
    `non_target` 或清空 `terms`。
- **`zh`/`en` 缺失**：`use_source_for_missing: true` 只在“保持现有另一种语言”得到案例许可时
  使用；否则必须从案例对照表补齐缺失译文，不得猜译。`draft-plan` 只会给明确的一对一缺失并
  在 notes 中提醒；请复核。
- **多图/多语言版本**：每张目标图一个 figure；如果案例要求同一张图的英文版和中文版两个独立
  文件，建立两个 figure 条目（不同 id、`target_language`、输出名）。不要额外生成未要求的版本。
- **字体/输出契约**：plan 的 `outputs`、`result_extra`、`contract_map` 可覆盖/补充自动输出。

## 路径 A：SVG 矢量改字（默认、优先）

适用：输入是 SVG，目标标签仍在 `<text>`/`<tspan>` 中。脚本会：

1. 解析文本元素、字体/锚点/变换位置、id/class/祖先对象 id；
2. 匹配目标标签；支持 ID、精确文本、位置/bbox、缺失源文本时按 ID/位置/语言文本定位；
3. 只改目标 `<text>`，保留所有非文本元素；双语写为每行一个 `<tspan>`，可设中/英不同字体，
   按 `max_width` 换行、按 `max_height` 自动适配；
4. 校验：目标文字是否符合给定目标、语言版本是否齐全、换行/字号、非目标文本/图形签名是否保持；
5. 输出 SVG、PNG 预览、label_check.json/csv、font_config.json、corrections_applied.json、
   figure_manifest.json、report.md、result.json、verification.json。

注意：

- **SVG 的 `<text>` 可以含多个 tspan**（例如上下标）；整标签替换会按目标文字重建文本行，
  不保留原内联上下标样式。若案例要求保留复杂内联格式，优先给该标签目标字符串使用 Unicode
  科学符号，或用 `match: substring` 在原文内替换词级错误，或让目标文字本身已包含准确符号。
- `vertical_anchor: center` 是按原标签视觉中心调整双语/多行块；若标签在框内/图形上方出现
  遮挡，改 `vertical_anchor`（`top`/`bottom`/`below`）、`target_y`、`font_size` 或换行；
  最后要以实际渲染的 PNG 目视检查为准。
- 文本宽度是基于字符类的近似测量，字体/字距/浏览器渲染可能有偏差；`max_width`/`auto_fit`
  是辅助，不是最终保证。必须查看实际图稿。
- 参考脚本：`references/workflow.md`、`references/text_rules.md`、
  `references/layout_and_fonts.md`、`references/verification.md`。

## 路径 B：位图 / PDF / 已转曲文字的图像模型路径

适用：输入是 PNG/JPG/WebP/PDF，或 SVG 中文字已转路径（不是 `<text>`）。这类情况不能用 SVG
矢量改字保证准确，应实际调用运行时提供的 **image generation / image editing model**（生图或
图像编辑模型）。

工作流：

1. 运行 `inspect` + `draft-plan`；图会以 `mode: "external"` 进入 plan。
2. 运行一次 `apply`。若尚无 `edited_image`，脚本会生成
   `/app/output/image_edit_requests.json`（含每张图的目标图、语言、每个目标标签的当前/目标
   替换、位置提示、术语、字体要求）。`apply` 会把状态标为 `partial/pending`，这是正常的
   “仍需模型一步”状态。
3. 使用运行时生图/图像编辑工具，**附上原图**，按 `image_edit_requests.json` 的 prompt
   或 `references/image_model.md` 的模板生成新图。必须：
   - 只替换列出的目标标签；所有其它图形、箭头、颜色、对象、布局、科学关系保持；
   - 不添加未要求的语言版本，不添加新的标签/水印/说明；
   - 使用目标语言对应的准确字符串、换行和字体要求（或最接近的可用字体）；
   - 输出清晰、与原图宽高比一致、分辨率足够的图。
4. 用图像查看/视觉能力逐项核对新图：每个目标标签的拼写、数字、单位、符号、语言行、换行
   和位置；确认非目标图形没有被改动、目标标签没有明显遮挡/拥挤/截断。不合格就重试，不要
   把未核对的图当完成。
5. 把新图路径写入 plan 对应 figure 的 `"edited_image"`，并**在核对后**设置
   `"visual_verified": true`（未核对时保持 false/不设置，并在 result 里如实记录）。
6. 重跑 `apply`；脚本会复制/转换图像、更新标签核对（`verification_method: "agent_visual_check"`）、
   清理旧的 `image_edit_requests.json` 并生成最终结果。
7. 运行 `verify`，并打开最终图再次确认。

示例 figure 字段：

```json
{
  "id": "figure",
  "mode": "external",
  "source_image": "/input/figure.png",
  "output_png": "figures/figure_bilingual.png",
  "edited_image": "/app/work/edited/figure.png",
  "visual_verified": true,
  "target_language": "bilingual"
}
```

注意：

- **不要把“视觉核对”当 OCR 自动验证**：位图的 label_check 通过是 Agent 目视断言，
  `verification_method` 和 `text_source` 会写明；未检查不要设置 `visual_verified`。
- 模型容易在中文/英文版本、单位大小写、上标/下标、数字和额外标签上出错；必须做逐标签核对。
- 模型容易改变背景、箭头、科学图形或构图；必须逐项与非目标原图比对。必要时让模型做小范围
  编辑、分区域修改，或回到矢量修复。
- 输出合同要求的格式（PNG/PDF/SVG 等）必须满足；如果模型只给出位图而合同要求矢量文件，
  需要用允许的方式补做/转换，并在 result 中写明方法/限制；不要伪造成“可编辑矢量”。
- 如果运行时没有生图/图像编辑工具，明确报告该限制，不要编造 `visual_verified` 或假标签核对。

## 语言版本处理清单（中 / 英 / 双语）

- **案例给的目标语言**：必须与输出图一致。不要输出未要求的语言版本。
- **中英双语**：
  - 每行一种语言；默认中文行在上、英文行在下；如案例有别的顺序，设置
    `language_order: ["en","zh"]` 或 label 的 `language_order`。
  - 使用同一目标标签的中/英译文，不把其中一个替换成未给定的机翻。
  - 注意两种字体的字号和行高；中文/英文字体可能不同。默认采用输入字体要求；没有要求时保持原字体，
    但要检查中文字符是否有可用字体，必要时使用可用的 CJK 回退字体并记录。
  - 两行都应在目标框/区域内，不遮挡对象，不超出画布。
- **单语**：把目标标签中原有另一种语言的行/内容替换为请求语言，不要保留多余版本。
- **只改错字/符号但语言不变**：目标语言用 `source`；不要趁机翻译或添加另一语言。
- **不能仅因为当前对话是中文**就把英文要求的图改成中文，也不能因为案例标题含“中英双语”就默认双语。
- 对给定术语必须使用给定译法；未给定的专业术语不自行决定。

## 输出契约、结果字段与文件

脚本优先在输出目录根写入这些规范文件，并同时写到 plan `outputs` / `output_contract` 要求的路径
（如名字不同会复制/转换）：

- 图稿：`figures/<name>.svg`、`figures/<name>.png` 或 plan/合同指定路径。
- 标签核对：`label_check.json`、`label_check.csv`（包含每个目标标签的 source/expected/actual、
  行、匹配方法、语言、字体、issues、pass；未匹配项、术语变更、外部模型核对方法也在其中）。
- 字体/样式：`font_config.json`（输入字体要求、选择字体、实际标签字体和限制）。
- 修正记录：`corrections_applied.json`、`corrections_applied.csv`、`label_map`。
- 可复用清单：`figure_manifest.json`（输入/输出图、标签、语言、字体、核对摘要）。
- 报告：`report.md`；运行日志：`run.log`。
- 核对：`verification.json`；最终元数据：`result.json`。

`result.json` 会自动包含常见字段：`case_id`、`status`、`target_language`/`language`/
`language_version`、`labels`、`label_check`（文件路径）、`label_check_results`（对象）、
`fonts`/`font_config`/`font_config_data`、`figure_files`/`svg_files`/`png_files`、`figures`、
`outputs`/`output_files`、`verification`、`output_contract`、`required_fields`、`required_files`、
`contract_gaps`、`uncertainties`、`limitations`。若合同要求额外字段，可在 plan 的
`result_extra` 或 `contract_map` 中提供；不要伪造无法提供的字段。

- `outputs`/`contract_gaps` 报告真实缺口；状态为 `partial` 时不要声称完全完成。
- 文件路径检查：`verify` 会核对 result、label_check、图像、required_fields/required_files。
- 查看 `verification.json` 的 `checks` 列表，特别关注 `label_check`、`graphics`、`non_target_text`、
  `language_version`、`png_previews`、`required_fields`、`required_files` 和 `external_visual_verification`。

## 视觉与文字核对（交付前必做）

对最终图稿（SVG/PNG/模型输出）逐项检查：

1. **文字**：每个目标标签逐字符与目标表比较（拼写、大小写、数字、单位、μ/µ、°C、±、×、
   上下标、百分号、统计符号、括号、标点）；不要只看“看起来像”。
2. **语言版本**：检查目标标签只出现要求的语言及行序；单语图没有另一种语言的残留，双语图两行都在。
3. **排版**：行是否合理、字号是否协调、行距是否过密/过松、位置是否锚定正确、是否重叠/遮挡
   图形/越界/截断。脚本的宽度/bbox 检查是近似，最终以实际渲染为准。
4. **非目标图元**：图形、颜色、箭头方向、连接关系、图例、坐标轴、对象数量和非目标文本是否原样。
   SVG 用 `verification.json` 的结构签名/非目标文本检查；位图用目视对比；不通过就重试/修复。
5. **交付契约**：要求的文件和字段是否齐全，文件名/语言版本是否与 `output_contract` 一致，
   `result.json` 的 `status`/`contract_gaps` 是否诚实。

详细检查表见 `references/verification.md`；常见错误见 `references/troubleshooting.md`。

## 包内文件

- `SKILL.md`：本入口。
- `scripts/text_forge.py`：G04 文字工作流（`inspect` / `draft-plan` / `apply` / `verify`）。
- `scripts/svg_support.py`：共享的 SVG 解析/样式/PNG 渲染支持库（从本作者的系列图工程中复用；
  G04 规则全部在 `text_forge.py` 中）。
- `references/`：工作流、计划 schema、文字/字体规则、生图工作流、核对、排障。
- `examples/`：两个自备合成样例（英文文字/单位修正；中英双语）、可直接运行的
  `plan.example.json` 和 demo SVG；不含官方隐藏案例结果。
- `SUBMISSION.md`、`README.md`、`GITHUB_URL.txt`、`LICENSE`：提交说明与公开链接。

## 适用边界与已知限制

- 本 Skill **不自行翻译**；必须由输入提供准确文字或中英对照表。输入没给某个译文时，应报告缺失，
  而不是猜。
- SVG 文本编辑依赖文本仍是可编辑 `<text>`；已转路径/位图/复杂内嵌图像需走图像模型或重建矢量。
- 标签宽度估计是近似（字符类估算），字体字距和渲染器差异会影响实际换行；务必看真实 PNG。
- PNG 预览/格式转换依赖运行环境已安装的渲染器或 Pillow/ImageMagick；若都不可用，SVG 仍在，
  但 PNG 契约会报告缺口。
- 图像模型路线要求 Agent 做实际目视核对；脚本只记录 Agent 的断言和限制，不伪造 OCR 结果。
- 不处理需要重新生成整张科学图、重新绘制对象、篡改科学数据、或需要用户另行确认版权的任务。
- 官方 G04 隐藏案例文件没有随公开产物提供；本 Skill 的验证基于公开题面与自建合成案例，
  没有编造基准分数。

> 最重要的交付检查：**目标文字是否正确、语言版本是否严格、目标文字是否清楚可读、非目标图形
> 与关系是否保持原样、实际文件与 result.json 是否满足 output_contract。**
