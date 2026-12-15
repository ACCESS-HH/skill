# 工作流：从输入到可交付系列图

本文件是 `SKILL.md` 的展开版，适用于案例中同时存在“已有图稿需要统一”“新增图稿”“替换图稿”
“给定素材/术语”“输出契约”等情况。运行时预算是 64 次模型请求、900 秒，所以先脚本化确定性步骤，
不要把可脚本化的内容交给模型反复试错。

## 0. 建立事实（先做，不要猜）

1. 读 `/input/case.json`、`/input/task.md`、`environment/resources.yaml`（若存在）。
2. 列出 `/input` 下实际文件；确认是否真的存在 `series_*.svg`、`style.json`、`assets_map.json`、
   `terms.csv`、素材 SVG，以及 `output_contract` 要求的字段/文件。
3. 运行：

   ```bash
   python3 <skill-dir>/scripts/series_forge.py inspect --case /input/case.json --work /app/work --json
   ```

   产物 `case_profile.json` 包含：案例 id、任务摘要、实际序列图（`series_paths`）、素材（`asset_files`）、
   系列/素材分类依据（`series_detection`）、必需新图提示（`new_figure_hints`）、样式路径与原始样式、
   素材映射、术语映射、契约字段/文件。若 `style.json` 为空或未发现，必须明确记录并用参考图覆盖。
4. 阅读任务中的“必须保留”和“允许修改”：
   - 哪些图必须保留？是否要新增/替换其中一张？输出命名是什么？
   - 哪些对象/素材必须出现、出现几次？是否指定左右/上下/面板顺序？
   - 哪些标签不能改？哪些术语要映射？是否要求英文/中文标签？
   - 输出要求：SVG、PNG、分辨率、可编辑性、字段、报告等。

## 1. 选择图稿路线

| 任务情况 | 首选路线 | 原因 |
| --- | --- | --- |
| 输入是已有 SVG 系列，只需风格统一 | `restyle` + 可选素材替换 | 保留内容、标签、布局与节点数最可靠 |
| 给定素材，需要替换某些对象 | `restyle` + `use_assets`/`replace_assets` | 对象身份准确，标签和箭头保持不变 |
| 需要新增一张流程/结构图，且能用给定素材和节点关系表达 | `compose` | 素材、标签、数量、朝向完全可控，产物可编辑 |
| 需要新绘制科学插画/纹理/无法由素材组合的内容 | 生图模型 → `external` | 视觉自由度高，可用矢量层锁文字/结构 |
| 输入是位图或无法解析的复杂绘图 | 生图/图像工具 + 明确限制 | 不能伪造可编辑 SVG |

判断顺序：**已有 SVG > 给定素材 compose > 生图模型**。这不是排斥生图模型，而是保证科学内容和
可编辑交付；如果任务明确要求调用生图模型，则按要求调用，并用本流程做样式参考、内容核对和矢量收尾。

## 2. 生成并审阅计划

```bash
python3 <skill-dir>/scripts/series_forge.py draft-plan \
  --case /input/case.json --work /app/work --out /app/work/plan.json
```

`draft-plan` 会：
- 为发现的每张系列图创建 `restyle` 条目，并默认把第一张设为 `reference`；
- 如果发现素材且对象可匹配，默认 `use_assets: "matching"`（**这是一个起点，不是最终决定**）；
- 填入发现的 `style.json`、`assets_map.json`、`terms.csv`；
- 检查 `output_contract.required_files`：若要求的 `series_*` 图片在输入中不存在且任务要求新增图，
  自动添加 `mode: "image"` 的必需新图占位，并写入 `notes`（同时在 `inspect` 的 `new_figure_hints` 可见）；
- 按 `series_*` 命名与 `assets_map` 分类素材，避免把同目录的 `sample_tube.svg` 等素材当成系列图。

随后必须手工审阅并编辑：

- 如果案例不需要替换已有对象，把 `use_assets` 改为 `false` 或需要的素材键数组；
- 如果对象键与素材键不同，加 `replace_assets` 映射；对象组无 id/class 时检查 `label_ancestor` 回退是否合理；
- 对每个 `mode: "image"` 占位：能用给定素材/顺序组成时改成 `compose`，否则保留并补 prompt、objects、
  references；不要删掉契约要求的输出图；
- 按 `output_contract` 调整 `output_svg`/`output_png` 与额外字段；`image` 占位的输出名必须与契约一致；
- 若 `style.json` 无法自动解析，补 `style_overrides`。

完整字段见 [`plan_schema.md`](plan_schema.md)。

## 3. 先跑已有图的样式统一与素材复用

```bash
python3 <skill-dir>/scripts/series_forge.py apply \
  --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work --json
```

此时应检查：

- 每张图是否都成功；`asset_map.json` 的 `used_in` 是否覆盖任务要求的对象/素材；
- `style_audit` 是否通过：字体族、字号集合、描边/连接线宽度、背景、非调色板颜色、
  同一对象跨图配色一致；
- `content_preserved` 是否通过：除 `terms.csv`/`terms_map` 指定的映射外，文本多重集合一致；
  viewBox 不变；
- 视觉检查：文字、素材、箭头、节点数、是否重叠/裁切；
- 如果出现 `image_model_requests.json`，说明有必需的 image 图尚未生成；先走第 4.2 节，不要提前结束。
- SVG 内 `<style>` 的 CSS 选择器/CSS 变量/HSL 会参与有效样式计算；脚本重写目标颜色/字体时会用内联
  样式覆盖旧规则。复杂伪类或外部 `!important` 不在完整 CSS 引擎范围内，必要时显式覆盖。

如果视觉上素材与箭头/标签位置不协调，可以：
- 用 `compose` 重建，或给对象指定 `box: true` 并重排；
- 调 `layout` 的 `margin/gap/node_width/top/bottom`；
- 如果只是标签/箭头的原位置被保留但素材变小导致空隙变大，优先不要移动标签（内容保持），
  而是通过 `compose` 重排整张新图；已有图保持内容/布局优先。

## 4. 处理新增图

### 4.1 由给定素材 compose（推荐）

在 plan 中加一条 `compose`，写清 `objects`、`edges`、`layout`、`title`/`caption`、输出路径，然后
重新运行 `apply`。`compose` 会：
- 把给定素材以嵌套 `<svg>` 嵌入（保留矢量可编辑性）；
- 套用锁定的调色板、字体、线宽、箭头、背景；
- 将对象样式统一到对象 id/素材键；
- 记录 `asset_map.json` 的 `used_in`；
- 生成 PNG 预览并参与 `style_audit`。

如果 `compose` 的结果仍与任务要求（朝向、面板、对象数量、标签）不一致，按任务逐项修正 plan 后重跑；
不要为了“看起来像”而删掉或增加对象。

### 4.2 由生图模型生成

只在需要新绘制时使用；步骤：

1. 先让已有图完成 `apply`，得到统一的参考图、`style_sheet.svg`/`style_prompt.txt` 和
   `image_model_requests.json`（`mode=image` 图）。若没有该请求文件但有必需新图，检查 plan 是否漏项。
2. 按请求文件中的 prompt 与参考图列表（也见 [`image_model.md`](image_model.md)）调用运行时工具，
   一次性只生成一个图；核对风格、参考素材、对象数量、标签和方向。
3. 保存到 `/app/work/generated/<id>.svg`（优先）或 `/app/work/generated/<id>.png`；在 **同一 figure** 写
   `generated_svg` 或 `generated_image`（后者可生成 self-contained SVG，但仍是 `partial`）。
4. 重跑 `apply`；若为 SVG 会重新套样式并尝试完成；若为 PNG，检查是否满足可编辑 SVG 要求。
   状态仍为 pending 或 partial 的图必须处理/如实记录，不要把第一次 apply 的 partial 当完成。
5. 逐项核对标签、对象/素材身份、数量、方向、箭头、风格、背景和比例；都通过后再跑 `verify`。

## 5. 验收与输出契约

```bash
python3 <skill-dir>/scripts/series_forge.py verify \
  --case /input/case.json --result /app/output/result.json \
  --out /app/output/verification-again.json
```

除 `verify` 外必须人工/视觉检查：

- 标签拼写与 `terms.csv` 结果；
- 所有指定对象、素材、数量、顺序；
- 布局方向（左右/上下/面板）、对象关系、箭头方向；
- 裁切、重叠、字号、可读性、素材是否原样；
- 标题/图注/坐标轴等是否保留；
- `output_contract` 所有字段/文件；
- `result.json` 里 `status`、`uncertainties`、`limitations` 是否诚实。

如果契约要求不同的字段名，用 plan 的 `contract_map` 或 `result_extra`，或在确认字段含义后微调结果；
不要删除契约要求字段，也不要把未生成的图/文件算作存在。

## 6. 新增/替换时的复用纪律

- 继续使用同一份 `style_config.json` 与 `asset_map.json`，不要从零设定字体/调色板/线宽；
- 同一对象跨图保持相同主色/描边/字体角色；同一连接线保持同一颜色/宽度/虚线/箭头；
- 新图沿用现有画布比例、背景、边距和标签层级；
- 新增的素材先补进 `assets_map.json`（或新映射），再生成图；不要把素材直接画死而不登记；
- 术语映射继续用 `terms.csv`/`terms_map`，不要把错误术语留在新增图中；
- 每次新增/替换后重跑 `verify` 和视觉检查，并在 `result.json`/`report.md` 中更新状态。

## 7. 时间与重试策略

- 先 `inspect` → `draft-plan` → `apply`，通常可在几秒内完成；把模型调用预算留给真正需要新绘制/替换的图。
- 生图每张图建议最多 2–3 次尝试；先修正描述/参考图，再改 seed；不要无目的地抽卡。
- 若某图失败，保留其他成功图，把失败原因写入 `uncertainties`；不要丢掉已经完成的可编辑图稿。
- 最后再跑一次 `verify`；确认 `contract_gaps` 为空或已如实记录。
