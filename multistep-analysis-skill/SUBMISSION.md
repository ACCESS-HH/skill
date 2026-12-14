# 提交说明 — 科研多步骤数据分析 Skill

GitHub 公开作品目录：<https://github.com/ACCESS-HH/skill/tree/main/multistep-analysis-skill>

## 好任务

科研人员交给 Agent 的常常不是一道干净编程题，而是一批原始表格、一句需求和一个交付标准：这份实验记录里的缺失/重复/异常怎么处理，几个分组之间有没有差异，结果该用哪种统计和图形，报告里的数字能不能回到计算和原始行。实际分析是**多步骤编排**：导入、字段核对、清洗、假设检查、统计、选图、写报告、留代码，每一步都依赖前一步的产物；任何一步口径走偏，后面整体失真。

本题固定案例覆盖 UCI Concrete、Iris、Wine 等原始表和真实 SQLite 数据库（本地 `datasets: []`，固定案例由平台注入）。它值得做，是因为难点不是“生成一张截图”，而是**结果正确、过程透明、失败可见、换人可复算**：报告数字不能是手工抄的；清洗/删除/异常规则不能静默；统计方法要和数据结构匹配；图形要和底层数据一致；成功、partial、failed 都要有对应证据。

## 好作品

**Analysis Forge** 是一个可加载的多步骤科研数据分析 Skill：

- 入口：`SKILL.md`；工作流计划：`references/pipeline_plan_schema.md`；
- 编排：`scripts/analysis_forge.py`；
- 阶段引擎：`science_clean.py`（清洗/字段审计/质量报告）、`stats_analysis.py` + `stat_core.py`（统计）、`figure_forge.py`（图表）、内置只读 SQLite 查询阶段；
- 调用链：
  1. `inspect` 读取 `/input/case.json`、`task.md`、字典/工单、候选表/SQLite schema 和原始 `output_contract`；
  2. 编写 clean/stats/figures（及按需 sql）阶段计划和 workflow plan；
  3. `run` 按依赖执行：clean 输出 `cleaned.csv`；stats/figures 默认 `use_cleaned: true`，明确消费清洗结果；SQL 阶段只读执行查询并保留结果/错误/schema/数据库哈希；
  4. 自动合并阶段结果到 `result.json`，写入 `report.md`、`captions.md`、`verification.json`、`workflow_manifest.json`、阶段子目录、代码/解析后的阶段计划、文件哈希；
  5. `verify` 重查 case_id、原始契约字段/文件、阶段验证、报告占位符、产物哈希；
- 输出契约：常见字段自动提升，缺名字段用 `contract_map`，缺文件用 `file_map` 或自动在阶段输出中查找；最终仍检查原始 `output_contract` 的全部字段和文件；
- 报告：自动报告直接嵌入各阶段原生质量/统计报告；也可以用 Markdown 模板和 `{{...}}` 占位符把 p 值、效应量、样本量、图数等从同一次运行回填；
- 失败处理：缺失数据库、查询错误、列缺失、空表、类型错误、样本不足、零方差、缺字体等保留状态、错误和不确定性，不用“看起来完整”的结果掩盖；
- 适用边界：不替代实验设计/因果识别，不内置 PDF/OCR；复杂混合模型/生存分析等需另行实现并保留证据。

## 好效果

**平台尚未运行 3 个官方固定案例，因此这里只汇报可复跑的内部验证，不声称官方分数、官方白板或基础 Agent 对照数值。**

- **公开 Iris 三阶段工作流**（150 行，非官方示例）：clean → stats → figures 全部 `completed`，最终 `verification_passed=true`；
  - 清洗：150→150 行，0 缺失；1 个精确重复组被标记但未删除；33 个异常候选被标记未删除；
  - 统计：2 个分析（describe + compare）；方差齐性假设不满足后自动选择 Welch ANOVA，p≈2.69e-66；eta²≈0.941（95% CI 0.929–0.956）；事后比较使用 Holm；
  - 图：2-panel（箱线图+物种着色散点），单位和显著性标注、图注、可访问性检查；
  - 报告模板中的行数、p、效应量、CI、图数/panel 数由占位符从同一次运行回填；`result.json`/阶段结果/报告一致；
- **更大内部验证**：同一公开示例的 describe + compare + correlate + regress 四分析版本、2×2 四 panel 图版本也跑通并验证（包内为了 2MB 文本资源限制，示例节选为 2 分析/2 panel）；
- **SQL 阶段**：实际 SQLite 数据上的 SELECT/WITH 查询、结果 CSV、列/行/预览、schema、只读限制、缺失数据库失败路径、SQL 错误 partial/failed 路径均测试；SQL 结果可通过 `source_override` 供后续阶段使用；
- **契约/可靠性**：`contract_map`（含嵌套路径和格式化）、`file_map`、自定义报告模板、`use_cleaned`、文件哈希校验、`verify`、无 clean 阶段、阶段失败状态均有测试；
- **可复核**：`result.json` 记录阶段完整结果、状态、来源/hash、规则、不确定性、限制、文件清单、验证；每阶段有独立 result/verification；`code/` 保存 wrapper、引擎和实际执行的解析阶段计划；
- **与“只会生成图/结论”的方案相比**：本 Skill 把关键选择变成计划中的显式字段，并把阶段依赖、契约检查、数字回填和失败状态纳入运行，而不是把这些藏在临时代码或手写报告里。

评分最终以平台固定案例、基础 Agent/Skill Agent 对照和实际运行记录为准；本提交不伪造隐藏案例结果。

## 公开链接与提交

- `GITHUB_URL.txt` 第一行：<https://github.com/ACCESS-HH/skill/tree/main/multistep-analysis-skill>
- 仓库包含多个作品；该链接直接指向本题作品目录，根目录是上一题的统计 Skill。
- 提交包只包含文本类 Skill 资源；示例只用 SVG，运行时可生成 PDF/PNG 等二进制图和数据库查询产物。
- 未写入账号密码、PAT 或 API Key。
