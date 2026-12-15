# 工作流细节 / Workflow

## 1. 先建立事实底稿

```bash
python3 "$SKILL_DIR/scripts/text_forge.py" inspect \
  --case /input/case.json --work /app/work --json
```

检查输出中的：

- `case_id`、`task_sources`、`task_language`；
- `language_hints`（哪条来自 `case.json` 字段、标签表元数据或任务指令）；
- `label_candidates` / `terms_candidates` 的文件、行数、样例；
- `font_candidates`；
- `contract.required_fields` / `required_files`；
- `figures` 中每个 SVG 的 `text` 元素、id、x/y、字体、可见性、tspan 数；
- `raster_figures` / `other_images`。

如果同一输入有多个标签候选（例如 `case.json` 内嵌表和独立 `labels.csv`），先用
`draft-plan --map <candidate-id>` 选择，或在 plan 的 `labels` 中手写最终目标标签。不要让两个表
对同一元素给出不同目标；脚本会报 `conflicting target instructions`。

## 2. 语言判定（最重要）

目标输出语言由**案例输入**决定，不由当前对话/提示词语言决定，也不由通用题面中的
“中文、英文或双语”列表决定。

判定顺序建议：

1. `case.json` 中明确字段：`target_language` / `output_language` / `language_version` /
   `language` / `target_lang` / `output_lang` 等；
2. 标签表/术语表中的显式语言元数据或每行语言字段；
3. 案例专属 `task.md` 指令（“请输出英文版本”“目标语言：中文”“请制作中英双语版本”等）；
4. 标签列覆盖（仅有中英两列且无明确指令时的保守推断）；
5. 以上都没有：`source`（只改错字/符号、不切换语言），并在 notes 中提示。

`draft-plan` 会记录 `language_evidence`。如果 `notes` 说明语言来自任务文本/标签列/默认值，
先对照案例专属字段确认；必要时：

```bash
python3 ... draft-plan ... --language en
# 或直接编辑 plan.target_language / figure.target_language
```

- 案例要求英文：输出图中目标标签只出现英文；不要添加中文版本。
- 案例要求中文：同理。
- 案例要求双语：默认 `zh` 在上、`en` 在下；如果案例说英文在上，设置
  `language_order: ["en","zh"]`。
- 案例没有要求某种语言：不要额外生成该语言的图稿或版本。
- 案例要求两个独立版本（例如英文版和中文版各一个文件）：在 plan 中建立两个 figure 条目，
  分别设 `target_language` 和输出路径；不要只做一份混合文件。
- 如果输入给的正确文字本身就是双语（同一字符串含两种语言），可以使用
  `target_language: "bilingual"` + `target` 字符串中的两行；仍要核对两行都存在。

## 3. 目标标签表与 plan

```bash
python3 ... draft-plan --case /input/case.json --out /app/work/plan.json
```

审阅 plan：

- `figures`：源图/输出文件名是否符合合同；是否误把参考图/非目标图当作目标图；
- `labels`：每个目标标签的 source/current、target/corrected、zh/en、id、位置/bbox、字体；
- 是否有缺失的目标标签（标签表里有但 plan labels 为空）、未匹配源图元素的标签；
- `font`：字体要求是否来自输入；中文/英文字号是否分开；
- `outputs`：`output_contract` 要求的文件/字段是否会生成；可根据合同改输出名；
- `notes`：语言推断、未选中候选、缺失语言等。

自动 plan 的标签表字段识别是宽松的，但**不猜测**：

- 如果标签表只有目标标签文本和位置/对象说明（没有 old/source），可将该目标文本作为
  `source`，或用 `element_id`/`position` 匹配原标签；
- 如果标签表给的是“错词 → 正确词”，且该错词只是长标签中的一部分，使用
  `match: "substring"` 或把它放到 `terms`；不要让它把整个长标签替换掉；
- 如果目标是整标签替换，优先使用 `match: "exact"` 或 ID 定位；
- 缺少某个语言的译文时，不要自动猜。先确认案例对照表是否有该语言字段；只有案例明确要求
  “保留另一种现有语言”时，才使用 `use_source_for_missing: true`。

## 4. SVG 路径

```bash
python3 ... apply --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work
```

脚本默认：

- 只修改匹配到的 `<text>` 元素；对非目标图元不做属性改写；
- 目标语言为 `en`/`zh` 时只保留所选语言行；
- 双语标签写为一个或多个 `<tspan>` 行，字体可按中/英分别指定；
- 按 `max_width` 换行，`max_height` + `auto_fit` 可能在必要时缩小字号；
- 元素 id/transform/文本锚点/原有非目标样式保留。

生成后：

1. 读取 `label_check.json` 或 `result.json.labels`；
2. `label_check.csv` 可快速扫描每个目标标签的 `source_text`、`expected_text`、`actual_text`、
   `passed`、`issues`；
3. 打开输出的 SVG/PNG，逐项视觉检查（见 `verification.md`）；
4. 如果重叠/遮挡，修改 plan：`target_x/target_y/target_position`、`max_width`、
   `font_size`、`line_height`、`vertical_anchor`；重跑 apply；
5. 如果标签没有匹配，检查 `inspect` 的 texts、元素的 id/祖先组 id、位置、`match`；
6. 如果目标文字正确但语言字段选错，检查 plan 的 `target_language` / `zh`/`en` / `language_order`。

### SVG 科学符号注意

- 如果原标签使用 `<tspan>` 做上下标，整标签替换后变成目标文字行；建议在输入给定允许的
  准确文本中使用 Unicode 符号，或对词级错误使用 `match: substring` 保留原内联结构。
- 不要为了“统一”而重新规范化所有单位的大小写/空格；严格按给定目标字符串。
- 目标标签里的 `µ`（U+00B5 micro sign）和 `μ`（U+03BC Greek mu）在科学写法上可能不同；
  以给定映射为准，不要自行替换。

## 5. 位图/PDF 路径

如果输入没有可编辑 `<text>`：

1. `apply` 会为每个未提供 `edited_image` 的图中生成 `image_edit_requests.json`；
2. 调用运行时图像/生图模型，附上原图和 prompt；
3. 逐项目视核对（见 `references/image_model.md`）；
4. 将模型输出保存到 `/app/work/edited/<figure_id>.png`（或合同要求的格式对应路径）；
5. 在 plan figure 中加入 `edited_image` 和（核对后）`visual_verified: true`；
6. 重跑 `apply`；再 `verify`。

模型输出若字体/格式不满足，需继续重试或转换；不得伪造 `visual_verified`。

## 6. 输出契约与缺口

脚本会：

- 读取 `output_contract` 的常见 `required_fields` / `required_files` 写法；
- 自动写入常见字段与文件（`label_check`、`label_check_results`、`fonts`、`font_config`、
  `figure_files`、`figure_manifest`、`verification` 等）；
- 将合同要求的文件名与已生成文件按语义/扩展名/图名匹配复制或转换；
- 在 `result.json.contract_gaps` 和 `report.md` 中列明无法满足的字段/文件。

如果合同要求不同字段名，可在 plan 中：

```json
{
  "result_extra": {
    "my_required_field": "value"
  },
  "contract_map": {
    "custom_label_check": "{{label_check_results}}",
    "custom_outputs": "{{outputs}}"
  }
}
```

`contract_map` 的 `{{...}}` 是结果对象中的点路径，不支持表达式。不要用未知字段伪造检查结果。

## 7. 最终交付与复核

```bash
python3 ... verify --case /input/case.json --result /app/output/result.json
```

`verify` 通过（退出码 0）仍不等于“视觉一定合格”：它检查文本、结构、契约和文件；换行/遮挡/
字重/箭头视觉等需要 Agent/人用图像检查。最终提交前至少完成：

- [ ] 所有目标标签在 `label_check` 中通过，或如实记录失败/限制；
- [ ] 最终 SVG/PNG/模型输出逐项目视检查；
- [ ] 非目标图元、文字、颜色、箭头/关系保持；
- [ ] 语言版本和语言行顺序正确；
- [ ] `output_contract` 字段/文件齐备，`contract_gaps` 为空或如实说明；
- [ ] 没有生成未要求的语言版本/标签/说明；
- [ ] 已生成实际文件（不是只有建议），`result.json` 含 `case_id`。
