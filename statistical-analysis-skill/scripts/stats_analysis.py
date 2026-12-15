#!/usr/bin/env python3
"""Reproducible statistical analysis workbench for the Playground Statistics Skill.

Uses pandas/numpy for data handling and an internal implementation of the
common sampling distributions so the core tests work without SciPy.  If SciPy
is available it is used for Shapiro-Wilk and other exact distribution
functions, with the internal implementation kept as a transparent fallback.
All bootstrap confidence intervals use a fixed seed for reproducibility.

Commands
--------
inspect    discover case inputs, CSV schemas and SQLite tables
run        execute an analysis plan and write result.json + evidence files
verify     re-check a finished result and its artifact manifest
"""
from __future__ import annotations

import argparse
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
import sys
import traceback
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

VERSION = "1.1.0"
PLAN_SCHEMA = "stats-analysis-plan/1"
RESULT_SCHEMA = "stats-analysis-result/1"

try:  # optional, never required
    from scipy import stats as _scipy_stats  # type: ignore

    SCIPY = True
except Exception:  # pragma: no cover - depends on runtime
    _scipy_stats = None
    SCIPY = False


class StatsError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# JSON / text / provenance helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return str(value)


def to_jsonable(obj: Any) -> Any:
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.ndarray,)):
        return [to_jsonable(x) for x in obj.tolist()]
    if isinstance(obj, (pd.Series,)):
        return [to_jsonable(x) for x in obj.tolist()]
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(x) for x in obj]
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, (dt.datetime, dt.date)):
        return obj.isoformat()
    return obj


def jdump(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(to_jsonable(obj), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def jload(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def safe_rel(path: Path, base: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
    except Exception:
        return str(Path(path).resolve())


def json_path_get(obj: Any, path: str | None) -> Any:
    if not path:
        return obj
    s = str(path).strip()
    if s.startswith("/"):
        tokens = [t.replace("~1", "/").replace("~0", "~") for t in s.lstrip("/").split("/")]
    else:
        tokens = []
        for part in re.split(r"\.(?![^\[]*\])", s):
            lead = re.match(r"^([^\[\]]+)", part)
            if lead:
                tokens.append(lead.group(1))
            for idx in re.findall(r"\[([^\]]*)\]", part):
                tokens.append(idx.strip("'\""))
    cur = obj
    for tok in tokens:
        if isinstance(cur, list):
            try:
                cur = cur[int(tok)]
            except Exception as exc:
                raise StatsError(f"JSON path {path!r}: cannot index list with {tok!r}") from exc
        elif isinstance(cur, Mapping):
            if tok not in cur:
                raise StatsError(f"JSON path {path!r}: key {tok!r} not found")
            cur = cur[tok]
        else:
            raise StatsError(f"JSON path {path!r}: cannot descend into {type(cur).__name__}")
    return cur


def walk_json(obj: Any, path: str = "", depth: int = 0, max_depth: int = 10) -> Iterable[tuple[str, Any]]:
    if depth > max_depth:
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, v
            yield from walk_json(v, p, depth + 1, max_depth)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            p = f"{path}[{i}]"
            yield p, v
            if isinstance(v, (Mapping, list)):
                yield from walk_json(v, p, depth + 1, max_depth)


def _format_group_label(value: Any) -> str:
    if isinstance(value, Mapping):
        return "; ".join(f"{as_text(k)}={as_text(v)}" for k, v in value.items())
    return as_text(value)


def _ci_include_point(low: Any, high: Any, point: Any) -> tuple[Any, Any]:
    """Return a percentile bootstrap CI that includes the observed point estimate."""
    try:
        l, h, p = float(low), float(high), float(point)
    except Exception:
        return low, high
    if not (math.isfinite(l) and math.isfinite(h) and math.isfinite(p)):
        return low, high
    return min(l, p), max(h, p)


def fmt_num(value: Any, digits: int = 4) -> str:
    if value is None:
        return ""
    try:
        x = float(value)
    except Exception:
        return as_text(value)
    if not math.isfinite(x):
        return ""
    if x == 0:
        return "0"
    if abs(x) < 0.001 or abs(x) >= 10000:
        return f"{x:.{max(1, digits - 1)}e}"
    return f"{x:.{digits}g}"


# ---------------------------------------------------------------------------
# Sampling distributions (regularised incomplete beta/gamma)
# ---------------------------------------------------------------------------


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(float(x) / math.sqrt(2.0)))


def normal_ppf(p: float) -> float:
    if p <= 0 or p >= 1:
        raise StatsError("normal quantile requires 0<p<1")
    return float(__import__("statistics").NormalDist().inv_cdf(p))


def _betacf(a: float, b: float, x: float) -> float:
    max_iter = 250
    eps = 3e-14
    fpmin = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a,b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbeta + b * math.log1p(-x) + a * math.log(x)) * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        raise StatsError("t distribution requires positive df")
    if not math.isfinite(t):
        return 1.0 if t > 0 else 0.0
    x = df / (df + t * t)
    ib = betainc(df / 2.0, 0.5, x)
    return 1.0 - 0.5 * ib if t > 0 else 0.5 * ib


def t_two_sided_p(t: float, df: float) -> float:
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    return max(0.0, min(1.0, betainc(df / 2.0, 0.5, x)))


def t_ppf(p: float, df: float) -> float:
    if p <= 0 or p >= 1:
        raise StatsError("t quantile requires 0<p<1")
    if p == 0.5:
        return 0.0
    lo, hi = -1e6, 1e6
    for _ in range(120):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _gammaincc(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a,x)."""
    if x <= 0:
        return 1.0
    if a <= 0:
        return 0.0
    eps = 3e-14
    fpmin = 1e-300
    if x < a + 1.0:
        # series for P, then Q = 1-P
        ap = a
        s = 1.0 / a
        d = s
        for _ in range(1000):
            ap += 1.0
            d *= x / ap
            s += d
            if abs(d) < abs(s) * eps:
                break
        p = s * math.exp(-x + a * math.log(x) - math.lgamma(a))
        return max(0.0, min(1.0, 1.0 - p))
    # continued fraction for Q
    b = x + 1.0 - a
    c = 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return max(0.0, min(1.0, math.exp(-x + a * math.log(x) - math.lgamma(a)) * h))


def chi2_sf(x: float, df: float) -> float:
    if df <= 0:
        return float("nan")
    if x <= 0:
        return 1.0
    return _gammaincc(df / 2.0, x / 2.0)


def f_sf(f: float, df1: float, df2: float) -> float:
    if f <= 0:
        return 1.0
    if df1 <= 0 or df2 <= 0:
        return float("nan")
    x = df2 / (df2 + df1 * f)
    return max(0.0, min(1.0, betainc(df2 / 2.0, df1 / 2.0, x)))


def t_ci_mean(values: np.ndarray, alpha: float = 0.05) -> tuple[float, float, float, float]:
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 2:
        return float("nan"), float("nan"), float("nan"), float("nan")
    mean = float(np.mean(x))
    sd = float(np.std(x, ddof=1))
    se = sd / math.sqrt(n)
    tcrit = t_ppf(1 - alpha / 2, n - 1)
    return mean, se, mean - tcrit * se, mean + tcrit * se


# ---------------------------------------------------------------------------
# Multiple comparisons
# ---------------------------------------------------------------------------


def adjust_pvalues(pvals: Sequence[float], method: str = "holm") -> list[float]:
    p = [float(x) for x in pvals]
    m = len(p)
    if m == 0:
        return []
    method = (method or "holm").lower()
    if method in {"none", "raw", ""}:
        return p
    order = sorted(range(m), key=lambda i: p[i])
    adj = [1.0] * m
    if method in {"holm", "bonferroni-holm"}:
        running = 0.0
        for rank, i in enumerate(order):
            val = (m - rank) * p[i]
            running = max(running, val)
            adj[i] = min(1.0, running)
    elif method in {"fdr_bh", "bh", "fdr"}:
        running = 1.0
        for rank in range(m - 1, -1, -1):
            i = order[rank]
            val = p[i] * m / (rank + 1)
            running = min(running, val)
            adj[i] = min(1.0, running)
    elif method in {"bonferroni"}:
        adj = [min(1.0, m * x) for x in p]
    else:
        raise StatsError(f"unknown p-value adjustment method: {method}")
    return adj


# ---------------------------------------------------------------------------
# Input discovery and data loading
# ---------------------------------------------------------------------------


DEFAULT_MISSING = {
    "", "na", "n/a", "nan", "null", "none", "missing", "not available", "not reported",
    "nd", "n.d", "not detected", "-999", "-9999", "-",
}


def _decode_bytes(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for enc in ("utf-8", "cp1252", "gb18030", "latin-1"):
        try:
            return data.decode(enc, errors="strict"), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace"), "latin-1-replace"


def _resolve_path(path_value: Any, plan_dir: Path, case_path: Path | None) -> Path:
    p = Path(str(path_value))
    if p.is_absolute() and p.exists():
        return p
    candidates = [plan_dir / p]
    if case_path is not None:
        candidates.append(case_path.parent / p)
    candidates.append(Path.cwd() / p)
    for c in candidates:
        if c.exists():
            return c
    raise StatsError(f"data file not found: {path_value}; tried {', '.join(map(str, candidates))}")


def _read_csv_best(path: Path, delimiter: str | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    data = path.read_bytes()
    text, encoding = _decode_bytes(data)
    if delimiter is None:
        sample = "\n".join(text.splitlines()[:30])
        scores = []
        for d in (",", "\t", ";", "|"):
            try:
                rows = list(csv.reader(sample.splitlines(), delimiter=d))
                widths = [len(r) for r in rows if any(str(c).strip() for c in r)]
                if not widths:
                    continue
                mode = max(set(widths), key=widths.count)
                scores.append((widths.count(mode) / len(widths), mode, d))
            except Exception:
                continue
        scores.sort(reverse=True)
        delimiter = scores[0][2] if scores and scores[0][2] else ","
    df = pd.read_csv(path, sep=delimiter, encoding=encoding, na_values=list(DEFAULT_MISSING), keep_default_na=True)
    meta = {"encoding": encoding, "delimiter": delimiter, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return df, meta


def _read_json_frame(path: Path, json_path: str | None) -> tuple[pd.DataFrame, dict[str, Any]]:
    data = path.read_bytes()
    text, encoding = _decode_bytes(data)
    obj = json.loads(text)
    obj = json_path_get(obj, json_path) if json_path else obj
    if isinstance(obj, Mapping):
        for key in ("rows", "records", "data", "items"):
            if isinstance(obj.get(key), list):
                obj = obj[key]
                break
    if not isinstance(obj, list):
        raise StatsError("JSON source must resolve to a list of records or matrix")
    if obj and isinstance(obj[0], Mapping):
        df = pd.DataFrame(obj)
    elif obj and isinstance(obj[0], list):
        df = pd.DataFrame(obj)
    else:
        raise StatsError("could not turn JSON source into a table")
    meta = {"encoding": encoding, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return df, meta


def _read_sqlite(path: Path, query: str | None, table: str | None) -> tuple[pd.DataFrame, dict[str, Any]]:
    uri = f"file:{path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as con:
        if query:
            stripped = query.strip()
            if not re.match(r"^(select|with)\b", stripped, re.I):
                raise StatsError("SQLite plan queries must be read-only SELECT/WITH statements")
            df = pd.read_sql_query(stripped, con)
            sql = stripped
        else:
            if not table:
                rows = con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                if not rows:
                    raise StatsError("SQLite database contains no tables")
                table = rows[0][0]
            df = pd.read_sql_query(f'SELECT * FROM "{str(table).replace(chr(34), chr(34)*2)}"', con)
            sql = f'SELECT * FROM "{table}"'
    meta = {"sha256": sha256_file(path), "bytes": path.stat().st_size, "sql": sql, "table": table}
    return df, meta


def load_source(source: Any, plan_dir: Path, case_path: Path | None, case_data: Any = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    if isinstance(source, str):
        source = {"path": source}
    if not isinstance(source, Mapping):
        raise StatsError("plan.source must be a path or object")
    kind = str(source.get("kind") or ("sqlite" if str(source.get("path", "")).lower().endswith((".sqlite", ".db")) else "csv")).lower()
    if kind in {"case_json", "json_embedded"}:
        if case_data is None:
            raise StatsError("case_json source requires case.json")
        obj = json_path_get(case_data, str(source.get("json_path")))
        if isinstance(obj, str):
            # inline delimited text
            delim = str(source.get("delimiter") or ",")
            from io import StringIO
            df = pd.read_csv(StringIO(obj), sep=delim, na_values=list(DEFAULT_MISSING))
            return df, {"kind": "case_json_text", "json_path": source.get("json_path")}
        if isinstance(obj, Mapping):
            for key in ("rows", "records", "data", "items"):
                if isinstance(obj.get(key), list):
                    obj = obj[key]
                    break
        if not isinstance(obj, list):
            raise StatsError("case_json path does not resolve to a list of records")
        return pd.DataFrame(obj), {"kind": "case_json", "json_path": source.get("json_path")}
    raw_path = source.get("path")
    if not raw_path:
        raise StatsError("source needs path")
    path = _resolve_path(raw_path, plan_dir, case_path)
    fmt = str(source.get("format") or path.suffix.lower().lstrip(".")).lower()
    if kind == "sqlite" or fmt in {"sqlite", "db"}:
        return _read_sqlite(path, source.get("query"), source.get("table"))
    if fmt in {"csv", "tsv", "txt"}:
        delim = source.get("delimiter") or ("\t" if fmt == "tsv" else None)
        df, meta = _read_csv_best(path, delim)
        meta["path"] = str(path)
        return df, meta
    if fmt == "json":
        df, meta = _read_json_frame(path, source.get("json_path"))
        meta["path"] = str(path)
        return df, meta
    if fmt in {"xlsx", "xlsm", "xls"}:
        sheet = source.get("sheet") or 0
        try:
            df = pd.read_excel(path, sheet_name=sheet)
        except Exception as exc:
            raise StatsError(f"could not read Excel workbook: {exc}") from exc
        return df, {"path": str(path), "sha256": sha256_file(path), "bytes": path.stat().st_size, "sheet": sheet}
    raise StatsError(f"unsupported data format: {fmt}")


def _is_table_like(value: Any) -> bool:
    return isinstance(value, list) and len(value) >= 1 and all(isinstance(x, Mapping) for x in value[:20])


def _file_role_flags(path: Path, input_dir: Path) -> dict[str, bool]:
    """Mark example/interface artifacts and metadata documents.

    The public resource ``synthetic-public-interface`` is an interface
    illustration, not the formal case data.  It must never become the automatic
    analysis source when real UCI/SQLite inputs are present.  Manual selection
    is still possible; these flags only affect recommendation/fallback.
    """
    rel = path.relative_to(input_dir)
    parts = [part.casefold() for part in rel.parts]
    name = rel.name.casefold()
    example_dirs = {"example", "examples", "sample", "samples", "demo", "demos", "toy", "placeholder", "synthetic-public-interface"}
    example = any(part in example_dirs for part in parts[:-1]) or bool(re.search(r"(^|[._-])(example|examples|sample|samples|demo|demos|toy|placeholder)([._-]|$)", name)) or any(token in name for token in ("synthetic-public-interface", "public-interface", "interface-example", "interface_example"))
    metadata_names = {"case.json", "config.json", "task.md", "readme.md", "readme.txt", "schema.json", "data_dictionary.csv", "data_dictionary.json", "metadata.json", "manifest.json", "resources.yaml", "requirements.txt"}
    metadata = name in metadata_names or name.startswith("output-contract") or name.startswith("output_contract") or bool(re.search(r"(^|[._-])(data[_-]?dictionary|metadata|manifest|readme|contract)([._-]|$)", name))
    return {"is_example": example, "is_metadata": metadata}


def _file_inventory(input_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not input_dir.exists():
        return out
    ignore = {"out", "output", "outputs", "work", "workdir", "__pycache__", ".git", "node_modules", ".venv", "venv"}
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        if any(part in ignore for part in p.relative_to(input_dir).parts[:-1]):
            continue
        item: dict[str, Any] = {"path": safe_rel(p, input_dir), "bytes": p.stat().st_size, "suffix": p.suffix.lower(), **_file_role_flags(p, input_dir)}
        if p.suffix.lower() in {".csv", ".tsv", ".txt"}:
            try:
                df, meta = _read_csv_best(p)
                item.update({"kind": "table", "rows": int(len(df)), "columns": [str(c) for c in df.columns], "dtypes": {str(c): str(t) for c, t in df.dtypes.items()}, "encoding": meta.get("encoding"), "delimiter": meta.get("delimiter"), "missing": int(df.isna().sum().sum())})
            except Exception as exc:
                item["error"] = str(exc)
        elif p.suffix.lower() == ".json" and not item.get("is_metadata"):
            try:
                df, meta = _read_json_frame(p, None)
                item.update({"kind": "table", "rows": int(len(df)), "columns": [str(c) for c in df.columns], "dtypes": {str(c): str(t) for c, t in df.dtypes.items()}, "encoding": meta.get("encoding"), "missing": int(df.isna().sum().sum())})
            except Exception:
                pass
        elif p.suffix.lower() in {".sqlite", ".db"}:
            try:
                with sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True) as con:
                    tables = con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
                    item["kind"] = "sqlite"
                    item["tables"] = []
                    for (name,) in tables:
                        cols = con.execute(f'PRAGMA table_info("{name}")').fetchall()
                        n = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                        item["tables"].append({"name": name, "rows": int(n), "columns": [{"name": c[1], "type": c[2]} for c in cols]})
            except Exception as exc:
                item["error"] = str(exc)
        elif p.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
            item["kind"] = "excel"
        out.append(item)
    return out


def _recommend_source(profile: Mapping[str, Any], reference_text: str) -> dict[str, Any] | None:
    """Choose a defensible default source without mistaking interface examples for data."""
    files = [f for f in profile.get("files", []) if isinstance(f, Mapping)]
    candidates = [f for f in files if f.get("kind") in {"table", "sqlite", "excel"} or f.get("suffix") in {".csv", ".tsv", ".sqlite", ".db", ".xlsx", ".xls", ".xlsm"}]
    if candidates:
        candidates.sort(key=lambda f: (
            bool(f.get("is_example")),
            bool(f.get("is_metadata")),
            not bool(f.get("referenced_by_case")),
            0 if f.get("kind") in {"table", "excel"} else 1,
            -int(f.get("rows") or 0),
        ))
        f = candidates[0]
        if not f.get("is_metadata"):
            if f.get("kind") == "sqlite":
                tables = [t for t in (f.get("tables") or []) if isinstance(t, Mapping)]
                if tables:
                    tables.sort(key=lambda t: (not bool(t.get("referenced_by_case")), -int(t.get("rows") or 0)))
                    return {"kind": "sqlite", "path": f.get("path"), "table": tables[0].get("name")}
                return {"kind": "sqlite", "path": f.get("path")}
            return {"path": f.get("path")}
    if profile.get("json_tables"):
        t = profile["json_tables"][0]
        return {"kind": "case_json", "json_path": t.get("path")}
    return None


def inspect_case(case_path: Path, work_dir: Path) -> dict[str, Any]:
    case_path = Path(case_path)
    data = jload(case_path)
    input_dir = case_path.parent
    profile: dict[str, Any] = {
        "schema_version": "stats-case-profile/1",
        "case_path": str(case_path.resolve()),
        "input_dir": str(input_dir.resolve()),
        "top_level_keys": list(data.keys()) if isinstance(data, Mapping) else [],
        "case_id_candidates": [],
        "files": _file_inventory(input_dir),
        "json_tables": [],
        "output_contract_candidates": [],
        "output_contract_file_candidates": [],
        "workorder_candidates": [],
        "dictionary_candidates": [],
    }
    if isinstance(data, Mapping):
        for k in ("case_id", "caseId", "id", "task_id", "taskId"):
            if data.get(k) is not None:
                profile["case_id_candidates"].append({"path": k, "value": data[k]})
    for path, val in walk_json(data):
        leaf = path.split("/")[-1] if path else ""
        low = leaf.casefold()
        if "contract" in low:
            profile["output_contract_candidates"].append({"path": path, "value": val})
        if any(k in low for k in ("workorder", "work_order", "instruction", "question", "analysis_brief")):
            profile["workorder_candidates"].append({"path": path, "value": val})
        if any(k in low for k in ("dictionary", "schema", "field_definition", "columns_metadata")):
            profile["dictionary_candidates"].append({"path": path, "value": val})
        if _is_table_like(val):
            cols = list(OrderedDict.fromkeys(k for r in val[:20] for k in r.keys()))
            profile["json_tables"].append({"path": path, "rows": len(val), "columns": cols[:60]})
    profile["output_contract_candidates"] = profile["output_contract_candidates"][:10]
    profile["workorder_candidates"] = profile["workorder_candidates"][:10]
    profile["dictionary_candidates"] = profile["dictionary_candidates"][:10]
    profile["json_tables"] = profile["json_tables"][:10]
    reference_parts = [json.dumps(data, ensure_ascii=False, default=str)]
    task_file = input_dir / "task.md"
    if task_file.exists():
        try:
            reference_parts.append(task_file.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            pass
    reference_text = "\n".join(reference_parts).casefold()
    for item in profile["files"]:
        rel = str(item.get("path") or "").casefold()
        base = Path(rel).name
        stem = Path(rel).stem
        item["referenced_by_case"] = bool(rel and (rel in reference_text or base in reference_text or (len(stem) >= 4 and stem in reference_text)))
        if "contract" in base and Path(rel).suffix.lower() in {".json", ".yaml", ".yml", ".md", ".txt"}:
            profile["output_contract_file_candidates"].append(item.get("path"))
        for table in item.get("tables") or []:
            table["referenced_by_case"] = bool(str(table.get("name") or "").casefold() in reference_text)
    profile["recommended_source"] = _recommend_source(profile, reference_text)
    jdump(profile, work_dir / "case_profile.json")
    return profile


# ---------------------------------------------------------------------------
# Data preparation, profiling and audit
# ---------------------------------------------------------------------------


def _make_unique_columns(df: pd.DataFrame, issues: list[dict[str, Any]]) -> pd.DataFrame:
    cols = []
    seen: Counter[str] = Counter()
    for c in df.columns:
        base = str(c).strip() or "unnamed"
        seen[base] += 1
        if seen[base] > 1:
            new = f"{base}__{seen[base]}"
            issues.append({"kind": "duplicate_column", "original": base, "renamed": new})
            base = new
        cols.append(base)
    df = df.copy()
    df.columns = cols
    return df


def prepare_data(df: pd.DataFrame, plan: Mapping[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    df = df.copy()
    df = _make_unique_columns(df, issues)
    prep = dict(plan.get("data_prep") or {})
    missing_tokens = {str(x).strip().casefold() for x in (prep.get("missing_tokens") or DEFAULT_MISSING)}
    for c in df.columns:
        if df[c].dtype == object or str(df[c].dtype).startswith("string"):
            s = df[c].map(lambda v: as_text(v).strip() if v is not None else "")
            mask = s.str.casefold().isin(missing_tokens)
            df[c] = s.mask(mask, np.nan)
    # Preserve source row identity.
    df.insert(0, "_row_id", [f"R{i+1:05d}" for i in range(len(df))])
    raw_rows = len(df)
    exact_dup = int(df.duplicated(subset=[c for c in df.columns if c != "_row_id"], keep=False).sum())
    dup_cfg = dict(prep.get("duplicates") or {})
    dup_action = str(dup_cfg.get("action") or "flag").lower()
    dup_key = [str(k) for k in (dup_cfg.get("key") or []) if str(k)]
    dropped_dups = 0
    if dup_action == "drop":
        subset = dup_key if dup_key else [c for c in df.columns if c != "_row_id"]
        before = len(df)
        df = df.drop_duplicates(subset=subset, keep=str(dup_cfg.get("keep") or "first")).reset_index(drop=True)
        dropped_dups = before - len(df)
        records.append({"action": "drop_duplicates", "key": subset or "all_columns", "rows_removed": dropped_dups})
    # Outlier flags / optional exclusion.  The default is flag only.
    outlier_cfg = dict(prep.get("outliers") or {})
    outlier_action = str(outlier_cfg.get("action") or "flag").lower()
    outlier_method = str(outlier_cfg.get("method") or "iqr").lower()
    threshold = float(outlier_cfg.get("threshold", 1.5))
    outlier_columns = outlier_cfg.get("columns")
    if not outlier_columns:
        outlier_columns = [c for c in df.columns if c != "_row_id" and pd.api.types.is_numeric_dtype(df[c])]
    outlier_flags: dict[str, int] = {}
    exclude_mask = np.zeros(len(df), dtype=bool)
    for c in outlier_columns:
        x = pd.to_numeric(df[c], errors="coerce")
        if x.notna().sum() < 4:
            continue
        if outlier_method in {"robust_z", "mad"}:
            med = float(x.median())
            mad = float((x - med).abs().median())
            if mad == 0:
                continue
            score = 0.6744897501960817 * (x - med).abs() / mad
            out = score > threshold
        else:
            q1, q3 = np.nanpercentile(x, [25, 75])
            iqr = float(q3 - q1)
            if iqr == 0:
                continue
            out = (x < q1 - threshold * iqr) | (x > q3 + threshold * iqr)
        # Preserve a flag column for audit; don't use it as an analysis field.
        df[f"_outlier_{c}"] = out.fillna(False).astype(bool)
        outlier_flags[c] = int(out.sum())
        if outlier_action in {"exclude", "remove", "drop"}:
            exclude_mask |= out.fillna(False).to_numpy(dtype=bool)
    if outlier_action in {"exclude", "remove", "drop"} and exclude_mask.any():
        removed = int(exclude_mask.sum())
        df = df.loc[~exclude_mask].reset_index(drop=True)
        records.append({"action": "exclude_outliers", "method": outlier_method, "threshold": threshold, "rows_removed": removed, "columns": list(outlier_flags)})
    elif outlier_action in {"winsorize", "cap"}:
        for c in outlier_columns:
            x = pd.to_numeric(df[c], errors="coerce")
            q1, q3 = np.nanpercentile(x, [25, 75])
            iqr = float(q3 - q1)
            if iqr == 0:
                continue
            lo, hi = q1 - threshold * iqr, q3 + threshold * iqr
            df[c] = x.clip(lo, hi)
        records.append({"action": "winsorize_outliers", "method": outlier_method, "threshold": threshold, "columns": list(outlier_flags)})
    # Column-level profile
    columns = []
    for c in df.columns:
        if c == "_row_id":
            continue
        s = df[c]
        numeric = pd.to_numeric(s, errors="coerce")
        columns.append(
            {
                "name": c,
                "dtype": str(s.dtype),
                "n": int(s.notna().sum()),
                "missing": int(s.isna().sum()),
                "n_unique": int(s.nunique(dropna=True)),
                "numeric_parse_rate": round(float(numeric.notna().mean()), 4) if len(s) else None,
                "example": [as_text(v) for v in s.dropna().head(3).tolist()],
            }
        )
    audit = {
        "rows_input": raw_rows,
        "rows_after_prep": len(df),
        "columns": columns,
        "exact_duplicate_rows_flagged": exact_dup,
        "duplicates_action": dup_action,
        "duplicate_key": dup_key,
        "duplicate_rows_dropped": dropped_dups,
        "outlier_action": outlier_action,
        "outlier_method": outlier_method,
        "outlier_flags": outlier_flags,
        "outlier_rows_removed": int(raw_rows - len(df) - dropped_dups) if outlier_action in {"exclude", "remove", "drop"} else 0,
        "issues": issues,
        "records": records,
    }
    return df, audit


def _numeric(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _analysis_frame(df: pd.DataFrame, columns: Sequence[str], numeric: Sequence[str] = (), categorical: Sequence[str] = ()) -> pd.DataFrame:
    use = list(dict.fromkeys(list(columns)))
    sub = df[use].copy()
    for c in numeric:
        if c in sub:
            sub[c] = _numeric(sub[c])
    for c in categorical:
        if c in sub:
            sub[c] = sub[c].map(lambda v: as_text(v).strip() if v is not None else np.nan)
    return sub


def describe_series(values: Sequence[Any] | pd.Series, alpha: float = 0.05) -> dict[str, Any]:
    x = pd.to_numeric(pd.Series(values), errors="coerce").dropna().astype(float).to_numpy()
    n = int(len(x))
    if n == 0:
        return {"n": 0, "missing": None, "mean": None, "sd": None, "median": None, "q1": None, "q3": None, "iqr": None, "min": None, "max": None, "skew": None, "kurtosis": None}
    mean = float(np.mean(x))
    sd = float(np.std(x, ddof=1)) if n >= 2 else None
    se = float(sd / math.sqrt(n)) if sd is not None and n > 1 else None
    if n >= 2:
        tcrit = t_ppf(1 - alpha / 2, n - 1)
        ci = [mean - tcrit * se, mean + tcrit * se]
    else:
        ci = [None, None]
    q1, q3 = np.nanpercentile(x, [25, 75])
    return {
        "n": n,
        "missing": None,
        "mean": mean,
        "sd": sd,
        "se": se,
        "mean_ci_low": ci[0],
        "mean_ci_high": ci[1],
        "median": float(np.median(x)),
        "q1": float(q1),
        "q3": float(q3),
        "iqr": float(q3 - q1),
        "min": float(np.min(x)),
        "max": float(np.max(x)),
        "skew": float(pd.Series(x).skew()),
        "kurtosis": float(pd.Series(x).kurt()),
    }


def describe_categorical(values: pd.Series) -> dict[str, Any]:
    s = values.dropna().map(lambda v: as_text(v).strip())
    counts = s.value_counts().to_dict()
    return {"n": int(len(s)), "missing": int(values.isna().sum()), "levels": [as_text(x) for x in counts.keys()], "counts": {as_text(k): int(v) for k, v in counts.items()}}


def normality_test(x: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
    arr = np.asarray([v for v in x if v is not None and np.isfinite(v)], dtype=float)
    n = len(arr)
    if n < 8:
        return {"method": "not_applicable", "n": n, "p": None, "normal": None, "warning": "n<8; normality test has little power / is not run"}
    if SCIPY:
        try:
            if n <= 5000:
                stat, p = _scipy_stats.shapiro(arr)
                return {"method": "Shapiro-Wilk", "n": n, "statistic": float(stat), "p": float(p), "normal": bool(p >= alpha), "alpha": alpha}
            stat, p = _scipy_stats.normaltest(arr)
            return {"method": "D'Agostino K2", "n": n, "statistic": float(stat), "p": float(p), "normal": bool(p >= alpha), "alpha": alpha}
        except Exception:
            pass
    # Jarque-Bera fallback (valid asymptotic normality test).
    mean = float(np.mean(arr))
    m2 = float(np.mean((arr - mean) ** 2))
    if m2 == 0:
        return {"method": "Jarque-Bera (fallback)", "n": n, "statistic": None, "p": None, "normal": None, "warning": "zero variance"}
    m3 = float(np.mean((arr - mean) ** 3))
    m4 = float(np.mean((arr - mean) ** 4))
    skew = m3 / (m2 ** 1.5)
    kurt = m4 / (m2 ** 2)
    jb = n / 6.0 * (skew ** 2 + (kurt - 3.0) ** 2 / 4.0)
    p = chi2_sf(jb, 2)
    return {"method": "Jarque-Bera (fallback)", "n": n, "statistic": float(jb), "p": float(p), "normal": bool(p >= alpha), "alpha": alpha, "skew": skew, "kurtosis": kurt}


def _anova_core(groups: Sequence[np.ndarray]) -> dict[str, Any]:
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) > 0]
    k = len(groups)
    if k < 2:
        raise StatsError("ANOVA needs at least two groups")
    ns = np.array([len(g) for g in groups], dtype=float)
    means = np.array([np.mean(g) for g in groups], dtype=float)
    grand = float(np.sum(ns * means) / np.sum(ns))
    ssb = float(np.sum(ns * (means - grand) ** 2))
    ssw = float(sum(float(np.sum((g - np.mean(g)) ** 2)) for g in groups))
    dfb = k - 1
    dfw = int(np.sum(ns)) - k
    if dfw <= 0 or ssw <= 0:
        raise StatsError("ANOVA needs positive within-group variance and df")
    msb, msw = ssb / dfb, ssw / dfw
    f = msb / msw
    p = f_sf(f, dfb, dfw)
    return {"k": k, "n": int(np.sum(ns)), "group_n": ns.tolist(), "group_means": means.tolist(), "grand_mean": grand, "ss_between": ssb, "ss_within": ssw, "df_between": dfb, "df_within": dfw, "ms_between": msb, "ms_within": msw, "F": float(f), "p": float(p)}


def _welch_anova(groups: Sequence[np.ndarray]) -> dict[str, Any]:
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) > 1]
    k = len(groups)
    if k < 2:
        raise StatsError("Welch ANOVA needs at least two groups")
    ns = np.array([len(g) for g in groups], dtype=float)
    means = np.array([np.mean(g) for g in groups], dtype=float)
    vars_ = np.array([np.var(g, ddof=1) for g in groups], dtype=float)
    if np.any(vars_ <= 0):
        raise StatsError("Welch ANOVA needs positive group variances")
    w = ns / vars_
    W = float(np.sum(w))
    grand = float(np.sum(w * means) / W)
    a = float(np.sum(w * (means - grand) ** 2) / (k - 1))
    tmp = float(np.sum(((1 - w / W) ** 2) / (ns - 1)))
    b = 1 + (2 * (k - 2) / (k * k - 1)) * tmp
    f = a / b
    df2 = (k * k - 1) / (3 * tmp)
    p = f_sf(f, k - 1, df2)
    return {"k": k, "n": int(np.sum(ns)), "F": float(f), "df1": k - 1, "df2": float(df2), "p": float(p), "method": "Welch ANOVA"}


def levene_test(groups: Sequence[np.ndarray]) -> dict[str, Any]:
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) > 1]
    if len(groups) < 2:
        return {"method": "Levene/Brown-Forsythe", "p": None, "equal_variance": None, "warning": "fewer than two usable groups"}
    if SCIPY:
        try:
            stat, p = _scipy_stats.levene(*groups, center="median")
            return {"method": "Levene (median/Brown-Forsythe)", "statistic": float(stat), "p": float(p), "equal_variance": bool(p >= 0.05)}
        except Exception:
            pass
    z = [np.abs(g - np.median(g)) for g in groups]
    an = _anova_core(z)
    return {"method": "Brown-Forsythe/Levene (fallback)", "statistic": an["F"], "p": an["p"], "equal_variance": bool(an["p"] >= 0.05)}


def bartlett_test(groups: Sequence[np.ndarray]) -> dict[str, Any]:
    groups = [np.asarray(g, dtype=float) for g in groups if len(g) > 1]
    if len(groups) < 2:
        return {"method": "Bartlett", "p": None, "equal_variance": None, "warning": "fewer than two usable groups"}
    if SCIPY:
        try:
            stat, p = _scipy_stats.bartlett(*groups)
            return {"method": "Bartlett", "statistic": float(stat), "p": float(p), "equal_variance": bool(p >= 0.05)}
        except Exception:
            pass
    ns = np.array([len(g) for g in groups], dtype=float)
    vs = np.array([np.var(g, ddof=1) for g in groups], dtype=float)
    if np.any(vs <= 0):
        return {"method": "Bartlett", "p": None, "equal_variance": None, "warning": "zero group variance"}
    N = float(np.sum(ns))
    k = len(groups)
    pooled = float(np.sum((ns - 1) * vs) / (N - k))
    num = (N - k) * math.log(pooled) - float(np.sum((ns - 1) * np.log(vs)))
    den = 1 + (1 / (3 * (k - 1))) * (float(np.sum(1 / (ns - 1))) - 1 / (N - k))
    chi = num / den
    p = chi2_sf(chi, k - 1)
    return {"method": "Bartlett (fallback)", "statistic": float(chi), "df": k - 1, "p": float(p), "equal_variance": bool(p >= 0.05)}


def cohen_d(x: Sequence[float], y: Sequence[float]) -> dict[str, Any]:
    a = np.asarray(x, dtype=float)
    b = np.asarray(y, dtype=float)
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        raise StatsError("effect size needs at least two observations per group")
    s1, s2 = np.var(a, ddof=1), np.var(b, ddof=1)
    pooled = math.sqrt(((n1 - 1) * s1 + (n2 - 1) * s2) / (n1 + n2 - 2))
    if pooled == 0:
        raise StatsError("pooled standard deviation is zero")
    d = (float(np.mean(a)) - float(np.mean(b))) / pooled
    j = 1 - 3 / (4 * (n1 + n2) - 9)
    g = j * d
    return {"cohen_d": float(d), "hedges_g": float(g), "correction_J": float(j), "pooled_sd": float(pooled), "n1": n1, "n2": n2}


def bootstrap_stat(x: Sequence[float], y: Sequence[float], stat_fn, reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    a = np.asarray(x, dtype=float)
    b = np.asarray(y, dtype=float)
    rng = np.random.default_rng(seed)
    vals = np.empty(reps)
    for i in range(reps):
        aa = a[rng.integers(0, len(a), len(a))]
        bb = b[rng.integers(0, len(b), len(b))]
        vals[i] = stat_fn(aa, bb)
    vals = vals[np.isfinite(vals)]
    if len(vals) == 0:
        return {"ci_low": None, "ci_high": None, "reps": reps}
    return {"ci_low": float(np.percentile(vals, 2.5)), "ci_high": float(np.percentile(vals, 97.5)), "reps": int(len(vals)), "seed": seed}


def rank_biserial(x: Sequence[float], y: Sequence[float]) -> float:
    a, b = np.asarray(x, float), np.asarray(y, float)
    n1, n2 = len(a), len(b)
    all_vals = np.concatenate([a, b])
    ranks = pd.Series(all_vals).rank(method="average").to_numpy()
    r1 = float(np.sum(ranks[:n1]))
    u1 = r1 - n1 * (n1 + 1) / 2.0
    return float(2.0 * u1 / (n1 * n2) - 1.0)


def bootstrap_rank_biserial(x: Sequence[float], y: Sequence[float], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    boot = bootstrap_stat(x, y, rank_biserial, reps=reps, seed=seed)
    low, high = _ci_include_point(boot.get("ci_low"), boot.get("ci_high"), rank_biserial(x, y))
    return {**boot, "ci_low": low, "ci_high": high}


def mann_whitney_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    n1, n2 = len(a), len(b)
    if n1 < 1 or n2 < 1:
        raise StatsError("Mann-Whitney needs non-empty groups")
    if SCIPY:
        try:
            res = _scipy_stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
            u = float(min(res.statistic, n1 * n2 - res.statistic))
            return {"method": "Mann-Whitney U", "U": float(res.statistic), "U_min": u, "p": float(res.pvalue), "rank_biserial": rank_biserial(a, b), "n1": n1, "n2": n2}
        except Exception:
            pass
    allv = np.concatenate([a, b])
    ranks = pd.Series(allv).rank(method="average").to_numpy()
    r1 = float(np.sum(ranks[:n1]))
    u1 = r1 - n1 * (n1 + 1) / 2
    n = n1 + n2
    # tie correction
    _, counts = np.unique(allv, return_counts=True)
    tie = float(np.sum(counts ** 3 - counts))
    sigma = math.sqrt(n1 * n2 / 12.0 * ((n + 1) - tie / (n * (n - 1)))) if n > 1 else 0
    if sigma == 0:
        p = 1.0
    else:
        z = (u1 - n1 * n2 / 2.0) / sigma
        p = 2.0 * (1.0 - normal_cdf(abs(z)))
    return {"method": "Mann-Whitney U (normal approximation)", "U": float(u1), "U_min": float(min(u1, n1 * n2 - u1)), "p": float(p), "rank_biserial": rank_biserial(a, b), "n1": n1, "n2": n2, "z": float(z) if sigma else None}


def wilcoxon_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d) & (d != 0)]
    n = len(d)
    if n < 1:
        raise StatsError("Wilcoxon needs at least one non-zero paired difference")
    if SCIPY:
        try:
            res = _scipy_stats.wilcoxon(d, alternative="two-sided", zero_method="wilcox")
            return {"method": "Wilcoxon signed-rank", "statistic": float(res.statistic), "p": float(res.pvalue), "n_pairs": n}
        except Exception:
            pass
    ranks = pd.Series(np.abs(d)).rank(method="average").to_numpy()
    wpos = float(np.sum(ranks[d > 0]))
    mean = n * (n + 1) / 4.0
    var = n * (n + 1) * (2 * n + 1) / 24.0
    if var <= 0:
        return {"method": "Wilcoxon signed-rank (normal approximation)", "statistic": wpos, "p": 1.0, "n_pairs": n}
    z = (wpos - mean) / math.sqrt(var)
    p = 2.0 * (1.0 - normal_cdf(abs(z)))
    return {"method": "Wilcoxon signed-rank (normal approximation)", "statistic": wpos, "p": float(p), "z": float(z), "n_pairs": n}


def matched_pairs_rank_biserial(x: Sequence[float], y: Sequence[float]) -> float | None:
    """Matched-pairs rank-biserial correlation: (W+ - W-)/(W+ + W-)."""
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d) & (d != 0)]
    if len(d) == 0:
        return None
    ranks = pd.Series(np.abs(d)).rank(method="average").to_numpy()
    wpos = float(np.sum(ranks[d > 0]))
    wneg = float(np.sum(ranks[d < 0]))
    denom = wpos + wneg
    return float((wpos - wneg) / denom) if denom > 0 else None


def bootstrap_matched_pairs_rank_biserial(x: Sequence[float], y: Sequence[float], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d)]
    if len(d) < 2:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed}
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        dd = d[rng.integers(0, len(d), len(d))]
        dd = dd[dd != 0]
        if len(dd) == 0:
            continue
        ranks = pd.Series(np.abs(dd)).rank(method="average").to_numpy()
        wpos = float(np.sum(ranks[dd > 0]))
        wneg = float(np.sum(ranks[dd < 0]))
        denom = wpos + wneg
        if denom > 0:
            vals.append((wpos - wneg) / denom)
    if not vals:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed}
    point = matched_pairs_rank_biserial(x, y)
    low, high = _ci_include_point(np.percentile(vals, 2.5), np.percentile(vals, 97.5), point)
    return {"ci_low": float(low), "ci_high": float(high), "reps": len(vals), "seed": seed}


def kruskal_test(groups: Sequence[np.ndarray]) -> dict[str, Any]:
    groups = [np.asarray(g, float) for g in groups if len(g) > 0]
    k = len(groups)
    if k < 2:
        raise StatsError("Kruskal-Wallis needs at least two groups")
    if SCIPY:
        try:
            stat, p = _scipy_stats.kruskal(*groups)
            n = int(sum(len(g) for g in groups))
            eps = float(stat / (n - 1)) if n > 1 else None
            return {"method": "Kruskal-Wallis", "H": float(stat), "df": k - 1, "p": float(p), "k": k, "n": n, "epsilon_squared": eps}
        except Exception:
            pass
    allv = np.concatenate(groups)
    n = len(allv)
    ranks = pd.Series(allv).rank(method="average").to_numpy()
    idx = 0
    sums = []
    for g in groups:
        sums.append(float(np.sum(ranks[idx:idx + len(g)])))
        idx += len(g)
    h = 12.0 / (n * (n + 1)) * sum((s ** 2) / len(g) for s, g in zip(sums, groups)) - 3 * (n + 1)
    _, counts = np.unique(allv, return_counts=True)
    ties = float(np.sum(counts ** 3 - counts))
    if n > 1 and (n ** 3 - n - ties) > 0:
        h = h / (1 - ties / (n ** 3 - n))
    p = chi2_sf(max(0.0, h), k - 1)
    eps = h / (n - 1) if n > 1 else None
    return {"method": "Kruskal-Wallis (fallback)", "H": float(h), "df": k - 1, "p": float(p), "k": k, "n": n, "epsilon_squared": float(eps) if eps is not None else None}


# ---------------------------------------------------------------------------
# Tests, effect sizes and comparisons
# ---------------------------------------------------------------------------


def mean_difference_ci(x: Sequence[float], y: Sequence[float], equal_var: bool = False, alpha: float = 0.05) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        raise StatsError("mean difference needs at least two observations per group")
    diff = float(np.mean(a) - np.mean(b))
    s1, s2 = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
    if equal_var:
        sp2 = ((n1 - 1) * s1 + (n2 - 1) * s2) / (n1 + n2 - 2)
        se = math.sqrt(sp2 * (1 / n1 + 1 / n2))
        df = n1 + n2 - 2
    else:
        se = math.sqrt(s1 / n1 + s2 / n2)
        if se == 0:
            df = n1 + n2 - 2
        else:
            df = (s1 / n1 + s2 / n2) ** 2 / ((s1 / n1) ** 2 / (n1 - 1) + (s2 / n2) ** 2 / (n2 - 1))
    tcrit = t_ppf(1 - alpha / 2, max(1.0, df))
    return {"difference": diff, "se": se, "df": df, "ci_low": diff - tcrit * se, "ci_high": diff + tcrit * se, "alpha": alpha}


def t_test_independent(x: Sequence[float], y: Sequence[float], equal_var: bool = True, alpha: float = 0.05) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    n1, n2 = len(a), len(b)
    m1, m2 = float(np.mean(a)), float(np.mean(b))
    s1, s2 = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
    if equal_var:
        sp2 = ((n1 - 1) * s1 + (n2 - 1) * s2) / (n1 + n2 - 2)
        se = math.sqrt(sp2 * (1 / n1 + 1 / n2))
        df = n1 + n2 - 2
        method = "Student independent-samples t-test"
    else:
        se = math.sqrt(s1 / n1 + s2 / n2)
        df = (s1 / n1 + s2 / n2) ** 2 / ((s1 / n1) ** 2 / (n1 - 1) + (s2 / n2) ** 2 / (n2 - 1)) if se > 0 else n1 + n2 - 2
        method = "Welch independent-samples t-test"
    if se == 0:
        raise StatsError("zero standard error; t-test undefined")
    t = (m1 - m2) / se
    p = t_two_sided_p(t, df)
    ci = mean_difference_ci(a, b, equal_var=equal_var, alpha=alpha)
    return {"method": method, "statistic": float(t), "df": float(df), "p": float(p), "mean1": m1, "mean2": m2, "mean_difference": m1 - m2, "ci_low": ci["ci_low"], "ci_high": ci["ci_high"], "se": float(se), "n1": n1, "n2": n2}


def paired_t_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.05) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    if len(a) != len(b):
        raise StatsError("paired samples have different lengths")
    d = a - b
    d = d[np.isfinite(d)]
    n = len(d)
    if n < 2:
        raise StatsError("paired t-test needs at least two complete pairs")
    mean = float(np.mean(d))
    sd = float(np.std(d, ddof=1))
    se = sd / math.sqrt(n)
    if se == 0:
        raise StatsError("zero SD of paired differences")
    t = mean / se
    df = n - 1
    p = t_two_sided_p(t, df)
    tcrit = t_ppf(1 - alpha / 2, df)
    return {"method": "Paired t-test", "statistic": float(t), "df": df, "p": float(p), "mean_difference": mean, "sd_difference": sd, "ci_low": mean - tcrit * se, "ci_high": mean + tcrit * se, "n_pairs": n, "se": se}


def eta_squared(groups: Sequence[np.ndarray]) -> float:
    an = _anova_core(groups)
    return float(an["ss_between"] / (an["ss_between"] + an["ss_within"])) if (an["ss_between"] + an["ss_within"]) > 0 else float("nan")


def omega_squared(groups: Sequence[np.ndarray]) -> float:
    an = _anova_core(groups)
    total = an["n"]
    if total <= an["k"]:
        return float("nan")
    return float((an["ss_between"] - (an["k"] - 1) * an["ms_within"]) / (an["ss_between"] + an["ss_within"] + an["ms_within"]))


def bootstrap_diff_effect(x: Sequence[float], y: Sequence[float], kind: str = "hedges_g", reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        aa = a[rng.integers(0, len(a), len(a))]
        bb = b[rng.integers(0, len(b), len(b))]
        try:
            if kind == "cohen_d":
                vals.append(cohen_d(aa, bb)["cohen_d"])
            else:
                vals.append(cohen_d(aa, bb)["hedges_g"])
        except Exception:
            continue
    if not vals:
        return {"ci_low": None, "ci_high": None, "reps": 0}
    return {"ci_low": float(np.percentile(vals, 2.5)), "ci_high": float(np.percentile(vals, 97.5)), "reps": len(vals), "seed": seed}


def bootstrap_paired_dz(x: Sequence[float], y: Sequence[float], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d)]
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        dd = d[rng.integers(0, len(d), len(d))]
        sd = np.std(dd, ddof=1)
        if sd > 0:
            vals.append(float(np.mean(dd) / sd))
    if not vals:
        return {"ci_low": None, "ci_high": None, "reps": 0}
    return {"ci_low": float(np.percentile(vals, 2.5)), "ci_high": float(np.percentile(vals, 97.5)), "reps": len(vals), "seed": seed}


def bootstrap_eta_squared(groups: Sequence[np.ndarray], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    gs = [np.asarray(g, float) for g in groups]
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        sample = [g[rng.integers(0, len(g), len(g))] for g in gs]
        try:
            vals.append(eta_squared(sample))
        except Exception:
            continue
    vals = [v for v in vals if np.isfinite(v)]
    if not vals:
        return {"ci_low": None, "ci_high": None, "reps": 0}
    return {"ci_low": float(np.percentile(vals, 2.5)), "ci_high": float(np.percentile(vals, 97.5)), "reps": len(vals), "seed": seed}


def bootstrap_independent_median_difference(x: Sequence[float], y: Sequence[float], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    a, b = np.asarray(x, float), np.asarray(y, float)
    point = float(np.median(a) - np.median(b))
    boot = bootstrap_stat(a, b, lambda aa, bb: float(np.median(aa) - np.median(bb)), reps=reps, seed=seed)
    low, high = _ci_include_point(boot.get("ci_low"), boot.get("ci_high"), point)
    return {**boot, "ci_low": low, "ci_high": high, "point": point}


def bootstrap_paired_median_difference(x: Sequence[float], y: Sequence[float], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    d = np.asarray(x, float) - np.asarray(y, float)
    d = d[np.isfinite(d)]
    if len(d) < 2:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed, "point": None}
    point = float(np.median(d))
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        dd = d[rng.integers(0, len(d), len(d))]
        vals.append(float(np.median(dd)))
    low, high = _ci_include_point(np.percentile(vals, 2.5), np.percentile(vals, 97.5), point)
    return {"ci_low": float(low), "ci_high": float(high), "reps": len(vals), "seed": seed, "point": point}


def bootstrap_epsilon_squared(groups: Sequence[np.ndarray], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    gs = [np.asarray(g, float) for g in groups if len(g)]
    if len(gs) < 2:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed}
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        sample = [g[rng.integers(0, len(g), len(g))] for g in gs]
        try:
            v = kruskal_test(sample).get("epsilon_squared")
        except Exception:
            continue
        if v is not None and np.isfinite(v):
            vals.append(v)
    if not vals:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed}
    point = kruskal_test(gs).get("epsilon_squared")
    low, high = _ci_include_point(np.percentile(vals, 2.5), np.percentile(vals, 97.5), point)
    return {"ci_low": float(low), "ci_high": float(high), "reps": len(vals), "seed": seed}


def bootstrap_cramers_v(row_values: Sequence[Any], col_values: Sequence[Any], reps: int = 2000, seed: int = 20261214) -> dict[str, Any]:
    rows = np.asarray([as_text(v) for v in row_values], dtype=object)
    cols = np.asarray([as_text(v) for v in col_values], dtype=object)
    if len(rows) < 2:
        return {"ci_low": None, "ci_high": None, "reps": 0, "seed": seed}
    r_codes, r_levels = pd.factorize(rows, sort=False)
    c_codes, c_levels = pd.factorize(cols, sort=False)

    def _v(rr: np.ndarray, cc: np.ndarray) -> float | None:
        tab = np.zeros((len(r_levels), len(c_levels)), dtype=float)
        np.add.at(tab, (rr, cc), 1.0)
        keep_r = tab.sum(axis=1) > 0
        keep_c = tab.sum(axis=0) > 0
        tab = tab[keep_r][:, keep_c]
        if min(tab.shape) < 2:
            return None
        n = float(tab.sum())
        expected = np.outer(tab.sum(axis=1), tab.sum(axis=0)) / n
        if n <= 0 or np.any(expected <= 0):
            return None
        chi2 = float(np.sum((tab - expected) ** 2 / expected))
        return math.sqrt(chi2 / (n * (min(tab.shape) - 1)))

    point = _v(r_codes, c_codes)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(reps):
        idx = rng.integers(0, len(rows), len(rows))
        v = _v(r_codes[idx], c_codes[idx])
        if v is not None and np.isfinite(v):
            vals.append(v)
    if not vals or point is None:
        return {"ci_low": None, "ci_high": None, "reps": len(vals), "seed": seed, "point": point}
    low, high = _ci_include_point(np.percentile(vals, 2.5), np.percentile(vals, 97.5), point)
    return {"ci_low": float(low), "ci_high": float(high), "reps": len(vals), "seed": seed, "point": point}


def magnitude_label(kind: str, value: float | None) -> str:
    if value is None or not np.isfinite(value):
        return "not estimable"
    v = abs(float(value))
    if kind in {"hedges_g", "cohen_d", "cohen_dz"}:
        return "small" if v < 0.2 else "small-to-moderate" if v < 0.5 else "moderate" if v < 0.8 else "large"
    if kind in {"rank_biserial", "matched_pairs_rank_biserial"}:
        return "small" if v < 0.1 else "moderate" if v < 0.3 else "large" if v < 0.5 else "very large"
    if kind in {"eta_squared", "partial_eta_squared", "omega_squared"}:
        return "small" if v < 0.01 else "moderate" if v < 0.06 else "large" if v < 0.14 else "very large"
    if kind in {"pearson_r", "spearman_rho"}:
        return "very weak" if v < 0.1 else "weak" if v < 0.3 else "moderate" if v < 0.5 else "strong" if v < 0.7 else "very strong"
    if kind == "cramers_v":
        return "small" if v < 0.1 else "moderate" if v < 0.3 else "strong" if v < 0.5 else "very strong"
    return ""


def _method_auto_two(a: np.ndarray, b: np.ndarray, method: str, alpha: float) -> tuple[str, list[dict[str, Any]]]:
    method = (method or "auto").lower()
    norm_a = normality_test(a, alpha)
    norm_b = normality_test(b, alpha)
    lev = levene_test([a, b])
    assumptions = [
        {"test": "normality", "group": "group_1", "result": norm_a},
        {"test": "normality", "group": "group_2", "result": norm_b},
        {"test": "variance_homogeneity", "result": lev},
    ]
    equal_var = bool(lev.get("equal_variance")) if lev.get("equal_variance") is not None else False
    normals = [norm_a.get("normal"), norm_b.get("normal")]
    if method not in {"auto", ""}:
        return method, assumptions
    # If normality is unknown (small n), prefer Welch rather than asserting Student.
    if all(v is True for v in normals):
        return ("student" if equal_var else "welch"), assumptions
    if any(v is False for v in normals) and min(len(a), len(b)) < 30:
        return "mannwhitney", assumptions
    if any(v is False for v in normals) and min(len(a), len(b)) >= 30:
        return "welch", assumptions
    return "welch", assumptions


def compare_groups(df: pd.DataFrame, analysis: Mapping[str, Any], alpha: float = 0.05) -> dict[str, Any]:
    design = str(analysis.get("design") or "independent").lower()
    method = str(analysis.get("method") or "auto").lower()
    correction = str(analysis.get("correction") or "holm").lower()
    outcome = analysis.get("outcome")
    group = analysis.get("group")
    paired_by = analysis.get("paired_by")
    if not outcome or not group:
        raise StatsError("compare analysis requires outcome and group")
    sub = df[[outcome, group] + (([paired_by] if paired_by else []))].copy()
    sub[outcome] = _numeric(sub[outcome])
    sub[group] = sub[group].map(lambda v: as_text(v).strip() if v is not None else np.nan)
    sub = sub.dropna(subset=[outcome, group])
    levels = [as_text(x) for x in pd.unique(sub[group])]
    levels = [l for l in levels if l != ""]
    if len(levels) < 2:
        raise StatsError("compare analysis needs at least two non-missing groups")
    if len(levels) > 20:
        raise StatsError("too many groups (>20); use a categorical summary or specify levels")
    groups = [sub.loc[sub[group] == l, outcome].to_numpy(float) for l in levels]
    groups = [g[np.isfinite(g)] for g in groups]
    desc = [{"level": l, **{**describe_series(g, alpha), "label": l}} for l, g in zip(levels, groups)]
    warnings_: list[str] = []
    if design == "paired":
        if not paired_by:
            raise StatsError("paired design requires paired_by")
        wide = sub.dropna(subset=[paired_by, group, outcome]).pivot_table(index=paired_by, columns=group, values=outcome, aggfunc="first")
        if wide.shape[1] != 2:
            raise StatsError("paired compare expects exactly two groups")
        paired = wide.dropna()
        a, b = paired.iloc[:, 0].to_numpy(float), paired.iloc[:, 1].to_numpy(float)
        diff = a - b
        norm = normality_test(diff, alpha)
        assumptions = [{"test": "normality_of_differences", "result": norm}]
        if method in {"auto", ""}:
            method = "paired_t" if norm.get("normal") is not False else "wilcoxon"
        if method == "paired_t":
            test = paired_t_test(a, b, alpha)
            dz = float(np.mean(diff) / np.std(diff, ddof=1)) if np.std(diff, ddof=1) > 0 else None
            boot = bootstrap_paired_dz(a, b)
            effect = {"name": "Cohen's dz", "value": dz, "ci_low": boot.get("ci_low"), "ci_high": boot.get("ci_high"), "reps": boot.get("reps"), "seed": boot.get("seed"), "magnitude": magnitude_label("cohen_dz", dz)}
            estimate = {"name": "mean paired difference", "value": float(np.mean(diff)), "ci_low": test.get("ci_low"), "ci_high": test.get("ci_high")}
        elif method == "wilcoxon":
            test = wilcoxon_test(a, b, alpha)
            rb = matched_pairs_rank_biserial(a, b)
            boot_rb = bootstrap_matched_pairs_rank_biserial(a, b)
            effect = {"name": "matched-pairs rank-biserial", "value": rb, "ci_low": boot_rb.get("ci_low"), "ci_high": boot_rb.get("ci_high"), "reps": boot_rb.get("reps"), "seed": boot_rb.get("seed"), "magnitude": magnitude_label("rank_biserial", rb)}
            med = bootstrap_paired_median_difference(a, b)
            estimate = {"name": "median paired difference", "value": med.get("point"), "ci_low": med.get("ci_low"), "ci_high": med.get("ci_high")}
        else:
            raise StatsError(f"unsupported paired method {method}")
        return {
            "type": "compare",
            "design": design,
            "outcome": outcome,
            "group": group,
            "paired_by": paired_by,
            "levels": levels,
            "n_total": int(len(paired)),
            "n_observations": int(len(paired) * 2),
            "n_pairs": int(len(paired)),
            "groups": [{"level": levels[0], **describe_series(a, alpha)}, {"level": levels[1], **describe_series(b, alpha)}],
            "assumptions": assumptions,
            "primary_test": test,
            "effect_size": effect,
            "estimate": estimate,
            "posthoc": [],
            "warnings": warnings_,
        }
    # independent groups
    if method in {"auto", ""}:
        method, assumptions = _method_auto_two(groups[0], groups[1], method, alpha) if len(groups) == 2 else (method, [])
    else:
        assumptions = []
        for i, g in enumerate(groups, 1):
            assumptions.append({"test": "normality", "group": f"group_{i}", "result": normality_test(g, alpha)})
        assumptions.append({"test": "variance_homogeneity", "result": levene_test(groups)})
    if len(groups) == 2:
        if method == "student":
            test = t_test_independent(groups[0], groups[1], equal_var=True, alpha=alpha)
        elif method == "welch":
            test = t_test_independent(groups[0], groups[1], equal_var=False, alpha=alpha)
        elif method in {"mannwhitney", "mann_whitney", "mw"}:
            test = mann_whitney_test(groups[0], groups[1], alpha)
        else:
            raise StatsError(f"unsupported two-group method: {method}")
        d = cohen_d(groups[0], groups[1])
        if method in {"mannwhitney", "mann_whitney", "mw"}:
            boot_rb = bootstrap_rank_biserial(groups[0], groups[1])
            effect = {"name": "rank-biserial correlation", "value": test.get("rank_biserial"), "ci_low": boot_rb.get("ci_low"), "ci_high": boot_rb.get("ci_high"), "reps": boot_rb.get("reps"), "seed": boot_rb.get("seed"), "magnitude": magnitude_label("rank_biserial", test.get("rank_biserial"))}
        else:
            boot = bootstrap_diff_effect(groups[0], groups[1], "hedges_g")
            effect = {"name": "Hedges' g", "value": d["hedges_g"], "ci_low": boot.get("ci_low"), "ci_high": boot.get("ci_high"), "reps": boot.get("reps"), "seed": boot.get("seed"), "magnitude": magnitude_label("hedges_g", d["hedges_g"])}
        if "ci_low" in test:
            estimate = {"name": "mean difference (group_1 - group_2)", "value": test.get("mean_difference"), "ci_low": test.get("ci_low"), "ci_high": test.get("ci_high")}
        else:
            med = bootstrap_independent_median_difference(groups[0], groups[1])
            estimate = {"name": "median difference (group_1 - group_2)", "value": med.get("point"), "ci_low": med.get("ci_low"), "ci_high": med.get("ci_high")}
        p = test.get("p")
        posthoc = []
        interpretation = interpret_comparison(test, effect, estimate, alpha)
        return {
            "type": "compare",
            "design": design,
            "outcome": outcome,
            "group": group,
            "levels": levels,
            "n_total": int(len(groups[0]) + len(groups[1])),
            "groups": desc,
            "assumptions": assumptions,
            "primary_test": test,
            "effect_size": effect,
            "estimate": estimate,
            "posthoc": posthoc,
            "interpretation": interpretation,
            "warnings": warnings_,
        }
    # k > 2 independent groups
    if method in {"auto", ""}:
        noms = [normality_test(g, alpha) for g in groups]
        lev = levene_test(groups)
        assumptions = [{"test": "normality", "group": f"group_{i}", "result": r} for i, r in enumerate(noms, 1)] + [{"test": "variance_homogeneity", "result": lev}]
        all_normal = all(r.get("normal") is True for r in noms)
        min_n = min(len(g) for g in groups)
        if all_normal and lev.get("equal_variance") is True:
            method = "anova"
        elif all_normal and min_n >= 20:
            method = "welch_anova"
        elif any(r.get("normal") is False for r in noms) and min_n < 30:
            method = "kruskal"
        else:
            method = "welch_anova"
    else:
        assumptions = [{"test": "normality", "group": f"group_{i}", "result": normality_test(g, alpha)} for i, g in enumerate(groups, 1)] + [{"test": "variance_homogeneity", "result": levene_test(groups)}]
    if method in {"anova", "one_way_anova"}:
        test = _anova_core(groups)
        test["method"] = "One-way ANOVA"
        test["df"] = test.get("df_between", test.get("df"))
        test["df2"] = test.get("df_within")
        eta = eta_squared(groups)
        omega = omega_squared(groups)
        boot = bootstrap_eta_squared(groups)
        effect = {"name": "eta squared", "value": eta, "ci_low": boot.get("ci_low"), "ci_high": boot.get("ci_high"), "omega_squared": omega, "magnitude": magnitude_label("eta_squared", eta)}
        posthoc = _posthoc(groups, levels, method="pooled_t", correction=correction, alpha=alpha)
    elif method in {"welch_anova", "welch"}:
        test = _welch_anova(groups)
        test["method"] = "Welch ANOVA"
        test["df"] = test.get("df1")
        test["df2"] = test.get("df2")
        eta = eta_squared(groups)
        boot = bootstrap_eta_squared(groups)
        effect = {"name": "eta squared (descriptive)", "value": eta, "ci_low": boot.get("ci_low"), "ci_high": boot.get("ci_high"), "magnitude": magnitude_label("eta_squared", eta)}
        posthoc = _posthoc(groups, levels, method="welch_t", correction=correction, alpha=alpha)
    elif method in {"kruskal", "kruskal_wallis"}:
        test = kruskal_test(groups)
        boot_eps = bootstrap_epsilon_squared(groups)
        effect = {"name": "epsilon squared", "value": test.get("epsilon_squared"), "ci_low": boot_eps.get("ci_low"), "ci_high": boot_eps.get("ci_high"), "reps": boot_eps.get("reps"), "seed": boot_eps.get("seed"), "magnitude": magnitude_label("eta_squared", test.get("epsilon_squared"))}
        posthoc = _posthoc(groups, levels, method="mannwhitney", correction=correction, alpha=alpha)
    else:
        raise StatsError(f"unsupported multi-group method: {method}")
    p = test.get("p")
    interpretation = interpret_multi(test, effect, alpha)
    return {
        "type": "compare",
        "design": design,
        "outcome": outcome,
        "group": group,
        "levels": levels,
        "n_total": int(sum(len(g) for g in groups)),
        "groups": desc,
        "assumptions": assumptions,
        "primary_test": test,
        "effect_size": effect,
        "posthoc": posthoc,
        "interpretation": interpretation,
        "warnings": [],
    }


def _posthoc(groups: Sequence[np.ndarray], levels: Sequence[str], method: str = "welch_t", correction: str = "holm", alpha: float = 0.05) -> list[dict[str, Any]]:
    rows = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            try:
                effect_ci_low = effect_ci_high = None
                estimate_value = estimate_ci_low = estimate_ci_high = None
                if method == "mannwhitney":
                    test = mann_whitney_test(groups[i], groups[j], alpha)
                    effect_name = "rank-biserial"
                    effect_value = test.get("rank_biserial")
                    boot_rb = bootstrap_rank_biserial(groups[i], groups[j], reps=1000)
                    effect_ci_low, effect_ci_high = boot_rb.get("ci_low"), boot_rb.get("ci_high")
                    med = bootstrap_independent_median_difference(groups[i], groups[j], reps=1000)
                    estimate_value, estimate_ci_low, estimate_ci_high = med.get("point"), med.get("ci_low"), med.get("ci_high")
                else:
                    t = t_test_independent(groups[i], groups[j], equal_var=(method == "pooled_t"), alpha=alpha)
                    test = t
                    effect = cohen_d(groups[i], groups[j])
                    effect_name = "Hedges' g"
                    effect_value = effect["hedges_g"]
                    boot = bootstrap_diff_effect(groups[i], groups[j], "hedges_g", reps=1000)
                    effect_ci_low, effect_ci_high = boot.get("ci_low"), boot.get("ci_high")
                    estimate_value = test.get("mean_difference")
                    estimate_ci_low, estimate_ci_high = test.get("ci_low"), test.get("ci_high")
                rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "method": test.get("method"), "statistic": test.get("statistic", test.get("U")), "p_raw": test.get("p"), "effect_name": effect_name, "effect_value": effect_value, "effect_ci_low": effect_ci_low, "effect_ci_high": effect_ci_high, "estimate": estimate_value, "ci_low": estimate_ci_low, "ci_high": estimate_ci_high})
            except Exception as exc:
                rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "error": str(exc)})
    valid = [r for r in rows if r.get("p_raw") is not None]
    if valid:
        adj = adjust_pvalues([r["p_raw"] for r in valid], correction)
        for r, p in zip(valid, adj):
            r["p_adjusted"] = p
            r["significant_adjusted"] = bool(p < alpha)
    for r in rows:
        if "p_adjusted" not in r:
            r["p_adjusted"] = None
            r["significant_adjusted"] = None if "error" in r else False
    return rows


def interpret_comparison(test: Mapping[str, Any], effect: Mapping[str, Any], estimate: Mapping[str, Any], alpha: float) -> str:
    p = test.get("p")
    if p is None:
        return "The test could not be completed; no inferential conclusion is warranted."
    if p < alpha:
        s = f"The data provide evidence against the null hypothesis (p={p:.3g}). The estimated difference is {fmt_num(estimate.get('value'))}"
        if estimate.get("ci_low") is not None:
            s += f" with a 95% CI of [{fmt_num(estimate.get('ci_low'))}, {fmt_num(estimate.get('ci_high'))}]"
        s += f"; the standardized effect is {effect.get('name')}={fmt_num(effect.get('value'))} ({effect.get('magnitude')})."
        return s + " This is a statistical association/contrast under the stated design, not proof of causation or practical importance."
    s = f"The data are compatible with the null hypothesis (p={p:.3g}). The estimated difference is {fmt_num(estimate.get('value'))}"
    if estimate.get("ci_low") is not None:
        s += f" (95% CI [{fmt_num(estimate.get('ci_low'))}, {fmt_num(estimate.get('ci_high'))}])"
    return s + ". A non-significant result is not evidence of no effect; the interval still includes values that may matter."


def interpret_multi(test: Mapping[str, Any], effect: Mapping[str, Any], alpha: float) -> str:
    p = test.get("p")
    if p is None:
        return "The omnibus test could not be completed; no inferential conclusion is warranted."
    if p < alpha:
        return f"The omnibus test indicates differences among groups (p={p:.3g}); {effect.get('name')}={fmt_num(effect.get('value'))} ({effect.get('magnitude')}). Inspect the adjusted pairwise comparisons for where the differences lie; this is not proof of a causal mechanism."
    return f"The omnibus test does not provide evidence of differences among groups (p={p:.3g}); {effect.get('name')}={fmt_num(effect.get('value'))}. Absence of evidence is not evidence of no difference."


# ---------------------------------------------------------------------------
# Correlation, regression, contingency
# ---------------------------------------------------------------------------


def _pearson(x: np.ndarray, y: np.ndarray, alpha: float = 0.05) -> dict[str, Any]:
    n = len(x)
    if n < 3:
        raise StatsError("Pearson correlation needs at least 3 pairs")
    r = float(np.corrcoef(x, y)[0, 1])
    if abs(r) >= 1.0:
        p = 0.0
        ci = [r, r]
    else:
        t = r * math.sqrt((n - 2) / (1 - r * r))
        p = t_two_sided_p(t, n - 2)
        z = math.atanh(r)
        se = 1 / math.sqrt(n - 3)
        zc = normal_ppf(1 - alpha / 2)
        ci = [math.tanh(z - zc * se), math.tanh(z + zc * se)]
    return {"method": "Pearson r", "n": n, "r": r, "p": float(p), "ci_low": ci[0], "ci_high": ci[1], "df": n - 2}


def _spearman(x: np.ndarray, y: np.ndarray, alpha: float = 0.05) -> dict[str, Any]:
    n = len(x)
    rx = pd.Series(x).rank(method="average").to_numpy()
    ry = pd.Series(y).rank(method="average").to_numpy()
    rho = float(np.corrcoef(rx, ry)[0, 1])
    if n < 3:
        raise StatsError("Spearman correlation needs at least 3 pairs")
    if abs(rho) >= 1.0:
        p, ci = 0.0, [rho, rho]
    else:
        t = rho * math.sqrt((n - 2) / (1 - rho * rho))
        p = t_two_sided_p(t, n - 2)
        z = math.atanh(rho)
        se = 1 / math.sqrt(n - 3)
        zc = normal_ppf(1 - alpha / 2)
        ci = [math.tanh(z - zc * se), math.tanh(z + zc * se)]
    return {"method": "Spearman rho", "n": n, "r": rho, "p": float(p), "ci_low": ci[0], "ci_high": ci[1], "df": n - 2}


def correlate(df: pd.DataFrame, analysis: Mapping[str, Any], alpha: float = 0.05) -> dict[str, Any]:
    variables = [str(v) for v in (analysis.get("variables") or [])]
    if len(variables) < 2:
        raise StatsError("correlate analysis needs at least two variables")
    method = str(analysis.get("method") or "auto").lower()
    correction = str(analysis.get("correction") or "holm").lower()
    for v in variables:
        if v not in df.columns:
            raise StatsError(f"variable not found: {v}")
    pairs = []
    for i in range(len(variables)):
        for j in range(i + 1, len(variables)):
            a, b = variables[i], variables[j]
            sub = df[[a, b]].copy()
            sub[a] = _numeric(sub[a])
            sub[b] = _numeric(sub[b])
            sub = sub.dropna()
            x = sub[a].to_numpy(float)
            y = sub[b].to_numpy(float)
            if len(x) < 3:
                pairs.append({"x": a, "y": b, "error": "fewer than 3 complete pairs", "n": len(x)})
                continue
            chosen = method
            if method in {"auto", ""}:
                nx = normality_test(x, alpha)
                ny = normality_test(y, alpha)
                chosen = "pearson" if (nx.get("normal") is not False and ny.get("normal") is not False) else "spearman"
            else:
                nx = normality_test(x, alpha)
                ny = normality_test(y, alpha)
            if chosen == "pearson":
                res = _pearson(x, y, alpha)
                alt = _spearman(x, y, alpha)
            elif chosen == "spearman":
                res = _spearman(x, y, alpha)
                alt = _pearson(x, y, alpha)
            else:
                raise StatsError(f"unsupported correlation method: {chosen}")
            pairs.append({
                "x": a, "y": b, "chosen_method": res["method"], "n": res["n"],
                "estimate": res["r"], "p_raw": res["p"], "ci_low": res["ci_low"], "ci_high": res["ci_high"],
                "alternative_method": alt["method"], "alternative_estimate": alt["r"], "alternative_p": alt["p"],
                "normality_x": nx, "normality_y": ny,
                "magnitude": magnitude_label("pearson_r" if chosen == "pearson" else "spearman_rho", res["r"]),
            })
    valid = [p for p in pairs if p.get("p_raw") is not None]
    if valid:
        adj = adjust_pvalues([p["p_raw"] for p in valid], correction)
        for p, pa in zip(valid, adj):
            p["p_adjusted"] = pa
            p["significant_adjusted"] = bool(pa < alpha)
    assumptions = []
    for v in variables:
        assumptions.append({"test": "normality", "group": v, "result": normality_test(_numeric(df[v]).dropna(), alpha)})
    return {"type": "correlate", "variables": variables, "method": method, "correction": correction, "pairs": pairs, "n_pairs": len(pairs), "assumptions": assumptions}


def _ols_fit(y: np.ndarray, X: np.ndarray, names: Sequence[str], alpha: float, robust: str = "none") -> dict[str, Any]:
    n, p = X.shape
    if n <= p:
        raise StatsError(f"not enough complete rows for regression: n={n}, parameters={p}")
    xtx = X.T @ X
    if np.linalg.matrix_rank(xtx) < p:
        raise StatsError("design matrix is rank deficient (collinear predictors); choose a smaller predictor set")
    inv = np.linalg.inv(xtx)
    beta = inv @ X.T @ y
    fitted = X @ beta
    resid = y - fitted
    sse = float(np.sum(resid ** 2))
    sst = float(np.sum((y - np.mean(y)) ** 2))
    df_resid = n - p
    mse = sse / df_resid if df_resid > 0 else float("nan")
    cov = mse * inv
    se = np.sqrt(np.diag(cov))
    tvals = beta / se
    pvals = np.array([t_two_sided_p(float(t), df_resid) for t in tvals])
    tcrit = t_ppf(1 - alpha / 2, df_resid)
    # HC3 covariance
    h = np.einsum("ij,jk,ik->i", X, inv, X)
    w = np.where((1 - h) > 0, resid ** 2 / (1 - h) ** 2, 0.0)
    cov_hc3 = inv @ (X.T @ np.diag(w) @ X) @ inv
    se_hc3 = np.sqrt(np.diag(cov_hc3))
    t_hc3 = beta / se_hc3
    p_hc3 = np.array([t_two_sided_p(float(t), df_resid) for t in t_hc3])
    # VIF for non-intercept terms
    vif = {}
    for j in range(1, p):
        try:
            others = np.delete(X, j, axis=1)
            bj = np.linalg.lstsq(others, X[:, j], rcond=None)[0]
            r2j = 1 - float(np.sum((X[:, j] - others @ bj) ** 2) / np.sum((X[:, j] - np.mean(X[:, j])) ** 2))
            vif[names[j]] = float(1 / (1 - r2j)) if r2j < 1 else float("inf")
        except Exception:
            vif[names[j]] = None
    # model F test (excluding intercept)
    k = p - 1
    ssr = sst - sse
    if k > 0 and df_resid > 0:
        fstat = (ssr / k) / (sse / df_resid)
        fp = f_sf(fstat, k, df_resid)
    else:
        fstat, fp = None, None
    r2 = 1 - sse / sst if sst > 0 else None
    adj = 1 - (1 - r2) * (n - 1) / (n - p) if r2 is not None and n > p else None
    coefs = []
    for j, name in enumerate(names):
        coefs.append({
            "term": name,
            "estimate": float(beta[j]),
            "se": float(se[j]),
            "t": float(tvals[j]),
            "p": float(pvals[j]),
            "ci_low": float(beta[j] - tcrit * se[j]),
            "ci_high": float(beta[j] + tcrit * se[j]),
            "se_hc3": float(se_hc3[j]),
            "t_hc3": float(t_hc3[j]),
            "p_hc3": float(p_hc3[j]),
            "ci_low_hc3": float(beta[j] - tcrit * se_hc3[j]),
            "ci_high_hc3": float(beta[j] + tcrit * se_hc3[j]),
        })
    # Breusch-Pagan auxiliary regression of squared residuals
    bp_stat = bp_p = None
    try:
        e2 = resid ** 2
        aux = np.column_stack([np.ones(n), X[:, 1:]])
        ab = np.linalg.lstsq(aux, e2, rcond=None)[0]
        ae = e2 - aux @ ab
        r2aux = 1 - float(np.sum(ae ** 2) / np.sum((e2 - np.mean(e2)) ** 2))
        bp_stat = n * r2aux
        bp_p = chi2_sf(bp_stat, max(1, p - 1))
    except Exception:
        pass
    jb = normality_test(resid, alpha)
    # Cook's distance
    cook = (resid ** 2 / (p * mse)) * (h / np.maximum((1 - h) ** 2, 1e-15))
    out = {
        "n": n,
        "parameters": p,
        "df_resid": df_resid,
        "r_squared": r2,
        "adj_r_squared": adj,
        "F": fstat,
        "F_df": [k, df_resid] if k > 0 else None,
        "F_p": fp,
        "rmse": math.sqrt(mse),
        "coefficients": coefs,
        "vif": vif,
        "breusch_pagan": {"statistic": bp_stat, "df": max(1, p - 1), "p": bp_p} if bp_stat is not None else None,
        "residual_normality": jb,
        "cooks_distance_max": float(np.max(cook)) if len(cook) else None,
        "influential_n": int(np.sum(cook > 4 / n)) if n else 0,
        "robust": robust,
    }
    return out


def regress(df: pd.DataFrame, analysis: Mapping[str, Any], alpha: float = 0.05) -> dict[str, Any]:
    outcome = str(analysis.get("outcome") or "")
    predictors = [str(x) for x in (analysis.get("predictors") or [])]
    if not outcome or not predictors:
        raise StatsError("regress analysis requires outcome and predictors")
    for v in [outcome] + predictors:
        if v not in df.columns:
            raise StatsError(f"variable not found: {v}")
    cat = [str(x) for x in (analysis.get("categorical") or [])]
    for v in predictors:
        if v not in cat and (df[v].dtype == object or str(df[v].dtype).startswith("string") or df[v].nunique() <= 2 and df[v].dtype == bool):
            cat.append(v)
    sub = df[[outcome] + predictors].copy()
    sub[outcome] = _numeric(sub[outcome])
    for v in predictors:
        if v not in cat:
            sub[v] = _numeric(sub[v])
        else:
            sub[v] = sub[v].map(lambda x: as_text(x).strip() if x is not None else np.nan)
    sub = sub.dropna()
    y = sub[outcome].to_numpy(float)
    if len(y) <= len(predictors) + 1:
        raise StatsError("not enough complete observations for regression")
    cols = [np.ones(len(sub))]
    names = ["(Intercept)"]
    dummy_map: dict[str, list[str]] = {}
    for v in predictors:
        if v in cat:
            dummies = pd.get_dummies(sub[v], prefix=v, drop_first=True, dtype=float)
            for c in dummies.columns:
                cols.append(dummies[c].to_numpy(float))
                names.append(c)
            dummy_map[v] = [c for c in dummies.columns]
        else:
            cols.append(sub[v].to_numpy(float))
            names.append(v)
    X = np.column_stack(cols)
    fit = _ols_fit(y, X, names, alpha, str(analysis.get("robust") or "none"))
    # Standardized coefficients for continuous terms.
    sd_y = float(np.std(y, ddof=1))
    for row in fit["coefficients"]:
        term = row["term"]
        if term == "(Intercept)" or sd_y == 0:
            row["standardized"] = None
            continue
        if term in sub.columns:
            sx = float(np.std(sub[term], ddof=1))
            row["standardized"] = float(row["estimate"] * sx / sd_y)
        else:
            row["standardized"] = None
    fit.update({"type": "regress", "outcome": outcome, "predictors": predictors, "categorical": cat, "dummy_map": dummy_map, "alpha": alpha})
    fit["primary_test"] = {"method": "OLS model F test", "statistic": fit.get("F"), "df": (fit.get("F_df") or [None, None])[0], "df2": (fit.get("F_df") or [None, None])[1], "p": fit.get("F_p")}
    # interpretation of model and focal terms
    notes = []
    if fit["r_squared"] is not None:
        notes.append(f"Model R²={fit['r_squared']:.4g}, adjusted R²={fit['adj_r_squared']:.4g}.")
    if fit.get("F_p") is not None:
        notes.append(f"Overall F test p={fit['F_p']:.3g}.")
    if fit.get("breusch_pagan") and fit["breusch_pagan"].get("p") is not None:
        if fit["breusch_pagan"]["p"] < alpha:
            notes.append("Breusch-Pagan suggests heteroscedasticity; inspect HC3 intervals as a sensitivity analysis.")
    if fit.get("residual_normality", {}).get("normal") is False:
        notes.append("Residual normality is not supported; report this limitation and prefer HC3 or a different model if appropriate.")
    fit["interpretation"] = " ".join(notes) + " Coefficients are adjusted associations under the model; do not infer causality without a causal design."
    return fit


def _fisher_exact_2x2(table: np.ndarray) -> float:
    a, b = int(table[0, 0]), int(table[0, 1])
    c, d = int(table[1, 0]), int(table[1, 1])
    n = a + b + c + d
    r1, c1 = a + b, a + c
    lo, hi = max(0, c1 - (n - r1)), min(r1, c1)
    def prob(k: int) -> float:
        return math.comb(r1, k) * math.comb(n - r1, c1 - k) / math.comb(n, c1)
    p_obs = prob(a)
    p = sum(prob(k) for k in range(lo, hi + 1) if prob(k) <= p_obs + 1e-15)
    return float(min(1.0, p))


def crosstab_analysis(df: pd.DataFrame, analysis: Mapping[str, Any], alpha: float = 0.05) -> dict[str, Any]:
    row = str(analysis.get("row") or "")
    col = str(analysis.get("col") or "")
    if not row or not col:
        raise StatsError("crosstab analysis requires row and col")
    for v in (row, col):
        if v not in df.columns:
            raise StatsError(f"variable not found: {v}")
    sub = df[[row, col]].copy()
    sub[row] = sub[row].map(lambda x: as_text(x).strip() if x is not None else np.nan)
    sub[col] = sub[col].map(lambda x: as_text(x).strip() if x is not None else np.nan)
    sub = sub.dropna()
    tab = pd.crosstab(sub[row], sub[col])
    arr = tab.to_numpy(dtype=float)
    if arr.shape[0] < 2 or arr.shape[1] < 2:
        raise StatsError("crosstab needs at least a 2x2 table after dropping missing")
    try:
        if SCIPY:
            chi2, p, dof, expected = _scipy_stats.chi2_contingency(arr, correction=False)
            method = "Pearson chi-square"
        else:
            expected = np.outer(arr.sum(1), arr.sum(0)) / arr.sum()
            chi2 = float(np.sum((arr - expected) ** 2 / expected))
            dof = (arr.shape[0] - 1) * (arr.shape[1] - 1)
            p = chi2_sf(chi2, dof)
            method = "Pearson chi-square (fallback)"
    except Exception as exc:
        raise StatsError(f"chi-square failed: {exc}") from exc
    n = float(arr.sum())
    v = math.sqrt(chi2 / (n * (min(arr.shape) - 1))) if min(arr.shape) > 1 else None
    boot_v = bootstrap_cramers_v(sub[row].to_numpy(), sub[col].to_numpy()) if v is not None else {"ci_low": None, "ci_high": None, "reps": 0, "seed": 20261214}
    fisher_p = _fisher_exact_2x2(arr) if arr.shape == (2, 2) else None
    or_info = None
    if arr.shape == (2, 2):
        a, b, c, d = [float(x) for x in arr.flatten()]
        aa, bb, cc, dd = a + 0.5, b + 0.5, c + 0.5, d + 0.5
        odds = (aa * dd) / (bb * cc)
        se = math.sqrt(1 / aa + 1 / bb + 1 / cc + 1 / dd)
        zc = normal_ppf(1 - alpha / 2)
        or_info = {"odds_ratio": odds, "ci_low": math.exp(math.log(odds) - zc * se), "ci_high": math.exp(math.log(odds) + zc * se), "haldane_correction": True}
    return {
        "type": "crosstab", "row": row, "col": col, "table": tab.to_dict(), "n": int(n),
        "primary_test": {"method": method, "statistic": float(chi2), "df": int(dof), "p": float(p)},
        "test": {"method": method, "chi2": float(chi2), "df": int(dof), "p": float(p)},
        "fisher_exact_p": fisher_p, "cramers_v": v, "cramers_v_ci_low": boot_v.get("ci_low"), "cramers_v_ci_high": boot_v.get("ci_high"), "magnitude": magnitude_label("cramers_v", v),
        "effect_size": {"name": "Cramer's V", "value": v, "ci_low": boot_v.get("ci_low"), "ci_high": boot_v.get("ci_high"), "reps": boot_v.get("reps"), "seed": boot_v.get("seed"), "magnitude": magnitude_label("cramers_v", v)},
        "odds_ratio": or_info,
        "expected_min": float(np.min(expected)), "assumption": "Chi-square expected counts should be >=5 in most cells; if sparse, prefer Fisher exact (2x2) or collapse categories.",
        "interpretation": interpret_crosstab(float(p), v, alpha),
    }


def interpret_crosstab(p: float | None, v: float | None, alpha: float) -> str:
    if p is None:
        return "The association test could not be computed."
    if p < alpha:
        return f"There is evidence of an association between the two categorical variables (p={p:.3g}); Cramér's V={fmt_num(v)} ({magnitude_label('cramers_v', v)}). This does not establish direction or causation."
    return f"The data do not provide evidence of an association (p={p:.3g}); Cramér's V={fmt_num(v)}. Absence of evidence is not proof of independence."


# ---------------------------------------------------------------------------
# Descriptive analysis and chart helpers
# ---------------------------------------------------------------------------


def describe_analysis(df: pd.DataFrame, analysis: Mapping[str, Any], alpha: float = 0.05) -> dict[str, Any]:
    variables = [str(v) for v in (analysis.get("variables") or [])]
    group_by = [str(v) for v in (analysis.get("group_by") or [])]
    if not variables:
        raise StatsError("describe analysis requires variables")
    for v in variables + group_by:
        if v not in df.columns:
            raise StatsError(f"variable not found: {v}")
    numeric_vars = [v for v in variables if pd.api.types.is_numeric_dtype(df[v]) or pd.to_numeric(df[v], errors="coerce").notna().mean() >= 0.8]
    categorical_vars = [v for v in variables if v not in numeric_vars]
    if not group_by:
        return {
            "type": "describe",
            "variables": variables,
            "numeric": [{"variable": v, **describe_series(_numeric(df[v]).dropna(), alpha)} for v in numeric_vars],
            "categorical": [{"variable": v, **describe_categorical(df[v])} for v in categorical_vars],
        }
    # grouped descriptive summaries
    temp = df[group_by + variables].copy()
    for v in numeric_vars:
        temp[v] = _numeric(temp[v])
    groups = []
    combo_keys = group_by[0] if len(group_by) == 1 else None
    if combo_keys:
        levels = [as_text(x) for x in pd.unique(temp[combo_keys].dropna())]
        for level in levels:
            sub = temp[temp[combo_keys].map(as_text) == level]
            groups.append({"group": {combo_keys: level}, "n": int(len(sub)), "numeric": [{"variable": v, **describe_series(sub[v].dropna(), alpha)} for v in numeric_vars], "categorical": [{"variable": v, **describe_categorical(sub[v])} for v in categorical_vars]})
    else:
        for _, sub in temp.groupby(group_by, dropna=True):
            key = {g: as_text(sub.iloc[0][g]) for g in group_by}
            groups.append({"group": key, "n": int(len(sub)), "numeric": [{"variable": v, **describe_series(sub[v].dropna(), alpha)} for v in numeric_vars], "categorical": [{"variable": v, **describe_categorical(sub[v])} for v in categorical_vars]})
    return {"type": "describe", "variables": variables, "group_by": group_by, "groups": groups}


def _svg_escape(text: Any) -> str:
    s = as_text(text)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _svg_axes(width: int, height: int, left: int, top: int, bottom: int, right: int, ymin: float, ymax: float, ylabel: str, xlabels: Sequence[str], title: str) -> list[str]:
    if ymax <= ymin:
        ymax = ymin + 1
    pad = (ymax - ymin) * 0.08
    ymin2, ymax2 = ymin - pad, ymax + pad
    def yp(v: float) -> float:
        return top + (height - top - bottom) * (1 - (v - ymin2) / (ymax2 - ymin2))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
             '<style>text{font-family:Arial,Helvetica,sans-serif;fill:#263238}.axis{stroke:#455a64;stroke-width:1}.tick{stroke:#90a4ae;stroke-width:1}.pt{opacity:.55}</style>',
             f'<text x="{width/2:.0f}" y="28" text-anchor="middle" font-size="18" font-weight="600">{_svg_escape(title)}</text>',
             f'<line class="axis" x1="{left}" y1="{height-bottom}" x2="{width-right}" y2="{height-bottom}"/>',
             f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{height-bottom}"/>',
             f'<text x="18" y="{height/2:.0f}" transform="rotate(-90 18 {height/2:.0f})" text-anchor="middle" font-size="13">{_svg_escape(ylabel)}</text>']
    for k in range(5):
        val = ymin2 + (ymax2 - ymin2) * k / 4
        yy = yp(val)
        parts.append(f'<line class="tick" x1="{left-5}" y1="{yy:.1f}" x2="{left}" y2="{yy:.1f}"/>')
        parts.append(f'<text x="{left-10}" y="{yy+4:.1f}" text-anchor="end" font-size="11">{fmt_num(val, 3)}</text>')
    n = len(xlabels)
    step = (width - left - right) / max(1, n)
    for i, label in enumerate(xlabels):
        x = left + step * (i + 0.5)
        parts.append(f'<text x="{x:.1f}" y="{height-bottom+20}" text-anchor="middle" font-size="12">{_svg_escape(label)}</text>')
    return parts


def svg_group_chart(groups: Sequence[np.ndarray], labels: Sequence[str], title: str, ylabel: str, path: Path) -> None:
    width, height, left, top, bottom, right = 860, 520, 75, 50, 80, 30
    allv = np.concatenate([np.asarray(g, float) for g in groups])
    ymin, ymax = float(np.min(allv)), float(np.max(allv))
    parts = _svg_axes(width, height, left, top, bottom, right, ymin, ymax, ylabel, labels, title)
    plot_w = width - left - right
    step = plot_w / max(1, len(groups))
    pad = (ymax - ymin) * 0.08 or 1
    ymin2, ymax2 = ymin - pad, ymax + pad
    def yp(v: float) -> float:
        return top + (height - top - bottom) * (1 - (v - ymin2) / (ymax2 - ymin2))
    rng = np.random.default_rng(20261214)
    for i, (g, label) in enumerate(zip(groups, labels)):
        arr = np.asarray(g, float)
        cx = left + step * (i + 0.5)
        w = min(55, step * 0.35)
        q1, med, q3 = np.percentile(arr, [25, 50, 75])
        lo, hi = np.min(arr), np.max(arr)
        parts.append(f'<line class="axis" x1="{cx:.1f}" y1="{yp(lo):.1f}" x2="{cx:.1f}" y2="{yp(hi):.1f}"/>')
        parts.append(f'<line class="axis" x1="{cx-w/3:.1f}" y1="{yp(lo):.1f}" x2="{cx+w/3:.1f}" y2="{yp(lo):.1f}"/>')
        parts.append(f'<line class="axis" x1="{cx-w/3:.1f}" y1="{yp(hi):.1f}" x2="{cx+w/3:.1f}" y2="{yp(hi):.1f}"/>')
        parts.append(f'<rect x="{cx-w/2:.1f}" y="{yp(q3):.1f}" width="{w:.1f}" height="{max(1, yp(q1)-yp(q3)):.1f}" fill="#cfd8dc" stroke="#455a64"/>')
        parts.append(f'<line class="axis" x1="{cx-w/2:.1f}" y1="{yp(med):.1f}" x2="{cx+w/2:.1f}" y2="{yp(med):.1f}"/>')
        jitter = rng.uniform(-w * 0.6, w * 0.6, len(arr))
        for x, y in zip(jitter, arr):
            parts.append(f'<circle class="pt" cx="{cx+x:.1f}" cy="{yp(float(y)):.1f}" r="2.2" fill="#1565c0"/>')
        parts.append(f'<text x="{cx:.1f}" y="{height-bottom+38}" text-anchor="middle" font-size="11" fill="#455a64">n={len(arr)}</text>')
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


def svg_scatter(x: Sequence[float], y: Sequence[float], xlabel: str, ylabel: str, title: str, path: Path, fit: Mapping[str, Any] | None = None) -> None:
    width, height, left, top, bottom, right = 860, 520, 75, 50, 80, 30
    xv, yv = np.asarray(x, float), np.asarray(y, float)
    xmin, xmax, ymin, ymax = float(np.min(xv)), float(np.max(xv)), float(np.min(yv)), float(np.max(yv))
    parts = _svg_axes(width, height, left, top, bottom, right, ymin, ymax, ylabel, [], title)
    xpad = (xmax - xmin) * 0.06 or 1
    ypad = (ymax - ymin) * 0.06 or 1
    xmin2, xmax2 = xmin - xpad, xmax + xpad
    ymin2, ymax2 = ymin - ypad, ymax + ypad
    def xp(v: float) -> float:
        return left + (width - left - right) * (v - xmin2) / (xmax2 - xmin2)
    def yp(v: float) -> float:
        return top + (height - top - bottom) * (1 - (v - ymin2) / (ymax2 - ymin2))
    for k in range(5):
        val = xmin2 + (xmax2 - xmin2) * k / 4
        xx = xp(val)
        parts.append(f'<line class="tick" x1="{xx:.1f}" y1="{height-bottom}" x2="{xx:.1f}" y2="{height-bottom+5}"/>')
        parts.append(f'<text x="{xx:.1f}" y="{height-bottom+20}" text-anchor="middle" font-size="11">{fmt_num(val, 3)}</text>')
    parts.append(f'<text x="{(left+width-right)/2:.0f}" y="{height-20}" text-anchor="middle" font-size="13">{_svg_escape(xlabel)}</text>')
    for xv_, yv_ in zip(xv, yv):
        parts.append(f'<circle class="pt" cx="{xp(float(xv_)):.1f}" cy="{yp(float(yv_)):.1f}" r="2.5" fill="#1565c0"/>')
    if fit and fit.get("slope") is not None and fit.get("intercept") is not None:
        x1, x2 = float(np.min(xv)), float(np.max(xv))
        y1 = float(fit["intercept"]) + float(fit["slope"]) * x1
        y2 = float(fit["intercept"]) + float(fit["slope"]) * x2
        parts.append(f'<line x1="{xp(x1):.1f}" y1="{yp(y1):.1f}" x2="{xp(x2):.1f}" y2="{yp(y2):.1f}" stroke="#c62828" stroke-width="2"/>')
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Contract adaptation, orchestration and reports
# ---------------------------------------------------------------------------


def _resolve_contract_value(value: Any, base_dirs: Sequence[Path]) -> Any:
    """Resolve a separately stored JSON output contract (path or path object)."""
    if isinstance(value, str):
        candidate = value.strip()
        if not candidate:
            return value
        p = Path(candidate)
        candidates = [p] if p.is_absolute() else [base / p for base in base_dirs]
        for trial in candidates:
            if trial.exists() and trial.is_file():
                try:
                    loaded = jload(trial)
                except Exception:
                    continue
                if isinstance(loaded, Mapping):
                    return loaded
        return value
    if isinstance(value, Mapping) and set(value.keys()) <= {"path", "file", "filename"}:
        for key in ("path", "file", "filename"):
            if isinstance(value.get(key), str):
                resolved = _resolve_contract_value(value[key], base_dirs)
                if isinstance(resolved, Mapping):
                    return resolved
    return value


def _discover_contract_file(case_path: Path, plan_dir: Path, case_data: Any) -> Mapping[str, Any] | None:
    """Find a single separately supplied output-contract JSON when no mapping was embedded."""
    candidates: list[Mapping[str, Any]] = []
    for directory in (case_path.parent, plan_dir):
        if not directory.exists():
            continue
        for p in sorted(directory.glob("*.json")):
            low = p.name.casefold()
            if "contract" not in low or any(w in low for w in ("synthetic", "example", "template")):
                continue
            try:
                obj = jload(p)
            except Exception:
                continue
            if isinstance(obj, Mapping) and any(k in obj for k in ("required_fields", "required_files", "fields", "properties")):
                candidates.append(obj)
    # Only auto-adopt an unambiguous separate contract.
    unique = []
    for obj in candidates:
        if obj not in unique:
            unique.append(obj)
    return unique[0] if len(unique) == 1 else None


def _find_output_contract(case_data: Any, plan: Mapping[str, Any], base_dirs: Sequence[Path] | None = None) -> Any:
    base_dirs = list(base_dirs or [])
    if plan.get("output_contract") is not None:
        return _resolve_contract_value(plan.get("output_contract"), base_dirs)
    if plan.get("output_contract_path") is not None:
        return _resolve_contract_value(plan.get("output_contract_path"), base_dirs)
    if isinstance(case_data, Mapping):
        if "output_contract" in case_data:
            return _resolve_contract_value(case_data["output_contract"], base_dirs)
        if "output_contract_path" in case_data:
            return _resolve_contract_value(case_data["output_contract_path"], base_dirs)
        for path, val in walk_json(case_data):
            leaf = path.split(".")[-1]
            if leaf in {"output_contract", "output_contract_path"}:
                return _resolve_contract_value(val, base_dirs)
    return None


_CONTRACT_FILE_KEYS = {
    "required_files", "required_outputs", "output_files", "artifacts",
    "deliverables", "files", "required_artifacts", "output_artifacts",
    "filenames", "expected_outputs", "outputs",
}
_CONTRACT_FIELD_KEYS = {
    "required_fields", "result_fields", "top_level_fields", "fields",
    "required_keys", "required_json_keys", "required_result_fields",
    "result_keys", "json_keys", "required_sections",
}


def _contract_looks_like_file(value: Any) -> bool:
    text = as_text(value).strip()
    if not text or "\n" in text or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        return False
    return bool(re.search(r"\.[A-Za-z0-9]{1,8}$", text)) or "/" in text or "\\" in text


def _required_contract_fields(contract: Any) -> list[str]:
    """Recursively collect required *result* field names from a contract.

    Nested JSON-Schema ``required`` lists describe fields of a nested object,
    not top-level result fields, so recursion stops at ``properties`` and at
    field-list declarations.  This avoids creating misleading top-level nulls
    while still supporting contracts with wrappers around field lists.
    """
    names: list[str] = []

    def add_names(value: Any) -> None:
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            names.extend(as_text(k) for k in value.keys())
        elif isinstance(value, (list, tuple)):
            for item in value:
                if isinstance(item, Mapping):
                    nm = item.get("name") or item.get("field") or item.get("key")
                    if nm:
                        names.append(as_text(nm))
                elif isinstance(item, str):
                    names.append(item)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = as_text(key).casefold()
                if low in _CONTRACT_FIELD_KEYS:
                    add_names(value)
                    continue
                if low == "properties" and isinstance(value, Mapping):
                    names.extend(as_text(k) for k in value.keys())
                    continue
                if low == "required" and isinstance(value, (list, tuple)):
                    if not any(_contract_looks_like_file(x) for x in value if isinstance(x, str)):
                        add_names(value)
                    continue
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    if isinstance(contract, Mapping):
        walk(contract)
    elif isinstance(contract, (list, tuple)):
        walk(contract)
    return list(dict.fromkeys(n for n in (as_text(x).strip() for x in names) if n))


def _contract_files(contract: Any) -> list[str]:
    """Extract file names declared by common output-contract conventions."""
    names: list[str] = []

    def collect(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            names.append(value)
        elif isinstance(value, Mapping):
            for key, child in value.items():
                if _contract_looks_like_file(key):
                    names.append(as_text(key))
                collect(child, depth + 1)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child, depth + 1)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, Mapping):
            for key, value in node.items():
                low = as_text(key).casefold()
                if low in _CONTRACT_FILE_KEYS:
                    collect(value)
                if isinstance(value, (Mapping, list, tuple)):
                    walk(value, depth + 1)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child, depth + 1)

    if isinstance(contract, Mapping):
        walk(contract)
    elif isinstance(contract, (list, tuple)):
        walk(contract)
    out: list[str] = []
    for name in names:
        name = as_text(name).strip()
        if not name or not _contract_looks_like_file(name):
            continue
        p = Path(name)
        if p.is_absolute() or ".." in p.parts:
            continue
        if name not in out:
            out.append(name)
    return out


def _write_delimited_copy(src: Path, dst: Path, delimiter: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    with dst.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=delimiter, lineterminator="\n")
        writer.writerows(rows)


def _contract_alias_source_key(requested: str, out_names: Mapping[str, str]) -> str | None:
    """Map a requested contract filename to a canonical engine artifact.

    Only clear semantic matches are made; unknown requested formats are left
    missing and reported honestly rather than copying a random table.
    """
    name = Path(requested).name.casefold()
    suffix = Path(requested).suffix.casefold()
    if suffix in {".csv", ".tsv", ".psv"}:
        if any(w in name for w in ("clean", "cleaned", "tidy", "processed")):
            return "cleaned_data"
        if "assump" in name:
            return "assumption_checks"
        if "coefficient" in name or "regress" in name or "beta" in name:
            return "coefficients"
        if any(w in name for w in ("posthoc", "post_hoc", "post-hoc", "pairwise")):
            return "posthoc"
        if any(w in name for w in ("descriptive", "descriptives")) or name in {"summary_stats.csv", "summary_statistics.csv"}:
            return "descriptive_statistics"
        if ("quality" in name or "missing" in name or "outlier" in name or "duplicate" in name) and ("column" in name or "variable" in name or "profile" in name):
            return "data_quality_columns"
        if any(w in name for w in ("result", "stat", "summary", "test", "analysis")):
            return "analysis_results"
    elif suffix == ".json":
        if any(w in name for w in ("quality", "missing", "outlier", "duplicate")):
            return "data_quality"
    elif suffix in {".md", ".markdown", ".txt"}:
        if "report" in name or "interpret" in name or "summary" in name:
            return "report_md"
        if suffix == ".txt" and "log" in name:
            return "run_log"
    return None


def materialize_contract_file_aliases(out_dir: Path, required_files: Sequence[str], out_names: Mapping[str, str]) -> list[dict[str, Any]]:
    """Create missing contract filenames as explicit copies of engine outputs."""
    aliases: list[dict[str, Any]] = []
    delayed_keys = {"report_md", "result_json", "verification", "run_log"}
    lookup = dict(out_names)
    lookup.setdefault("data_quality_columns", "data_quality_columns.csv")
    lookup.setdefault("run_log", "run.log")
    for required in required_files:
        dst = out_dir / Path(required)
        if dst.exists():
            continue
        source_key = _contract_alias_source_key(required, lookup)
        if not source_key or source_key in delayed_keys:
            continue
        source = out_dir / lookup[source_key]
        if not source.exists():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.suffix.casefold() in {".csv", ".tsv", ".psv"} and source.suffix.casefold() in {".csv", ".tsv", ".psv"} and dst.suffix.casefold() != source.suffix.casefold():
            delimiter = "\t" if dst.suffix.casefold() == ".tsv" else "|" if dst.suffix.casefold() == ".psv" else ","
            _write_delimited_copy(source, dst, delimiter)
        else:
            shutil.copy2(source, dst)
        aliases.append({"requested": required, "path": Path(required).as_posix(), "alias_of": lookup[source_key], "source_key": source_key, "bytes": dst.stat().st_size, "sha256": sha256_file(dst)})
    return aliases


def _resolve_placeholders(root: Any, template: Any) -> Any:
    if isinstance(template, Mapping):
        return {k: _resolve_placeholders(root, v) for k, v in template.items()}
    if isinstance(template, list):
        return [_resolve_placeholders(root, v) for v in template]
    if isinstance(template, str):
        m = re.fullmatch(r"\{\{\s*(.*?)\s*\}\}", template)
        if m:
            try:
                return json_path_get(root, m.group(1))
            except Exception:
                return template
        def repl(mm: re.Match[str]) -> str:
            try:
                val = json_path_get(root, mm.group(1))
                return json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else as_text(val)
            except Exception:
                return mm.group(0)
        return re.sub(r"\{\{\s*(.*?)\s*\}\}", repl, template)
    return template


def _common_alias(name: str, result: Mapping[str, Any]) -> Any:
    aliases = {
        "cleaned_rows": ("summary", "rows_after_prep"),
        "n_rows": ("summary", "rows_after_prep"),
        "analysis_count": ("summary", "analyses_total"),
        "completed_analyses": ("summary", "analyses_completed"),
        "missing_cells": ("data_quality", "total_missing"),
        "duplicate_rows": ("data_quality", "exact_duplicate_rows_flagged"),
        "outlier_rows_removed": ("data_quality", "outlier_rows_removed"),
        "effect_sizes": ("effect_sizes",),
        "assumptions": ("assumptions",),
    }
    if name in aliases:
        try:
            return json_path_get(result, ".".join(aliases[name]))
        except Exception:
            return None
    return None


def _flatten_analysis_rows(analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    t = analysis.get("primary_test") or {}
    eff = analysis.get("effect_size") or {}
    est = analysis.get("estimate") or {}
    base = {
        "analysis_id": analysis.get("id"),
        "type": analysis.get("type"),
        "outcome": analysis.get("outcome"),
        "group": analysis.get("group"),
        "design": analysis.get("design"),
        "method": t.get("method") or (analysis.get("test") or {}).get("method") or ("OLS" if analysis.get("type") == "regress" else None),
        "n": analysis.get("n_pairs") if analysis.get("design") == "paired" else (analysis.get("n_total") or analysis.get("n")),
        "statistic": t.get("statistic") or t.get("F") or t.get("H") or t.get("chi2") or t.get("U"),
        "df": t.get("df") if t.get("df") is not None else t.get("df1"),
        "df2": t.get("df2"),
        "p_value": t.get("p"),
        "p_adjusted": None,
        "effect_name": eff.get("name"),
        "effect_value": eff.get("value"),
        "effect_ci_low": eff.get("ci_low"),
        "effect_ci_high": eff.get("ci_high"),
        "estimate": est.get("value"),
        "estimate_ci_low": est.get("ci_low"),
        "estimate_ci_high": est.get("ci_high"),
        "interpretation": analysis.get("interpretation"),
    }
    typ = analysis.get("type")
    if typ == "correlate":
        rows = []
        for p in analysis.get("pairs") or []:
            if p.get("error"):
                continue
            rows.append({
                **base,
                "outcome": f"{p.get('x')} vs {p.get('y')}",
                "method": p.get("chosen_method"),
                "n": p.get("n"),
                "statistic": p.get("estimate"),
                "df": None,
                "p_value": p.get("p_raw"),
                "p_adjusted": p.get("p_adjusted"),
                "effect_name": p.get("chosen_method"),
                "effect_value": p.get("estimate"),
                "effect_ci_low": p.get("ci_low"),
                "effect_ci_high": p.get("ci_high"),
                "estimate": p.get("estimate"),
                "estimate_ci_low": p.get("ci_low"),
                "estimate_ci_high": p.get("ci_high"),
                "interpretation": f"{p.get('chosen_method')} estimate={fmt_num(p.get('estimate'))}; adjusted p={fmt_num(p.get('p_adjusted'))}.",
            })
        return rows
    if typ == "crosstab":
        test = analysis.get("test") or {}
        odds = analysis.get("odds_ratio") or {}
        return [{
            **base,
            "outcome": f"{analysis.get('row')} x {analysis.get('col')}",
            "group": None,
            "design": "contingency",
            "method": test.get("method"),
            "n": analysis.get("n"),
            "statistic": test.get("chi2"),
            "df": test.get("df"),
            "p_value": test.get("p"),
            "effect_name": "Cramér's V",
            "effect_value": analysis.get("cramers_v"),
            "effect_ci_low": None,
            "effect_ci_high": None,
            "estimate": odds.get("odds_ratio"),
            "estimate_ci_low": odds.get("ci_low"),
            "estimate_ci_high": odds.get("ci_high"),
            "interpretation": analysis.get("interpretation"),
        }]
    if typ == "regress":
        return [{
            **base,
            "method": "OLS" + (" (HC3 reported)" if analysis.get("robust") not in (None, "", "none") else ""),
            "n": analysis.get("n"),
            "statistic": analysis.get("F"),
            "df": (analysis.get("F_df") or [None, None])[0],
            "df2": (analysis.get("F_df") or [None, None])[1],
            "p_value": analysis.get("F_p"),
            "effect_name": "R squared",
            "effect_value": analysis.get("r_squared"),
            "effect_ci_low": None,
            "effect_ci_high": None,
            "estimate": None,
            "estimate_ci_low": None,
            "estimate_ci_high": None,
            "interpretation": analysis.get("interpretation"),
        }]
    return [base]


def _assumption_rows(analysis_id: Any, analysis: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for a in analysis.get("assumptions") or []:
        r = a.get("result") or {}
        rows.append({"analysis_id": analysis_id, "test": a.get("test"), "group": a.get("group"), "method": r.get("method"), "statistic": r.get("statistic"), "df": r.get("df"), "p_value": r.get("p"), "conclusion": "met" if r.get("normal") is True or r.get("equal_variance") is True else ("not_met" if r.get("normal") is False or r.get("equal_variance") is False else "unknown")})
    return rows


def _analysis_columns(analysis: Mapping[str, Any]) -> list[str]:
    t = analysis.get("type")
    if t == "compare":
        return [analysis.get("outcome"), analysis.get("group")] + ([analysis.get("paired_by")] if analysis.get("paired_by") else [])
    if t == "correlate":
        return list(analysis.get("variables") or [])
    if t == "regress":
        return [analysis.get("outcome")] + list(analysis.get("predictors") or [])
    if t == "crosstab":
        return [analysis.get("row"), analysis.get("col")]
    if t == "describe":
        return list(analysis.get("variables") or []) + list(analysis.get("group_by") or [])
    return []


def _make_figure_for_analysis(df: pd.DataFrame, analysis: Mapping[str, Any], result: Mapping[str, Any], path: Path) -> dict[str, Any] | None:
    t = analysis.get("type")
    try:
        if t == "compare" and result.get("design") != "paired":
            outcome, group = analysis.get("outcome"), analysis.get("group")
            sub = df[[outcome, group]].copy()
            sub[outcome] = _numeric(sub[outcome]); sub[group] = sub[group].map(lambda x: as_text(x).strip() if x is not None else np.nan)
            sub = sub.dropna()
            levels = [as_text(l) for l in result.get("levels") or []]
            groups = [sub.loc[sub[group].astype(str) == l, outcome].to_numpy(float) for l in levels]
            svg_group_chart(groups, levels, f"{outcome} by {group}", outcome, path)
            return {"path": str(path), "kind": "boxplot", "reason": "compare distributions and group summaries"}
        if t == "correlate":
            pairs = result.get("pairs") or []
            pair = next((p for p in pairs if p.get("p_raw") is not None), None)
            if pair:
                a, b = pair["x"], pair["y"]
                sub = df[[a, b]].copy(); sub[a] = _numeric(sub[a]); sub[b] = _numeric(sub[b]); sub = sub.dropna()
                svg_scatter(sub[a], sub[b], a, b, f"{b} vs {a}", path)
                return {"path": str(path), "kind": "scatter", "reason": "show pairwise association and direction"}
        if t == "regress":
            outcome = analysis.get("outcome"); predictors = analysis.get("predictors") or []
            if predictors:
                p = predictors[0]
                if p in df.columns and pd.to_numeric(df[p], errors="coerce").notna().sum() > 2:
                    sub = df[[outcome, p]].copy(); sub[outcome] = _numeric(sub[outcome]); sub[p] = _numeric(sub[p]); sub = sub.dropna()
                    x = sub[p].to_numpy(float); y = sub[outcome].to_numpy(float)
                    slope, intercept = np.polyfit(x, y, 1)
                    svg_scatter(x, y, p, outcome, f"{outcome} vs {p} (unadjusted)", path, {"slope": slope, "intercept": intercept})
                    return {"path": str(path), "kind": "scatter", "reason": "show outcome-predictor relationship; does not adjust for covariates"}
    except Exception:
        return None
    return None


def _write_report(path: Path, result: Mapping[str, Any]) -> None:
    lines = [f"# Statistical analysis report — {result.get('case_id', 'unknown')}", "", f"Status: **{result.get('status', 'unknown')}**", ""]
    lines.append("## Data and preparation")
    dq = result.get("data_quality") or {}
    lines.append(f"- Input rows: {dq.get('rows_input')}")
    lines.append(f"- Rows used after declared preparation: {dq.get('rows_after_prep')}")
    lines.append(f"- Exact duplicate rows flagged: {dq.get('exact_duplicate_rows_flagged')} (action: {dq.get('duplicates_action')})")
    lines.append(f"- Outlier flags by column: {dq.get('outlier_flags')} (action: {dq.get('outlier_action')})")
    src = (result.get("sources") or {}).get("source") or {}
    if src:
        src_desc = src.get("path") or src.get("kind") or "input"
        if src.get("table"):
            src_desc += f" (table {src.get('table')})"
        if src.get("query"):
            src_desc += f" (SQL query: {src.get('query')})"
        sha = src.get("sha256")
        lines.append(f"- Source: {src_desc}" + (f"; sha256={sha}" if sha else ""))
    prov = result.get("provenance") or {}
    lines.append(f"- Engine: stats_analysis {prov.get('version')}; alpha={ ((result.get('summary') or {}).get('alpha_default')) }; bootstrap seed={prov.get('random_seed')}; SciPy available={prov.get('scipy_available')}")
    if result.get("units"):
        lines.append(f"- Units (analyst-provided): {json.dumps(result.get('units'), ensure_ascii=False)}")
    lines.append("- Missing values are retained for profile and excluded pairwise/complete-case from each analysis; **no imputation** was performed by the engine.")
    lines.append("")
    lines.append("## Analyses")
    for a in result.get("analyses") or []:
        lines.append(f"### {a.get('id')} — {a.get('type')}")
        if a.get("error"):
            lines.append(f"**Failed:** {a['error']}")
            lines.append("")
            continue
        du = a.get("data_use") or {}
        if du:
            lines.append(f"- Data use: columns={du.get('columns')}, complete_rows={du.get('complete_rows')}, excluded_from_analysis={du.get('excluded_from_analysis')}")
        if a.get("type") == "describe":
            lines.append(f"Variables: {a.get('variables')}")
            def _desc_line(item: Mapping[str, Any]) -> str:
                return (f"n={item.get('n')}, mean={fmt_num(item.get('mean'))}, SD={fmt_num(item.get('sd'))}, "
                        f"median={fmt_num(item.get('median'))}, Q1–Q3={fmt_num(item.get('q1'))}–{fmt_num(item.get('q3'))}, "
                        f"mean 95% CI [{fmt_num(item.get('mean_ci_low'))}, {fmt_num(item.get('mean_ci_high'))}], "
                        f"min–max={fmt_num(item.get('min'))}–{fmt_num(item.get('max'))}, skew={fmt_num(item.get('skew'))}, kurtosis={fmt_num(item.get('kurtosis'))}")
            for num in a.get("numeric") or []:
                unit = f" [{num.get('unit')}]" if num.get("unit") else ""
                lines.append(f"- {num.get('variable')}{unit}: {_desc_line(num)}")
            for cat in a.get("categorical") or []:
                lines.append(f"- {cat.get('variable')}: n={cat.get('n')}; counts={cat.get('counts')}")
            if a.get("group_by"):
                for g in a.get("groups") or []:
                    lines.append(f"- Group {_format_group_label(g.get('group'))}: n={g.get('n')}")
                    for num in g.get("numeric") or []:
                        unit = f" [{num.get('unit')}]" if num.get("unit") else ""
                        lines.append(f"  - {num.get('variable')}{unit}: {_desc_line(num)}")
                    for cat in g.get("categorical") or []:
                        lines.append(f"  - {cat.get('variable')}: n={cat.get('n')}; counts={cat.get('counts')}")
            lines.append("")
            continue
        if a.get("type") == "correlate":
            for pair in a.get("pairs") or []:
                if pair.get("error"):
                    lines.append(f"- {pair.get('x')} vs {pair.get('y')}: FAILED — {pair.get('error')}")
                    continue
                lines.append(f"- {pair.get('x')} vs {pair.get('y')}: {pair.get('chosen_method')}, r={fmt_num(pair.get('estimate'))}, n={pair.get('n')}, 95% CI [{fmt_num(pair.get('ci_low'))}, {fmt_num(pair.get('ci_high'))}], p={fmt_num(pair.get('p_raw'))}, p_adj={fmt_num(pair.get('p_adjusted'))}, magnitude={pair.get('magnitude')}")
            if a.get("assumptions"):
                lines.append("- Assumptions:")
                for ass in a["assumptions"]:
                    rr = ass.get("result") or {}
                    lines.append(f"  - normality {ass.get('group') or ''}: {rr.get('method')}, p={fmt_num(rr.get('p'))}, met={rr.get('normal')}")
            if a.get("figure"):
                lines.append(f"- Figure: {a['figure'].get('path')} ({a['figure'].get('reason')})")
            lines.append("")
            continue
        if a.get("type") == "crosstab":
            t = a.get("test") or {}
            lines.append(f"- Pearson chi-square={fmt_num(t.get('chi2'))}, df={t.get('df')}, p={fmt_num(t.get('p'))}")
            vci = ""
            if a.get("cramers_v_ci_low") is not None:
                vci = f" (95% bootstrap CI {fmt_num(a.get('cramers_v_ci_low'))} to {fmt_num(a.get('cramers_v_ci_high'))})"
            lines.append(f"- Cramér's V={fmt_num(a.get('cramers_v'))}{vci} ({a.get('magnitude')}); Fisher exact p={fmt_num(a.get('fisher_exact_p'))}")
            orr = a.get("odds_ratio") or {}
            if orr:
                lines.append(f"- Odds ratio={fmt_num(orr.get('odds_ratio'))} (95% CI {fmt_num(orr.get('ci_low'))} to {fmt_num(orr.get('ci_high'))}; Haldane correction)")
            tab = a.get("table") or {}
            if isinstance(tab, Mapping) and tab:
                cols = sorted({str(c) for row in tab.values() if isinstance(row, Mapping) for c in row})
                lines.append("- Contingency table (counts):")
                lines.append("  | row | " + " | ".join(cols) + " |")
                for row_label, row in tab.items():
                    if isinstance(row, Mapping):
                        lines.append(f"  | {row_label} | " + " | ".join(str(row.get(c, 0)) for c in cols) + " |")
            lines.append(f"- Expected-count minimum={fmt_num(a.get('expected_min'))}; {a.get('assumption')}")
            lines.append(f"- Interpretation: {a.get('interpretation')}")
            lines.append("")
            continue
        if a.get("type") == "regress":
            lines.append(f"- Model: OLS with {a.get('n')} complete rows; R²={fmt_num(a.get('r_squared'))}, adjusted R²={fmt_num(a.get('adj_r_squared'))}, F={fmt_num(a.get('F'))}, df={(a.get('F_df') or [None,None])[0]}, {(a.get('F_df') or [None,None])[1]}, p={fmt_num(a.get('F_p'))}, RMSE={fmt_num(a.get('rmse'))}")
            lines.append(f"- Categorical predictors: {a.get('categorical') or []}; dummy encoding: {a.get('dummy_map') or {}}")
            lines.append(f"- Breusch-Pagan p={fmt_num((a.get('breusch_pagan') or {}).get('p'))}; residual normality={fmt_num((a.get('residual_normality') or {}).get('p'))}; max Cook's D={fmt_num(a.get('cooks_distance_max'))}; influential n={a.get('influential_n')}")
            lines.append(f"- VIF: {a.get('vif')}")
            lines.append(f"- Interpretation: {a.get('interpretation')}")
            if a.get("coefficients"):
                lines.append("- Coefficients (classical; HC3 shown separately):")
                for co in a["coefficients"]:
                    lines.append(f"  - {co.get('term')}: b={fmt_num(co.get('estimate'))}, 95% CI [{fmt_num(co.get('ci_low'))}, {fmt_num(co.get('ci_high'))}], p={fmt_num(co.get('p'))}; HC3 p={fmt_num(co.get('p_hc3'))}")
            if a.get("figure"):
                lines.append(f"- Figure: {a['figure'].get('path')} ({a['figure'].get('reason')})")
            lines.append("")
            continue
        lines.append(f"- Design / method: {a.get('design', '—')} / {(a.get('primary_test') or {}).get('method')}")
        lines.append(f"- n used: {a.get('n_pairs') if a.get('design') == 'paired' else (a.get('n_total') or a.get('n'))}")
        for g in a.get("groups") or []:
            label = g.get("level") if g.get("level") is not None else g.get("label", g.get("group"))
            lines.append(f"- Group {label}: n={g.get('n')}, mean={fmt_num(g.get('mean'))}, SD={fmt_num(g.get('sd'))}, median={fmt_num(g.get('median'))}, 95% CI [{fmt_num(g.get('mean_ci_low'))}, {fmt_num(g.get('mean_ci_high'))}]")
        t = a.get("primary_test") or {}
        df1 = t.get("df") if t.get("df") is not None else t.get("df1")
        df_text = f"df={fmt_num(df1)}" + (f", df2={fmt_num(t.get('df2'))}" if t.get("df2") is not None else "")
        lines.append(f"- Test statistic: {fmt_num(t.get('statistic') or t.get('F') or t.get('H') or t.get('chi2') or t.get('U'))}; {df_text}; p={fmt_num(t.get('p'))}")
        e = a.get("effect_size") or {}
        if e:
            lines.append(f"- Effect size: {e.get('name')} = {fmt_num(e.get('value'))} (95% CI {fmt_num(e.get('ci_low'))} to {fmt_num(e.get('ci_high'))}; {e.get('magnitude')})")
        est = a.get("estimate") or {}
        if est:
            lines.append(f"- Estimate: {est.get('name')} = {fmt_num(est.get('value'))} (95% CI {fmt_num(est.get('ci_low'))} to {fmt_num(est.get('ci_high'))})")
        if a.get("interpretation"):
            lines.append(f"- Interpretation: {a['interpretation']}")
        if a.get("assumptions"):
            lines.append("- Assumptions:")
            for ass in a["assumptions"]:
                rr = ass.get("result") or {}
                lines.append(f"  - {ass.get('test')} {ass.get('group') or ''}: {rr.get('method')}, p={fmt_num(rr.get('p'))}; met={rr.get('normal') if rr.get('normal') is not None else rr.get('equal_variance')}")
        if a.get("posthoc"):
            lines.append("- Post-hoc comparisons (raw and adjusted p):")
            for ph in a["posthoc"]:
                effect_text = f"{ph.get('effect_name') or 'effect'}={fmt_num(ph.get('effect_value'))} (95% CI {fmt_num(ph.get('effect_ci_low'))} to {fmt_num(ph.get('effect_ci_high'))})"
                estimate_text = f"; estimate={fmt_num(ph.get('estimate'))} (95% CI {fmt_num(ph.get('ci_low'))} to {fmt_num(ph.get('ci_high'))})"
                lines.append(f"  - {ph.get('comparison')}: {ph.get('method')}, p_raw={fmt_num(ph.get('p_raw'))}, p_adj={fmt_num(ph.get('p_adjusted'))}, {effect_text}{estimate_text}")
        if a.get("coefficients"):
            lines.append("- Coefficients:")
            for co in a["coefficients"]:
                lines.append(f"  - {co.get('term')}: b={fmt_num(co.get('estimate'))}, 95% CI [{fmt_num(co.get('ci_low'))}, {fmt_num(co.get('ci_high'))}], p={fmt_num(co.get('p'))}; HC3 p={fmt_num(co.get('p_hc3'))}")
        if a.get("figure"):
            lines.append(f"- Figure: {a['figure'].get('path')} ({a['figure'].get('reason')})")
        if a.get("warnings"):
            lines.append(f"- Warnings: {'; '.join(map(str, a['warnings']))}")
        lines.append("")
    if result.get("analyst_notes"):
        lines.append("## Analyst notes")
        for note in result.get("analyst_notes") or []:
            lines.append(f"- {note}")
        lines.append("")
    lines.append("## Uncertainty and limitations")
    for u in result.get("uncertainties") or []:
        lines.append(f"- **{u.get('code')}**: {u.get('detail')}")
    for l in result.get("limitations") or []:
        lines.append(f"- {l}")
    lines.append("")
    lines.append("## Verification")
    for c in (result.get("verification") or {}).get("checks") or []:
        lines.append(f"- [{'x' if c.get('passed') else ' '}] {c.get('id')}: {c.get('detail')}")
    lines.append("")
    lines.append("All reported numbers are generated from the same plan/run; see `analysis_results.csv`, `descriptive_statistics.csv`, `assumption_checks.csv`, `coefficients.csv` and `result.json`.")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _choose_source(case_path: Path, work: Path) -> dict[str, Any]:
    profile = inspect_case(case_path, work)
    recommended = profile.get("recommended_source")
    if isinstance(recommended, Mapping) and (recommended.get("path") or recommended.get("json_path")):
        return dict(recommended)
    candidates = [f for f in profile.get("files", []) if f.get("kind") in {"table", "sqlite", "excel"} or f.get("suffix") in {".csv", ".tsv", ".sqlite", ".db", ".xlsx", ".xls", ".xlsm"}]
    candidates.sort(key=lambda f: (bool(f.get("is_example")), bool(f.get("is_metadata")), not bool(f.get("referenced_by_case")), 0 if f.get("kind") in {"table", "excel"} else 1, -int(f.get("rows") or 0)))
    if candidates:
        f = candidates[0]
        if f.get("kind") == "sqlite":
            tables = f.get("tables") or []
            return {"kind": "sqlite", "path": f["path"], "table": tables[0]["name"] if tables else None}
        return {"path": f["path"]}
    if profile.get("json_tables"):
        return {"kind": "case_json", "json_path": profile["json_tables"][0]["path"]}
    raise StatsError("no data table found and plan.source is missing")


def _clean_float(x: Any) -> float | None:
    try:
        v = float(x)
    except Exception:
        return None
    return v if math.isfinite(v) else None


def _check_ci(point: Any, lo: Any, hi: Any) -> bool:
    p, a, b = _clean_float(point), _clean_float(lo), _clean_float(hi)
    if p is None or a is None or b is None:
        return True
    return a <= p <= b or a <= b and a <= p <= b


def _write_rows(path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(list(rows), columns=list(columns)).to_csv(path, index=False, encoding="utf-8")


def run_plan(plan: Mapping[str, Any], case_path: Path, out_dir: Path, work_dir: Path) -> dict[str, Any]:
    started = utc_now()
    out_dir = Path(out_dir); work_dir = Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True); work_dir.mkdir(parents=True, exist_ok=True)
    plan_dir = Path(str(plan.get("_plan_dir") or case_path.parent)).resolve()
    case_data = jload(case_path) if case_path.exists() else None
    case_id = plan.get("case_id")
    if case_id is None and isinstance(case_data, Mapping):
        for k in ("case_id", "caseId", "id", "task_id", "taskId"):
            if case_data.get(k) is not None:
                case_id = as_text(case_data[k]); break
    case_id = as_text(case_id or "unknown")
    if not plan.get("source"):
        plan = dict(plan)
        plan["source"] = _choose_source(case_path, work_dir)
    df, src_meta = load_source(plan.get("source"), plan_dir, case_path, case_data)
    df, data_quality = prepare_data(df, plan)
    data_quality["source_meta"] = src_meta
    data_quality["total_missing"] = int(sum(c.get("missing", 0) for c in data_quality.get("columns", [])))
    alpha_default = float(plan.get("alpha", 0.05))
    planned_units = dict(plan.get("units") or {}) if isinstance(plan.get("units"), Mapping) else {}
    analyst_notes = plan.get("analyst_notes")
    analyses = plan.get("analyses") or []
    if not isinstance(analyses, list) or not analyses:
        raise StatsError("plan.analyses must be a non-empty list")
    results: list[dict[str, Any]] = []
    figures_dir = out_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    log_lines = [f"stats_analysis v{VERSION} started {started}", f"case_id={case_id}", f"rows_input={data_quality['rows_input']} rows_after_prep={len(df)}", f"analyses={len(analyses)}"]
    for index, raw_a in enumerate(analyses):
        if not isinstance(raw_a, Mapping):
            continue
        a = dict(raw_a)
        aid = as_text(a.get("id") or f"A{index+1}")
        typ = as_text(a.get("type") or "").lower()
        cols = [c for c in _analysis_columns(a) if c]
        missing_cols = [c for c in cols if c not in df.columns]
        base = {"id": aid, "type": typ, "question": a.get("question") or a.get("description")}
        if missing_cols:
            base.update({"error": f"missing columns: {missing_cols}"})
            results.append(base); log_lines.append(f"{aid} FAILED missing columns {missing_cols}"); continue
        complete = df[cols].dropna() if cols else df
        base["data_use"] = {"columns": cols, "complete_rows": int(len(complete)), "excluded_from_analysis": int(len(df) - len(complete))}
        alpha = float(a.get("alpha", alpha_default))
        try:
            if typ == "describe":
                res = describe_analysis(df, a, alpha)
            elif typ == "compare":
                res = compare_groups(df, a, alpha)
                # Attach a figure of the analysis data.
                fig_path = figures_dir / f"{aid}.svg"
                fig = _make_figure_for_analysis(df, a, res, fig_path)
                if fig:
                    fig["path"] = fig_path.relative_to(out_dir).as_posix()
                    res["figure"] = fig
            elif typ == "correlate":
                res = correlate(df, a, alpha)
                fig_path = figures_dir / f"{aid}.svg"
                fig = _make_figure_for_analysis(df, a, res, fig_path)
                if fig:
                    fig["path"] = fig_path.relative_to(out_dir).as_posix()
                    res["figure"] = fig
            elif typ == "regress":
                res = regress(df, a, alpha)
                fig_path = figures_dir / f"{aid}.svg"
                fig = _make_figure_for_analysis(df, a, res, fig_path)
                if fig:
                    fig["path"] = fig_path.relative_to(out_dir).as_posix()
                    res["figure"] = fig
            elif typ == "crosstab":
                res = crosstab_analysis(df, a, alpha)
            else:
                raise StatsError(f"unknown analysis type: {typ}")
            base.update(res)
            base["status"] = "completed"
            unit_vars: list[str] = []
            for key in ("variables", "predictors"):
                val = base.get(key)
                if isinstance(val, list):
                    unit_vars.extend(as_text(v) for v in val)
            for key in ("outcome", "row", "col"):
                if base.get(key) is not None:
                    unit_vars.append(as_text(base.get(key)))
            analysis_units = {v: planned_units[v] for v in dict.fromkeys(unit_vars) if v in planned_units}
            if analysis_units:
                base["units"] = analysis_units
            if a.get("unit"):
                base["unit"] = as_text(a["unit"])
            elif base.get("outcome") in planned_units:
                base["unit"] = as_text(planned_units[base["outcome"]])
            if typ == "describe":
                for num in base.get("numeric") or []:
                    u = planned_units.get(num.get("variable"))
                    if u:
                        num["unit"] = as_text(u)
                for g in base.get("groups") or []:
                    for num in g.get("numeric") or []:
                        u = planned_units.get(num.get("variable"))
                        if u:
                            num["unit"] = as_text(u)
            if a.get("interpretation_note"):
                note = as_text(a["interpretation_note"]).strip()
                if note:
                    if base.get("interpretation"):
                        base["interpretation"] = base["interpretation"] + " " + note
                    else:
                        base["interpretation"] = note
                    base["analyst_note"] = note
            log_lines.append(f"{aid} completed type={typ}")
        except Exception as exc:
            base.update({"status": "failed", "error": str(exc), "traceback": traceback.format_exc(limit=3)})
            log_lines.append(f"{aid} FAILED {exc}")
        results.append(base)
    # Flatten outputs
    flat_rows = []
    for a in results:
        if a.get("status") == "completed" and a.get("type") != "describe":
            flat_rows.extend(_flatten_analysis_rows(a))
    flat_columns = ["analysis_id", "type", "outcome", "group", "design", "method", "n", "statistic", "df", "df2", "p_value", "p_adjusted", "effect_name", "effect_value", "effect_ci_low", "effect_ci_high", "estimate", "estimate_ci_low", "estimate_ci_high", "interpretation"]
    _write_rows(out_dir / "analysis_results.csv", flat_rows, flat_columns)
    assumption_rows = []
    for a in results:
        if a.get("status") == "completed":
            assumption_rows.extend(_assumption_rows(a.get("id"), a))
    _write_rows(out_dir / "assumption_checks.csv", assumption_rows, ["analysis_id", "test", "group", "method", "statistic", "df", "p_value", "conclusion"])
    posthoc_rows = []
    for a in results:
        for ph in a.get("posthoc") or []:
            row = dict(ph); row["analysis_id"] = a.get("id"); posthoc_rows.append(row)
    _write_rows(out_dir / "posthoc.csv", posthoc_rows, ["analysis_id", "comparison", "method", "statistic", "p_raw", "p_adjusted", "significant_adjusted", "effect_name", "effect_value", "effect_ci_low", "effect_ci_high", "estimate", "ci_low", "ci_high"])
    coef_rows = []
    for a in results:
        for co in a.get("coefficients") or []:
            row = dict(co); row["analysis_id"] = a.get("id"); row["outcome"] = a.get("outcome"); coef_rows.append(row)
    _write_rows(out_dir / "coefficients.csv", coef_rows, ["analysis_id", "outcome", "term", "estimate", "se", "t", "p", "ci_low", "ci_high", "se_hc3", "t_hc3", "p_hc3", "ci_low_hc3", "ci_high_hc3", "standardized"])
    _write_rows(out_dir / "data_quality_columns.csv", data_quality.get("columns", []), ["name", "dtype", "n", "missing", "n_unique", "numeric_parse_rate", "example"])
    # Descriptive statistics table: covers both explicit describe analyses and the
    # group summaries attached to comparison analyses.  This makes a
    # descriptives-only case inspectable without reading nested JSON.
    desc_fields = ["n", "missing", "mean", "sd", "se", "mean_ci_low", "mean_ci_high", "median", "q1", "q3", "iqr", "min", "max", "skew", "kurtosis"]
    desc_rows: list[dict[str, Any]] = []
    for a in results:
        if a.get("status") != "completed":
            continue
        if a.get("type") == "describe":
            if a.get("group_by"):
                for g in a.get("groups") or []:
                    glabel = _format_group_label(g.get("group"))
                    for num in g.get("numeric") or []:
                        row = {"analysis_id": a.get("id"), "source_type": "describe", "variable": num.get("variable"), "group": glabel, "unit": num.get("unit") or planned_units.get(num.get("variable"))}
                        row.update({k: num.get(k) for k in desc_fields})
                        desc_rows.append(row)
            else:
                for num in a.get("numeric") or []:
                    row = {"analysis_id": a.get("id"), "source_type": "describe", "variable": num.get("variable"), "group": "overall", "unit": num.get("unit") or planned_units.get(num.get("variable"))}
                    row.update({k: num.get(k) for k in desc_fields})
                    desc_rows.append(row)
        elif a.get("type") == "compare":
            for g in a.get("groups") or []:
                row = {"analysis_id": a.get("id"), "source_type": "compare", "variable": a.get("outcome"), "group": _format_group_label(g.get("label") or g.get("level") or g.get("group")), "unit": a.get("unit") or planned_units.get(a.get("outcome"))}
                row.update({k: g.get(k) for k in desc_fields})
                desc_rows.append(row)
    _write_rows(out_dir / "descriptive_statistics.csv", desc_rows, ["analysis_id", "source_type", "variable", "group", "unit"] + desc_fields)
    # Clean data table, excluding internal outlier flags from the analysis CSV
    out_cols = [c for c in df.columns if not str(c).startswith("_outlier_")]
    df[out_cols].to_csv(out_dir / "cleaned_data.csv", index=False, encoding="utf-8")
    jdump(data_quality, out_dir / "data_quality.json")
    # Summaries
    effect_sizes = []
    assumptions = []
    for a in results:
        if a.get("effect_size"):
            e = dict(a["effect_size"]); e.update({"analysis_id": a.get("id"), "outcome": a.get("outcome"), "group": a.get("group")}); effect_sizes.append(e)
        assumptions.extend(_assumption_rows(a.get("id"), a))
    completed = sum(1 for a in results if a.get("status") == "completed")
    failed = sum(1 for a in results if a.get("status") == "failed")
    status = "completed" if completed and not failed else "partial" if completed else "failed"
    summary = {
        "rows_input": data_quality.get("rows_input"),
        "rows_after_prep": int(len(df)),
        "analyses_total": len(results),
        "analyses_completed": completed,
        "analyses_failed": failed,
        "methods": [((a.get("primary_test") or {}).get("method")) for a in results if a.get("primary_test")],
        "alpha_default": alpha_default,
        "assumption_checks": len(assumptions),
    }
    result: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA,
        "case_id": case_id,
        "status": status,
        "summary": summary,
        "analyses": results,
        "effect_sizes": effect_sizes,
        "assumptions": assumptions,
        "data_quality": data_quality,
        "sources": {"source": src_meta, "case_path": str(case_path) if case_path.exists() else None, "case_sha256": sha256_file(case_path) if case_path.exists() else None},
        "uncertainties": [],
        "limitations": [
            "No missing values were imputed by the engine; each analysis uses available complete cases for its own variables and records the excluded count.",
            "Outliers are flagged by default, not deleted; any exclusion/winsorisation must be declared in the plan and is logged.",
            "Statistical significance is not proof of causation or practical importance; observational designs cannot establish causal effects.",
            "The engine reports model-based and nonparametric alternatives as appropriate, but the analyst must confirm design, independence, measurement units and multiple-testing policy from the task materials.",
        ],
        "rules": [
            {"id": "ASSUMPTION-CHECK", "description": "Check normality/variance assumptions before choosing parametric tests."},
            {"id": "EFFECT-CI", "description": "Report an effect size and confidence interval alongside p-values."},
            {"id": "MULTIPLE-TESTING", "description": "Adjust post-hoc/multiple comparisons and report both raw and adjusted p-values."},
            {"id": "NO-IMPUTATION", "description": "Do not impute missing outcomes/covariates; document complete-case exclusions."},
        ],
        "provenance": {
            "tool": "stats_analysis.py",
            "version": VERSION,
            "command": " ".join([Path(sys.executable).name] + sys.argv),
            "started_at_utc": started,
            "finished_at_utc": None,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scipy_available": SCIPY,
            "script_sha256": sha256_file(Path(__file__).resolve()),
            "plan_sha256": None,
            "random_seed": 20261214,
        },
    }
    if planned_units:
        result["units"] = dict(planned_units)
    if analyst_notes:
        result["analyst_notes"] = [as_text(x) for x in analyst_notes] if isinstance(analyst_notes, list) else [as_text(analyst_notes)]
    # Uncertainties
    if data_quality.get("total_missing", 0) > 0:
        result["uncertainties"].append({"code": "missing_data", "count": data_quality.get("total_missing"), "detail": "Missing values exist; analyses use complete cases for their own variables, no imputation."})
    if data_quality.get("exact_duplicate_rows_flagged", 0) > 0:
        result["uncertainties"].append({"code": "duplicate_rows", "count": data_quality.get("exact_duplicate_rows_flagged"), "detail": "Exact duplicate rows were flagged; they were not removed unless the plan declared a key and drop action."})
    if data_quality.get("outlier_flags"):
        result["uncertainties"].append({"code": "outliers_flagged", "count": sum(data_quality["outlier_flags"].values()), "detail": "Potential outliers were flagged; they remain in the analysis unless explicitly excluded by the plan."})
    for a in results:
        if a.get("status") == "failed":
            result["uncertainties"].append({"code": "analysis_failed", "analysis_id": a.get("id"), "detail": a.get("error")})
        for ass in a.get("assumptions") or []:
            r = ass.get("result") or {}
            if r.get("normal") is False or r.get("equal_variance") is False:
                result["uncertainties"].append({"code": "assumption_not_met", "analysis_id": a.get("id"), "detail": f"{ass.get('test')} {ass.get('group') or ''}: p={fmt_num(r.get('p'))}; {r.get('method')}."})
        if a.get("data_use", {}).get("excluded_from_analysis", 0) > 0:
            result["uncertainties"].append({"code": "complete_case_exclusion", "analysis_id": a.get("id"), "count": a["data_use"]["excluded_from_analysis"], "detail": "Rows with missing values in the analysis variables were excluded for that analysis."})
    # Contract adaptation
    contract = _find_output_contract(case_data, plan, [plan_dir, case_path.parent])
    if not isinstance(contract, Mapping):
        discovered_contract = _discover_contract_file(case_path, plan_dir, case_data)
        if isinstance(discovered_contract, Mapping):
            contract = discovered_contract
    contract_gaps = []
    if contract is not None:
        result["output_contract"] = contract
        names = _required_contract_fields(contract)
        for n in names:
            if n not in result:
                result[n] = None
                contract_gaps.append(n)
        for n in names:
            if result.get(n) is None:
                v = _common_alias(n, result)
                if v is not None:
                    result[n] = v
        extra = plan.get("result_extra")
        if isinstance(extra, Mapping):
            resolved = _resolve_placeholders(result, extra)
            if isinstance(resolved, Mapping):
                result.update(resolved)
        if plan.get("result_template_path"):
            tp = Path(str(plan["result_template_path"]))
            if not tp.is_absolute():
                tp = next((p for p in [Path.cwd() / tp, plan_dir / tp] if p.exists()), tp)
            if tp.exists():
                tpl = jload(tp)
                if isinstance(tpl, Mapping):
                    result.update(_resolve_placeholders(result, tpl))
        # `verification` and `outputs` are populated later in the same run and
        # are guaranteed for a successful attempt; don't report them as missing.
        deferred_contract_fields = {"verification", "outputs", "verification_file"}
        contract_gaps = [n for n in names if n not in deferred_contract_fields and (n not in result or result.get(n) is None)]
    result["contract_gaps"] = contract_gaps
    if contract_gaps:
        result["uncertainties"].append({"code": "output_contract_gaps", "count": len(contract_gaps), "detail": "Missing required result fields: " + ", ".join(contract_gaps)})
        if result["status"] == "completed":
            result["status"] = "partial"
    if plan.get("result_status") in {"partial", "failed"}:
        result["status"] = plan["result_status"]
    if plan.get("limitations"):
        result["limitations"].extend([as_text(x) for x in plan["limitations"]] if isinstance(plan["limitations"], list) else [as_text(plan["limitations"])])
    # Checks / artifact manifest
    output_names = plan.get("outputs") if isinstance(plan.get("outputs"), Mapping) else {}
    out_names = {
        "result_json": str(output_names.get("result_json") or "result.json"),
        "report_md": str(output_names.get("report_md") or "report.md"),
        "analysis_results": str(output_names.get("analysis_results") or "analysis_results.csv"),
        "assumption_checks": str(output_names.get("assumption_checks") or "assumption_checks.csv"),
        "coefficients": str(output_names.get("coefficients") or "coefficients.csv"),
        "posthoc": str(output_names.get("posthoc") or "posthoc.csv"),
        "data_quality": str(output_names.get("data_quality") or "data_quality.json"),
        "cleaned_data": str(output_names.get("cleaned_data") or "cleaned_data.csv"),
        "descriptive_statistics": str(output_names.get("descriptive_statistics") or "descriptive_statistics.csv"),
        "verification": str(output_names.get("verification") or "verification.json"),
    }
    for rel in out_names.values():
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts:
            raise StatsError(f"output filename must stay inside the output directory: {rel!r}")
    if len(set(out_names.values())) != len(out_names):
        raise StatsError("plan.outputs contains duplicate filenames")
    checks: list[dict[str, Any]] = []
    checks.append({"id": "case_id", "description": "result has a case identifier", "passed": bool(result.get("case_id") and result.get("case_id") != "unknown"), "detail": str(result.get("case_id"))})
    checks.append({"id": "analyses_present", "description": "at least one analysis completed", "passed": completed >= 1, "detail": f"{completed}/{len(results)} completed"})
    checks.append({"id": "all_analyses_completed", "description": "no declared analysis failed", "passed": failed == 0, "detail": f"{completed} completed, {failed} failed"})
    pvals = []
    ci_ok = True
    for a in results:
        t = a.get("primary_test") or {}
        if t.get("p") is not None:
            pvals.append(t["p"])
        e = a.get("effect_size") or {}
        if e.get("value") is not None and e.get("ci_low") is not None:
            ci_ok &= _check_ci(e.get("value"), e.get("ci_low"), e.get("ci_high"))
        est = a.get("estimate") or {}
        if est.get("value") is not None and est.get("ci_low") is not None:
            ci_ok &= _check_ci(est.get("value"), est.get("ci_low"), est.get("ci_high"))
        if a.get("type") == "correlate":
            for pair in a.get("pairs") or []:
                if pair.get("p_raw") is not None:
                    pvals.append(pair["p_raw"])
                if pair.get("estimate") is not None and pair.get("ci_low") is not None:
                    ci_ok &= _check_ci(pair.get("estimate"), pair.get("ci_low"), pair.get("ci_high"))
        for ph in a.get("posthoc") or []:
            if ph.get("p_raw") is not None:
                pvals.append(ph["p_raw"])
            if ph.get("p_adjusted") is not None:
                pvals.append(ph["p_adjusted"])
            if ph.get("effect_value") is not None and ph.get("effect_ci_low") is not None:
                ci_ok &= _check_ci(ph.get("effect_value"), ph.get("effect_ci_low"), ph.get("effect_ci_high"))
            if ph.get("estimate") is not None and ph.get("ci_low") is not None:
                ci_ok &= _check_ci(ph.get("estimate"), ph.get("ci_low"), ph.get("ci_high"))
        for co in a.get("coefficients") or []:
            if co.get("p") is not None:
                pvals.append(co["p"])
            if co.get("estimate") is not None and co.get("ci_low") is not None:
                ci_ok &= _check_ci(co.get("estimate"), co.get("ci_low"), co.get("ci_high"))
    checks.append({"id": "p_value_range", "description": "all reported primary/testing p-values are in [0,1]", "passed": all(0 <= p <= 1 for p in pvals) if pvals else True, "detail": f"{len(pvals)} p-values checked"})
    checks.append({"id": "confidence_intervals", "description": "reported 95% CIs contain their point estimates", "passed": bool(ci_ok), "detail": "checked effect sizes and estimates"})
    checks.append({"id": "contract_fields", "description": "required output_contract result fields are present", "passed": not contract_gaps, "detail": "missing: " + ", ".join(contract_gaps) if contract_gaps else "none"})
    # Copy default artifact names to any custom names declared in the plan.
    default_artifacts = {
        "analysis_results": "analysis_results.csv",
        "assumption_checks": "assumption_checks.csv",
        "coefficients": "coefficients.csv",
        "posthoc": "posthoc.csv",
        "data_quality": "data_quality.json",
        "cleaned_data": "cleaned_data.csv",
        "descriptive_statistics": "descriptive_statistics.csv",
    }
    for key, default in default_artifacts.items():
        target = out_dir / out_names[key]
        source = out_dir / default
        if target != source and source.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
    required_files = _contract_files(contract)
    contract_file_aliases = materialize_contract_file_aliases(out_dir, required_files, out_names)
    if contract_file_aliases:
        result["contract_file_aliases"] = contract_file_aliases
        checks.append({"id": "contract_file_aliases", "description": "missing contract filenames were materialized as explicit copies of engine outputs", "passed": True, "detail": "; ".join(f"{a['requested']} <- {a['alias_of']}" for a in contract_file_aliases)})
    # Basic file existence for files that already exist (report/verification are
    # handled after their own writes; result.json records this verification).
    for key, rel in out_names.items():
        if key in {"result_json", "report_md", "verification"}:
            continue
        checks.append({"id": f"file:{key}", "description": "output artifact exists", "passed": (out_dir / rel).exists(), "detail": rel})
    # The report is about to be written; result.json and verification.json are written after this check.
    exempt = {out_names["result_json"], out_names["verification"], out_names["report_md"], "result.json", "verification.json", "report.md"}
    missing_contract = [f for f in required_files if f not in exempt and not (out_dir / f).exists()]
    checks.append({"id": "contract_files", "description": "files declared by output_contract exist", "passed": not missing_contract, "detail": "missing: " + ", ".join(missing_contract) if missing_contract else (", ".join(required_files) if required_files else "none declared")})
    if missing_contract:
        result["contract_file_gaps"] = missing_contract
        result["uncertainties"].append({"code": "output_contract_files", "count": len(missing_contract), "detail": "Missing required files: " + ", ".join(missing_contract)})
        if result["status"] == "completed":
            result["status"] = "partial"
    if not all(c.get("passed") for c in checks) and result["status"] == "completed":
        result["status"] = "partial"
    result["verification"] = {"passed": all(c.get("passed") for c in checks), "checks": checks, "verification_file": out_names["verification"]}
    # Write the human report using the current checks.
    _write_report(out_dir / out_names["report_md"], result)
    report_ok = (out_dir / out_names["report_md"]).exists()
    checks.append({"id": "report_file", "description": "human-readable report exists", "passed": report_ok, "detail": out_names["report_md"]})
    if not report_ok and result["status"] == "completed":
        result["status"] = "partial"
    result["verification"]["checks"] = checks
    result["verification"]["passed"] = all(c.get("passed") for c in checks)
    result["provenance"]["plan_sha256"] = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    result["provenance"]["finished_at_utc"] = utc_now()
    # Write the run log before the result so its hash can be included.
    log_lines.append(f"result_status={result.get('status')} verification_passed={result['verification']['passed']}")
    (out_dir / "run.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8", newline="\n")
    # Manifest for non-result files
    manifest = {}
    for key, rel in out_names.items():
        if key in {"result_json", "verification"}:
            continue
        p = out_dir / rel
        if p.exists():
            manifest[key] = {"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
    for fig in figures_dir.glob("*.svg"):
        manifest[f"figure:{fig.name}"] = {"path": fig.relative_to(out_dir).as_posix(), "bytes": fig.stat().st_size, "sha256": sha256_file(fig)}
    logp = out_dir / "run.log"
    if logp.exists():
        manifest["run_log"] = {"path": "run.log", "bytes": logp.stat().st_size, "sha256": sha256_file(logp)}
    manifest["result_json"] = {"path": out_names["result_json"]}
    manifest["verification"] = {"path": out_names["verification"]}
    result["outputs"] = manifest
    jdump(result, out_dir / out_names["result_json"])
    verification = {
        "schema_version": "stats-analysis-verification/1",
        "case_id": case_id,
        "result_path": out_names["result_json"],
        "result_sha256": sha256_file(out_dir / out_names["result_json"]),
        "passed": result["verification"]["passed"],
        "checks": checks,
        "checked_at_utc": utc_now(),
        "tool_version": VERSION,
    }
    jdump(verification, out_dir / out_names["verification"])
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_inspect(args: argparse.Namespace) -> int:
    case = Path(args.case).resolve()
    work = Path(args.work).resolve()
    profile = inspect_case(case, work)
    if args.json:
        print(json.dumps(to_jsonable(profile), ensure_ascii=False, indent=2))
    else:
        print(f"case: {profile.get('case_path')}")
        print(f"top-level keys: {', '.join(profile.get('top_level_keys') or [])}")
        print(f"case ids: {profile.get('case_id_candidates')}")
        print("files:")
        for f in profile.get("files", []):
            flags = [x for x, on in (("EXAMPLE/INTERFACE", f.get("is_example")), ("metadata", f.get("is_metadata")), ("referenced", f.get("referenced_by_case"))) if on]
            print(f"  - {f.get('path')} ({f.get('bytes')} bytes, kind={f.get('kind')}, rows={f.get('rows')}, cols={len(f.get('columns') or [])}) {' '.join(flags)}")
            for t in f.get("tables") or []:
                print(f"      sqlite table {t['name']}: rows={t['rows']}, columns={[c['name'] for c in t['columns']]}")
        print("json table candidates:")
        for t in profile.get("json_tables", []):
            print(f"  - {t.get('path')} rows={t.get('rows')} columns={t.get('columns')}")
        print("output contract candidates:")
        for c in profile.get("output_contract_candidates", [])[:5]:
            print(f"  - {c.get('path')}: {json.dumps(c.get('value'), ensure_ascii=False)[:250]}")
        if profile.get("output_contract_file_candidates"):
            print(f"output contract files: {profile.get('output_contract_file_candidates')}")
        print(f"recommended source: {json.dumps(profile.get('recommended_source'), ensure_ascii=False)}")
        print(f"profile written: {work / 'case_profile.json'}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).resolve()
    plan = jload(plan_path)
    if not isinstance(plan, Mapping):
        raise StatsError("plan must be a JSON object")
    plan = dict(plan)
    plan["_plan_dir"] = str(plan_path.parent)
    case = Path(args.case).resolve()
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else out.parent / "work"
    if not case.exists():
        raise StatsError(f"case file not found: {case}")
    result = run_plan(plan, case, out, work)
    print(f"outputs: {out}")
    print(f"status: {result.get('status')}; analyses={len(result.get('analyses') or [])}; verification_passed={result.get('verification',{}).get('passed')}")
    for a in result.get("analyses") or []:
        if a.get("status") == "failed":
            print(f"  FAILED {a.get('id')}: {a.get('error')}")
    for c in result.get("verification", {}).get("checks", []):
        if not c.get("passed"):
            print(f"  CHECK FAILED {c.get('id')}: {c.get('detail')}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    result_path = Path(args.result).resolve()
    result = jload(result_path)
    outdir = result_path.parent
    checks = list((result.get("verification") or {}).get("checks") or [])
    for key, entry in (result.get("outputs") or {}).items():
        if not isinstance(entry, Mapping) or not entry.get("path"):
            continue
        p = outdir / entry["path"]
        exists = p.exists()
        hash_ok = exists and sha256_file(p) == entry.get("sha256") if entry.get("sha256") else exists
        checks.append({"id": f"manifest:{key}", "description": "manifest file exists and hash matches", "passed": bool(exists and hash_ok), "detail": f"{entry.get('path')} exists={exists} hash_ok={hash_ok}"})
    contract = result.get("output_contract")
    required_fields = _required_contract_fields(contract) if contract is not None else []
    deferred_fields = {"verification", "outputs", "verification_file"}
    missing_fields = [n for n in required_fields if n not in deferred_fields and (n not in result or result.get(n) is None)]
    if required_fields:
        checks.append({"id": "recheck_contract_fields", "description": "contract-required result fields remain present", "passed": not missing_fields, "detail": "missing: " + ", ".join(missing_fields) if missing_fields else "none"})
    required_files = _contract_files(contract) if contract is not None else []
    missing_files = [f for f in required_files if not (outdir / f).exists()]
    if required_files:
        checks.append({"id": "recheck_contract_files", "description": "contract-required files remain present", "passed": not missing_files, "detail": "missing: " + ", ".join(missing_files) if missing_files else "none"})
    for index, alias in enumerate(result.get("contract_file_aliases") or [], start=1):
        if not isinstance(alias, Mapping) or not alias.get("path"):
            continue
        p = outdir / alias["path"]
        exists = p.exists()
        hash_ok = exists and sha256_file(p) == alias.get("sha256") if alias.get("sha256") else exists
        checks.append({"id": f"recheck_contract_alias:{index}", "description": "materialized contract filename is present and unchanged", "passed": bool(exists and hash_ok), "detail": f"{alias.get('path')} exists={exists} hash_ok={hash_ok}"})
    gaps = list(result.get("contract_gaps") or []) + list(result.get("contract_file_gaps") or [])
    if gaps:
        checks.append({"id": "recheck_contract_gaps", "description": "result records no unresolved contract field/file gaps", "passed": False, "detail": ", ".join(str(x) for x in gaps)})
    passed = all(c.get("passed") for c in checks)
    verification = {
        "schema_version": "stats-analysis-verification/1",
        "case_id": result.get("case_id"),
        "result_path": result_path.name,
        "result_sha256": sha256_file(result_path),
        "passed": passed,
        "checks": checks,
        "checked_at_utc": utc_now(),
        "tool_version": VERSION,
    }
    out = Path(args.out).resolve() if args.out else outdir / "verification_recheck.json"
    jdump(verification, out)
    print(f"verification_passed={passed}; file={out}")
    for c in checks:
        if not c.get("passed"):
            print(f"  FAILED {c.get('id')}: {c.get('detail')}")
    return 0 if passed else 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stats_analysis.py", description="Reproducible statistical analysis workbench for the Playground Statistics Skill.")
    p.add_argument("--version", action="version", version=f"stats_analysis {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("inspect", help="discover case files, tables and SQLite schemas")
    sp.add_argument("--case", required=True)
    sp.add_argument("--work", required=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inspect)
    sp = sub.add_parser("run", help="execute an analysis plan")
    sp.add_argument("--case", required=True)
    sp.add_argument("--plan", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--work")
    sp.set_defaults(func=cmd_run)
    sp = sub.add_parser("verify", help="re-check a finished result and manifest")
    sp.add_argument("--result", required=True)
    sp.add_argument("--out")
    sp.set_defaults(func=cmd_verify)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except StatsError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())







