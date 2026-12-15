# 计划文件 schema / `plan.json`

`text_forge.py` 接受能自动识别常见结构的 plan。下面列的是推荐 schema；多余字段会被忽略，
缺失字段由脚本按默认处理。完整可运行样例见
`examples/bilingual/plan.example.json` 和 `examples/english-symbol/plan.example.json`。

## 顶层

```json
{
  "schema_version": "figure-text-plan/1",
  "case_id": "case-id",
  "target_language": "bilingual",
  "language_order": ["zh", "en"],
  "font": {
    "family": "Arial",
    "size": 14,
    "weight": "normal",
    "zh_family": "Microsoft YaHei",
    "en_family": "Arial",
    "zh_size": 14,
    "en_size": 13,
    "line_height": 1.2
  },
  "figures": [],
  "labels": [],
  "terms": [],
  "terms_apply_to": "non_target",
  "outputs": {
    "label_check_json": "label_check.json",
    "font_config_json": "font_config.json",
    "corrections_json": "corrections_applied.json",
    "figure_manifest_json": "figure_manifest.json",
    "report_md": "report.md"
  },
  "result_extra": {},
  "contract_map": {}
}
```

| 字段 | 含义 |
|---|---|
| `target_language` | `en` / `zh` / `bilingual` / `source`。`source` 表示不切换语言、只改给定文字。可由 figure/label 覆盖。**以案例输入为准**。 |
| `language_order` | 双语每行顺序；默认 `["zh","en"]`。可被 figure/label 的 `language_order`/`order` 覆盖。 |
| `font` | 默认字体要求；见下。中/英可分别设 family/size。 |
| `figures` | 目标图列表。每个 figure 可以是 `mode: "svg"` 或 `mode: "external"`。 |
| `labels` | 整标签/词级目标列表或从 source→target 映射自动规范化。 |
| `terms` | 词表修正，list、`{source: target}` 映射或 CSV 路径。 |
| `terms_apply_to` | `non_target`（默认）、`all`（也应用到目标标签行）、`target`（只应用到目标标签行）、`none`。 |
| `outputs` | 覆盖目标文件名/路径；键名可含 `label_check_json`、`label_check_csv`、`font_config_json`、`corrections_json`、`corrections_csv`、`figure_manifest_json`、`report_md`、`run_log` 等。 |
| `result_extra` | 直接补充 `result.json` 字段（脚本已有字段不被覆盖）。 |
| `contract_map` | 把合同要求字段映射到结果中的字段；值是 `"{{a.b.c}}"` 点路径或字面值。 |
| `language_evidence` | 语言判断来源；建议保留自动生成的值以便审计。 |
| `notes` | 供 Agent/人看的提示；不参与执行。 |

### 字体字段

- `font.family` / `font.size` / `font.weight`：通用 fallback；
- `font.zh_family`、`font.zh_size`：中文行；
- `font.en_family`、`font.en_size`：英文行；
- `font.line_height`：默认 1.2；
- label 上可覆盖：`font_family`、`font_size`、`font_weight`、`line_height`、`letter_spacing`；
- 不设置字体字段时，保持源文本的字体/字号/字重（仅做布局所需换行）。
- 不存在的字体会导致渲染回退；应在 result 中如实记录，不要静默用不相关字体替换。

## figures

### SVG 图

```json
{
  "id": "figure",
  "mode": "svg",
  "input": "/input/figure.svg",
  "source_svg": "/input/figure.svg",
  "output_svg": "figures/figure_en.svg",
  "output_png": "figures/figure_en.png",
  "target_language": "en"
}
```

- `input` / `source_svg`：原 SVG；相对路径会相对 case 目录、plan 目录、work 目录和 out 目录查找。
- `output_svg` / `output_png`：相对 `/app/output` 的输出名；省略时默认 `figures/<id>.svg/.png`。
- `output_png: false` 或 `null`（显式给出）可禁用 PNG 预览；但 `output_contract` 要求 PNG 时不要禁用。
- `output_pdf` 目前仅对外部图路径用于复制/转换；
- `target_language` 覆盖顶层；
- 若同一张图要交付两个独立语言版本，建立两个 figure 条目并设不同 id/输出名；
- 不要为参考图建立 figure 除非它确实是待修改的目标。

### 位图/PDF/外部模型图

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

- `source_image`（或 `input`/`image`）：原始位图/PDF；
- `edited_image`：调用图像模型后实际得到的文件（PNG/JPEG/WebP/PDF，或编辑后的 SVG）；
- `visual_verified`：只有在逐项目视核对目标标签和非目标图元后才能设 `true`；
- `output_png` / `output_pdf` / `output_svg`：按合同要求设置；若模型只给位图而合同要矢量，需按实际能力处理并记录限制；
- `image_model_prompt` 可选，覆盖 `image_edit_requests.json` 中的默认 prompt；
- 没有 `edited_image` 时脚本会生成 `image_edit_requests.json` 并保持 pending/partial，这是正常中间状态，不是完成。

## labels

```json
{
  "id": "label_1",
  "element_id": "label_1",
  "figure": "figure",
  "source": "Temp",
  "target": "Temperature",
  "zh": "温度",
  "en": "Temperature",
  "match": "auto",
  "position": {"x": 400, "y": 214},
  "max_width": 160,
  "max_height": 80,
  "min_font_size": 8,
  "auto_fit": false,
  "font_family": "Arial",
  "font_size": 14,
  "font_weight": "normal",
  "line_height": 1.2,
  "text_anchor": "middle",
  "vertical_anchor": "center",
  "target_x": 400,
  "target_y": 210,
  "language_order": ["zh", "en"],
  "use_source_for_missing": false
}
```

字段语义：

| 字段 | 说明 |
|---|---|
| `id` / `element_id` / `label_name` | 标签 id/对象名；用于匹配 SVG 元素 id、data-label、class 或祖先组 id。 |
| `figure` | 可选，限制只作用于某 figure；可写 figure id 或源文件名。 |
| `source` | 原标签当前文本；用于精确/子串匹配。没有 source 时可依赖 id/position/目标语言文本。 |
| `target` | 单语目标/修改后文本（语言未切换时也用于 source 模式）。 |
| `zh` / `en` | 双语/单语目标语言字段；`target_language` 决定使用哪个/两个。 |
| `match` | `auto`（默认）、`exact`、`substring`、`contains`、`term`、`regex`、`position`、`id`。`exact`/`auto` 优先精确；`substring` 是词级替换，保留原标签其它文字。 |
| `position` / `bbox` / `x` / `y` | **查找原标签**的位置提示，不是新位置。支持 `{x,y}`、`[x,y]`、`bbox` `[x,y,w,h]` 等常见写法。 |
| `target_position` / `target_x` / `target_y` | **输出新位置**；默认保持原锚点。可用 `target_position: [x,y]`。 |
| `max_width` / `max_height` | 目标区域约束；用于换行/自动缩小。 |
| `min_font_size` / `auto_fit` | 自动缩小的下限与开关；`auto_fit` 默认在给了 `max_height` 且没有显式字号时启用，显式字号/`auto_fit` 可出现。 |
| `line_height` | 行高系数（默认 1.2）。 |
| `vertical_anchor` | 多行块相对原锚点的垂直策略：`center`（默认）、`top`、`bottom`、`below`。 |
| `text_anchor` | 覆盖 SVG 文本锚点；一般保持原锚点，不要无故改变。 |
| `use_source_for_missing` | 双语只缺一侧时是否用原 source 文本补缺；**只有在案例允许保持现有语言时**使用，否则应补全译文。 |
| `font_*` | 该标签字体覆盖；不写则用顶层 font/源字体。 |

匹配优先级（`auto`）：元素/对象 ID → 精确文本 → 位置/bbox → 目标语言已存在的文本 → 大小写不敏感
精确文本；词级 `substring` 仅在显式 `match: substring/contains/term`，或 correction-style
（无 zh/en 字段）时按需要启用。`exact` 可防止意外把整标签翻译当作子串替换。

- 同一元素被多个标签指令命中且目标不一致，脚本会报告冲突并不修改该元素；合并/删除重复条目后再跑。
- 一个来源文本在图中出现多次时默认全部命中；如果只应改一个，使用 `element_id` 或 `position` 精确指定。
- 自动 plan 中可能含 `zh: null`/`en: null` 等字段；没有值的显式 `null` 表示未提供，不会覆盖有效值。

## terms

```json
"terms": [
  {"source": "Temperture", "target": "Temperature"},
  {"source": "ul", "target": "µL"}
]
```

或：

```json
"terms": {
  "Temperture": "Temperature",
  "PBS wash": "PBS rinse"
}
```

或一个 CSV 路径（如 `/input/terms.csv`）。脚本会把 source 在文本中替换为 target，并在
`corrections_applied.json` 和 label_check 中记录。默认不把 terms 应用到已被 labels 明确重写的
目标标签（`terms_apply_to: "non_target"`）；需要时改为 `all`。不要把“整标签翻译表”和
“词级术语表”混在一起导致重复/冲突。

## labels 的其它写法

- `labels` 可以是 list，也可以是 `{source: target}` 映射；脚本会转成 list；
- 目标语言可以是全局/每图/每标签；
- 标签来自多个候选文件时，用 `--map <id>` 或直接在 plan 里写最终条目；不要让两个不同来源的
  同名标签互相冲突。

## outputs 与 contract

- `outputs` 的键名和值会被尽量映射到规范产物（标签核对、字体配置、修正记录、报告等）；
- 合同要求的文件名与默认名不同时，脚本也会在 `apply` 时按语义/图像/文件后缀复制或转换
  （例如 `fonts.json` → 字体配置，`figures/xxx.png` → 从 SVG/PNG 渲染/复制）；
- `output_contract` 的 `required_fields` 若含脚本未预置的字段，可用 `result_extra` 或
  `contract_map` 补齐；`contract_map` 的 `{{field.path}}` 指向结果中已有值，不执行表达式。
- 不要为了满足合同而填写假值；无法生成时保留 `contract_gaps` 并在 `limitations` 说明。

## 路径解析

相对路径按以下顺序查找：case 目录、plan 目录、work 目录、out 目录。为可移植性，样例 plan 使用
`figure.svg` 等相对路径；运行时也可以使用绝对路径。

## 状态值

- `completed`：图稿生成且 label_check/结构/契约检查通过；
- `partial`：已生成部分产物但仍有标签/视觉/契约/渲染缺口（例如等待图像模型、需补译文）；
- `pending`：外部图等待模型编辑（常见中间态）；
- `failed`：无可用输出。
