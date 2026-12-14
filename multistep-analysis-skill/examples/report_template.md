# {{result.title}}

**Case:** `{{result.case_id}}`  
**Status:** `{{result.status}}`  
**Generated:** {{result.generated_at}}

> This report is rendered from the same result object and stage summaries as `result.json`. Numbers in the template below are resolved from those fields, not entered manually.

## Headline results

- Rows after cleaning: **{{clean.summary.rows_out}}** (input rows: {{clean.summary.rows_in}}).
- Missing cells: **{{clean.summary.missing_cells}}**; duplicate rows excluded: **{{clean.summary.duplicate_rows_excluded}}**; outlier flag cells: **{{clean.summary.outlier_flagged_cells}}**.
- Primary group comparison for petal length: **{{stats.analyses[1].primary_test.method}}**, p = **{{stats.analyses[1].primary_test.p|:.3g}}**.
- Effect size: **{{stats.analyses[1].effect_size.name}} = {{stats.analyses[1].effect_size.value|:.3f}}** (95% CI {{stats.analyses[1].effect_size.ci_low|:.3f}} to {{stats.analyses[1].effect_size.ci_high|:.3f}}).
- Figures generated: **{{figures.summary.figures_total}}** (panels: {{figures.summary.panels_total}}).
- Registered contract field `primary_p_value` = **{{result.primary_p_value|:.3g}}**.

## 1. Data preparation and cleaning

{{reports.clean}}

## 2. Statistical analysis

{{reports.stats}}

## 3. Figures

{{reports.figures}}

## 4. Evidence and reproducibility

{{reports.evidence}}

## 5. Limitations and uncertainty

{{reports.limitations}}
