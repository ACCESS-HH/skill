# 输出契约适配模板

运行时输入是 `/input/case.json` 和 `task.md`；最终结果写到 `/app/output`。`case.json` 的 `output_contract` 可能有不同的文件名/字段名。先抄下契约，再改 plan 的 `outputs` 与 `result_extra`。

## 最小结果结构

```json
{
  "schema_version": "stats-analysis-result/1",
  "case_id": "<from case.json>",
  "status": "completed|partial|failed",
  "summary": {
    "rows_input": 150,
    "rows_after_prep": 150,
    "analyses_total": 2,
    "analyses_completed": 2,
    "analyses_failed": 0,
    "methods": ["Welch ANOVA"],
    "alpha_default": 0.05
  },
  "analyses": [
    {
      "id": "A2",
      "type": "compare",
      "status": "completed",
      "outcome": "petal_length",
      "group": "species",
      "design": "independent",
      "n_total": 150,
      "groups": [],
      "assumptions": [],
      "primary_test": {"method": "Welch ANOVA", "statistic": 1828.09, "df": 2, "df2": 78.07, "p": 2.69e-66},
      "effect_size": {"name": "eta squared", "value": 0.941, "ci_low": 0.929, "ci_high": 0.956, "magnitude": "very large"},
      "posthoc": [],
      "interpretation": "...",
      "figure": {"path": "figures/A2.svg", "kind": "boxplot"}
    }
  ],
  "effect_sizes": [],
  "assumptions": [],
  "data_quality": {"rows_input": 150, "rows_after_prep": 150, "exact_duplicate_rows_flagged": 2, "outlier_flags": {}},
  "sources": {"source": {"path": "iris.csv", "sha256": "..."}},
  "units": {"petal_length": "cm"},
  "analyst_notes": ["All measurements are in cm; p-values address sampling evidence, not practical importance."],
  "uncertainties": [],
  "limitations": [],
  "outputs": {"result_json": {"path": "result.json"}, "report_md": {"path": "report.md"}},
  "provenance": {},
  "verification": {"passed": true, "checks": []}
}
```

## 文件名契约

若契约要求：

```json
"required_files": ["result.json", "report.md", "analysis_results.csv", "descriptive_statistics.csv", "verification.json"]
```

plan 中写：

```json
"outputs": {
  "result_json": "result.json",
  "report_md": "report.md",
  "analysis_results": "analysis_results.csv",
  "descriptive_statistics": "descriptive_statistics.csv",
  "verification": "verification.json"
}
```

引擎会把核心分析文件按这些名字生成/复制，并在 `contract_files` 检查中逐项核对。若契约使用明显同义文件名（如 `cleaned.csv`、`assumptions.csv`、`stats.csv`、`descriptives.csv`），引擎会自动生成显式副本并记录 `contract_file_aliases`；最好仍在 `outputs` 中写契约原名。未知名称不会乱复制，会在 `contract_file_gaps` 中如实报告。图表在 `figures/`；如果契约需要固定图名，可在案例适配器中复制并保留来源说明。

## 顶层字段契约

若契约要求额外字段，例如：

```json
"output_contract": {
  "required_fields": ["case_id", "status", "summary", "analyses", "effect_sizes", "assumptions", "verification", "cleaned_rows", "analysis_count"]
}
```

plan 可加：

```json
"result_extra": {
  "cleaned_rows": "{{summary.rows_after_prep}}",
  "analysis_count": "{{summary.analyses_total}}"
}
```

`effect_sizes`、`assumptions`、`verification`、`outputs` 等会自动存在；`cleaned_rows`、`analysis_count` 等常见别名也会自动填。`result_extra` 精确占位符返回原始类型；字符串内占位符变文本。支持路径如 `{{summary.rows_after_prep}}`、`{{analyses}}`、`{{effect_sizes}}`、`{{data_quality}}`。`verification`/`outputs` 在运行后段生成，不会当作缺失。

## 字段名不一致时

- 优先把 plan 的 `outputs` 改成契约文件名；
- 对 `result.json` 的额外字段，用 `result_extra` 映射；
- 对复杂嵌套结构，使用 `result_template_path` 指向一个 JSON 模板；
- 不要用 `null` 冒充已计算的结果。确实无法产出的字段保留 `null`，并在 `uncertainties` 中说明、状态设为 `partial`。

## 常见错误

- 契约要 `analysis_results.csv`，却只在 `result.json` 里有 analyses；描述统计还应检查 `descriptive_statistics.csv`；
- 契约要 `verification.json`，但运行尚未完成就提交；
- 缺少 `case_id` 或 `status`；
- `result.json` 有数字，但 `analysis_results.csv` 为空/不同步；
- 报告写“显著/证明有效”，但没有效应量/CI/假设；
- 为通过检查手改 `result.json` 而不重跑 `run`。
