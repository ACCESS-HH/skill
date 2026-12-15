# Statistical analysis report — EXAMPLE-IRIS-001

Status: **completed**

## Data and preparation
- Input rows: 150
- Rows used after declared preparation: 150
- Exact duplicate rows flagged: 2 (action: flag)
- Outlier flags by column: {'sepal_length': 0, 'sepal_width': 4, 'petal_length': 0, 'petal_width': 0} (action: flag)
- Source: D:\deepseek 工作区\weekly-skill\examples\iris.csv; sha256=e404da8a0348eaa780e968c07a8f4dc90fe90eea54ddceeb5b444ce0caae8d30
- Engine: stats_analysis 1.1.0; alpha=0.05; bootstrap seed=20261214; SciPy available=True
- Units (analyst-provided): {"sepal_length": "cm", "sepal_width": "cm", "petal_length": "cm", "petal_width": "cm"}
- Missing values are retained for profile and excluded pairwise/complete-case from each analysis; **no imputation** was performed by the engine.

## Analyses
### A1 — describe
- Data use: columns=['sepal_length', 'sepal_width', 'petal_length', 'petal_width', 'species'], complete_rows=150, excluded_from_analysis=0
Variables: ['sepal_length', 'sepal_width', 'petal_length', 'petal_width']
- Group species=setosa: n=50
  - sepal_length [cm]: n=50, mean=5.006, SD=0.3525, median=5, Q1–Q3=4.8–5.2, mean 95% CI [4.906, 5.106], min–max=4.3–5.8, skew=0.1201, kurtosis=-0.2527
  - sepal_width [cm]: n=50, mean=3.428, SD=0.3791, median=3.4, Q1–Q3=3.2–3.675, mean 95% CI [3.32, 3.536], min–max=2.3–4.4, skew=0.04117, kurtosis=0.9547
  - petal_length [cm]: n=50, mean=1.462, SD=0.1737, median=1.5, Q1–Q3=1.4–1.575, mean 95% CI [1.413, 1.511], min–max=1–1.9, skew=0.1064, kurtosis=1.022
  - petal_width [cm]: n=50, mean=0.246, SD=0.1054, median=0.2, Q1–Q3=0.2–0.3, mean 95% CI [0.216, 0.276], min–max=0.1–0.6, skew=1.254, kurtosis=1.719
- Group species=versicolor: n=50
  - sepal_length [cm]: n=50, mean=5.936, SD=0.5162, median=5.9, Q1–Q3=5.6–6.3, mean 95% CI [5.789, 6.083], min–max=4.9–7, skew=0.1054, kurtosis=-0.533
  - sepal_width [cm]: n=50, mean=2.77, SD=0.3138, median=2.8, Q1–Q3=2.525–3, mean 95% CI [2.681, 2.859], min–max=2–3.4, skew=-0.3628, kurtosis=-0.3662
  - petal_length [cm]: n=50, mean=4.26, SD=0.4699, median=4.35, Q1–Q3=4–4.6, mean 95% CI [4.126, 4.394], min–max=3–5.1, skew=-0.6065, kurtosis=0.0479
  - petal_width [cm]: n=50, mean=1.326, SD=0.1978, median=1.3, Q1–Q3=1.2–1.5, mean 95% CI [1.27, 1.382], min–max=1–1.8, skew=-0.03118, kurtosis=-0.4101
- Group species=virginica: n=50
  - sepal_length [cm]: n=50, mean=6.588, SD=0.6359, median=6.5, Q1–Q3=6.225–6.9, mean 95% CI [6.407, 6.769], min–max=4.9–7.9, skew=0.118, kurtosis=0.0329
  - sepal_width [cm]: n=50, mean=2.974, SD=0.3225, median=3, Q1–Q3=2.8–3.175, mean 95% CI [2.882, 3.066], min–max=2.2–3.8, skew=0.3659, kurtosis=0.7061
  - petal_length [cm]: n=50, mean=5.552, SD=0.5519, median=5.55, Q1–Q3=5.1–5.875, mean 95% CI [5.395, 5.709], min–max=4.5–6.9, skew=0.5494, kurtosis=-0.1538
  - petal_width [cm]: n=50, mean=2.026, SD=0.2747, median=2, Q1–Q3=1.8–2.3, mean 95% CI [1.948, 2.104], min–max=1.4–2.5, skew=-0.1295, kurtosis=-0.6023

### A2 — compare
- Data use: columns=['petal_length', 'species'], complete_rows=150, excluded_from_analysis=0
- Design / method: independent / Welch ANOVA
- n used: 150
- Group setosa: n=50, mean=1.462, SD=0.1737, median=1.5, 95% CI [1.413, 1.511]
- Group versicolor: n=50, mean=4.26, SD=0.4699, median=4.35, 95% CI [4.126, 4.394]
- Group virginica: n=50, mean=5.552, SD=0.5519, median=5.55, 95% CI [5.395, 5.709]
- Test statistic: 1828; df=2, df2=78.07; p=2.693e-66
- Effect size: eta squared (descriptive) = 0.9414 (95% CI 0.9291 to 0.9557; very large)
- Interpretation: The omnibus test indicates differences among groups (p=2.69e-66); eta squared (descriptive)=0.9414 (very large). Inspect the adjusted pairwise comparisons for where the differences lie; this is not proof of a causal mechanism.
- Assumptions:
  - normality group_1: Shapiro-Wilk, p=0.05481; met=True
  - normality group_2: Shapiro-Wilk, p=0.1585; met=True
  - normality group_3: Shapiro-Wilk, p=0.1098; met=True
  - variance_homogeneity : Levene (median/Brown-Forsythe), p=3.129e-08; met=False
- Post-hoc comparisons (raw and adjusted p):
  - setosa vs versicolor: Welch independent-samples t-test, p_raw=9.934e-46, p_adj=1.987e-45, Hedges' g=-7.838 (95% CI -9.833 to -6.664); estimate=-2.798 (95% CI -2.94 to -2.656)
  - setosa vs virginica: Welch independent-samples t-test, p_raw=9.270e-50, p_adj=2.781e-49, Hedges' g=-9.921 (95% CI -11.98 to -8.71); estimate=-4.09 (95% CI -4.254 to -3.926)
  - versicolor vs virginica: Welch independent-samples t-test, p_raw=4.900e-22, p_adj=4.900e-22, Hedges' g=-2.501 (95% CI -2.955 to -2.154); estimate=-1.292 (95% CI -1.495 to -1.089)
- Figure: figures/A2.svg (compare distributions and group summaries)

## Analyst notes
- All four Iris measurements are reported in centimeters. Effect sizes are dimensionless; p-values quantify sampling evidence, not practical importance.

## Uncertainty and limitations
- **duplicate_rows**: Exact duplicate rows were flagged; they were not removed unless the plan declared a key and drop action.
- **outliers_flagged**: Potential outliers were flagged; they remain in the analysis unless explicitly excluded by the plan.
- **assumption_not_met**: variance_homogeneity : p=3.129e-08; Levene (median/Brown-Forsythe).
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
- [x] file:descriptive_statistics: descriptive_statistics.csv
- [x] contract_files: result.json, report.md, analysis_results.csv, assumption_checks.csv, cleaned_data.csv, verification.json

All reported numbers are generated from the same plan/run; see `analysis_results.csv`, `descriptive_statistics.csv`, `assumption_checks.csv`, `coefficients.csv` and `result.json`.
