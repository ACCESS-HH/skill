# Illustrative multistep analysis: Iris petal length

**Case:** `EXAMPLE-MULTISTEP-001`  
**Status:** `completed`  
**Generated:** 2026-12-14T20:41:35+08:00

> This report is rendered from the same result object and stage summaries as `result.json`. Numbers in the template below are resolved from those fields, not entered manually.

## Headline results

- Rows after cleaning: **150** (input rows: 150).
- Missing cells: **0**; duplicate rows excluded: **0**; outlier flag cells: **33**.
- Primary group comparison for petal length: **Welch ANOVA**, p = **2.69e-66**.
- Effect size: **eta squared (descriptive) = 0.941** (95% CI 0.929 to 0.956).
- Figures generated: **1** (panels: 2).
- Registered contract field `primary_p_value` = **2.69e-66**.

## 1. Data preparation and cleaning

### Cleaning stage: clean

# Data quality report — EXAMPLE-MULTISTEP-001

Status: **completed**  
Generated: 2026-12-14T12:41:30Z  
Tool: science_clean.py v1.0.0

## Overview
- Input rows: 150
- Output rows (clean table): 150
- Excluded rows: 0 (duplicate policy: flag)
- Fields: 5
- Missing cells: 0
- Invalid cells: 0
- QC flagged cells: 0
- Statistical outlier candidates: 33

## Field-level profile

| field | type | total | valid | missing | invalid | QC blank | QC flagged | outliers | converted | mapped |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| sepal_length | number | 150 | 150 | 0 | 0 | 0 | 0 | 6 | 0 | 0 |
| sepal_width | number | 150 | 150 | 0 | 0 | 0 | 0 | 16 | 0 | 0 |
| petal_length | number | 150 | 150 | 0 | 0 | 0 | 0 | 11 | 0 | 0 |
| petal_width | number | 150 | 150 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| species | string | 150 | 150 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Missing-reason counts: none

## Assumptions and uncertainties

- **outlier_screen_flags** (count=33): Statistical outlier screening flagged candidates; they were not dropped or altered.
- **exact_duplicate_candidates** (count=1): Exact duplicate full-row groups were flagged as candidates; they were not dropped without a declared key/action.

## Table integrity

- encoding: utf-8
- delimiter: ,
- format: csv
- n_columns: 5

## Verification

- [x] rows_balance: 150 == 150 + 0
- [x] status_balance: status sum ok=True
- [x] field_status_balance: sepal_length:True; sepal_width:True; petal_length:True; petal_width:True; species:True
- [x] no_imputation: source values are preserved in audit.csv and raw_snapshot.csv
- [x] clean_table_rows: file rows=150, expected=150, header_cols=8
- [x] artifact_files_exist: all present
- [x] audit_row_count: 750 rows vs expected 750
- [x] change_log_rows: 33 change rows
- [x] contract_fields: none

Original values and per-cell decisions are in `audit.csv`; the raw row snapshot is `raw_snapshot.csv`. The machine-readable quality report is `quality_report.json`.


## 2. Statistical analysis

# Statistical analysis report — EXAMPLE-MULTISTEP-001

Status: **completed**

## Data and preparation
- Input rows: 150
- Rows used after declared preparation: 150
- Exact duplicate rows flagged: 0
- Outlier flags by column: {'_source_row': 0, 'sepal_length': 0, 'sepal_width': 4, 'petal_length': 0, 'petal_width': 0}
- Missing values are retained for profile and excluded pairwise/complete-case from each analysis; **no imputation** was performed by the engine.

## Analyses
### D1 — describe
Variables: ['sepal_length', 'sepal_width', 'petal_length', 'petal_width']
- Group {'species': 'setosa'}: n=50
- Group {'species': 'versicolor'}: n=50
- Group {'species': 'virginica'}: n=50

### C1 — compare
- Design / method: independent / Welch ANOVA
- n used: 150
- Test statistic: 1828; df=2; p=2.693e-66
- Effect size: eta squared (descriptive) = 0.9414 (95% CI 0.9291 to 0.9557; very large)
- Interpretation: The omnibus test indicates differences among groups (p=2.69e-66); eta squared (descriptive)=0.9414 (very large). Inspect the adjusted pairwise comparisons for where the differences lie; this is not proof of a causal mechanism.
- Assumptions:
  - normality group_1: Shapiro-Wilk, p=0.05481; met=True
  - normality group_2: Shapiro-Wilk, p=0.1585; met=True
  - normality group_3: Shapiro-Wilk, p=0.1098; met=True
  - variance_homogeneity : Levene (median/Brown-Forsythe), p=3.129e-08; met=False
- Post-hoc comparisons (p adjusted):
  - setosa vs versicolor: Welch independent-samples t-test, p_adj=1.987e-45, effect=-7.838 (95% CI -9.833 to -6.664)
  - setosa vs virginica: Welch independent-samples t-test, p_adj=2.781e-49, effect=-9.921 (95% CI -11.98 to -8.71)
  - versicolor vs virginica: Welch independent-samples t-test, p_adj=4.900e-22, effect=-2.501 (95% CI -2.955 to -2.154)
- Figure: figures/C1.svg (compare distributions and group summaries)

## Uncertainty and limitations
- **missing_data**: Missing values exist; analyses use complete cases for their own variables, no imputation.
- **outliers_flagged**: Potential outliers were flagged; they remain in the analysis unless explicitly excluded by the plan.
- **assumption_not_met**: variance_homogeneity : p=3.129e-08; Levene (median/Brown-Forsythe).
- No missing values were imputed by the engine; each analysis uses available complete cases for its own variables and records the excluded count.
- Outliers are flagged by default, not deleted; any exclusion/winsorisation must be declared in the plan and is logged.
- Statistical significance is not proof of causation or practical importance; observational designs cannot establish causal effects.
- The engine reports model-based and nonparametric alternatives as appropriate, but the analyst must confirm design, independence, measurement units and multiple-testing policy from the task materials.
- The Iris snapshot is a public convenience sample; inference is conditional on this dataset and its sampling assumptions.
- Species labels are treated as fixed groups; associations are not causal effects.

## Verification
- [x] case_id: EXAMPLE-MULTISTEP-001
- [x] analyses_present: 2/2 completed
- [x] all_analyses_completed: 2 completed, 0 failed
- [x] p_value_range: 7 p-values checked
- [x] confidence_intervals: checked effect sizes and estimates
- [x] contract_fields: none
- [x] file:analysis_results: analysis_results.csv
- [x] file:assumption_checks: assumption_checks.csv
- [x] file:coefficients: coefficients.csv
- [x] file:posthoc: posthoc.csv
- [x] file:data_quality: data_quality.json
- [x] file:cleaned_data: cleaned_data.csv
- [x] contract_files: none declared

All reported numbers are generated from the same plan/run; see `analysis_results.csv`, `assumption_checks.csv`, `coefficients.csv` and `result.json`.


## 3. Figures

### Figure1 — Iris petal length and its relationship with sepal length


- Files: svg: `figures/Figure1.svg`


Figure 1. Iris petal length and its relationship with sepal length. A: Box plots show Petal length (cm) by Species; boxes mark the median and interquartile range (IQR), whiskers extend to 1.5×IQR, and individual observations are overlaid. Group sample sizes: setosa n=50, versicolor n=50, virginica n=50. Statistical test: Welch ANOVA, p<0.0001. Pairwise comparisons are shown with brackets; p-values are adjusted with Holm correction. Significance markers: * p<0.05, ** p<0.01, *** p<0.001, ns p≥0.05. Panel complete-case n=150; no rows excluded for missing required values. B: Scatter plot of Petal length (cm) against Sepal length (cm); each point is one observation. Colour and marker shape encode Species. Panel complete-case n=150; no rows excluded for missing required values. Data source: cleaned.csv. Potential outliers were flagged by the declared rule and retained unless explicitly removed. Error bars are defined in each panel description; statistical annotations, when present, are described above. No values were imputed.

## 4. Evidence and reproducibility

## Evidence and reproducibility

- The unified result is derived from the stage results under the stage directories.
- Stage engines ran with empty stage-level output contracts; the original output contract is checked by Analysis Forge.
- Stage **clean** (clean): status=completed, result=`clean/result.json`
- Stage **stats** (stats): status=completed, result=`stats/result.json`
- Stage **figures** (figures): status=completed, result=`figures/result.json`
- `case_snapshot.json`
- `task_snapshot.md`
- `workflow_plan.json`
- Code, engines, resolved stage plans and execution logs are in `code/` and the stage directories.


## 5. Limitations and uncertainty

## Limitations and uncertainty

### Uncertainties
- **outlier_screen_flags**: Statistical outlier screening flagged candidates; they were not dropped or altered.
- **exact_duplicate_candidates**: Exact duplicate full-row groups were flagged as candidates; they were not dropped without a declared key/action.
- **missing_data**: Missing values exist; analyses use complete cases for their own variables, no imputation.
- **outliers_flagged**: Potential outliers were flagged; they remain in the analysis unless explicitly excluded by the plan.
- **assumption_not_met**: variance_homogeneity : p=3.129e-08; Levene (median/Brown-Forsythe).
- **missing_data**: Missing values exist; each panel uses complete cases for its variables. No values were imputed.
- **outliers_flagged**: Potential outliers were flagged by the declared rule and retained unless the plan declared exclusion/winsorization.

### Limitations
- No missing or invalid source value was imputed. Missing/invalid cells are blank in cleaned.csv and retained in audit.csv/raw_snapshot.csv.
- Statistical outlier screening is a flag-only diagnostic, not evidence that a value is erroneous; no value was removed or winsorised by that screening.
- The cleaned result is descriptive of the supplied table; no population inference, causal claim or hypothesis test was performed unless the surrounding task explicitly requests and supplies a method.
- Unit conversion and duplicate removal are performed only when declared in the cleaning plan. The raw unit and raw duplicate records remain auditable.
- PDF/OCR extraction is out of scope for this script; it operates on the table actually supplied in the inputs.
- The public Iris snapshot is an illustrative dataset; cleaning rules are deliberately conservative and do not imply missingness mechanisms.
- No missing values were imputed by the engine; each analysis uses available complete cases for its own variables and records the excluded count.
- Outliers are flagged by default, not deleted; any exclusion/winsorisation must be declared in the plan and is logged.
- Statistical significance is not proof of causation or practical importance; observational designs cannot establish causal effects.
- The engine reports model-based and nonparametric alternatives as appropriate, but the analyst must confirm design, independence, measurement units and multiple-testing policy from the task materials.
- The Iris snapshot is a public convenience sample; inference is conditional on this dataset and its sampling assumptions.
- Species labels are treated as fixed groups; associations are not causal effects.
- No missing/invalid values were imputed; each panel uses complete cases for its required variables.
- Potential outliers and duplicate records were flagged by the declared rules; they were not removed unless explicitly declared in the plan.
- Significance annotations are based on the selected tests and their assumptions; they are not proof of causation or practical importance.
- This Skill focuses on static, publication-oriented figures; it does not replace experimental design, causal inference, or a full statistical analysis.
- This is a public illustrative example, not an official fixed case.
- The Iris snapshot is a convenience sample; inference is conditional on its sampling assumptions.
- Associations are not causal effects.
