#!/usr/bin/env python3
"""Self-contained regression tests for v4.0.0 features.

Run with:
    python3 -B tests/test_v4_features.py

Covers: output_contract shapes (list/dict/plain/JSON-schema/file_map+fields),
per-metric long tables, unit_col + semantics (affine-safe SD), ±/interval
preservation, power/Fahrenheit units, Markdown/XLSX dictionary+QC sheets,
global missing_sentinels, and contract files (change_log.jsonl, rules_manifest,
per_metric_quality).  Synthetic data only; no hidden case is used.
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
        cwd=ROOT, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def write(path: Path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def write_json(path: Path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2))


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_case(tmp: Path, name: str, files: dict, case: dict):
    base = tmp / name
    inp, work, out = base / "input", base / "work", base / "out"
    for fn, content in files.items():
        write(inp / fn, content)
    write_json(inp / "case.json", case)
    work.mkdir(parents=True, exist_ok=True)
    return inp / "case.json", work, out


def run_case(tmp: Path, name: str, files: dict, case: dict):
    cpath, work, out = make_case(tmp, name, files, case)
    r = run_engine("auto", "--case", cpath, "--out", out, "--work", work)
    res = read_json(out / "result.json") if (out / "result.json").exists() else {}
    return r, res, out


def test_contract_shapes(tmp: Path):
    raw = "sample_id,value\n1,10\n2,20\n"
    shapes = {
        "list": [
            {"key": "cleaned_table", "value": "cleaned_table.csv"},
            {"key": "quality_report", "value": "quality_report.json"},
            {"key": "change_log", "value": "change_log.jsonl"},
            {"key": "rules_manifest", "value": "rules_manifest.json"},
            {"key": "per_metric_quality", "description": "per metric summary"},
            {"key": "summary", "description": "summary"},
            {"key": "row_count", "type": "integer"},
        ],
        "dict": {
            "cleaned_table": {"file": "cleaned_custom.csv", "required": True},
            "quality_report": {"file": "quality_report.json"},
            "summary": {"description": "outcome"},
            "row_count": {"type": "integer"},
        },
        "plain": {"cleaned_table": "cleaned_custom.csv", "quality_report": "quality_report.json", "row_count": "integer"},
        "schema": {
            "type": "object", "required": ["cleaned_table", "quality_report"],
            "properties": {
                "cleaned_table": {"type": "string"},
                "quality_report": {"type": "object"},
                "field_issues": {"type": "array"},
                "row_count": {"type": "integer"},
            },
        },
        "file_map": {
            "file_map": {"cleaned_table": "cleaned_custom.csv", "quality_report": "quality_report.json",
                         "change_log": "change_log.jsonl", "rules_manifest": "rules_manifest.json"},
            "fields": ["case_id", "status", "summary", "row_counts", "per_metric_quality"],
        },
    }
    for kind, contract in shapes.items():
        case = {"case_id": "V4-CONTRACT-" + kind, "resources": ["raw.csv"], "workorder": "Do not impute.", "output_contract": contract}
        r, res, out = run_case(tmp, "contract_" + kind, {"raw.csv": raw}, case)
        check(r.returncode == 0, f"contract {kind}: auto exit=0")
        check(res.get("status") == "complete", f"contract {kind}: completed")
        check(not res.get("contract_gaps"), f"contract {kind}: no field gaps")
        check(not res.get("contract_file_gaps"), f"contract {kind}: no file gaps")
        if kind in {"list", "dict", "plain", "file_map"}:
            check((out / "cleaned_custom.csv").exists() or (out / "cleaned_table.csv").exists(), f"contract {kind}: cleaned file materialized")
            check((out / "quality_report.json").exists(), f"contract {kind}: quality file exists")
        if kind in {"schema"}:
            check(isinstance(res.get("quality_report"), dict), "contract schema: quality_report object")
            check(isinstance(res.get("field_issues"), list), "contract schema: field_issues array")
        if kind in {"list", "file_map"}:
            check((out / "change_log.jsonl").exists(), f"contract {kind}: change_log.jsonl written")
            check(res.get("change_log") == "change_log.jsonl", f"contract {kind}: change_log path mirrored")
            check(isinstance(res.get("per_metric_quality"), list), f"contract {kind}: per_metric_quality present")
        if kind == "file_map":
            check(isinstance(res.get("row_counts"), dict), "contract file_map: row_counts object")
        if kind == "list":
            check(res.get("row_count") == 2, "contract list: row_count integer")


def test_affine_wide(tmp: Path):
    files = {
        "data.csv": "sample_id,T_avg,T_sd,T_unit,power,P_unit,date\n"
                    "001,25.0,0.5,°C,1500,mW,2024/03/05\n"
                    "002,68,0.9,°F,2.0,MW,2024/03/07\n"
                    "003,30 ± 0.6,1.1,°C,2000,mW,2024/03/08\n"
                    "004,20–25,1.0,°C,1.0,kW,2024/03/09\n"
                    "005,NA,0.2,°C,NA,mW,2024/03/10\n"
                    "006,0,0,°C,0,mW,2024/03/11\n",
        "dictionary.json": json.dumps({
            "fields": {
                "sample_id": {"type": "string"},
                "temp_mean": {"source_col": "T_avg", "unit_col": "T_unit", "target_unit": "K", "type": "number", "valid_range": "200 to 400", "semantics": "absolute"},
                "temp_sd": {"source_col": "T_sd", "unit_col": "T_unit", "target_unit": "K", "type": "number", "valid_range": "0 to 50", "semantics": "standard_deviation"},
                "power": {"source_col": "power", "unit_col": "P_unit", "target_unit": "W", "type": "number", "semantics": "absolute"},
                "date": {"type": "date"},
            },
            "missing_sentinels": ["", "NA", "ND", "<LOD", "-999"],
        }, ensure_ascii=False),
        "wo.md": "Convert absolute temperature to K; T_sd is a standard deviation and uses scale-only conversion. Convert power to W. NA and -999 are missing; 0 is a true zero. Never impute.\n",
    }
    case = {
        "case_id": "V4-AFFINE", "resources": ["data.csv", "dictionary.json", "wo.md"], "workorder": "wo.md",
        "output_contract": {"file_map": {"cleaned_table": "cleaned_data.csv", "quality_report": "quality_report.json"}, "fields": ["case_id", "status", "cleaned_table", "summary"]},
    }
    r, res, out = run_case(tmp, "affine", files, case)
    check(r.returncode == 0 and res.get("status") == "complete", "affine: auto completed")
    rows = list(csv.DictReader((out / "cleaned_data.csv").open(encoding="utf-8-sig")))
    by = {x["sample_id"]: x for x in rows}
    check(by["001"]["temp_mean"] == "298.15" and by["001"]["temp_sd"] == "0.5", "affine: °C mean and SD scale-only")
    check(by["002"]["temp_mean"] == "293.15" and by["002"]["temp_sd"] == "0.5", "affine: °F mean/SD conversion")
    check(by["002"]["power"] == "2000000", "affine: MW -> W")
    check(by["001"]["power"] == "1.5", "affine: mW -> W")
    check(by["003"]["temp_mean"] == "303.15 ± 0.6", "affine: ± notation preserved with converted central/unc")
    check(by["004"]["temp_mean"] == "293.15–298.15", "affine: interval preserved and endpoint-converted")
    check(by["005"]["temp_mean"] == "" and by["005"]["power"] == "", "affine: NA missing")
    check(by["006"]["temp_mean"] == "273.15" and by["006"]["power"] == "0", "affine: true zero retained")
    check(by["001"]["T_unit"] == "K" and by["001"]["P_unit"] == "W", "affine: shared unit columns synced")
    check(all(x["T_unit"] == "K" and x["P_unit"] == "W" for x in rows), "affine: unit columns synchronized for all rows")


def test_long_per_metric(tmp: Path):
    data = ("sample_id,batch,metric,value,unit,date\n"
            "001,B1,pH,7.2,1,2024/03/05\n001,B1,temperature,25.0,°C,2024/03/05\n001,B1,temperature_sd,0.5,°C,2024/03/05\n001,B1,nitrate,1250,µg/L,2024/03/05\n"
            "002,B1,pH,7.4,1,2024/03/06\n002,B1,temperature,298.15,K,2024/03/06\n002,B1,temperature_sd,0.5,K,2024/03/06\n002,B1,nitrate,1.25,mg/L,2024/03/06\n"
            "003,B1,pH,18,1,2024/03/07\n003,B1,temperature,68,°F,2024/03/07\n003,B1,temperature_sd,0.9,°F,2024/03/07\n003,B1,nitrate,NA,mg/L,2024/03/07\n")
    dictionary = {"fields": {
        "sample_id": {"type": "string"}, "batch": {"type": "string"}, "metric": {"type": "string"},
        "value": {"type": "number", "unit_col": "unit"}, "unit": {"type": "string"}, "date": {"type": "date"},
    }, "missing_sentinels": ["", "NA", "ND", "<LOD", "-999"]}
    case = {
        "case_id": "V4-LONG",
        "resources": ["data.csv", "dictionary.json", "workorder.md"],
        "per_metric_rules": {
            "pH": {"type": "number", "target_unit": "1", "min": 0, "max": 14, "decimals": 2},
            "temperature": {"type": "number", "target_unit": "K", "min": 200, "max": 400, "semantics": "absolute"},
            "temperature_sd": {"type": "number", "target_unit": "K", "min": 0, "max": 50, "semantics": "standard_deviation"},
            "nitrate": {"type": "number", "target_unit": "mg/L", "min": 0, "max": 50, "decimals": 4},
        },
        "output_contract": [
            "case_id", "status", "cleaned_table", "quality_report", "change_log",
            "uncertainties", "per_metric_quality",
        ],
    }
    files = {"data.csv": data, "dictionary.json": json.dumps(dictionary, ensure_ascii=False), "workorder.md": "Primary key is sample_id, batch, metric. Long format; use per-metric unit and QC rules. temperature_sd is a standard deviation and uses scale-only conversion. Never impute; 0 is a true zero.\n"}
    r, res, out = run_case(tmp, "long", files, case)
    check(r.returncode == 0 and res.get("status") == "complete", "long: auto completed")
    check(not res.get("contract_gaps"), "long: contract fields covered")
    rows = list(csv.DictReader((out / res["cleaned_table"]).open(encoding="utf-8-sig")))
    def val(sid, metric):
        return next(x for x in rows if x["sample_id"] == sid and x["metric"] == metric)
    check(val("001", "temperature")["value"] == "298.15" and val("001", "temperature")["unit"] == "K", "long: 25°C -> 298.15 K")
    check(val("003", "temperature")["value"] == "293.15", "long: 68°F -> 293.15 K")
    check(val("001", "temperature_sd")["value"] == "0.5" and val("003", "temperature_sd")["value"] == "0.5", "long: SD scale-only")
    check(val("001", "nitrate")["value"] == "1.2500" and val("001", "nitrate")["unit"] == "mg/L", "long: µg/L -> mg/L with precision")
    check(val("003", "nitrate")["value"] == "", "long: NA missing")
    check(val("003", "pH")["value"] == "" and "qc_violation" in val("003", "pH")["_flags"], "long: QC violation blanked and flagged by default")
    pmq = {x["metric"]: x for x in res.get("per_metric_quality") or []}
    check(set(pmq) == {"pH", "temperature", "temperature_sd", "nitrate"}, "long: per_metric_quality groups")
    check(pmq["nitrate"]["missing"] == 1 and pmq["temperature"]["outlier_flagged"] == 0, "long: per_metric counts and no cross-metric outlier flags")
    check(isinstance(res.get("change_log"), str) and (out / res["change_log"]).exists(), "long: change_log path materialized")


def test_dictionaries_and_missing(tmp: Path):
    try:
        from openpyxl import Workbook  # type: ignore
    except Exception:
        print("SKIP xlsx dictionary tests (openpyxl unavailable)")
        return
    base = tmp / "xlsxdict"
    inp = base / "input"
    inp.mkdir(parents=True, exist_ok=True)
    write(inp / "raw.csv", "sample_id,metric,value,unit\nS1,PM2.5,400,µg/m3\nS2,PM10,400,µg/m3\nS3,PM2.5,600,µg/m3\nS4,PM10,100,µg/m3\n")
    wb = Workbook(); ws = wb.active; ws.title = "Fields"
    ws.append(["字段", "类型", "单位"]); ws.append(["sample_id", "string", ""]); ws.append(["metric", "string", ""]); ws.append(["value", "number", "µg/m3"]); ws.append(["unit", "unit", ""])
    wb.save(inp / "data_dictionary.xlsx")
    wb2 = Workbook(); ws2 = wb2.active; ws2.title = "QC"
    ws2.append(["metric", "min", "max", "unit"]); ws2.append(["PM2.5", 0, 500, "µg/m3"]); ws2.append(["PM10", 0, 150, "µg/m3"])
    wb2.save(inp / "qc_rules.xlsx")
    write(inp / "wo.md", "Apply per-metric QC rules; do not impute.\n")
    case = {"case_id": "V4-XLSXDICT", "resources": ["raw.csv", "data_dictionary.xlsx", "qc_rules.xlsx", "wo.md"], "workorder": "wo.md"}
    write_json(inp / "case.json", case)
    work, out = base / "work", base / "out"; work.mkdir(parents=True, exist_ok=True)
    r = run_engine("auto", "--case", inp / "case.json", "--out", out, "--work", work)
    res = read_json(out / "result.json")
    check(r.returncode == 0 and res.get("status") == "complete", "xlsx-dict: auto completed")
    check(res.get("row_rules") and res["summary"]["qc_flagged_cells"] == 2, "xlsx-dict: QC rules loaded and applied")
    check(all(str(x.get("field")) in {"sample_id", "metric", "value", "unit"} for x in res["quality"]["per_field"]), "xlsx-dict: Chinese dictionary headers mapped")


def test_custom_missing_sentinels(tmp: Path):
    data = "sample_id,value\n1,10\n2,not reported\n3,-8888\n4,0\n"
    case = {
        "case_id": "V4-MISSING", "resources": ["raw.csv"], "workorder": "Do not impute.",
        "missing_sentinels": ["not reported", "-8888"],
        "data_dictionary": [{"name": "sample_id", "type": "string"}, {"name": "value", "type": "number"}],
    }
    r, res, out = run_case(tmp, "missing", {"raw.csv": data}, case)
    check(r.returncode == 0 and res.get("status") == "complete", "missing: auto completed")
    rows = {x["sample_id"]: x["value"] for x in csv.DictReader((out / "cleaned.csv").open(encoding="utf-8-sig"))}
    check(rows.get("2") == "" and rows.get("3") == "" and rows.get("4") == "0", "missing: custom sentinels blanked, true zero retained")
    check(res["quality"]["missing_by_reason"].get("sentinel_suspect", 0) >= 1 or res["quality"]["missing_by_reason"].get("missing", 0) >= 1, "missing: custom token reason recorded")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="science-clean-v4-"))
    try:
        test_contract_shapes(tmp)
        test_affine_wide(tmp)
        test_long_per_metric(tmp)
        test_dictionaries_and_missing(tmp)
        test_custom_missing_sentinels(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nSUMMARY: {passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
