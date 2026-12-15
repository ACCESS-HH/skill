# Series Forge — 科研系列图的素材复用与风格统一

当前版本：**1.1.0**。

**Series Forge** 是一个可复用 Skill + 一组确定性工具，用于把多张科研图稿做成“同一套视觉系统”，
并在新增/替换图稿时继续沿用同一套样式与素材关系。它特别适合这样的案例：

- 已经有一组 `series_*.svg`，但字体、配色、线宽、箭头、图标画法不一致；
- 给了 `style.json` 作为目标风格，或给了参考图作为风格基准；
- 给了 `assets_map.json` 与若干素材 SVG，需要替换/复用它们；
- 给了 `terms.csv`，需要在保留科学含义的前提下统一术语；
- 需要新增或替换其中一张图，且要求标签、对象数量、布局方向、科学关系不变；
- 要求交付可编辑 SVG + PNG 预览 + 可复用的样式/素材配置 + `result.json`。

> 设计原则：**样式锁定、内容锁定、素材优先、矢量优先、验证诚实**。
> 已有 SVG 的改版优先确定性矢量编辑；需要新增/替换且可以由给定素材编排时用 `compose`；
> 只有真正需要新绘制的图像内容才调用生图模型，并按 `references/image_model.md` 做风格参考和内容核对。

## 能力一览

| 能力 | 说明 |
| --- | --- |
| 自动发现 | 递归发现实际输入：系列 SVG、`style.json`、`assets_map.json`、`terms.csv`、素材、`input_manifest.json`、`output_contract`。素材与系列图同目录时按 `series_*`、素材引用和目录关系分类，不把 `sample_tube.svg` 等素材当成另一张系列图。 |
| 必需新图发现 | 对比 `output_contract.required_files` 与输入系列图；缺失的 `series_*` 新图自动加入 `mode=image` 占位并提示，避免静默漏图。 |
| 样式锁定 | 从宽松结构的 `style.json`/参考图抽取调色板、背景、文字颜色、字体、字号/字重、描边、连接线（宽度/虚线/端点/箭头）、对象角色、画布；写入可复用的 `style_config.json`。 |
| CSS 作用域 | 解析 SVG `<style>` 的标签/类/id/属性与后代/子选择器，支持 CSS 变量、命名颜色与 `hsl()`；restyle 用内联样式覆盖旧规则。 |
| 对象画法统一 | 同一对象跨图使用同一主色/描边；连接线全局统一；标题/正文/标签字号层级统一。 |
| 术语复用 | 解析 `terms.csv`（from/to 等常见列名），记录实际替换次数与期望文本核对。 |
| 素材替换 | 按对象 id/class/data-object/组内标签将素材 SVG 嵌入现有图，保留标签、对象位置、箭头和可编辑性；素材为嵌套矢量，ID 自动加前缀。支持扁平、列表、嵌套 `assets_map`。 |
| 素材编排 | `compose` 模式从 `objects`/`edges`/`layout` 生成可编辑新图，支持横向/纵向/矩阵、卡片、连接线与标签。 |
| 生图请求闭环 | 为 `mode=image` 必需新图生成 `image_model_requests.json`（prompt、参考文件、素材、对象、验收项）；生成后回填 `generated_svg`/`generated_image` 再重跑；PNG 以 data URI 包进 self-contained SVG 并保持 partial。 |
| PNG 预览 | 自动尝试 cairosvg、rsvg-convert、Inkscape、ImageMagick、Edge/Chrome 渲染 SVG；失败时明确记录。 |
| 验证与契约 | `verify` 复核样式一致性、对象跨图一致、内容保持、素材、PNG、contract 字段/文件；支持常见配置名/字段别名；输出 `result.json`、`verification.json`、`report.md`。 |
| 复用配置 | `style_config.json`、`asset_map.json`、`terms_applied.json`、`figure_manifest.json` 可直接供后续新增/替换图使用。 |

## 快速开始

```bash
SKILL_DIR=/path/to/this/skill

# 1. 发现输入和输出契约
python3 "$SKILL_DIR/scripts/series_forge.py" inspect \
  --case /input/case.json --work /app/work --json

# 2. 生成可编辑的起始计划
python3 "$SKILL_DIR/scripts/series_forge.py" draft-plan \
  --case /input/case.json --work /app/work --out /app/work/plan.json

# 3. 审阅并编辑 plan.json（新增/替换图、素材使用、输出路径、契约字段）

# 4. 生成图稿、样式/素材配置、PNG 预览、result.json、report.md
python3 "$SKILL_DIR/scripts/series_forge.py" apply \
  --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work --json

# 5. 复核
python3 "$SKILL_DIR/scripts/series_forge.py" verify \
  --case /input/case.json --result /app/output/result.json
```

`draft-plan` 的默认 `use_assets: "matching"` 只是起点：若任务不要求替换已有对象，请改成 `false`；
对象 id 与素材键不同则写 `replace_assets`，也可依赖组内标签回退并在 `asset_replacements[].match` 查看。
新增图若能用素材/关系表达，用 `mode: "compose"`。若 `output_contract.required_files` 要求输入中不存在的
`series_*` 图，`draft-plan` 会加 `mode: "image"` 占位并要求在首次 `apply` 后处理
`image_model_requests.json`：按请求调用运行时图像工具，回填 `generated_svg`（优先）或 `generated_image`，
再重跑 `apply`；外部已有 SVG 可用 `mode: "external"`。字段细节见
[`references/plan_schema.md`](references/plan_schema.md)。

## 环境与依赖

- Python ≥ 3.10，脚本仅依赖标准库。
- PNG 预览：优先使用已安装的 `cairosvg` / `rsvg-convert` / Inkscape / ImageMagick；否则自动尝试
  Edge/Chrome headless。若运行环境都没有，使用运行时浏览器/截图工具生成预览，或在结果中如实记录
  `png_preview` 限制。
- 生图模型：由运行环境提供；本仓库不打包模型或 API 凭证，也不会假设工具名。调用前读取实际工具
  schema 和环境说明。
- 不需要安装任何第三方 Python 包即可完成样式统一、素材复用、compose 和 `result.json` 生成；
  PNG 渲染依赖本机转换器。

## 目录结构

```
figure-series-skill/
├── SKILL.md                      # Agent 主入口（frontmatter + 工作流）
├── README.md                     # 本文件
├── SUBMISSION.md                 # 挑战提交说明（好任务/好作品/好效果）
├── GITHUB_URL.txt                # 公开仓库链接（首行）
├── LICENSE                       # MIT
├── scripts/
│   └── series_forge.py           # inspect / draft-plan / apply / verify
├── references/
│   ├── workflow.md               # 端到端步骤与决策树
│   ├── plan_schema.md            # plan 字段、compose、external、contract_map
│   ├── style_lock.md             # 样式锁定、对象角色、验证
│   ├── assets_terms.md           # 素材映射/替换、术语、内容保持
│   ├── image_model.md            # 生图模型调用协议与 prompt 模板
│   ├── verification_and_delivery.md
│   └── troubleshooting.md
└── examples/
    ├── README.md                 # 自测示例说明
    ├── synthetic-case/           # 自备合成输入（非官方隐藏测试）
    └── plans/                    # restyle+assets 与 compose 的计划示例
```

## 自测（合成案例）

`examples/synthetic-case/` 是一个完全自备的实验室工作流系列，含：

- 两张风格不一致的现有 SVG 系列图（字体、颜色、圆角、线宽、箭头、术语不一致）；
- `style.json`（目标调色板、字体、字号层级、描边、连接线、对象角色、画布）；
- 三个素材 SVG 与 `assets_map.json`；
- `terms.csv`；
- `case.json` + `task.md` + 输出契约（含所需字段与文件）。

自测内容：

1. 两张已有图统一风格，保留标签/对象/布局，应用术语映射，替换为给定素材；
2. 用同一套素材与样式编排第三张 `series_c`；
3. 合成素材复用、术语、内容保持、对象一致性、PNG、契约与报告；
4. 检查 `result.json`、`verification.json`、`style_config.json`、`asset_map.json`。

本地验证结果（合成数据，不代表官方隐藏案例）：

- 3/3 图完成（2 restyle + 1 compose）；
- 风格一致性通过；同一对象跨图配色一致；无调色板外颜色；
- restyle 文本在术语映射后多重集合一致，viewBox 保持；
- 3 个素材均在 3 张图中使用；
- PNG 预览、风格板、报告与契约字段全部生成；`contract_gaps` 为空。

v1.1 额外本地回归（仍为自建合成数据，不是官方隐藏案例）：

- 依据公开输入清单构造的四类输入形态：仅风格（2 图）、三图、素材替换（素材与系列同目录）、术语映射；
  自动计划/应用后均 completed、style_consistency 与 verify 通过、contract_gaps 为空；
- 素材映射扁平、嵌套按图映射，以及 `sample_tube.svg` 等与 `series_*.svg` 同目录时分类正确；
- 去掉对象组 id/class 后，通过组内标签回退完成素材替换、保留标签、补回稳定 id，风格一致性通过；
- CSS 后代/子树作用域、`:root` 变量、`var()` 回退、命名颜色/hsl 颜色计算正确；
- 必需新图自动识别：合成案例的 `series_c` 被自动加入 `image` 占位，首次 apply 为 partial 并生成
  `image_model_requests.json`；用模拟的 `generated_svg` 回填后重跑达到 completed / verify 通过；
  用 `generated_image` 回填时生成 data-URI 内嵌 SVG，但如实保持 partial；
- 输出契约别名（`assets_map.json`、`styles.json`、`terms.json`、`manifest.json` 等）补齐通过。

复现命令见 [`examples/README.md`](examples/README.md)。示例输出仅用于说明流程，不包含官方案例数据。
本地没有可用的真实生图模型；生图请求/回填闭环用已有 SVG/PNG 模拟，官方运行时仍需实际调用工具。

## 与生图模型的关系

本 Skill 不排斥生图模型，而是把它放在正确的层：

- **确定性层**：既有 SVG 的风格、术语、素材替换、布局与对象数量——用矢量编辑，保证内容准确、可编辑；
- **生成层**：新的科学插画/纹理/无法由素材组合的图——`draft-plan` 为必需新图加 `image` 占位，
  `apply` 生成 `image_model_requests.json`；调用运行时生图/图像编辑工具，使用统一风格提示、
  同一组参考图/seed/比例，再回填 `generated_svg`/`generated_image` 重跑；
- **收尾层**：逐项核对标签、对象/素材、数量、方向、风格；必要时用矢量层叠加/重建，避免文字错、
  数量错和“只有位图的假 SVG”。

完整协议、prompt 模板、失败回退见 [`references/image_model.md`](references/image_model.md)。

## 安全与边界

- 不在包内放置 token、cookie、API key 或用户隐私数据；
- 不把运行期 PNG/PDF 等二进制文件放入 Skill 提交包；
- 不把未完成/未验证的图或位图冒充可编辑 SVG；
- 不伪造生图模型调用或未生成的产物；
- 任何无法修复的限制写入 `result.json` 的 `uncertainties`/`limitations` 和 `report.md`。

## 许可

MIT。详见 [`LICENSE`](LICENSE)。

## 公开链接

见 [`GITHUB_URL.txt`](GITHUB_URL.txt)。
