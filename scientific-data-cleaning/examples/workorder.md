# Cleaning workorder (synthetic example)

1. Preserve all source values in an audit trail.
2. Treat blank, ND, sentinel -999 as missing; do not impute.
3. Convert µg/mL to mg/L (correct SI factor: 1 µg/mL = 1 mg/L) and report a canonical unit column.
4. Deduplicate by normalized sample_id+analyte+canonical unit+date, keeping the first source-order record.
5. Flag values outside 0-200 mg/L and robust outliers; never delete them automatically.
6. Report missing, invalid, duplicate and conversion counts.
