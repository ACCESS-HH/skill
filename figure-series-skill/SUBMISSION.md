# 挑战提交说明：科研绘图 · 系列图的素材与风格统一

- 挑战：`challenge-c6011c12`
- 作品：**Series Forge** — 科研系列图素材复用与风格统一 Skill
- 公开仓库：https://github.com/ACCESS-HH/skill/tree/main/figure-series-skill
- 入口：`SKILL.md`；工具：`scripts/series_forge.py`；自测：`examples/`

## 好任务

系列图是科研表达中非常真实、但经常被“生成单张漂亮图”掩盖的问题：同一组机制图、流程图或实验
示意图需要在论文、答辩、项目汇报之间复用，却常常在字体、配色、对象画法、图标、箭头、线宽、背景上
逐渐漂移；新增一张图或替换一个对象时，整组图又要重新对齐。直接把每张图交给生图模型重画，又容易
丢掉标签、对象数量、布局方向和科学关系，或者产出不可编辑的位图。

这个任务把这些约束放在一起，要求一个可复用的 Skill：

1. 从给定 `style.json`、现有系列图、素材映射与术语表出发，统一对象画法、图标、配色和字体；
2. 新增或替换其中一张图时，继续沿用已确认的素材和样式规则；
3. 保持原有科学内容、标签、布局方向和节点/对象数量；
4. 同时交付可编辑图稿和可复用配置，而不是一次性“抽卡”结果；
5. 在官方 DeepSeek Harness 与预算限制下真正可运行、可验收。

它的价值在于把“审美一致性”转化为**可执行的规则、可保存的配置、可检查的约束**，既面向生图模型，
也面向可编辑矢量交付，具有明确的复用场景和可验证的成功标准。

## 好作品

### 设计总览

**Series Forge** 以“样式锁定 + 内容锁定 + 素材复用 + 验证交付”为骨架，提供两种可互补的图稿路线：

- **确定性矢量路线（默认、优先）**：已有 SVG 的改版、素材替换、术语统一、素材编排新增图。
  优点是可编辑、内容准确、标签/节点数/方向完全可控。
- **生图模型路线（按需）**：真正需要新绘制的科学插画/纹理/不可由素材组合的内容。用统一风格提示、
  参考图、seed 与比例控制风格；再用矢量层锁定标签、对象数量和结构。

这样既不把生图模型当成“万能重画器”，也不排斥它：它负责需要生成能力的画面，矢量层负责科学事实、
可编辑性与跨图一致性。

### 关键能力

1. **宽松样式抽取与显式覆盖**
   - 不要求固定 `style.json` schema：识别常见调色板、背景、文字、字体、字号/字重、描边、连接线、
     虚线和对象样式写法；无法识别的字段保留在 `raw_style`，并允许用 `style_overrides` 显式补全。
   - 缺省值从参考图/多数统计推导；`object_styles` 支持 style.json 中的对象角色，或从参考图同一对象
     推导主色/描边，保证“同一对象在每张图里长得一样”。
   - 同时统一：背景、画布/比例、标题/正文字号层级、标题粗细、连接线颜色/宽度/虚线/端点、箭头大小。

2. **可编辑 SVG 的对象级素材复用**
   - 支持 `use_assets: "matching"`、素材键数组、显式 `replace_assets`（对象 id 与素材键不同也能映射）。
   - 替换时保留对象组内标签、对象位置/变换、箭头和关系；素材以嵌套矢量 `<svg>` 嵌入，仍是可编辑图稿。
   - 自动去除素材全画布背景、给素材内部 id 加前缀避免同页多次使用冲突；无法计算的边界（`bbox_unavailable`）
     会记录，不假装成功。

3. **素材编排新增图（compose）**
   - 从对象、边、布局生成可编辑新图：支持横向/纵向/矩阵、显式坐标、节点卡片、自动顺序连接；
     多个对象可复用同一套素材（带 ID 前缀）；标签、标题、图注均为 `<text>`。
   - 这样大部分“新增/替换一张流程/结构图”的场景不必让扩散模型猜标签和数量；样式仍由同一份
     style lock 控制。

4. **术语与内容保持**
   - 解析常见 `terms.csv` 的旧/新词列，应用到文本与相关属性，记录替换次数；
     用“术语映射后的文本多重集合”核对内容保持，而不是只比原文本。
   - 绝不擅自增删标签、对象或连接；术语映射无法确定时交给 `terms_map` 显式指定。
   - 保护 viewBox/布局方向；`verify` 揭示任何文本不一致。

5. **生图模型协议（不是一句“请统一风格”）**
   - 明确何时用/不用生图模型；说明已有 SVG、素材替换、流程新增各自的首选路线。
   - 给出参考图顺序（风格板、已统一系列图、素材）、同 seed/模型/比例、图像编辑/掩码、标签/数量核对、
     raster→vector 收尾和重试策略；含完整 prompt 模板与合成案例示例。
   - 只返回位图而要求可编辑 SVG 时，不包装成“假 SVG”；改用矢量重建或如实记录限制。

6. **验证、契约与报告**
   - `verify` 检查：字体族、字号集合、描边宽度、背景、非调色板颜色、同一对象跨图配色一致、
     内容保持、PNG、输出契约字段/文件、`result.json` 哈希。
   - 自动读取 `output_contract`（字段/文件常见写法），用通用别名、`contract_map`、`result_extra`
     对齐；缺口写入 `contract_gaps` 并降级状态。
   - 输出 `result.json`、`verification.json`、`report.md`、`figure_manifest.json`，并给出可复用的
     `style_config.json`、`asset_map.json`、`terms_applied.json`。

7. **运行期约束友好**
   - 仅依赖 Python 标准库；样式统一、素材复用、compose、契约/报告均确定性完成，节省 64 次模型请求与
     900 秒预算。
   - PNG 预览自动尝试 cairosvg / rsvg-convert / Inkscape / ImageMagick / Edge/Chrome；不可用时明确记录，
     或交由运行时工具补预览。
   - 不依赖任何硬编码案例路径、固定图数、固定对象数量或固定文件名；全部从实际输入发现，并允许
     plan 覆盖。

### 交付物

- Agent 入口：`SKILL.md`（frontmatter + 工作流 + 生图边界 + 交付清单）；
- 工具：`scripts/series_forge.py`（`inspect` / `draft-plan` / `apply` / `verify`）；
- 参考资料：`references/`（工作流、计划 schema、样式锁、素材/术语、生图模型、验证交付、排障）；
- 自测：`examples/`（合成输入、restyle+assets 计划、compose 计划、复现说明）；
- 公开链接：`GITHUB_URL.txt`；本提交包全部为纯文本，不含二进制/凭证；
- 不依赖任何预制官方测试输入/输出；示例全部为自备合成数据。

## 好效果

### 本地自测结果（合成案例）

自测案例是一个实验室工作流系列：两张风格不一致的现有 SVG（不同字体、配色、圆角、线宽、箭头、
术语）+ 目标 `style.json` + 三个素材 SVG 与 `assets_map.json` + `terms.csv` + 输出契约。用它完整跑了：

1. `restyle` 两张已有图：统一字体/字号/标题粗细/背景/调色板/线宽/连接线/箭头大小/对象配色；
   替换为给定素材、应用术语、保留标签、对象位置和箭头；
2. `compose` 生成 `series_c`：用同一套素材与 style lock 生成横向流程新图；
3. 生成可编辑 SVG、PNG 预览、`style_config.json`、`asset_map.json`、`terms_applied.json`、
   `figure_manifest.json`、`style_sheet.*`、`style_prompt.txt`、`report.md`、`result.json`、
   `verification.json`；
4. 运行 `verify` 复核。

实测结果：

- 图稿 **3/3 completed**（2 restyle + 1 compose）；
- **style_consistency 通过**：只有 1 个目标字体族；字号均落在锁定层级；描边宽度均落在目标集合；
  背景一致；无调色板外颜色；`object_consistency` 通过，同一对象（sample_tube/incubator/plate_reader）
  在 3 张图中配色一致；
- 两张 restyle 的**内容保持通过**：术语映射后文本多重集合一致，viewBox 保持；
- 术语替换：`Plate Reader → Microplate reader` 2 处、`PBS wash → PBS rinse` 2 处；
- 3 个素材均在 3 张图中被使用（`asset_map.json` 的 `used_in` 可查）；
- PNG 预览 3 张 + 风格板 + 报告全部生成（本地用 Edge headless 渲染）；
- **契约缺口 0**，`verify` 通过；`result.json`/`verification.json`/`report.md` 一致。

实际输出已检查：图片可读、标签清晰、素材确实来自给定 SVG、箭头与对象关系保持、背景/字体/线宽统一；
`series_c` 的横向顺序、对象数量（3）和标签与任务规格一致。

### 复用效果

- 后续新增图只需：
  1. 复用 `style_config.json` + `asset_map.json`；
  2. 在 plan 添加 `compose` 条目（或对已有 SVG 加 `restyle`、对生图模型 SVG 加 `external`）；
  3. 重新运行 `apply` + `verify`。
- 样例中 `series_c` 即是通过 compose 从同一套素材和样式锁直接生成的，不需要重新定义任何配色/字体/线宽；
  `asset_map.json` 自动记录其素材使用，`style_audit` 自动把它纳入与旧图的一致性检查。
- 新增/替换图若确需生图模型，`references/image_model.md` 给出了参考图、seed、风格提示、逐项内容清单、
  负向约束、标签/数量验收和 raster→vector 收尾；新图完成后可加入同一个 `verify` 闭环。
- `result.json` 与 `report.md` 给出图稿、样式、素材、术语、验证、限制和下一步复用说明，便于人工验收和
  后续维护。

### 已知限制（如实说明）

- 本次环境可获取的公开数据集只包含案例输入清单（`input_manifest.json`），没有实际 SVG/style/asset
  文件；因此本地验证采用**自备合成案例**，没有接触或使用任何官方隐藏测试数据。Skill 的输入发现与
  契约适配均按实际运行时文件工作，不依赖固定案例内容。
- 本地环境没有可用的生图工具，因此生图模型路线（prompt 模板、参考图顺序、编辑/重试/验收/回退）
  以协议和示例形式完成，未在本地端到端调用；合成案例的 `series_c` 由确定性 compose 生成，用于验证
  可编辑 SVG + PNG + 素材 + 样式的闭环。官方运行时若提供生图工具，应按
  `references/image_model.md` 执行并逐项核对；若只返回位图且案例要求可编辑 SVG，不得冒充矢量交付。
- `style.json` 的 schema 可能变化；脚本采用宽松识别 + `raw_style` 保留 + `style_overrides` 显式覆盖，
  并在报告中暴露来源与缺口。若案例的目标样式字段完全陌生，需要 Agent 补一次显式覆盖。
- PNG 预览依赖运行环境中的渲染器；本地使用 Edge headless；官方环境如无渲染器，脚本会记录缺口并保留
  SVG，Agent 应用运行时截图/图像工具补预览或如实降级。
- 素材替换依赖对象具有可识别的 id/class/data-object；对象是复杂路径/无 id 时会记录 `bbox_unavailable`，
  此时应改用 compose 或图像工具，而不是猜测。
- 本提交包未放入任何预制的官方测试输出；自测结果来自合成数据，仅用于证明实现与工作流可运行。

---

公开仓库：https://github.com/ACCESS-HH/skill/tree/main/figure-series-skill  
入口文档：[`SKILL.md`](SKILL.md) · 自测：[`examples/README.md`](examples/README.md)
