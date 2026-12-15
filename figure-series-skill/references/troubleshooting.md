# 排障手册

## 1. `inspect` 没发现系列图 / 样式 / 素材

- 确认 `case.json` 实际位置；脚本以 `case.json` 所在目录递归发现文件。如果案例把资源放在别的挂载点，
  在 plan 中直接写绝对路径（`style.source`、`assets_map`、`terms`、`figures[].input`）。
- 系列图优先按 stem 中的 `series` 识别；素材同目录时，脚本会用 `assets_map` 引用和命名区分。
  检查 `case_profile.json` 的 `series_paths`、`asset_files`、`series_detection`（含 `method` 和
  `excluded_svgs`）。如果系列名不含 `series`，可在 plan 中显式写 `figures[].input`。
- `style.json` 不存在时：用 `style_overrides` 显式定义目标样式，或确认参考图作为样式源。
- 素材映射未发现：在 plan 中写 `assets_map` 路径，或用 `replace_assets` 明确指定素材文件。
  `assets_map` 支持扁平对象、条目列表和按图/按素材嵌套结构；同目录素材若没被引用，不会被自动当作
  系列图（有 `assets_map` 时按 `series_*` 和同目录非系列 SVG 处理）。
- 必需新图提示：`inspect` 的 `new_figure_hints` 与 `draft-plan` 的 `mode=image` 占位来自
  `output_contract.required_files` 中缺失的 `series_*` 图片；若不是真实要求，应判断后删除；若确为
  要求，不要删掉。

## 2. 样式没有正确应用

- 看 `style_config.json` 的 `raw_style`、`palette`、`font_family`、`font_size`、`object_styles`；
  如果目标值不在其中，说明 `style.json` 的键名未被识别，补 `style_overrides`。
- 检查图的元素是否有对象/标题/标签的可靠 class/id；没有 id 的对象无法按对象统一，只能按调色板最近色。
- 查看 `style_audit`：`non_palette_colors` 是否含可疑颜色；`font_families` 是否有多个；
  `object_consistency` 是否标出不一致对象。
- 如果 SVG 使用 `<style>` 中的 `#id`/`.class`/属性/后代/子选择器、CSS 变量或 HSL 颜色：脚本会按作用域
  计算有效样式并在 restyle 时写入内联样式。仍然对不上时检查伪类/兄弟选择器、`!important` 或 CSS
  变量定义是否超出支持范围；必要时用 `style_overrides` 或直接显式指定对象颜色。
- 如果 `style.json` 的字体在环境里不存在：预览会回退；用任务允许的字体覆盖，或在报告中说明。
- 如果 `raw_style` 有样式但脚本无法解析：不要盲猜；用 plan 的 `style_overrides` 显式写调色板、字体、
  描边、连接线、对象样式。

## 3. 素材替换失败或位置不对

- `asset_map.json` 的 `used_in` 是否含目标图；`figure_manifest.json` 中 `asset_replacements` 是否
  记录 `replaced` 或 `bbox_unavailable`。
- 对象 id 与素材键是否一致；不一致用 `replace_assets` 映射。对象组无 id/class 时脚本会尝试按组内
  标签回退匹配并赋予 `id`/`data-object`；看 `asset_replacements[].match` 是否为 `label_ancestor`。
- 对象必须是可识别 id/class/data-object 的组或形状；路径/变换过于复杂时包围盒可能不准。
- 素材键若只是某对象的一部分，不要期望整组自动匹配；请用显式 `replace_assets`。
- 素材与系列图同目录时，若 `inspect` 的 `series` 里出现 `sample_tube.svg` 等，检查
  `series_detection` 并在 plan 的 `figures` 中移除/补入。
- 替换后标签/箭头位置保持原坐标是设计行为；如果视觉空隙大，优先用 `compose` 重建新增图，
  或与任务确认；不要删标签/改箭头来“对齐”。
- 素材含有自己的标签/背景时，检查 `_asset_payload` 是否去掉全画布背景；若素材标签与图中标签重复，
  应在任务允许的前提下选择不带标签的素材或调整素材，不要直接叠出重复文字。

## 4. 术语未替换或替换错误

- `terms.csv` 是否有可识别 from/to 列？看 `terms_applied.json` 的 `mapping`。
- 术语可能跨 `<tspan>`、带不同大小写、含特殊空格；保守做法是保持原样并在 `result.json` 记录，
  或修正后重跑。
- 如果 `terms.csv` 更像术语释义表而不是替换表，不要自动替换；在 plan 的 `terms_map` 中显式给出
  任务要求的映射。
- 不要在未获授权时改数字、单位、符号、物种/基因名；术语映射只做任务明确的替换。

## 5. 没有 PNG 预览

脚本按 cairosvg → rsvg-convert → Inkscape → ImageMagick → Edge/Chrome 顺序尝试。若都不可用：

- 使用运行时提供的浏览器/截图/图像工具把 SVG 渲染成 PNG；
- 或使用 `--plan` 中为特定图设置 `output_png: false`（仅当任务允许没有预览）；
- 保留 SVG，并在 `result.json` 的 `uncertainties` 写明 `png_preview` 限制；不要把缺预览标成 completed。
- 目标字体不可用导致预览字形不同：修复字体或记录；不要让预览误导视觉判断。

## 6. 新增图仍是 pending / `image_model_requests.json` 存在

- 首次 `apply` 对 `mode=image` 的占位图返回 `status=partial`，生成 `image_model_requests.json`；
  必须调用运行时图像工具并回填 `generated_svg`（优先）或 `generated_image`，再重跑 `apply`。
- 如果任务其实能用给定素材/顺序组成，优先把占位改成 `compose`，不要为了“用了生图模型”重画。
- `generated_image` 会得到内嵌 data URI 的 self-contained SVG，但仍是 `partial`；要求可编辑时用
  `generated_svg` 或矢量重建。
- 不要假称生图工具调用或把 pending 占位图算作完成；没有工具时保留状态并写限制。

## 7. 生图模型结果不符合内容

- 先检查 prompt 是否逐项列出对象、数量、标签、方向、素材；参考图是否传对；
- 标签错误：改用“无文字生成 + 矢量叠加”或使用图像编辑；
- 对象/数量错误：固定结构参考、用 `compose` 重建、或换模型/工具；
- 风格漂移：统一风格提示、同一组参考图、同一 seed/比例；检查背景和调色板；
- 只有 PNG 而要求可编辑 SVG：用矢量重建，位图仅作参考；在结果中注明；
- 重试后仍失败：保留其他完成图，记录 `partial` 和未解决项，不要无限抽卡。

## 8. `contract_gaps` 不为空

- 看 `result.json` 的 `required_fields`/`required_files` 和 `contract_gaps`；
- 字段：用 `contract_map` / `result_extra` 补，或检查字段别名（`style_lock`、`styles`、`assets_map`、
  `asset_mapping`、`image_files`、`figure_files`、`output_files` 等已支持）；
- 文件：确认 plan 输出路径是否与契约一致；脚本会尝试常见别名复制（如 `assets_map.json` 与
  `asset_map.json`、`style.json` 与 `style_config.json`、`manifest.json` 与 `figure_manifest.json`），
  以及按图 id 查找图片；不匹配时要修改 `output_svg`/`output_png` 后重跑；
- `result.json`/`verification.json` 由脚本最后写出，不应在运行前手工创建；
- 若契约要求二进制（PDF/DOCX）或其他脚本未生成的产物：只能在运行期生成；若无法生成，
  必须记录缺口并降级，不能伪造。

## 9. 脚本报错

- 运行 `SERIES_FORGE_DEBUG=1 python3 scripts/series_forge.py ...` 查看 traceback；
- 检查 SVG 是否合法 XML；路径中文/空格是否被正确引用；
- 确认 Python ≥ 3.10（使用标准库；PNG 渲染器可选；脚本使用现代类型注解与 `Path.is_relative_to`）；
- 输出目录/工作目录需要可写；work 目录用于暂存素材替换后的 SVG，不要放在 `/input`。
