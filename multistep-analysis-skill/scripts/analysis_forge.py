#!/usr/bin/env python3
"""Analysis Forge — deterministic multi-step scientific analysis orchestrator.

The wrapper runs one or more stages in a single reproducible workflow:

* clean   -> science_clean.py
* stats   -> stats_analysis.py
* figures -> figure_forge.py
* sql     -> built-in read-only SQLite query stage

Stages run in the order declared by a workflow plan.  Their outputs remain in
stage subdirectories, while the wrapper creates a unified result.json, report,
verification record, source snapshots and a code/plan manifest.  Stage-level
output contracts are intentionally replaced with an empty contract; the final
original output_contract is checked by this wrapper.

The module uses only the Python standard library.  Stage engines have their own
dependencies (pandas/numpy; matplotlib for figures).  It never invents data,
never writes to a source input, and never executes SQL other than read-only
queries.
"""
from __future__ import annotations

import argparse
import copy
import csv
import datetime as dt
import hashlib
import json
import math
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
VERSION = "1.0.0"
PLAN_SCHEMA = "multistep-analysis-workflow/1"
RESULT_SCHEMA = "multistep-analysis-result/1"

ENGINE_SCRIPT = {
    "clean": "science_clean.py",
    "stats": "stats_analysis.py",
    "figures": "figure_forge.py",
}
ENGINE_COMMAND = {"clean": "apply", "stats": "run", "figures": "run"}
ENGINE_ALIAS = {
    "clean": "clean",
    "cleaning": "clean",
    "science_clean": "clean",
    "stats": "stats",
    "statistics": "stats",
    "statistical": "stats",
    "stats_analysis": "stats",
    "figures": "figures",
    "figure": "figures",
    "figure_forge": "figures",
    "visualization": "figures",
    "sql": "sql",
    "query": "sql",
}

# Path-valued keys that may appear in stage plans.  Column-level "source"
# fields are deliberately excluded: those usually name a source column.
PLAN_PATH_KEYS = {
    "dictionary",
    "unit_table",
    "workorder",
    "data_dictionary",
    "dictionary_path",
    "unit_table_path",
    "template_path",
    "result_template_path",
    "caption_template_path",
}

PROTECTED_FINAL_KEYS = {
    "schema_version",
    "case_id",
    "status",
    "summary",
    "workflow",
    "stages",
    "pipeline",
    "cleaning",
    "analysis",
    "visualization",
    "sql",
    "report",
    "report_path",
    "verification",
    "verification_file",
    "outputs",
    "output_files",
    "contract_gaps",
    "uncertainties",
    "limitations",
    "sources",
    "rules",
    "provenance",
    "code",
    "required_fields",
    "required_files",
    "verification_passed",
    "workflow_plan",
    "workflow_manifest",
    "case_snapshot",
    "task_snapshot",
    "run_log",
    "change_records",
}

REPORT_SECTION_ORDER = [
    "summary",
    "clean",
    "stats",
    "figures",
    "sql",
    "evidence",
    "limitations",
]


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    with Path(path).open("r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _write_json(path: Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_slug(value: Any, fallback: str = "stage") -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._-")
    return s[:80] or fallback


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return str(value)


def _fmt(value: Any, default: str = "—") -> str:
    if value is None:
        return default
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        if value != 0 and (abs(value) < 1e-4 or abs(value) >= 1e6):
            return f"{value:.3g}"
        return f"{value:.6g}"
    if isinstance(value, (list, dict)):
        return json.dumps(_jsonable(value), ensure_ascii=False)
    return str(value)


def _find_input_path(value: Any, base_dirs: Sequence[Path]) -> Path | None:
    if value is None:
        return None
    p = Path(str(value)).expanduser()
    if p.is_absolute():
        return p.resolve()
    for base in base_dirs:
        if base is None:
            continue
        cand = Path(base) / p
        if cand.exists():
            return cand.resolve()
    if base_dirs:
        return (Path(base_dirs[0]) / p).resolve()
    return p.resolve()


def _find_plan_path(value: Any, dirs: Sequence[Path]) -> Path | None:
    if value is None:
        return None
    p = Path(str(value)).expanduser()
    if p.is_absolute():
        return p if p.exists() else None
    for base in dirs:
        if base is None:
            continue
        cand = Path(base) / p
        if cand.exists():
            return cand.resolve()
    return None


def _resolve_plan_paths(plan: Mapping[str, Any], search_dirs: Sequence[Path]) -> dict[str, Any]:
    """Resolve file paths in a stage plan without touching column-level sources."""
    out = copy.deepcopy(dict(plan))

    # Top-level source can be a string or a mapping.  Nested "source" keys in
    # cleaning column specs are source column names, so do not touch those.
    src = out.get("source")
    if isinstance(src, str):
        resolved = _find_input_path(src, search_dirs)
        if resolved is not None:
            out["source"] = {"path": str(resolved)}
    elif isinstance(src, Mapping) and src.get("path") is not None:
        resolved = _find_input_path(src.get("path"), search_dirs)
        if resolved is not None:
            src = dict(src)
            src["path"] = str(resolved)
            out["source"] = src

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, val in list(node.items()):
                if key in PLAN_PATH_KEYS:
                    if isinstance(val, str):
                        resolved = _find_input_path(val, search_dirs)
                        if resolved is not None:
                            node[key] = str(resolved)
                    elif isinstance(val, Mapping) and val.get("path") is not None:
                        resolved = _find_input_path(val.get("path"), search_dirs)
                        if resolved is not None:
                            val2 = dict(val)
                            val2["path"] = str(resolved)
                            node[key] = val2
                elif isinstance(val, (dict, list)):
                    walk(val)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    walk(item)

    walk(out)
    return out


def _set_source(plan: dict[str, Any], path: Path) -> None:
    src = plan.get("source")
    if isinstance(src, Mapping):
        src = dict(src)
        src["path"] = str(path)
        plan["source"] = src
    else:
        plan["source"] = {"path": str(path)}


def _stage_file(stage_out: Path, rel: str) -> Path | None:
    p = Path(rel)
    if p.is_absolute():
        return p if p.exists() else None
    cand = stage_out / p
    return cand if cand.exists() else None


def _stage_output_rel(result: Mapping[str, Any], names: Sequence[str], stage_out: Path) -> Path | None:
    """Find a named output from result.outputs or common file names."""
    outputs = result.get("outputs")
    if isinstance(outputs, Mapping):
        for wanted in names:
            for key, entry in outputs.items():
                if key == wanted and isinstance(entry, Mapping):
                    cand = _stage_file(stage_out, str(entry.get("path") or ""))
                    if cand is not None:
                        return cand
                if isinstance(entry, Mapping) and str(entry.get("path") or "") == wanted:
                    cand = _stage_file(stage_out, wanted)
                    if cand is not None:
                        return cand
    for wanted in names:
        cand = _stage_file(stage_out, wanted)
        if cand is not None:
            return cand
    return None


# ---------------------------------------------------------------------------
# Contract handling
# ---------------------------------------------------------------------------

def _contract_fields(contract: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(contract, Mapping):
        return names
    for key in (
        "required_fields", "result_fields", "top_level_fields", "fields",
        "required_keys", "required_json_keys", "required_result_fields",
        "result_keys", "json_keys",
    ):
        val = contract.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, Mapping):
                    name = item.get("name") or item.get("field") or item.get("key")
                    if name:
                        names.append(str(name))
                elif item is not None:
                    names.append(str(item))
        elif isinstance(val, Mapping):
            names.extend(str(k) for k in val.keys())
    props = contract.get("properties")
    if isinstance(props, Mapping):
        names.extend(str(k) for k in props.keys())
    required = contract.get("required")
    if isinstance(required, list):
        names.extend(str(x) for x in required if isinstance(x, str))
    return list(dict.fromkeys(names))


def _contract_files(contract: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(contract, Mapping):
        return names
    for key in ("required_files", "files", "output_files", "artifacts", "deliverables", "required_outputs"):
        val = contract.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, Mapping):
                    name = item.get("path") or item.get("name") or item.get("file")
                    if name:
                        names.append(str(name))
                elif item is not None:
                    names.append(str(item))
        elif isinstance(val, Mapping):
            names.extend(str(k) for k in val.keys())
        elif isinstance(val, str):
            names.append(val)
    return list(dict.fromkeys(names))


def _walk_json(obj: Any, prefix: str = "") -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    if isinstance(obj, Mapping):
        for key, val in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if str(key).split(".")[-1] == "output_contract":
                found.append((path, val))
            found.extend(_walk_json(val, path))
    elif isinstance(obj, list):
        for i, val in enumerate(obj):
            found.extend(_walk_json(val, f"{prefix}[{i}]"))
    return found


def _find_contract(case_path: Path, case_data: Any) -> tuple[Any, str | None]:
    candidates: list[tuple[str, Any]] = []
    if isinstance(case_data, Mapping) and "output_contract" in case_data:
        candidates.append(("output_contract", case_data["output_contract"]))
    for path, val in _walk_json(case_data):
        if all(path != p for p, _ in candidates):
            candidates.append((path, val))
    for path, val in candidates:
        if isinstance(val, Mapping):
            return val, path
        if isinstance(val, str):
            resolved = _find_input_path(val, [case_path.parent])
            if resolved is not None and resolved.exists():
                try:
                    if resolved.suffix.lower() == ".json":
                        loaded = _read_json(resolved)
                        if isinstance(loaded, Mapping):
                            return loaded, f"{path} -> {resolved}"
                except Exception:
                    pass
    # Last-resort: a JSON file in the case directory named like a contract.
    try:
        for p in sorted(case_path.parent.rglob("*contract*.json")):
            if p.is_file():
                try:
                    loaded = _read_json(p)
                    if isinstance(loaded, Mapping):
                        return loaded, str(p)
                except Exception:
                    continue
    except Exception:
        pass
    return None, None


def _find_case_id(case_path: Path, case_data: Any, workflow_plan: Mapping[str, Any]) -> str:
    if isinstance(case_data, Mapping):
        if case_data.get("case_id") is not None:
            return str(case_data["case_id"])
        if case_data.get("id") is not None:
            return str(case_data["id"])
    for path, val in _walk_json(case_data):
        if path.split(".")[-1] == "case_id" and val is not None:
            return str(val)
    if workflow_plan.get("case_id") is not None:
        return str(workflow_plan["case_id"])
    return case_path.parent.name


# ---------------------------------------------------------------------------
# Placeholder and schema helpers
# ---------------------------------------------------------------------------

_PLACEHOLDER_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}")
_MISSING = object()


def _path_get(obj: Any, path: str) -> Any:
    path = str(path).strip()
    if not path:
        return obj
    i = 0
    cur = obj
    while i < len(path):
        if path[i] == ".":
            i += 1
            continue
        if path[i] == "[":
            end = path.find("]", i)
            if end < 0:
                return _MISSING
            token = path[i + 1:end].strip()
            if (len(token) >= 2 and token[0] in "\"'" and token[-1] == token[0]):
                key: Any = token[1:-1]
            elif re.fullmatch(r"-?\d+", token):
                key = int(token)
            else:
                key = token
            try:
                cur = cur[key]
            except Exception:
                return _MISSING
            i = end + 1
        else:
            m = re.match(r"[A-Za-z_][A-Za-z0-9_-]*", path[i:])
            if not m:
                return _MISSING
            key = m.group(0)
            try:
                cur = cur[key]
            except Exception:
                return _MISSING
            i += len(key)
    return cur


def _resolve_placeholder_expr(expr: str, context: Mapping[str, Any]) -> tuple[Any, str | None]:
    raw = str(expr).strip()
    spec = None
    if "|" in raw:
        raw, spec = raw.split("|", 1)
        spec = spec.strip()
        # Allow f-string-like ":.3g" as well as bare format specs (".3g").
        if spec.startswith(":"):
            spec = spec[1:]
        raw = raw.strip()
    value = _path_get(context, raw) if raw else _MISSING
    if value is _MISSING:
        return _MISSING, raw
    if spec:
        try:
            if isinstance(value, (dict, list)):
                value = _fmt(value)
            return format(value, spec), None
        except Exception:
            return _MISSING, raw
    return value, None


def _render_text(text: str, context: Mapping[str, Any]) -> tuple[str, list[str]]:
    missing: list[str] = []

    def repl(m: re.Match[str]) -> str:
        value, bad = _resolve_placeholder_expr(m.group(1), context)
        if bad is not None or value is _MISSING:
            missing.append(str(bad or m.group(1)))
            return f"[UNRESOLVED: {bad or m.group(1)}]"
        return str(_fmt(value))

    return _PLACEHOLDER_RE.sub(repl, str(text)), missing


def _resolve_value_spec(spec: Any, context: Mapping[str, Any]) -> tuple[Any, str | None]:
    if isinstance(spec, str):
        whole = _PLACEHOLDER_RE.fullmatch(spec.strip())
        if whole:
            value, bad = _resolve_placeholder_expr(whole.group(1), context)
            if bad is not None:
                return _MISSING, bad
            return value, None
        if "{{" in spec:
            rendered, missing = _render_text(spec, context)
            return rendered, (missing[0] if missing else None)
        return spec, None
    if isinstance(spec, list):
        vals = []
        for item in spec:
            val, bad = _resolve_value_spec(item, context)
            if bad:
                return _MISSING, bad
            vals.append(val)
        return vals, None
    if isinstance(spec, Mapping):
        vals = {}
        for k, item in spec.items():
            val, bad = _resolve_value_spec(item, context)
            if bad:
                return _MISSING, bad
            vals[str(k)] = val
        return vals, None
    return spec, None


# ---------------------------------------------------------------------------
# Workflow normalization and inspection
# ---------------------------------------------------------------------------

def _normalize_workflow(plan: Mapping[str, Any]) -> dict[str, Any]:
    wf = copy.deepcopy(dict(plan))
    stages = wf.get("stages")
    if not isinstance(stages, list):
        stages = []
        # Convenience form: clean_plan / stats_plan / figure_plan.
        for key, engine in (("clean_plan", "clean"), ("stats_plan", "stats"), ("figure_plan", "figures")):
            if wf.get(key) is not None:
                stages.append({"name": engine, "engine": engine, "plan": wf[key]})
        wf["stages"] = stages
    if not isinstance(wf.get("stages"), list):
        raise ValueError("workflow plan must have a 'stages' list (or clean_plan/stats_plan/figure_plan)")

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    previous_clean = False
    for idx, raw in enumerate(wf["stages"]):
        if not isinstance(raw, Mapping):
            raise ValueError(f"stage #{idx + 1} is not an object")
        stage = copy.deepcopy(dict(raw))
        engine_raw = str(stage.get("engine") or "").strip().lower()
        engine = ENGINE_ALIAS.get(engine_raw, engine_raw)
        if engine not in {"clean", "stats", "figures", "sql"}:
            raise ValueError(f"stage #{idx + 1}: unsupported engine {engine_raw!r}")
        stage["engine"] = engine
        name = str(stage.get("name") or f"{engine}{idx + 1}")
        name = _safe_slug(name, f"stage{idx + 1}")
        if name in seen:
            raise ValueError(f"duplicate stage name: {name}")
        seen.add(name)
        stage["name"] = name
        stage.setdefault("required", True)
        if engine in {"stats", "figures"}:
            if "use_cleaned" not in stage:
                # Default: consume the most recent completed clean stage when
                # one exists; otherwise use the stage plan's own source.
                stage["use_cleaned"] = bool(previous_clean)
        if engine == "clean":
            previous_clean = True
        normalized.append(stage)
    wf["stages"] = normalized
    if not normalized:
        raise ValueError("workflow plan has no stages")
    return wf


def _inspect_engines(case_path: Path, work_dir: Path) -> dict[str, Any]:
    """Collect compact engine profiles for inspection."""
    work_dir.mkdir(parents=True, exist_ok=True)
    profiles: dict[str, Any] = {}
    py = sys.executable
    clean_out = work_dir / "inspect_clean"
    stats_out = work_dir / "inspect_stats"
    for engine, script_name, args in (
        ("clean", "science_clean.py", ["inspect", "--case", str(case_path), "--work", str(clean_out), "--json"]),
        ("stats", "stats_analysis.py", ["inspect", "--case", str(case_path), "--work", str(stats_out)]),
    ):
        script = HERE / script_name
        if not script.exists():
            profiles[engine] = {"error": f"missing {script}"}
            continue
        cmd = [py, str(script)] + args
        try:
            proc = subprocess.run(cmd, cwd=str(case_path.parent), capture_output=True, text=True, errors="replace")
            profile_path = (clean_out if engine == "clean" else stats_out) / "case_profile.json"
            if profile_path.exists():
                profiles[engine] = _read_json(profile_path)
            elif engine == "clean" and proc.stdout.strip().startswith("{"):
                profiles[engine] = json.loads(proc.stdout)
            else:
                profiles[engine] = {
                    "stderr": proc.stderr[-4000:],
                    "stdout": proc.stdout[-4000:],
                    "returncode": proc.returncode,
                }
        except Exception as exc:
            profiles[engine] = {"error": str(exc)}
    # Figure inspect is useful but requires matplotlib; treat failure as data,
    # not a fatal inspect error.
    fig_script = HERE / "figure_forge.py"
    if fig_script.exists():
        fig_out = work_dir / "inspect_figures"
        try:
            proc = subprocess.run(
                [py, str(fig_script), "inspect", "--case", str(case_path), "--work", str(fig_out)],
                cwd=str(case_path.parent), capture_output=True, text=True, errors="replace",
            )
            profile_path = fig_out / "case_profile.json"
            if profile_path.exists():
                profiles["figures"] = _read_json(profile_path)
            else:
                profiles["figures"] = {"stderr": proc.stderr[-2000:], "returncode": proc.returncode}
        except Exception as exc:
            profiles["figures"] = {"error": str(exc)}
    return profiles


def command_inspect(case_path: Path, work: Path) -> dict[str, Any]:
    case_path = Path(case_path).resolve()
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    case_data = _read_json(case_path)
    contract, contract_source = _find_contract(case_path, case_data)
    task_path = case_path.parent / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig") if task_path.exists() else ""
    profiles = _inspect_engines(case_path, work / "engine_inspect")
    profile = {
        "schema_version": "analysis-forge-profile/1",
        "generated_at": _now(),
        "case_path": str(case_path),
        "case_id": _find_case_id(case_path, case_data, {}),
        "title": case_data.get("title") if isinstance(case_data, Mapping) else None,
        "task_path": str(task_path) if task_path.exists() else None,
        "task_excerpt": task_text[:5000],
        "output_contract": contract,
        "output_contract_source": contract_source,
        "required_fields": _contract_fields(contract),
        "required_files": _contract_files(contract),
        "engine_profiles": profiles,
        "case_keys": list(case_data.keys()) if isinstance(case_data, Mapping) else None,
        "suggested_next": (
            "Write stage plans, then a workflow plan with stages in order "
            "(clean -> stats -> figures; add sql where needed) and run "
            "analysis_forge.py run --case CASE --plan WORKFLOW --out OUT --work WORK."
        ),
    }
    _write_json(work / "pipeline_profile.json", profile)
    return profile


# ---------------------------------------------------------------------------
# SQL stage
# ---------------------------------------------------------------------------

def _sql_readable(sql: str) -> bool:
    s = str(sql or "")
    # Strip leading SQL comments, then insist on a read-only statement.
    s = re.sub(r"^\s*(?:--[^\n]*\n|/\*.*?\*/\s*)*", "", s, flags=re.S).strip()
    return bool(re.match(r"(?is)^(select|with)\b", s))


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return {"hex": value.hex()}
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def _run_sql_stage(spec: Mapping[str, Any], case_path: Path, case_dir: Path,
                   workflow_dir: Path, out_dir: Path, work_dir: Path, case_id: str,
                   stage_out: Path, stage_work: Path, idx: int) -> dict[str, Any]:
    name = str(spec.get("name") or f"sql{idx + 1}")
    stage_out.mkdir(parents=True, exist_ok=True)
    stage_work.mkdir(parents=True, exist_ok=True)
    # A SQL stage may refer to an external plan JSON.
    plan = {}
    if spec.get("plan") is not None:
        plan_path = _find_plan_path(spec.get("plan"), [workflow_dir, case_dir, out_dir, Path.cwd()])
        if plan_path is None:
            return {
                "schema_version": "analysis-forge-sql-stage/1", "case_id": case_id,
                "status": "failed", "summary": {"queries_total": 0, "queries_completed": 0, "queries_failed": 0},
                "queries": [], "sql": [], "errors": [f"SQL plan not found: {spec.get('plan')}"],
                "outputs": {"files": [], "by_path": {}}, "verification": {"passed": False, "checks": []},
                "uncertainties": [{"code": "sql_plan_missing"}], "limitations": [], "output_contract": {},
            }
        loaded = _read_json(plan_path)
        if isinstance(loaded, Mapping):
            plan = dict(loaded)
    plan.update({k: v for k, v in spec.items() if k not in {"plan", "engine", "name"}})
    if plan.get("database") is None:
        plan["database"] = spec.get("path")
    db_value = plan.get("database")
    db_path = _find_input_path(db_value, [workflow_dir, case_dir, out_dir, stage_out])
    queries = plan.get("queries")
    if not isinstance(queries, list):
        queries = []
    query_defs: list[dict[str, Any]] = []
    for i, q in enumerate(queries):
        if isinstance(q, str):
            query_defs.append({"id": f"Q{i + 1}", "sql": q, "required": True})
        elif isinstance(q, Mapping):
            qd = dict(q)
            qd.setdefault("id", f"Q{i + 1}")
            qd.setdefault("required", True)
            query_defs.append(qd)

    stage: dict[str, Any] = {
        "schema_version": "analysis-forge-sql-stage/1",
        "case_id": case_id,
        "status": "completed",
        "summary": {"queries_total": len(query_defs), "queries_completed": 0, "queries_failed": 0},
        "queries": [], "sql": [], "errors": [], "warnings": [],
        "schema": {"tables": []},
        "outputs": {"files": [], "by_path": {}},
        "sources": {"database": str(db_path) if db_path else None,
                    "database_sha256": (_sha256_file(db_path) if db_path and db_path.exists() else None)},
        "verification": {"passed": False, "checks": []},
        "uncertainties": [], "limitations": [], "output_contract": {},
    }
    if db_path is None or not db_path.exists():
        stage["status"] = "failed"
        stage["errors"].append("SQLite database not found: " + str(db_value))
        stage["verification"]["checks"].append({"id": "database_exists", "passed": False, "detail": str(db_path)})
        return stage

    stage["verification"]["checks"].append({"id": "database_exists", "passed": True, "detail": str(db_path)})
    con = None
    try:
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        con.execute("PRAGMA query_only = ON")
        # Independent schema discovery, without trusting user queries.
        try:
            tables = con.execute(
                "SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view') ORDER BY name"
            ).fetchall()
            table_info = []
            for tname, ttype, tsql in tables:
                quoted = str(tname).replace('"', '""')
                cols = con.execute(f'PRAGMA table_info("{quoted}")').fetchall()
                table_info.append({
                    "name": tname, "type": ttype,
                    "columns": [{"cid": c[0], "name": c[1], "type": c[2], "notnull": bool(c[3]),
                                 "default": c[4], "pk": bool(c[5])} for c in cols],
                    "sql": tsql,
                })
            stage["schema"] = {"tables": table_info}
        except Exception as exc:
            stage["warnings"].append("schema introspection failed: " + str(exc))

        for qd in query_defs:
            qid = _safe_slug(qd.get("id"), "query")
            sql = str(qd.get("sql") or "")
            entry = {
                "id": qid,
                "description": qd.get("description"),
                "sql": sql,
                "required": bool(qd.get("required", True)),
                "columns": [],
                "row_count": 0,
                "preview": [],
                "output": None,
                "error": None,
                "elapsed_ms": None,
            }
            if not sql.strip():
                entry["error"] = "empty SQL statement"
            elif not _sql_readable(sql):
                entry["error"] = "only read-only SELECT/WITH queries are allowed"
            else:
                started = time.time()
                try:
                    params = qd.get("params")
                    cur = con.execute(sql, params) if params is not None else con.execute(sql)
                    cols = [str(c[0]) for c in (cur.description or [])]
                    rows = cur.fetchall()
                    entry["columns"] = cols
                    entry["row_count"] = len(rows)
                    preview = []
                    for row in rows[:int(qd.get("preview_rows", 10))]:
                        preview.append({cols[i] if i < len(cols) else str(i): _json_safe(v) for i, v in enumerate(row)})
                    entry["preview"] = preview
                    out_name = _safe_slug(qd.get("output") or f"{qid}.csv", f"{qid}.csv")
                    if not out_name.lower().endswith(".csv"):
                        out_name += ".csv"
                    target = stage_out / out_name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("w", encoding="utf-8", newline="") as fh:
                        writer = csv.writer(fh)
                        writer.writerow(cols)
                        for row in rows:
                            writer.writerow([_csv_value(v) for v in row])
                    entry["output"] = out_name
                    stage["outputs"]["files"].append(out_name)
                except Exception as exc:
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["elapsed_ms"] = round((time.time() - started) * 1000, 2)
            if entry["error"] is None:
                stage["summary"]["queries_completed"] += 1
            else:
                stage["summary"]["queries_failed"] += 1
                if entry["required"]:
                    stage["status"] = "partial" if stage["summary"]["queries_completed"] else "failed"
            stage["queries"].append(entry)
            stage["sql"].append(sql)
    except Exception as exc:
        stage["status"] = "failed"
        stage["errors"].append(f"{type(exc).__name__}: {exc}")
    finally:
        if con is not None:
            con.close()

    stage["outputs"]["by_path"] = {
        rel: {"bytes": (stage_out / rel).stat().st_size if (stage_out / rel).exists() else 0,
              "sha256": _sha256_file(stage_out / rel) if (stage_out / rel).exists() else None}
        for rel in stage["outputs"]["files"]
    }
    stage["workflow_stage"] = {
        "name": name, "engine": "sql",
        "database": str(db_path), "queries_total": len(query_defs),
    }
    stage["verification"]["checks"].extend([
        {"id": "queries_attempted", "passed": bool(query_defs), "detail": f"{len(query_defs)} queries"},
        {"id": "readonly_statements", "passed": all(_sql_readable(q.get("sql", "")) for q in query_defs),
         "detail": "SELECT/WITH only"},
        {"id": "queries_completed", "passed": stage["summary"]["queries_failed"] == 0,
         "detail": f"{stage['summary']['queries_completed']}/{stage['summary']['queries_total']} completed"},
        {"id": "metadata_schema", "passed": isinstance(stage.get("schema", {}).get("tables"), list),
         "detail": f"{len(stage.get('schema', {}).get('tables', []))} tables/views"},
    ])
    stage["verification"]["passed"] = all(c.get("passed") for c in stage["verification"]["checks"])
    if not stage["verification"]["passed"] and stage["status"] == "completed":
        stage["status"] = "partial"
    if stage["summary"]["queries_failed"]:
        stage["uncertainties"].append({
            "code": "sql_query_failures", "count": stage["summary"]["queries_failed"],
            "detail": "One or more read-only SQL queries failed; see stage queries and errors.",
        })
    return stage


# ---------------------------------------------------------------------------
# Stage execution
# ---------------------------------------------------------------------------

def _run_command(cmd: Sequence[str], cwd: Path, env: Mapping[str, str] | None = None) -> tuple[int, str, str, float]:
    started = time.time()
    proc = subprocess.run(
        list(cmd), cwd=str(cwd), capture_output=True, text=True, errors="replace",
        env=dict(env or os.environ),
    )
    return proc.returncode, proc.stdout, proc.stderr, round(time.time() - started, 3)


def _stage_plan_file(spec: Mapping[str, Any], workflow_dir: Path, case_dir: Path,
                     out_dir: Path, stage_work: Path, stage_name: str) -> tuple[dict[str, Any], Path | None, list[str]]:
    plan_value = spec.get("plan")
    errors: list[str] = []
    if isinstance(plan_value, Mapping):
        plan = copy.deepcopy(dict(plan_value))
        plan_path = None
    else:
        plan_path = _find_plan_path(plan_value, [workflow_dir, case_dir, out_dir, Path.cwd()])
        if plan_path is None:
            raise FileNotFoundError(f"stage plan not found: {plan_value!r}")
        plan = _read_json(plan_path)
        if not isinstance(plan, Mapping):
            raise ValueError(f"stage plan must be a JSON object: {plan_path}")
        plan = copy.deepcopy(dict(plan))
    return plan, plan_path, errors


def _stage_plan_search_dirs(workflow_dir: Path, case_dir: Path, plan_dir: Path | None, out_dir: Path) -> list[Path]:
    dirs = [workflow_dir, case_dir, out_dir]
    if plan_dir is not None:
        dirs.insert(0, plan_dir)
    return dirs


def run_workflow(case_path: Path, workflow_plan_path: Path, out_dir: Path, work_dir: Path) -> dict[str, Any]:
    case_path = Path(case_path).resolve()
    workflow_plan_path = Path(workflow_plan_path).resolve()
    out_dir = Path(out_dir).resolve()
    work_dir = Path(work_dir).resolve()
    case_dir = case_path.parent
    workflow_dir = workflow_plan_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    if not case_path.exists():
        raise FileNotFoundError(f"case.json not found: {case_path}")
    if not workflow_plan_path.exists():
        raise FileNotFoundError(f"workflow plan not found: {workflow_plan_path}")

    case_data = _read_json(case_path)
    contract, contract_source = _find_contract(case_path, case_data)
    case_id = _find_case_id(case_path, case_data, _read_json(workflow_plan_path))
    raw_workflow = _read_json(workflow_plan_path)
    workflow = _normalize_workflow(raw_workflow)
    case_dir = case_path.parent
    workflow_dir = workflow_plan_path.parent

    # A clean output is needed by default for later stats/figures stages.
    python = sys.executable
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    scripts_dir = str(HERE)
    env["PYTHONPATH"] = scripts_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    run_log: list[str] = []
    stage_infos: list[dict[str, Any]] = []
    clean_csvs: dict[str, Path] = {}
    clean_stage_names: list[str] = []
    started_at = _now()
    run_log.append(f"[{started_at}] analysis_forge {VERSION} case={case_id} case_path={case_path}")
    run_log.append(f"workflow={workflow_plan_path} out={out_dir} work={work_dir}")

    for idx, spec in enumerate(workflow["stages"]):
        name = spec["name"]
        engine = spec["engine"]
        required = bool(spec.get("required", True))
        stage_out = out_dir / name
        stage_work = work_dir / name
        if stage_out.exists():
            shutil.rmtree(stage_out)
        stage_out.mkdir(parents=True, exist_ok=True)
        stage_work.mkdir(parents=True, exist_ok=True)

        info: dict[str, Any] = {
            "name": name, "engine": engine, "required": required, "status": "failed",
            "out_dir": str(stage_out), "work_dir": str(stage_work), "plan_path": None,
            "command": None, "returncode": None, "elapsed_s": None, "result_path": None,
            "error": None, "warnings": [], "result": None, "cleaned_csv": None,
        }
        try:
            if engine == "sql":
                result = _run_sql_stage(
                    spec, case_path, case_dir, workflow_dir, out_dir, work_dir, case_id,
                    stage_out, stage_work, idx,
                )
                info["status"] = result.get("status", "failed")
                info["result"] = result
                info["elapsed_s"] = 0.0
                info["result_path"] = stage_out / "result.json"
                stage_result_path = stage_out / "result.json"
                _write_json(stage_result_path, result)
                run_log.append(f"[{_now()}] stage {name} engine=sql status={info['status']}")
            else:
                plan, original_plan_path, plan_errors = _stage_plan_file(
                    spec, workflow_dir, case_dir, out_dir, stage_work, name,
                )
                plan_dir = original_plan_path.parent if original_plan_path else None
                search_dirs = _stage_plan_search_dirs(workflow_dir, case_dir, plan_dir, out_dir)

                # Resolve known input paths while preserving the plan's meaning.
                plan = _resolve_plan_paths(plan, search_dirs)

                # Stage-level contract checks are intentionally neutralized.
                # The original contract is checked once against the merged result.
                plan["output_contract"] = {}
                plan.setdefault("case_id", case_id)

                if spec.get("source_override") is not None:
                    src_path = _find_input_path(spec.get("source_override"), [out_dir, workflow_dir, case_dir, stage_out])
                    if src_path is None or not Path(src_path).exists():
                        raise FileNotFoundError(f"source_override not found: {spec.get('source_override')!r}")
                    if engine == "clean":
                        _set_source(plan, Path(src_path))
                    else:
                        _set_source(plan, Path(src_path))
                    info["warnings"].append(f"source overridden: {src_path}")
                elif engine in {"stats", "figures"}:
                    use_cleaned = spec.get("use_cleaned")
                    if use_cleaned:
                        chosen_name = use_cleaned if isinstance(use_cleaned, str) and use_cleaned not in {"true", "false"} else (
                            clean_stage_names[-1] if clean_stage_names else None
                        )
                        cleaned = clean_csvs.get(chosen_name) if chosen_name else None
                        if cleaned is None and clean_stage_names:
                            cleaned = clean_csvs.get(clean_stage_names[-1])
                        if cleaned is None or not Path(cleaned).exists():
                            raise FileNotFoundError(
                                "use_cleaned requested but no successful clean stage/cleaned.csv was found"
                            )
                        _set_source(plan, Path(cleaned))
                        info["warnings"].append(f"source set to cleaned data from stage {chosen_name}: {cleaned}")

                resolved_plan_path = stage_work / "resolved_plan.json"
                _write_json(resolved_plan_path, plan)
                info["plan_path"] = str(resolved_plan_path)
                cmd = [
                    python, str(HERE / ENGINE_SCRIPT[engine]), ENGINE_COMMAND[engine],
                    "--case", str(case_path), "--plan", str(resolved_plan_path),
                    "--out", str(stage_out), "--work", str(stage_work),
                ]
                rc, stdout, stderr, elapsed = _run_command(cmd, cwd=case_dir, env=env)
                info["command"] = cmd
                info["returncode"] = rc
                info["elapsed_s"] = elapsed
                _write_text(stage_work / "stdout.log", stdout)
                _write_text(stage_work / "stderr.log", stderr)
                stage_result_path = stage_out / "result.json"
                info["result_path"] = stage_result_path
                if stage_result_path.exists():
                    result = _read_json(stage_result_path)
                    if isinstance(result, Mapping):
                        info["result"] = result
                        info["status"] = str(result.get("status") or ("completed" if rc == 0 else "failed"))
                    else:
                        info["error"] = "stage result.json is not an object"
                else:
                    info["error"] = f"stage did not produce {stage_result_path}; returncode={rc}"
                run_log.append(
                    f"[{_now()}] stage {name} engine={engine} status={info['status']} rc={rc} elapsed={elapsed}s"
                )
                if stderr.strip():
                    info["warnings"].append("stderr: " + stderr.strip()[-1500:])
                # Preserve the original and resolved plan for evidence.
                if original_plan_path is not None:
                    info["original_plan_path"] = str(original_plan_path)
                if engine == "clean" and info["result"]:
                    cleaned = _stage_output_rel(info["result"], ["cleaned.csv", "cleaned_data.csv", "cleaned_table"], stage_out)
                    if cleaned is None:
                        cleaned = _stage_file(stage_out, "cleaned.csv")
                    if cleaned is not None:
                        info["cleaned_csv"] = str(cleaned)
                        clean_csvs[name] = cleaned
                    clean_stage_names.append(name)
                if info["result"] and isinstance(info["result"], Mapping):
                    # also save the resolved plan in the stage directory for convenience
                    _write_json(stage_out / "stage_plan.json", plan)
        except Exception as exc:
            info["status"] = "failed"
            info["error"] = f"{type(exc).__name__}: {exc}"
            run_log.append(f"[{_now()}] stage {name} failed: {info['error']}")
            if info["result"] is None:
                info["result"] = {
                    "schema_version": f"analysis-forge-{engine}-stage/1",
                    "case_id": case_id,
                    "status": "failed",
                    "error": info["error"],
                    "verification": {"passed": False, "checks": []},
                    "uncertainties": [{"code": "stage_execution_failed", "detail": info["error"]}],
                    "limitations": [],
                    "output_contract": {},
                    "outputs": {"files": [], "by_path": {}},
                }
            info["result_path"] = stage_out / "result.json"
            try:
                _write_json(info["result_path"], info["result"])
            except Exception:
                pass
        stage_infos.append(info)
        if info["status"] != "completed" and info["result"] is None:
            info["status"] = "failed"

    # ------------------------------------------------------------------
    # Merge stage results into the final result
    # ------------------------------------------------------------------
    stage_results: dict[str, Any] = {}
    for info in stage_infos:
        if isinstance(info.get("result"), Mapping):
            stage_results[info["name"]] = info["result"]

    def first_for(engine: str) -> dict[str, Any] | None:
        for info in stage_infos:
            if info["engine"] == engine and isinstance(info.get("result"), Mapping):
                return dict(info["result"])
        return None

    clean_result = first_for("clean")
    stats_result = first_for("stats")
    figure_result = first_for("figures")
    sql_result = first_for("sql")

    def safe_get(obj: Any, *paths: Sequence[str], default: Any = None) -> Any:
        for path in paths:
            cur = obj
            ok = True
            for part in path.split("."):
                if isinstance(cur, Mapping) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            if ok and cur is not None:
                return cur
        return default

    # Stage priorities for promoted fields: statistics/figures are usually
    # the richest for shared names such as data_quality/assumptions.
    stage_priority = []
    for engine in ("stats", "figures", "clean", "sql"):
        for info in stage_infos:
            if info["engine"] == engine and isinstance(info.get("result"), Mapping):
                stage_priority.append(info)

    final: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA,
        "case_id": case_id,
        "title": case_data.get("title") if isinstance(case_data, Mapping) else None,
        "status": "partial",
        "generated_at": _now(),
        "workflow_plan": "workflow_plan.json",
        "report": "report.md",
        "report_path": "report.md",
        "verification_file": "verification.json",
        "run_log": "run.log",
        "workflow_manifest": "workflow_manifest.json",
        "case_snapshot": "case_snapshot.json",
        "task_snapshot": "task_snapshot.md" if (case_dir / "task.md").exists() else None,
        "required_fields": _contract_fields(contract),
        "required_files": _contract_files(contract),
        "output_contract": contract,
        "contract_gaps": [],
        "contract_field_sources": {},
        "pipeline": {
            "engine": "analysis_forge",
            "version": VERSION,
            "schema": PLAN_SCHEMA,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "case_path": str(case_path),
            "out_dir": str(out_dir),
            "work_dir": str(work_dir),
            "workflow_plan_path": str(workflow_plan_path),
            "contract_source": contract_source,
            "stage_order": [s["name"] for s in workflow["stages"]],
            "stage_policy": "stage engines run with empty stage-level output contracts; final contract checked by analysis_forge",
        },
        "stages": {},
        "workflow": {
            "name": "multistep-analysis",
            "report": workflow.get("report") or {},
            "contract_map": workflow.get("contract_map") or {},
            "file_map": workflow.get("file_map") or {},
        },
        "sources": {
            "case_path": str(case_path),
            "case_sha256": _sha256_file(case_path),
            "task_path": str(case_dir / "task.md") if (case_dir / "task.md").exists() else None,
            "task_sha256": _sha256_file(case_dir / "task.md") if (case_dir / "task.md").exists() else None,
            "stage_sources": {},
        },
        "rules": [],
        "uncertainties": [],
        "limitations": [],
        "change_records": [],
        "code": [],
        "stages_summary": {},
        "summary": {},
    }
    # Full stage results and convenience aliases.
    final["stages"] = stage_results
    final["cleaning"] = clean_result
    final["analysis"] = stats_result
    final["visualization"] = figure_result
    final["sql"] = sql_result

    # Promote non-conflicting top-level fields from stage results.  The stage
    # result files remain the detailed evidence; this makes common contract
    # field names available without hand-editing result.json.
    for info in stage_priority:
        result = info.get("result")
        if not isinstance(result, Mapping):
            continue
        for key, val in result.items():
            if key in PROTECTED_FINAL_KEYS or key in final:
                continue
            final[key] = val
            final["contract_field_sources"][key] = f"stage:{info['name']}.{key}"

    # Common convenience aliases used by prior / future contracts.
    final["captions"] = []
    final["caption"] = None
    if figure_result is not None:
        final["captions"] = figure_result.get("captions") or []
        final["caption"] = figure_result.get("caption") or (final["captions"][0].get("caption") if final["captions"] else None)
        if final.get("figures") is None:
            final["figures"] = figure_result.get("figures")
    if stats_result is not None:
        final.setdefault("analyses", stats_result.get("analyses"))
        final.setdefault("assumptions", stats_result.get("assumptions"))
        final.setdefault("effect_sizes", stats_result.get("effect_sizes"))
        final.setdefault("data_quality", stats_result.get("data_quality"))
    if clean_result is not None:
        for k in ("cleaned_rows", "missing_cells", "duplicate_rows_removed", "outlier_flag_cells", "quality"):
            if k in clean_result and k not in final:
                final[k] = clean_result[k]
    if isinstance(final.get("data_quality"), Mapping) and clean_result is not None:
        # Keep the cleaning quality under a separate key for transparency.
        final["cleaning_quality"] = clean_result.get("quality")

    # Unified summary.
    clean_summary = clean_result.get("summary") if isinstance(clean_result, Mapping) and isinstance(clean_result.get("summary"), Mapping) else {}
    stats_summary = stats_result.get("summary") if isinstance(stats_result, Mapping) and isinstance(stats_result.get("summary"), Mapping) else {}
    fig_summary = figure_result.get("summary") if isinstance(figure_result, Mapping) and isinstance(figure_result.get("summary"), Mapping) else {}
    sql_summary = sql_result.get("summary") if isinstance(sql_result, Mapping) and isinstance(sql_result.get("summary"), Mapping) else {}

    def first_num(*vals: Any) -> Any:
        for v in vals:
            if v is not None:
                return v
        return None

    stage_statuses = {info["name"]: info.get("status", "failed") for info in stage_infos}
    summary = {
        "stages_total": len(stage_infos),
        "stages_completed": sum(1 for x in stage_statuses.values() if x == "completed"),
        "stages_partial": sum(1 for x in stage_statuses.values() if x == "partial"),
        "stages_failed": sum(1 for x in stage_statuses.values() if x in {"failed", "error"}),
        "stage_statuses": stage_statuses,
        "required_stages": [info["name"] for info in stage_infos if info.get("required")],
        "optional_stages": [info["name"] for info in stage_infos if not info.get("required")],
        "rows_input": first_num(clean_summary.get("rows_in"), stats_summary.get("rows_input"), fig_summary.get("rows_input")),
        "rows_after_clean": first_num(clean_summary.get("rows_out"), stats_summary.get("rows_after_prep"), fig_summary.get("rows_after_prep")),
        "fields": first_num(clean_summary.get("fields")),
        "missing_cells": first_num(clean_summary.get("missing_cells")),
        "duplicate_rows_removed": first_num(clean_summary.get("duplicate_rows_excluded"), clean_result.get("duplicate_rows_removed") if isinstance(clean_result, Mapping) else None),
        "outlier_flag_cells": first_num(clean_summary.get("outlier_flagged_cells"), clean_result.get("outlier_flag_cells") if isinstance(clean_result, Mapping) else None),
        "analyses_total": first_num(stats_summary.get("analyses_total")),
        "analyses_completed": first_num(stats_summary.get("analyses_completed")),
        "figures_total": first_num(fig_summary.get("figures_total")),
        "figures_completed": first_num(fig_summary.get("figures_completed")),
        "panels_total": first_num(fig_summary.get("panels_total")),
        "queries_total": first_num(sql_summary.get("queries_total")),
        "queries_completed": first_num(sql_summary.get("queries_completed")),
        "required_fields": _contract_fields(contract),
        "required_files": _contract_files(contract),
    }
    final["summary"] = summary
    # Durable scalar aliases.  The stage engines only add some of these when a
    # stage-level contract asks for them; the merged result makes them explicit
    # from the actual summary values.
    derived_aliases = {
        "cleaned_rows": summary.get("rows_after_clean"),
        "rows_after_clean": summary.get("rows_after_clean"),
        "rows_input": summary.get("rows_input"),
        "rows_after_prep": summary.get("rows_after_clean"),
        "missing_cells": summary.get("missing_cells"),
        "duplicate_rows_removed": summary.get("duplicate_rows_removed"),
        "outlier_flag_cells": summary.get("outlier_flag_cells"),
        "field_count": summary.get("fields"),
        "fields": summary.get("fields"),
        "figures_total": summary.get("figures_total"),
        "analyses_total": summary.get("analyses_total"),
        "queries_total": summary.get("queries_total"),
    }
    for alias, value in derived_aliases.items():
        if final.get(alias) is None and value is not None:
            final[alias] = value
            final["contract_field_sources"].setdefault(alias, "summary")
    if stats_result is not None:
        data_quality = stats_result.get("data_quality") if isinstance(stats_result, Mapping) else None
        if isinstance(data_quality, Mapping) and isinstance(data_quality.get("columns"), list):
            missing_sum = sum(int(c.get("missing") or 0) for c in data_quality["columns"] if isinstance(c, Mapping))
            if final.get("missing_cells") is None:
                final["missing_cells"] = missing_sum
                final["contract_field_sources"]["missing_cells"] = "stats.data_quality"
    final["stages_summary"] = {
        info["name"]: {
            "engine": info["engine"], "status": info.get("status"),
            "required": info.get("required"),
            "result": _rel_to(out_dir, Path(info["result_path"])) if info.get("result_path") else None,
            "elapsed_s": info.get("elapsed_s"),
            "error": info.get("error"),
            "warnings": info.get("warnings", []),
        } for info in stage_infos
    }

    # Collect sources/rules/uncertainties/limitations.
    for info in stage_infos:
        res = info.get("result")
        if not isinstance(res, Mapping):
            continue
        final["sources"]["stage_sources"][info["name"]] = res.get("sources")
        for rule in res.get("rules") or []:
            if isinstance(rule, Mapping):
                r = dict(rule)
                r.setdefault("stage", info["name"])
                final["rules"].append(r)
            else:
                final["rules"].append({"stage": info["name"], "rule": str(rule)})
        for u in res.get("uncertainties") or []:
            if isinstance(u, Mapping):
                u2 = dict(u)
                u2.setdefault("stage", info["name"])
                final["uncertainties"].append(u2)
            else:
                final["uncertainties"].append({"stage": info["name"], "detail": str(u)})
        for lim in res.get("limitations") or []:
            if lim is not None:
                text = str(lim)
                if text not in final["limitations"]:
                    final["limitations"].append(text)
        # change records from cleaning
        if info["engine"] == "clean" and (Path(info["out_dir"]) / "changes.csv").exists():
            final["change_records"].append("changes.csv")
    for lim in workflow.get("limitations") or []:
        if isinstance(lim, Mapping):
            final["limitations"].append(str(lim.get("detail") or lim))
        else:
            final["limitations"].append(str(lim))
    for stage in stage_infos:
        if stage.get("error"):
            final["uncertainties"].append({"code": "stage_error", "stage": stage["name"], "detail": stage["error"]})
    if not final["change_records"] and clean_result is None:
        final["change_records"] = []

    # Snapshot of the original case/task.
    _write_json(out_dir / "case_snapshot.json", case_data)
    task_path = case_dir / "task.md"
    if task_path.exists():
        shutil.copy2(task_path, out_dir / "task_snapshot.md")
    else:
        final["task_snapshot"] = None

    # ------------------------------------------------------------------
    # Copy common top-level artifacts and code/plans
    # ------------------------------------------------------------------
    common_files = {
        "clean": ["cleaned.csv", "raw_snapshot.csv", "audit.csv", "changes.csv", "record_status.csv",
                  "quality_report.json", "quality_report.md", "issue_counts.csv", "rules_applied.json"],
        "stats": ["analysis_results.csv", "assumption_checks.csv", "coefficients.csv", "posthoc.csv",
                  "data_quality.json", "cleaned_data.csv"],
        "figures": ["figure_plan.json", "source_snapshot.csv"],
        "sql": [],
    }
    for info in stage_infos:
        stage_out = Path(info["out_dir"])
        if info["engine"] in {"clean", "stats"}:
            for filename in common_files[info["engine"]]:
                src = stage_out / filename
                if src.exists() and src.is_file() and not (out_dir / filename).exists():
                    shutil.copy2(src, out_dir / filename)
        elif info["engine"] == "figures":
            for dirname in ("figures", "figure_data", "figure_map"):
                src = stage_out / dirname
                if src.is_dir():
                    shutil.copytree(src, out_dir / dirname, dirs_exist_ok=True)
            for filename in common_files["figures"]:
                src = stage_out / filename
                if src.exists() and not (out_dir / filename).exists():
                    shutil.copy2(src, out_dir / filename)

    # Copy the workflow plan into the result directory (source of truth).
    shutil.copy2(workflow_plan_path, out_dir / "workflow_plan.json")

    # Copy code/engines/plans for reproducibility.
    code_dir = out_dir / "code"
    code_dir.mkdir(parents=True, exist_ok=True)
    for script_name in ("analysis_forge.py", "science_clean.py", "stats_analysis.py", "stat_core.py", "figure_forge.py"):
        src = HERE / script_name
        if src.exists():
            shutil.copy2(src, code_dir / script_name)
    plans_dir = code_dir / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    for info in stage_infos:
        if info.get("plan_path") and Path(info["plan_path"]).exists():
            shutil.copy2(info["plan_path"], plans_dir / f"{info['name']}.json")
    _write_text(
        code_dir / "README.md",
        "# Reproduction code\n\n"
        "This directory contains the Analysis Forge wrapper, the three stage engines, "
        "the resolved stage plans, and the workflow plan saved at the result root.\n\n"
        "- `analysis_forge.py run --case <case.json> --plan <workflow_plan.json> --out <out> --work <work>` reruns the workflow.\n"
        "- Stage plans in `plans/` are the resolved plans actually executed; source paths point to the original input or cleaned data.\n"
        "- Per-stage outputs, logs, plans and verification results are under the corresponding stage directories.\n"
        "- Paths in the resolved plans reflect the original run environment; adjust them when moving to another machine.\n",
    )
    final["code"] = [
        "code/analysis_forge.py", "code/science_clean.py", "code/stats_analysis.py",
        "code/stat_core.py", "code/figure_forge.py", "code/README.md",
        "workflow_plan.json", "case_snapshot.json", "task_snapshot.md",
    ] + [f"code/plans/{info['name']}.json" for info in stage_infos if info.get("plan_path")]
    final["code"] = [p for p in final["code"] if (out_dir / p).exists()]

    # Source snapshot files are already copied from stages.  Record aliases.
    final["source_snapshot"] = "raw_snapshot.csv" if (out_dir / "raw_snapshot.csv").exists() else (
        "source_snapshot.csv" if (out_dir / "source_snapshot.csv").exists() else None
    )
    final["cleaned_data_file"] = "cleaned.csv" if (out_dir / "cleaned.csv").exists() else (
        "cleaned_data.csv" if (out_dir / "cleaned_data.csv").exists() else None
    )

    # ------------------------------------------------------------------
    # Build report sections and report
    # ------------------------------------------------------------------
    reports = _build_report_sections(final, stage_infos, workflow)
    final["reports"] = {k: v for k, v in reports.items() if k in REPORT_SECTION_ORDER}
    report_text = _render_report(final, reports, workflow, case_data)
    _write_text(out_dir / "report.md", report_text)

    # Captions file (combined).
    captions = final.get("captions") or []
    lines: list[str] = ["# Figure captions", ""]
    if not captions:
        lines.append("No figures were generated.")
    else:
        for cap in captions:
            if isinstance(cap, Mapping):
                fid = cap.get("figure_id") or cap.get("id") or ""
                title = cap.get("title") or ""
                text = cap.get("caption") or cap.get("text") or ""
                lines.append(f"## {fid} — {title}".strip(" —"))
                lines.append("")
                lines.append(str(text))
                lines.append("")
    _write_text(out_dir / "captions.md", "\n".join(lines).rstrip() + "\n")

    # ------------------------------------------------------------------
    # Contract mapping and required files
    # ------------------------------------------------------------------
    context: dict[str, Any] = {
        "case": case_data,
        "workflow_plan": workflow,
        "stages": stage_results,
        "result": final,
        "clean": clean_result,
        "stats": stats_result,
        "figures": figure_result,
        "sql": sql_result,
        "reports": reports,
        "summary": summary,
        "case_id": case_id,
    }
    contract_map = workflow.get("contract_map") or {}
    if isinstance(contract_map, Mapping):
        for field_name, spec in contract_map.items():
            value, missing = _resolve_value_spec(spec, context)
            if missing is not None:
                final["contract_gaps"].append(f"contract_map:{field_name} unresolved placeholder {missing!r}")
                continue
            final[str(field_name)] = value
            final["contract_field_sources"][str(field_name)] = "contract_map"
    else:
        final["contract_gaps"].append("contract_map is not an object")

    # Map required files requested by the contract or by the workflow plan.
    final["required_files"] = list(dict.fromkeys(list(_contract_files(contract)) + list(workflow.get("required_files") or [])))
    file_map = workflow.get("file_map") or {}
    if not isinstance(file_map, Mapping):
        file_map = {}
        final["contract_gaps"].append("file_map is not an object")

    def _copy_required_file(rel: str) -> tuple[bool, str]:
        if not isinstance(rel, str) or not rel.strip():
            return False, "empty required file name"
        target = out_dir / rel
        if target.exists() and target.is_file():
            return True, "present"
        # Explicit file_map: source can be relative to out or an absolute path.
        src_spec = file_map.get(rel)
        if isinstance(src_spec, Mapping):
            src_spec = src_spec.get("source") or src_spec.get("path")
        if isinstance(src_spec, str):
            src = _find_input_path(src_spec, [out_dir, workflow_dir, case_dir, out_dir])
            if src and src.exists() and src.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                return True, f"copied from file_map: {src_spec}"
        # Search stage output directories for an exact path and then basename.
        for info in stage_infos:
            stage_out = Path(info["out_dir"])
            candidates = [stage_out / rel]
            if "/" not in rel and "\\" not in rel:
                candidates.append(stage_out / Path(rel).name)
            else:
                candidates.append(stage_out / Path(rel).name)
            for cand in candidates:
                if cand.exists() and cand.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cand, target)
                    return True, f"copied from {info['name']}: {cand.relative_to(stage_out).as_posix()}"
        # Recursive basename search as a last resort, deterministic stage order.
        base = Path(rel).name
        for info in stage_infos:
            stage_out = Path(info["out_dir"])
            matches = sorted(stage_out.rglob(base))
            if matches:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(matches[0], target)
                return True, f"copied by basename from {info['name']}: {matches[0].relative_to(stage_out).as_posix()}"
        return False, "not found in any stage output"

    deferred = {"result.json", "verification.json"}
    for rel in final["required_files"]:
        if rel in deferred:
            continue
        ok, detail = _copy_required_file(rel)
        if not ok:
            final["contract_gaps"].append(f"required_file:{rel} missing ({detail})")

    # ------------------------------------------------------------------
    # Final checks, status and manifest
    # ------------------------------------------------------------------
    checks: list[dict[str, Any]] = []
    for info in stage_infos:
        res = info.get("result") if isinstance(info.get("result"), Mapping) else {}
        ver = res.get("verification") if isinstance(res, Mapping) else None
        passed = bool(isinstance(ver, Mapping) and ver.get("passed"))
        if not isinstance(ver, Mapping):
            passed = info.get("status") == "completed"
        checks.append({
            "id": f"stage:{info['name']}:verification", "passed": passed,
            "detail": f"engine={info['engine']} status={info.get('status')} verification={bool(passed)}",
        })
        if info.get("required") and info.get("status") != "completed":
            checks.append({
                "id": f"stage:{info['name']}:required_completed", "passed": False,
                "detail": info.get("error") or f"status={info.get('status')}",
            })
        elif info.get("required"):
            checks.append({"id": f"stage:{info['name']}:required_completed", "passed": True, "detail": "completed"})

    checks.append({"id": "case_id", "passed": bool(final.get("case_id")), "detail": final.get("case_id")})
    checks.append({"id": "stages_present", "passed": len(stage_infos) > 0, "detail": f"{len(stage_infos)} stages"})
    checks.append({"id": "report_exists", "passed": (out_dir / "report.md").exists() and (out_dir / "report.md").stat().st_size > 0,
                   "detail": "report.md" if (out_dir / "report.md").exists() else "missing"})
    checks.append({"id": "captions_exists", "passed": (out_dir / "captions.md").exists(), "detail": "captions.md"})

    # Placeholders for keys that are produced after this point.  They are real
    # fields in the final result; contract presence checks must not flag them
    # merely because verification/manifest writing happens at the end.
    final.setdefault("verification", {"passed": False, "checks": []})
    final.setdefault("verification_passed", False)
    final.setdefault("outputs", {"files": [], "by_path": {}})
    final.setdefault("output_files", [])
    final.setdefault("stage_files", {})

    # Remove contract-map/file gaps? Recompute contract fields.
    required_fields = final["required_fields"]
    missing_fields = [f for f in required_fields if f not in final or final.get(f) is None]
    if missing_fields:
        for f in missing_fields:
            if f not in final["contract_gaps"]:
                final["contract_gaps"].append(f"required_field:{f} missing")
    checks.append({"id": "contract_fields", "passed": not missing_fields,
                   "detail": "missing: " + ", ".join(missing_fields) if missing_fields else "all present"})

    required_files = final["required_files"]
    missing_files = []
    for rel in required_files:
        if rel in deferred:
            continue
        if not (out_dir / rel).exists():
            missing_files.append(rel)
    checks.append({"id": "contract_files", "passed": not missing_files,
                   "detail": "missing: " + ", ".join(missing_files) if missing_files else "all present"})

    template_missing = list(final.get("report_template_missing") or [])
    checks.append({"id": "report_template", "passed": not template_missing,
                   "detail": "no template errors" if not template_missing else "; ".join(str(x) for x in template_missing)})
    checks.append({"id": "report_placeholders", "passed": "{{" not in report_text and "[UNRESOLVED:" not in report_text,
                   "detail": "no unresolved placeholders" if "{{" not in report_text and "[UNRESOLVED:" not in report_text else "unresolved placeholders in report"})
    checks.append({"id": "code_present", "passed": (out_dir / "code").is_dir() and (out_dir / "workflow_plan.json").exists(),
                   "detail": "code/ and workflow_plan.json"})
    checks.append({"id": "stage_results_present", "passed": all(
            info.get("result_path") and Path(info["result_path"]).exists() for info in stage_infos
        ), "detail": "all stage result files"})
    # Stage-level required failures are already represented; final partial is
    # honest if any required stage is not completed.
    required_failed = any(info.get("required") and info.get("status") != "completed" for info in stage_infos)
    optional_failed = any((not info.get("required")) and info.get("status") != "completed" for info in stage_infos)
    if optional_failed:
        final["uncertainties"].append({
            "code": "optional_stage_failed",
            "detail": "One or more optional stages did not complete; see summary.stage_statuses.",
        })
    final_passed = (not required_failed and not missing_fields and not missing_files and
                    "{{" not in report_text and "[UNRESOLVED:" not in report_text and not template_missing)
    checks.append({"id": "final_status", "passed": final_passed,
                   "detail": "required stages completed, contract satisfied, report rendered" if final_passed
                   else "required stage or contract issue; result is partial"})
    if required_failed:
        completed_any = any(info.get("status") in {"completed", "partial"} for info in stage_infos)
        final["status"] = "partial" if completed_any else "failed"
    elif final_passed:
        final["status"] = "completed"
    else:
        final["status"] = "partial"
    final["verification_passed"] = final["status"] == "completed"
    final["verification"] = {
        "passed": final["status"] == "completed",
        "checks": checks,
        "stage_verifications": {
            info["name"]: (info.get("result") or {}).get("verification") if isinstance(info.get("result"), Mapping) else None
            for info in stage_infos
        },
    }
    final["contract_gaps"] = list(dict.fromkeys(final["contract_gaps"]))
    final["uncertainties"].extend({"code": "contract_gaps", "detail": gap} for gap in final["contract_gaps"] if "contract" in gap)

    # Update stage summary with the final status.
    final["summary"]["status"] = final["status"]
    final["summary"]["contract_gaps"] = len(final["contract_gaps"])

    # Rebuild the report and stabilize the status.  A template can contain
    # placeholders for fields that only become available after the final merge
    # (e.g. contract_map fields or result.status); rendering is repeated until
    # the report and the status agree.  Stale "missing" diagnostics from the
    # first (provisional) render are cleared before the final render.
    for _render_pass in range(4):
        final.pop("report_template_missing", None)
        reports = _build_report_sections(final, stage_infos, workflow)
        final["reports"] = {k: v for k, v in reports.items() if k in REPORT_SECTION_ORDER}
        context["result"] = final
        report_text = _render_report(final, reports, workflow, case_data)
        _write_text(out_dir / "report.md", report_text)

        late_template_errors = list(final.get("report_template_missing") or [])
        for chk in final["verification"]["checks"]:
            if chk.get("id") == "report_template":
                chk["passed"] = not late_template_errors
                chk["detail"] = "no template errors" if not late_template_errors else "; ".join(str(x) for x in late_template_errors)
            if chk.get("id") == "report_placeholders":
                bad = "{{" in report_text or "[UNRESOLVED:" in report_text
                chk["passed"] = not bad
                chk["detail"] = "unresolved placeholders in report" if bad else "no unresolved placeholders"
        if late_template_errors:
            for err in late_template_errors:
                entry = {"code": "report_template", "detail": str(err)}
                if entry not in final["uncertainties"]:
                    final["uncertainties"].append(entry)

        other_checks_ok = all(
            chk.get("passed") for chk in final["verification"]["checks"]
            if chk.get("id") != "final_status"
        )
        if required_failed:
            completed_any = any(info.get("status") in {"completed", "partial"} for info in stage_infos)
            new_status = "partial" if completed_any else "failed"
        else:
            new_status = "completed" if other_checks_ok else "partial"
        previous_status = final["status"]
        final["status"] = new_status
        final["verification"]["passed"] = new_status == "completed"
        final["verification_passed"] = new_status == "completed"
        final["summary"]["status"] = new_status
        final["summary"]["contract_gaps"] = len(final["contract_gaps"])
        for chk in final["verification"]["checks"]:
            if chk.get("id") == "final_status":
                chk["passed"] = new_status == "completed"
                chk["detail"] = (
                    "required stages completed, contract satisfied, report rendered"
                    if new_status == "completed"
                    else "required stage, contract, report, or verification issue; result is partial"
                )
        if new_status == previous_status:
            break

    # Write the run log before computing the manifest so it is included in the
    # artifact inventory.
    run_log.extend([
        f"[{_now()}] stages={stage_statuses}",
        f"[{_now()}] final_status={final['status']} contract_gaps={len(final['contract_gaps'])}",
        f"[{_now()}] report=report.md result=result.json verification=verification.json",
    ])
    _write_text(out_dir / "run.log", "\n".join(run_log) + "\n")

    # Write the workflow manifest, then compute the final artifact inventory.
    workflow_manifest = {
        "schema_version": "analysis-forge-workflow-manifest/1",
        "case_id": case_id,
        "status": final["status"],
        "generated_at": _now(),
        "workflow_plan": str(workflow_plan_path),
        "stages": [
            {
                "name": info["name"], "engine": info["engine"], "required": info["required"],
                "status": info["status"], "command": info.get("command"),
                "returncode": info.get("returncode"), "elapsed_s": info.get("elapsed_s"),
                "result": _rel_to(out_dir, Path(info["result_path"])) if info.get("result_path") else None,
                "plan": _rel_to(out_dir, Path(info["plan_path"])) if info.get("plan_path") else None,
                "error": info.get("error"), "warnings": info.get("warnings"),
            } for info in stage_infos
        ],
        "output_contract": contract,
        "required_fields": required_fields,
        "required_files": required_files,
        "contract_gaps": final["contract_gaps"],
    }
    _write_json(out_dir / "workflow_manifest.json", workflow_manifest)
    final["workflow_manifest"] = "workflow_manifest.json"

    by_path = {}
    for p in sorted(p for p in out_dir.rglob("*") if p.is_file()):
        rel = p.relative_to(out_dir).as_posix()
        if rel in {"result.json", "verification.json"}:
            continue
        by_path[rel] = {"bytes": p.stat().st_size, "sha256": _sha256_file(p)}
    final["outputs"] = {
        "files": sorted(by_path.keys()),
        "by_path": by_path,
        "result_json": "result.json",
        "verification": "verification.json",
    }
    final["output_files"] = sorted(by_path.keys())
    final["verification"]["report_placeholders_passed"] = "{{" not in report_text and "[UNRESOLVED:" not in report_text

    # Write result.json once, then verification.json with the final result hash.
    _write_json(out_dir / "result.json", final)
    verification = dict(final["verification"])
    verification["result_sha256"] = _sha256_file(out_dir / "result.json")
    verification["generated_at"] = _now()
    _write_json(out_dir / "verification.json", verification)

    return final


def _rel_to(base: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(base).resolve()).as_posix()
    except Exception:
        return str(path)


def _read_stage_report(stage_out: Path, candidates: Sequence[str]) -> str:
    for name in candidates:
        p = stage_out / name
        if p.exists() and p.is_file():
            try:
                return p.read_text(encoding="utf-8-sig")
            except Exception:
                continue
    return ""


def _build_report_sections(final: Mapping[str, Any], stage_infos: Sequence[Mapping[str, Any]],
                           workflow: Mapping[str, Any]) -> dict[str, str]:
    reports: dict[str, str] = {}
    # summary
    lines = ["## Workflow summary", "", "| Stage | Engine | Required | Status |", "|---|---|---:|---|"]
    for info in stage_infos:
        lines.append(f"| {info['name']} | {info['engine']} | {'yes' if info.get('required') else 'no'} | {info.get('status')} |")
    s = final.get("summary") or {}
    if isinstance(s, Mapping) and s:
        rows = []
        for k in ("rows_input", "rows_after_clean", "missing_cells", "duplicate_rows_removed",
                  "outlier_flag_cells", "analyses_total", "figures_total", "panels_total",
                  "queries_total", "queries_completed"):
            if s.get(k) is not None:
                rows.append(f"- **{k.replace('_', ' ')}:** {_fmt(s.get(k))}")
        if rows:
            lines.extend(["", *rows])
    reports["summary"] = "\n".join(lines).strip() + "\n"

    # cleaning native report
    clean_sections = []
    clean_infos = [i for i in stage_infos if i["engine"] == "clean"]
    for info in clean_infos:
        native = _read_stage_report(Path(info["out_dir"]), ["quality_report.md"])
        if native:
            clean_sections.append(f"### Cleaning stage: {info['name']}\n\n{native}")
        else:
            res = info.get("result") or {}
            clean_sections.append(f"### Cleaning stage: {info['name']}\n\n" + _fmt(res.get("summary")))
    reports["clean"] = "\n\n".join(clean_sections) if clean_sections else "No cleaning stage was run.\n"

    # stats native reports
    stats_sections = []
    for info in [i for i in stage_infos if i["engine"] == "stats"]:
        native = _read_stage_report(Path(info["out_dir"]), ["report.md"])
        if native:
            stats_sections.append(native)
        else:
            res = info.get("result") or {}
            stats_sections.append(f"### Statistical stage: {info['name']}\n\n" + _fmt(res.get("summary")))
    reports["stats"] = "\n\n".join(stats_sections) if stats_sections else "No statistical stage was run.\n"

    # figures description and captions
    fig_lines = []
    for info in [i for i in stage_infos if i["engine"] == "figures"]:
        res = info.get("result") or {}
        figs = res.get("figures") if isinstance(res, Mapping) else None
        for fig in figs or []:
            if not isinstance(fig, Mapping):
                continue
            fid = fig.get("id") or "Figure"
            title = fig.get("caption_title") or fig.get("title") or ""
            files = fig.get("files") or {}
            file_list = ", ".join(f"{k}: `{v}`" for k, v in files.items()) if isinstance(files, Mapping) else ""
            fig_lines.append(f"### {fid} — {title}")
            if file_list:
                fig_lines.append(f"\n- Files: {file_list}")
            if fig.get("caption"):
                fig_lines.append(f"\n{fig.get('caption')}")
        # if no figures list, include native captions.md if any
        if not any(isinstance(f, Mapping) for f in (figs or [])):
            native = _read_stage_report(Path(info["out_dir"]), ["captions.md"])
            if native:
                fig_lines.append(native)
    reports["figures"] = "\n\n".join(fig_lines) if fig_lines else "No figure stage was run.\n"

    # SQL
    sql_lines = []
    for info in [i for i in stage_infos if i["engine"] == "sql"]:
        res = info.get("result") or {}
        sql_lines.append(f"### SQL stage: {info['name']}")
        database = (res.get("sources") or {}).get("database") if isinstance(res, Mapping) else None
        if database:
            sql_lines.append(f"\n- Database: `{database}`")
        tables = ((res.get("schema") or {}).get("tables") or []) if isinstance(res, Mapping) else []
        if tables:
            sql_lines.append(f"- Schema: {len(tables)} table(s)/view(s)")
        for q in (res.get("queries") or []) if isinstance(res, Mapping) else []:
            if not isinstance(q, Mapping):
                continue
            sql_lines.append(f"\n#### Query {q.get('id')}")
            if q.get("description"):
                sql_lines.append(str(q.get("description")))
            if q.get("sql"):
                sql_lines.append(f"\n```sql\n{q.get('sql')}\n```")
            if q.get("error"):
                sql_lines.append(f"\n- Error: {q.get('error')}")
            else:
                sql_lines.append(f"\n- Rows: {q.get('row_count')}")
                if q.get("output"):
                    sql_lines.append(f"- Output: `{q.get('output')}`")
                if q.get("preview"):
                    sql_lines.append(f"- Preview: `{_fmt(q.get('preview'))}`")
    reports["sql"] = "\n\n".join(sql_lines) if sql_lines else "No SQL stage was run.\n"

    # Evidence
    evidence = ["## Evidence and reproducibility", ""]
    evidence.append("- The unified result is derived from the stage results under the stage directories.")
    evidence.append("- Stage engines ran with empty stage-level output contracts; the original output contract is checked by Analysis Forge.")
    for name, meta in (final.get("stages_summary") or {}).items():
        if isinstance(meta, Mapping):
            evidence.append(f"- Stage **{name}** ({meta.get('engine')}): status={meta.get('status')}, result=`{meta.get('result')}`")
    for rel in ("case_snapshot.json", "task_snapshot.md", "workflow_plan.json", "workflow_manifest.json", "run.log", "verification.json"):
        if (Path(final.get("pipeline", {}).get("out_dir", "")) / rel).exists():
            evidence.append(f"- `{rel}`")
    # The out dir is not always stored in pipeline; keep the list generic.
    if not evidence[-1].startswith("- `"):
        evidence.extend([
            "- `case_snapshot.json` and `task_snapshot.md` preserve the inputs.",
            "- `workflow_plan.json` and `workflow_manifest.json` capture the declared and actual steps.",
            "- `verification.json` summarizes final checks; `run.log` records execution.",
        ])
    evidence.append("- Code, engines, resolved stage plans and execution logs are in `code/` and the stage directories.")
    reports["evidence"] = "\n".join(evidence).strip() + "\n"

    # Limitations
    lim_lines = ["## Limitations and uncertainty", ""]
    u = final.get("uncertainties") or []
    lim = final.get("limitations") or []
    if u:
        lim_lines.append("### Uncertainties")
        for item in u[:40]:
            if isinstance(item, Mapping):
                lim_lines.append(f"- **{item.get('code', 'uncertainty')}**: {item.get('detail') or _fmt(item)}")
            else:
                lim_lines.append(f"- {item}")
    else:
        lim_lines.append("- No engine-reported uncertainties.")
    if lim:
        lim_lines.append("")
        lim_lines.append("### Limitations")
        for item in lim:
            lim_lines.append(f"- {item}")
    if final.get("contract_gaps"):
        lim_lines.append("")
        lim_lines.append("### Contract gaps")
        for gap in final.get("contract_gaps") or []:
            lim_lines.append(f"- {gap}")
    reports["limitations"] = "\n".join(lim_lines).strip() + "\n"
    return reports


def _auto_report(final: Mapping[str, Any], reports: Mapping[str, str]) -> str:
    title = final.get("title") or final.get("case_id") or "Analysis report"
    lines = [f"# {title}", "", f"- Case ID: `{final.get('case_id')}`",
             f"- Status: `{final.get('status')}`", f"- Generated: {final.get('generated_at')}", ""]
    for sec in REPORT_SECTION_ORDER:
        text = reports.get(sec)
        if not text:
            continue
        lines.append(text.rstrip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _render_report(final: Mapping[str, Any], reports: Mapping[str, str],
                   workflow: Mapping[str, Any], case_data: Any) -> str:
    cfg = workflow.get("report") or {}
    report_cfg = cfg if isinstance(cfg, Mapping) else {}
    auto_text = _auto_report(final, reports)
    template = report_cfg.get("template_path")
    if isinstance(template, str) and template.strip():
        base = _find_input_path(template, [Path(final.get("pipeline", {}).get("workflow_plan_path", ".")).parent, Path(final.get("pipeline", {}).get("case_path", ".")).parent, Path.cwd()])
        if base and base.exists():
            context = {
                "case": case_data, "result": final, "stages": final.get("stages"),
                "reports": reports, "summary": final.get("summary"),
                "clean": final.get("clean") or final.get("cleaning"),
                "stats": final.get("stats") or final.get("analysis"),
                "figures": final.get("figures_stage") or final.get("visualization"),
                "sql": final.get("sql"),
                "workflow": workflow,
            }
            text, missing = _render_text(base.read_text(encoding="utf-8-sig"), context)
            if missing:
                final.setdefault("report_template_missing", [])
                final["report_template_missing"] = sorted(set((final.get("report_template_missing") or []) + missing))
            if report_cfg.get("append_evidence", True):
                text = text.rstrip() + "\n\n" + reports.get("evidence", "")
            if report_cfg.get("append_limitations", True):
                text = text.rstrip() + "\n\n" + reports.get("limitations", "")
            return text.rstrip() + "\n"
        # Missing template: keep auto report and record a gap.
        final.setdefault("report_template_missing", [])
        final["report_template_missing"].append(f"template not found: {template}")
        # continue with fallback
    # Auto report with optional preamble/notes from the workflow plan.
    preamble = report_cfg.get("preamble")
    notes = report_cfg.get("notes")
    if preamble:
        auto_text = str(preamble).rstrip() + "\n\n" + auto_text
    if notes:
        auto_text = auto_text.rstrip() + "\n\n## Notes\n\n" + "\n".join(f"- {n}" for n in notes) + "\n"
    return auto_text.rstrip() + "\n"


# ---------------------------------------------------------------------------
# Verification CLI
# ---------------------------------------------------------------------------

def verify_result(case_path: Path, result_path: Path, out_path: Path | None = None) -> dict[str, Any]:
    case_path = Path(case_path).resolve()
    result_path = Path(result_path).resolve()
    out_dir = result_path.parent
    case_data = _read_json(case_path)
    result = _read_json(result_path)
    contract, _ = _find_contract(case_path, case_data)
    checks: list[dict[str, Any]] = []
    checks.append({"id": "case_id", "passed": result.get("case_id") == _find_case_id(case_path, case_data, {}),
                   "detail": result.get("case_id")})
    checks.append({"id": "result_object", "passed": isinstance(result, Mapping), "detail": type(result).__name__})
    fields = _contract_fields(contract)
    missing = [f for f in fields if f not in result or result.get(f) is None]
    checks.append({"id": "contract_fields", "passed": not missing, "detail": "missing: " + ", ".join(missing) if missing else "all present"})
    files = _contract_files(contract)
    missing_files = []
    for rel in files:
        if not (out_dir / rel).exists():
            missing_files.append(rel)
    checks.append({"id": "contract_files", "passed": not missing_files, "detail": "missing: " + ", ".join(missing_files) if missing_files else "all present"})
    # stage checks
    stages = result.get("stages") if isinstance(result.get("stages"), Mapping) else {}
    checks.append({"id": "stages_present", "passed": bool(stages), "detail": f"{len(stages)} stage result(s)"})
    # stage result files listed in stage summaries
    for name, meta in (result.get("stages_summary") or {}).items():
        if not isinstance(meta, Mapping):
            continue
        rel = meta.get("result")
        checks.append({"id": f"stage_file:{name}", "passed": bool(rel and (out_dir / rel).exists()),
                       "detail": rel})
        res_path = out_dir / rel if rel else None
        if res_path and res_path.exists():
            try:
                sres = _read_json(res_path)
                checks.append({"id": f"stage_verification:{name}",
                               "passed": bool(((sres.get("verification") or {}).get("passed"))),
                               "detail": "stage verification"})
            except Exception as exc:
                checks.append({"id": f"stage_read:{name}", "passed": False, "detail": str(exc)})
    # report/captions
    for rel in ("report.md", "captions.md"):
        checks.append({"id": f"file:{rel}", "passed": (out_dir / rel).exists(), "detail": rel})
    # file manifest hashes
    manifest = result.get("outputs") if isinstance(result.get("outputs"), Mapping) else {}
    by_path = manifest.get("by_path") if isinstance(manifest, Mapping) else {}
    bad_hashes = []
    for rel, meta in (by_path or {}).items():
        p = out_dir / rel
        if not p.exists():
            bad_hashes.append(f"{rel} missing")
        elif isinstance(meta, Mapping) and meta.get("sha256") and _sha256_file(p) != meta.get("sha256"):
            bad_hashes.append(f"{rel} hash mismatch")
    checks.append({"id": "artifact_hashes", "passed": not bad_hashes,
                   "detail": "all match" if not bad_hashes else "; ".join(bad_hashes[:20])})
    # no unresolved placeholders in result/report
    report_text = (out_dir / "report.md").read_text(encoding="utf-8-sig") if (out_dir / "report.md").exists() else ""
    placeholders = "{{" in report_text
    checks.append({"id": "report_placeholders", "passed": not placeholders, "detail": "none" if not placeholders else "unresolved"})
    passed = all(bool(c.get("passed")) for c in checks)
    verification = {"passed": passed, "checks": checks, "generated_at": _now(),
                    "result_sha256": _sha256_file(result_path), "case_id": result.get("case_id")}
    if out_path is not None:
        _write_json(Path(out_path), verification)
    return verification


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analysis Forge: run and verify multi-step scientific analysis workflows "
                    "(cleaning, statistics, figures and read-only SQLite queries).",
    )
    parser.add_argument("--version", action="version", version=f"analysis_forge {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="profile case files, contract and engine candidates")
    p_inspect.add_argument("--case", required=True)
    p_inspect.add_argument("--work", required=True)
    p_inspect.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="run a multi-stage workflow and write result.json/evidence")
    p_run.add_argument("--case", required=True)
    p_run.add_argument("--plan", required=True)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--work", required=True)
    p_run.add_argument("--json", action="store_true")

    p_verify = sub.add_parser("verify", help="re-check a finished result.json and its artifacts")
    p_verify.add_argument("--case", required=True)
    p_verify.add_argument("--result", required=True)
    p_verify.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            profile = command_inspect(Path(args.case), Path(args.work))
            print(json.dumps(profile, ensure_ascii=False, indent=2) if args.json else
                  f"case: {profile.get('case_path')}\ncase_id: {profile.get('case_id')}\n"
                  f"required_fields: {profile.get('required_fields')}\n"
                  f"required_files: {profile.get('required_files')}\n"
                  f"profile: {Path(args.work).resolve() / 'pipeline_profile.json'}")
            return 0
        if args.command == "run":
            result = run_workflow(Path(args.case), Path(args.plan), Path(args.out), Path(args.work))
            if args.json:
                print(json.dumps({
                    "case_id": result.get("case_id"),
                    "status": result.get("status"),
                    "verification_passed": result.get("verification_passed"),
                    "summary": result.get("summary"),
                    "contract_gaps": result.get("contract_gaps"),
                    "out": str(Path(args.out).resolve()),
                }, ensure_ascii=False, indent=2))
            else:
                print(f"case_id: {result.get('case_id')}")
                print(f"status: {result.get('status')}")
                print(f"verification_passed: {result.get('verification_passed')}")
                print("stages: " + ", ".join(f"{k}={v}" for k, v in (result.get("summary", {}).get("stage_statuses") or {}).items()))
                if result.get("contract_gaps"):
                    print("contract gaps: " + "; ".join(result["contract_gaps"]))
                print(f"outputs: {Path(args.out).resolve()}")
            return 0
        if args.command == "verify":
            verification = verify_result(Path(args.case), Path(args.result), Path(args.out) if args.out else None)
            print(json.dumps(verification, ensure_ascii=False, indent=2))
            return 0 if verification.get("passed") else 1
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        if os.environ.get("ANALYSIS_FORGE_DEBUG"):
            traceback.print_exc()
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
