#!/usr/bin/env python3
"""Reproducible local self-test for the scientific data-cleaning Skill.

No network or official hidden data is used.  Every fixture is synthetic and
created in a temporary directory.  Run from anywhere:

    python3 -B tests/selftest.py

The test covers the failure modes that matter for the benchmark: example-file
selection, inline dictionaries, structured unit/QC rules, true zero vs missing
vs U+2212 sentinel, correct unit conversion, contract files/fields, BOM-less
UTF-16, mojibake headers, numeric LOD, and the packaged example.
"""
from __future__ import annotations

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


def write(path: Path, content, *, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(content if isinstance(content, (bytes, bytearray)) else content.encode("utf-8"))
    else:
        path.write_text(content, encoding="utf-8", newline="\n")


def write_json(path: Path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2))


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def run_case(tmp: Path, name: str, files: dict, case: dict, draft: bool = True):
    input_dir = tmp / name / "input"
    work = tmp / name / "work"
    out = tmp / name / "out"
    work.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        write(input_dir / filename, content, binary=isinstance(content, (bytes, bytearray)))
    write_json(input_dir / "case.json", case)
    plan_path = work / "plan.json"
    if draft:
        proc = run_engine("draft-plan", "--case", input_dir / "case.json", "--work", work, "--out", plan_path)
        check(proc.returncode == 0, f"{name}: draft-plan ok")
    proc = run_engine("apply", "--case", input_dir / "case.json", "--plan", plan_path, "--out", out, "--work", work)
    check(proc.returncode == 0, f"{name}: apply ok")
    result = load_json(out / "result.json")
    check(result.get("verification", {}).get("passed") is True, f"{name}: verification passed")
    plan = load_json(plan_path)
    return plan, result, input_dir, out


def main():
    # Import only after setting -B in the launcher; also avoids writing bytecode
    # if someone runs this without -B.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "scripts"))
    import science_clean as sc  # noqa: E402

    table = sc.load_unit_table_for_script()
    def factor(f, t):
        hit = sc.lookup_unit_conversion(f, t, table)
        return hit and hit.get("factor")

    check(factor("µg/mL", "mg/L") == "1", "unit table: µg/mL -> mg/L = 1")
    check(factor("ug/ml", "mg/L") == "1", "unit table: ug/ml alias -> mg/L = 1")
    check(factor("µg/L", "mg/L") == "0.001", "unit table: µg/L -> mg/L = 0.001")
    check(factor("mg/dL", "µg/mL") == "10", "unit table: mg/dL -> µg/mL = 10")
    check(factor("mM", "mol/L") == "0.001", "unit table: mM -> mol/L = 0.001")
    check(factor("°C", "K") == "1", "unit table: °C -> K factor = 1")
    check(sc.lookup_unit_conversion("°C", "K", table)["offset"] == "273.15", "unit table: °C -> K offset")

    minus = "\u2212"
    with tempfile.TemporaryDirectory(prefix="science-clean-selftest-") as td:
        tmp = Path(td)

        # 1. interface-example must not be selected over an inline real table.
        plan, result, _, out = run_case(
            tmp,
            "interface_collision",
            {"interface-example.csv": "sample_id;value\nEX1;1.1\nEX2;2.2\n"},
            {
                "case_id": "TEST-INTERFACE-COLLISION",
                "resources": ["interface-example.csv"],
                "data_dictionary": [
                    {"name": "sample_id", "type": "string", "required": True},
                    {"name": "value", "type": "number", "min": "0", "max": "100"},
                ],
                "published_table": [
                    {"sample_id": "A1", "value": "11.5"},
                    {"sample_id": "A2", "value": "12.5"},
                    {"sample_id": "A3", "value": "ND"},
                ],
                "output_contract": {
                    "required_files": ["cleaned.csv", "result.json"],
                    "required_fields": ["case_id", "status", "summary", "cleaned_rows"],
                },
            },
        )
        check(plan["source"] == {"kind": "case_json", "json_path": "published_table", "format": "json"}, "collision: real inline table selected")
        check(result["summary"]["missing_cells"] == 1, "collision: ND is missing")
        check(result.get("cleaned_rows") == 3, "collision: contract scalar alias")

        # 2. Structured unit/QC rules from case.json, U+2212 sentinel, true zero.
        rules_case = {
            "case_id": "TEST-RULES-001",
            "resources": ["interface-example.csv", "raw_table.csv", "workorder.md"],
            "workorder": "Treat ND and -999 as missing without imputation; convert value to mg/L; apply QC; do not drop duplicates unless explicitly requested.",
            "unit_rules": {"value": {"from": "µg/mL", "to": "mg/L", "factor": "1"}},
            "qc_rules": [
                {"metric": "value", "min": "0", "max": "200", "on_violation": "flag"},
                {"metric": "pH", "min": "0", "max": "14", "on_violation": "keep"},
            ],
            "output_contract": {"required_fields": ["case_id", "status", "summary", "cleaned_rows"]},
        }
        rules_files = {
            "raw_table.csv": "sample_id;value;pH;date\nA;100;7.1;2020-01-01\nA;100;7.1;2020-01-01\nB;ND;6.5;2020-01-02\nC;0;15.5;2020-01-03\nD;" + minus + "999;7.0;2020-01-04\n",
            "interface-example.csv": "sample_id;value;pH;date\nEX;1;1;2021-01-01\n",
            "workorder.md": "Synthetic workorder; no imputation.",
        }
        plan, result, _, out = run_case(tmp, "structured_rules", rules_files, rules_case)
        check([c["name"] for c in plan["columns"]] == ["sample_id", "value", "pH", "date"], "rules: output columns keep source order")
        value_col = next(c for c in plan["columns"] if c["name"] == "value")
        check(value_col["unit"].get("from") == "µg/mL" and value_col["unit"].get("factor") == "1", "rules: unit rule ingested with correct factor")
        check(result["summary"]["missing_cells"] == 2, "rules: ND and U+2212 sentinel missing")
        check(result["quality"]["missing_by_reason"].get("sentinel_suspect") == 1, "rules: U+2212 sentinel reason")
        check(result["summary"]["qc_flagged_cells"] == 1, "rules: QC rule flag count")
        check(result["summary"]["converted_cells"] == 3, "rules: conversion count")
        cleaned = (out / "cleaned.csv").read_text(encoding="utf-8")
        check("A,100,7.1" in cleaned, "rules: 100 µg/mL -> 100 mg/L")
        check("C,0,15.5" in cleaned, "rules: true zero preserved")

        # 3. External rule files.
        files3 = {
            "raw.csv": "sample_id;value;pH\nA;100;7.1\nB;50;15.5\n",
            "unit_rules.json": json.dumps({"unit_rules": {"value": {"to": "mg/L", "factor": "1"}}}),
            "qc_rules.csv": "metric;min;max;on_violation\nvalue;0;200;flag\npH;0;14;flag\n",
        }
        case3 = {
            "case_id": "TEST-RULEFILES-001",
            "resources": ["raw.csv", "unit_rules.json", "qc_rules.csv"],
            "data_dictionary": [
                {"name": "sample_id", "type": "string"},
                {"name": "value", "type": "number", "unit": "µg/mL"},
                {"name": "pH", "type": "number"},
            ],
            "output_contract": {"required_fields": ["case_id", "status", "summary"]},
        }
        plan, result, _, _ = run_case(tmp, "external_rules", files3, case3)
        value_col = next(c for c in plan["columns"] if c["name"] == "value")
        check(value_col["unit"].get("from") == "µg/mL" and value_col["unit"].get("to") == "mg/L", "rule files: unit rule loaded")
        check(result["summary"]["converted_cells"] == 2, "rule files: conversions applied")
        check(result["summary"]["qc_flagged_cells"] == 1, "rule files: QC rule loaded")

        # 4. Nested contract schema, fields that are filled later, and aliases.
        case4 = {
            "case_id": "TEST-CONTRACT-001",
            "resources": ["raw.csv"],
            "data_dictionary": [
                {"name": "sample_id", "type": "string", "required": True},
                {"name": "value", "type": "number", "min": "0", "max": "100"},
            ],
            "output_contract": {
                "required_files": ["cleaned.csv", "cleaned_data.csv", "quality_report.md", "data_quality_report.md", "result.json"],
                "required_fields": ["case_id", "status", "summary", "cleaned_rows", "verification", "uncertainties", "cleaned_table_path", "output_files"],
                "result_schema": {
                    "type": "object",
                    "properties": {
                        "case_id": {"type": "string"},
                        "status": {"type": "string"},
                        "summary": {"type": "object", "properties": {"rows_out": {"type": "integer"}}, "required": ["rows_out"]},
                    },
                    "required": ["case_id", "status", "summary"],
                },
                "files": {"quality_summary": {"path": "summary_quality.json"}},
            },
        }
        plan, result, _, _ = run_case(tmp, "contract", {"raw.csv": "sample_id;value\nA;1.0\nB;2.0\nC;ND\n"}, case4)
        check(result["status"] == "completed", "contract: status completed")
        check(result.get("contract_gaps") is None, "contract: nested schema did not create top-level false gaps")
        requested = {a["requested"] for a in result.get("contract_file_aliases", [])}
        check("cleaned_data.csv" in requested and "summary_quality.json" in requested, "contract: file aliases materialized")
        check(result.get("output_files") and "cleaned.csv" in result["output_files"], "contract: output_files alias")

        # 5. Numeric LOD from the dictionary, and unit conversion before LOD.
        case5 = {
            "case_id": "TEST-LOD",
            "data_dictionary": [
                {"name": "sample_id", "type": "string"},
                {"name": "value", "type": "number", "unit": "µg/mL", "target_unit": "mg/L", "lod": "1.0"},
            ],
            "output_contract": {"required_fields": ["case_id", "status", "summary"]},
        }
        plan, result, _, _ = run_case(tmp, "lod", {"raw.csv": "sample_id;value\nA;100\nB;2000\nC;0\nD;ND\n"}, case5)
        value_col = next(c for c in plan["columns"] if c["name"] == "value")
        check(value_col.get("lod") == "1.0", "LOD: dictionary lod reaches plan")
        check(result["quality"]["missing_by_reason"].get("below_lod") == 1, "LOD: zero below LOD classified")
        check(result["quality"]["missing_by_reason"].get("not_detected") == 1, "LOD: ND stays not_detected")

        # 6. BOM-less UTF-16.
        raw16 = "sample_id;value\nA;1.5\nB;2.5\n".encode("utf-16-le")
        case6 = {
            "case_id": "TEST-UTF16",
            "data_dictionary": [{"name": "sample_id", "type": "string"}, {"name": "value", "type": "number"}],
            "output_contract": {"required_fields": ["case_id", "status", "summary"]},
        }
        plan, result, _, _ = run_case(tmp, "utf16", {"raw.csv": raw16}, case6)
        check(result["table"]["encoding"] == "utf-16-le", "UTF-16: BOM-less file decoded")
        check(result["summary"]["rows_in"] == 2, "UTF-16: rows read")

        # 7. Mojibake headers are repaired and recorded, while dictionary matching works.
        case7 = {
            "case_id": "TEST-HEADER",
            "resources": ["raw.csv"],
            "data_dictionary": [{"name": "Série", "type": "string"}, {"name": "Value (µg/mL)", "type": "number"}],
            "output_contract": {"required_fields": ["case_id", "status", "summary"]},
        }
        plan, result, _, _ = run_case(tmp, "header", {"raw.csv": "SÃ©rie;Value (Âµg/mL)\nA;1.0\nB;2.0\n"}, case7)
        check("Série" in [c["name"] for c in plan["columns"]], "header: repaired header matches dictionary")
        check(any(i.get("kind") == "repaired_header_encoding" for i in result["table"].get("issues", [])), "header: repair recorded")

    # 8. Packaged synthetic example (manual plan) and auto fallback.
    example = ROOT / "examples"
    with tempfile.TemporaryDirectory(prefix="science-clean-example-") as td:
        tmp = Path(td)
        out = tmp / "manual_out"
        work = tmp / "manual_work"
        work.mkdir()
        proc = run_engine("apply", "--case", example / "case.json", "--plan", example / "plan.json", "--out", out, "--work", work)
        check(proc.returncode == 0, "example manual: apply ok")
        result = load_json(out / "result.json")
        check(result["verification"]["passed"] is True, "example manual: verification passed")
        check((result["summary"]["rows_in"], result["summary"]["rows_out"], result["summary"]["fields"]) == (11, 10, 7), "example manual: 11 -> 10 rows / 7 fields")
        check(result["summary"]["rows_excluded"] == 1, "example manual: duplicate removed")
        check(result["summary"]["converted_cells"] == 1, "example manual: unit conversion count")
        check(result["summary"]["missing_cells"] == 3 and result["summary"]["invalid_cells"] == 1, "example manual: missing/invalid counts")
        check(result["summary"]["qc_flagged_cells"] == 1 and result["summary"]["outlier_flagged_cells"] == 2, "example manual: QC/outlier counts")
        check("5.20" in (out / "cleaned.csv").read_text(encoding="utf-8"), "example manual: correct 5.20 value")

        auto_out = tmp / "auto_out"
        auto_work = tmp / "auto_work"
        auto_work.mkdir()
        proc = run_engine("auto", "--case", example / "case.json", "--out", auto_out, "--work", auto_work)
        check(proc.returncode == 0, "example auto: exit ok")
        auto_result = load_json(auto_out / "result.json")
        check(auto_result["status"] == "completed" and auto_result["verification"]["passed"] is True, "example auto: workorder interpreted + verification")
        check((auto_result["summary"]["rows_in"], auto_result["summary"]["rows_out"], auto_result["summary"]["fields"]) == (11, 10, 7), "example auto: 11 -> 10 rows / 7 fields")
        check(auto_result["summary"]["converted_cells"] == 1, "example auto: row-wise unit conversion count")
        check(auto_result["quality"]["missing_by_reason"].get("not_detected") == 1 and auto_result["quality"]["missing_by_reason"].get("sentinel_suspect") == 1, "example auto: semantic missing reasons preserved")
        check(auto_result["duplicates"]["key"] == ["sample_id", "analyte", "unit", "date"], "example auto: canonical workorder dedupe key")
        auto_header = (auto_out / "cleaned.csv").read_text(encoding="utf-8-sig").splitlines()[0].split(",")
        check("unit" in auto_header, "example auto: canonical unit column added")

    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
