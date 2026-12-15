# 核对与交付 / Verification & delivery

## 1. 三层核对

1. **脚本自动核对**（`apply` 生成，`verify` 复核）：
   - 目标标签文字是否等于给定目标；
   - 行数/语言字段是否足够；
   - 非目标文本是否保持（SVG）；
   - 非 `<text>` 图形结构签名是否保持（SVG）；
   - 契约要求的字段/文件；
   - 图像输出存在/PNG 预览；
   - `result.json` 与 `verification.json` 一致。
2. **Agent/人目视核对**：查看实际输出 SVG/PNG/模型图，确认文字、换行、字号、位置、遮挡、
   色彩/箭头/图形与语言版本。脚本的宽度/bbox 估算不是最终视觉判断。
3. **环境/限制核对**：字体是否真实可用、PNG 渲染器是否可用、图像模型是否调用、模型结果是否
   逐项目视核对、输出格式是否正确。

## 2. `label_check.json`

由 `apply` 写入，`result.json.label_check` 指向其路径（通常是 `label_check.json`，或被合同/
plan 改名）。结构要点：

```json
{
  "schema_version": "figure-text-label-check/1",
  "case_id": "...",
  "target_language": "bilingual",
  "passed": true,
  "summary": {
    "labels_total": 4,
    "labels_passed": 4,
    "labels_failed": 0,
    "term_changes": 0,
    "unmatched_label_instructions": 0
  },
  "labels": [
    {
      "kind": "label",
      "label_id": "rate",
      "figure_id": "figure",
      "source_text": "Rate",
      "expected_text": "反应速率升高\nReaction rate increases with temperature",
      "expected_extracted_text": "反应速率升高Reaction rate increases with temperature",
      "expected_lines": ["反应速率升高", "Reaction rate increases with temperature"],
      "actual_text": "反应速率升高Reaction rate increases with temperature",
      "actual_lines": ["反应速率升高", "Reaction rate increases with temperature"],
      "passed": true,
      "issues": [],
      "match_method": "id",
      "target_mode": "blocks",
      "target_language": "bilingual",
      "languages_used": ["zh", "en"],
      "language_ok": true,
      "line_count": 2,
      "font_used": {"font_family": "...", "font_size": 14},
      "warnings": []
    }
  ],
  "label_records": [],
  "term_changes": [],
  "unmatched_labels": [],
  "failures": []
}
```

- `expected_text` 用换行展示目标；`expected_extracted_text` 是 SVG 文本拼接后的核对值；
  `actual_lines` 展示实际每行。不要只看 `expected_text` 有换行就认为排版成形；`actual_lines`
  和 `line_count` 也要看。
- `target_mode`: `blocks`（按目标文字重建）或 `inline_substring`（词级在原文内替换）。
- `match_method`: `id`/`exact`/`position`/`substring`/`language_text` 等，便于定位问题。
- `passed` 为 false 时读 `issues`；常见原因：未匹配、缺目标语言、同元素目标冲突、输出文本
  不一致、行数不足、语言字段缺失。
- `label_records` 是显式目标标签记录；`term_changes` 是词表导致的非目标标签修改；
  `labels` 包含两类（kind 区分）。`unmatched_labels` 是完全没有匹配的标签指令。
- `label_check.csv` 提供扁平表格；可与 JSON 一起交付。
- 外部图像（非 SVG）若通过 Agent 视觉核对，记录会包含 `verification_method:
  "agent_visual_check"`（位图）或 `"external_svg_text_check"`（编辑后的 SVG），并在
  `text_source` 标明；不能当成 OCR 自动验证。

## 3. `result.json`

常见字段（脚本尽量预置；不同合同可能用不同别名）：

- `case_id`、`status`、`target_language` / `language` / `language_version` / `output_language`；
- `labels`（全部核对记录）、`label_records`、`label_check`（文件路径）、`label_check_results`
  （对象）、`label_check_passed`；
- `fonts` / `font_config`（路径）/ `font_config_data` / `font_config_path` / `typography` /
  `style_config`；
- `figures`（每图条目）、`figure_files`、`svg_files`、`png_files`、`image_files`；
- `outputs` / `output_files` / `files`、`figure_manifest`；
- `sources`（case/plan/输入/候选表）、`verification`、`verification_file`；
- `output_contract`、`required_fields`、`required_files`、`contract_gaps`；
- `uncertainties`、`limitations`、`summary`、`image_model`。

`status`:
- `completed`：所有图完成且 label_check/结构/合同检查通过；
- `partial`：有实际产物但仍有缺口（例如等待图像模型、需补译文、校验失败、PNG 渲染失败、
  合同文件/字段缺失）；
- `pending`：外部图等待模型编辑（常出现在第一次 apply）；
- `failed`：没有有效输出。

`contract_gaps` 是**真实缺口**：`required_field:<name> missing`、`required_file:<path>`、
`contract_map:<...> unresolved`。出现时不要声称完全满足合同；补输入/改 plan/重跑或如实报告。

## 4. 文件检查与别名

- 脚本先写规范文件（`label_check.json`、`font_config.json`、`corrections_applied.json`、
  `figure_manifest.json`、`report.md`、`run.log`、`result.json`、`verification.json` 等），
  同时按 plan `outputs` / 合同要求的路径写入复制。
- 图像合同名/格式如与默认输出不同，会按扩展名/文件名/图名匹配复制；PNG 可由 SVG 渲染，
  JPEG/WebP 可能用 Pillow/ImageMagick 转换；转换失败会记录缺口。
- 合同要求字段/文件使用别名不在脚本默认字段中时，用 `result_extra` / `contract_map`；
  不要为了“通过合同”伪造结果。
- `figure_manifest.json` 汇总图、标签、字体、核对状态，便于复用。

## 5. `verify` 命令

```bash
python3 "$SKILL_DIR/scripts/text_forge.py" verify \
  --case /input/case.json --result /app/output/result.json
```

验收方式：

- 退出码 0 = 自动核对全部通过；非 0 查看输出；
- 会重新读取 result 与输出 SVG/PNG：
  - case_id/status；
  - label_check 文件存在且通过；
  - required_files、required_fields 实际存在；
  - 每个 figure 输出文件存在、SVG 可解析；
  - 每个 label record 的实际文本与 expected 是否一致；
  - SVG 图形签名与源图对比；
  - PNG 存在；
  - 外部图有 `visual_verified`；
  - `contract_gaps` 为空、存储的 verification 通过。
- `verify` 不替代视觉检查（尤其是换行/遮挡/字体/颜色感知）；`label_check` 和 `verify` 通过
  后仍需看输出图。

## 6. 视觉检查清单（最终交付前）

- [ ] 每个目标标签的实际图稿文字与 case 表完全一致（含标点/符号/大小写/数字/单位）。
- [ ] 语言版本严格正确：单语只一种；双语两行都在且顺序符合；没有额外版本。
- [ ] 目标标签字号、字重、行距、锚点合理，不重叠/遮挡/越界/裁切。
- [ ] 中英文字体、字体回退、符号字形可用；缺失记录 limitation。
- [ ] 非目标图形/颜色/箭头/连线/图例/坐标轴/对象数量/科学关系保持不变；非目标文本未变。
- [ ] output_contract 的 required_fields/required_files 全部具备；contract_gaps 为空或已如实说明。
- [ ] 实际产出的图稿/标签核对/result.json 是最新一次 apply 的结果，不是旧的/缓存的。
- [ ] 没有生成未要求的语言图稿/额外标签/水印/说明。
- [ ] 图像模型路线：visual_verified 是在核对之后才设；未使用模型时没有伪造模型产物。

## 7. 复现

在仓库中可直接用 `examples/` 的两个合成样例重现（不依赖官方隐藏案例）：

```bash
SKILL_DIR=/path/to/skill
python3 "$SKILL_DIR/scripts/text_forge.py" inspect --case "$SKILL_DIR/examples/bilingual/case.json"
python3 "$SKILL_DIR/scripts/text_forge.py" apply \
  --case "$SKILL_DIR/examples/bilingual/case.json" \
  --plan "$SKILL_DIR/examples/bilingual/plan.example.json" \
  --out /tmp/figure-text-out --work /tmp/figure-text-work
python3 "$SKILL_DIR/scripts/text_forge.py" verify --result /tmp/figure-text-out/result.json
```

英文符号样例同理（目录 `examples/english-symbol/`）。这两个样例均为自备合成数据，不代表官方
隐藏测试或已有基准分数。
