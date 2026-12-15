# 验证、交付与复用

## 1. 交付物（`/app/output`）

脚本默认会生成：

| 文件 | 内容 |
| --- | --- |
| `figures/<id>.svg` | 可编辑矢量图稿（保留 `<text>`；素材以嵌套矢量 SVG 嵌入）。 |
| `figures/<id>.png` | 预览图；由 cairosvg/rsvg-convert/Inkscape/ImageMagick/Edge/Chrome 渲染。 |
| `style_config.json` / `style_lock.json` | 可复用样式配置（调色板、字体、字号、线宽、连接线、对象样式、画布、风格提示、来源）。 |
| `asset_map.json` | 可复用对象/素材对应关系；含真实路径、存在性、`used_in`。 |
| `terms_applied.json` | 术语映射、实际应用次数与原始行。 |
| `figure_manifest.json` | 每张图的输入/输出、模式、素材、内容保持摘要、验证信息。 |
| `style_sheet.svg` / `style_sheet.png` | 供视觉参考/生图模型参考的风格板。 |
| `style_prompt.txt` | 共享的 image-model 风格提示。 |
| `image_model_requests.json` | 仅当 `mode=image` 的必需新图尚待生成时出现：prompt、参考文件、素材、对象、输出与验收项；是未完成态。 |
| `report.md` | 人类可读的中文交付报告（图稿、样式、素材、术语、验证、限制、复用步骤）。 |
| `verification.json` | 验证结果与 `result.json` 哈希。 |
| `result.json` | 案例交付契约要求的 JSON；含 `case_id` 与映射/补充字段。 |

如果案例要求不同的文件名/目录，改 plan 中的 `output_svg` / `output_png`；对固定名称的其他文件，
脚本在缺文件时会按 basename 尝试补齐并写 `contract_gaps`。**优先按契约改 plan，而不是事后复制**。

## 2. `result.json` 重要字段

脚本生成的 `result.json` 是超集，包含：

- `case_id`、`status`（`completed`/`partial`/`failed`）、`summary`（含 `figures_pending`、
  `image_model_requests`）；
- `figures`：每张图的 id、mode、svg/png、状态（`completed`/`partial`/`pending`/`failed`）、内容保持/
  素材使用/PNG 渲染器；`asset_replacements[].match` 记录 `id_or_class` 或 `label_ancestor`；
- `figure_files`、`image_files`、`svg_files`、`png_files`、`figure_paths`、`outputs`、`output_files`；
- `style`、`style_config`（路径）、`style_config_data`、`style_config_path`/`style_config_file`、
  `style_lock`、`styles`、`style_spec`、`style_sheet`、`style_sheet_png`、`style_prompt`；
- `asset_map`（路径）、`asset_map_data`、`assets_map`、`asset_mapping`、`asset_usage`；
- `terms`、`terms_applied`、`terms_file`、`terms_path`（mapping/usage/rows）；
- `figure_manifest`、`figure_manifest_path`、`report`、`report_path`；
- `image_model_requests`（若 pending）、`image_model`（含 `requests_file` 与 `pending_figures`）；
- `verification`、`verification_file`、`style_audit`；
- `output_contract`、`required_fields`、`required_files`、`contract_gaps`；
- `sources`（含 `series_detection`）、`uncertainties`、`limitations`、`result_extra`。

脚本会读取 `output_contract` 的 `required_fields`（也识别 `result_fields`/`fields`/`required`/
`properties` 等常见写法）与 `required_files`（`files`/`output_files`/`artifacts`/`deliverables` 等），
按通用别名补齐字段并检查文件。对常见配置名称会做语义复制（`assets_map.json` ↔ `asset_map.json`、
`style.json` ↔ `style_config.json`、`manifest.json` ↔ `figure_manifest.json` 等），图片则按图 id
与 basename 补齐；仍缺失的字段/文件会进入 `contract_gaps`，并将状态降为 `partial`。

如果契约使用脚本没见过的字段名：

- 在 plan 的 `contract_map` 中映射，例如 `{"style_spec": "{{style}}", "deliverables": "{{output_files}}"}`；
- 或使用 `result_extra` 直接补充（不会覆盖已有字段）；
- 或在确认不改变交付语义的前提下，对最终 `result.json` 做补充；之后重新运行 `verify`。

**不要删除** `case_id`、`status`、`figures`、`style_config`、`asset_map`、`verification` 等通用字段；
不要声称不存在的文件/图/字段。

## 3. 验证检查

`series_forge.py verify --case ... --result ...` 会：

- 验证 `case_id`；
- 重新计算 `style_audit`（字体族、字号、描边宽度、背景、非调色板颜色、对象跨图配色）；
- 检查每个图 SVG 存在、PNG 存在且非空（image `pending` 图在此阶段会失败，应先按请求生成并回填）；
- 检查 `required_fields` / `required_files`；
- 检查 `verification.json` 的 `result_sha256` 是否匹配当前 `result.json`（若存在）。

`apply` 完成时还会检查：

- 每个图的状态/输出；
- `content_preserved`（`restyle` 文本多重集合在 terms 映射后一致、viewBox 保持）；
- `object_consistency`；
- PNG 渲染是否成功；
- 契约字段/文件。

### 必须的视觉检查

自动检查不能代替视觉审查。交付前至少检查：

1. 每张 PNG 是否能打开、尺寸/比例正确、未被裁切；
2. 标题、标签、图注、术语是否正确拼写；是否有重叠、过小、乱码；
3. 对象数量、素材身份、素材数量是否与任务一致；
4. 布局方向（左右/上下/面板顺序）、箭头方向、节点关系是否正确；
5. 是否有额外/缺失对象、箭头或文字；
6. 字体/图标/描边/背景/风格是否与系列其它图一致；
7. 可编辑 SVG 是否保留 `<text>`/矢量形状，而不是只有嵌入位图。

发现不一致时，按任务要求修复；无法修复的应写入 `uncertainties`/`limitations`。不要用“通过自动检查”
来掩盖视觉问题。

## 4. 状态约定

- `completed`：所有图处理完毕；内容/样式/契约/PNG 检查通过；没有未解决的阻塞限制。
- `partial`：存在未解决的限制（例如某个外部图只有位图、PNG 渲染失败、存在 pending 的 image 图、
  契约字段/文件缺失、素材无法匹配）；`uncertainties`/`limitations` 必须写明。
- `failed`：没有可用图稿，或核心步骤失败。
- 图级状态另有 `pending`（尚未调用生图模型，请求文件已生成）；它不会让整体达到 `completed`。

`apply` 会在任何必需字段/文件缺口、PNG 渲染失败、验证失败、image 图 pending 等情况下自动保持/
降级为 `partial`。Agent 不要在复核后无依据地改回 `completed`；如果修复了问题，应重跑脚本/验证。
特别注意：第一次 `apply` 生成的 `image_model_requests.json` 代表尚未完成的必需输出；回填
`generated_svg`（优先）或 `generated_image` 后重跑，才有机会达到 `completed`。

## 5. 复用给新增/替换图

后续新增/替换图时：

1. 复用同一份 `style_config.json` 与 `asset_map.json`，不要从零定义目标样式；
2. 若要新增/替换为已有风格图，尽量使用同一画布比例、背景、边距、字体、描边、连接线与对象样式；
3. 在 plan 中加入新图：
   - 已有 SVG 改版 → `mode=restyle`；
   - 素材编排新图 → `mode=compose`（推荐，可编辑性最好）；
   - 必需但无法由素材组成的新图 → `mode=image`，首次 apply 生成 `image_model_requests.json`；
     生图后在同一 figure 写 `generated_svg`（优先）或 `generated_image`，再 apply；
   - 外部已有 SVG → `mode=external`；
4. 新素材加入 `assets_map.json` / plan 的 `replace_assets`，不要画死而不登记；
5. 新术语加入 `terms.csv` 或 `terms_map`；
6. 重跑 `apply` 与 `verify`，检查新图与旧系列的对象一致性、背景/字体/线宽一致、契约字段；
7. 更新 `result.json`/`report.md` 并重新视觉检查。

## 6. 包内容与提交

- 提交的 Skill 包中只能有纯文本文件。不要把运行期生成的 PNG/PDF/DOCX/PPTX 或大二进制放入 Skill 包；
  运行期输出可以放在 `/app/output`。
- `SKILL.md` 的 frontmatter 需要 `name` 与 `description`；`SUBMISSION.md` 需要“好任务 / 好作品 / 好效果”
  三节；`GITHUB_URL.txt` 首行是公开链接。
- 不要提交任何 token、cookie、私有 API key、内部路径或真实用户数据。
- 如果案例提供真实研究数据，遵守案例对数据使用、脱敏与引用要求；不要把数据外传。
