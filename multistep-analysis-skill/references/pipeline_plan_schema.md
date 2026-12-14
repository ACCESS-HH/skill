# Analysis Forge 工作流计划（`multistep-analysis-workflow/1`）

`analysis_forge.py run` 读取一个有顺序的 `stages` 列表，依次执行清洗、统计、图表和只读 SQL 查询，然后合并成一份 `result.json`、`report.md`、验证和证据。

## 1. 最小示例

```json
{
  "schema_version": "multistep-analysis-workflow/1",
  "case_id": "CASE-ID",
  "stages": [
    {"name": "clean", "engine": "clean", "plan": "plans/clean_plan.json"},
    {"name": "stats", "engine": "stats", "plan": "plans/stats_plan.json", "use_cleaned": true},
    {"name": "figures", "engine": "figures", "plan": "plans/figure_plan.json", "use_cleaned": true}
  ]
}
```

也支持三个快捷键（没有 `stages` 时）：

```json
{"clean_plan": "...", "stats_plan": "...", "figure_plan": "..."}
```

但**推荐使用 `stages`**：顺序、依赖、可选失败和 SQL 阶段都更明确。

## 2. 阶段对象

| 字段 | 必填 | 说明 |
|---|---:|---|
| `name` | 否 | 输出子目录名和安全名称；默认 `clean` / `stats` / `figures`；必须唯一。避免路径分隔符。 |
| `engine` | 是 | `clean`（`science_clean.py apply`）、`stats`（`stats_analysis.py run`）、`figures`（`figure_forge.py run`）、`sql`（内置只读查询）。 |
| `plan` | clean/stats/figures 需要；sql 可选 | 阶段计划 JSON 路径（相对工作流计划、case 目录或当前目录），或直接写对象。SQL 阶段的 `plan` 可写含 `database`/`queries` 的 JSON。 |
| `required` | 否 | 默认 `true`。必需阶段失败会使最终状态为 `partial`/`failed`；可选阶段失败会保留 warning。 |
| `use_cleaned` | 否 | 仅 stats/figures 有效。默认：前面有 clean 阶段时为 `true`，否则按阶段计划自身的 source。`true` 使用最近一次成功 clean 的 `cleaned.csv`；字符串指定 clean 阶段的 `name`；`false` 不覆盖自身 source。 |
| `source_override` | 否 | 显式覆盖阶段计划的数据源。可指向清洗输出、SQL 查询结果或其他已存在的文件。优先于 `use_cleaned`。 |

> **重要：阶段级输出契约被统一置空**。也就是说 clean/stats/figures 自己不会因为缺少“其他阶段才有的字段/文件”而把状态判为 partial。**原始 `case.json.output_contract` 由 Analysis Forge 在最后检查**；最后阶段会把完整结果与契约核对。阶段结果仍保留自己的引擎验证和证据。

## 3. 数据源与依赖

- `clean` 阶段先运行；它生成 `cleaned.csv`、`raw_snapshot.csv`、审计/变更/质量报告。
- 后续 `stats`/`figures` 默认使用 clean 的 `cleaned.csv`，这就是多步骤依赖：**分析/图形读的是清洗产物，而不是再次从原始表取数**。
- `use_cleaned` 为 `true` 时，阶段计划中的 `source` 会被改写为实际清洗输出路径，并写入 `code/plans/<stage>.json` 和 `<out>/<stage>/stage_plan.json`，可核对。
- 若任务要在原始表（而非清洗表）上分析，写 `"use_cleaned": false`；若要用 SQL 查询结果，写 `"source_override": "sql/Q1.csv"`（相对 out）或绝对路径。
- 阶段顺序默认决定依赖顺序；不要把一个 stats 阶段放在其依赖的 clean 阶段之前。

## 4. SQL 阶段（只读）

```json
{
  "name": "sql",
  "engine": "sql",
  "database": "/input/study.sqlite",
  "queries": [
    {"id": "Q1", "description": "Count rows by group", "sql": "SELECT \"group\", COUNT(*) AS n FROM measurements GROUP BY \"group\""},
    {"id": "Q2", "sql": "SELECT species, AVG(petal_length) AS mean_pl FROM iris GROUP BY species", "output": "species_means.csv"}
  ]
}
```

- 只允许以 `SELECT` 或 `WITH` 开头的只读查询；连接以只读 URI 打开并设 `PRAGMA query_only=ON`。
- 每条查询有 `id`（默认 Q1...）、`description`、`sql`；可选 `required`（默认 true）、`output`（默认 `<id>.csv`）、`preview_rows`（默认 10）、`params`（dict/list 参数）。
- 结果 CSV 写到 `<out>/<sql-stage>/<output>`；阶段结果包含列名、行数、前若干行预览、错误、耗时、数据库哈希和只读 schema（表/视图/列）。
- SQL 查询全部失败则该阶段 `failed`；部分失败则 `partial`，错误保留。SQL 结果可用于后续图表/统计（通过 `source_override`），但不会覆盖原始输入。
- 查询阶段不执行 `PRAGMA`、DDL、DML；需要数据库结构检查时查看阶段结果的 `schema` 字段或先用标准 SELECT 查询 `sqlite_master`。

## 5. 报告配置

```json
"report": {
  "title": "可选标题",
  "template_path": "report_template.md",
  "append_evidence": false,
  "append_limitations": false,
  "preamble": "可选说明",
  "notes": ["可选注记"]
}
```

- 不写 `template_path`：自动报告包含工作流摘要、清洗质量报告、统计报告、图件描述/图注、SQL 查询摘要、证据和限制。子阶段的原生报告被原样嵌入，因此其中的数字与阶段结果同源。
- 写 `template_path`：用该 Markdown 模板渲染 **整份**报告。默认还会追加生成的 `reports.evidence` 与 `reports.limitations`；如模板已经包含它们，设 `append_evidence`/`append_limitations` 为 `false` 避免重复。
- `preamble`/`notes` 只用于自动报告；自定义模板可自行引用上下文。
- 模板占位符：`{{path}}`，路径支持点号、列表索引和字典键，如
  `{{stats.analyses[1].primary_test.p|:.3g}}`、`{{clean.summary.rows_out}}`、`{{figures.summary.figures_total}}`、`{{result.status}}`。`|` 后是 Python format spec（可选）。
- 可用上下文：`result`（合并后的结果）、`case`（case.json 内容）、`workflow`、`stages`（阶段名→阶段结果）、`clean`/`stats`/`figures`/`sql`（首个对应阶段结果）、`summary`、`reports`、`case_id`。
- `reports` 键：`summary`、`clean`、`stats`、`figures`、`sql`、`evidence`、`limitations`；它们是本次运行的生成文本，可直接嵌入模板。
- 如果占位符无法解析，结果会出现 `[UNRESOLVED: path]`、`report_template_missing`，最终状态为 `partial`；不要交付带未解析占位符的报告。

## 6. 契约字段与文件映射

最终 `result.json` 必须满足原始 case 的 `output_contract`。自动提供的字段包括 `case_id`、`status`、`summary`、`cleaned_rows`、`missing_cells`、`duplicate_rows_removed`、`outlier_flag_cells`、`analyses`、`figures`、`captions`、`report`、`verification`、`code`、`data_quality` 等；阶段结果中不冲突的字段也会被提升到顶层。

字段名不在自动集合时，用 `contract_map`：

```json
"contract_map": {
  "primary_p_value": "{{stats.analyses[1].primary_test.p}}",
  "cleaned_n": "{{clean.summary.rows_out}}",
  "custom_summary": {"value": "{{stats.analyses[1].effect_size.value}}", "label": "eta squared"}
}
```

- 值可以是占位符、字符串、列表或对象；精确占位符保留原始 JSON 类型（数字仍是数字），嵌在文字中的则转为文本。
- 不要用 `contract_map` 伪造数据；它只能引用真实阶段结果/上下文。

文件契约用 `file_map`（或自动复制）：

```json
"file_map": {
  "cleaned_table.csv": "clean/cleaned.csv",
  "primary_test_table.csv": "stats/analysis_results.csv"
}
```

- 目标路径是相对最终 output 的路径；源路径可相对 output、工作流计划目录或 case 目录。
- 没有映射时，wrapper 会按精确路径、文件名、递归 basename 在阶段输出中寻找并复制（如 `figures/Figure1.svg`、`analysis_results.csv`、`cleaned.csv`）。
- 还可以在工作流计划中增加 `"required_files": [...]` 作为额外文件要求；建议明确写 `file_map`，并为每个关键数字/表指定来源。
- 缺少字段/文件会进入 `contract_gaps`、`uncertainties`，最终状态 `partial`；不要手工改 `result.json` 来绕过检查。

## 7. 最终结果（`multistep-analysis-result/1`）的主要内容

- `case_id`、`status`、`title`、`generated_at`、`output_contract`、`contract_gaps`、`summary`
- `stages`：阶段名→完整阶段结果；顶层 `cleaning`、`analysis`、`visualization`、`sql` 是首个对应阶段的快捷别名。
- `analyses`、`effect_sizes`、`assumptions`、`figures`、`captions`、`data_quality`、`quality`、`cleaned_rows`、`missing_cells` 等阶段字段
- `sources`（case/task hash、各阶段 source）、`rules`、`uncertainties`、`limitations`、`change_records`
- `code`、`pipeline`、`verification`、`verification_passed`、`verification_file`
- `outputs`（逐文件 bytes/sha256，不含 `result.json` 与 `verification.json` 自身）、`output_files`、`workflow_plan`、`workflow_manifest`
- `stages_summary`：阶段状态、结果文件、耗时、错误/警告
- `reports`：自动报告段落文本（供模板复用）

每个阶段自己仍在 `<out>/<stage>/result.json` 保留完整验证；合并结果里的 `verification` 是对所有阶段和最终契约的汇总。

## 8. 常见状态与失败处理

- `completed`：所有必需阶段完成且最终契约字段/文件满足；`verification.passed=true`。
- `partial`：至少有一个必需阶段未完成，或契约字段/文件缺失，或报告模板/占位符问题；保留已生成的结果和 `contract_gaps`。
- `failed`：没有可用的必需阶段结果或数据库/阶段执行失败；仍写入错误和可用的阶段证据。
- 列/类型/空表/除零/查询失败/权限/编码/缺字体等：阶段引擎会在自己的 `uncertainties`、`limitations`、`verification` 和日志中记录；不要用 `status=completed` 覆盖未被证据支持的结果。
- 修正 stage plan 后重跑整条工作流即可；`supporting` 文件将重新生成。重复运行使用新的 out 目录（或先确认旧的生成文件不会污染结果）。

## 9. 验证

```bash
python3 "$SKILL_DIR/scripts/analysis_forge.py" verify \
  --case /input/case.json --result /app/output/result.json \
  --out /app/work/pipeline_verification_recheck.json
```

`verify` 会重新检查 `case_id`、原始契约字段/文件、阶段结果存在性和阶段验证、报告/图注、产物哈希、未解析占位符。退出码 0 表示通过，1 表示存在未通过检查；即使退出码非 0，`--out` 中的检查细节仍可读取。
