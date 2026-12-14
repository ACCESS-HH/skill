# 输出契约与 result.json 模板

运行时平台提供 `/input/case.json`（含 `output_contract`）和 `task.md`；最终结果写到 `/app/output`。必须把原始 `output_contract` 字段完整填好，并保留 `case_id`、状态、来源、不确定性和变更记录。

## 1. 标准输出文件

引擎默认写出：

```text
result.json
report.md
captions.md
figure_plan.json
figure_data/
figure_map/
figures/
code/
source_snapshot.csv
cleaned_data.csv
data_quality.json
verification.json
run.log
case_snapshot.json
```

- 图的格式/文件名由 `figures[].export.formats`、`figures[].filename` 决定；默认文件名是图 ID 的安全化版本。
- `figure_data/` 是图上数值/汇总的长表；`figure_map/` 是每张图的结构化映射/统计；`figures/` 是实际图像。
- 如果 `output_contract.required_files` 写了根目录文件名（例如模型要求 `Figure1.pdf`），引擎会在检查前按同名文件从已生成内容中尝试补齐；仍缺则 status=partial 并列出缺失文件。最稳妥做法是：plan 中把图 `filename`/`formats` 直接设成契约要求的名字，或使用标准 `figures/` 路径并在报告中注明。

## 2. result.json 关键字段

```json
{
  "schema_version": "research-figure-result/1",
  "case_id": "...",
  "status": "completed|partial|failed",
  "summary": {
    "rows_input": 150,
    "rows_after_prep": 150,
    "figures_total": 1,
    "figures_completed": 1,
    "figures_partial": 0,
    "figures_failed": 0,
    "panels_total": 4,
    "panels_completed": 4,
    "charts": ["multi-panel"],
    "formats": ["svg"]
  },
  "figures": [
    {
      "id": "Figure1",
      "title": "Iris morphology across three species",
      "status": "completed",
      "chart_type": "multi-panel",
      "panels": [
        {
          "id": "A",
          "label": "A",
          "chart": "box",
          "status": "completed",
          "n_used": 150,
          "n_excluded": 0,
          "encodings": {"x": "species", "y": "petal_length", "hue": null, "summary": "mean", "error": "ci"},
          "statistics": [{"kind": "descriptive", "...": "..."}],
          "labels": {"x": "Species", "y": "Petal length (cm)", "legend": ""},
          "warnings": [],
          "significance": {}
        }
      ],
      "caption": "Figure 1. ...",
      "caption_title": "...",
      "files": {"svg": "figures/Figure1.svg"},
      "requested_formats": ["svg"],
      "formats": ["svg"],
      "dpi": 300,
      "dimensions_mm": {"width": 160, "height": 140},
      "theme": "report",
      "font": "DejaVu Sans",
      "font_warnings": [],
      "layout": {"rows": 2, "cols": 2},
      "panel_labels": ["A", "B", "C", "D"],
      "accessibility": {"n_categories": 3, "checks": []},
      "chart_selection": "...",
      "data_file": "figure_data/Figure1.csv",
      "map_file": "figure_map/Figure1.json",
      "code_file": "code/reproduce.py"
    }
  ],
  "figure_paths": {"Figure1": {"svg": "figures/Figure1.svg"}},
  "captions": [{"figure_id": "Figure1", "title": "...", "caption": "..."}],
  "code": ["code/figure_forge.py", "code/stat_core.py", "code/reproduce.py", "code/figure_plan_portable.json"],
  "data_quality": {"rows_input": 150, "rows_after_prep": 150, "total_missing": 0, "exact_duplicate_rows_flagged": 2, "outlier_flags": {}},
  "sources": {"case_path": "...", "source": {"sha256": "..."}},
  "chart_selection": [{"figure_id": "Figure1", "rationale": "..."}],
  "uncertainties": [],
  "limitations": [],
  "verification": {"passed": true, "checks": []},
  "outputs": {"files": [], "by_path": {}, "result_json": {"path": "result.json"}, "verification": {"path": "verification.json"}},
  "provenance": {},
  "output_contract": {},
  "contract_gaps": []
}
```

> `figure`/`caption` 等单图别名也在结果顶层；`figure_path`、`figure_file`、`images`、`figure_files`、`figure_data`、`plot_code`、`data_profile` 等常见名称已经提供/可填入 `result_extra`。

## 3. 契约字段映射

如果 `required_fields` 是常见名称，引擎已经提供：

| 契约常见字段 | 结果来源 |
|---|---|
| `case_id`/`status`/`summary`/`figures`/`captions`/`code`/`data_quality`/`verification` | 直接存在 |
| `figure` / `figure_path` / `figure_file` | 单图别名/首个图文件 |
| `figure_paths` / `figure_files` / `images` | 图路径、图像列表 |
| `caption` / `captions` | 首个图注/全部图注 |
| `plot_code` / `code_paths` | code 列表 |
| `source_data` | source_snapshot.csv |
| `report` | report.md |
| `figure_count` | summary.figures_total |
| `cleaned_rows` | summary.rows_after_prep |
| `outputs` | manifest |
| `verification` | verification.json 对象 |

其他名字用 `result_extra`：

```json
"result_extra": {
  "cleaned_rows": "{{summary.rows_after_prep}}",
  "custom_contract_field": "your value",
  "figure_1_caption": "{{captions[0].caption}}"
}
```

占位符路径用点/方括号（`summary.rows_after_prep`、`captions[0].caption`）即可。`result_template_path` 可提供更复杂模板；`{{...}}` 仍会被解析。

## 4. 必需文件

`required_files` 常见：

```json
["result.json", "report.md", "captions.md", "verification.json", "figures/Figure1.svg", "code/reproduce.py"]
```

- 默认输出包含这些字面路径（视 plan export formats 而定）。
- 如果契约要求其他图名，在 plan 设 `figures[].filename` 或 `export.formats`，然后重跑；不要只改 `result.json`。
- 图文件名用安全字符；中文图 ID 的文件名可能被安全化，图注/结果中保留原 ID；必要时设置英文字段 `filename`。
- 缺文件/缺字段会使 status=`partial`，并在 `contract_gaps`/`uncertainties`/`verification.checks` 中列出。

## 5. 验证

- 运行 `verify` 会重查 manifest 哈希、图像 dpi/像素尺寸、SVG/PDF 头、PDF 字体、标签、图注、显著性 p 值和契约。
- 不要手改 `result.json` 后提交；改 plan、重跑 `run`、再 `verify`。
- `status=completed` 且 `verification.passed=true` 才是完整交付；partial 必须明示限制。
