# Figure report — EXAMPLE-IRIS-VIZ-001

Status: **completed**

## Data and preparation

- Input rows: 150
- Rows after declared preparation: 150
- Exact duplicate rows flagged: 2
- Outlier flags by column: {'sepal_length': 0, 'sepal_width': 4, 'petal_length': 0, 'petal_width': 0}
- Missing/invalid values are retained in the data-quality audit; each panel uses complete cases for its required variables and records excluded rows. **No values were imputed.**

## Figures

### Figure1 — Iris morphology across three species
- Status: completed; theme: report; font: DejaVu Sans
- Size: {'width': 160.0, 'height': 140.0} mm; dpi: 300; formats: {'svg': 'figures/Figure1.svg'}
- Chart selection: A 2×2 multi-panel layout answers four complementary questions: group distribution (box), continuous association (scatter with group-specific OLS fits), univariate shape (overlaid histograms), and multivariate association (correlation heatmap). Box plots are preferred over bars for a continuous outcome with non-constant variance; the heatmap is preferable to a pie or table for pairwise correlation structure.
- Accessibility: categories=3, redundant={'markers_or_shapes': True, 'hatches_or_patterns': True}, min_gray=0.01115, min_CVD_deltaE=16.05; checks=[('grayscale_redundancy', True), ('colorvision_redundancy', True)]
- Panel A (box): n_used=150, n_excluded=0, status=completed
  - Statistics: {'descriptive': 3, 'test': 1}
- Panel B (scatter): n_used=150, n_excluded=0, status=completed
  - Statistics: {'sample': 1, 'regression': 3}
- Panel C (histogram): n_used=150, n_excluded=0, status=completed
  - Statistics: {'distribution': 3}
- Panel D (corr_heatmap): n_used=150, n_excluded=0, status=completed
  - Statistics: {'correlation_matrix': 1}
- Caption: Figure 1. Iris morphology across three species. A: Box plots show Petal length (cm) by Species; boxes mark the median and interquartile range (IQR), whiskers extend to 1.5×IQR, and individual observations are overlaid. Group sample sizes: setosa n=50, versicolor n=50, virginica n=50. Statistical test: Welch ANOVA, p<0.0001. Pairwise comparisons are shown with brackets; p-values are adjusted with Holm correction. Significance markers: * p<0.05, ** p<0.01, *** p<0.001, ns p≥0.05. Panel complete-case n=150; no rows excluded for missing required values. B: Scatter plot of Petal length (cm) against Sepal length (cm); each point is one observation. Colour and marker shape encode Species. Panel complete-case n=150; no rows excluded for missing required values. C: Histograms show the distribution of Petal width (cm) by Species. The y-axis shows counts. All series use shared bin edges. Panel complete-case n=150; no rows excluded for missing required values. D: Heatmap of Pearson correlations among sepal_length, sepal_width, petal_length, petal_width; the colour scale runs from −1 to 1. Cells are annotated with correlation coefficients. Complete-case n=150. Panel complete-case n=150; no rows excluded for missing required values. Data source: iris.csv. Exact duplicate rows in the loaded input table were flagged (2); no rows were removed unless explicitly declared in the plan. Potential outliers were flagged by the declared rule and retained unless explicitly removed. Error bars are defined in each panel description; statistical annotations, when present, are described above. No values were imputed.

## Captions

**Figure1** — Figure 1. Iris morphology across three species. A: Box plots show Petal length (cm) by Species; boxes mark the median and interquartile range (IQR), whiskers extend to 1.5×IQR, and individual observations are overlaid. Group sample sizes: setosa n=50, versicolor n=50, virginica n=50. Statistical test: Welch ANOVA, p<0.0001. Pairwise comparisons are shown with brackets; p-values are adjusted with Holm correction. Significance markers: * p<0.05, ** p<0.01, *** p<0.001, ns p≥0.05. Panel complete-case n=150; no rows excluded for missing required values. B: Scatter plot of Petal length (cm) against Sepal length (cm); each point is one observation. Colour and marker shape encode Species. Panel complete-case n=150; no rows excluded for missing required values. C: Histograms show the distribution of Petal width (cm) by Species. The y-axis shows counts. All series use shared bin edges. Panel complete-case n=150; no rows excluded for missing required values. D: Heatmap of Pearson correlations among sepal_length, sepal_width, petal_length, petal_width; the colour scale runs from −1 to 1. Cells are annotated with correlation coefficients. Complete-case n=150. Panel complete-case n=150; no rows excluded for missing required values. Data source: iris.csv. Exact duplicate rows in the loaded input table were flagged (2); no rows were removed unless explicitly declared in the plan. Potential outliers were flagged by the declared rule and retained unless explicitly removed. Error bars are defined in each panel description; statistical annotations, when present, are described above. No values were imputed.

## Verification checks

- [x] case_id: EXAMPLE-IRIS-VIZ-001
- [x] figures_present: 1 figures
- [x] figures_completed: completed=1/1
- [x] panels_completed: completed=4/4
- [x] figure_files:Figure1: formats=['svg']; files=['svg']; missing_formats=[]; missing_files=[]
- [x] svg_header:Figure1: SVG XML header
- [x] figure_data:Figure1: figure_data/Figure1.csv
- [x] caption:Figure1: 1614 chars
- [x] axis_labels:Figure1: x/y labels present
- [x] p_values:Figure1: all reported p-values in [0,1]
- [x] accessibility:Figure1:grayscale_redundancy: min luminance difference=0.011151261426000758; redundant=True
- [x] accessibility:Figure1:colorvision_redundancy: min simulated CVD ΔE=16.053458794788227; redundant=True
- [x] file:captions.md: captions.md
- [x] file:figure_plan.json: figure_plan.json
- [x] file:data_quality.json: data_quality.json
- [x] file:source_snapshot.csv: source_snapshot.csv
- [x] file:cleaned_data.csv: cleaned_data.csv
- [x] file:code/reproduce.py: code/reproduce.py
- [x] file:code/figure_forge.py: code/figure_forge.py
- [x] file:code/stat_core.py: code/stat_core.py
- [x] file:code/figure_plan_portable.json: code/figure_plan_portable.json
- [x] contract_fields: all required result fields present
- [x] contract_files: required files available (late result/verification/report expected)

## Reproducibility and sources

- Code: ['code/figure_forge.py', 'code/stat_core.py', 'code/reproduce.py', 'code/figure_plan_portable.json']
- Source snapshot: source_snapshot.csv; cleaned table: cleaned_data.csv
- Figure data: ['figure_data/Figure1.csv']
- Output contract: {'required_files': ['result.json', 'report.md', 'captions.md', 'verification.json'], 'required_fields': ['case_id', 'status', 'summary', 'figures', 'captions', 'code', 'data_quality', 'verification']}

- Uncertainty **duplicate_rows**: Exact duplicate rows were flagged; they were retained unless the plan declared a drop key/action.
- Uncertainty **outliers_flagged**: Potential outliers were flagged by the declared rule and retained unless the plan declared exclusion/winsorization.
- No missing/invalid values were imputed; each panel uses complete cases for its required variables.
- Potential outliers and duplicate records were flagged by the declared rules; they were not removed unless explicitly declared in the plan.
- Significance annotations are based on the selected tests and their assumptions; they are not proof of causation or practical importance.
- This Skill focuses on static, publication-oriented figures; it does not replace experimental design, causal inference, or a full statistical analysis.

