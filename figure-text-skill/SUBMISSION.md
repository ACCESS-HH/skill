# 挑战提交说明：科研绘图 · 文字修正与中英双语排版

- 挑战：`challenge-f2630d48`
- 作品：**Figure Text Forge** — 科研图稿文字修正与中英双语排版 Skill
- 公开仓库：https://github.com/ACCESS-HH/skill/tree/main/figure-text-skill
- 入口：`SKILL.md`；引擎：`scripts/text_forge.py`；
  支持库：`scripts/svg_support.py`；样例：`examples/`
- 纯文本提交包；不包含 PNG/PDF/Office 等二进制文件。

## 好任务

这项工作处理科研图中一个常见但容易失败的环节：**不改动科学图形和关系，只准确修正文字标签，
并交付案例指定的中文、英文或中英双语版本**。典型输入包括：

- 一张原图（优先是可编辑 SVG，也可能是 PNG/JPEG/PDF 或文字已转路径的 SVG）；
- 目标标签表/标签清单：标签 id、当前或目标文本、中文/英文目标、标签位置或对应对象说明；
- 精确的替换文字或已确认的中英对照表；
- 字体要求（字体族、字号、字重、分语言字体/字号）；
- `output_contract`：要求的图稿文件、标签核对文件、`result.json` 字段。

期望产出是实际更新后的图稿（严格匹配指定语言版本）、逐标签核对结果和满足合同的
`result.json`。它不处理：没有给定文字的自行翻译、重画整张科学图、编造/修改科学数据、
删除科学限定语、生成未要求的语言版本，以及没有图像工具却伪造位图编辑结果。

任务值得做，是因为科学图上的一个错字、错误单位或多余语言版本会直接影响读者理解；而把整张图交给
生图模型重画，又常常弄坏非目标标签、箭头、颜色、对象和构图。这个任务要求把“改哪些字、用哪种语言、
怎么排、怎么证明没改坏其它东西”变成可复用、可检查的步骤，而不是一次性修图。

## 好作品

### 设计总览

**Figure Text Forge** 的核心是“**语言门禁 + 内容锁定 + 目标标签编辑 + 结构/文字核对 + 契约交付**”。
它不把所有图都推给生图模型，也不把所有图都当 SVG 处理：

- **SVG 路径（优先）**：目标标签仍为可编辑 `<text>` 时，在矢量层精确改字。只改命中的文本元素，
  非目标元素属性、结构和关系保留；通过图形签名和非目标文本检查来证明。
- **图像模型路径（位图/PDF/转曲文字）**：Skill 生成语言正确、逐标签的编辑请求，要求实际调用
  运行时生图/图像编辑模型；模型输出必须由 Agent 逐项目视核对后才能作为最终图，并在结果中明确
  标注 `agent_visual_check`。没有伪造 OCR 自动识别。
- **不自行翻译**：只采用案例给定的文字/对照表；缺少语言文本时报告缺口，而不是机翻或猜测。

### 主要组成与调用方式

- `SKILL.md`：入口说明、不可违反规则、快速开始、两种路线、核对清单与边界。
- `scripts/text_forge.py`：标准库实现的工作流工具：
  - `inspect`：递归发现输入、标签候选、术语/字体候选、语言证据、SVG 文本元素和合同；
  - `draft-plan`：生成可编辑 `plan.json`；
  - `apply`：应用 plan，输出图稿、`label_check.json/.csv`、`font_config.json`、
    `corrections_applied.json/.csv`、`figure_manifest.json`、`report.md`、`result.json`、
    `verification.json` 等；
  - `verify`：独立重读 result、输出 SVG/PNG、标签记录、图形签名和合同文件/字段。
- `scripts/svg_support.py`：复用自作者 Series Forge 的 SVG 解析/样式/PNG 渲染支持库；
  G04 的标签/语言/排版/核对规则都在 `text_forge.py` 中。
- `references/`：工作流、计划 schema、文字/语言规则、布局字体、图像模型、核对、排障；
- `examples/`：两个自备合成案例及可移植 plan、demo SVG；
- `SUBMISSION.md`、`README.md`、`GITHUB_URL.txt`、`LICENSE`。

### 关键判断规则

1. **目标语言只认案例输入**：显式 `case.json` 字段（`target_language` 等）优先；其次标签表元数据；
   再次案例专属 `task.md` 指令；标签列/默认推断只在没有明确输入时出现，并在 `plan.notes` 提示。
   通用题面/评分说明中列举“中文、英文或双语”、或题目名带“中英双语”，不会单独决定输出语言；
   对话提示词语言完全不参与判定。测试中，公开的通用 G04 题面在本检测器下不会强行选出语言。
2. **标签匹配**：支持 SVG 元素 id、data-label/class/祖先组 id、精确文本、位置/bbox、
   目标语言已存在的文本；缺失 source 时可由 ID/位置定位；支持 `exact`/`substring`/`regex` 等
   显式策略。一个元素被冲突指令命中时报告冲突而不是乱改。
3. **语言字段**：顶层/图级/标签级 `target_language`；支持 `zh`/`en`/`bilingual`/`source`
   和双语顺序；选择对应行，不输出未要求语言；目标语言缺文本时标记问题。
4. **排版**：按 `max_width` 做近似宽度换行；支持 `max_height` + `min_font_size` + `auto_fit`
   的字号适配；中/英可设不同字体和字号；默认中心锚定原标签，可设 `target_x/target_y` 移动、
   `vertical_anchor`、`line_height`、`text_anchor`。不移动非目标图元。
5. **术语修正**：支持标签表和独立的词级 `terms`；默认只应用到非目标标签（`non_target`），
   避免覆盖已给出的整标签目标；可由 plan 改 `all`/`target`。
6. **核对与交付**：`label_check` 保存 source/expected/actual、匹配方法、语言、行、字体、
   warnings/issues/pass；`verification` 检查目标文字、非目标文本、SVG 图形结构签名、语言、
   PNG、所需字段/文件和外部模型视觉验证。合同要求的字段/文件若脚本默认识别不了，可用
   `result_extra`/`contract_map`/plan outputs 补齐；不能补齐的缺口会写进 `contract_gaps` 和
   `limitations`，不用假值糊弄。
7. **图像模型请求**：脚本为 pending 的外部图生成 `image_edit_requests.json`，按目标语言
   只列对应目标行（例如目标 en 时不会把中文译文也塞进 prompt），并提示模型不要渲染说明行；
   模型结果通过 `edited_image` + `visual_verified` 回填，再重跑 apply/verify。

### 可复用性

- 输入路径、图数、文件名、标签表结构、字体、语言版本、输出契约都从实际输入发现；
  不硬编码官方隐藏案例的文件名或数量。
- 已识别 JSON、CSV/TSV、YAML（若环境有 PyYAML）、case.json 内嵌标签，以及常见字段别名。
- 同一图要求两个独立语言版本时，通过两个 figure 条目复用同一套标签/检查逻辑。
- `examples/` 的两个自备案例有相对路径的 portable plan，可直接运行并作为新计划的模板。

## 好效果

### 实际验证（自备合成案例与公开题面）

官方 G04 隐藏案例没有随公开材料提供，因此本提交**没有官方隐藏测试分数，也不声称有任何
基准分数**。以下是实际在本地完成的验证：

1. **随包 `examples/english-symbol/`**：用 portable plan 完整跑了 `draft-plan`（及此前验证）、
   `apply`、`verify`。结果：`status=completed`、`label_check.passed=true`、3 个目标标签全部通过，
   `Temperture effect` 改为 `Temperature effect`、`10 ul` 改为 `10 µL`，非目标图形/文字不变；
   合同的 `figures/figure_en.svg`、`figure.png`、`label_check.json`、`result.json` 均存在，
   `contract_gaps=[]`，`verify` 退出 0。
2. **随包 `examples/bilingual/`**：使用带 id/位置/英中字段的 CSV、字体文件和嵌套输出合同完整
   验证。结果：`status=completed`、`label_check.passed=true`、4 个目标标签全部通过；长标签
   `Reaction rate increases with temperature` 在 150px 宽度下换为 4 行；中文/英文行、字体和
   非目标 `Buffer`/`Plate A`/note/图形保持；合同文件与额外字段名全部满足，`contract_gaps=[]`，
   `verify` 退出 0。
3. **额外自建回归**（不在包内，均使用本 Skill 最终代码、生成实际文件并运行 `verify`）：
   - 纯英文错字 + 单位符号：completed，3 标签，`verify=true`；
   - 双语标签（ID 无旧文本 + 长标签换行）：completed，4 标签，长标签 4 行，`verify=true`；
   - 从双语标签表生成 **英文单语**（任务语言推断）：completed，目标标签无中文行，`verify=true`；
   - 仅词表修正、保持原语言：completed，记录 2 个 term 变更，`verify=true`；
   - 位置-only 标签匹配（无 old 文本）：completed，`match_method=position`，`verify=true`；
   - 字体语言子树（SimSun/Times New Roman 等）解析与排版：completed，字体计划正确，`verify=true`；
   - 紧凑高度下 auto-fit：completed，该标签按比例缩放到 0.55，`verify=true`；
   - 位图外部图流程：第一次 `apply` 为 `partial` 并生成 `image_edit_requests.json`；把已存在的
     PNG 当作“模型编辑结果”、在 plan 中设 `edited_image` 与 `visual_verified: true` 后重跑，
     得到 `completed`、`verify=true`，并清理旧请求文件。**这一步并未真实调用生图模型**，只验证了
     编辑后回填、label_check 的 `agent_visual_check` 路径与合同交付分支。
4. **语言与提示安全性测试**：把公开的通用 G04 题面（含“中文、英文或双语”列表、题目名
   “中英双语排版”和评分说明）送入语言检测，返回“未找到案例专属目标语言”（`language: null`）；
   对目标 `en` + 中英双语标签表生成图像模型 prompt 时，prompt 不包含中文目标行。
   这些测试针对的是避免“根据提示词/题目标题误选语言”，不是官方隐藏案例得分。

### 仍会失败或受限的情况

- **官方隐藏案例未获取**：无法验证官方 G04R01–R04 的实际输入结构、标签表字段和
  output_contract 字段名；当前实现依赖对常见结构的宽容解析与 plan 手动补齐。
- **位图/PDF 的真实生图模型效果未在本环境验证**：本地仅用已有 PNG 模拟了模型编辑后的回填
  分支；实际模型输出是否精确遵循小字、单位、µ/μ、双语行和字体，需要在运行时由 Agent 按
  `references/image_model.md` 逐项核对，不合格需重试/修复。
- **文字宽度与遮挡是近似判定**：`max_width`/`max_height`/字体字距使用近似测量；真实浏览器/
  字体渲染可能不同，最终视觉必须由 Agent/人查看输出图确认。脚本不会替代视觉判断。
- **字体与渲染器依赖运行环境**：PNG 预览/格式转换需要本地有 cairosvg/rsvg-convert/Inkscape/
  ImageMagick/Chrome/Edge 或 Pillow；字体名不可用时会出现回退/缺字形（脚本会记录限制，但
  不保证输入要求的字体在环境中存在）。本地验证环境有 Edge，PNG 生成成功。
- **输出格式范围**：核心保证是 SVG 编辑与 PNG 预览；其他图像格式（JPEG/WebP/PDF 等）只在
  可用转换器/模型路径下处理，不能保证对所有合同格式都自动转换；需要时由 Agent 后处理并在
  result 中说明。
- **不自行翻译/OCR**：没有给定译文时报告缺失；位图核对依赖 Agent 目视，不提供 OCR 自动
  验证，不编造 label check。标签表结构或对象定位方式超出支持范围时，需在 plan 中手动提供；
  文字已转路径时只能走图像模型/重建，不能保证矢量改字。

---

本提交没有写入任何账号、密码、token 或 API Key；公开链接与文件在当前仓库中可直接访问。
