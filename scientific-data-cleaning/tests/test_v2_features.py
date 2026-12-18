#!/usr/bin/env python3
"""Self-contained regression tests for v2.0.0 features.

Run with:
    python3 -B tests/test_v2_features.py

Covers: free-text workorder interpretation (row-wise unit column, canonical
unit, dedupe, QC, missing semantics), cross-table concat + join alignment,
SQLite input, and published-table title/blank/footnote layout recovery.
All data is synthetic; no official hidden case is used.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import sqlite3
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


def write(path: Path, content, *, binary: bool = False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(content)
    else:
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
        write(inp / fn, content, binary=isinstance(content, (bytes, bytearray)))
    write_json(inp / "case.json", case)
    work.mkdir(parents=True, exist_ok=True)
    return inp / "case.json", work, out


def run_auto(tmp: Path, name: str, files: dict, case: dict):
    case_path, work, out = make_case(tmp, name, files, case)
    proc = run_engine("auto", "--case", case_path, "--out", out, "--work", work)
    check(proc.returncode == 0, f"{name}: auto exit=0" + (f" ({proc.stderr[-300:]})" if proc.returncode else ""))
    return read_json(out / "result.json"), out, work


def main():
    with tempfile.TemporaryDirectory(prefix="science-clean-v2-") as td:
        tmp = Path(td)

        # 1. Free-text workorder: row-wise units, canonical unit, dedupe, QC,
        #    semantic missing codes (ND vs -999).
        case1 = {
            "case_id": "V2-WO-1",
            "resources": ["raw.csv", "dictionary.csv", "workorder.md"],
            "data_dictionary": "dictionary.csv",
            "workorder": "workorder.md",
            "output_contract": {
                "required_files": ["cleaned.csv", "result.json"],
                "required_fields": ["case_id", "status", "summary"],
            },
        }
        files1 = {
            "raw.csv": (
                "sample_id,analyte,value,unit,date\n"
                "S1,Glucose,5.20,mg/L,2024-01-02\n"
                "S1,Glucose,5.20,µg/mL,2024-01-02\n"
                "S2,Glucose,ND,mg/L,2024-01-03\n"
                "S3,Glucose,-999,mg/L,2024-01-04\n"
                "S4,Glucose,250,mg/L,2024-01-05\n"
            ),
            "dictionary.csv": (
                "field,source_column,type,unit,missing_codes,min,max,key\n"
                "sample_id,sample_id,string,,,,,true\n"
                "analyte,analyte,string,,,,,\n"
                "value,value,number,mg/L,NA;ND;-999,0,200,\n"
                "unit,unit,unit,,,,,\n"
                "date,date,date,,,,,\n"
            ),
            "workorder.md": (
                "# Workorder\n"
                "1. Treat blank, ND, -999 as missing; do not impute.\n"
                "2. Convert µg/mL to mg/L and report a canonical unit column.\n"
                "3. Deduplicate by sample_id+analyte+canonical unit+date, keeping first.\n"
                "4. Flag values outside 0-200 mg/L and robust outliers; never delete them.\n"
                "5. Report missing, invalid, duplicate and conversion counts.\n"
            ),
        }
        result1, out1, _ = run_auto(tmp, "workorder", files1, case1)
        check(result1["status"] == "completed", "workorder: completed status")
        check((result1["summary"]["rows_in"], result1["summary"]["rows_out"]) == (5, 4), "workorder: 5 -> 4 rows")
        dkey1 = result1["duplicates"]["key"]
        check(dkey1[:2] == ["sample_id", "analyte"] and dkey1[-1] == "date" and any("unit" in k for k in dkey1), "workorder: canonical-unit dedupe key")
        check(result1["quality"]["missing_by_reason"].get("not_detected") == 1, "workorder: ND -> not_detected")
        check(result1["quality"]["missing_by_reason"].get("sentinel_suspect") == 1, "workorder: -999 -> sentinel_suspect")
        check(result1["summary"]["qc_flagged_cells"] == 1, "workorder: QC violation flagged")
        header1 = (out1 / "cleaned.csv").read_text(encoding="utf-8-sig").splitlines()[0].split(",")
        check("unit" in header1 and "unit_original" not in header1, "workorder: canonical unit column added")
        rows1 = list(csv.DictReader((out1 / "cleaned.csv").open("r", encoding="utf-8-sig", newline="")))
        check(any(r["sample_id"] == "S1" and r["value"] == "5.20" and r["unit"] == "mg/L" for r in rows1), "workorder: row-wise conversion preserved")
        check(result1["workorder_interpretation"]["duplicates"]["action"] == "drop", "workorder: dedupe action recorded")

        # 2. Cross-table alignment: concat two measurement tables, then left-join
        #    a site lookup by sample_id; dedupe after merge.
        case2 = {
            "case_id": "V2-MULTI-1",
            "resources": ["m1.csv", "m2.csv", "sites.csv", "dictionary.csv", "workorder.md"],
            "data_dictionary": "dictionary.csv",
            "workorder": "workorder.md",
            "output_contract": {"required_files": ["cleaned.csv", "result.json"], "required_fields": ["case_id", "status", "summary"]},
        }
        files2 = {
            "m1.csv": "sample_id,date,value,unit\nS1,2024-01-02,5.2,mg/L\nS2,2024-01-03,ND,mg/L\n",
            "m2.csv": "sample_id,date,value,unit\nS2,2024-01-03,ND,mg/L\nS3,2024-01-04,7.1,mg/L\n",
            "sites.csv": "sample_id,site\nS1,North\nS2,South\nS3,East\n",
            "dictionary.csv": (
                "field,source_column,type,unit,key\n"
                "sample_id,sample_id,string,,true\n"
                "date,date,date,,\n"
                "value,value,number,mg/L,\n"
                "unit,unit,unit,,\n"
                "site,site,string,,\n"
            ),
            "workorder.md": (
                "# Workorder\n"
                "1. Combine m1.csv and m2.csv across tables, then join sites.csv on sample_id.\n"
                "2. Treat ND as missing; do not impute.\n"
                "3. Deduplicate by sample_id+date, keeping first.\n"
                "4. Flag values outside 0-1000 mg/L.\n"
            ),
        }
        result2, out2, _ = run_auto(tmp, "multi", files2, case2)
        addl = result2.get("table", {}).get("additional_sources") or []
        modes = {a["id"]: a["mode"] for a in addl}
        check(modes.get("m2") == "concat", "multi: m2 concatenated")
        check(modes.get("sites") == "join", "multi: sites joined")
        check((result2["summary"]["rows_in"], result2["summary"]["rows_out"]) == (4, 3), "multi: concat + dedupe -> 3 rows")
        header2 = (out2 / "cleaned.csv").read_text(encoding="utf-8-sig").splitlines()[0].split(",")
        check("_source_table" in header2, "multi: _source_table provenance column")
        check("site" in header2, "multi: joined site column present")
        rows2 = list(csv.DictReader((out2 / "cleaned.csv").open("r", encoding="utf-8-sig", newline="")))
        check(any(r["sample_id"] == "S3" and r["site"] == "East" for r in rows2), "multi: joined site value aligned")
        check(result2["sources"]["merged_from"] == ["m1", "m2", "sites"], "multi: merged_from recorded")

        # 3. SQLite input.
        sql_dir = tmp / "sqlite"
        (sql_dir / "input").mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(sql_dir / "input" / "data.sqlite")
        con.execute("CREATE TABLE measurements (sample_id TEXT, date TEXT, value REAL)")
        con.executemany("INSERT INTO measurements VALUES (?,?,?)", [("S1", "2024-01-01", 5.2), ("S2", "2024-01-02", None)])
        con.commit()
        con.close()
        case3 = {
            "case_id": "V2-SQL-1",
            "resources": ["data.sqlite"],
            "data_dictionary": [
                {"name": "sample_id", "type": "string", "key": True},
                {"name": "date", "type": "date"},
                {"name": "value", "type": "number", "min": "0", "max": "100"},
            ],
            "workorder": "Flag values outside 0-100; do not impute.",
            "output_contract": {"required_files": ["cleaned.csv", "result.json"], "required_fields": ["case_id", "status", "summary"]},
        }
        write_json(sql_dir / "input" / "case.json", case3)
        proc = run_engine("auto", "--case", sql_dir / "input" / "case.json", "--out", sql_dir / "out", "--work", sql_dir / "work")
        check(proc.returncode == 0, "sqlite: auto exit=0")
        res3 = read_json(sql_dir / "out" / "result.json")
        check(res3["table"]["format"] == "sqlite" and res3["summary"]["rows_in"] == 2, "sqlite: 2 rows read from DB")

        # 4. Layout recovery: title row, blank row, repeated header, footnote rows.
        case4 = {
            "case_id": "V2-LAYOUT-1",
            "resources": ["raw.csv"],
            "data_dictionary": [
                {"name": "sample_id", "type": "string", "key": True},
                {"name": "value", "type": "number", "min": "0", "max": "100"},
            ],
            "workorder": "Deduplicate by sample_id, keeping first. Treat ND as missing.",
            "output_contract": {"required_files": ["cleaned.csv", "result.json"], "required_fields": ["case_id", "status", "summary"]},
        }
        files4 = {
            "raw.csv": (
                "Table 1. Test aggregate table\n"
                "\n"
                "sample_id,value\n"
                "S1,5.0\n"
                "S2,ND\n"
                "S1,5.0\n"
                "sample_id,value\n"
                "Note: ND = not detected.\n"
                "Source: synthetic layout test\n"
            )
        }
        result4, _, _ = run_auto(tmp, "layout", files4, case4)
        check((result4["summary"]["rows_in"], result4["summary"]["rows_out"]) == (3, 2), "layout: title/blank/header/footnote handled")
        issue_kinds = {i.get("kind") for i in result4["table"].get("issues", [])}
        check("auto_header_row" in issue_kinds and "skipped_empty_rows" in issue_kinds and "skipped_footnote_rows" in issue_kinds and "skipped_repeated_header_rows" in issue_kinds, "layout: skipped structures recorded")

    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
