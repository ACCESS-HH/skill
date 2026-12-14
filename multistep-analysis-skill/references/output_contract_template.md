# 输出契约、合并结果与 `contract_map`

运行时先读 `/input/case.json`（以及 `task.md`、数据字典/工单）的 `output_contract`。最终结果写到 `/app/output/result.json`，必须包含原契约声明的**所有字段**和 `case_id`；只写“图/结论”不算完成。

## 1. 最终 `result.json` 的主要字段

```json
{
  "schema_version": "multistep-analysis-result/1",
  "case_id": "CASE-ID",
  "status": "completed|partial|failed",
  "summary": {
    "stages_total": 3,
    "stages_completed": 3,
    "stage_statuses": {"clean": "completed", "stats": "completed", "figures": "completed"},
    "rows_input": 150,
    "rows_after_clean": 150,
    "analyses_total": 2,
    "figures_total": 1,
    "panels_total": 2
  },
  "stages": {
    "clean": {"status": "completed", "summary": {}, "quality": {}, "verification": {}},
    "stats": {"status": "completed", "analyses": [], "assumptions": [], "effect_sizes": []},
    "figures": {"status": "completed", "figures": [], "captions": [], "files": {}}
  },
  "cleaning": {},
  "analysis": {},
  "visualization": {},
  "sql": null,
  "cleaned_rows": 150,
  "missing_cells": 0,
  "duplicate_rows_removed": 0,
  "outlier_flag_cells": 33,
  "analyses": [],
  "effect_sizes": [],
  "assumptions": [],
  "figures": [],
  "captions": [],
  "data_quality": {},
  "code": ["code/analysis_forge.py", "..."],
  "report": "report.md",
  "verification": {"passed": true, "checks": []},
  "verification_passed": true,
  "contract_gaps": [],
  "required_fields": ["case_id", "status", "..."],
  "required_files": ["result.json", "report.md", "..."],
  "output_contract": {},
  "sources": {},
  "uncertainties": [],
  "limitations": [],
  "change_records": [],
  "pipeline": {},
  "outputs": {"files": [], "by_path": {}},
  "stages_summary": {},
  "workflow_manifest": "workflow_manifest.json"
}
```

- `stages` 保留每个阶段的结果文件路径、状态、验证和完整内容；顶层 `cleaning`/`analysis`/`visualization`/`sql` 是首个对应阶段的快捷别名。
- 常见契约字段由阶段结果/摘要自动提升；不冲突的阶段字段也会提升。完整阶段数据仍在 `stages` 和 `<out>/<stage>/result.json`。
- `outputs.by_path` 记录所有产物的 bytes/sha256；`result.json` 和 `verification.json` 自身除外。
- `status` 只在所有必需阶段完成、最终契约满足且报告没有未解析占位符时为 `completed`。

## 2. 阶段结果字段速查

| 阶段 | 字段 |
|---|---|
| clean | `summary`（rows_in/out/excluded/rows_out/missing/invalid/qc/duplicate/outlier）、`quality`、`duplicates`、`outlier_screening`、`table`、`rules`、`outputs`、`verification`、`uncertainties` |
| stats | `summary`、`analyses[]`（含主检验/效应量/CI/假设/事后）、`effect_sizes`、`assumptions`、`data_quality`、`outputs`、`verification` |
| figures | `summary`、`figures[]`（panels/encodings/statistics/files/caption/accessibility）、`captions[]`、`data_quality`、`source_snapshot`、`code`、`verification` |
| sql | `summary`、`queries[]`（sql/columns/rows/preview/output/error）、`schema`、`sources`、`verification` |

## 3. 字段映射示例（`contract_map`）

原始契约要求一个本项目没有同名的字段时：

```json
"contract_map": {
  "primary_p_value": "{{stats.analyses[1].primary_test.p}}",
  "cleaned_n": "{{clean.summary.rows_out}}",
  "effect_estimate": "{{stats.analyses[1].effect_size.value}}",
  "display_rows": "{{stats.data_quality.rows_after_prep}}"
}
```

- 精确写成 `{{path}}` 时保留原始类型；嵌入文本时转为字符串。
- 路径支持点号、`[index]`、带引号的字典键和 `|` 后的 Python 格式说明，如 `{{...|:.3g}}`。
- 可以传入列表/对象；不能编造未计算的数值。源字段缺失会被 `result.json` 的 `contract_gaps` 记录，最终状态为 `partial`。

## 4. 文件映射示例（`file_map`）

```json
"file_map": {
  "cleaned_table.csv": "clean/cleaned.csv",
  "primary_results.csv": "stats/analysis_results.csv"
}
```

- 目标为相对 output 的路径；源可在 output、工作流计划目录或 case 目录。
- 未写映射时，wrapper 先查找精确路径，再查找同名/递归 basename 并复制。
- 常见顶层拷贝：`cleaned.csv`、`cleaned_data.csv`、`analysis_results.csv`、`assumption_checks.csv`、`coefficients.csv`、`posthoc.csv`、`data_quality.json`、`changes.csv`、`audit.csv`、`quality_report.json/md`、`figures/`、`captions.md`、`report.md`、`verification.json`。

## 5. 报告模板示例

```json
"report": {
  "template_path": "report_template.md",
  "append_evidence": false,
  "append_limitations": false
}
```

模板支持：

```markdown
# {{result.title}}
- status: {{result.status}}
- n after clean: {{clean.summary.rows_out}}
- p: {{stats.analyses[1].primary_test.p|:.3g}}

{{reports.summary}}
{{reports.clean}}
{{reports.stats}}
{{reports.figures}}
{{reports.sql}}
{{reports.evidence}}
{{reports.limitations}}
```

`reports.*` 是本次运行生成的段落；如果模板已经包含证据/限制，关闭默认追加，避免重复。`[UNRESOLVED: ...]` 或 `{{...}}` 会阻止 `completed`。

## 6. 最终交付自查

- [ ] `result.json` 有真实 `case_id`、`status`、`summary`、原 `output_contract`，必需字段不缺；
- [ ] 必需文件存在且可从 output 打开；`verification.json`、`report.md`、`captions.md`、`workflow_manifest.json`、`code/`；
- [ ] 阶段结果为 completed；若 partial，`contract_gaps`/`uncertainties` 说明原因；
- [ ] 报告数字与阶段结果/结果 JSON 同源，没有手工替换；
- [ ] 没有未解析占位符、没有伪造状态、没有账号/密钥；
- [ ] 输出包只收文本类 Skill 资源（运行时图件/数据可以是二进制）；无符号链接。
