# 排障 / Troubleshooting

## 语言判断

**现象：自动 plan 选了错的 target_language / 出现未要求的版本。**
- 检查 `plan.language_evidence` 与 `plan.notes`；若来源是 `task`/`language_columns`/`default`，
  以案例专属 `case.json` 字段或案例说明为准。
- 用 `draft-plan --language en|zh|bilingual|source` 或直接修改 `plan.target_language`。
- 不要因为当前对话是中文就认为要中文版；案例要英文时只改英文标签。也不要因为题目标题含
  “中英双语”就默认双语；检查案例目标字段。
- 若某 label 有 `zh`/`en` 但目标只是其中一个，检查 `target_language` 与 label 是否被 figure
  的 target_language 覆盖；确保没有用错字段。
- 若只缺一种语言译文：不要猜；补案例对照表或在 result 中记录缺失。`use_source_for_missing`
  只在案例允许保持现有语言/原有语言时使用。

## 标签没匹配上

**现象：`unmatched_labels` 有内容，或 label_check 为空/失败。**
- 看 `inspect` 中该图的 `texts`：当前文本是否带换行/空格/不同引号/不同大小写？看 `id`/class/
  祖先 id；在 plan 中改用 `element_id`/`id` 或 `position`/`bbox`。
- 标签表 source 是整标签还是只是一个错词？前者用 `match: exact`/`auto`，后者可用
  `match: substring` 或放入 `terms`；不要把两者混淆。
- 位置提示：`position`/`bbox`/`x`/`y` 按源图坐标系；坐标可能来自旧图/不同缩放，先用
  `inspect` 的坐标修正；`position_tolerance` 可调。
- 源文本为空但目标有 ID：确保 plan label 的 `id`/`element_id` 与 SVG 元素/组 id 对应。
- 标签可能位于 `<g id=...>` 内；脚本会匹配祖先组 id，但对象组有多个文本时要加 source/id 精确化。
- 如果标签文字已转路径（SVG 中只有 path/无 `<text>`），矢量路径不可能用本工具改字；改走图像
  模型路线或在矢量层重建。

## 目标标签文字不匹配/被改了别的文字

- 常见原因：`match: auto` 对无 `zh`/`en` 的 correction 标签启用子串匹配，把长标签中一部分
  替换成整目标；或同一 source 在图中出现多处（默认全部命中）。
- 先 `inspect` 看所有文本。给目标加 `element_id`/`position` 精确化，或改 `match: exact`；
  需要词级替换时目标文字应是该词；如目标是完整新标签，使用 `source` 为完整旧标签、
  `match: exact`。
- `conflicting target instructions`：同一个元素被两个标签指令给出不同目标（常见于 case.json
  内嵌标签与独立 labels.csv 重复）。只保留一个来源/合并相同目标，或删掉多余条目。
- 若一个标签目标包含多个语言，确保 `target_language` 是 bilingual；单语模式可能把双语目标
  当作一个字符串或不按预期选择字段。

## 换行/遮挡/字号

- 输出文字超出/被遮挡：给 label 加/调整 `max_width`（根据对象/框）、`max_height`、
  `min_font_size`/`auto_fit`；或设置 `target_y`/`target_x`/`vertical_anchor`。
- 双语块向上/向下跑：试 `vertical_anchor: "center"` / `"top"` / `"bottom"` / `"below"`；
  确认原标签是框内文本还是对象上方文本。
- 字体大小失衡：设置 `zh_size`/`en_size` 或 label 的 `font_size`；不要把字号缩到不可读；
  检查中文/英文字体是否可用。
- 测量与真实渲染不一致：脚本的字符宽度是近似估计；请用实际输出的 SVG/PNG 目视检查。必要时把
  `max_width` 调小 5–15%、改 `line_height` 或调整位置后重跑。
- 不要移动/缩放非目标图形来给文字让位。

## 字体/渲染

- PNG 生成失败：`label_check` 仍可能有 SVG；查看 result 的 `limitations`/`contract_gaps`。
  尝试安装/启用 cairosvg、rsvg-convert、Inkscape、ImageMagick 或 Chrome/Edge；若合同要求 PNG
  而没有渲染器，需补工具或如实报告。
- 字体缺失/中文显示方框：检查运行环境是否有所需字体；在 `font`/`font_config` 记录限制，
  换可用 CJK 字体并重新目视检查。不要把缺字体标为已满足。
- 字形符号缺失（µ、°C、上下标）：选有该字形的字体；避免用不支持的默认字体。
- SVG 中字体用 family 名称引用；如输入提供字体文件而环境未安装，需由 Agent 安装/可用替换，
  并在限制中说明；二进制字体不要放进 Skill 包。

## 图像模型路线

- 第一次 apply 后状态 partial/pending、出现 `image_edit_requests.json`：正常，先调用模型。
- 模型改了别的对象/背景/箭头/增加了标签：不要 visual_verified；缩小更改范围、重试，或改回矢量。
- 模型尺寸/比例/字体/语言错：重新生成或后处理，再核对。`label_check` 对于位图只有 Agent 目视
  断言，不是 OCR。
- 模型给位图但合同要 SVG/PDF：按合同要求补转换/重建并记录；不要把位图包装说成可编辑矢量。
- 没有图像模型/图像编辑工具：如实报告，不能用文字描述假充输出。

## 合同/验收

- `contract_gaps` 有 `required_field:*`：用 `result_extra`/`contract_map` 或改 plan；若确实无法
  提供，保留缺口并说明。不要填假值。
- `required_file:*`：
  - 检查 plan `outputs`/figure 输出名是否对应；
  - 可通过 `inspect`/`--json` 看 required_files；
  - 常见别名：label_check、fonts/font_config、corrections、figure_manifest、report、result；
  - PNG 可由 SVG 渲染；PNG→JPEG 等需要 Pillow/ImageMagick，失败会记录；
  - 合同要求的语言版本/文件名可能需要在 plan 里明确设置。
- 合同字段用了非常规名字：读 `case.json` 的 `output_contract`，在 plan 的 `contract_map` 写
  `{{label_check_results}}`/`{{outputs}}` 等；然后在 result 中检查。
- `result.json` 存在但 `status=partial`：读 `summary`、`verification.checks`、`contract_gaps`、
  `uncertainties`、`limitations`，不要只凭产物存在判断完成。

## 环境/路径

- 运行时每个案例的 `/input` 结构可能不同；不要硬编码 `figure.svg`、`labels.json` 等。先
  `inspect` 的 `files`/`figures`/`label_candidates`。
- 相对路径按 case/plan/work/out 目录解析；如果 plan 从别处搬来，确认输入路径仍可解析。
- 输出必须写到 `/app/output`（或 `--out` 指定的结果目录）；不要在 `/input` 原图路径上直接覆盖。
- 外部图 `edited_image` 路径若变化，更新 plan 后重跑 apply；不必手动复制到输出目录。
- 本 Skill 不访问网络、不读取任何凭证；不要将 API Key/token/密码写入任何文件。
