# 论文转学术 PPT — Submission

## 好任务

这道题解决的是一件真实、高频但经常被“看起来像 PPT”掩盖的工作：把一篇连续的科研论文重写成可在指定模板中讲述的页级表达，并让每一页的主张能回到论文的图、表、章节或数据。

难点不在生成文字，而在于同时守住四件事：

1. **主线与证据一致**：不是按段落顺序搬运，而是围绕问题、方法、关键证据、局限和结论组织页序；数字、单位、比较方向、条件限定词不能漂移。
2. **图表与正文对齐**：图号、表号、页码、图注、示意图 vs 实验数据、原生可编辑表格与保真表格图，任何一处错位都会让科研听众失去信任。
3. **模板与既有页面可控**：要真正继承模板的母版、版式、主题与页脚，而不是另起一份空白 PPT；已有 starting deck 的保留页不能被“优化”掉，页数也不能越界。
4. **可讲、可编辑、可复核**：演讲备注必须独立于页面文字；源文件仍需逐页编辑；导出 PDF/PNG 必须真的存在、页数一致，并能给出诚实的不确定性和失败说明。

因此，一个有用的 Skill 不应只是“会调 python-pptx”，而要把“从论文取证 → 页级主张 → 模板内排版 → 真实渲染 → 结构化结果/证据映射”做成可重复的流程，并在缺少材料、字体、渲染器、图表或页数余量时诚实降级。

## 好作品

本作品是 **Paper Evidence Deck**（Skill 名称 `paper-evidence-deck`），一个纯文本、无外部网络依赖的学术演示 Skill 与确定性工具链。平台安装在 `/skills/weekly-skill`；完整说明见根目录 `SKILL.md`、`README.md`、`references/` 和 `assets/`。

### 调用方式

```bash
python3 -X utf8 /skills/weekly-skill/scripts/prepare_case.py \
  --input /input --work /app/work
# 阅读实际论文、图表、模板与 case 约束后编写 /app/work/deck_plan.json

python3 -X utf8 /skills/weekly-skill/scripts/validate_plan.py \
  --plan /app/work/deck_plan.json \
  --paper-evidence /app/work/paper_evidence.json \
  --case-context /app/work/case_context.json \
  --template-profile /app/work/template_profile.json

python3 -X utf8 /skills/weekly-skill/scripts/build_deck.py \
  --plan /app/work/deck_plan.json \
  --case-context /app/work/case_context.json \
  --paper-evidence /app/work/paper_evidence.json \
  --template-profile /app/work/template_profile.json \
  --out /app/output

python3 -X utf8 /skills/weekly-skill/scripts/render_check.py \
  --pptx /app/output/slides.pptx \
  --case-context /app/work/case_context.json --out /app/output
# 若本地无 LibreOffice：使用平台 office-renderer 资源导出 PDF/PNG，
# 再以 --pdf / --png-dir 传入同一脚本。

python3 -X utf8 /skills/weekly-skill/scripts/finalize_result.py \
  --case-context /app/work/case_context.json \
  --plan /app/work/deck_plan.json \
  --paper-evidence /app/work/paper_evidence.json \
  --template-profile /app/work/template_profile.json \
  --out /app/output
```

Agent 负责叙事与内容取舍（`deck_plan.json`）；脚本从不替 Agent 编造主张或论文数字。

### 关键流程与能力

- **按真实输入探测** (`case_probe.py`)：读取 `case.json`、`task.md`、实际文件，输出 `case_id`、模式、受众/时长/页数上限、`preserve_slides`/`edit_slides`、required questions、动态 `output_contract`（字段、必填文件、枚举/严格模式）以及 PPTX/PDF/PNG/JSON 目标路径。
- **论文取证** (`extract_paper.py`)：PyMuPDF 逐页文本/标题、图注和表注、光栅图片矩形、矢量绘图矩形、表格对象、页面渲染；输出页标证据、候选裁图、`figure_manifest_draft.json` 和来源摘要。图表都必须由 Agent 根据实际页面检查后再上页。
- **模板与起始稿读取** (`inspect_template.py`)：真实母版/版式/占位符、主题配色与字体、缺字和 CJK 推荐字体、既有幻灯片快照与保留页基线。
- **页级大纲校验** (`validate_plan.py`)：页数上限（含起始稿）、角色覆盖、标题/主张、页内密度、单页主张与备注独立性、required questions、证据 kind/quote/source、图号表白名单与页码、数字与表格单元格保真、资源路径、preserve/edit 冲突。错误与警告分级，不把 render 之外的失败伪装成成功。
- **模板内构建** (`build_deck.py`)：直接打开真实模板或起始稿；用真实版式与占位符；保留起始页默认零篡改；可选 `existing_edits` 仅对非保留页做原地文本/图表/备注编辑；页面标题/正文按可用区域收缩并报告溢出；图片等比放置、图注紧跟实际图像；支持原生可编辑表格与保真表格图；写入演讲备注；按 role/图片宽度选择版式与内容分割；默认把母版页脚/日期/页码风格物化为可编辑静态文本，避免部分渲染器显示占位符引导框（也可 `--footer-mode placeholder`）。
- **证据映射**：每页主张挂接 `kind`（`experimental_result`/`schematic`/`quoted_statement`/`derived`）、`source_anchor`、`verbatim_quote`、`figure_policy`、`verification_status` 以及“主体/对照、数值/单位、条件限定、来源”四要素；示意图在图注中明确标记（`Schematic —`），不冒充实验数据。
- **真实渲染核验** (`render_check.py`)：优先使用实际 LibreOffice/soffice 或平台 office-renderer 产出的 PDF/PNG；检查 PPTX/PDF/PNG 页数一致、空白页、逐页渲染文字覆盖率（含标题）、图片存在、PDF 实际字体；不生成假预览、不猜渲染器状态。若缺少渲染器会如实失败并让最终结果为 partial。
- **受控结果装配** (`finalize_result.py`)：按 `output_contract` 生成 `result.json`，支持严格顶层 `additionalProperties:false`、枚举 status 映射、常见嵌套对象裁切和列表项适配；把输出字段、证据、渲染、变更、来源、不确定性、限制和审计写入独立文件；结果中禁止混入 JSON Schema 元键。case 契约字段无法派生时用 `null` + uncertainty，不编造。
- **可核验文件**：`slides.pptx`（可逐页编辑）、真实 `preview/preview.pdf` 与 `preview/slide-01.png...`、`evidence_map.json`、`slide_manifest.json`（最终页面的实际文字/备注/资源）、`change_log.json`（preserved/modified/added/removed）、`report.md`、`validation_report.json`、`build_report.json`、`render_report.json`、`preserve_audit.json`（文本/图片哈希/表格/图表/备注/几何 XML/隐藏状态）、`template_audit.json`。

### 适用条件

- 输入有真实论文 PDF（或提供的 Markdown/Text 科研材料），有 `case.json`；可选真实 `.pptx` 模板与/或起始演示稿。
- 需要可编辑 PPTX、页级证据、讲稿备注、模板约束与真实导出自检；**不用于**替代论文精读结论、科研绘图设计或学术写作润色。
- 对扫描件/加密 PDF、OCR 缺失、图件不可提取、渲染器缺失等情形明确降级；不绕过访问控制、不伪造数据。

### 资源与可复用性

- `SKILL.md`：Agent 可直接执行的工作流与 8 步规则。
- `assets/deck_plan.schema.json`、`assets/deck_plan.template.json`：页级大纲字段契约与可填空骨架。
- `references/deck_plan.md`、`evidence_rules.md`、`template_and_rendering.md`、`case_contract.md`、`troubleshooting.md`、`qa_checklist.md`：字段、证据、模板、契约与异常处理手册。
- `examples/`：**合成、非官方** ThermoGate 演示案例，含本地输入生成器、可复用 plan、带标注的示例结果/报告；能完整复跑。
- `tests/test_static.py`：纯文本静态测试（引用规范化、契约解析/严格适配、计划别名、图注去重、渲染文字覆盖、字体计划等）。
- 依赖与版本：`requirements.txt`；渲染需环境提供 LibreOffice/poppler 或平台 office-renderer；无网络、无 API Key 需求。

## 好效果

### 可复核的自测（合成案例）

在本地用合成 ThermoGate 输入（4 页 PDF、真实模板、2 页起始稿、8 页上限、2 页保留、6 页新增）跑完整链路，与打包示例 `examples/synthetic_thermogate/` 一致：

- `validate_plan.py`：`valid=true`，0 errors，0 warnings；总页数 8 = 现有 2 + 新增 6；6 个证据内容页；required question token coverage 通过。
- `build_deck.py`：实际起始稿 base + 实际模板 layouts；保留页 1–2 零篡改；6 个新页；图 1 示意图、图 2 实验图、Table 1 原生可编辑表；所有内容页有独立备注；无 build warnings。
- `render_check.py`（平台 office-renderer 真实渲染）：PPTX/PDF/PNG 均 8 页；`checked=true`；无空白页；PDF 逐页文字覆盖率（不含页脚 chrome）8 页均为 1.0；字体列表与缺字检查通过。
- `preserve_audit.json`：审计的保留页 `all_preserved=true`；文本、图片哈希、表格/几何/备注/隐藏状态均一致。
- `template_audit.json`：`compatible=true`（母版 layouts、slide size、主题配色/字体均匹配）。
- `finalize_result.py`：`status=success`；`validation_errors=0`；合成完整运行 `uncertainty=[]`；6 条证据记录；无契约缺失文件。
- **严格 output_contract 适配测试**：另用 `additionalProperties:false`、`status` 枚举为 `completed/needs_revision/failed` 的合同运行；结果仅保留声明/必填字段，`status=completed`，sources 从路径转为对象，evidence_map 逐项裁切，rendering 仅保留声明字段。
- **保留+编辑流程测试**：将保留列表收窄到封面、允许改写非保留 outline 页时，`existing_edits` 原地更新标题/要点/备注，`change_records` 记录 `modified`，保留页审计仍只检查受保护页并通过；最终 `status=success`。
- **模板-only 与无模板/新演示路径**也分别跑过 7 页真实渲染并通过终审；不是只验证起始稿路径。
- **静态测试**：`python -m unittest discover -s tests -v` → 8 tests，全部通过。

### 对“好效果”的诚实说明

- 官方 3 个固定案例及评分由 Playground/Harbor 在加载本 Skill 后运行，参赛者无权预置或查看；本提交**没有伪造官方案例结果、官方 A/B 对照或分数**。平台将按同一论文/模板/软件版本比较加载与不加载本 Skill 的结果。
- 本 Skill 的增益设计主要针对基础生成中常见且可检验的失败：无来源的页级主张、失真的图号/数值/单位、实验图与示意图混淆、模板被覆盖、保留页被改动、备注复读、导出页数不一致、缺少真实预览、结构化契约不符、失败不报告。上述每一类都有对应脚本或审计字段，而非只在文档中声明。
- 由于官方基准未提供，不能诚实给出官方“提升了多少分”的数字；可复核的本地证据是上面的合成输入、真实渲染与审计输出，以及公开的静态测试。正式评估以平台对照结果为准。

### 限制与边界（诚实披露）

- 论文提取/图表与表格检测是启发式，必须由 Agent 结合页面渲染人工核验；不可靠的裁图应标记 `needs_review`/`missing_or_unextractable`。
- 未内置自动 OCR；扫描件/加密 PDF 需要平台 OCR 工具或诚实 partial。公式不做语义排版/代数校验。
- 保留页只支持“保护 + 可选非保留页原地文本/媒体编辑”；不支持重排保留页、将保留页移植到另一母版，或修改保留页版式。若任务需要这些操作，会记录为限制而不是破坏性处理。
- 默认页脚为可编辑静态页脚/日期/页码（继承母版占位符样式），重排后不会自动更新；这是为了避免部分渲染器显示占位符引导框，并已在结果 limits 中声明。也可切换到 placeholder 模式。
- 输出契约支持常见 JSON Schema/字段列表，但非常规组合需要外部复核；渲染器缺失时不能声称 success。
- 示例论文/数据集全部为虚构自测，不是正式案例；不包含任何官方隐藏题。

### 交付物与公开链接

- 公开作品链接：`https://github.com/ACCESS-HH/skill/tree/main/paper-evidence-deck`（同时写入 `GITHUB_URL.txt`，第二行 `SKILL.md`）。
- 提交目录根包含：`SKILL.md`、`README.md`、`SUBMISSION.md`、`GITHUB_URL.txt`、`requirements.txt`、`LICENSE.txt`、`scripts/`、`assets/`、`references/`、`examples/`、`tests/`。
- 提交包仅含 UTF-8 文本文件；不含二进制文档、账号凭证或 API Key。仅使用受支持的资源类型（`.md`、`.txt`、`.json`、`.py` 等），不含 `.gitignore` 等隐藏文件；可用 `scripts/check_package.py` 预检文件类型、数量、体积和编码。官方案例由平台提供/运行，本包不预置正式答案。

**一句话总结**：Paper Evidence Deck 把一个“看起来能生成 PPT”的任务，收敛成一条可验证的取证—叙事—模板内构建—真实渲染—结构化交付链；它最重要的设计选择是**对证据、保留页和渲染结果不说没有发生的话**。
