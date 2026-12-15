# 示例：自备合成案例（不是官方隐藏测试）

本目录用于在不依赖网络的情况下复现、检查 Series Forge 的工作流。案例数据完全合成：

- `synthetic-case/inputs/series/series_a.svg`、`series_b.svg`：同一实验室工作流的两张现有图，故意设置不同的
  字体、配色、圆角、线宽、箭头与术语；
- `synthetic-case/inputs/series/style.json`：目标样式（调色板、背景、字体、字号层级、描边、连接线、
  对象角色、画布）；
- `synthetic-case/inputs/assets_map.json` 与三个素材 SVG：样本管、培养箱、微孔板读数仪；
- `synthetic-case/inputs/terms.csv`：两条术语统一映射；
- `synthetic-case/case.json`、`task.md`：任务与输出契约；契约要求现有两图、新增 `series_c`、可编辑 SVG、
  PNG、样式配置、素材映射、验证与报告；
- `plans/full-compose.json`：完整计划（两图 `restyle` + 一图 `compose`）；
- `plans/restyle-assets.json`：仅现有两图的中间计划，用于演示增量步骤；若直接配完整输出契约运行，
  缺少 `series_c` 是预期缺口，不是脚本错误；
- 自动 `draft-plan` 会把输出契约要求、但输入中不存在的 `series_c` 识别为 `mode: "image"` 占位；这是
  生图模型的入口，而不是最终图。能由给定素材和顺序 compose 时，示例计划优先使用 `compose`，以保持
  标签/素材/数量/可编辑性可控；
- `demo/*.svg`：`full-compose.json` 自测输出的三张 SVG 预览（为保持纯文本提交包，PNG 未纳入；实际运行会生成）。

## 复现

在 Skill 根目录（本仓库的 `figure-series-skill/`）执行：

```bash
python3 scripts/series_forge.py inspect \
  --case examples/synthetic-case/case.json --work /tmp/series-forge-work --json

python3 scripts/series_forge.py apply \
  --case examples/synthetic-case/case.json \
  --plan examples/plans/full-compose.json \
  --out /tmp/series-forge-output --work /tmp/series-forge-work --json

python3 scripts/series_forge.py verify \
  --case examples/synthetic-case/case.json \
  --result /tmp/series-forge-output/result.json
```

Windows 下把 `python3` 换成 `python` 或可用的解释器路径；`/tmp` 路径可换成任意可写目录。

`apply` 还会尝试用本机渲染器生成 PNG。若环境没有渲染器，PNG 预览可能缺失并记录
`png_preview`，但 SVG、样式/素材配置、`result.json` 等仍会生成；可用运行时的浏览器/截图工具补预览。

## 预期输出

```text
<out>/
├── result.json
├── verification.json
├── report.md
├── style_config.json
├── style_lock.json
├── asset_map.json
├── terms_applied.json
├── figure_manifest.json
├── style_sheet.svg / style_sheet.png
├── style_prompt.txt
├── image_model_requests.json     # 仅当 image-mode 必需新图仍待生成时存在
└── figures/
    ├── series_a.svg / series_a.png
    ├── series_b.svg / series_b.png
    └── series_c.svg / series_c.png
```

示例自测结果（合成数据）：

- 3/3 图完成；`style_consistency` 与 `object_consistency` 通过；无调色板外颜色；
- 两张 restyle 的文本多重集合在术语映射后与输入一致，viewBox 保持；
- 3 个素材均在 3 张图中使用；`asset_map.json` 记录 `used_in`；
- 术语替换：`Plate Reader → Microplate reader`、`PBS wash → PBS rinse`；
- `contract_gaps` 为空；`verify` 通过；PNG、风格板、报告生成。

## 示例输出预览

以下 SVG 来自 `plans/full-compose.json` 的本地自测，均为纯文本矢量（可在 GitHub 直接预览）：

- [`demo/series_a.svg`](demo/series_a.svg) — 现有图 A，统一风格并替换为给定素材
- [`demo/series_b.svg`](demo/series_b.svg) — 现有图 B，同风格/同素材/同术语
- [`demo/series_c.svg`](demo/series_c.svg) — 用同一套素材和样式锁 compose 的新图

注意：这里只提交示例 SVG，不提交 PNG/PDF 等二进制；`demo/` 不是官方案例输出，也不包含任何官方隐藏数据。

## 示例说明

- `full-compose.json` 的 `objects` 数量（3）和顺序（Sample Tube → Incubator → Microplate reader）来自
  `synthetic-case/task.md`；`layout.type: row` 对应任务的左到右工作流；`connect_sequence: true` 生成两条箭头。
- `series_a` 的 `use_assets: "matching"` 将三个对象组中的旧图形替换为给定素材，保留组内标签、对象位置和
  箭头；`series_b` 同样处理。替换发生在 `restyle` 之前，之后统一套用样式/术语。
- 参考图选择 `series_a`（`reference: true`）；对象颜色、标题粗细、箭头尺寸等从 `style.json` 与参考图
  推导后写入 `style_config.json`，供后续复用。
- 如果想验证“只替换风格、不替换素材”，把两图的 `use_assets` 改为 `false`；如果想验证“只替换部分素材”，
  改成素材键数组或使用 `replace_assets` 映射。字段说明见 `references/assets_terms.md`。
