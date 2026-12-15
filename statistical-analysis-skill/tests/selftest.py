#!/usr/bin/env python3
"""Self-contained regression checks for the Statistical Analysis Skill.

Run from the Skill root:
    python3 tests/selftest.py

The test uses synthetic data only.  It exercises source recommendation,
contract adaptation, descriptive output, nonparametric effect-size CIs,
SQLite queries, and verify's contract/alias rechecks.  No network access.
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / "scripts" / "stats_analysis.py"
CHECKS = 0
FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    global CHECKS
    CHECKS += 1
    if not condition:
        FAILURES.append(message)
        print(f"FAIL: {message}")
    else:
        print(f"ok: {message}")


def run(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    return subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(ENGINE), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="stats-skill-selftest-") as tmp:
        base = Path(tmp)
        case_dir = base / "case"
        case_dir.mkdir()
        rows = [
            ["record_id", "group", "score", "x"],
            ["r01", "A", "10.1", "1.1"],
            ["r02", "A", "11.2", "1.4"],
            ["r03", "A", "12.4", "1.7"],
            ["r04", "A", "13.3", "2.1"],
            ["r05", "A", "14.8", "2.3"],
            ["r06", "B", "20.2", "3.1"],
            ["r07", "B", "21.6", "3.4"],
            ["r08", "B", "22.1", "3.8"],
            ["r09", "B", "23.7", "4.0"],
            ["r10", "B", "", "4.2"],
            ["r05", "A", "14.8", "2.3"],
        ]
        with (case_dir / "data.csv").open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows)
        write_json(case_dir / "case.json", {
            "case_id": "SELFTEST-001",
            "title": "Synthetic self-test case",
            "dataset": {"path": "data.csv"},
            "output_contract": {
                "required_files": [
                    "result.json", "report.md", "analysis_results.csv",
                    "assumption_checks.csv", "descriptive_statistics.csv",
                    "cleaned.csv", "stats.csv", "verification.json",
                ],
                "required_fields": [
                    "case_id", "status", "summary", "analyses", "effect_sizes",
                    "assumptions", "data_quality", "verification",
                    "cleaned_rows", "analysis_count",
                ],
            },
        })
        write_json(case_dir / "plan.json", {
            "schema_version": "stats-analysis-plan/1",
            "case_id": "SELFTEST-001",
            "source": {"path": "data.csv"},
            "alpha": 0.05,
            "units": {"score": "points"},
            "analyst_notes": ["Synthetic self-test data; no scientific claim."],
            "data_prep": {"duplicates": {"action": "flag"}, "outliers": {"action": "flag"}},
            "analyses": [
                {"id": "D1", "type": "describe", "variables": ["score", "x"], "group_by": ["group"]},
                {"id": "C1", "type": "compare", "outcome": "score", "group": "group", "design": "independent", "method": "mannwhitney", "correction": "holm"},
                {"id": "R1", "type": "correlate", "variables": ["score", "x"], "method": "auto", "correction": "holm"},
            ],
        })

        out = base / "out"
        work = base / "work"
        p = run(["run", "--case", str(case_dir / "case.json"), "--plan", str(case_dir / "plan.json"), "--out", str(out), "--work", str(work)])
        check(p.returncode == 0, f"run exits 0 ({p.stderr[-200:]})")
        result_path = out / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        check(result.get("status") == "completed", "analysis run completes")
        check(result.get("verification", {}).get("passed") is True, "engine verification passes")
        check(result.get("case_id") == "SELFTEST-001", "case_id preserved")
        check(result.get("units", {}).get("score") == "points", "plan units propagate to result")
        check(bool(result.get("analyst_notes")), "analyst notes propagate to result")
        check((out / "cleaned.csv").exists() and (out / "cleaned.csv").read_bytes() == (out / "cleaned_data.csv").read_bytes(), "cleaned.csv contract alias materialized")
        check((out / "stats.csv").exists() and (out / "stats.csv").read_bytes() == (out / "analysis_results.csv").read_bytes(), "stats.csv contract alias materialized")
        desc_text = (out / "descriptive_statistics.csv").read_text(encoding="utf-8")
        check("score" in desc_text and "points" in desc_text, "descriptive table has values and units")
        compare = next(a for a in result["analyses"] if a.get("id") == "C1")
        eff = compare.get("effect_size") or {}
        check(eff.get("ci_low") is not None and eff.get("ci_high") is not None, "Mann-Whitney effect has a CI")
        check(eff.get("ci_low") <= eff.get("value") <= eff.get("ci_high"), "rank-biserial CI contains its point estimate")
        check(compare.get("estimate", {}).get("ci_low") is not None, "nonparametric median difference has a CI")

        p = run(["verify", "--result", str(result_path), "--out", str(work / "verify.json")])
        check(p.returncode == 0, "verify passes on untouched output")
        p = run(["inspect", "--case", str(case_dir / "case.json"), "--work", str(work / "inspect"), "--json"])
        check(p.returncode == 0, "inspect exits 0")
        try:
            profile = json.loads(p.stdout)
            check(profile.get("recommended_source", {}).get("path") == "data.csv", "recommended source selects the real table")
        except Exception as exc:
            check(False, f"inspect JSON is parseable ({exc})")

        # The interface example is bigger than the actual table; it must still be
        # flagged and not become the recommended source.
        big = case_dir / "synthetic-public-interface.csv"
        with big.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["placeholder_id", "value"])
            for i in range(60):
                w.writerow([i, i % 5])
        p = run(["inspect", "--case", str(case_dir / "case.json"), "--work", str(work / "inspect2"), "--json"])
        try:
            profile = json.loads(p.stdout)
            check(profile.get("recommended_source", {}).get("path") == "data.csv", "interface example is never recommended over the real table")
            entry = next(f for f in profile["files"] if f["path"] == "synthetic-public-interface.csv")
            check(entry.get("is_example") is True, "interface example flagged")
        except Exception as exc:
            check(False, f"second inspect JSON is parseable ({exc})")

        # Tampering with a materialized alias must be caught by verify.
        with (out / "cleaned.csv").open("a", encoding="utf-8", newline="") as fh:
            fh.write("tamper\n")
        p = run(["verify", "--result", str(result_path), "--out", str(work / "verify_tampered.json")])
        check(p.returncode != 0, "verify rejects a modified contract alias")
        try:
            tampered = json.loads((work / "verify_tampered.json").read_text(encoding="utf-8"))
            check(tampered.get("passed") is False, "tampered verification reports failure")
        except Exception as exc:
            check(False, f"tampered verification JSON is parseable ({exc})")

        # Minimal SQLite query path.
        db_dir = base / "sqlite"
        db_dir.mkdir()
        con = sqlite3.connect(db_dir / "study.sqlite")
        con.execute('CREATE TABLE measurements ("group" TEXT, score REAL, x REAL)')
        con.executemany('INSERT INTO measurements ("group", score, x) VALUES (?, ?, ?)', [
            ("A", 1.0, 0.1), ("A", 2.0, 0.2), ("A", 3.0, 0.3),
            ("B", 4.0, 0.4), ("B", 5.0, 0.5), ("B", 6.0, 0.6),
        ])
        con.commit()
        con.close()
        write_json(db_dir / "case.json", {"case_id": "SELFTEST-SQLITE"})
        write_json(db_dir / "plan.json", {
            "schema_version": "stats-analysis-plan/1",
            "case_id": "SELFTEST-SQLITE",
            "source": {"kind": "sqlite", "path": "study.sqlite", "query": 'SELECT "group", score, x FROM measurements'},
            "analyses": [{"id": "S1", "type": "compare", "outcome": "score", "group": "group", "design": "independent", "method": "auto"}],
        })
        p = run(["run", "--case", str(db_dir / "case.json"), "--plan", str(db_dir / "plan.json"), "--out", str(base / "sqlite_out"), "--work", str(base / "sqlite_work")])
        check(p.returncode == 0, "SQLite query execution exits 0")
        try:
            sr = json.loads((base / "sqlite_out" / "result.json").read_text(encoding="utf-8"))
            check(sr.get("status") == "completed", "SQLite analysis completes")
            check(sr.get("summary", {}).get("rows_input") == 6, "SQLite query returns expected row count")
        except Exception as exc:
            check(False, f"SQLite result is readable ({exc})")

        # A separately supplied JSON contract should be auto-discovered when
        # case.json carries no embedded output_contract object.
        contract_dir = base / "contract_file"
        contract_dir.mkdir()
        with (contract_dir / "data.csv").open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows([
                ["group", "score"],
                ["A", "1"], ["A", "2"], ["A", "3"],
                ["B", "5"], ["B", "6"], ["B", "7"],
            ])
        write_json(contract_dir / "case.json", {"case_id": "SELFTEST-CONTRACT-FILE"})
        write_json(contract_dir / "output-contract.json", {
            "required_files": ["result.json", "report.md", "analysis_results.csv", "cleaned.csv", "verification.json"],
            "required_fields": ["case_id", "status", "summary", "analyses", "verification", "analysis_count"],
        })
        write_json(contract_dir / "plan.json", {
            "schema_version": "stats-analysis-plan/1",
            "case_id": "SELFTEST-CONTRACT-FILE",
            "source": {"path": "data.csv"},
            "analyses": [
                {"id": "D1", "type": "describe", "variables": ["score"], "group_by": ["group"]},
                {"id": "C1", "type": "compare", "outcome": "score", "group": "group", "design": "independent", "method": "auto"},
            ],
        })
        p = run(["run", "--case", str(contract_dir / "case.json"), "--plan", str(contract_dir / "plan.json"), "--out", str(base / "contract_out"), "--work", str(base / "contract_work")])
        check(p.returncode == 0, "external contract run exits 0")
        if p.returncode == 0:
            cr = json.loads((base / "contract_out" / "result.json").read_text(encoding="utf-8"))
            check(cr.get("status") == "completed", "external contract analysis completes")
            check(bool(cr.get("output_contract")), "separate output-contract.json is adopted")
            check((base / "contract_out" / "cleaned.csv").exists(), "external contract alias is materialized")

    print(f"\nSUMMARY: {CHECKS - len(FAILURES)} passed, {len(FAILURES)} failed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
