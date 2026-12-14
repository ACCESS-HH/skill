#!/usr/bin/env python3
"""Figure Forge — reproducible, publication-oriented scientific visualization.

The engine turns a small JSON figure plan into Figures, captions, plottable
data tables, audit records and an explicit verification report.  It is built
around a tested statistical core (stat_core.py) for data ingestion, cleaning,
error bars and significance annotations.

Commands
--------
inspect   discover case inputs, tables, SQLite schemas and output contract
suggest   recommend a chart type and write a reviewable draft plan
run       render all figures and write result.json + code/data/QA evidence
verify    re-check exported figures, hashes, captions and contract
"""
from __future__ import annotations

import argparse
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
import textwrap
import traceback
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.colors import Normalize, TwoSlopeNorm, to_rgb
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator
try:  # scipy is optional at runtime; numerical fallbacks live in stat_core
    import scipy as _scipy_pkg  # type: ignore
    from scipy import stats as _scipy_stats  # type: ignore
    SCIPY = True
except Exception:  # pragma: no cover
    _scipy_pkg = None
    _scipy_stats = None
    SCIPY = False

try:
    from PIL import Image  # type: ignore
    PIL_AVAILABLE = True
except Exception:  # pragma: no cover
    Image = None
    PIL_AVAILABLE = False

sys.dont_write_bytecode = True
import stat_core as sc

VERSION = "1.0.0"
PLAN_SCHEMA = "research-figure-plan/1"
RESULT_SCHEMA = "research-figure-result/1"
DEFAULT_SEED = 20261214
CHART_TYPES = {
    "bar", "box", "violin", "scatter", "line", "histogram", "ecdf",
    "corr_heatmap", "heatmap", "stacked_bar", "paired",
}

THEMES: dict[str, dict[str, Any]] = {
    "nature": {
        "base_pt": 7.0, "small_pt": 6.0, "label_pt": 7.0, "title_pt": 8.0,
        "legend_pt": 6.5, "panel_pt": 8.0, "line_width": 0.6,
        "spine_width": 0.6, "tick_width": 0.5, "tick_length": 2.5,
        "grid": False, "font": "Arial", "width_mm": 89.0, "height_mm": 70.0,
        "dpi": 600, "title_in_figure": False,
    },
    "science": {
        "base_pt": 8.0, "small_pt": 7.0, "label_pt": 8.0, "title_pt": 9.0,
        "legend_pt": 7.0, "panel_pt": 9.0, "line_width": 0.7,
        "spine_width": 0.6, "tick_width": 0.5, "tick_length": 3.0,
        "grid": False, "font": "Arial", "width_mm": 120.0, "height_mm": 85.0,
        "dpi": 600, "title_in_figure": False,
    },
    "cell": {
        "base_pt": 8.0, "small_pt": 7.0, "label_pt": 8.0, "title_pt": 9.0,
        "legend_pt": 7.0, "panel_pt": 9.0, "line_width": 0.7,
        "spine_width": 0.6, "tick_width": 0.5, "tick_length": 3.0,
        "grid": False, "font": "Arial", "width_mm": 85.0, "height_mm": 67.0,
        "dpi": 600, "title_in_figure": False,
    },
    "report": {
        "base_pt": 10.0, "small_pt": 8.5, "label_pt": 10.0, "title_pt": 12.0,
        "legend_pt": 8.5, "panel_pt": 11.0, "line_width": 1.0,
        "spine_width": 0.8, "tick_width": 0.7, "tick_length": 4.0,
        "grid": False, "font": "DejaVu Sans", "width_mm": 160.0,
        "height_mm": 110.0, "dpi": 300, "title_in_figure": True,
    },
    "screen": {
        "base_pt": 11.0, "small_pt": 9.0, "label_pt": 11.0, "title_pt": 14.0,
        "legend_pt": 9.5, "panel_pt": 12.0, "line_width": 1.2,
        "spine_width": 0.8, "tick_width": 0.8, "tick_length": 4.0,
        "grid": True, "font": "DejaVu Sans", "width_mm": 180.0,
        "height_mm": 115.0, "dpi": 300, "title_in_figure": True,
    },
}
PALETTES: dict[str, list[str]] = {
    # Okabe–Ito is designed for colour-vision deficiency.  Markers and
    # hatching add a redundant channel in scatter/line/bar displays.
    "okabe_ito": ["#E69F00", "#56B4E9", "#009E73", "#F0E442", "#0072B2", "#D55E00", "#CC79A7", "#000000"],
    "tol_bright": ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
    "tol_muted": ["#332288", "#88CCEE", "#44AA99", "#117733", "#999933", "#DDCC77", "#CC6677", "#882255", "#AA4499"],
    "colorblind": ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#F0E442", "#000000"],
    "from_theme": [],
}
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*", "<", ">"]
LINESTYLES = ["-", "--", "-.", ":", (0, (3, 1, 1, 1)), (0, (5, 1))]
HATCHES = ["/", "\\", "..", "xx", "++", "//", "\\\\"]
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


class FigureError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return str(value)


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
    if abs(x) < 1e-3 or abs(x) >= 1e4:
        return f"{x:.{max(1, digits - 1)}e}"
    return f"{x:.{digits}g}"


def safe_name(name: Any, fallback: str = "figure") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", as_text(name)).strip("._")
    return s or fallback


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").lower()


def _finite(x: Any) -> bool:
    try:
        return math.isfinite(float(x))
    except Exception:
        return False


def _array(values: Sequence[Any]) -> np.ndarray:
    arr = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    return arr[np.isfinite(arr)]


def _clean_hex(color: str) -> str:
    try:
        return matplotlib.colors.to_hex(color)
    except Exception:
        return color


def _contains_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def _available_fonts() -> set[str]:
    return {f.name for f in font_manager.fontManager.ttflist}


def pick_font(plan: Mapping[str, Any], theme: Mapping[str, Any], need_cjk: bool) -> tuple[str, list[str]]:
    available = _available_fonts()
    warnings: list[str] = []
    explicit = as_text(plan.get("font")).strip()
    if explicit:
        if explicit in available:
            return explicit, warnings
        warnings.append(f"requested font {explicit!r} is not installed; using a fallback")
    if need_cjk:
        for cand in (
            "Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei",
            "Noto Sans SC", "Noto Serif CJK SC", "Noto Serif SC", "Source Han Serif SC",
            "Arial Unicode MS", "PingFang SC", "Heiti SC", "WenQuanYi Zen Hei",
            "Noto Sans TC", "Microsoft JhengHei", "STHeiti", "STSong",
        ):
            if cand in available:
                return cand, warnings
        warnings.append("CJK labels detected but no CJK font was found; glyph coverage may be incomplete. Set plan.font to an installed CJK font.")
    for cand in (str(theme.get("font") or ""), "Arial", "Helvetica", "Liberation Sans", "DejaVu Sans", "sans-serif"):
        if cand and (cand in available or cand == "sans-serif"):
            return cand, warnings
    return "DejaVu Sans", warnings


def configured_theme(name: Any, plan: Mapping[str, Any]) -> dict[str, Any]:
    base = dict(THEMES.get(str(name or "report"), THEMES["report"]))
    if isinstance(plan.get("theme"), Mapping):
        base.update({str(k): v for k, v in plan["theme"].items() if k in base or k in {"width_mm", "height_mm", "dpi"}})
    # explicit theme object may have arbitrary valid names
    base.update({k: v for k, v in plan.items() if k in {"base_pt", "small_pt", "label_pt", "title_pt", "legend_pt", "panel_pt", "line_width", "spine_width", "tick_width", "tick_length", "grid", "dpi", "title_in_figure"}})
    return base


def configure_matplotlib(cfg: Mapping[str, Any], font: str, svg_text_as_path: bool = True) -> None:
    plt.rcdefaults()
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": [font, "DejaVu Sans", "Arial", "Helvetica"],
        "font.size": float(cfg.get("base_pt", 9)),
        "axes.labelsize": float(cfg.get("label_pt", 9)),
        "axes.titlesize": float(cfg.get("title_pt", 10)),
        "xtick.labelsize": float(cfg.get("small_pt", 8)),
        "ytick.labelsize": float(cfg.get("small_pt", 8)),
        "legend.fontsize": float(cfg.get("legend_pt", 8)),
        "figure.titlesize": float(cfg.get("title_pt", 10)),
        "axes.linewidth": float(cfg.get("spine_width", 0.8)),
        "lines.linewidth": float(cfg.get("line_width", 1.0)),
        "xtick.major.width": float(cfg.get("tick_width", 0.7)),
        "ytick.major.width": float(cfg.get("tick_width", 0.7)),
        "xtick.major.size": float(cfg.get("tick_length", 3.5)),
        "ytick.major.size": float(cfg.get("tick_length", 3.5)),
        "axes.unicode_minus": False,
        "svg.fonttype": "path" if svg_text_as_path else "none",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "axes.facecolor": "white",
        "figure.facecolor": "white",
        "savefig.facecolor": "white",
        "savefig.dpi": float(cfg.get("dpi", 300)),
        "legend.frameon": False,
        "legend.handlelength": 1.8,
        "legend.borderaxespad": 0.35,
        "axes.grid": bool(cfg.get("grid", False)),
        "grid.linewidth": 0.35,
        "grid.alpha": 0.35,
        "grid.color": "#B0BEC5",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": "#263238",
        "axes.labelcolor": "#263238",
        "xtick.color": "#263238",
        "ytick.color": "#263238",
        "text.color": "#263238",
        "savefig.transparent": False,
        "svg.hashsalt": "figure-forge",
    })


# ---------------------------------------------------------------------------
# Case discovery, labels and data preparation
# ---------------------------------------------------------------------------


def _load_case(case_path: Path) -> Any:
    return sc.jload(case_path) if case_path.exists() else {}


def _case_task_text(case_data: Any, case_path: Path) -> str:
    chunks: list[str] = []
    if case_path.parent.joinpath("task.md").exists():
        try:
            chunks.append(case_path.parent.joinpath("task.md").read_text(encoding="utf-8-sig"))
        except Exception:
            pass
    if isinstance(case_data, Mapping):
        for key in ("title", "task", "question", "description", "objective", "instructions", "prompt", "summary"):
            if case_data.get(key):
                chunks.append(as_text(case_data[key]))
    try:
        chunks.append(json.dumps(case_data, ensure_ascii=False))
    except Exception:
        pass
    return "\n".join(chunks)


def _find_column_meta(case_data: Any, col: str) -> dict[str, Any]:
    """Find a column's label/unit/description in flexible case metadata."""
    if not isinstance(case_data, (Mapping, list)):
        return {}
    try:
        entries = list(sc.walk_json(case_data))
    except Exception:
        entries = []
    for path, val in entries:
        if isinstance(val, Mapping):
            inner = val.get(col)
            if isinstance(inner, Mapping) and any(k in inner for k in ("label", "unit", "description", "desc", "name")):
                return dict(inner)
            if val.get("name") == col:
                return dict(val)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, Mapping) and item.get("name") == col:
                    return dict(item)
    return {}


def resolve_label(plan: Mapping[str, Any], case_data: Any, col: str, panel: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return {'label','unit','unit_specified','description'} without inventing units."""
    labels = plan.get("labels") or {}
    raw = None
    if isinstance(labels, Mapping) and col in labels:
        raw = labels[col]
    if panel is not None and isinstance(panel.get("labels"), Mapping):
        if col in panel["labels"]:
            raw = panel["labels"][col]
    if isinstance(raw, str):
        info = {"label": raw}
    elif isinstance(raw, Mapping):
        info = dict(raw)
    else:
        info = {}
    meta = _find_column_meta(case_data, col)
    for k, v in meta.items():
        info.setdefault(k, v)
    label = as_text(info.get("label") or info.get("description") or info.get("desc") or col)
    unit_specified = "unit" in info
    unit = as_text(info.get("unit")).strip()
    if not unit and not unit_specified:
        m = re.match(r"^\s*(.*?)\s*[\(\[](.*?)[\)\]]\s*$", col)
        if m and m.group(1).strip() and m.group(2).strip():
            label = m.group(1).strip()
            unit = m.group(2).strip()
            unit_specified = True
    if not label:
        label = col
    if unit:
        # avoid double unit if the label already contains it
        label_for_axis = label if unit in label else f"{label} ({unit})"
    else:
        label_for_axis = label
    return {"label": label, "unit": unit, "unit_specified": unit_specified, "description": as_text(info.get("description") or info.get("desc")), "axis_label": label_for_axis}


def _base_source_from_case(case_path: Path, work: Path) -> dict[str, Any]:
    profile = sc.inspect_case(case_path, work)
    return sc._choose_source(case_path, work)


def load_case_data(plan: Mapping[str, Any], case_path: Path, work: Path, case_data: Any) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any], dict[str, Any], dict[str, Any]]:
    plan_local = dict(plan)
    plan_local.setdefault("_plan_dir", str(Path(plan.get("_plan_dir") or case_path.parent).resolve()))
    if not plan_local.get("source"):
        plan_local["source"] = _base_source_from_case(case_path, work)
    raw, source_meta = sc.load_source(plan_local["source"], Path(plan_local["_plan_dir"]), case_path, case_data)
    prepared, audit = sc.prepare_data(raw, plan_local)
    audit["source_meta"] = source_meta
    audit["total_missing"] = int(sum(c.get("missing", 0) for c in audit.get("columns", [])))
    return prepared, raw, audit, source_meta, plan_local


def inspect_case(case_path: Path, work: Path) -> dict[str, Any]:
    case_data = _load_case(case_path)
    profile = sc.inspect_case(case_path, work)
    profile["task_md"] = None
    task_md = case_path.parent / "task.md"
    if task_md.exists():
        try:
            profile["task_md"] = {"path": str(task_md), "bytes": task_md.stat().st_size, "excerpt": task_md.read_text(encoding="utf-8-sig")[:4000]}
        except Exception:
            profile["task_md"] = {"path": str(task_md)}
    profile["task_text_excerpt"] = _case_task_text(case_data, case_path)[:4000]
    # resource documents are useful to surface even if the CLI does not list them
    env = case_path.parent / "environment" / "resources.yaml"
    if env.exists():
        profile["environment_resources_yaml"] = env.read_text(encoding="utf-8-sig")[:6000]
    profile["output_contract"] = sc._find_output_contract(case_data, {})
    return profile


# ---------------------------------------------------------------------------
# Suggested plan
# ---------------------------------------------------------------------------


def _mentions(text: str, words: Sequence[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def suggest_plan(case_path: Path, work: Path) -> tuple[dict[str, Any], list[str]]:
    """Heuristic, reviewable starting point; never treated as a final answer."""
    case_data = _load_case(case_path)
    profile = inspect_case(case_path, work)
    task = _case_task_text(case_data, case_path)
    source = sc._choose_source(case_path, work)
    raw, source_meta = sc.load_source(source, case_path.parent, case_path, case_data)
    info: list[str] = []
    numeric = [c for c in raw.columns if pd.to_numeric(raw[c], errors="coerce").notna().mean() >= 0.9]
    # numeric columns that look like IDs are poor outcome candidates
    numeric = [c for c in numeric if not re.search(r"(^|_)(id|index|row|编号)$", str(c), re.I)]
    datetime_cols: list[str] = []
    for c in raw.columns:
        if pd.api.types.is_datetime64_any_dtype(raw[c]):
            datetime_cols.append(c)
        elif re.search(r"date|time|year|month|day|日期|时间|年份|月份", str(c), re.I):
            try:
                parsed = pd.to_datetime(raw[c], errors="coerce")
                if parsed.notna().mean() >= 0.8:
                    datetime_cols.append(c)
            except Exception:
                pass
    categoricals = []
    for c in raw.columns:
        if c in numeric or c in datetime_cols:
            continue
        if raw[c].nunique(dropna=True) <= 30:
            categoricals.append(c)
    mentioned = [c for c in raw.columns if str(c).lower() in task.lower()]
    goal = "comparison"
    if _mentions(task, ["correlation matrix", "corrplot", "heatmap", "相关矩阵", "热图", "相关性热图"]):
        goal = "heatmap"
    elif _mentions(task, ["correlation", "relationship", "association", "scatter", "regression", "相关", "关系", "关联", "散点", "回归"]):
        goal = "relationship"
    elif _mentions(task, ["time series", "trend", "over time", "longitudinal", "时间序列", "趋势", "随时间", "纵向"]):
        goal = "trend"
    elif _mentions(task, ["distribution", "histogram", "density", "ecdf", "分布", "直方图", "密度", "频率"]):
        goal = "distribution"
    elif _mentions(task, ["composition", "proportion", "stacked", "构成", "比例", "堆叠", "百分比"]):
        goal = "composition"
    else:
        goal = "comparison"
    explicit_numeric = [c for c in mentioned if c in numeric]
    explicit_cat = [c for c in mentioned if c in categoricals]
    x = y = hue = None
    chart = "bar"
    if goal == "heatmap" and len(numeric) >= 3:
        chart = "corr_heatmap"
        variables = explicit_numeric if len(explicit_numeric) >= 2 else numeric[: min(6, len(numeric))]
        panel = {"id": "A", "chart": "corr_heatmap", "data": {"variables": variables, "method": "pearson"}, "show_values": True}
    elif goal == "relationship" and len(explicit_numeric) >= 2:
        chart = "scatter"; x, y = explicit_numeric[0], explicit_numeric[1]
        if explicit_cat: hue = explicit_cat[0]
        panel = {"id": "A", "chart": chart, "data": {"x": x, "y": y, **({"hue": hue} if hue else {})}, "regression": {"enabled": True, "group": bool(hue)}, "points": True}
    elif goal == "distribution" and numeric:
        chart = "histogram"; x = explicit_numeric[0] if explicit_numeric else numeric[0]
        if explicit_cat: hue = explicit_cat[0]
        panel = {"id": "A", "chart": chart, "data": {"x": x, **({"hue": hue} if hue else {})}, "bins": 20, "density": False, "alpha": 0.35}
    elif goal == "trend" and datetime_cols and numeric:
        chart = "line"; x = datetime_cols[0]; y = explicit_numeric[0] if explicit_numeric else numeric[0]
        if explicit_cat: hue = explicit_cat[0]
        panel = {"id": "A", "chart": chart, "data": {"x": x, "y": y, **({"hue": hue} if hue else {})}, "error": "ci"}
    elif goal == "composition" and categoricals and numeric:
        chart = "stacked_bar"
        panel = {"id": "A", "chart": chart, "data": {"x": explicit_cat[0] if explicit_cat else categoricals[0], "y": explicit_numeric[0] if explicit_numeric else numeric[0], "hue": explicit_cat[1] if len(explicit_cat) > 1 else None}, "normalize": False}
    elif goal == "comparison":
        if2 = len(categoricals) >= 1 and numeric
        if if2:
            chart = "box"; x = explicit_cat[0] if explicit_cat else categoricals[0]; y = explicit_numeric[0] if explicit_numeric else numeric[0]
            panel = {"id": "A", "chart": chart, "data": {"x": x, "y": y}, "points": True, "significance": {"enabled": bool(len(raw[x].dropna().unique()) <= 8), "method": "auto", "correction": "holm", "show": "both"}}
        elif len(numeric) >= 2:
            chart = "scatter"; x, y = numeric[0], numeric[1]
            panel = {"id": "A", "chart": chart, "data": {"x": x, "y": y}, "regression": {"enabled": True}}
        elif numeric:
            chart = "histogram"; x = numeric[0]
            panel = {"id": "A", "chart": chart, "data": {"x": x}, "bins": 20}
        elif categoricals:
            chart = "bar"; x = categoricals[0]; y = None
            panel = {"id": "A", "chart": "bar", "data": {"x": x}, "summary": "count"}
        else:
            raise FigureError("could not identify numeric or categorical variables for a draft chart")
    else:
        raise FigureError("could not convert task keywords into a draft chart; write the plan explicitly")
    # add labels for all columns used
    labels: dict[str, Any] = {}
    for c in raw.columns:
        r = resolve_label({"labels": {}}, case_data, c)
        labels[c] = {"label": r["label"]}
        if r.get("unit_specified"):
            labels[c]["unit"] = r["unit"]
    # add an nmap for visually useful labels even when unit is unknown
    title = as_text(case_data.get("title") if isinstance(case_data, Mapping) else "") or "Research figure"
    plan = {
        "schema_version": PLAN_SCHEMA,
        "case_id": _case_id(case_data, {}),
        "source": source,
        "data_prep": {"missing_tokens": ["", "NA", "N/A", "NaN", "null", "missing", "ND", "-999"], "duplicates": {"action": "flag"}, "outliers": {"action": "flag", "method": "iqr", "threshold": 1.5}},
        "labels": labels,
        "figures": [{
            "id": "Figure1",
            "title": title,
            "rationale": f"Draft heuristic selected {chart!r} for the detected goal {goal!r}; verify variable roles, units and the output_contract before treating this as a final figure design.",
            "theme": "report",
            "size": {"width_mm": 160, "height_mm": 110},
            "export": {"formats": ["svg", "pdf", "png"], "dpi": 600},
            "layout": {"rows": 1, "cols": 1},
            "panels": [panel],
            "caption": {"title": title, "notes": "Draft generated by figure_forge suggest; review variable roles, units, statistics and chart choice before submission."},
        }],
        "suggestion_notes": f"Chart heuristic chose {chart!r} for goal {goal!r}. This is a draft, not an answer. Verify labels/units/data dictionary and output_contract.",
    }
    info.append(f"candidate chart={chart}; goal={goal}; variables={panel.get('data')}")
    return plan, info


def _case_id(case_data: Any, plan: Mapping[str, Any]) -> str:
    if plan.get("case_id"):
        return as_text(plan["case_id"])
    if isinstance(case_data, Mapping):
        for k in ("case_id", "caseId", "id", "task_id", "taskId"):
            if case_data.get(k) is not None:
                return as_text(case_data[k])
    return "unknown"


# ---------------------------------------------------------------------------
# Panel data preparation and grouping helpers
# ---------------------------------------------------------------------------


def _string_series(s: pd.Series) -> pd.Series:
    return s.map(lambda v: as_text(v).strip() if v is not None else "").replace("", np.nan)


def _to_numeric(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s, errors="coerce")


def _filter_frame(df: pd.DataFrame, filters: Any, panel_id: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    out = df.copy()
    details: dict[str, Any] = {}
    if not isinstance(filters, Mapping):
        return out, details
    for col, wanted in filters.items():
        if col not in out.columns:
            raise FigureError(f"panel {panel_id}: filter column {col!r} not found")
        if isinstance(wanted, (list, tuple, set)):
            wanted_list = list(wanted)
            mask = out[col].isin(wanted_list) | out[col].astype(str).isin([str(x) for x in wanted_list])
        else:
            mask = (out[col] == wanted) | (out[col].astype(str) == str(wanted))
        before = len(out)
        out = out.loc[mask].copy()
        details[col] = {"values": wanted if not isinstance(wanted, (list, tuple, set)) else list(wanted), "rows_removed": int(before - len(out))}
    return out, details


def _error_spec(panel: Mapping[str, Any], default: str | None = None) -> dict[str, Any] | None:
    raw = panel.get("error", default)
    if raw is None or raw is False or (isinstance(raw, str) and raw.lower() in {"none", "off", ""}):
        return None
    if isinstance(raw, str):
        return {"type": raw.lower(), "level": 0.95}
    if isinstance(raw, Mapping):
        return {"type": as_text(raw.get("type") or "ci").lower(), "level": float(raw.get("level", 0.95))}
    return {"type": default or "ci", "level": 0.95}


def _error_label(error: Mapping[str, Any] | None) -> str:
    if not error:
        return "no error bars"
    t = as_text(error.get("type") or "ci").lower()
    level = float(error.get("level", 0.95))
    if t == "sd":
        return "standard deviation (SD)"
    if t == "se":
        return "standard error of the mean (SEM)"
    if t in {"ci", "confidence_interval"}:
        return f"{int(round(level * 100))}% confidence interval of the mean"
    if t == "iqr":
        return "interquartile range (IQR)"
    if t == "range":
        return "range"
    return t


def _stats_for_group(values: pd.Series, summary: str = "mean", error: Mapping[str, Any] | None = None, alpha: float = 0.05) -> dict[str, Any]:
    arr = pd.to_numeric(values, errors="coerce").dropna().to_numpy(dtype=float)
    arr = arr[np.isfinite(arr)]
    n = int(len(arr))
    mean = float(np.mean(arr)) if n else None
    sd = float(np.std(arr, ddof=1)) if n > 1 else None
    se = float(sd / math.sqrt(n)) if n > 1 and sd is not None else None
    q1 = float(np.percentile(arr, 25)) if n else None
    q3 = float(np.percentile(arr, 75)) if n else None
    try:
        tcrit = float(sc.t_ppf(1 - alpha / 2, n - 1)) if n > 1 else None
    except Exception:
        tcrit = None
    if summary == "mean":
        stat = mean
    elif summary == "median":
        stat = float(np.median(arr)) if n else None
    elif summary == "sum":
        stat = float(np.sum(arr)) if n else None
    elif summary == "count":
        stat = float(n)
    else:
        stat = mean
    err = 0.0
    if error and n > 1:
        et = as_text(error.get("type") or "ci").lower()
        level = float(error.get("level", 0.95))
        if et == "sd":
            err = float(sd or 0.0)
        elif et == "se":
            err = float(se or 0.0)
        elif et in {"ci", "confidence_interval"}:
            tc = float(sc.t_ppf(1 - level / 2, n - 1))
            err = float(tc * (se or 0.0))
        elif et == "iqr":
            err = float((q3 - q1) or 0.0)
        elif et == "range":
            err = float((np.max(arr) - np.min(arr)) if n else 0.0)
        else:
            err = 0.0
    return {
        "n": n, "mean": mean, "median": float(np.median(arr)) if n else None,
        "sd": sd, "se": se, "q1": q1, "q3": q3, "statistic": stat,
        "error": err if error else None, "error_type": as_text((error or {}).get("type")) if error else None,
        "error_definition": _error_label(error),
        "min": float(np.min(arr)) if n else None, "max": float(np.max(arr)) if n else None,
    }


def _parse_hue_continuous(panel: Mapping[str, Any], s: pd.Series) -> bool:
    if "hue_type" in panel:
        return str(panel["hue_type"]).lower() in {"continuous", "numeric", "quant"}
    n = pd.to_numeric(s, errors="coerce").dropna()
    return bool(len(n) >= max(8, int(len(s) * 0.5)) and n.nunique() > 8)


def prepare_panel(panel: Mapping[str, Any], df: pd.DataFrame, plan: Mapping[str, Any], case_data: Any, figure: Mapping[str, Any]) -> dict[str, Any]:
    chart = str(panel.get("chart") or "").lower()
    if chart not in CHART_TYPES:
        raise FigureError(f"unsupported chart type {chart!r}; supported: {sorted(CHART_TYPES)}")
    pid = as_text(panel.get("id") or "panel")
    data_cfg = dict(panel.get("data") or {})
    alpha = float(panel.get("alpha", plan.get("alpha", 0.05)))
    labels_plan = plan.get("labels") or {}
    filters = panel.get("filters") or plan.get("filters") or {}
    work, filter_details = _filter_frame(df, filters, pid)
    details: dict[str, Any] = {
        "id": pid, "chart": chart, "question": panel.get("question"),
        "filters": filter_details,
        "alpha": alpha,
    }
    if chart in {"corr_heatmap"}:
        variables = [str(v) for v in (data_cfg.get("variables") or panel.get("variables") or [])]
        if len(variables) < 2:
            raise FigureError(f"panel {pid}: corr_heatmap needs at least two variables")
        for v in variables:
            if v not in work.columns:
                raise FigureError(f"panel {pid}: missing variable {v!r}")
        subset = work[variables].copy()
        for v in variables:
            subset[v] = _to_numeric(subset[v])
        before = len(subset)
        subset = subset.dropna()
        details.update({
            "variables": variables, "df": subset, "n_total": int(before), "n_used": int(len(subset)),
            "n_excluded": int(before - len(subset)), "x": None, "y": None, "hue": None,
            "labels": {v: resolve_label(plan, case_data, v, panel) for v in variables},
            "hue_continuous": False, "levels": [], "hue_levels": [], "x_info": None, "y_info": None,
            "hue_info": None, "size_info": None,
        })
        return details
    if chart in {"heatmap"} and "variables" not in data_cfg:
        need = [data_cfg.get("x"), data_cfg.get("y"), data_cfg.get("z")]
        if any(v is None for v in need):
            raise FigureError(f"panel {pid}: heatmap needs data.x, data.y, data.z or data.variables")
        xvar, yvar, zvar = [str(v) for v in need]
        for v in (xvar, yvar, zvar):
            if v not in work.columns:
                raise FigureError(f"panel {pid}: missing column {v!r}")
        subset = work[[xvar, yvar, zvar]].copy()
        subset[xvar] = _string_series(subset[xvar]); subset[yvar] = _string_series(subset[yvar]); subset[zvar] = _to_numeric(subset[zvar])
        before = len(subset); subset = subset.dropna()
        details.update({"variables": [xvar, yvar, zvar], "df": subset, "n_total": int(before), "n_used": int(len(subset)), "n_excluded": int(before - len(subset)), "x": xvar, "y": yvar, "z": zvar, "hue": None, "labels": {v: resolve_label(plan, case_data, v, panel) for v in (xvar, yvar, zvar)}, "hue_continuous": False, "levels": [], "hue_levels": [], "x_info": resolve_label(plan, case_data, xvar, panel), "y_info": resolve_label(plan, case_data, yvar, panel), "hue_info": None, "size_info": None})
        return details
    xvar = as_text(data_cfg.get("x")) if data_cfg.get("x") is not None else None
    yvar = as_text(data_cfg.get("y")) if data_cfg.get("y") is not None else None
    huevar = as_text(data_cfg.get("hue")) if data_cfg.get("hue") is not None else None
    sizevar = as_text(data_cfg.get("size")) if data_cfg.get("size") is not None else None
    idvar = as_text(data_cfg.get("id")) if data_cfg.get("id") is not None else None
    filters = panel.get("filters") or plan.get("filters") or {}
    if chart in {"bar", "stacked_bar"} and not xvar:
        raise FigureError(f"panel {pid}: {chart} needs data.x")
    if chart in {"box", "violin", "scatter", "line", "paired"} and (not xvar or not yvar):
        raise FigureError(f"panel {pid}: {chart} needs data.x and data.y")
    if chart in {"histogram", "ecdf"} and not xvar:
        raise FigureError(f"panel {pid}: {chart} needs data.x")
    cols = [c for c in [xvar, yvar, huevar, sizevar, idvar] if c]
    for c in cols:
        if c not in work.columns:
            raise FigureError(f"panel {pid}: missing column {c!r}")
    subset = work[cols + [c for c in filters.keys() if c not in cols and c in work.columns]].copy()
    before = len(subset)
    if chart in {"histogram", "ecdf"} or (chart == "box" and xvar is not None) or chart in {"scatter", "line"}:
        pass
    # type conversion
    if chart in {"bar", "box", "violin", "stacked_bar", "paired"}:
        xvar and subset.__setitem__(xvar, _string_series(subset[xvar]))
    elif chart in {"histogram", "ecdf"}:
        subset[xvar] = _to_numeric(subset[xvar])
    elif chart == "scatter":
        subset[xvar] = _to_numeric(subset[xvar]); subset[yvar] = _to_numeric(subset[yvar])
    elif chart == "line":
        # numeric or time axis
        if pd.api.types.is_datetime64_any_dtype(subset[xvar]) or re.search(r"date|time|day|month|year|日期|时间|年份", xvar, re.I):
            parsed = pd.to_datetime(subset[xvar], errors="coerce")
            if parsed.notna().mean() >= 0.6:
                subset[xvar] = parsed
            else:
                subset[xvar] = _to_numeric(subset[xvar])
        else:
            subset[xvar] = _to_numeric(subset[xvar])
        subset[yvar] = _to_numeric(subset[yvar])
    if yvar and chart not in {"histogram", "ecdf", "corr_heatmap", "heatmap"}:
        subset[yvar] = _to_numeric(subset[yvar])
    hue_continuous = False
    if huevar:
        if chart in {"scatter", "line"} and _parse_hue_continuous(panel, subset[huevar]):
            subset[huevar] = _to_numeric(subset[huevar]); hue_continuous = True
        else:
            subset[huevar] = _string_series(subset[huevar])
    if sizevar:
        subset[sizevar] = _to_numeric(subset[sizevar])
    if idvar:
        subset[idvar] = _string_series(subset[idvar])
    required = [c for c in [xvar, yvar, huevar, sizevar, idvar] if c]
    subset = subset.dropna(subset=required)
    levels: list[str] = []
    hue_levels: list[str] = []
    if xvar and chart not in {"histogram", "ecdf"} and not hue_continuous:
        order = ((panel.get("order") or {}) if isinstance(panel.get("order"), Mapping) else {}).get("x") if isinstance(panel.get("order"), Mapping) else None
        vals = pd.unique(subset[xvar].dropna())
        if order:
            levels = [as_text(v) for v in order if any(str(a) == str(v) for a in vals)]
            levels += [str(v) for v in vals if str(v) not in levels]
        else:
            levels = [as_text(v) for v in vals]
    if huevar and not hue_continuous:
        horder = ((panel.get("order") or {}) if isinstance(panel.get("order"), Mapping) else {}).get("hue") if isinstance(panel.get("order"), Mapping) else None
        vals = pd.unique(subset[huevar].dropna())
        if horder:
            hue_levels = [as_text(v) for v in horder if any(str(a) == str(v) for a in vals)]
            hue_levels += [str(v) for v in vals if str(v) not in hue_levels]
        else:
            hue_levels = [as_text(v) for v in vals]
    details.update({
        "x": xvar, "y": yvar, "hue": huevar, "size": sizevar, "id": idvar,
        "df": subset.reset_index(drop=True), "n_total": int(before), "n_used": int(len(subset)),
        "n_excluded": int(before - len(subset)), "levels": levels, "hue_levels": hue_levels,
        "hue_continuous": hue_continuous,
        "x_info": resolve_label(plan, case_data, xvar, panel) if xvar else None,
        "y_info": resolve_label(plan, case_data, yvar, panel) if yvar else None,
        "hue_info": resolve_label(plan, case_data, huevar, panel) if huevar else None,
        "size_info": resolve_label(plan, case_data, sizevar, panel) if sizevar else None,
        "labels": {c: resolve_label(plan, case_data, c, panel) for c in cols},
        "summary": as_text(panel.get("summary") or "mean").lower(),
        "error": _error_spec(panel, "ci" if chart == "bar" else None),
    })
    return details


def _axis_label(details: Mapping[str, Any], key: str, panel: Mapping[str, Any], fallback: str = "") -> str:
    labels = panel.get("labels") or {}
    if isinstance(labels, Mapping) and key in labels and isinstance(labels[key], str):
        return labels[key]
    info = details.get(f"{key}_info") or {}
    return as_text(info.get("axis_label") or fallback)


def _legend_title(details: Mapping[str, Any], panel: Mapping[str, Any]) -> str:
    labels = panel.get("labels") or {}
    if isinstance(labels, Mapping) and labels.get("legend"):
        return as_text(labels["legend"])
    info = details.get("hue_info") or {}
    return as_text(info.get("label") or details.get("hue") or "")


# ---------------------------------------------------------------------------
# Palettes, visual encodings and significance annotations
# ---------------------------------------------------------------------------


def _palette_for(panel: Mapping[str, Any], plan: Mapping[str, Any], n: int) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    if n <= 0:
        return ["#0072B2"], warnings
    raw = panel.get("palette", plan.get("palette", "okabe_ito"))
    if isinstance(raw, (list, tuple)) and raw:
        colors = [str(c) for c in raw]
    else:
        name = str(raw or "okabe_ito")
        colors = list(PALETTES.get(name) or PALETTES["okabe_ito"])
        if name not in PALETTES:
            warnings.append(f"unknown palette {name!r}; using Okabe-Ito")
    if len(colors) < n:
        if len(colors) <= 2:
            cmap = plt.get_cmap("tab20")
            colors = [matplotlib.colors.to_hex(cmap(i / max(1, n - 1))) for i in range(n)]
            warnings.append(f"palette had {len(colors)} colours for {n} groups; expanded with tab20")
        else:
            warnings.append(f"palette has {len(colors)} colours for {n} groups; colours will cycle")
    return [colors[i % len(colors)] for i in range(n)], warnings


def _accessibility(plan: Mapping[str, Any], figure: Any, panel: Mapping[str, Any]) -> dict[str, Any]:
    base = {"colorblind": True, "grayscale": True, "patterns": True}
    fig_spec = figure if isinstance(figure, Mapping) else getattr(figure, "_ff_spec", {})
    for src in (plan.get("accessibility"), (fig_spec or {}).get("accessibility") if isinstance(fig_spec, Mapping) else None, panel.get("accessibility")):
        if isinstance(src, Mapping):
            base.update(src)
    return base


def _category_colors(details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    levels = list(details.get("hue_levels") or [])
    colors, warnings = _palette_for(panel, plan, max(1, len(levels)))
    return {level: colors[i] for i, level in enumerate(levels)}, warnings


def _categorical_series(details: Mapping[str, Any], hue_level: str | None, hue: str | None) -> pd.DataFrame:
    df = details["df"]
    if hue and hue_level is not None:
        return df.loc[df[hue].astype(str) == str(hue_level)]
    return df


def _one_sample_check(values: np.ndarray) -> bool:
    return len(values) >= 2 and np.isfinite(values).all() and np.nanstd(values, ddof=1) > 0


def _pair_tests(levels: Sequence[str], groups: Sequence[np.ndarray], main_method: str, alpha: float, correction: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            a, b = groups[i], groups[j]
            try:
                if main_method in {"mannwhitney", "kruskal", "mw"}:
                    test = sc.mann_whitney_test(a, b, alpha)
                    method = "Mann-Whitney U"
                elif main_method in {"welch", "welch_anova"}:
                    test = sc.t_test_independent(a, b, equal_var=False, alpha=alpha)
                    method = "Welch t-test"
                else:
                    test = sc.t_test_independent(a, b, equal_var=True, alpha=alpha)
                    method = "Student t-test"
                rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "method": method, "statistic": test.get("statistic"), "p_raw": test.get("p"), "mean_difference": test.get("mean_difference")})
            except Exception as exc:
                rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "method": "not estimable", "p_raw": None, "error": str(exc)})
    valid = [r for r in rows if r.get("p_raw") is not None]
    if valid:
        adj = sc.adjust_pvalues([r["p_raw"] for r in valid], correction)
        for r, p in zip(valid, adj):
            r["p_adjusted"] = p
    return rows


def significance_for_groups(levels: Sequence[str], groups: Sequence[np.ndarray], panel: Mapping[str, Any], alpha: float) -> dict[str, Any] | None:
    spec = panel.get("significance")
    if not spec or not isinstance(spec, Mapping) or not spec.get("enabled", False):
        return None
    if len(groups) < 2:
        return {"method": "not applicable", "pairs": [], "warnings": ["significance needs at least two groups"]}
    correction = str(spec.get("correction") or "holm").lower()
    requested = str(spec.get("method") or "auto").lower()
    warnings: list[str] = []
    normals = []
    for g in groups:
        try:
            normals.append(sc.normality_test(g, alpha).get("normal"))
        except Exception:
            normals.append(None)
    try:
        lev = sc.levene_test(groups)
    except Exception:
        lev = {"equal_variance": None, "p": None}
    equal_var = lev.get("equal_variance")
    all_normal = all(n is True for n in normals)
    if requested in {"auto", ""}:
        if len(groups) == 2:
            if all_normal and equal_var is True:
                main = "student"
            elif all_normal and equal_var is False:
                main = "welch"
            elif any(n is False for n in normals) and min(len(g) for g in groups) < 30:
                main = "mannwhitney"
            else:
                main = "welch"
        else:
            if all_normal and equal_var is True:
                main = "anova"
            elif any(n is False for n in normals) and min(len(g) for g in groups) < 30:
                main = "kruskal"
            else:
                main = "welch_anova"
    else:
        main = requested
    omnibus: dict[str, Any] = {}
    try:
        if len(groups) > 2:
            if main in {"anova", "student"}:
                an = sc._anova_core(groups)
                omnibus = {"method": "One-way ANOVA", "statistic": an["F"], "df": an["df_between"], "df2": an["df_within"], "p": an["p"]}
                main_test = "anova"
            elif main in {"welch_anova", "welch"}:
                an = sc._welch_anova(groups)
                omnibus = {"method": "Welch ANOVA", "statistic": an["F"], "df": an["df1"], "df2": an["df2"], "p": an["p"]}
                main_test = "welch_anova"
            elif main in {"kruskal", "mannwhitney", "mw"}:
                kw = sc.kruskal_test(groups)
                omnibus = {"method": "Kruskal-Wallis", "statistic": kw["H"], "df": kw["df"], "p": kw["p"]}
                main_test = "kruskal"
            else:
                raise FigureError(f"unsupported significance method {main!r}")
        else:
            main_test = main
            if main in {"mannwhitney", "kruskal", "mw"}:
                t = sc.mann_whitney_test(groups[0], groups[1], alpha)
                omnibus = {"method": "Mann-Whitney U test", "statistic": t.get("U"), "p": t.get("p")}
                main_test = "mannwhitney"
            elif main in {"welch"}:
                t = sc.t_test_independent(groups[0], groups[1], equal_var=False, alpha=alpha)
                omnibus = {"method": "Welch t-test", "statistic": t["statistic"], "df": t["df"], "p": t["p"]}
                main_test = "welch"
            else:
                t = sc.t_test_independent(groups[0], groups[1], equal_var=True, alpha=alpha)
                omnibus = {"method": "Student t-test", "statistic": t["statistic"], "df": t["df"], "p": t["p"]}
                main_test = "student"
        pairs_spec = spec.get("pairs", "all")
        if pairs_spec in {"all", None, "auto"}:
            pairs = [(i, j) for i in range(len(levels)) for j in range(i + 1, len(levels))]
            if len(levels) > 6:
                pairs = [(i, i + 1) for i in range(len(levels) - 1)]
                warnings.append("more than six groups: showing adjacent pairwise comparisons only")
        elif pairs_spec == "adjacent":
            pairs = [(i, i + 1) for i in range(len(levels) - 1)]
        elif pairs_spec == "reference":
            ref = str(spec.get("reference") or levels[0])
            if ref not in levels:
                raise FigureError(f"significance reference {ref!r} not in levels")
            ri = list(levels).index(ref)
            pairs = [(min(ri, i), max(ri, i)) for i in range(len(levels)) if i != ri]
        elif isinstance(pairs_spec, list):
            pairs = []
            for pair in pairs_spec:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    i, j = list(levels).index(str(pair[0])), list(levels).index(str(pair[1]))
                    pairs.append((i, j))
        else:
            raise FigureError(f"invalid significance pairs: {pairs_spec!r}")
        pair_rows: list[dict[str, Any]] = []
        for i, j in pairs:
            a, b = groups[i], groups[j]
            if min(len(a), len(b)) < 2:
                pair_rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "p_raw": None, "error": "fewer than two observations"})
                continue
            if main_test in {"student", "anova"}:
                res = sc.t_test_independent(a, b, equal_var=True, alpha=alpha)
                pm = "Student t-test"
            elif main_test in {"welch", "welch_anova"}:
                res = sc.t_test_independent(a, b, equal_var=False, alpha=alpha)
                pm = "Welch t-test"
            else:
                res = sc.mann_whitney_test(a, b, alpha)
                pm = "Mann-Whitney U"
            pair_rows.append({"comparison": f"{levels[i]} vs {levels[j]}", "method": pm, "p_raw": res.get("p"), "i": i, "j": j})
        valid = [r for r in pair_rows if r.get("p_raw") is not None]
        if valid:
            adj = sc.adjust_pvalues([r["p_raw"] for r in valid], correction)
            for r, p in zip(valid, adj):
                r["p_adjusted"] = p
        return {
            "enabled": True, "alpha": alpha, "method": main, "omnibus": omnibus,
            "pairs": pair_rows, "correction": correction, "normal": normals,
            "levene_p": lev.get("p"), "warnings": warnings,
        }
    except Exception as exc:
        return {"enabled": True, "method": main, "error": str(exc), "pairs": [], "warnings": warnings + [str(exc)]}


def _format_p(p: Any) -> str:
    if p is None or not _finite(p):
        return "NA"
    if float(p) < 0.0001:
        return "<0.0001"
    return f"{float(p):.4g}"


def _stars(p: Any) -> str:
    if p is None or not _finite(p):
        return "NA"
    p = float(p)
    return "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "ns"


def _draw_significance(ax, levels: Sequence[str], groups: Sequence[np.ndarray], positions: Sequence[float], tops: Sequence[float], panel: Mapping[str, Any], alpha: float, cfg: Mapping[str, Any], y_zero: bool = False) -> tuple[dict[str, Any] | None, float | None]:
    sig = significance_for_groups(levels, groups, panel, alpha)
    if not sig:
        return None, None
    if sig.get("error"):
        return sig, None
    spec = panel.get("significance") or {}
    show = str(spec.get("show") or "stars").lower()
    pair_results = [r for r in sig.get("pairs") or [] if r.get("p_raw") is not None]
    if not pair_results:
        return sig, None
    current_top = max([t for t in tops if _finite(t)] or [0.0])
    current_bottom = min([0.0] if y_zero else [float(np.min(g)) for g in groups if len(g)], default=0.0)
    span = max(current_top - current_bottom, 1e-9)
    y = current_top + 0.08 * span
    step = 0.09 * span
    top_used = y
    for r in sorted(pair_results, key=lambda x: abs(x.get("j", 0) - x.get("i", 0))):
        i, j = r.get("i"), r.get("j")
        if i is None or j is None:
            continue
        x1, x2 = positions[i], positions[j]
        adj = r.get("p_adjusted", r.get("p_raw"))
        y += step
        ax.plot([x1, x1, x2, x2], [y - 0.35 * step, y, y, y - 0.35 * step], color="#263238", lw=max(0.5, float(cfg.get("line_width", 0.8)) * 0.8), clip_on=False)
        if show == "p":
            label = _p_text(adj)
        elif show == "both":
            label = f"{_stars(adj)} ({_p_text(adj)})"
        else:
            label = _stars(adj)
        ax.text((x1 + x2) / 2, y + 0.08 * step, label, ha="center", va="bottom", fontsize=float(cfg.get("small_pt", 8)), color="#263238")
        top_used = max(top_used, y)
    return sig, top_used


def _apply_axes_style(ax, cfg: Mapping[str, Any], chart: str) -> None:
    ax.set_facecolor("white")
    ax.tick_params(direction="out", length=float(cfg.get("tick_length", 3.5)), width=float(cfg.get("tick_width", 0.7)), labelsize=float(cfg.get("small_pt", 8)))
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_linewidth(float(cfg.get("spine_width", 0.8)))
    if cfg.get("grid"):
        ax.grid(True, axis="y", linewidth=0.35, alpha=0.35, color="#B0BEC5")
        ax.set_axisbelow(True)
    if chart == "corr_heatmap":
        ax.tick_params(axis="both", length=0)
        for side in ("left", "bottom", "top", "right"):
            ax.spines[side].set_visible(False)


def _fit_limits(ax, y_zero: bool = False, top: float | None = None, bottom: float | None = None, pad: float = 0.08) -> None:
    lo, hi = ax.get_ylim()
    if y_zero:
        lo = min(lo, 0.0)
    if top is not None:
        hi = max(hi, top)
    if bottom is not None:
        lo = min(lo, bottom)
    span = hi - lo
    if span <= 0:
        span = max(abs(hi), 1.0)
    ax.set_ylim(lo - (span * pad if bottom is not None else 0), hi + span * pad)
    if y_zero:
        ax.set_ylim(bottom=0 if lo >= 0 else ax.get_ylim()[0])


def _apply_axis_contract(ax, details: Mapping[str, Any], panel: Mapping[str, Any], cfg: Mapping[str, Any], y_label_override: str | None = None, x_label_override: str | None = None) -> None:
    xlabel = x_label_override or _axis_label(details, "x", panel, as_text(details.get("x")))
    ylabel = y_label_override or _axis_label(details, "y", panel, as_text(details.get("y")))
    if xlabel:
        ax.set_xlabel(xlabel, labelpad=4)
    if ylabel:
        ax.set_ylabel(ylabel, labelpad=4)
    xs = panel.get("x_scale", details.get("x_scale"))
    ys = panel.get("y_scale", details.get("y_scale"))
    df = details.get("df")
    if xs in {"log", "log10"}:
        vals = pd.to_numeric(df[details.get("x")], errors="coerce").dropna() if isinstance(df, pd.DataFrame) and details.get("x") in df else pd.Series(dtype=float)
        if len(vals) and (vals <= 0).any():
            raise FigureError("x_scale=log requires strictly positive x values")
        ax.set_xscale("log")
    if ys in {"log", "log10"}:
        vals = pd.to_numeric(df[details.get("y")], errors="coerce").dropna() if isinstance(df, pd.DataFrame) and details.get("y") in df else pd.Series(dtype=float)
        if len(vals) and (vals <= 0).any():
            raise FigureError("y_scale=log requires strictly positive y values")
        ax.set_yscale("log")
    limits = panel.get("limits") or {}
    if isinstance(limits, Mapping):
        if isinstance(limits.get("x"), (list, tuple)) and len(limits["x"]) == 2:
            ax.set_xlim(float(limits["x"][0]), float(limits["x"][1]))
        if isinstance(limits.get("y"), (list, tuple)) and len(limits["y"]) == 2:
            ax.set_ylim(float(limits["y"][0]), float(limits["y"][1]))
    if panel.get("title"):
        ax.set_title(as_text(panel["title"]), loc="left", pad=6, fontsize=float(cfg.get("label_pt", 9)), color="#263238")


def _add_category_ticks(ax, positions: Sequence[float], labels: Sequence[str], show_n: bool, n_by_level: Sequence[int] | None, cfg: Mapping[str, Any], rotation: float | None = None) -> None:
    labels = [as_text(x) for x in labels]
    if show_n and n_by_level is not None:
        labels = [f"{lab}\n(n={int(n)})" if lab else f"n={int(n)}" for lab, n in zip(labels, n_by_level)]
    ax.set_xticks(list(positions))
    ax.set_xticklabels(labels)
    if rotation is None:
        base_lengths = [len(as_text(x).split("\n")[0]) for x in labels]
        rotation = 0 if max(base_lengths or [0]) <= 16 else 30
    if rotation:
        ax.tick_params(axis="x", labelrotation=rotation)
        for lab in ax.get_xticklabels():
            lab.set_ha("right")


def _hue_legend(ax, handles: Sequence[Any], labels: Sequence[str], title: str, panel: Mapping[str, Any], cfg: Mapping[str, Any]) -> None:
    if panel.get("legend") is False or not handles:
        return
    loc = panel.get("legend_loc") or "best"
    ax.legend(handles, [as_text(x) for x in labels], title=title or None, loc=loc, fontsize=float(cfg.get("legend_pt", 8)), title_fontsize=float(cfg.get("legend_pt", 8)), frameon=False, borderaxespad=0.3, handletextpad=0.6)


def _jitter(n: int, width: float, seed: int = DEFAULT_SEED) -> np.ndarray:
    if n <= 0:
        return np.array([])
    rng = np.random.default_rng(seed)
    return rng.uniform(-width, width, n)


def _top_values(groups: Sequence[np.ndarray]) -> list[float]:
    return [float(np.max(g)) if len(g) else 0.0 for g in groups]


def _bar_series(details: Mapping[str, Any], panel: Mapping[str, Any], cfg: Mapping[str, Any], plan: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str], dict[str, str]]:
    """Return bars, labels and color map; supports one or two categorical factors."""
    df = details["df"]; y = details.get("y"); x = details.get("x"); hue = details.get("hue")
    levels = list(details.get("levels") or [])
    hue_levels = list(details.get("hue_levels") or [])
    summary = str(details.get("summary") or "mean")
    error = details.get("error")
    summary_cfg = panel.get("summary") is not None
    bars: list[dict[str, Any]] = []
    color_map: dict[str, str] = {}
    colors, _ = _palette_for(panel, plan, max(1, len(hue_levels)))
    if hue and hue_levels:
        color_map = {h: colors[i] for i, h in enumerate(hue_levels)}
    if not levels:
        levels = [str(v) for v in pd.unique(df[x].dropna())] if x else []
    n_series = max(1, len(hue_levels)) if hue else 1
    width = float(panel.get("bar_width", 0.8 / max(1, n_series))) if hue else float(panel.get("bar_width", 0.72))
    width = min(max(width, 0.12), 0.95)
    base = np.arange(len(levels), dtype=float)
    if hue:
        # center series around each x tick
        starts = -((n_series - 1) / 2.0) * width
        centers = {h: base + starts + i * width for i, h in enumerate(hue_levels)}
    else:
        centers = {None: base}
    for h in (hue_levels if hue else [None]):
        color = color_map.get(h, _palette_for(panel, plan, 1)[0][0])
        for xi, level in enumerate(levels):
            sub = df.loc[df[x].astype(str) == str(level)]
            if h is not None:
                sub = sub.loc[sub[hue].astype(str) == str(h)]
            if y:
                st = _stats_for_group(sub[y], summary=summary, error=error, alpha=float(details.get("alpha", 0.05)))
            else:
                st = _stats_for_group(pd.Series([1.0] * len(sub)), summary="count", error=None, alpha=float(details.get("alpha", 0.05)))
            if st["n"] == 0:
                continue
            bars.append({"x": level, "hue": h, "center": float(centers[h][xi]), "height": st["statistic"] if st["statistic"] is not None else 0.0, "error": st.get("error"), "n": st["n"], "color": color, "stats": st, "status": "ok"})
    return bars, levels, color_map


def render_bar(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x = details.get("x"); y = details.get("y"); hue = details.get("hue")
    levels = list(details.get("levels") or [])
    hue_levels = list(details.get("hue_levels") or [])
    bars, levels, color_map = _bar_series(details, panel, cfg, plan)
    if not bars:
        raise FigureError("bar chart has no non-missing data")
    # grouped bars
    by_series: dict[str | None, list[dict[str, Any]]] = OrderedDict()
    for b in bars:
        by_series.setdefault(b["hue"], []).append(b)
    n_series = max(1, len(hue_levels)) if hue else 1
    width = float(panel.get("bar_width", 0.8 / max(1, n_series))) if hue else float(panel.get("bar_width", 0.72))
    width = min(max(width, 0.12), 0.95)
    colors, _ = _palette_for(panel, plan, max(1, n_series))
    access = _accessibility(plan, figure, panel)
    handles: list[Any] = []
    handles_labels: list[str] = []
    widths_seen = []
    for h, series in by_series.items():
        color = color_map.get(h, colors[0] if not hue else "#0072B2")
        xs = [b["center"] for b in series]
        hs = [float(b["height"]) if _finite(b["height"]) else 0.0 for b in series]
        errs = [float(b["error"]) if _finite(b.get("error")) else 0.0 for b in series]
        hatch = HATCHES[list(by_series.keys()).index(h) % len(HATCHES)] if (hue and access.get("patterns")) else None
        if errs and max(errs) > 0:
            ax.bar(xs, hs, width=width, color=color, edgecolor="#263238", linewidth=0.45, hatch=hatch, label=as_text(h) if h is not None else None, yerr=errs, capsize=2.2, error_kw={"elinewidth": 0.7, "ecolor": "#263238", "capthick": 0.7})
        else:
            ax.bar(xs, hs, width=width, color=color, edgecolor="#263238", linewidth=0.45, hatch=hatch, label=as_text(h) if h is not None else None)
        if panel.get("points", False) and y:
            for b in series:
                sub = details["df"].loc[details["df"][x].astype(str) == str(b["x"])]
                if h is not None:
                    sub = sub.loc[sub[hue].astype(str) == str(h)]
                vals = pd.to_numeric(sub[y], errors="coerce").dropna().to_numpy(float)
                if len(vals):
                    jit = _jitter(len(vals), width * 0.22, seed=DEFAULT_SEED + len(handles) * 11 + len(vals))
                    ax.scatter(np.full(len(vals), b["center"]) + jit, vals, s=float(panel.get("point_size", 9)), color=color, edgecolors="none", alpha=0.55, zorder=3, clip_on=False)
        if h is not None:
            handles.append(Patch(facecolor=color, edgecolor="#263238", linewidth=0.45, hatch=hatch))
            handles_labels.append(as_text(h))
    # x ticks
    n_by_level = []
    for level in levels:
        sub = details["df"].loc[details["df"][x].astype(str) == str(level)]
        n_by_level.append(int(pd.to_numeric(sub[y], errors="coerce").notna().sum()) if y else int(len(sub)))
    _add_category_ticks(ax, np.arange(len(levels), dtype=float), levels, bool(panel.get("show_n")) and not hue, n_by_level, cfg, rotation=panel.get("x_tick_rotation"))
    ylabel = _axis_label(details, "y", panel, as_text(y)) if y else ("Count" if details.get("summary") == "count" else "Value")
    if details.get("summary") == "count":
        ylabel = "Count"
    _apply_axis_contract(ax, details, panel, cfg, y_label_override=ylabel)
    ax.set_ylim(bottom=0 if not panel.get("y_scale") else ax.get_ylim()[0])
    stats: list[dict[str, Any]] = []
    for b in bars:
        st = b["stats"]
        stats.append({"kind": "descriptive", "chart": "bar", "x": b["x"], "hue": b["hue"], "n": st["n"], "summary": details.get("summary"), "value": st["statistic"], "error": st.get("error"), "error_definition": st.get("error_definition"), "sd": st.get("sd"), "median": st.get("median")})
    sig = None
    if panel.get("significance") and hue:
        sig = {"enabled": True, "method": "not drawn", "warnings": ["significance brackets are currently disabled for grouped bar charts (hue present). Use a boxplot/violin or a single-series bar for comparisons."], "pairs": []}
    elif panel.get("significance"):
        positions = [float(np.where(np.arange(len(levels)) == i)[0][0]) for i in range(len(levels))] if not hue else []
        if hue:
            positions = []
        else:
            groups = [pd.to_numeric(details["df"].loc[details["df"][x].astype(str) == str(level), y], errors="coerce").dropna().to_numpy(float) if y else np.array([]) for level in levels]
            tops = []
            for xi, level in enumerate(levels):
                vals = [b["height"] + (b["error"] or 0) for b in bars if b["x"] == level]
                tops.append(max(vals) if vals else 0.0)
            sig, top_used = _draw_significance(ax, levels, groups, np.arange(len(levels), dtype=float), tops, panel, float(details.get("alpha", 0.05)), cfg, y_zero=True)
            st = sig.get("omnibus") if sig else None
            if sig:
                stats.append({"kind": "test", "chart": "bar", "result": sig.get("omnibus"), "significance": sig})
            if top_used is not None:
                cur = max([b["height"] + (b["error"] or 0) for b in bars] + [0.0])
                ax.set_ylim(0, max(cur, top_used) * 1.08 if max(cur, top_used) > 0 else 1.0)
    if hue:
        _hue_legend(ax, handles, handles_labels, _legend_title(details, panel), panel, cfg)
    else:
        # single-series bar colour handle is not needed; legend should not be invented
        pass
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "summary": details.get("summary"), "error": (details.get("error") or {}).get("type"), "color_map": color_map, "bar_width": width}, "warnings": [], "significance": sig}


def render_box(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, hue = details.get("x"), details.get("y"), details.get("hue")
    levels = list(details.get("levels") or []); hue_levels = list(details.get("hue_levels") or [])
    df = details["df"]; points = bool(panel.get("points", False)); alpha = float(details.get("alpha", 0.05))
    if not levels:
        levels = [str(v) for v in pd.unique(df[x].dropna())]
    n_hue = max(1, len(hue_levels)) if hue else 1
    width = float(panel.get("box_width", 0.7 / max(1, n_hue))) if hue else float(panel.get("box_width", 0.58))
    width = min(max(width, 0.15), 0.85)
    base = np.arange(len(levels), dtype=float)
    centers: dict[Any, np.ndarray] = {None: base}
    if hue:
        starts = -((n_hue - 1) / 2.0) * width
        centers = {h: base + starts + i * width for i, h in enumerate(hue_levels)}
    colors, warnings = _palette_for(panel, plan, max(1, n_hue))
    color_map = {h: colors[i % len(colors)] for i, h in enumerate(hue_levels)} if hue else {}
    access = _accessibility(plan, figure, panel)
    stats: list[dict[str, Any]] = []
    handles: list[Any] = []; handle_labels: list[str] = []
    group_arrays: list[np.ndarray] = []
    for h in (hue_levels if hue else [None]):
        pos = centers[h]
        color = color_map.get(h, colors[0])
        for xi, level in enumerate(levels):
            sub = df.loc[df[x].astype(str) == str(level)]
            if h is not None:
                sub = sub.loc[sub[hue].astype(str) == str(h)]
            vals = pd.to_numeric(sub[y], errors="coerce").dropna().to_numpy(float)
            if len(vals) == 0:
                continue
            patch_face = color
            hatch = HATCHES[list(hue_levels).index(h) % len(HATCHES)] if (hue and access.get("patterns")) else None
            bp = ax.boxplot([vals], positions=[float(pos[xi])], widths=width * 0.92, patch_artist=True, showfliers=not points, manage_ticks=False, medianprops={"color": "#263238", "linewidth": 1.0}, whiskerprops={"color": "#455A64", "linewidth": 0.8}, capprops={"color": "#455A64", "linewidth": 0.8}, boxprops={"facecolor": patch_face, "edgecolor": "#263238", "linewidth": 0.75, "hatch": hatch}, flierprops={"marker": "o", "markersize": 2.5, "markerfacecolor": color, "markeredgecolor": "none", "alpha": 0.5})
            if points:
                jit = _jitter(len(vals), width * 0.18, seed=DEFAULT_SEED + xi * 17 + len(vals))
                ax.scatter(np.full(len(vals), float(pos[xi])) + jit, vals, s=float(panel.get("point_size", 9)), color=color, edgecolors="none", alpha=0.55, zorder=3)
            stats.append({"kind": "descriptive", "chart": "box", "x": level, "hue": h, "n": int(len(vals)), "median": float(np.median(vals)), "q1": float(np.percentile(vals, 25)), "q3": float(np.percentile(vals, 75)), "iqr": float(np.percentile(vals, 75) - np.percentile(vals, 25)), "mean": float(np.mean(vals)), "sd": float(np.std(vals, ddof=1)) if len(vals) > 1 else None})
            if h is None:
                group_arrays.append(vals)
        if h is not None:
            handles.append(Patch(facecolor=color, edgecolor="#263238", linewidth=0.75, hatch=HATCHES[list(hue_levels).index(h) % len(HATCHES)] if access.get("patterns") else None))
            handle_labels.append(as_text(h))
    n_by_level = []
    for level in levels:
        sub = df.loc[df[x].astype(str) == str(level)]
        n_by_level.append(int(pd.to_numeric(sub[y], errors="coerce").notna().sum()))
    _add_category_ticks(ax, base, levels, bool(panel.get("show_n")) and not hue, n_by_level, cfg, rotation=panel.get("x_tick_rotation"))
    _apply_axis_contract(ax, details, panel, cfg)
    sig = None
    top_used = None
    if panel.get("significance") and not hue:
        sig, top_used = _draw_significance(ax, levels, group_arrays, base, _top_values(group_arrays), panel, alpha, cfg)
        if sig:
            stats.append({"kind": "test", "chart": "box", "result": sig.get("omnibus"), "significance": sig})
    # auto y limits with headroom for labels and brackets
    if top_used is not None:
        current_lo, current_hi = ax.get_ylim()
        span = max(current_hi - current_lo, 1e-9)
        ax.set_ylim(current_lo, max(current_hi, top_used + 0.04 * span))
    if hue:
        _hue_legend(ax, handles, handle_labels, _legend_title(details, panel), panel, cfg)
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "color_map": color_map, "show_points": points, "median_line": True, "whiskers": "1.5 x IQR"}, "warnings": warnings, "significance": sig}


def _regression_result(x: np.ndarray, y: np.ndarray, alpha: float = 0.05) -> dict[str, Any]:
    n = len(x)
    if n < 3:
        return {"error": "fewer than 3 complete observations", "n": n}
    try:
        if SCIPY:
            lr = _scipy_stats.linregress(x, y)
            return {"n": n, "slope": float(lr.slope), "intercept": float(lr.intercept), "r": float(lr.rvalue), "p": float(lr.pvalue), "p_value": float(lr.pvalue), "stderr": float(lr.stderr), "method": "ordinary least squares (OLS)"}
        pr = sc._pearson(x, y, alpha)
        slope, intercept = np.polyfit(x, y, 1)
        return {"n": n, "slope": float(slope), "intercept": float(intercept), "r": pr["r"], "p": pr["p"], "p_value": pr["p"], "method": "ordinary least squares (OLS; SciPy unavailable)"}
    except Exception as exc:
        return {"error": str(exc), "n": n}


def _panel_hue_groups(details: Mapping[str, Any]):
    hue = details.get("hue")
    levels = list(details.get("hue_levels") or [])
    if hue and (details.get("hue_continuous") is False):
        for h in levels:
            yield h, details["df"].loc[details["df"][hue].astype(str) == str(h)]
    else:
        yield None, details["df"]


def render_scatter(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, hue = details.get("x"), details.get("y"), details.get("hue")
    df = details["df"]; hue_cont = bool(details.get("hue_continuous")); alpha = float(details.get("alpha", 0.05))
    stats: list[dict[str, Any]] = []; warnings: list[str] = []; handles: list[Any] = []; handle_labels: list[str] = []
    palette, pal_warn = _palette_for(panel, plan, max(1, len(details.get("hue_levels") or [])))
    warnings.extend(pal_warn)
    color_map: dict[str, str] = {}
    marker_map: dict[str, str] = {}
    if hue and not hue_cont:
        for i, h in enumerate(details.get("hue_levels") or []):
            color_map[h] = palette[i % len(palette)]
            marker_map[h] = MARKERS[i % len(MARKERS)]
    base_color = palette[0]
    sizecol = details.get("size")
    if sizecol and len(df):
        sv = pd.to_numeric(df[sizecol], errors="coerce")
        lo, hi = sv.min(), sv.max()
        if _finite(lo) and _finite(hi) and hi > lo:
            smin, smax = panel.get("size_range", [12, 80])
            sizes = smin + (sv - lo) / (hi - lo) * (smax - smin)
        else:
            sizes = pd.Series([22.0] * len(df), index=df.index)
    else:
        sizes = pd.Series([float(panel.get("point_size", 26))] * len(df), index=df.index)
    scatter_artist = None
    if hue_cont:
        cmap_name = str(panel.get("cmap") or plan.get("cmap") or "viridis")
        cvals = pd.to_numeric(df[hue], errors="coerce")
        vmin = panel.get("color_limits", {}).get("min") if isinstance(panel.get("color_limits"), Mapping) else None
        vmax = panel.get("color_limits", {}).get("max") if isinstance(panel.get("color_limits"), Mapping) else None
        norm = Normalize(vmin=vmin if vmin is not None else float(cvals.min()), vmax=vmax if vmax is not None else float(cvals.max()))
        scatter_artist = ax.scatter(df[x], df[y], c=cvals, s=sizes, cmap=cmap_name, norm=norm, edgecolors="white", linewidths=0.25, alpha=float(panel.get("point_alpha", 0.85)), zorder=3)
        cbar = figure.colorbar(scatter_artist, ax=ax, shrink=float(panel.get("colorbar_shrink", 0.86)), pad=0.02)
        cbar.set_label(_axis_label(details, "hue", panel, hue))
    elif hue:
        for h in details.get("hue_levels") or []:
            sub = df.loc[df[hue].astype(str) == str(h)]
            ax.scatter(sub[x], sub[y], s=sizes.loc[sub.index] if isinstance(sizes, pd.Series) and len(sizes) == len(df) else sizes, color=color_map[h], marker=marker_map[h], edgecolors="white", linewidths=0.25, alpha=float(panel.get("point_alpha", 0.85)), label=as_text(h), zorder=3)
            handles.append(Line2D([0], [0], marker=marker_map[h], color="none", markerfacecolor=color_map[h], markeredgecolor="none", markersize=float(panel.get("legend_marker_size", 5))))
            handle_labels.append(as_text(h))
    else:
        ax.scatter(df[x], df[y], s=sizes, color=base_color, edgecolors="white", linewidths=0.25, alpha=float(panel.get("point_alpha", 0.88)), zorder=3)
    # optional identity and reference lines
    if panel.get("identity"):
        lo = min(float(pd.to_numeric(df[x], errors="coerce").min()), float(pd.to_numeric(df[y], errors="coerce").min()))
        hi = max(float(pd.to_numeric(df[x], errors="coerce").max()), float(pd.to_numeric(df[y], errors="coerce").max()))
        ax.plot([lo, hi], [lo, hi], color="#546E7A", lw=float(cfg.get("line_width", 0.8)) * 0.8, ls="--", zorder=1)
    if panel.get("hline") is not None:
        ax.axhline(float(panel["hline"]), color="#546E7A", lw=0.7, ls="--", zorder=1)
    if panel.get("vline") is not None:
        ax.axvline(float(panel["vline"]), color="#546E7A", lw=0.7, ls="--", zorder=1)
    # regression
    reg_cfg = panel.get("regression")
    reg_enabled = False
    if isinstance(reg_cfg, Mapping):
        reg_enabled = bool(reg_cfg.get("enabled", True))
        reg = dict(reg_cfg)
    elif reg_cfg is True:
        reg_enabled = True; reg = {}
    else:
        reg = {}
    if reg_enabled:
        group_reg = bool(reg.get("group", bool(hue and not hue_cont)))
        groups_reg = [(h, df.loc[df[hue].astype(str) == str(h)]) for h in (details.get("hue_levels") or [])] if group_reg else [(None, df)]
        for gname, sub in groups_reg:
            xv = pd.to_numeric(sub[x], errors="coerce").to_numpy(float); yv = pd.to_numeric(sub[y], errors="coerce").to_numpy(float)
            mask = np.isfinite(xv) & np.isfinite(yv)
            if mask.sum() >= 3:
                xv, yv = xv[mask], yv[mask]
                rr = _regression_result(xv, yv, alpha)
                rr.update({"kind": "regression", "x": x, "y": y, "hue": gname})
                if "error" not in rr:
                    lo, hi = float(np.min(xv)), float(np.max(xv))
                    if lo == hi:
                        continue
                    color = color_map.get(gname, base_color)
                    ax.plot([lo, hi], [rr["intercept"] + rr["slope"] * lo, rr["intercept"] + rr["slope"] * hi], color=color, lw=float(cfg.get("line_width", 1.0)) * 1.15, alpha=0.9, zorder=2)
                    stats.append(rr)
                else:
                    warnings.append(f"regression for {gname or 'overall'}: {rr['error']}")
    # significance is for categorical comparisons, not scatter; explicitly note if requested
    sig = None
    if panel.get("significance") and panel["significance"].get("enabled"):
        sig = {"enabled": True, "method": "not drawn", "warnings": ["significance brackets are not applicable to scatter plots; use a bar/box/violin comparison panel for annotating group differences."], "pairs": []}
        warnings.append(sig["warnings"][0])
    _apply_axis_contract(ax, details, panel, cfg)
    ax.margins(x=0.04, y=0.06)
    if panel.get("show_stats") and stats:
        lines = [f"r={fmt_num(s.get('r'), 3)}, p={fmt_num(s.get('p'), 3)}" for s in stats[:4] if s.get("r") is not None]
        if lines:
            ax.text(0.02, 0.98, "\n".join(lines), transform=ax.transAxes, ha="left", va="top", fontsize=float(cfg.get("small_pt", 8)), bbox={"boxstyle": "round,pad=0.25", "facecolor": "white", "edgecolor": "none", "alpha": 0.75})
    if handles:
        _hue_legend(ax, handles, handle_labels, _legend_title(details, panel), panel, cfg)
    # record input counts for the caption / QA
    stats.insert(0, {"kind": "sample", "n": int(len(df))})
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "hue_continuous": hue_cont, "size": sizecol, "color_map": color_map, "marker_map": marker_map, "regression": reg_enabled, "identity": bool(panel.get("identity"))}, "warnings": warnings, "significance": sig}


def render_line(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, hue = details.get("x"), details.get("y"), details.get("hue")
    df = details["df"]; alpha = float(details.get("alpha", 0.05)); error = details.get("error")
    stats: list[dict[str, Any]] = []; warnings: list[str] = []; handles: list[Any] = []; handle_labels: list[str] = []
    palette, pal_warn = _palette_for(panel, plan, max(1, len(details.get("hue_levels") or [])))
    warnings.extend(pal_warn)
    if details.get("hue_continuous"):
        # For line charts hue is a series label; numeric hue is treated as categorical strings.
        df = df.copy(); df[hue] = df[hue].map(lambda v: as_text(v)); details = dict(details); details["df"] = df; details["hue_continuous"] = False
        details["hue_levels"] = [as_text(v) for v in pd.unique(df[hue].dropna())]
    levels = list(details.get("hue_levels") or [])
    color_map = {h: palette[i % len(palette)] for i, h in enumerate(levels)} if hue else {}
    marker_map = {h: MARKERS[i % len(MARKERS)] for i, h in enumerate(levels)} if hue else {}
    group_list = [(h, df.loc[df[hue].astype(str) == str(h)]) for h in levels] if hue else [(None, df)]
    if not group_list:
        raise FigureError("line chart has no data")
    for gname, sub in group_list:
        if len(sub) == 0:
            continue
        # aggregate repeated x values to mean and optional error
        sub = sub.copy()
        sub["_x"] = pd.to_datetime(sub[x], errors="coerce") if pd.api.types.is_datetime64_any_dtype(sub[x]) else pd.to_numeric(sub[x], errors="coerce")
        sub = sub.dropna(subset=["_x", y])
        if len(sub) == 0:
            continue
        rows = []
        for xv, gg in sub.groupby("_x", sort=True):
            st = _stats_for_group(gg[y], summary="mean", error=error, alpha=alpha)
            rows.append({"x": xv, "mean": st["mean"], "n": st["n"], "error": st["error"]})
        if not rows:
            continue
        xv = [r["x"] for r in rows]; yv = [r["mean"] for r in rows]
        color = color_map.get(gname, palette[0])
        marker = marker_map.get(gname, "o") if panel.get("markers", True) else None
        ls = panel.get("line_style") or (LINESTYLES[(list(levels).index(gname) % len(LINESTYLES))] if hue and gname is not None else "-")
        if error and any(r["error"] for r in rows):
            yerr = [float(r["error"] or 0.0) for r in rows]
            ax.errorbar(xv, yv, yerr=yerr, color=color, marker=marker, linestyle=ls, lw=float(cfg.get("line_width", 1.0)), markersize=float(panel.get("marker_size", 4.2)), capsize=float(panel.get("capsize", 2.2)), elinewidth=0.7, label=as_text(gname) if gname is not None else None, alpha=float(panel.get("line_alpha", 0.95)), zorder=3)
        else:
            ax.plot(xv, yv, color=color, marker=marker, linestyle=ls, lw=float(cfg.get("line_width", 1.0)), markersize=float(panel.get("marker_size", 4.2)), label=as_text(gname) if gname is not None else None, alpha=float(panel.get("line_alpha", 0.95)), zorder=3)
        if gname is not None:
            handles.append(Line2D([0], [0], color=color, marker=marker, linestyle=ls, lw=float(cfg.get("line_width", 1.0)), markersize=float(panel.get("marker_size", 4.2))))
            handle_labels.append(as_text(gname))
        stats.append({"kind": "series", "chart": "line", "hue": gname, "n": int(len(sub)), "points": len(rows), "error_definition": _error_label(error)})
    _apply_axis_contract(ax, details, panel, cfg)
    if handles:
        _hue_legend(ax, handles, handle_labels, _legend_title(details, panel), panel, cfg)
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "error": (error or {}).get("type"), "color_map": color_map, "marker_map": marker_map, "markers": bool(panel.get("markers", True))}, "warnings": warnings, "significance": None}


def render_histogram(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, hue = details.get("x"), details.get("hue")
    df = details["df"]; density = bool(panel.get("density", False)); stats: list[dict[str, Any]] = []; warnings: list[str] = []
    levels = list(details.get("hue_levels") or [])
    palette, pal_warn = _palette_for(panel, plan, max(1, len(levels)))
    warnings.extend(pal_warn)
    bins = panel.get("bins", 20)
    xv = pd.to_numeric(df[x], errors="coerce").dropna().to_numpy(float)
    if len(xv) == 0:
        raise FigureError("histogram has no finite values")
    try:
        if isinstance(bins, list):
            edges = [float(b) for b in bins]
        else:
            _, edges = np.histogram(xv, bins=int(bins) if str(bins).isdigit() else "auto")
    except Exception:
        _, edges = np.histogram(xv, bins=20)
    if hue:
        access = _accessibility(plan, figure, panel)
        histtype = "stepfilled" if len(levels) <= 3 else "step"
        for i, h in enumerate(levels):
            sub = pd.to_numeric(df.loc[df[hue].astype(str) == str(h), x], errors="coerce").dropna().to_numpy(float)
            if len(sub) == 0:
                continue
            hatch = HATCHES[i % len(HATCHES)] if access.get("patterns") else None
            ax.hist(sub, bins=edges, density=density, alpha=0.28 if histtype == "stepfilled" else 0.9, color=palette[i % len(palette)], label=as_text(h), histtype=histtype, linewidth=1.0, edgecolor=palette[i % len(palette)], hatch=hatch)
            stats.append({"kind": "distribution", "chart": "histogram", "hue": h, "n": int(len(sub)), "min": float(np.min(sub)), "max": float(np.max(sub))})
        _hue_legend(ax, [Patch(facecolor=palette[i % len(palette)], edgecolor=palette[i % len(palette)], alpha=0.5, hatch=(HATCHES[i % len(HATCHES)] if access.get("patterns") else None)) for i in range(len(levels))], levels, _legend_title(details, panel), panel, cfg)
    else:
        ax.hist(xv, bins=edges, density=density, color=palette[0], edgecolor="white", linewidth=0.5, alpha=0.9)
        stats.append({"kind": "distribution", "chart": "histogram", "hue": None, "n": int(len(xv)), "min": float(np.min(xv)), "max": float(np.max(xv))})
    ylabel = "Density" if density else "Count"
    _apply_axis_contract(ax, details, panel, cfg, y_label_override=ylabel)
    return {"statistics": stats, "encodings": {"x": x, "hue": hue, "bins": edges, "density": density, "histtype": "overlay" if hue else "bar"}, "warnings": warnings, "significance": None}


def render_ecdf(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, hue = details.get("x"), details.get("hue")
    df = details["df"]; levels = list(details.get("hue_levels") or [])
    palette, pal_warn = _palette_for(panel, plan, max(1, len(levels)))
    stats: list[dict[str, Any]] = []; handles: list[Any] = []; labels: list[str] = []
    groups = [(h, df.loc[df[hue].astype(str) == str(h)]) for h in levels] if hue else [(None, df)]
    for i, (gname, sub) in enumerate(groups):
        vals = pd.to_numeric(sub[x], errors="coerce").dropna().to_numpy(float)
        if len(vals) == 0:
            continue
        vals = np.sort(vals)
        yv = np.arange(1, len(vals) + 1) / len(vals)
        color = palette[i % len(palette)] if hue else palette[0]
        ls = LINESTYLES[i % len(LINESTYLES)] if hue else "-"
        ax.step(vals, yv, where="post", color=color, lw=float(cfg.get("line_width", 1.0)), linestyle=ls, label=as_text(gname) if gname is not None else None)
        if gname is not None:
            handles.append(Line2D([0], [0], color=color, linestyle=ls, lw=float(cfg.get("line_width", 1.0))))
            labels.append(as_text(gname))
        stats.append({"kind": "distribution", "chart": "ecdf", "hue": gname, "n": int(len(vals)), "min": float(vals[0]), "max": float(vals[-1])})
    _apply_axis_contract(ax, details, panel, cfg, y_label_override="Empirical cumulative probability")
    if handles:
        _hue_legend(ax, handles, labels, _legend_title(details, panel), panel, cfg)
    return {"statistics": stats, "encodings": {"x": x, "hue": hue}, "warnings": pal_warn, "significance": None}


def render_violin(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, hue = details.get("x"), details.get("y"), details.get("hue")
    levels = list(details.get("levels") or []); hue_levels = list(details.get("hue_levels") or [])
    df = details["df"]; points = bool(panel.get("points", False)); alpha = float(details.get("alpha", 0.05))
    if not levels:
        levels = [str(v) for v in pd.unique(df[x].dropna())]
    n_hue = max(1, len(hue_levels)) if hue else 1
    width = float(panel.get("violin_width", 0.72 / max(1, n_hue))) if hue else float(panel.get("violin_width", 0.6))
    width = min(max(width, 0.15), 0.9)
    base = np.arange(len(levels), dtype=float)
    centers: dict[Any, np.ndarray] = {None: base}
    if hue:
        starts = -((n_hue - 1) / 2.0) * width
        centers = {h: base + starts + i * width for i, h in enumerate(hue_levels)}
    colors, warnings = _palette_for(panel, plan, max(1, n_hue))
    color_map = {h: colors[i % len(colors)] for i, h in enumerate(hue_levels)} if hue else {}
    stats: list[dict[str, Any]] = []; handles: list[Any] = []; handle_labels: list[str] = []
    for h in (hue_levels if hue else [None]):
        color = color_map.get(h, colors[0])
        for xi, level in enumerate(levels):
            sub = df.loc[df[x].astype(str) == str(level)]
            if h is not None:
                sub = sub.loc[sub[hue].astype(str) == str(h)]
            vals = pd.to_numeric(sub[y], errors="coerce").dropna().to_numpy(float)
            if len(vals) < 2:
                continue
            vp = ax.violinplot([vals], positions=[float(centers[h][xi])], widths=width * 0.95, showmeans=False, showmedians=True, showextrema=False)
            access = _accessibility(plan, figure, panel)
            hatch = HATCHES[list(hue_levels).index(h) % len(HATCHES)] if (hue and access.get("patterns")) else None
            for body in vp["bodies"]:
                body.set_facecolor(color); body.set_edgecolor("#263238"); body.set_alpha(float(panel.get("violin_alpha", 0.65))); body.set_linewidth(0.6)
                if hatch:
                    body.set_hatch(hatch)
            if "cmedians" in vp:
                vp["cmedians"].set_color("#263238"); vp["cmedians"].set_linewidth(1.0)
            if points:
                jit = _jitter(len(vals), width * 0.16, seed=DEFAULT_SEED + xi * 13 + len(vals))
                ax.scatter(np.full(len(vals), float(centers[h][xi])) + jit, vals, s=float(panel.get("point_size", 8)), color=color, edgecolors="none", alpha=0.45, zorder=3)
            stats.append({"kind": "descriptive", "chart": "violin", "x": level, "hue": h, "n": int(len(vals)), "median": float(np.median(vals)), "q1": float(np.percentile(vals, 25)), "q3": float(np.percentile(vals, 75)), "mean": float(np.mean(vals)), "sd": float(np.std(vals, ddof=1)) if len(vals) > 1 else None})
        if h is not None:
            handles.append(Patch(facecolor=color, edgecolor="#263238", linewidth=0.75, hatch=(HATCHES[list(hue_levels).index(h) % len(HATCHES)] if access.get("patterns") else None)))
            handle_labels.append(as_text(h))
    n_by_level = []
    for level in levels:
        sub = df.loc[df[x].astype(str) == str(level)]
        n_by_level.append(int(pd.to_numeric(sub[y], errors="coerce").notna().sum()))
    _add_category_ticks(ax, base, levels, bool(panel.get("show_n")) and not hue, n_by_level, cfg, rotation=panel.get("x_tick_rotation"))
    _apply_axis_contract(ax, details, panel, cfg)
    if hue:
        _hue_legend(ax, handles, handle_labels, _legend_title(details, panel), panel, cfg)
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "color_map": color_map, "show_points": points, "inner": "median"}, "warnings": warnings, "significance": None}


def render_corr_heatmap(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    variables = list(details.get("variables") or [])
    df = details["df"]
    method = str(panel.get("method") or (panel.get("data") or {}).get("method") or "pearson").lower()
    if method not in {"pearson", "spearman"}:
        raise FigureError(f"unsupported correlation method {method!r}")
    corr = df[variables].corr(method=method)
    cmap = str(panel.get("cmap") or "RdBu_r")
    im = ax.imshow(corr.to_numpy(dtype=float), cmap=cmap, vmin=-1, vmax=1, aspect="equal", interpolation="nearest")
    labels = [as_text((details.get("labels") or {}).get(v, {}).get("label") or v) for v in variables]
    ax.set_xticks(range(len(variables))); ax.set_yticks(range(len(variables)))
    ax.set_xticklabels(labels, rotation=float(panel.get("x_tick_rotation", 45)), ha="right" if float(panel.get("x_tick_rotation", 45)) else "center")
    ax.set_yticklabels(labels)
    if len(variables) > 10:
        ax.tick_params(labelsize=max(5, float(cfg.get("small_pt", 8)) * 0.8))
    if panel.get("show_values", True):
        for i in range(len(variables)):
            for j in range(len(variables)):
                val = float(corr.iloc[i, j])
                ax.text(j, i, f"{val:.2f}", ha="center", va="center", fontsize=max(5.0, float(cfg.get("small_pt", 8)) * 0.85), color="white" if abs(val) > 0.55 else "#263238")
    cbar = figure.colorbar(im, ax=ax, shrink=float(panel.get("colorbar_shrink", 0.82)), pad=0.03)
    cbar.set_label("Pearson r" if method == "pearson" else "Spearman ρ")
    ax.set_xlabel(panel.get("x_label") or "Variable")
    ax.set_ylabel(panel.get("y_label") or "Variable")
    stats = [{"kind": "correlation_matrix", "method": method, "variables": variables, "n": int(len(df)), "min": float(np.nanmin(corr.to_numpy())), "max": float(np.nanmax(corr.to_numpy()))}]
    warnings: list[str] = []
    if len(variables) > 8:
        warnings.append("more than eight variables in one correlation heatmap; labels may be crowded")
    return {"statistics": stats, "encodings": {"method": method, "variables": variables, "color_scale": [-1, 1], "show_values": bool(panel.get("show_values", True))}, "warnings": warnings, "significance": None, "correlation_matrix": corr.to_dict()}


def render_heatmap_general(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    xvar, yvar, zvar = details["x"], details["y"], details["z"]
    df = details["df"]
    table = df.pivot_table(index=yvar, columns=xvar, values=zvar, aggfunc=panel.get("aggfunc", "mean"))
    vals = table.to_numpy(dtype=float)
    cmap = str(panel.get("cmap") or "viridis")
    vmin = panel.get("color_limits", {}).get("min") if isinstance(panel.get("color_limits"), Mapping) else None
    vmax = panel.get("color_limits", {}).get("max") if isinstance(panel.get("color_limits"), Mapping) else None
    im = ax.imshow(vals, cmap=cmap, aspect="auto", vmin=float(vmin) if vmin is not None else None, vmax=float(vmax) if vmax is not None else None, interpolation="nearest")
    ax.set_xticks(range(len(table.columns))); ax.set_yticks(range(len(table.index)))
    ax.set_xticklabels([as_text(c) for c in table.columns], rotation=float(panel.get("x_tick_rotation", 45)), ha="right")
    ax.set_yticklabels([as_text(i) for i in table.index])
    if panel.get("show_values", False):
        for i in range(vals.shape[0]):
            for j in range(vals.shape[1]):
                if np.isfinite(vals[i, j]):
                    ax.text(j, i, fmt_num(vals[i, j], 3), ha="center", va="center", fontsize=max(5, float(cfg.get("small_pt", 8)) * 0.8), color="white" if vals[i, j] > (np.nanmax(vals) + np.nanmin(vals)) / 2 else "#263238")
    cbar = figure.colorbar(im, ax=ax, shrink=float(panel.get("colorbar_shrink", 0.82)), pad=0.03)
    cbar.set_label(_axis_label(details, "z", panel, zvar) if isinstance(details.get("z_info"), Mapping) else _axis_label({"x_info": None}, "y", panel, zvar))
    ax.set_xlabel(_axis_label(details, "x", panel, xvar)); ax.set_ylabel(_axis_label(details, "y", panel, yvar))
    return {"statistics": [{"kind": "heatmap", "x": xvar, "y": yvar, "z": zvar, "n": int(len(df)), "cells": int(vals.size)}], "encodings": {"x": xvar, "y": yvar, "z": zvar, "color_scale": [float(np.nanmin(vals)), float(np.nanmax(vals))]}, "warnings": [], "significance": None}


def render_stacked_bar(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, hue = details.get("x"), details.get("y"), details.get("hue")
    if not hue or not y:
        raise FigureError("stacked_bar needs data.x, data.y and data.hue")
    levels = list(details.get("levels") or []); hue_levels = list(details.get("hue_levels") or [])
    df = details["df"]
    summary = str(panel.get("summary") or "sum").lower()
    normalize = bool(panel.get("normalize", False))
    pivot = df.groupby([x, hue], observed=True)[y].agg("sum" if summary == "sum" else ("mean" if summary == "mean" else "count")).unstack(fill_value=0)
    # reindex consistent with plan/order
    pivot = pivot.reindex(index=[v for v in levels if v in pivot.index], columns=[h for h in hue_levels if h in pivot.columns]).fillna(0)
    if normalize:
        totals = pivot.sum(axis=1).replace(0, np.nan)
        plot_vals = pivot.div(totals, axis=0).fillna(0) * 100.0
    else:
        plot_vals = pivot
    palette, warnings = _palette_for(panel, plan, max(1, len(hue_levels)))
    color_map = {h: palette[i % len(palette)] for i, h in enumerate(hue_levels)}
    access = _accessibility(plan, figure, panel)
    xpos = np.arange(len(plot_vals.index), dtype=float); width = float(panel.get("bar_width", 0.72))
    bottoms = np.zeros(len(xpos))
    handles: list[Any] = []
    stats: list[dict[str, Any]] = []
    for i, h in enumerate(plot_vals.columns):
        vals = plot_vals[h].to_numpy(float)
        hatch = HATCHES[i % len(HATCHES)] if access.get("patterns") else None
        ax.bar(xpos, vals, bottom=bottoms, width=width, color=color_map[h], edgecolor="#263238", linewidth=0.45, hatch=hatch, label=as_text(h))
        bottoms += vals
        handles.append(Patch(facecolor=color_map[h], edgecolor="#263238", linewidth=0.45, hatch=hatch))
        for xl, v in zip(plot_vals.index, vals):
            stats.append({"kind": "composition", "chart": "stacked_bar", "x": as_text(xl), "hue": as_text(h), "value": float(v), "normalized": normalize})
    _add_category_ticks(ax, xpos, [as_text(v) for v in plot_vals.index], False, None, cfg, rotation=panel.get("x_tick_rotation"))
    ylabel = "Percentage (%)" if normalize else _axis_label(details, "y", panel, as_text(y))
    if normalize:
        ax.set_ylim(0, 100)
    _apply_axis_contract(ax, details, panel, cfg, y_label_override=ylabel)
    _hue_legend(ax, handles, [as_text(h) for h in plot_vals.columns], _legend_title(details, panel), panel, cfg)
    return {"statistics": stats, "encodings": {"x": x, "y": y, "hue": hue, "normalize": normalize, "summary": summary, "color_map": color_map}, "warnings": warnings, "significance": None}


def _effective_theme(theme_value: Any, plan: Mapping[str, Any], figspec: Mapping[str, Any]) -> dict[str, Any]:
    name = "report"
    if isinstance(theme_value, Mapping):
        name = str(theme_value.get("name") or "report")
        cfg = dict(THEMES.get(name, THEMES["report"]))
        cfg.update({k: v for k, v in theme_value.items() if k != "name"})
    else:
        name = str(theme_value or "report")
        cfg = dict(THEMES.get(name, THEMES["report"]))
    for src in (plan.get("style") or {}, figspec.get("style") or {}):
        if isinstance(src, Mapping):
            cfg.update({k: v for k, v in src.items() if k in cfg or k in {"dpi", "title_in_figure"}})
    for src in (plan, figspec):
        for k in ("base_pt", "small_pt", "label_pt", "title_pt", "legend_pt", "panel_pt", "line_width", "spine_width", "tick_width", "tick_length", "grid", "dpi", "title_in_figure", "font"):
            if k in src:
                cfg[k] = src[k]
    return cfg


def _merge_panel_labels(figspec: Mapping[str, Any], panels: Sequence[Mapping[str, Any]]) -> list[str]:
    n = len(panels)
    labels: list[str] = []
    supplied = figspec.get("panel_labels")
    if isinstance(supplied, str):
        supplied = [x.strip() for x in supplied.split(",") if x.strip()]
    for i, p in enumerate(panels):
        if p.get("label"):
            labels.append(as_text(p.get("label")))
        elif isinstance(supplied, (list, tuple)) and i < len(supplied):
            labels.append(as_text(supplied[i]))
        elif n > 1 or figspec.get("label_panels"):
            labels.append(chr(65 + i) if i < 26 else str(i + 1))
        else:
            labels.append("")
    return labels


def _draw_panel_label(ax, label: str, cfg: Mapping[str, Any]) -> None:
    if label:
        ax.text(-0.14, 1.06, label, transform=ax.transAxes, ha="left", va="top", fontsize=float(cfg.get("panel_pt", 10)), fontweight="bold", color="#263238", clip_on=False)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_reproducibility(out_dir: Path, plan: Mapping[str, Any], raw: pd.DataFrame, case_data: Any, case_path: Path, include_code: bool = True) -> list[str]:
    code_paths: list[str] = []
    if not include_code:
        return code_paths
    code_dir = out_dir / "code"
    code_dir.mkdir(parents=True, exist_ok=True)
    # The source snapshot makes the output self-contained even if the original input is SQLite/JSON.
    snapshot_path = out_dir / "source_snapshot.csv"
    raw.to_csv(snapshot_path, index=False, encoding="utf-8")
    # Case snapshot (contract/case id) and portable plan.
    sc.jdump(case_data if case_data is not None else {}, out_dir / "case_snapshot.json")
    portable = {k: v for k, v in plan.items() if not str(k).startswith("_")}
    portable["source"] = {"path": "../source_snapshot.csv"}
    portable["include_code"] = False
    sc.jdump(portable, code_dir / "figure_plan_portable.json")
    # Copy engine libraries (the actual plotting/stat code).
    for src, name in ((Path(__file__).resolve(), "figure_forge.py"), (Path(sc.__file__).resolve(), "stat_core.py")):
        try:
            shutil.copyfile(src, code_dir / name)
            code_paths.append((code_dir / name).relative_to(out_dir).as_posix())
        except Exception:
            pass
    # A tiny launcher; paths are resolved relative to this file.
    launcher = '''#!/usr/bin/env python3
"""Re-run this figure from the bundled code + source/data snapshots."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
cmd = [
    sys.executable, str(HERE / "figure_forge.py"), "run",
    "--case", str(OUT / "case_snapshot.json"),
    "--plan", str(HERE / "figure_plan_portable.json"),
    "--out", str(OUT / "reproduced"),
    "--work", str(OUT / "reproduced_work"),
]
raise SystemExit(subprocess.call(cmd))
'''
    _write_text(code_dir / "reproduce.py", launcher)
    _write_text(code_dir / "README.md", "# Reproduction code\n\nRun `python3 reproduce.py` from this directory. It uses `figure_forge.py`, `stat_core.py`, the portable plan and the source snapshot to regenerate the figures under `../reproduced`.\n")
    code_paths.append("code/reproduce.py")
    code_paths.append("code/figure_plan_portable.json")
    return code_paths


def export_figure_data(fig_result: Mapping[str, Any], runtimes: Sequence[Mapping[str, Any]], plan: Mapping[str, Any], out_dir: Path) -> str:
    """Write a long table containing the actual values/statistics behind every visual mark."""
    rows: list[dict[str, Any]] = []
    helper = {
        "bar": _bar_series,
    }
    for rt in runtimes:
        details = rt.get("details") or {}
        panel = rt.get("panel") or {}
        out = rt.get("out") or {}
        chart = as_text(details.get("chart") or panel.get("chart"))
        df = details.get("df")
        pid = details.get("id") or rt.get("label") or ""
        if not isinstance(df, pd.DataFrame) or len(df) == 0:
            continue
        x, y, hue, size, ident = details.get("x"), details.get("y"), details.get("hue"), details.get("size"), details.get("id")
        colors = (out.get("encodings") or {}).get("color_map") or {}
        def raw(b: dict[str, Any], role: str = "raw", **extra: Any) -> None:
            rows.append({"panel_id": pid, "chart": chart, "row_id": as_text(b.get("row_id")), "x": as_text(b.get("x")), "y": b.get("y"), "hue": as_text(b.get("hue")), "id": as_text(b.get("id")), "size": b.get("size"), "role": role, "statistic": extra.get("statistic"), "error": extra.get("error"), "n": extra.get("n"), "error_definition": extra.get("error_definition"), "color": extra.get("color") or colors.get(as_text(b.get("hue")), "")})
        if chart == "bar":
            try:
                bars, levels, cmap = helper["bar"](details, panel, _effective_theme(panel.get("theme", plan.get("theme", "report")), plan, {}), plan)
            except Exception:
                bars, levels, cmap = [], [], {}
            for b in bars:
                sub = df.loc[df[x].astype(str) == str(b["x"])]
                if hue and b["hue"] is not None:
                    sub = sub.loc[sub[hue].astype(str) == str(b["hue"])]
                if y:
                    for _, r in sub.iterrows():
                        raw({"row_id": r.get("_row_id"), "x": b["x"], "y": pd.to_numeric(pd.Series([r[y]]), errors="coerce").iloc[0], "hue": b["hue"], "color": b["color"]}, color=b["color"])
                rows.append({"panel_id": pid, "chart": chart, "row_id": None, "x": as_text(b["x"]), "y": None, "hue": as_text(b["hue"]) if b["hue"] is not None else "", "id": "", "size": None, "role": "summary", "statistic": b["height"], "error": b.get("error"), "n": b.get("n"), "error_definition": (details.get("error") or {}).get("type"), "color": b["color"]})
        elif chart in {"box", "violin", "histogram", "ecdf"}:
            for _, r in df.iterrows():
                raw({"row_id": r.get("_row_id"), "x": r.get(x) if x else None, "y": r.get(y) if y else None, "hue": r.get(hue) if hue else None, "color": colors.get(as_text(r.get(hue)), "") if hue else ""})
            for s in out.get("statistics") or []:
                if s.get("kind") == "descriptive":
                    rows.append({"panel_id": pid, "chart": chart, "row_id": None, "x": as_text(s.get("x")), "y": None, "hue": as_text(s.get("hue")) if s.get("hue") is not None else "", "id": "", "size": None, "role": "summary", "statistic": s.get("median"), "error": s.get("iqr"), "n": s.get("n"), "error_definition": "median and IQR", "color": colors.get(as_text(s.get("hue")), "") if s.get("hue") is not None else ""})
        elif chart == "scatter":
            for _, r in df.iterrows():
                raw({"row_id": r.get("_row_id"), "x": r.get(x), "y": r.get(y), "hue": r.get(hue) if hue else None, "size": r.get(size) if size else None, "color": colors.get(as_text(r.get(hue)), "") if hue and not details.get("hue_continuous") else ""})
        elif chart == "line":
            for _, r in df.iterrows():
                raw({"row_id": r.get("_row_id"), "x": r.get(x), "y": r.get(y), "hue": r.get(hue) if hue else None, "color": colors.get(as_text(r.get(hue)), "") if hue else ""})
            groups = [(h, df.loc[df[hue].astype(str) == str(h)]) for h in (details.get("hue_levels") or [])] if hue else [(None, df)]
            for gname, sub in groups:
                for xv, gg in sub.groupby(x, sort=True):
                    st = _stats_for_group(gg[y], "mean", details.get("error"), float(details.get("alpha", 0.05)))
                    rows.append({"panel_id": pid, "chart": chart, "row_id": None, "x": as_text(xv), "y": None, "hue": as_text(gname) if gname is not None else "", "id": "", "size": None, "role": "summary", "statistic": st.get("mean"), "error": st.get("error"), "n": st.get("n"), "error_definition": st.get("error_definition"), "color": colors.get(as_text(gname), "") if gname is not None else ""})
        elif chart == "corr_heatmap":
            matrix = out.get("correlation_matrix") or {}
            for v1, row in matrix.items():
                for v2, val in (row or {}).items():
                    rows.append({"panel_id": pid, "chart": chart, "row_id": None, "x": as_text(v1), "y": as_text(v2), "hue": "", "id": "", "size": None, "role": "correlation", "statistic": val, "error": None, "n": details.get("n_used"), "error_definition": "", "color": ""})
        elif chart == "heatmap":
            for _, r in df.iterrows():
                rows.append({"panel_id": pid, "chart": chart, "row_id": as_text(r.get("_row_id")), "x": as_text(r.get(details.get("x"))), "y": as_text(r.get(details.get("y"))), "hue": "", "id": "", "size": None, "role": "cell", "statistic": r.get(details.get("z")), "error": None, "n": details.get("n_used"), "error_definition": "", "color": ""})
        elif chart == "stacked_bar":
            for s in out.get("statistics") or []:
                rows.append({"panel_id": pid, "chart": chart, "row_id": None, "x": as_text(s.get("x")), "y": as_text(s.get("hue")), "hue": "", "id": "", "size": None, "role": "stack", "statistic": s.get("value"), "error": None, "n": None, "error_definition": "", "color": ""})
        elif chart == "paired":
            for _, r in df.iterrows():
                raw({"row_id": r.get("_row_id"), "x": r.get(x), "y": r.get(y), "id": r.get(ident) if ident else None, "color": ""})
    columns = ["panel_id", "chart", "row_id", "x", "y", "hue", "id", "size", "role", "statistic", "error", "n", "error_definition", "color"]
    path = out_dir / "figure_data" / f"{safe_name(fig_result.get('id'), 'figure')}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=columns).to_csv(path, index=False, encoding="utf-8")
    return path.relative_to(out_dir).as_posix()


def write_figure_map(fig_result: Mapping[str, Any], out_dir: Path) -> str:
    path = out_dir / "figure_map" / f"{safe_name(fig_result.get('id'), 'figure')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    sc.jdump(fig_result, path)
    return path.relative_to(out_dir).as_posix()


def _save_formats(fig, out_dir: Path, base: str, formats: Sequence[str], dpi: int, figspec: Mapping[str, Any], title: str) -> tuple[dict[str, str], list[str]]:
    files: dict[str, str] = {}
    errors: list[str] = []
    base_safe = safe_name(base, "figure")
    # raster conversion targets; keep first occurrence
    seen: set[str] = set()
    formats = [str(f).lower() for f in formats]
    formats = [f for f in formats if not (f in seen or seen.add(f))]
    for fmt in formats:
        fmt = {"jpeg": "jpg", "tif": "tif", "tiff": "tiff", "pdf": "pdf", "svg": "svg", "png": "png"}.get(fmt, fmt)
        if fmt not in {"svg", "pdf", "png", "tif", "tiff", "jpg"}:
            errors.append(f"{fmt}: unsupported export format; supported: svg, pdf, png, tif/tiff, jpg")
            continue
        target = out_dir / "figures" / f"{base_safe}.{fmt}"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if fmt in {"tif", "tiff", "jpg"}:
                if not PIL_AVAILABLE:
                    raise FigureError(f"export format {fmt} requires Pillow")
                tmp = target.with_suffix(".fftmp.png")
                try:
                    fig.savefig(tmp, format="png", dpi=dpi, facecolor="white", bbox_inches=None)
                    img = Image.open(tmp)
                    try:
                        img = img.convert("RGB")
                        if fmt in {"tif", "tiff"}:
                            img.save(target, format="TIFF", dpi=(dpi, dpi), compression="tiff_lzw")
                        else:
                            img.save(target, format="JPEG", quality=int(figspec.get("jpeg_quality", 95)), dpi=(dpi, dpi))
                    finally:
                        img.close()
                finally:
                    tmp.unlink(missing_ok=True)
            else:
                if fmt == "svg":
                    metadata = {"Title": title, "Creator": "Figure Forge", "Date": None}
                elif fmt == "pdf":
                    metadata = {"Title": title, "Creator": "Figure Forge", "CreationDate": None, "ModDate": None}
                else:
                    metadata = None
                try:
                    if metadata is not None:
                        fig.savefig(target, format=fmt, dpi=dpi, facecolor="white", bbox_inches=None, metadata=metadata)
                    else:
                        fig.savefig(target, format=fmt, dpi=dpi, facecolor="white", bbox_inches=None)
                except TypeError:
                    fig.savefig(target, format=fmt, dpi=dpi, facecolor="white", bbox_inches=None)
            files[fmt] = target.relative_to(out_dir).as_posix()
        except Exception as exc:
            errors.append(f"{fmt}: {exc}")
    return files, errors


def render_figure(figspec: Mapping[str, Any], index: int, plan: Mapping[str, Any], df: pd.DataFrame, case_data: Any, source_meta: Mapping[str, Any], out_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fig_id = as_text(figspec.get("id") or f"Figure{index + 1}")
    panel_specs: list[Mapping[str, Any]] = []
    if isinstance(figspec.get("panels"), list) and figspec["panels"]:
        panel_specs = [dict(p) for p in figspec["panels"] if isinstance(p, Mapping)]
    elif isinstance(figspec.get("chart"), str):
        p = {k: v for k, v in figspec.items() if k not in {"panels", "caption", "size", "export", "layout", "theme", "title", "id", "filename", "panel_labels"}}
        p["chart"] = figspec["chart"]
        p.setdefault("id", "A")
        panel_specs = [p]
    if not panel_specs:
        raise FigureError("figure has no panels or chart specification")
    layout = figspec.get("layout") if isinstance(figspec.get("layout"), Mapping) else {}
    n = len(panel_specs)
    cols = int(layout.get("cols") or (1 if n == 1 else min(3, math.ceil(math.sqrt(n)))))
    rows = int(layout.get("rows") or math.ceil(n / max(1, cols)))
    if rows * cols < n:
        raise FigureError(f"layout {rows}x{cols} has fewer cells than {n} panels")
    theme_value = figspec.get("theme") if figspec.get("theme") is not None else plan.get("theme", "report")
    cfg = _effective_theme(theme_value, plan, figspec)
    title = as_text(figspec.get("title") or "")
    all_columns = " ".join(str(c) for c in df.columns)
    need_cjk = _contains_cjk(json.dumps(figspec, ensure_ascii=False) + " " + title + " " + all_columns)
    font, font_warnings = pick_font(plan, cfg, need_cjk)
    export_cfg = figspec.get("export") if isinstance(figspec.get("export"), Mapping) else (plan.get("export") if isinstance(plan.get("export"), Mapping) else {})
    formats = export_cfg.get("formats") or ["svg", "pdf", "png"]
    if isinstance(formats, str):
        formats = [formats]
    formats = [str(f).lower() for f in formats]
    dpi = int(export_cfg.get("dpi") or figspec.get("dpi") or cfg.get("dpi", 300))
    svg_text_as_path = bool(export_cfg.get("svg_text_as_path", True))
    configure_matplotlib(cfg, font, svg_text_as_path=svg_text_as_path)
    size_cfg = figspec.get("size") if isinstance(figspec.get("size"), Mapping) else (plan.get("size") if isinstance(plan.get("size"), Mapping) else {})
    width_mm = float(size_cfg.get("width_mm") or export_cfg.get("width_mm") or cfg.get("width_mm", 160))
    height_mm = float(size_cfg.get("height_mm") or export_cfg.get("height_mm") or cfg.get("height_mm", 110))
    if n > 1 and not (size_cfg.get("height_mm") or export_cfg.get("height_mm")):
        height_mm = height_mm * max(1, rows)
    fig, axes = plt.subplots(rows, cols, figsize=(width_mm / 25.4, height_mm / 25.4), squeeze=False, constrained_layout=True, sharex=bool(layout.get("share_x", False)), sharey=bool(layout.get("share_y", False)))
    fig._ff_spec = figspec
    flat = list(axes.flatten())
    for ax in flat[n:]:
        ax.set_visible(False)
    panel_labels = _merge_panel_labels(figspec, panel_specs)
    runtimes: list[dict[str, Any]] = []
    for i, panel in enumerate(panel_specs):
        ax = flat[i]
        label = panel_labels[i] if i < len(panel_labels) else ""
        panel_id = as_text(panel.get("id") or label or f"P{i + 1}")
        details: dict[str, Any] = {}
        out: dict[str, Any] = {}
        error = None
        try:
            details = prepare_panel(panel, df, plan, case_data, figspec)
            details["id"] = panel_id
            _apply_axes_style(ax, cfg, str(details.get("chart") or panel.get("chart")))
            chart = str(details.get("chart"))
            renderer = {
                "bar": render_bar, "box": render_box, "violin": render_violin,
                "scatter": render_scatter, "line": render_line, "histogram": render_histogram,
                "ecdf": render_ecdf, "corr_heatmap": render_corr_heatmap,
                "heatmap": render_heatmap_general, "stacked_bar": render_stacked_bar,
                "paired": render_paired,
            }.get(chart)
            if renderer is None:
                raise FigureError(f"unsupported chart type {chart!r}")
            out = renderer(ax, details, panel, plan, cfg, fig)
            _draw_panel_label(ax, label, cfg)
        except Exception as exc:
            error = str(exc)
            ax.clear(); ax.set_axis_off()
            ax.text(0.5, 0.5, f"Panel unavailable\n{as_text(exc)[:180]}", ha="center", va="center", transform=ax.transAxes, fontsize=float(cfg.get("small_pt", 8)), color="#B71C1C", wrap=True)
            _draw_panel_label(ax, label, cfg)
            if not details:
                details = {"id": panel_id, "chart": as_text(panel.get("chart") or "unknown"), "n_used": 0, "n_excluded": None, "error": error, "levels": [], "variables": []}
            out = {"statistics": [], "encodings": {}, "warnings": [], "significance": None}
        # axis labels, units and visible annotation channels (for QA)
        chart_name = as_text(panel.get("chart") or "")
        x_label = _axis_label(details, "x", panel, as_text(details.get("x"))) if details.get("x") else ""
        if chart_name in {"corr_heatmap"}:
            x_label = "Variable"
        y_label = _axis_label(details, "y", panel, as_text(details.get("y"))) if details.get("y") else ""
        if chart_name == "bar" and not details.get("y"):
            y_label = "Count" if (details.get("summary") == "count") else "Value"
        elif chart_name == "histogram":
            y_label = "Density" if panel.get("density") else "Count"
        elif chart_name == "ecdf":
            y_label = "Empirical cumulative probability"
        elif chart_name == "corr_heatmap":
            y_label = "Variable"
        elif chart_name == "stacked_bar" and panel.get("normalize"):
            y_label = "Percentage (%)"
        labels_meta = {
            "x": x_label,
            "y": y_label,
            "legend": _legend_title(details, panel) if details.get("hue") else "",
        }
        unit_status: list[dict[str, Any]] = []
        unit_warnings: list[str] = []
        def _unit_check(axis: str, info: Mapping[str, Any] | None) -> None:
            if not isinstance(info, Mapping):
                return
            if not info.get("unit_specified"):
                unit_warnings.append(f"{axis}: no unit/dimensionless declaration provided for {info.get('label') or 'variable'}")
            unit_status.append({"axis": axis, "label": info.get("label"), "unit": info.get("unit"), "unit_specified": bool(info.get("unit_specified"))})
        if chart_name in {"scatter", "line", "histogram", "ecdf"}:
            _unit_check("x", details.get("x_info"))
        if chart_name in {"box", "violin", "scatter", "line", "stacked_bar"}:
            _unit_check("y", details.get("y_info"))
        if chart_name == "bar" and details.get("y_info") and (panel.get("summary") or "mean") != "count":
            _unit_check("y", details.get("y_info"))
        has_legend = bool(details.get("hue") and not (chart_name == "scatter" and details.get("hue_continuous")) and panel.get("legend") is not False)
        has_colorbar = bool(chart_name in {"corr_heatmap", "heatmap"} or (chart_name == "scatter" and details.get("hue_continuous")))
        panel_result = {
            "id": panel_id, "label": label, "chart": as_text(panel.get("chart") or "unknown"),
            "question": panel.get("question"),
            "status": "failed" if error else "completed",
            "data_variables": {k: details.get(k) for k in ("x", "y", "hue", "size", "id", "variables") if details.get(k) is not None},
            "n_used": details.get("n_used"), "n_excluded": details.get("n_excluded"),
            "encodings": out.get("encodings"), "statistics": out.get("statistics"),
            "warnings": list(out.get("warnings") or []), "significance": out.get("significance"),
            "labels": labels_meta, "units": unit_status, "unit_warnings": unit_warnings,
            "has_legend": has_legend, "has_colorbar": has_colorbar,
            "error": error,
        }
        if error:
            panel_result["warnings"].append(error)
        runtimes.append({"panel": panel, "details": details, "out": out, "error": error, "label": label, "panel_result": panel_result, "ax": ax})
    if title and figspec.get("show_title", cfg.get("title_in_figure", True)):
        fig.suptitle(title, fontsize=float(cfg.get("title_pt", 10)), fontweight="bold", color="#263238")
    caption_title, caption_text, caption_auto = build_caption(figspec, runtimes, source_meta, plan.get("_audit") or {}, panel_labels)
    status = "partial" if any(r["error"] for r in runtimes) else "completed"
    files: dict[str, str] = {}
    save_error = None
    save_errors: list[str] = []
    try:
        files, save_errors = _save_formats(fig, out_dir, as_text(figspec.get("filename") or fig_id), formats, dpi, figspec, caption_title or title or fig_id)
        if save_errors:
            save_error = "; ".join(save_errors)
            status = "partial" if files else "failed"
    except Exception as exc:
        save_error = str(exc)
        status = "failed" if all(r["error"] for r in runtimes) else "partial"
    plt.close(fig)
    figure_result = {
        "id": fig_id, "title": caption_title, "status": status,
        "chart_type": runtimes[0]["details"].get("chart") if len(runtimes) == 1 and runtimes[0].get("details") else "multi-panel",
        "panels": [r["panel_result"] for r in runtimes],
        "caption": caption_text, "caption_title": caption_title, "caption_auto": caption_auto,
        "formats": [f for f in files], "requested_formats": formats,
        "files": files, "dpi": dpi, "dimensions_mm": {"width": width_mm, "height": height_mm},
        "svg_text_as_path": svg_text_as_path,
        "theme": theme_value if not isinstance(theme_value, Mapping) else theme_value.get("name", "custom"),
        "font": font, "font_warnings": font_warnings, "layout": {"rows": rows, "cols": cols},
        "panel_labels": panel_labels,
        "source": {"label": source_meta.get("path") or source_meta.get("table") or source_meta.get("kind"), "metadata": source_meta},
        "chart_selection": as_text(figspec.get("rationale") or figspec.get("question") or ""),
        "save_error": save_error,
        "warnings": list(font_warnings) + ([] if not save_error else [save_error]),
        "data_file": None, "map_file": None, "code_file": None,
    }
    figure_result["accessibility"] = _figure_accessibility(plan, figspec, runtimes)
    # expose DataFrame runtimes to the caller for data-table export
    for rt in runtimes:
        rt["figure"] = figure_result
    return figure_result, runtimes


# ---------------------------------------------------------------------------
# Accessibility / colour-vision checks
# ---------------------------------------------------------------------------


def _hex_rgb(color: str) -> tuple[float, float, float]:
    r, g, b = to_rgb(str(color))
    return float(r), float(g), float(b)


def _srgb_to_linear(value: float) -> float:
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return 12.92 * value if value <= 0.0031308 else 1.055 * (value ** (1 / 2.4)) - 0.055


def _relative_luminance(color: str) -> float:
    r, g, b = [_srgb_to_linear(v) for v in _hex_rgb(color)]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _rgb_to_lab(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = rgb
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x / 0.95047), f(y / 1.0), f(z / 1.08883)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


CVD_MATRICES = {
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def _cvd_linear(color: str, kind: str) -> tuple[float, float, float]:
    r, g, b = [_srgb_to_linear(v) for v in _hex_rgb(color)]
    m = CVD_MATRICES[kind]
    return tuple(max(0.0, min(1.0, m[i][0] * r + m[i][1] * g + m[i][2] * b)) for i in range(3))  # type: ignore


def _delta_e(lab1: Sequence[float], lab2: Sequence[float]) -> float:
    return float(math.sqrt(sum((a - b) ** 2 for a, b in zip(lab1, lab2))))


def _figure_accessibility(plan: Mapping[str, Any], figspec: Mapping[str, Any], runtimes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    colors: dict[str, str] = {}
    markers = False
    hatches = False
    legend = False
    colorbar = False
    for rt in runtimes:
        details = rt.get("details") or {}
        panel = rt.get("panel") or {}
        enc = (rt.get("out") or {}).get("encodings") or {}
        for k, v in (enc.get("color_map") or {}).items():
            colors[as_text(k)] = str(v)
        if enc.get("marker_map") or enc.get("markers"):
            markers = True
        if details.get("hue") and not details.get("hue_continuous"):
            acc = _accessibility(plan, figspec, panel)
            chart = as_text(details.get("chart"))
            if acc.get("patterns") and chart in {"bar", "box", "violin", "histogram", "stacked_bar"}:
                hatches = True
            if panel.get("legend") is not False:
                legend = True
    unique_colors = list(dict.fromkeys(colors.values()))
    result: dict[str, Any] = {
        "categorical_colors": {k: _clean_hex(v) for k, v in colors.items()},
        "n_categories": len(unique_colors),
        "redundant_encoding": {"markers_or_shapes": markers, "hatches_or_patterns": hatches},
        "legend": legend,
        "checks": [],
    }
    if len(unique_colors) >= 2:
        lum = [_relative_luminance(c) for c in unique_colors]
        gray_pairs = [abs(a - b) for i, a in enumerate(lum) for b in lum[i + 1:]]
        min_gray = min(gray_pairs) if gray_pairs else None
        cvds: dict[str, float] = {}
        for kind in CVD_MATRICES:
            labs = [_rgb_to_lab(_cvd_linear(c, kind)) for c in unique_colors]
            ds = [_delta_e(a, b) for i, a in enumerate(labs) for b in labs[i + 1:]]
            cvds[kind] = float(min(ds)) if ds else None
        min_cvd = min(v for v in cvds.values() if v is not None) if any(v is not None for v in cvds.values()) else None
        redundant = bool(markers or hatches)
        pass_gray = bool(redundant or (min_gray is not None and min_gray >= 0.05))
        pass_cvd = bool(redundant or (min_cvd is not None and min_cvd >= 10.0))
        result.update({
            "min_grayscale_luminance_difference": min_gray,
            "min_simulated_cvd_deltaE": min_cvd,
            "simulated_cvd_min_deltaE_by_type": cvds,
        })
        result["checks"].append({"id": "grayscale_redundancy", "passed": pass_gray, "detail": f"min luminance difference={min_gray}; redundant={redundant}"})
        result["checks"].append({"id": "colorvision_redundancy", "passed": pass_cvd, "detail": f"min simulated CVD ΔE={min_cvd}; redundant={redundant}"})
    return result


def _group_n_summary(stats: Sequence[Mapping[str, Any]], n_key: str = "n") -> str:
    pairs = []
    for s in stats:
        if s.get("kind") == "descriptive" and s.get("hue") is None:
            pairs.append((as_text(s.get("x")), s.get(n_key)))
    if not pairs:
        return ""
    return ", ".join(f"{k} n={v}" for k, v in pairs)


def _p_text(p: Any) -> str:
    s = _format_p(p)
    return f"p{s}" if s.startswith("<") or s.startswith(">") else f"p={s}"


def _caption_panel(details: Mapping[str, Any], panel: Mapping[str, Any], out: Mapping[str, Any], prefix: str = "") -> str:
    chart = as_text(details.get("chart"))
    xlab = _axis_label(details, "x", panel, as_text(details.get("x")))
    ylab = _axis_label(details, "y", panel, as_text(details.get("y")))
    hlab = _legend_title(details, panel) if details.get("hue") else ""
    stats = out.get("statistics") or []
    sig = out.get("significance") or {}
    error = details.get("error")
    points = bool(panel.get("points", False))
    bits: list[str] = []
    if chart == "box":
        bits.append(f"Box plots show {ylab} by {xlab}; boxes mark the median and interquartile range (IQR), whiskers extend to 1.5×IQR" + (", and individual observations are overlaid" if points else "; individual points beyond the whiskers are shown as outliers" if not points else "") + ".")
        ns = _group_n_summary(stats)
        if ns:
            bits.append(f"Group sample sizes: {ns}.")
    elif chart == "bar":
        summary = as_text(details.get("summary") or "mean")
        bits.append(f"Bars show the {summary} of {ylab} by {xlab}" + (f", grouped by {hlab}" if details.get("hue") else "") + ".")
        if error:
            bits.append(f"Error bars show the {_error_label(error)}.")
        bits.append("The value axis starts at zero.")
        if points:
            bits.append("Individual observations are overlaid.")
        ns = _group_n_summary(stats)
        if ns:
            bits.append(f"Group sample sizes: {ns}.")
    elif chart == "violin":
        bits.append(f"Violin plots show the distribution of {ylab} by {xlab}; horizontal marks indicate medians" + (" and individual observations are overlaid" if points else "") + ".")
        ns = _group_n_summary(stats); bits.append(f"Group sample sizes: {ns}." if ns else "")
    elif chart == "scatter":
        bits.append(f"Scatter plot of {ylab} against {xlab}; each point is one observation.")
        if details.get("hue"):
            bits.append(f"Colour and marker shape encode {hlab}.")
        if details.get("size"):
            bits.append(f"Marker area encodes {as_text(details.get('size'))}.")
        if panel.get("identity"):
            bits.append("The dashed diagonal is y=x.")
    elif chart == "line":
        bits.append(f"Lines connect the mean {ylab} at each {xlab}" + (f" by {hlab}" if details.get("hue") else "") + ".")
        if error:
            bits.append(f"Error bars show the {_error_label(error)}.")
        ns = [s for s in stats if s.get("kind") == "series"]
        if ns:
            bits.append("Series sample sizes: " + ", ".join(f"{s.get('hue') or 'all'} n={s.get('n')}" for s in ns) + ".")
    elif chart == "histogram":
        bits.append(f"Histograms show the distribution of {xlab}" + (f" by {hlab}" if details.get("hue") else "") + ".")
        bits.append("The y-axis shows density." if panel.get("density") else "The y-axis shows counts.")
        bits.append("All series use shared bin edges.")
    elif chart == "ecdf":
        bits.append(f"Empirical cumulative distribution functions of {xlab}" + (f" by {hlab}" if details.get("hue") else "") + ".")
    elif chart == "corr_heatmap":
        method = as_text((out.get("encodings") or {}).get("method") or "pearson")
        method_label = "Pearson" if method.lower() == "pearson" else "Spearman"
        vars_ = ", ".join(as_text(v) for v in (details.get("variables") or []))
        bits.append(f"Heatmap of {method_label} correlations among {vars_}; the colour scale runs from −1 to 1.")
        bits.append("Cells are annotated with correlation coefficients.")
        bits.append(f"Complete-case n={details.get('n_used')}.")
    elif chart == "heatmap":
        bits.append(f"Heatmap of {as_text(details.get('z'))} by {as_text(details.get('x'))} and {as_text(details.get('y'))}.")
    elif chart == "stacked_bar":
        bits.append("Stacked bars show the composition of the y variable by " + as_text(details.get("x")) + " and " + as_text(details.get("hue")) + ".")
        if panel.get("normalize"):
            bits.append("Each bar is normalized to 100%.")
    elif chart == "paired":
        bits.append(f"Paired observations are connected by lines; each line is one subject/unit and the two x levels are {as_text(details.get('x'))}.")
        pp = [s for s in stats if s.get("kind") == "paired_sample"]
        if pp:
            bits.append(f"n={pp[0].get('n_pairs')} complete pairs.")
    # significance
    if sig and sig.get("enabled") and not sig.get("error") and sig.get("method") not in {None, "not drawn"}:
        om = sig.get("omnibus") or {}
        method = om.get("method") or sig.get("method")
        bits.append(f"Statistical test: {method}" + (f", {_p_text(om.get('p'))}" if om.get("p") is not None else "") + ".")
        if len(details.get("levels") or []) > 2:
            correction = as_text(sig.get("correction") or "Holm")
            correction = correction[:1].upper() + correction[1:] if correction else "Holm"
            bits.append("Pairwise comparisons are shown with brackets; p-values are adjusted with " + correction + " correction.")
        bits.append("Significance markers: * p<0.05, ** p<0.01, *** p<0.001, ns p≥0.05.")
    elif sig and sig.get("enabled") and sig.get("error"):
        bits.append(f"Significance annotation could not be computed: {sig.get('error')}.")
    # exclusions
    nused = details.get("n_used"); nexc = details.get("n_excluded")
    if nused is not None:
        bits.append(f"Panel complete-case n={nused}" + (f"; {nexc} rows excluded for missing/invalid required values." if nexc else "; no rows excluded for missing required values."))
    return (prefix + " " if prefix else "") + " ".join(b for b in bits if b)


def build_caption(figspec: Mapping[str, Any], panel_runtimes: Sequence[Mapping[str, Any]], source_meta: Mapping[str, Any], audit: Mapping[str, Any], panel_labels: Sequence[str]) -> tuple[str, str, str]:
    title = as_text(figspec.get("title") or figspec.get("id") or "Figure")
    panel_texts: list[str] = []
    for i, rt in enumerate(panel_runtimes):
        prefix = (panel_labels[i] + ":") if len(panel_runtimes) > 1 and panel_labels[i] else ""
        if rt.get("error"):
            panel_texts.append((prefix + " " if prefix else "") + f"Panel could not be rendered: {rt.get('error')}.")
        else:
            panel_texts.append(_caption_panel(rt["details"], rt["panel"], rt["out"], prefix))
    fid = as_text(figspec.get("id") or "1")
    m = re.fullmatch(r"(?i)figure\s*(\d+)", fid)
    display_id = f"Figure {m.group(1)}" if m else f"Figure {fid}"
    auto = f"{display_id}. {title}. " + " ".join(panel_texts)
    # provenance / completeness sentence
    if source_meta.get("sql"):
        source_raw = "SQLite query: " + str(source_meta.get("sql"))[:120]
    else:
        source_raw = source_meta.get("path") or source_meta.get("table") or source_meta.get("kind") or "supplied input"
    source = Path(str(source_raw)).name if ("/" in str(source_raw) or "\\" in str(source_raw)) and not str(source_raw).startswith("SQLite query:") else str(source_raw)
    auto += f" Data source: {source}."
    if audit.get("exact_duplicate_rows_flagged"):
        auto += f" Exact duplicate rows in the loaded input table were flagged ({audit.get('exact_duplicate_rows_flagged')}); no rows were removed unless explicitly declared in the plan."
    if audit.get("outlier_flags"):
        auto += " Potential outliers were flagged by the declared rule and retained unless explicitly removed."
    auto += " Error bars are defined in each panel description; statistical annotations, when present, are described above. No values were imputed."
    cap_cfg = figspec.get("caption")
    if isinstance(cap_cfg, str) and cap_cfg.strip():
        text = cap_cfg.strip()
        # A supplied caption is authoritative; append data/source facts only if the author did not include them.
        if "No values were imputed" not in text:
            text += " No values were imputed."
        if source and "Data source:" not in text:
            text += f" Data source: {source}."
        return title, text, auto
    if isinstance(cap_cfg, Mapping):
        title = as_text(cap_cfg.get("title") or title)
        if cap_cfg.get("text"):
            text = as_text(cap_cfg["text"]).strip()
            if cap_cfg.get("notes"):
                text += " " + as_text(cap_cfg["notes"]).strip()
            if "No values were imputed" not in text:
                text += " No values were imputed."
            if source and "Data source:" not in text:
                text += f" Data source: {source}."
            return title, text, auto
        if cap_cfg.get("notes"):
            auto += " " + as_text(cap_cfg["notes"]).strip()
    return title, auto, auto


def render_paired(ax, details: Mapping[str, Any], panel: Mapping[str, Any], plan: Mapping[str, Any], cfg: Mapping[str, Any], figure: Mapping[str, Any]) -> dict[str, Any]:
    x, y, ident = details.get("x"), details.get("y"), details.get("id")
    if not ident:
        raise FigureError("paired chart needs data.id (subject identifier)")
    levels = list(details.get("levels") or []); df = details["df"]
    if len(levels) != 2:
        raise FigureError("paired chart needs exactly two x levels after filtering")
    wide = df.pivot_table(index=ident, columns=x, values=y, aggfunc="first").dropna()
    if len(wide) == 0:
        raise FigureError("paired chart has no complete pairs")
    palette, warnings = _palette_for(panel, plan, 2)
    x1, x2 = 0.0, 1.0
    for _, row in wide.iterrows():
        ax.plot([x1, x2], [row[levels[0]], row[levels[1]]], color="#90A4AE", lw=0.6, alpha=0.55, zorder=1)
    for pos, lev in zip((x1, x2), levels):
        vals = wide[lev].to_numpy(float)
        jit = _jitter(len(vals), 0.055, seed=DEFAULT_SEED + int(pos * 7) + len(vals))
        ax.scatter(np.full(len(vals), pos) + jit, vals, s=float(panel.get("point_size", 18)), color=palette[0 if pos == x1 else 1], edgecolors="white", linewidths=0.3, alpha=0.9, zorder=3)
    ax.set_xticks([x1, x2]); ax.set_xticklabels([as_text(x) for x in levels])
    _apply_axis_contract(ax, details, panel, cfg)
    diff = (wide[levels[1]] - wide[levels[0]]).to_numpy(float)
    stats: list[dict[str, Any]] = [{"kind": "paired_sample", "n_pairs": int(len(wide)), "levels": levels, "mean_difference": float(np.mean(diff)), "sd_difference": float(np.std(diff, ddof=1)) if len(diff) > 1 else None}]
    sig = None
    if panel.get("test", True) and len(diff) >= 2:
        try:
            norm = sc.normality_test(diff, float(details.get("alpha", 0.05)))
            if norm.get("normal") is False:
                t = sc.wilcoxon_test(wide[levels[1]], wide[levels[0]], float(details.get("alpha", 0.05)))
                tm = "Wilcoxon signed-rank test"
            else:
                t = sc.paired_t_test(wide[levels[1]], wide[levels[0]], float(details.get("alpha", 0.05)))
                tm = "Paired t-test"
            sig = {"enabled": True, "test": tm, "p": t.get("p"), "statistic": t.get("statistic"), "n_pairs": int(len(wide)), "mean_difference": float(np.mean(diff))}
            stats.append({"kind": "test", "test": tm, "p": t.get("p"), "statistic": t.get("statistic"), "mean_difference": float(np.mean(diff))})
        except Exception as exc:
            sig = {"enabled": True, "error": str(exc)}
            warnings.append(str(exc))
    ax.set_xlim(-0.35, 1.35)
    return {"statistics": stats, "encodings": {"x": x, "y": y, "id": ident, "levels": levels, "paired": True}, "warnings": warnings, "significance": sig}


# ---------------------------------------------------------------------------
# Output assembly, contract adaptation and checks
# ---------------------------------------------------------------------------


def _alias_field(name: str, result: Mapping[str, Any]) -> Any:
    aliases = {
        "cleaned_rows": "summary.rows_after_prep",
        "figure_count": "summary.figures_total",
        "figures_count": "summary.figures_total",
        "figure_paths": "figure_paths",
        "figure_path": "figure_path",
        "images": "images",
        "plots": "figures",
        "visualizations": "figures",
        "figure": "figure",
        "figure_file": "figure_path",
        "caption": "caption",
        "captions": "captions",
        "code": "code",
        "code_paths": "code",
        "plot_code": "plot_code",
        "source_data": "source_snapshot",
        "data_quality": "data_quality",
        "sources": "sources",
        "summary": "summary",
        "status": "status",
        "case_id": "case_id",
        "chart_selection": "chart_selection",
        "report": "report_path",
        "outputs": "outputs",
        "verification": "verification",
    }
    path = aliases.get(name)
    if not path:
        return None
    try:
        return sc.json_path_get(result, path)
    except Exception:
        return None


def _image_dpi(path: Path) -> tuple[float, float] | None:
    if not PIL_AVAILABLE:
        return None
    try:
        with Image.open(path) as im:
            dpi = im.info.get("dpi")
            if dpi:
                return float(dpi[0]), float(dpi[1])
    except Exception:
        return None
    return None


def _pdf_font_embedded(path: Path) -> bool:
    try:
        data = path.read_bytes()
        return any(tag in data for tag in (b"/FontFile", b"/FontFile2", b"/FontFile3"))
    except Exception:
        return False


def _write_visual_report(path: Path, result: Mapping[str, Any]) -> None:
    lines = [f"# Figure report — {result.get('case_id', 'unknown')}", "", f"Status: **{result.get('status', 'unknown')}**", ""]
    lines += ["## Data and preparation", ""]
    dq = result.get("data_quality") or {}
    lines.append(f"- Input rows: {dq.get('rows_input')}")
    lines.append(f"- Rows after declared preparation: {dq.get('rows_after_prep')}")
    lines.append(f"- Exact duplicate rows flagged: {dq.get('exact_duplicate_rows_flagged')}")
    lines.append(f"- Outlier flags by column: {dq.get('outlier_flags')}")
    lines.append("- Missing/invalid values are retained in the data-quality audit; each panel uses complete cases for its required variables and records excluded rows. **No values were imputed.**")
    lines.append("")
    lines += ["## Figures", ""]
    for fig in result.get("figures") or []:
        lines.append(f"### {fig.get('id')} — {fig.get('title')}")
        lines.append(f"- Status: {fig.get('status')}; theme: {fig.get('theme')}; font: {fig.get('font')}")
        lines.append(f"- Size: {fig.get('dimensions_mm')} mm; dpi: {fig.get('dpi')}; formats: {fig.get('files')}")
        lines.append(f"- Chart selection: {fig.get('chart_selection') or 'see panel specification'}")
        acc = fig.get("accessibility") or {}
        if acc:
            lines.append(f"- Accessibility: categories={acc.get('n_categories')}, redundant={acc.get('redundant_encoding')}, min_gray={fmt_num(acc.get('min_grayscale_luminance_difference'))}, min_CVD_deltaE={fmt_num(acc.get('min_simulated_cvd_deltaE'))}; checks={[(x.get('id'), x.get('passed')) for x in (acc.get('checks') or [])]}")
        for p in fig.get("panels") or []:
            lines.append(f"- Panel {p.get('label')} ({p.get('chart')}): n_used={p.get('n_used')}, n_excluded={p.get('n_excluded')}, status={p.get('status')}")
            if p.get("error"):
                lines.append(f"  - Error: {p['error']}")
            if p.get("statistics"):
                kinds = Counter(s.get("kind") for s in p["statistics"])
                lines.append(f"  - Statistics: {dict(kinds)}")
            if p.get("warnings"):
                lines.append(f"  - Warnings: {'; '.join(map(str, p['warnings']))}")
        lines.append(f"- Caption: {fig.get('caption')}")
        lines.append("")
    lines += ["## Captions", ""]
    for fig in result.get("figures") or []:
        lines.append(f"**{fig.get('id')}** — {fig.get('caption')}")
        lines.append("")
    lines += ["## Verification checks", ""]
    for c in (result.get("verification") or {}).get("checks") or []:
        lines.append(f"- [{'x' if c.get('passed') else ' '}] {c.get('id')}: {c.get('detail')}")
    lines += ["", "## Reproducibility and sources", ""]
    lines.append(f"- Code: {result.get('code')}")
    lines.append(f"- Source snapshot: {result.get('source_snapshot')}; cleaned table: {result.get('cleaned_data')}")
    lines.append(f"- Figure data: {result.get('figure_data')}")
    lines.append(f"- Output contract: {result.get('output_contract')}")
    lines.append("")
    for u in result.get("uncertainties") or []:
        lines.append(f"- Uncertainty **{u.get('code')}**: {u.get('detail')}")
    for lim in result.get("limitations") or []:
        lines.append(f"- {lim}")
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _write_captions(path: Path, result: Mapping[str, Any]) -> None:
    lines = [f"# Figure captions — {result.get('case_id')}", ""]
    for fig in result.get("figures") or []:
        lines.append(f"## {fig.get('id')}")
        lines.append("")
        lines.append(as_text(fig.get("caption")))
        lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _copy_required_from_basenames(out_dir: Path, required_files: Sequence[str], expected: set[str]) -> list[str]:
    copied: list[str] = []
    for rel in required_files:
        if rel in expected:
            continue
        target = out_dir / rel
        if target.exists():
            continue
        name = Path(rel).name
        candidates = [p for p in out_dir.rglob(name) if p.is_file() and p != target]
        if candidates:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(candidates[0], target)
            copied.append(rel)
    return copied


def _build_checks(result: Mapping[str, Any], out_dir: Path, contract: Any, required_files: Sequence[str], contract_gaps: Sequence[str], include_code: bool) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    checks.append({"id": "case_id", "passed": bool(result.get("case_id") and result.get("case_id") != "unknown"), "detail": str(result.get("case_id"))})
    figures = result.get("figures") or []
    checks.append({"id": "figures_present", "passed": len(figures) > 0, "detail": f"{len(figures)} figures"})
    checks.append({"id": "figures_completed", "passed": all(f.get("status") == "completed" for f in figures) if figures else False, "detail": f"completed={sum(1 for f in figures if f.get('status') == 'completed')}/{len(figures)}"})
    panels = [p for f in figures for p in (f.get("panels") or [])]
    checks.append({"id": "panels_completed", "passed": all(p.get("status") == "completed" for p in panels) if panels else False, "detail": f"completed={sum(1 for p in panels if p.get('status') == 'completed')}/{len(panels)}"})
    # requested files and dimensions
    for fig in figures:
        requested = list(fig.get("requested_formats") or [])
        files = fig.get("files") or {}
        missing_fmt = [fmt for fmt in requested if fmt not in files]
        missing_file = [rel for rel in files.values() if not (out_dir / rel).exists()]
        checks.append({"id": f"figure_files:{fig.get('id')}", "passed": not missing_fmt and not missing_file and bool(files), "detail": f"formats={requested}; files={list(files)}; missing_formats={missing_fmt}; missing_files={missing_file}"})
        for fmt, rel in files.items():
            path = out_dir / rel
            if fmt in {"png", "jpg", "tif", "tiff"}:
                dpi = _image_dpi(path)
                expected_dpi = float(fig.get("dpi") or 0)
                dpi_ok = bool(dpi and expected_dpi and abs(dpi[0] - expected_dpi) <= 6 and abs(dpi[1] - expected_dpi) <= 6)
                checks.append({"id": f"raster_dpi:{fig.get('id')}:{fmt}", "passed": dpi_ok and (dpi[0] >= 299.0 if dpi else False), "detail": f"actual_dpi={dpi}; expected={expected_dpi}; publication_floor=300"})
                if PIL_AVAILABLE:
                    try:
                        with Image.open(path) as im:
                            w_px, h_px = im.size
                        dims = fig.get("dimensions_mm") or {}
                        exp_w = float(dims.get("width", 0)) / 25.4 * expected_dpi if expected_dpi else 0
                        exp_h = float(dims.get("height", 0)) / 25.4 * expected_dpi if expected_dpi else 0
                        dim_ok = bool(exp_w and exp_h and abs(w_px - exp_w) <= max(3, exp_w * 0.02) and abs(h_px - exp_h) <= max(3, exp_h * 0.02))
                        checks.append({"id": f"image_dimensions:{fig.get('id')}:{fmt}", "passed": dim_ok, "detail": f"actual={w_px}x{h_px}px; expected≈{exp_w:.0f}x{exp_h:.0f}px"})
                    except Exception as exc:
                        checks.append({"id": f"image_dimensions:{fig.get('id')}:{fmt}", "passed": False, "detail": str(exc)})
            elif fmt == "pdf":
                if path.exists():
                    raw = path.read_bytes()
                    ok = raw.startswith(b"%PDF")
                    checks.append({"id": f"pdf_header:{fig.get('id')}", "passed": ok, "detail": f"bytes={len(raw)}"})
                    checks.append({"id": f"pdf_fonts:{fig.get('id')}", "passed": _pdf_font_embedded(path) if ok else False, "detail": "checks for embedded /FontFile resource"})
            elif fmt == "svg":
                if path.exists():
                    head = path.read_text(encoding="utf-8", errors="replace")[:500]
                    checks.append({"id": f"svg_header:{fig.get('id')}", "passed": "<svg" in head, "detail": "SVG XML header"})
    # data, captions, labels
    for fig in figures:
        df_rel = fig.get("data_file")
        exists = bool(df_rel and (out_dir / df_rel).exists() and (out_dir / df_rel).stat().st_size > 0)
        checks.append({"id": f"figure_data:{fig.get('id')}", "passed": exists, "detail": str(df_rel)})
        cap = as_text(fig.get("caption"))
        checks.append({"id": f"caption:{fig.get('id')}", "passed": len(cap) > 30 and ("Figure" in cap) and ("n=" in cap or "n =" in cap or "Complete-case n" in cap or "Group sample sizes" in cap), "detail": f"{len(cap)} chars"})
        labels_ok = True
        label_detail = []
        for p in fig.get("panels") or []:
            if p.get("status") != "completed":
                continue
            lm = p.get("labels") or {}
            if not lm.get("x") or not lm.get("y"):
                labels_ok = False
                label_detail.append(f"panel {p.get('label')} labels x={lm.get('x')!r} y={lm.get('y')!r}")
        checks.append({"id": f"axis_labels:{fig.get('id')}", "passed": labels_ok, "detail": "; ".join(label_detail) or "x/y labels present"})
        # significance p-values must be valid
        bad_p = []
        for p in fig.get("panels") or []:
            sig = p.get("significance") or {}
            for key in ("omnibus",):
                val = sig.get(key) if isinstance(sig, dict) else None
                if isinstance(val, Mapping) and val.get("p") is not None and not (0 <= float(val["p"]) <= 1):
                    bad_p.append(f"{p.get('label')}:{val.get('p')}")
            for pr in (sig.get("pairs") if isinstance(sig, dict) else []) or []:
                if pr.get("p_raw") is not None and not (0 <= float(pr["p_raw"]) <= 1):
                    bad_p.append(f"{p.get('label')}:pair")
        checks.append({"id": f"p_values:{fig.get('id')}", "passed": not bad_p, "detail": "; ".join(bad_p) or "all reported p-values in [0,1]"})
    for fig in figures:
        acc = fig.get("accessibility") or {}
        acc_checks = acc.get("checks") or []
        if not acc_checks:
            checks.append({"id": f"accessibility:{fig.get('id')}", "passed": True, "detail": "not applicable (no categorical colour encoding)"})
        for ac in acc_checks:
            checks.append({"id": f"accessibility:{fig.get('id')}:{ac.get('id')}", "passed": bool(ac.get("passed")), "detail": ac.get("detail")})
    # files and code
    for name in ("captions.md", "figure_plan.json", "data_quality.json", "source_snapshot.csv", "cleaned_data.csv"):
        checks.append({"id": f"file:{name}", "passed": (out_dir / name).exists(), "detail": name})
    if include_code:
        for rel in ("code/reproduce.py", "code/figure_forge.py", "code/stat_core.py", "code/figure_plan_portable.json"):
            checks.append({"id": f"file:{rel}", "passed": (out_dir / rel).exists(), "detail": rel})
    checks.append({"id": "contract_fields", "passed": not contract_gaps, "detail": "missing: " + ", ".join(contract_gaps) if contract_gaps else "all required result fields present"})
    missing_req = [r for r in required_files if not (out_dir / r).exists()]
    # report/verification/result are written after this check; treat them as expected if named.
    expected_late = {"result.json", "report.md", "verification.json", "captions.md"}
    missing_req = [r for r in missing_req if r not in expected_late]
    checks.append({"id": "contract_files", "passed": not missing_req, "detail": "missing: " + ", ".join(missing_req) if missing_req else "required files available (late result/verification/report expected)"})
    return checks


def run_plan(plan: Mapping[str, Any], case_path: Path, out_dir: Path, work_dir: Path, plan_path: Path | None = None) -> dict[str, Any]:
    started = utc_now()
    out_dir = Path(out_dir); work_dir = Path(work_dir); case_path = Path(case_path)
    out_dir.mkdir(parents=True, exist_ok=True); work_dir.mkdir(parents=True, exist_ok=True)
    case_data = _load_case(case_path)
    plan = dict(plan)
    if plan_path is not None:
        plan["_plan_path"] = str(Path(plan_path).resolve())
    case_id = _case_id(case_data, plan)
    prepared, raw, audit, source_meta, plan_local = load_case_data(plan, case_path, work_dir, case_data)
    plan_local["_audit"] = audit
    include_code = bool(plan_local.get("include_code", True))
    figspecs = plan_local.get("figures")
    if not isinstance(figspecs, list) or not figspecs:
        raise FigureError("plan.figures must be a non-empty list")
    # ensure the source snapshot exists regardless of include_code
    raw.to_csv(out_dir / "source_snapshot.csv", index=False, encoding="utf-8")
    prepared.to_csv(out_dir / "cleaned_data.csv", index=False, encoding="utf-8")
    figures: list[dict[str, Any]] = []
    figure_runtimes: dict[str, list[dict[str, Any]]] = {}
    figure_data_paths: list[str] = []
    figure_map_paths: list[str] = []
    for idx, figspec in enumerate(figspecs):
        if not isinstance(figspec, Mapping):
            continue
        fig_id = as_text(figspec.get("id") or f"Figure{idx + 1}")
        fig_result: dict[str, Any] = {}
        try:
            fig_result, runtimes = render_figure(figspec, idx, plan_local, prepared, case_data, source_meta, out_dir)
            # data and mapping evidence
            try:
                fig_result["data_file"] = export_figure_data(fig_result, runtimes, plan_local, out_dir)
                figure_data_paths.append(fig_result["data_file"])
            except Exception as exc:
                fig_result.setdefault("warnings", []).append("figure data export failed: " + str(exc))
                fig_result["status"] = "partial" if fig_result.get("status") == "completed" else fig_result.get("status")
            fig_result["code_file"] = "code/reproduce.py" if include_code else None
            fig_result["map_file"] = write_figure_map(fig_result, out_dir)
            figure_map_paths.append(fig_result["map_file"])
            figure_runtimes[fig_id] = runtimes
        except Exception as exc:
            fig_result = {
                "id": fig_id, "title": as_text(figspec.get("title") or fig_id), "status": "failed",
                "chart_type": "unknown", "panels": [], "caption": f"{fig_id}. Figure could not be rendered: {exc}",
                "caption_title": as_text(figspec.get("title") or fig_id), "caption_auto": "",
                "formats": [], "requested_formats": [], "files": {}, "dpi": figspec.get("dpi") or 300,
                "dimensions_mm": {}, "theme": figspec.get("theme"), "font": "", "font_warnings": [],
                "layout": {}, "panel_labels": [], "chart_selection": as_text(figspec.get("rationale") or ""),
                "warnings": [str(exc)], "error": str(exc), "save_error": None,
                "data_file": None, "map_file": None, "code_file": None, "source": {},
            }
            figures.append(fig_result)
            continue
        figures.append(fig_result)
    if not figures:
        raise FigureError("no figures were declared or processed")
    # sanitized plan and reproducibility code
    sanitized_plan = {k: v for k, v in plan_local.items() if not str(k).startswith("_")}
    sc.jdump(sanitized_plan, out_dir / "figure_plan.json")
    code_paths: list[str] = []
    if include_code:
        try:
            code_paths = write_reproducibility(out_dir, sanitized_plan, raw, case_data, case_path, include_code=True)
        except Exception as exc:
            audit.setdefault("issues", []).append({"kind": "code_copy_failed", "error": str(exc)})
    sc.jdump(audit, out_dir / "data_quality.json")
    # figure-level summaries and paths
    figure_paths: dict[str, Any] = {}
    captions: list[dict[str, Any]] = []
    chart_selection: list[dict[str, Any]] = []
    image_files: list[str] = []
    for fig in figures:
        figure_paths[fig.get("id")] = fig.get("files") or {}
        for rel in (fig.get("files") or {}).values():
            if rel and rel not in image_files:
                image_files.append(rel)
        captions.append({"figure_id": fig.get("id"), "title": fig.get("caption_title"), "caption": fig.get("caption")})
        chart_selection.append({"figure_id": fig.get("id"), "rationale": fig.get("chart_selection") or ""})
    first_fig = figures[0] if figures else {}
    first_file = None
    for fmt in ("svg", "pdf", "png", "tif", "tiff", "jpg"):
        if first_fig.get("files", {}).get(fmt):
            first_file = first_fig["files"][fmt]
            break
    summary = {
        "rows_input": audit.get("rows_input"), "rows_after_prep": audit.get("rows_after_prep"),
        "figures_total": len(figures),
        "figures_completed": sum(1 for f in figures if f.get("status") == "completed"),
        "figures_partial": sum(1 for f in figures if f.get("status") == "partial"),
        "figures_failed": sum(1 for f in figures if f.get("status") == "failed"),
        "panels_total": sum(len(f.get("panels") or []) for f in figures),
        "panels_completed": sum(1 for f in figures for p in (f.get("panels") or []) if p.get("status") == "completed"),
        "charts": [f.get("chart_type") for f in figures],
        "formats": sorted({fmt for f in figures for fmt in (f.get("formats") or [])}),
        "dpi": [f.get("dpi") for f in figures],
    }
    result: dict[str, Any] = {
        "schema_version": RESULT_SCHEMA, "case_id": case_id,
        "status": "completed" if all(f.get("status") == "completed" for f in figures) else ("failed" if all(f.get("status") == "failed" for f in figures) else "partial"),
        "summary": summary, "figures": figures, "figure": first_fig,
        "captions": captions, "caption": first_fig.get("caption"),
        "code": code_paths, "plot_code": code_paths, "code_paths": code_paths,
        "figure_paths": figure_paths, "figure_path": first_file, "figure_file": first_file,
        "images": image_files, "figure_files": image_files,
        "figure_data": figure_data_paths, "figure_maps": figure_map_paths,
        "source_snapshot": "source_snapshot.csv", "cleaned_data": "cleaned_data.csv",
        "report_path": "report.md", "captions_path": "captions.md",
        "verification_file": "verification.json", "figure_plan_path": "figure_plan.json",
        "data_quality": audit, "sources": {"case_path": str(case_path), "case_sha256": sc.sha256_file(case_path) if case_path.exists() else None, "source": source_meta},
        "chart_selection": chart_selection,
        "visualization_plan": sanitized_plan, "plot_spec": sanitized_plan,
        "chart_type": first_fig.get("chart_type"), "theme": first_fig.get("theme"),
        "dpi": first_fig.get("dpi"), "figure_count": len(figures),
        "figure_caption": first_fig.get("caption"), "caption_text": first_fig.get("caption"),
        "data_profile": audit, "image_files": image_files, "plot_files": image_files,
        "main_figure": first_fig,
        "uncertainties": [], "limitations": [
            "No missing/invalid values were imputed; each panel uses complete cases for its required variables.",
            "Potential outliers and duplicate records were flagged by the declared rules; they were not removed unless explicitly declared in the plan.",
            "Significance annotations are based on the selected tests and their assumptions; they are not proof of causation or practical importance.",
            "This Skill focuses on static, publication-oriented figures; it does not replace experimental design, causal inference, or a full statistical analysis.",
        ],
        "rules": [
            {"id": "TYPE-DATA", "description": "Match chart type to variable types and analysis question."},
            {"id": "ENCODING", "description": "State what position, length, colour, shape, size and facet encode."},
            {"id": "ANNOTATION", "description": "Provide axis labels, units, legend, error definition, n and statistical method."},
            {"id": "ACCESSIBILITY", "description": "Use colour-blind-safe palettes with shape/hatch/line-style redundancy; check grayscale distinguishability."},
            {"id": "EXPORT", "description": "Export vector or >=300 dpi raster at the declared physical size; preserve fonts/glyphs."},
            {"id": "TRACEABLE", "description": "Keep data, plan, code, statistical results and verification with the figure."},
            {"id": "NO-IMPUTATION", "description": "Never impute missing values silently."},
        ],
        "provenance": {
            "engine": "figure_forge.py", "engine_version": VERSION,
            "engine_sha256": sc.sha256_file(Path(__file__).resolve()),
            "stat_core_sha256": sc.sha256_file(Path(sc.__file__).resolve()) if hasattr(sc, "__file__") else None,
            "started_at_utc": started, "finished_at_utc": None,
            "python": sys.version.split()[0], "platform": platform.platform(),
            "matplotlib": matplotlib.__version__, "pandas": pd.__version__, "numpy": np.__version__,
            "scipy": getattr(_scipy_pkg, "__version__", None) if SCIPY else None,
            "pillow": getattr(Image, "__version__", None) if PIL_AVAILABLE else None,
            "random_seed": DEFAULT_SEED,
            "plan_sha256": hashlib.sha256(json.dumps(sanitized_plan, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest(),
        },
    }
    # chart-selection warnings / rationality
    for fig in figures:
        if not fig.get("chart_selection"):
            result["uncertainties"].append({"code": "chart_rationale_missing", "figure_id": fig.get("id"), "detail": "No chart-selection rationale was supplied; record why this chart type and encoding fit the question."})
    if audit.get("total_missing", 0):
        result["uncertainties"].append({"code": "missing_data", "count": audit.get("total_missing"), "detail": "Missing values exist; each panel uses complete cases for its variables. No values were imputed."})
    if audit.get("exact_duplicate_rows_flagged", 0):
        result["uncertainties"].append({"code": "duplicate_rows", "count": audit.get("exact_duplicate_rows_flagged"), "detail": "Exact duplicate rows were flagged; they were retained unless the plan declared a drop key/action."})
    if audit.get("outlier_flags"):
        result["uncertainties"].append({"code": "outliers_flagged", "count": sum(int(v) for v in audit["outlier_flags"].values()), "detail": "Potential outliers were flagged by the declared rule and retained unless the plan declared exclusion/winsorization."})
    for fig in figures:
        for p in fig.get("panels") or []:
            for uw in p.get("unit_warnings") or []:
                result["uncertainties"].append({"code": "unit_unknown", "figure_id": fig.get("id"), "panel_id": p.get("id"), "detail": uw})
            for w in p.get("warnings") or []:
                result["uncertainties"].append({"code": "panel_warning", "figure_id": fig.get("id"), "panel_id": p.get("id"), "detail": str(w)})
        for fw in fig.get("font_warnings") or []:
            result["uncertainties"].append({"code": "font_fallback", "figure_id": fig.get("id"), "detail": str(fw)})
        if fig.get("status") != "completed":
            result["uncertainties"].append({"code": "figure_incomplete", "figure_id": fig.get("id"), "detail": f"status={fig.get('status')}: {fig.get('warnings') or fig.get('error')}"})
    # output contract adaptation
    contract = sc._find_output_contract(case_data, plan_local)
    contract_gaps: list[str] = []
    required_files: list[str] = []
    if contract is not None:
        result["output_contract"] = contract
        required_fields = sc._required_contract_fields(contract)
        for n in required_fields:
            if n not in result:
                aliased = _alias_field(n, result)
                if aliased is not None:
                    result[n] = aliased
                else:
                    result[n] = None
        extra = plan_local.get("result_extra")
        if isinstance(extra, Mapping):
            resolved = sc._resolve_placeholders(result, extra)
            if isinstance(resolved, Mapping):
                result.update(resolved)
        if plan_local.get("result_template_path"):
            tp = Path(str(plan_local["result_template_path"]))
            if not tp.is_absolute():
                tp = next((p for p in [Path.cwd() / tp, Path(plan_local["_plan_dir"]) / tp] if p.exists()), tp)
            if tp.exists():
                tpl = sc.jload(tp)
                if isinstance(tpl, Mapping):
                    result.update(sc._resolve_placeholders(result, tpl))
        deferred = {"verification", "outputs", "verification_file", "output_contract", "output_files", "verification_passed"}
        contract_gaps = [n for n in required_fields if n not in deferred and (n not in result or result.get(n) is None)]
        required_files = sc._contract_files(contract)
    result["contract_gaps"] = contract_gaps
    if contract_gaps:
        result["uncertainties"].append({"code": "output_contract_gaps", "count": len(contract_gaps), "detail": "Missing required result fields: " + ", ".join(contract_gaps)})
    # required figures with altered location: copy by basename if necessary
    expected_late = {"result.json", "report.md", "verification.json", "captions.md"}
    copied = _copy_required_from_basenames(out_dir, required_files, expected_late)
    if copied:
        result["required_file_copies"] = copied
    # write captions before checks
    _write_captions(out_dir / "captions.md", result)
    # base checks
    checks = _build_checks(result, out_dir, contract, required_files, contract_gaps, include_code)
    if any(not c.get("passed") for c in checks) and result["status"] == "completed":
        result["status"] = "partial"
    result["verification"] = {"passed": all(c.get("passed") for c in checks), "checks": checks, "verification_file": "verification.json"}
    # report with base checks, then add self/report check
    _write_visual_report(out_dir / "report.md", result)
    report_ok = (out_dir / "report.md").exists()
    if not report_ok:
        checks.append({"id": "report_file", "passed": False, "detail": "report.md could not be written"})
        if result["status"] == "completed":
            result["status"] = "partial"
    else:
        checks.append({"id": "report_file", "passed": True, "detail": "report.md"})
    result["verification"]["checks"] = checks
    result["verification"]["passed"] = all(c.get("passed") for c in checks)
    if not result["verification"]["passed"] and result["status"] == "completed":
        result["status"] = "partial"
    # log + manifest
    result["provenance"]["finished_at_utc"] = utc_now()
    (out_dir / "run.log").write_text(
        "\n".join([f"figure_forge v{VERSION} started {started}", f"case_id={case_id}", f"rows_input={audit.get('rows_input')} rows_after_prep={audit.get('rows_after_prep')}", f"include_code={include_code}", f"figures={len(figures)}", f"status={result.get('status')}", f"verification_passed={result['verification']['passed']}"]) + "\n",
        encoding="utf-8", newline="\n",
    )
    manifest: dict[str, Any] = {}
    all_files: list[str] = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(out_dir).as_posix()
            if rel in {"result.json", "verification.json"}:
                continue
            all_files.append(rel)
            manifest[rel] = {"bytes": p.stat().st_size, "sha256": sc.sha256_file(p)}
    manifest["result.json"] = {"path": "result.json"}
    manifest["verification.json"] = {"path": "verification.json"}
    result["outputs"] = {"files": all_files + ["result.json", "verification.json"], "by_path": manifest, "result_json": {"path": "result.json"}, "verification": {"path": "verification.json"}}
    result["output_files"] = result["outputs"]["files"]
    result["verification_passed"] = result["verification"]["passed"]
    sc.jdump(result, out_dir / "result.json")
    verification = {
        "schema_version": "research-figure-verification/1", "case_id": case_id,
        "result_path": "result.json", "result_sha256": sc.sha256_file(out_dir / "result.json"),
        "passed": result["verification"]["passed"], "checks": checks,
        "checked_at_utc": utc_now(), "tool_version": VERSION,
    }
    sc.jdump(verification, out_dir / "verification.json")
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_inspect(args: argparse.Namespace) -> int:
    case = Path(args.case).resolve()
    work = Path(args.work).resolve()
    profile = inspect_case(case, work)
    if args.json:
        print(json.dumps(sc.to_jsonable(profile), ensure_ascii=False, indent=2))
    else:
        print(f"case: {profile.get('case_path')}")
        print(f"top-level keys: {', '.join(profile.get('top_level_keys') or [])}")
        print(f"case ids: {profile.get('case_id_candidates')}")
        print("files:")
        for f in profile.get("files", []):
            print(f"  - {f.get('path')} ({f.get('bytes')} bytes, kind={f.get('kind')}, rows={f.get('rows')}, cols={len(f.get('columns') or [])})")
            for t in f.get("tables") or []:
                print(f"      sqlite table {t['name']}: rows={t['rows']}, columns={[c['name'] for c in t['columns']]}")
        print("json table candidates:")
        for t in profile.get("json_tables", []):
            print(f"  - {t.get('path')} rows={t.get('rows')} columns={t.get('columns')}")
        print("output contract candidates:")
        for c in profile.get("output_contract_candidates", [])[:5]:
            print(f"  - {c.get('path')}: {json.dumps(c.get('value'), ensure_ascii=False)[:300]}")
        print("task excerpt:")
        print((profile.get("task_text_excerpt") or "")[:1200])
        print(f"profile written: {work / 'case_profile.json'}")
    return 0


def cmd_suggest(args: argparse.Namespace) -> int:
    case = Path(args.case).resolve()
    work = Path(args.work).resolve()
    out = Path(args.plan_out).resolve() if args.plan_out else work / "suggested_plan.json"
    plan, notes = suggest_plan(case, work)
    sc.jdump(plan, out)
    print(f"suggested plan: {out}")
    for n in notes:
        print(f"- {n}")
    print("This is a draft, not a final answer. Review data dictionary, variable roles, units, chart type and output_contract before running.")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    case = Path(args.case).resolve()
    plan_path = Path(args.plan).resolve()
    plan = sc.jload(plan_path)
    if not isinstance(plan, Mapping):
        raise FigureError("plan must be a JSON object")
    out = Path(args.out).resolve()
    work = Path(args.work).resolve() if args.work else out.parent / "work"
    if not case.exists():
        raise FigureError(f"case file not found: {case}")
    result = run_plan(plan, case, out, work, plan_path=plan_path)
    print(f"outputs: {out}")
    print(f"status: {result.get('status')}; figures={len(result.get('figures') or [])}; verification_passed={result.get('verification', {}).get('passed')}")
    for c in result.get("verification", {}).get("checks", []):
        if not c.get("passed"):
            print(f"  CHECK FAILED {c.get('id')}: {c.get('detail')}")
    for f in result.get("figures") or []:
        if f.get("status") != "completed":
            print(f"  FIGURE {f.get('id')} status={f.get('status')}: {f.get('warnings') or f.get('error')}")
    return 0 if (out / "result.json").exists() else 2


def cmd_verify(args: argparse.Namespace) -> int:
    result_path = Path(args.result).resolve()
    result = sc.jload(result_path)
    out_dir = result_path.parent
    contract = result.get("output_contract")
    required = sc._contract_files(contract) if contract else []
    checks = _build_checks(result, out_dir, contract, required, result.get("contract_gaps") or [], bool(result.get("code")))
    checks.append({"id": "report_file", "passed": (out_dir / "report.md").exists(), "detail": "report.md"})
    manifest = (result.get("outputs") or {}).get("by_path") if isinstance(result.get("outputs"), Mapping) else {}
    if isinstance(manifest, Mapping):
        for rel, entry in manifest.items():
            if not isinstance(entry, Mapping):
                continue
            p = out_dir / rel
            exists = p.exists()
            hash_ok = exists and entry.get("sha256") and sc.sha256_file(p) == entry.get("sha256")
            checks.append({"id": f"manifest:{rel}", "passed": bool(exists and (hash_ok or not entry.get("sha256"))), "detail": f"exists={exists} hash_ok={bool(hash_ok) if entry.get('sha256') else 'not recorded'}"})
    verification = {
        "schema_version": "research-figure-verification/1", "case_id": result.get("case_id"),
        "result_path": "result.json", "result_sha256": sc.sha256_file(result_path),
        "passed": all(c.get("passed") for c in checks), "checks": checks,
        "checked_at_utc": utc_now(), "tool_version": VERSION,
    }
    out = Path(args.out).resolve() if args.out else out_dir / "verification_recheck.json"
    sc.jdump(verification, out)
    print(f"verification_passed={verification['passed']}; file={out}")
    for c in checks:
        if not c.get("passed"):
            print(f"  FAILED {c.get('id')}: {c.get('detail')}")
    return 0 if verification["passed"] else 2


def cmd_themes(args: argparse.Namespace) -> int:
    for name, cfg in THEMES.items():
        print(f"{name:8s} width={cfg.get('width_mm')}mm height={cfg.get('height_mm')}mm base={cfg.get('base_pt')}pt dpi={cfg.get('dpi')}")
    print("Chart types:", ", ".join(sorted(CHART_TYPES)))
    print("Palettes:", ", ".join(sorted(PALETTES)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="figure_forge.py", description="Figure Forge: reproducible, publication-oriented scientific visualization.")
    p.add_argument("--version", action="version", version=f"Figure Forge {VERSION}")
    sub = p.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("inspect", help="discover case data, SQLite tables, resources and output contract")
    sp.add_argument("--case", required=True)
    sp.add_argument("--work", required=True)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inspect)
    sp = sub.add_parser("suggest", help="write a reviewable draft chart plan")
    sp.add_argument("--case", required=True)
    sp.add_argument("--work", required=True)
    sp.add_argument("--plan-out")
    sp.set_defaults(func=cmd_suggest)
    sp = sub.add_parser("run", help="render figures and write result.json + evidence")
    sp.add_argument("--case", required=True)
    sp.add_argument("--plan", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--work")
    sp.set_defaults(func=cmd_run)
    sp = sub.add_parser("verify", help="re-check result, figures, captions, hashes and contract")
    sp.add_argument("--result", required=True)
    sp.add_argument("--out")
    sp.set_defaults(func=cmd_verify)
    sp = sub.add_parser("themes", help="list built-in themes, chart types and palettes")
    sp.set_defaults(func=cmd_themes)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except FigureError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    raise SystemExit(main())




