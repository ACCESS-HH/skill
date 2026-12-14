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
