# Statistical analysis report — EXAMPLE-IRIS-001

Status: **completed**

## Data and preparation
- Input rows: 150
- Rows used after declared preparation: 150
- Exact duplicate rows flagged: 2
- Outlier flags by column: {'sepal_length': 0, 'sepal_width': 4, 'petal_length': 0, 'petal_width': 0}
- Missing values are retained for profile and excluded pairwise/complete-case from each analysis; **no imputation** was performed by the engine.

## Analyses
### A1 — describe
Variables: ['sepal_length', 'sepal_width', 'petal_length', 'petal_width']
- Group {'species': 'setosa'}: n=50
- Group {'species': 'versicolor'}: n=50
- Group {'species': 'virginica'}: n=50

### A2 — compare
- Design / method: independent / Welch ANOVA
- n used: 150
- Test statistic: 1828; df=2; p=2.693e-66
- Effect size: eta squared (descriptive) = 0.9414 (95% CI 0.9291 to 0.9557; very large)
- Interpretation: The omnibus test indicates differences among groups (p=2.69e-66); eta squared (descriptive)=0.9414 (very large). Inspect the adjusted pairwise comparisons for where the differences lie; this is not proof of a causal mechanism.
- Assumptions:
  - normality group_1: Jarque-Bera (fallback), p=0.4874; met=True
  - normality group_2: Jarque-Bera (fallback), p=0.2352; met=True
  - normality group_3: Jarque-Bera (fallback), p=0.2861; met=True
  - variance_homogeneity : Brown-Forsythe/Levene (fallback), p=3.129e-08; met=False
- Post-hoc comparisons (p adjusted):
  - setosa vs versicolor: Welch independent-samples t-test, p_adj=1.987e-45, effect=-7.838 (95% CI -9.833 to -6.664)
  - setosa vs virginica: Welch independent-samples t-test, p_adj=2.781e-49, effect=-9.921 (95% CI -11.98 to -8.71)
  - versicolor vs virginica: Welch independent-samples t-test, p_adj=4.900e-22, effect=-2.501 (95% CI -2.955 to -2.154)
- Figure: figures/A2.svg (compare distributions and group summaries)

## Uncertainty and limitations
- **duplicate_rows**: Exact duplicate rows were flagged; they were not removed unless the plan declared a key and drop action.
- **outliers_flagged**: Potential outliers were flagged; they remain in the analysis unless explicitly excluded by the plan.
- **assumption_not_met**: variance_homogeneity : p=3.129e-08; Brown-Forsythe/Levene (fallback).
- No missing values were imputed by the engine; each analysis uses available complete cases for its own variables and records the excluded count.
- Outliers are flagged by default, not deleted; any exclusion/winsorisation must be declared in the plan and is logged.
- Statistical significance is not proof of causation or practical importance; observational designs cannot establish causal effects.
- The engine reports model-based and nonparametric alternatives as appropriate, but the analyst must confirm design, independence, measurement units and multiple-testing policy from the task materials.
- The Iris snapshot is a convenience sample used for method demonstration; inference is conditional on this dataset and sampling assumptions.
- Species labels are treated as fixed groups; the analysis does not establish a biological mechanism.

## Verification
- [x] case_id: EXAMPLE-IRIS-001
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
- [x] contract_files: result.json, report.md, analysis_results.csv, assumption_checks.csv, cleaned_data.csv, verification.json

All reported numbers are generated from the same plan/run; see `analysis_results.csv`, `assumption_checks.csv`, `coefficients.csv` and `result.json`.
