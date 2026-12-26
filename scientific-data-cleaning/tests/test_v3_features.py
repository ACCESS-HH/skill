#!/usr/bin/env python3
"""Self-contained regression tests for v3.0.0 features.

Run with:
    python3 -B tests/test_v3_features.py

Covers: per-metric row-level unit/QC rules (workorder + structured rules),
long-table value conversion with metric key, xlsx multi-sheet auto selection,
two-row group/subheader combination, and contract aliases for xlsx/rules.csv.
Synthetic data only; no official hidden case is used.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "science_clean.py"
ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}

passed = 0
failed = 0


def check(condition, message):
    global passed, failed
    if condition:
        passed += 1
        print("PASS", message)
    else:
        failed += 1
        print("FAIL", message)


def run_engine(*args):
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(ENGINE), *map(str, args)],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def write(path: Path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def write_json(path: Path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_case(tmp: Path, name: str, files: dict, case: dict) -> tuple[Path, Path, Path]:
    base = tmp / name
    inp = base / "input"
    work = base / "work"
    out = base / "out"
    for fn, content in files.items():
        write(inp / fn, content)
    write_json(inp / "case.json", case)
    work.mkdir(parents=True, exist_ok=True)
    return inp / "case.json", work, out


def base_case(case_id: str, files: list[str], dictionary: list[dict], *, workorder: str | None = None, **extra):
    case = {
        "case_id": case_id,
        "resources": files,
        "data_dictionary": dictionary,
        "output_contract": {
            "required_files": ["cleaned.csv", "result.json"],
            "required_fields": ["case_id", "status", "summary"],
        },
    }
    if workorder:
        case["workorder"] = workorder
    case.update(extra)
    return case


def test_workorder_metric_rules(tmp: Path):
    files = {
        "raw.csv": "sample_id,metric,value,unit\nS1,PM2.5,400,µg/m3\nS2,PM10,400,µg/m3\nS3,PM2.5,600,µg/m3\nS4,PM10,100,µg/m3\n",
        "wo.md": "For PM2.5 use 0-500 µg/m3. For PM10 use 0-150 µg/m3. Do not impute.\n",
    }
    case = base_case(
        "V3-ROW-WO", ["raw.csv", "wo.md"],
        [
            {"name": "sample_id", "type": "string", "key": True},
            {"name": "metric", "type": "string"},
            {"name": "value", "type": "number", "unit": "µg/m3"},
            {"name": "unit", "type": "unit"},
        ],
        workorder="wo.md",
    )
    cpath, work, out = make_case(tmp, "rowrule_wo", files, case)
    r = run_engine("auto", "--case", cpath, "--out", out, "--work", work)
    check(r.returncode == 0, "rowrule: auto exit=0")
    res = read_json(out / "result.json")
    check(res["status"] == "complete", "rowrule: completed with workorder metric rules")
    check(res["summary"]["qc_flagged_cells"] == 2, "rowrule: PM10 400 and PM2.5 600 flagged (2)")
    rr = res.get("row_rules") or {}
    check(rr.get("selector") == "metric" and "PM2.5" in (rr.get("rules") or {}), "rowrule: row_rules selector/metric recorded")
    audit = list(csv.DictReader((out / "audit.csv").open(encoding="utf-8-sig")))
    flags = {row["record_id"]: row["flags"] for row in audit if row["field"] == "value"}
    check("above_max:150" in flags.get("R00002", "") and flags.get("R00001", "") == "", "rowrule: metric-specific bound applied per row")


def test_structured_metric_rules(tmp: Path):
    files = {
        "raw.csv": "sample_id,metric,value,unit\nS1,PM2.5,500,µg/m3\nS2,PM10,400,µg/m3\n",
    }
    case = base_case(
        "V3-ROW-ST", ["raw.csv"],
        [
            {"name": "sample_id", "type": "string", "key": True},
            {"name": "metric", "type": "string"},
            {"name": "value", "type": "number", "unit": "µg/m3"},
            {"name": "unit", "type": "unit"},
        ],
        unit_rules=[
            {"metric": "PM2.5", "from": "µg/m3", "to": "mg/m3"},
            {"metric": "PM10", "from": "µg/m3", "to": "mg/m3"},
        ],
        qc_rules=[
            {"metric": "PM2.5", "min": 0, "max": 500, "unit": "µg/m3"},
            {"metric": "PM10", "min": 0, "max": 100, "unit": "µg/m3"},
        ],
    )
    cpath, work, out = make_case(tmp, "rowrule_struct", files, case)
    r = run_engine("auto", "--case", cpath, "--out", out, "--work", work)
    check(r.returncode == 0, "structured: auto exit=0")
    res = read_json(out / "result.json")
    check(res["summary"]["converted_cells"] == 2, "structured: per-metric unit conversion applied to both rows")
    check(res["summary"]["qc_flagged_cells"] == 1, "structured: PM10 converted value above converted bound")
    cleaned = list(csv.DictReader((out / "cleaned.csv").open(encoding="utf-8-sig")))
    vals = {row["metric"]: row["value"] for row in cleaned}
    check(vals.get("PM2.5") == "0.5" and vals.get("PM10") == "", "structured: valid metric converted; QC-violating metric blanked by default")


def test_xlsx_multisheet_and_contract(tmp: Path):
    try:
        from openpyxl import Workbook  # type: ignore
    except Exception:
        print("SKIP xlsx tests (openpyxl unavailable)")
        return
    base = tmp / "xlsx_case"
    inp = base / "input"
    inp.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Notes"
    ws["A1"] = "This is a cover sheet"
    ws["A2"] = "See Data sheet"
    ws2 = wb.create_sheet("Data")
    ws2.append(["sample_id", "PM2.5", "", "PM10", ""])
    ws2.append(["", "µg/m3", "qc_flag", "µg/m3", "qc_flag"])
    ws2.append(["S1", 400, "", 400, ""])
    ws2.append(["S2", 600, "", 100, ""])
    ws2.append(["S3", 300, "", 200, ""])
    wb.save(inp / "table.xlsx")
    write(inp / "wo.md", "For PM2.5 use 0-500 µg/m3. For PM10 use 0-150 µg/m3.\n")
    case = {
        "case_id": "V3-XLSX",
        "resources": ["table.xlsx", "wo.md"],
        "workorder": "wo.md",
        "data_dictionary": [
            {"name": "sample_id", "type": "string", "key": True},
            {"name": "PM2.5", "type": "number", "unit": "µg/m3"},
            {"name": "qc_flag", "type": "string"},
            {"name": "PM10", "type": "number", "unit": "µg/m3"},
        ],
        "output_contract": {
            "required_files": ["cleaned.csv", "cleaned.xlsx", "rules.csv", "result.json"],
            "required_fields": ["case_id", "status", "summary"],
        },
    }
    write_json(inp / "case.json", case)
    work = base / "work"
    out = base / "out"
    work.mkdir(parents=True, exist_ok=True)
    r = run_engine("auto", "--case", inp / "case.json", "--out", out, "--work", work)
    check(r.returncode == 0, "xlsx: auto exit=0")
    res = read_json(out / "result.json")
    check(res["status"] == "complete", "xlsx: completed after combined header + per-field QC")
    check(res["table"].get("sheet") == "Data", "xlsx: auto-selected data sheet (not Notes)")
    check(res["summary"]["rows_in"] == 3, "xlsx: two header rows combined (3 data rows)")
    names = [f.get("field") for f in res["quality"]["per_field"]]
    check(any("PM2.5" in str(n) and "µg/m3" in str(n) for n in names), "xlsx: grouped header labels combined")
    check(res["summary"]["qc_flagged_cells"] == 3, "xlsx: PM2.5 600 + PM10 400/200 flagged")
    check((out / "cleaned.xlsx").exists() and (out / "rules.csv").exists(), "xlsx: contract xlsx/rules aliases materialized")
    aliases = {a["requested"] for a in (res.get("contract_file_aliases") or [])}
    check({"cleaned.xlsx", "rules.csv"} <= aliases, "xlsx: aliases recorded")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="science-clean-v3-"))
    try:
        test_workorder_metric_rules(tmp)
        test_structured_metric_rules(tmp)
        test_xlsx_multisheet_and_contract(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
