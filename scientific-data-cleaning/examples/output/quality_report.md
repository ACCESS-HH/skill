# Data quality report — SYNTHETIC-001

Status: **completed**  
Generated: 2026-12-15T03:34:25Z  
Tool: science_clean.py v1.1.0

## Overview
- Input rows: 11
- Output rows (clean table): 10
- Excluded rows: 1 (duplicate policy: drop)
- Fields: 7
- Missing cells: 3
- Invalid cells: 1
- QC flagged cells: 1
- Statistical outlier candidates: 2

## Field-level profile

| field | type | total | valid | missing | invalid | QC blank | QC flagged | outliers | converted | mapped |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| sample_id | string | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| analyte | string | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| value_mg_L | number | 11 | 7 | 3 | 1 | 0 | 1 | 2 | 1 | 0 |
| unit | string | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| unit_original | unit | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| date | date | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| note | string | 11 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Missing-reason counts: empty=1, not_detected=1, sentinel_suspect=1

## Assumptions and uncertainties

- **sentinel_suspect_missing** (count=1): Tokens such as -999 were classified as missing by the default sentinel rule and retained in audit; confirm against the workorder.
- **invalid_source_values** (count=1): Values that could not be parsed/validated were blanked in the clean table and preserved in audit.
- **qc_rule_violations** (count=1): Values outside declared QC bounds/sets were flagged (some policies may blank or cap them).
- **outlier_screen_flags** (count=2): Statistical outlier screening flagged candidates; they were not dropped or altered.

## Table integrity

- encoding: utf-8
- delimiter: ;
- format: csv
- n_columns: 6

## Verification

- [x] rows_balance: 11 == 10 + 1
- [x] status_balance: status sum ok=True
- [x] field_status_balance: sample_id:True; analyte:True; value_mg_L:True; unit:True; unit_original:True; date:True; note:True
- [x] no_imputation: source values are preserved in audit.csv and raw_snapshot.csv
- [x] clean_table_rows: file rows=10, expected=10, header_cols=10
- [x] artifact_files_exist: all present
- [x] audit_row_count: 77 rows vs expected 77
- [x] change_log_rows: 23 change rows
- [x] contract_fields: none

Original values and per-cell decisions are in `audit.csv`; the raw row snapshot is `raw_snapshot.csv`. The machine-readable quality report is `quality_report.json`.
