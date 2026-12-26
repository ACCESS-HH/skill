#!/usr/bin/env python3
"""Conservative interpreter for explicit cleaning workorders.

The v1.x engine can absorb structured unit/QC rules and a data dictionary, but
left free-text workorders for the Agent to translate into plan edits.  In the
official fixed-case runtime that is a needless failure point: a single missed
"keep first", "convert ug/mL to mg/L" or "flag values outside 0-200" changes the
result.  This module extracts only explicit, high-confidence instructions and
records every match (with source text) in ``plan.workorder_interpretation``.

Design rules:
* never invent a rule from vague prose; unresolved instructions are reported
  instead of guessed;
* explicit workorder rules override dictionary-derived defaults, but never
  impute or infer population statistics;
* every applied rule is traceable to a clause and a plan rule id;
* parser support is deterministic and dependency-free.
"""
from __future__ import annotations

import csv
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "collect_workorder_texts",
    "interpret_workorder",
    "apply_workorder_to_plan",
]

# ---------------------------------------------------------------------------
# Small, dependency-free helpers
# ---------------------------------------------------------------------------


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "\n".join(_as_text(v) for v in value)
    if isinstance(value, Mapping):
        parts = []
        for k, v in value.items():
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                parts.append(f"{k}: {v}")
        return "; ".join(parts)
    return str(value)


def _norm_text(value: Any) -> str:
    s = _as_text(value).replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    s = s.replace("−", "-").replace("–", "-").replace("—", "-").replace("−", "-")
    s = re.sub(r"[\t\r]+", " ", s)
    s = re.sub(r" {2,}", " ", s)
    return s.strip()


def _loose_key(value: Any) -> str:
    s = _norm_text(value).casefold()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fffµμ%./^+-]+", "", s)
    s = s.replace("μ", "µ")
    return s


def _split_clauses(text: str) -> list[str]:
    """Split a workorder into reviewable clauses without breaking units/IDs."""
    text = _norm_text(text)
    if not text:
        return []
    lines = []
    for line in re.split(r"\n+", text):
        line = line.strip()
        if not line:
            continue
        # Strip list markers, but keep the text.
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)、]|[（(]\d+[)）])\s*", "", line)
        if not line:
            continue
        # Semicolons are real clause separators; full stops are split only when
        # followed by whitespace and a plausible new instruction, not in units
        # (e.g. "0.5 mg/L") or identifiers.
        parts = re.split(r"(?<=[;；])\s*", line)
        for p in parts:
            p = p.strip()
            if not p:
                continue
            # Sentence-level splitting: only split at a full stop/Chinese full
            # stop followed by whitespace and a likely new instruction.  Do not
            # split decimal points or units such as "µg/m3".
            subparts = re.split(r"(?<=[。])\s*|(?<=\.)\s+(?=(?:For|Use|Apply|Flag|Drop|Remove|Treat|Report|Convert|Round|Keep|Exclude|Merge|Join|If|Rows?|Values?|The|Only|Set|Add|Replace)\b)", p)
            lines.extend(s.strip() for s in subparts if s.strip())
    return lines


def _normalize_unit(unit: Any) -> str:
    s = _norm_text(unit)
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("μ", "µ").replace("・", "·").replace("−", "-").replace("–", "-")
    s = s.replace(" / ", "/").replace("/ ", "/").replace(" /", "/")
    s = re.sub(r"(?i)^([a-zµμ]+)\s*[·/\s]\s*(l|ml|dl|kg|g|m3|m)\s*-1$", r"\1/\2", s)
    s = re.sub(r"(?i)^([a-zµμ]+)\s*[·/\s]\s*(m3|m)\s*-3$", r"\1/\2", s)
    s = s.replace("**", "^")
    aliases = {
        "ug/ml": "µg/mL", "ug/mL": "µg/mL", "μg/ml": "µg/mL", "μg/mL": "µg/mL",
        "ug/l": "µg/L", "ug/L": "µg/L", "μg/l": "µg/L", "μg/L": "µg/L",
        "ug/dl": "µg/dL", "ug/dL": "µg/dL", "μg/dl": "µg/dL", "μg/dL": "µg/dL",
        "ug/m3": "µg/m3", "μg/m3": "µg/m3", "µg/m3": "µg/m3", "µg/m³": "µg/m3",
        "mg/l": "mg/L", "mg/dl": "mg/dL", "mg/ml": "mg/mL", "ng/ml": "ng/mL", "ng/l": "ng/L",
        "mg/kg": "mg/kg", "ug/kg": "µg/kg", "μg/kg": "µg/kg", "µg/kg": "µg/kg",
        "ng/kg": "ng/kg", "g/kg": "g/kg", "mg/g": "mg/g", "ug/g": "µg/g", "μg/g": "µg/g",
        "µg/g": "µg/g", "ng/g": "ng/g", "mg/100g": "mg/100g",
        "mg/100ml": "mg/100mL", "mg/100mL": "mg/100mL",
        "mg/m3": "mg/m3", "mg/m³": "mg/m3", "ng/m3": "ng/m3", "ng/m³": "ng/m3",
        "m3": "m3", "m³": "m3", "cm3": "cm3", "cm³": "cm3", "mm3": "mm3", "mm³": "mm3",
        "mmhg": "mmHg", "mmHg": "mmHg",
        "ppm": "ppm", "ppb": "ppb",
        "uM": "µM", "µM": "µM", "umol/l": "µmol/L", "µmol/l": "µmol/L",
        "mmol/l": "mmol/L", "mol/l": "mol/L", "mM": "mM",
        "°c": "°C", "℃": "°C", "degc": "°C",
        "°f": "°F", "℉": "°F", "degf": "°F",
        "mw": "mW", "kw": "kW", "gw": "GW", "µw": "µW", "uw": "µW",
    }
    return aliases.get(s, s)


def _load_units(skill_root: Path | None = None) -> dict[tuple[str, str], dict[str, str]]:
    base = skill_root or Path(__file__).resolve().parent.parent
    path = base / "references" / "unit_conversions.csv"
    out: dict[tuple[str, str], dict[str, str]] = {}
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            f = _normalize_unit(row.get("from_unit"))
            t = _normalize_unit(row.get("to_unit"))
            if f and t and row.get("factor") is not None:
                out[(f, t)] = {"factor": str(row["factor"]), "offset": str(row.get("offset", "0") or "0")}
    return out


def _lookup_unit(from_u: Any, to_u: Any, table: Mapping[tuple[str, str], Mapping[str, Any]]) -> dict[str, Any] | None:
    f = _normalize_unit(from_u)
    t = _normalize_unit(to_u)
    if not f or not t:
        return None
    if f == t:
        return {"from": f, "to": t, "factor": "1", "offset": "0", "source": "identity"}
    hit = table.get((f, t))
    if hit:
        return {"from": f, "to": t, "factor": str(hit.get("factor", "1")), "offset": str(hit.get("offset", "0")), "source": "builtin_unit_table"}
    rev = table.get((t, f))
    if rev:
        try:
            factor = _to_decimal(rev.get("factor", "1"))
            offset = _to_decimal(rev.get("offset", "0"))
            if factor is None or factor == 0:
                return None
            inv = 1 / factor
            return {"from": f, "to": t, "factor": str(inv), "offset": str(-offset / factor), "source": "builtin_unit_table_inverse"}
        except Exception:
            return None
    return None


def _to_decimal(value: Any):
    from decimal import Decimal, InvalidOperation

    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def _convert_numeric(value: Any, from_u: str, to_u: str, table: Mapping[tuple[str, str], Mapping[str, Any]]) -> str | None:
    conv = _lookup_unit(from_u, to_u, table)
    if not conv:
        return None
    v = _to_decimal(value)
    if v is None:
        return None
    f = _to_decimal(conv.get("factor", "1"))
    o = _to_decimal(conv.get("offset", "0"))
    if f is None or o is None:
        return None
    return str(v * f + o)


# ---------------------------------------------------------------------------
# Workorder text collection
# ---------------------------------------------------------------------------


def collect_workorder_texts(case_data: Any, profile: Mapping[str, Any] | None, case_dir: Path) -> list[dict[str, str]]:
    """Collect explicit workorder/instruction text from case.json and files.

    ``task.md`` is intentionally not included: it is generic task prose and
    often mentions hypothetical operations.  Only fields/files that look like a
    workorder or cleaning instructions are used.
    """
    out: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(source: str, value: Any) -> None:
        text = _as_text(value)
        if not text.strip():
            return
        key = re.sub(r"\s+", " ", text).strip()
        # A manifest often stores "workorder": "workorder.md" rather than the
        # prose itself.  The file is read below from profile.files; do not turn
        # the filename into a prose instruction.
        if source.startswith("case.json") and len(key) < 160 and re.match(r"^[\w./\\-]+\.(?:md|txt|json|ya?ml|csv|tsv)$", key, flags=re.I):
            return
        if key in seen:
            return
        seen.add(key)
        out.append({"source": source, "text": text.strip()})

    def add_ref(source: str, value: Any) -> None:
        """Resolve a workorder field that may hold prose, a list, or a file path."""
        if isinstance(value, (list, tuple)):
            for item in value:
                add_ref(source, item)
            return
        if isinstance(value, str):
            token = value.strip()
            if token and len(token) < 260 and re.match(r"^[\w./\\ -]+\.(?:md|txt|json|ya?ml|csv|tsv)$", token, flags=re.I):
                p = Path(token)
                if not p.is_absolute():
                    p = case_dir / p
                if p.exists() and p.is_file():
                    try:
                        add(str(p.name), p.read_text(encoding="utf-8-sig"))
                    except Exception:
                        try:
                            add(str(p.name), p.read_bytes().decode("utf-16"))
                        except Exception:
                            pass
                    return
        add(source, value)

    if isinstance(case_data, Mapping):
        for key in ("workorder", "work_order", "cleaning_workorder", "cleaning_work_order", "instructions", "cleaning_instructions", "clean_instructions"):
            if key in case_data:
                add_ref(f"case.json:{key}", case_data.get(key))
        # Nested workorder objects (many benchmark manifests place it under
        # task/workorder); only string/list-of-string values are useful here.
        for path, value in _walk(case_data):
            leaf = path.split("/")[-1].casefold()
            if any(tok in leaf for tok in ("workorder", "work_order", "cleaning_instruction", "instructions")):
                if isinstance(value, str):
                    add(f"case.json:{path}", value)

    if profile:
        for cand in profile.get("workorder_candidates") or []:
            path = str(cand.get("path") or "case.json")
            value = cand.get("value")
            if isinstance(value, str):
                add(f"case.json:{path}", value)
        for f in profile.get("files") or []:
            name = Path(str(f.get("path") or "")).name.casefold()
            if not re.search(r"work[ _-]?order|cleaning[ _-]?instruction|clean[ _-]?instruction|instructions?\.", name):
                continue
            if f.get("is_example") or f.get("is_case_manifest"):
                continue
            suffix = Path(name).suffix.casefold()
            if suffix not in {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv"}:
                continue
            path = case_dir / str(f.get("path"))
            if not path.exists():
                continue
            try:
                raw = path.read_bytes()
                text = raw.decode("utf-8-sig")
            except Exception:
                try:
                    from importlib import import_module

                    text = raw.decode("utf-16")
                except Exception:
                    try:
                        text = raw.decode("latin-1")
                    except Exception:
                        continue
            # JSON/YAML workorders should be interpreted as their text content;
            # structured rules are already handled by the main engine.
            add(str(f.get("path")), text)

    return out


def _walk(value: Any, prefix: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, Mapping):
        for k, v in value.items():
            p = f"{prefix}/{k}" if prefix else str(k)
            yield p, v
            yield from _walk(v, p)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            p = f"{prefix}/{i}" if prefix else str(i)
            yield p, v
            yield from _walk(v, p)


# ---------------------------------------------------------------------------
# Field matching
# ---------------------------------------------------------------------------


def _field_lookup(columns: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for spec in columns:
        if not isinstance(spec, Mapping):
            continue
        name = _as_text(spec.get("name"))
        if not name:
            continue
        src = spec.get("source")
        if isinstance(src, (list, tuple)):
            srcs = [_as_text(x) for x in src]
        elif src is None:
            srcs = []
        else:
            srcs = [_as_text(src)]
        aliases = {name, *srcs}
        # Use descriptive labels / dictionary source names too.
        for key in ("label", "title", "display_name", "description"):
            if spec.get(key):
                aliases.add(_as_text(spec[key]))
        norm_aliases = {_loose_key(a) for a in aliases if _as_text(a).strip()}
        out.append({"name": name, "spec": spec, "srcs": srcs, "aliases": aliases, "norm_aliases": norm_aliases})
    return out


def _match_field(token: str, fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Map a workorder token (e.g. 'canonical unit') to plan fields."""
    raw = _norm_text(token)
    t = _loose_key(raw)
    if not t:
        return []
    # Remove common descriptive prefixes/suffixes.
    candidates = {t}
    for pre in ("normalized", "normalised", "normalize", "canonical", "the", "all", "valuesof", "valueof", "values", "value", "column", "field", "metric"):
        if t.startswith(pre):
            candidates.add(t[len(pre):])
    for suf in ("column", "field", "values", "value"):
        if t.endswith(suf):
            candidates.add(t[: -len(suf)])
    candidates.discard("")
    # "canonical unit" / "normalized unit" means the output unit field (which
    # is usually a constant such as mg/L), not the raw source-unit column.
    if re.search(r"(?:canonical|normalised|normalized|规范|统一)unit", t):
        const_units = [f for f in fields if (f["spec"].get("constant") is not None and ("unit" in _loose_key(f["name"]) or f["spec"].get("role") == "unit"))]
        if const_units:
            return const_units
        unit_fields = [f for f in fields if "unit" in _loose_key(f["name"]) and "original" not in _loose_key(f["name"]) and "source" not in _loose_key(f["name"])]
        if unit_fields:
            return unit_fields
    matches: list[dict[str, Any]] = []
    for f in fields:
        if candidates & f["norm_aliases"]:
            matches.append(f)
    if matches:
        return matches
    # Token overlap / substring fallback, only when unambiguous.
    for f in fields:
        for c in candidates:
            if len(c) >= 3 and any(c == a or (len(a) >= 4 and (c in a or a in c)) for a in f["norm_aliases"]):
                matches.append(f)
                break
    # Semantic aliases.
    if not matches:
        low = t.casefold()
        if any(w in low for w in ("sampleid", "sample", "specimen", "subject", "participant", "patient", "样品", "样本")):
            matches = [f for f in fields if re.search(r"(sample|specimen|subject|participant|patient|sampleid|样品|样本)", _loose_key(f["name"]) + " " + " ".join(_loose_key(s) for s in f["srcs"]))]
        elif any(w in low for w in ("analyte", "metric", "parameter", "indicator", "分析物", "指标")):
            matches = [f for f in fields if re.search(r"(analyte|metric|parameter|indicator|分析物|指标)", _loose_key(f["name"]) + " " + " ".join(_loose_key(s) for s in f["srcs"]))]
        elif low in {"unit", "units", "canonicalunit", "canonicalunits", "单位"} or "canonicalunit" in low:
            matches = [f for f in fields if "unit" in _loose_key(f["name"]) or f["spec"].get("role") == "unit" or "unit" in " ".join(_loose_key(s) for s in f["srcs"])]
        elif any(w in low for w in ("date", "time", "timestamp", "日期", "时间")):
            matches = [f for f in fields if re.search(r"(date|time|timestamp|日期|时间)", _loose_key(f["name"]) + " " + " ".join(_loose_key(s) for s in f["srcs"]))]
        elif any(w in low for w in ("batch", "lot", "批次", "批号")):
            matches = [f for f in fields if re.search(r"(batch|lot|批次|批号)", _loose_key(f["name"]) + " " + " ".join(_loose_key(s) for s in f["srcs"]))]
    # Prefer non-constant fields (a constant key carries no distinguishing info).
    if matches:
        nonconst = [f for f in matches if f["spec"].get("constant") is None]
        return nonconst or matches[:1]
    return []


def _numeric_fields(fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for f in fields:
        spec = f["spec"]
        if spec.get("constant") is not None:
            continue
        t = _as_text(spec.get("type")).casefold()
        # Fields whose target type is unknown are still candidates if numeric-like.
        if t in {"number", "integer", "int", "float", "decimal", "numeric", "auto", ""}:
            out.append(f)
    return out


def _field_unit(f: Mapping[str, Any]) -> tuple[str | None, dict[str, Any] | None, str]:
    """Return (source_unit, target_unit_spec, description)."""
    spec = f["spec"]
    unit = spec.get("unit")
    if isinstance(unit, Mapping):
        src = unit.get("from")
        if src is None and unit.get("from_column"):
            src = None
        to = unit.get("to")
        return (_as_text(src) if src else None), unit, _as_text(to)
    if isinstance(unit, str):
        return unit, None, ""
    if spec.get("unit_source"):
        return _as_text(spec.get("unit_source")), None, ""
    return None, None, ""


def _find_unit_column(fields: Sequence[Mapping[str, Any]], target: Mapping[str, Any]) -> str | None:
    """Find a raw/source-unit column that can drive row-wise conversion."""
    candidates: list[tuple[int, str]] = []
    for f in fields:
        if f["name"] == target["name"]:
            continue
        spec = f["spec"]
        if spec.get("constant") is not None:
            continue
        name = _loose_key(f["name"])
        source_text = " ".join(_loose_key(s) for s in f["srcs"])
        is_unit = spec.get("role") == "unit" or str(spec.get("type")).casefold() == "unit" or "unit" in name or "unit" in source_text
        if not is_unit:
            continue
        if any(w in name for w in ("canonical", "normalized", "normalised", "target", "output")):
            continue
        if spec.get("type") == "unit" or any(w in name for w in ("original", "raw", "source", "input")):
            candidates.append((0, f["name"]))
        else:
            candidates.append((1, f["name"]))
    candidates.sort()
    return candidates[0][1] if candidates else None


def _unit_factors_for_target(target: str, from_u: str, hint: Mapping[str, Any] | None, table: Mapping[tuple[str, str], Mapping[str, Any]]) -> dict[str, dict[str, str]]:
    factors: dict[str, dict[str, str]] = {}
    for (fu, tu), meta in table.items():
        if tu == target:
            factors[fu] = {"factor": str(meta.get("factor", "1")), "offset": str(meta.get("offset", "0") or "0"), "to": target}
    factors.setdefault(target, {"factor": "1", "offset": "0", "to": target})
    if hint:
        factors[from_u] = {"factor": str(hint.get("factor", "1")), "offset": str(hint.get("offset", "0") or "0"), "to": target}
    return factors


def _field_mentions_unit(f: Mapping[str, Any], unit: str) -> bool:
    u = _normalize_unit(unit)
    if not u:
        return False
    src, unit_spec, target = _field_unit(f)
    if src and _normalize_unit(src) == u:
        return True
    if target and _normalize_unit(target) == u:
        return True
    if unit_spec:
        factors = unit_spec.get("factors")
        if isinstance(factors, Mapping):
            for k in factors:
                if _normalize_unit(k) == u:
                    return True
        if unit_spec.get("from_column"):
            # The actual unit values are in data, so this is only an
            # indication; callers must be more careful with these.
            return True
    text = " ".join([f["name"], *f["srcs"]])
    return bool(re.search(r"(?<![A-Za-z0-9])" + re.escape(unit) + r"(?![A-Za-z0-9])", text))


# ---------------------------------------------------------------------------
# Feature extraction
# ---------------------------------------------------------------------------

_UNIT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18}(?:/[A-Za-zµμ°%0-9^·.³²⁻\-]{1,12})?)(?![A-Za-z0-9])"
)


def _unit_tokens_in(text: str) -> list[str]:
    """Find unit-like tokens, preferring known units."""
    known = {"mg/L", "µg/mL", "µg/L", "ng/mL", "ng/L", "mg/dL", "µg/dL", "g/L", "g/dL", "mg/mL", "mol/L", "mmol/L", "µmol/L", "µM", "mM", "mg/kg", "µg/kg", "ng/kg", "g/kg", "mg/g", "µg/g", "ng/g", "mg/100mL", "µg/m3", "mg/m3", "ng/m3", "ppm", "ppb", "°C", "K", "%"}
    norm_known = {_normalize_unit(u) for u in known}
    found: list[str] = []
    for m in _UNIT_TOKEN_RE.finditer(text):
        tok = m.group(1)
        # Strip punctuation at the end; reject plain words (e.g. "value", "and").
        tok = tok.strip(".,;:()[]")
        if not tok:
            continue
        norm = _normalize_unit(tok)
        if norm in norm_known or re.search(r"(?:^|/)(?:mg|µg|μg|ug|ng|g|kg|mL|L|dL|µL|uL|mM|M|mol|mmol|µmol|umol)(?:/|$)", tok):
            if norm not in found:
                found.append(norm)
        elif re.search(r"[µμ°%]", tok):
            if norm not in found:
                found.append(norm)
    # Keep longest known units first.
    found.sort(key=len, reverse=True)
    return found


def _find_conversion_factor_text(text: str, from_u: str, to_u: str) -> dict[str, str] | None:
    """Find explicit equations like '1 µg/mL = 1 mg/L' or 'multiply by 0.001'."""
    text = _norm_text(text)
    # equation 1 <unitA> = <num> <unitB>; tolerate optional per-volume decimals.
    eq = re.search(
        r"(?:1\s*)?" + re.escape(from_u) + r"\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*" + re.escape(to_u),
        text,
        flags=re.I,
    )
    if eq:
        return {"factor": eq.group(1), "offset": "0", "source": "workorder_equation"}
    # convert with explicit factor: "multiply by 0.001" in conversion clause
    mul = re.search(r"(?:multiply|times|factor(?:\s+of)?|乘以|系数(?:为)?)\s*(?:by\s*)?([0-9]+(?:\.[0-9]+)?)", text, flags=re.I)
    if mul:
        return {"factor": mul.group(1), "offset": "0", "source": "workorder_factor"}
    return None


def _extract_unit_conversions(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    numeric = _numeric_fields(fields)
    cue = re.compile(r"(?i)\bconvert|\bconversion\b|\bconvert(?:ed|ing)?\b|\bre-?express\b|\bnormalize\s+units?\b|\bunit\s+conversion\b|\bstandardiz\w*|\bcanonical\s+unit|换算|转换|统一单位|单位换算|改为")
    for clause in clauses:
        clause_units = _unit_tokens_in(clause)
        bare_unit_pair = bool(re.search(r"\bunits?\b", clause, re.I) and len(clause_units) >= 2 and re.search(r"\b(?:to|into)\b|->|→", clause, re.I))
        if not cue.search(clause) and not bare_unit_pair:
            continue
        units = _unit_tokens_in(clause)
        if len(units) < 2:
            continue
        # Determine from/to: prefer the pair around "to"/"into"/"->"/"→"/"为"/"成".
        from_u, to_u = None, None
        pair = re.search(r"(?i)(?:from\s+)?(?P<a>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.\-]{0,24})\s*(?:to|into|->|→|=>|为|成)\s*(?P<b>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.\-]{0,24})", clause)
        if pair:
            a, b = _normalize_unit(pair.group("a")), _normalize_unit(pair.group("b"))
            if a in units and b in units:
                from_u, to_u = a, b
        if not from_u:
            # Choose the first two known units in order; usually from then to.
            from_u, to_u = units[0], units[1]
        if not from_u or not to_u or from_u == to_u:
            continue
        # Identify target field(s) from explicit field names in the clause.
        explicit_fields: list[dict[str, Any]] = []
        # Phrases: "convert value from", "convert the value", "values of <field>",
        # "convert <field> to", "for <field>".
        field_phrases = [
            r"(?i)(?:convert|conversion\s+of|re-?express|normalize|convert(?:ing)?)\s+(?:the\s+)?(?P<f>[A-Za-z0-9_ \-]{2,40}?)\s+(?:from|to|into)\b",
            r"(?i)(?:values?|measurements?|concentrations?)\s+of\s+(?P<f>[A-Za-z0-9_ \-]{2,40})",
            r"(?i)\bfor\s+(?:the\s+)?(?P<f>[A-Za-z0-9_ \-]{2,40}?)(?:\s+(?:field|column|metric|values?))?\b",
            r"(?i)(?:将|把)\s*(?P<f>[^，。；,;]{1,30}?)\s*(?:从|由).*?(?:换算|转换|统一)",
        ]
        for pat in field_phrases:
            for m in re.finditer(pat, clause):
                tok = _norm_text(m.group("f"))
                if not tok or tok.casefold() in {"the", "all", "values", "value", "this", "these"}:
                    continue
                explicit_fields.extend(_match_field(tok, fields))
        explicit_fields = _unique_fields(explicit_fields)
        # Remove fields whose name is actually a unit token (e.g. "convert mg/L to ...").
        explicit_fields = [f for f in explicit_fields if _loose_key(f["name"]) not in {_loose_key(u) for u in units}]
        target_fields: list[dict[str, Any]] = []
        if explicit_fields:
            target_fields = explicit_fields
        else:
            # Global instruction: apply to numeric fields whose declared/header
            # unit matches the source unit, or to a single numeric field.
            for f in numeric:
                if _field_mentions_unit(f, from_u):
                    target_fields.append(f)
            if not target_fields and len(numeric) == 1:
                target_fields = numeric[:1]
            if not target_fields:
                # If the sentence explicitly says "values" and only one target
                # unit is present across numeric fields, those fields are the
                # intended ones.
                target_fields = [f for f in numeric if _field_mentions_unit(f, to_u) and _field_mentions_unit(f, from_u)]
        if not target_fields:
            out.append({"from": from_u, "to": to_u, "field": None, "unresolved": True, "clause": clause, "reason": "no matching target field"})
            continue
        explicit_factor = _find_conversion_factor_text(clause, from_u, to_u)
        for f in target_fields:
            out.append({"from": from_u, "to": to_u, "field": f["name"], "source": "workorder:unit", "factor_hint": explicit_factor, "clause": clause})
    return _dedupe_conversions(out)


def _unique_fields(fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out = []
    for f in fields:
        if f["name"] in seen:
            continue
        seen.add(f["name"])
        out.append(f)
    return out


def _dedupe_conversions(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen = set()
    for item in items:
        key = (item.get("field"), item.get("from"), item.get("to"), bool(item.get("unresolved")))
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(item))
    return out


def _extract_duplicates(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    dedup_cue = re.compile(r"(?i)deduplicat\w*|de-?duplicat\w*|\bdedupe\b|drop\s+(?:the\s+)?duplicates?|remove\s+(?:the\s+)?duplicates?|eliminate\s+(?:the\s+)?duplicates?|duplicate\s+(?:records?|rows?|entries?)|unique\s+(?:on|by)|primary\s+key|duplicate\s+key|one\s+(?:row|record)\s+per|去重|主键|唯一键|重复记录|每个.*(?:一条|一行)")
    keep_re = re.compile(r"(?i)\bkeep\s+(?P<k>first|last|best|most\s+complete|the\s+most\s+complete)\b|\bretain\s+(?P<k2>first|last|best|most\s+complete)\b|first\s+(?:source[- ]order\s+)?(?:record|occurrence|row)|last\s+(?:source[- ]order\s+)?(?:record|occurrence|row)|保留\s*(?P<k3>第一|首|最后|最完整)")
    for clause in clauses:
        if not dedup_cue.search(clause):
            continue
        low = clause.casefold()
        if re.search(r"(?i)\bonly\s+if\s+explicitly\s+asked\b|only\s+when\s+explicitly", clause):
            # "deduplicate only if explicitly asked" is a conditional, not an
            # instruction.  The default flag-only behavior is correct.
            return {"enabled": True, "action": "flag", "key": [], "keep": "first", "source": "workorder:no_automatic_dedupe", "clause": clause}
        # Exact/full-row duplicate removal needs no key column.
        if re.search(r"(?i)exact\s+duplicate|full[-\s]?row\s+duplicate|duplicate\s+rows?\s+exactly|完全相同|整行重复|重复行完全", clause):
            action = "drop" if re.search(r"(?i)remove|drop|delete|deduplicat|dedupe|eliminate|删除|去除|去重", clause) else "flag"
            if re.search(r"(?i)flag|report|标识|报告", clause) and not re.search(r"(?i)remove|drop|delete|删除|去除", clause):
                action = "flag"
            return {"enabled": True, "action": action, "key": [], "exact": True, "keep": "first", "casefold": True, "allow_missing_in_key": False, "source": "workorder:exact_dedupe", "clause": clause}
        key_text = _dedupe_key_text(clause)
        if not key_text:
            continue
        key_fields: list[dict[str, Any]] = []
        for tok in _split_key_tokens(key_text):
            matched = _match_field(tok, fields)
            if matched:
                # Constant unit fields do not distinguish records but may be
                # part of a normalized composite key; keep nonconstant only.
                nonconst = [f for f in matched if f["spec"].get("constant") is None]
                key_fields.extend(nonconst or matched[:1])
        key_fields = _unique_fields(key_fields)
        if not key_fields:
            return {"enabled": True, "action": "flag", "key": [], "keep": "first", "source": "workorder:unresolved_key", "clause": clause, "unresolved": True, "key_text": key_text}
        # "Identify/check/report duplicates" is not permission to delete.
        # Only an explicit deduplicate/drop/remove/keep-one verb implies drop.
        action = "flag"
        if re.search(r"(?i)deduplicat\w*|de-?duplicat\w*|\bdedupe\b|\bdrop\b|\bremove\b|\beliminate\b|\bkeep\s+one\b|one\s+(?:row|record)\s+per|unique\s+(?:on|by)|去重|保留一条|删除重复", clause):
            action = "drop"
        if re.search(r"(?i)\bflag\s+only\b|\breport\s+only\b|only\s+report\b|do\s+not\s+(?:drop|remove|delete)\b|never\s+(?:drop|remove|delete)\b|仅标记|只报告|不删除|不要删除", clause):
            action = "flag"
        keep = "first"
        m = keep_re.search(clause)
        if m:
            k = (m.group("k") or m.group("k2") or m.group("k3") or "").casefold()
            if k.startswith("last") or k == "最后":
                keep = "last"
            elif k.startswith("best") or "complete" in k or k == "最完整":
                keep = "best"
        if re.search(r"(?i)most\s+complete|fewest\s+missing|least\s+missing|最多非空|最完整|缺失最少", clause):
            keep = "best"
        return {"enabled": True, "action": action, "key": [f["name"] for f in key_fields], "keep": keep, "casefold": True, "allow_missing_in_key": False, "source": "workorder:dedupe", "clause": clause, "key_text": key_text}
    return None


def _dedupe_key_text(clause: str) -> str | None:
    # Find the segment after the dedup verb/preposition.
    patterns = [
        r"(?i)(?:deduplicat\w*|de-?duplicat\w*|dedupe|unique)\s+(?:on|by|using|with)\s+(?P<keys>[^.;\n]+)",
        r"(?i)(?:drop|remove|eliminate|identify|check|flag)\s+(?:the\s+)?duplicate\s+(?:records?|rows?|entries?)\s+(?:on|by|using|with)\s+(?P<keys>[^.;\n]+)",
        r"(?i)(?:one|a\s+single)\s+(?:row|record)\s+(?:per|for\s+each)\s+(?P<keys>[^.;\n]+)",
        r"(?i)(?:primary\s+|unique\s+)?key(?:\s+is|\s+are)?\s*[:=]?\s*(?P<keys>[^.;\n]+)",
        r"(?i)duplicate\s+key(?:\s+is)?\s*[:=]?\s*(?P<keys>[^.;\n]+)",
        r"(?:按|基于|依据|主键(?:为|是)?)\s*(?P<keys>[^。；\n]+)",
    ]
    for pat in patterns:
        m = re.search(pat, clause)
        if not m:
            continue
        keys = m.group("keys")
        # Stop at "keeping"/"keep"/"retain"/"保留" (these describe the keeper rule).
        keys = re.split(r"(?i)\b(?:keeping|keep|retain|taking|prefer|preserving|保留|取|优先)\b|,?\s*keeping\b", keys, maxsplit=1)[0]
        keys = keys.strip(" :：,;；。")
        if keys:
            return keys
    return None


def _split_key_tokens(text: str) -> list[str]:
    # Keep names containing spaces (e.g. "canonical unit", "sample id") but
    # split on explicit separators and the word "and".
    t = _norm_text(text)
    t = re.sub(r"\bnormalized\b|\bnormalised\b", "", t, flags=re.I)
    parts = re.split(r"\s*(?:\+|,|，|、|/|\||;|；|\band\b|和|与)\s*", t, flags=re.I)
    out = []
    for p in parts:
        p = p.strip(" :：,;；。()[]{}")
        if p:
            out.append(p)
    return out


def _extract_qc(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]], unit_table: Mapping[tuple[str, str], Mapping[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    qc_out: list[dict[str, Any]] = []
    lod_out: list[dict[str, Any]] = []
    numeric = _numeric_fields(fields)
    field_aliases = {_loose_key(f["name"]) for f in fields} | {_loose_key(s) for f in fields for s in f["srcs"]}
    qc_cue = re.compile(r"(?i)\bQC\b|quality control|outside|out\s+of\s+(?:range|bounds?)|acceptable\s+range|valid\s+range|physical\s+(?:range|limits?)|flag\s+values?|must\s+be\s+(?:between|within)|bounds?|limits?|\bLOD\b|\bLOQ\b|detection\s+limit|quantification\s+limit|for\s+[A-Za-z][A-Za-z0-9_.+\-]{0,20}\s+(?:use|apply|set|accept)|质控|超出|范围|上下限|检出限")
    range_re = re.compile(r"(?P<min>-?\d+(?:\.\d+)?)\s*(?:-|~|to|and|\.\.|至|到)\s*(?P<max>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?")
    bracket_re = re.compile(r"\[\s*(?P<min>-?\d+(?:\.\d+)?)\s*[,，;；]\s*(?P<max>-?\d+(?:\.\d+)?)\s*\]\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?")
    one_re = [
        (re.compile(r"(?i)(?:outside|above|greater\s+than|over|>|超过|高于)\s*(?P<num>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?"), "max"),
        (re.compile(r"(?i)(?:below|under|less\s+than|lower\s+than|<|低于|小于)\s*(?P<num>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?"), "min"),
    ]
    lod_re = re.compile(r"(?i)(?:below|under|<|less\s+than|低于|小于)\s*(?P<lod>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?[^.;\n]{0,80}(?:LOD|detection\s+limit|检出限)")
    lod_assign_re = re.compile(r"(?i)(?:LOD|LOQ|detection\s+limit|quantification\s+limit|检出限)\s*(?:=|is|of|:|：)?\s*(?P<lod>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?")
    for clause in clauses:
        if not qc_cue.search(clause):
            continue
        low = clause.casefold()
        scope_m = re.search(r"(?i)\bfor\s+([A-Za-z][A-Za-z0-9_.+\-]{1,20})\b", clause)
        scope_fields = _match_field(scope_m.group(1), fields) if scope_m else []
        scoped_metric = bool(
            scope_m
            and not scope_fields
            and _loose_key(scope_m.group(1)) not in field_aliases
            and scope_m.group(1).casefold() not in {"each", "every", "all", "the", "values", "value", "rows", "row"}
        )
        unit_tokens = _unit_tokens_in(clause)
        # Field context: direct named fields in the clause; otherwise infer.
        explicit: list[dict[str, Any]] = []
        for f in fields:
            if re.search(r"(?<![A-Za-z0-9])" + re.escape(f["name"]) + r"(?![A-Za-z0-9])", clause, flags=re.I):
                explicit.append(f)
        if not explicit:
            for m in re.finditer(r"(?i)\bfor\s+(?:the\s+)?([A-Za-z0-9_.+\- ]{2,40}?)(?:\s+(?:field|column|metric|values?))?\b", clause):
                explicit.extend(_match_field(m.group(1), fields))
        explicit = _unique_fields(explicit)
        # QC / LOD rules only make sense for numeric/auto fields.
        explicit = [f for f in explicit if f in numeric]
        if scoped_metric:
            # Metric-scoped clauses are handled by row_rules (metric/analyte
            # selector); applying the bound to every row would be wrong.
            explicit = []
        # QC range (including Python-list style [min, max])
        rng = range_re.search(clause) or bracket_re.search(clause)
        if rng:
            mn, mx = rng.group("min"), rng.group("max")
            unit = _normalize_unit(str(rng.group("unit") or "").strip(".,;:()[]")) if rng.group("unit") else ""
            targets = explicit or ([] if scoped_metric else _infer_numeric_targets(numeric, unit, clause))
            if not targets:
                if not scoped_metric:
                    qc_out.append({"field": None, "min": mn, "max": mx, "unit": unit, "unresolved": True, "clause": clause, "reason": "no matching numeric field"})
                continue
            on_violation = _qc_action(clause)
            for f in targets:
                qc_out.append({"field": f["name"], "min": mn, "max": mx, "unit": unit, "on_violation": on_violation, "source": "workorder:qc", "clause": clause})
            continue
        # One-sided QC conditions.
        matched_one = False
        for pat, kind in one_re:
            m = pat.search(clause)
            if not m:
                continue
            val = m.group("num")
            unit = _normalize_unit(str(m.group("unit") or "").strip(".,;:()[]")) if m.group("unit") else ""
            targets = explicit or ([] if scoped_metric else _infer_numeric_targets(numeric, unit, clause))
            if not targets:
                if not scoped_metric:
                    qc_out.append({"field": None, kind: val, "unit": unit, "unresolved": True, "clause": clause, "reason": "no matching numeric field"})
                matched_one = True
                continue
            on_violation = _qc_action(clause)
            for f in targets:
                qc_out.append({"field": f["name"], kind: val, "unit": unit, "on_violation": on_violation, "source": "workorder:qc", "clause": clause})
            matched_one = True
        if matched_one:
            continue
        # LOD rule in the same clause, if present.
        lod_m = lod_re.search(clause) or lod_assign_re.search(clause)
        if lod_m:
            val = lod_m.group("lod")
            unit = _normalize_unit(str(lod_m.group("unit") or "").strip(".,;:()[]")) if lod_m.group("unit") else ""
            targets = explicit or ([] if scoped_metric else _infer_numeric_targets(numeric, unit, clause))
            for f in targets:
                lod_out.append({"field": f["name"], "lod": val, "unit": unit, "source": "workorder:lod", "clause": clause})
    return _dedupe_rules(qc_out), _dedupe_rules(lod_out)


def _infer_numeric_targets(numeric: Sequence[Mapping[str, Any]], unit: str, clause: str) -> list[dict[str, Any]]:
    if unit:
        hits = [f for f in numeric if _field_mentions_unit(f, unit)]
        if hits:
            return hits
    # Explicit "values" + a single numeric field.
    if len(numeric) == 1:
        return list(numeric)
    # If exactly one numeric field has a target unit matching a unit in clause.
    unit_tokens = _unit_tokens_in(clause)
    for u in unit_tokens:
        hits = [f for f in numeric if _field_mentions_unit(f, u)]
        if hits:
            return hits
    return []


def _qc_action(clause: str) -> str:
    low = clause.casefold()
    if re.search(r"cap|clamp|winsor|盖帽|截断|封顶", low):
        return "cap"
    if re.search(r"\bblank\b|set\b.{0,40}\bto\s+missing\b|nullify|blank\s+out|置空|设为缺失|设为\s*空", low):
        return "blank"
    if re.search(r"\bflag\b|\bmark\b|\bretain\b|\bkeep\b|\breport\b|\bnot\s+(?:delete|drop|remove|blank)|do\s+not\s+(?:delete|drop|remove)|标记|保留", low):
        return "keep"
    # When a workorder only declares bounds/QC limits without an action,
    # treat out-of-range values as invalid (blank) rather than keeping them;
    # this mirrors the organizer's "do not impute missing/invalid source" rule.
    return "blank"


def _dedupe_rules(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    seen = set()
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(item))
    return out


def _extract_outliers(clauses: Sequence[str]) -> dict[str, Any] | None:
    cue = re.compile(r"(?i)\boutlier|robust\s+outlier|IQR|interquartile|z[- ]?score|\banomal(?:y|ies)\b|离群|异常值")
    for clause in clauses:
        if not cue.search(clause):
            continue
        low = clause.casefold()
        if re.search(r"remove|exclude|delete|drop|剔除|删除", low) and not re.search(r"flag|mark|report|标记|保留|not\s+delete|never\s+delete", low):
            return {"enabled": True, "action": "drop", "unresolved": True, "source": "workorder:outlier", "clause": clause, "reason": "statistical outlier removal is not silently implemented; flag by default"}
        if re.search(r"cap|winsor|clamp|盖帽|截断", low):
            return {"enabled": True, "action": "cap", "unresolved": True, "source": "workorder:outlier", "clause": clause, "reason": "statistical outlier winsorisation is not silently implemented; flag by default"}
        return {"enabled": True, "action": "flag", "flag_only": True, "source": "workorder:outlier", "clause": clause}
    return None


def _extract_missing_tokens(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    cue = re.compile(r"(?i)treat|consider|missing|sentinel|LOD|not detected|缺失|未检测|检出限")
    for clause in clauses:
        if not cue.search(clause):
            continue
        # Quoted/backticked tokens and obvious sentinel numbers.
        tokens: list[str] = []
        tokens.extend(re.findall(r"[`'\"“”‘’]([^`'\"“”‘’]{1,24})[`'\"“”‘’]", clause))
        tokens.extend(re.findall(r"(?<![A-Za-z0-9])(-\d{2,}(?:\.\d+)?|<\s*\d+(?:\.\d+)?|ND|N\.D\.|NA|N/A|BDL|BLQ|n\.m\.|N\.M\.)(?![A-Za-z0-9])", clause, flags=re.I))
        cleaned = []
        for tok in tokens:
            tok = tok.strip()
            if not tok or tok.casefold() in {"first", "last", "keep"}:
                continue
            if tok not in cleaned:
                cleaned.append(tok)
        if cleaned:
            # Optional per-field scope: "Treat 'tr' in value as below LOD",
            # "for PM2.5 treat ND as missing".
            scope_field: str | None = None
            scope_match = re.search(r"(?i)\b(?:in|for)\s+(?:the\s+)?(?P<field>[A-Za-z_][A-Za-z0-9_ \-]{1,35}?)(?:\s+(?:as|is|are|to)\b|[.;,，；]|$)", clause)
            if scope_match:
                mf = _match_field(scope_match.group("field"), fields)
                nonconst = [f for f in mf if f["spec"].get("constant") is None]
                if nonconst:
                    scope_field = nonconst[0]["name"]
            out.append({"tokens": cleaned, "clause": clause, "field": scope_field})
    return out


def _extract_row_rules(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Extract per-metric row-level QC/unit rules for long tables.

    Example: ``For PM2.5 use 0-500 µg/m3; for PM10 use 0-150 µg/m3.``
    Only applies when a metric-like selector column and a value-like numeric
    field can be identified; otherwise returns None and the clause remains
    unresolved.
    """
    selector = None
    for f in fields:
        text = f["name"] + " " + " ".join(f["srcs"])
        if re.search(r"(?i)\b(metric|analyte|pollutant|parameter|constituent|variable|indicator)\b|分析物|指标|污染物", text):
            selector = f["name"]
            break
    if not selector:
        return None
    numeric = _numeric_fields(fields)
    if not numeric:
        return None
    target = None
    for f in numeric:
        text = f["name"] + " " + " ".join(f["srcs"])
        if re.search(r"(?i)\b(value|measurement|concentration|result|reading|level)\b|浓度|测定值|结果", text):
            target = f["name"]
            break
    if target is None and len(numeric) == 1:
        target = numeric[0]["name"]
    if target is None:
        return None
    field_names = {_loose_key(f["name"]) for f in fields}
    field_names |= {_loose_key(s) for f in fields for s in f["srcs"]}
    rules: dict[str, dict[str, Any]] = {}
    used_clauses: list[str] = []
    range_re = re.compile(
        r"(?i)\bfor\s+(?P<metric>[A-Za-z][A-Za-z0-9_.+\-]{0,20})\b[^.;\n]{0,40}?"
        r"(?P<min>-?\d+(?:\.\d+)?)\s*(?:-|–|~|to|~|至)\s*(?P<max>-?\d+(?:\.\d+)?)\s*"
        r"(?P<unit>[A-Za-zµμ°%][A-Za-zµμ°%0-9^/*·.³²⁻\-]{0,18})?"
    )
    for clause in clauses:
        for m in range_re.finditer(clause):
            metric = _norm_text(m.group("metric"))
            if not metric or _loose_key(metric) in field_names or metric.casefold() in {"each", "every", "all", "the", "values", "value", "rows", "row", "any"}:
                continue
            qc: dict[str, Any] = {"min": m.group("min"), "max": m.group("max")}
            if m.group("unit"):
                qc["unit"] = _normalize_unit(m.group("unit").strip(".,;:()[]"))
            qc["on_violation"] = _qc_action(clause)
            rules.setdefault(metric, {"field": target, "qc": qc, "source": "workorder:metric_rule", "clause": clause})
            used_clauses.append(clause)
    if not rules:
        return None
    return {"selector": selector, "default_field": target, "rules": rules, "source": "workorder:metric_rules", "clause": used_clauses[0], "clauses": used_clauses}


def _extract_precision(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    pats = [
        r"(?i)round\s+(?:values?|numbers?|measurements?)?\s*(?:to\s+)?(?P<n>\d+)\s+decimal\s+places?",
        r"(?i)(?P<n>\d+)\s+decimal\s+places?",
        r"(?i)precision\s*(?:of|=|:|：)?\s*(?P<n>\d+)\s*(?:decimal\s+places?)?",
        r"保留\s*(?P<n>\d+)\s*位小数",
        r"小数位(?:数)?\s*(?:为|是|:|：)?\s*(?P<n>\d+)",
    ]
    for clause in clauses:
        for pat in pats:
            m = re.search(pat, clause)
            if not m:
                continue
            n = int(m.group("n"))
            if n < 0 or n > 8:
                continue
            # Apply to explicitly named numeric fields, otherwise all numeric fields.
            targets: list[dict[str, Any]] = []
            for f in fields:
                if f["spec"].get("constant") is not None:
                    continue
                if re.search(r"(?<![A-Za-z0-9])" + re.escape(f["name"]) + r"(?![A-Za-z0-9])", clause, flags=re.I):
                    targets.append(f)
            if not targets:
                targets = _numeric_fields(fields)
            if targets:
                return {"precision": n, "fields": [f["name"] for f in targets], "clause": clause}
    return None


def _extract_format_options(clauses: Sequence[str]) -> dict[str, Any] | None:
    for clause in clauses:
        low = clause.casefold()
        opts: dict[str, Any] = {}
        if re.search(r"(?i)comma\s+(?:as|for)\s+(?:the\s+)?decimal|decimal\s+(?:separator|mark|comma)\s*(?:is|:|=)?\s*[,，]|小数(?:点|分隔符).*逗号", clause):
            opts["decimal_sep"] = ","
        if re.search(r"(?i)(?:dot|period)\s+(?:as|for)\s+(?:the\s+)?decimal", clause):
            opts["decimal_sep"] = "."
        if re.search(r"(?i)comma\s+(?:as|for)\s+(?:the\s+)?thousands|thousands\s+separator\s*(?:is|:|=)?\s*[,，]|千分位.*逗号", clause):
            opts["thousands_sep"] = ","
        if opts:
            return {"options": opts, "clause": clause}
    return None


def _extract_output_columns(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    pats = [
        r"(?i)(?:output|cleaned|final|result|deliver(?:ed)?)\s+columns?\s*(?:are|is|:|：|=)\s*(?P<cols>[^.;\n]+)",
        r"(?i)(?:include|keep)\s+(?:only\s+)?(?:the\s+)?(?:following\s+)?columns?\s*(?:are|is|:|：|=)?\s*(?P<cols>[^.;\n]+)",
        r"(?i)columns?\s+(?:to\s+)?(?:output|include|keep)\s*(?:are|is|:|：|=)\s*(?P<cols>[^.;\n]+)",
        r"输出列(?:为|是|:|：)?\s*(?P<cols>[^。；\n]+)",
        r"只保留(?:以下)?(?:列|字段)(?:[:：]|为)?\s*(?P<cols>[^。；\n]+)",
    ]
    for clause in clauses:
        for pat in pats:
            m = re.search(pat, clause)
            if not m:
                continue
            raw = m.group("cols")
            raw = re.split(r"(?i)\b(?:and\s+)?(?:round|sort|preserve|keep|write|save|output|where|with)\b", raw)[0]
            tokens = [t.strip(" `'\"") for t in re.split(r"\s*(?:,|，|、|;|；|\||/|\band\b)\s*", raw, flags=re.I) if t.strip(" `'\"")]
            if not tokens:
                continue
            matched: list[str] = []
            missing: list[str] = []
            for tok in tokens:
                mf = _match_field(tok, fields)
                nonconst = [f for f in mf if f["spec"].get("constant") is None]
                use = nonconst or mf
                if use:
                    matched.append(use[0]["name"])
                else:
                    missing.append(tok)
            if missing:
                return {"fields": matched, "missing": missing, "clause": clause, "unresolved": True}
            if matched:
                return {"fields": matched, "clause": clause}
    return None


def _extract_row_filters(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Extract explicit 'keep only rows with sample_id' / 'drop rows with no X'."""
    patterns = [
        (r"(?i)keep\s+only\s+(?:the\s+)?rows?\s+(?:with|where|that\s+have|having)\s+(?:a\s+|an\s+|non[-\s]?empty\s+|valid\s+)?(?P<field>[A-Za-z0-9_ \-]{2,40})", "require"),
        (r"(?i)(?:drop|remove|exclude|delete)\s+(?:the\s+)?rows?\s+(?:with|where|that\s+have|having)\s+(?:a\s+|an\s+)?(?:missing|empty|blank|no)\s+(?P<field>[A-Za-z0-9_ \-]{2,40})", "require"),
        (r"(?i)(?:drop|remove|exclude|delete)\s+(?:the\s+)?rows?\s+(?:with|where)\s+(?P<field>[A-Za-z0-9_ \-]{2,40}?)\s+(?:is|are|=)\s+(?:missing|empty|blank|null|none)", "require"),
        (r"(?i)require\s+(?:a\s+)?(?:non[-\s]?empty\s+|valid\s+)?(?P<field>[A-Za-z0-9_ \-]{2,40}?)\s*(?:value|field)?\s*(?:for\s+every\s+row|on\s+every\s+row|per\s+row)", "require"),
        (r"(?:只保留|保留).*?(?:有|包含)\s*(?P<field>[^，。；,;\s]{1,30})", "require"),
        (r"(?:删除|丢弃|去掉).*?(?:缺少|缺失|为空|空白)\s*(?P<field>[^，。；,;\s]{1,30})", "require"),
    ]
    required: list[str] = []
    clauses_used: list[str] = []
    for clause in clauses:
        for pat, _kind in patterns:
            for m in re.finditer(pat, clause):
                raw = _norm_text(m.group("field"))
                # Trim trailing boilerplate words.
                raw = re.split(r"(?i)\b(?:rows?|records?|entries?|and|or|then|before|after|keeping|keep)\b", raw)[0].strip(" ,;：:")
                if not raw:
                    continue
                matched = _match_field(raw, fields)
                nonconst = [f for f in matched if f["spec"].get("constant") is None]
                if nonconst:
                    required.append(nonconst[0]["name"])
                    clauses_used.append(clause)
                break
    required = list(dict.fromkeys(required))
    if not required:
        return None
    return {"require_nonempty": required, "source": "workorder:row_filter", "clause": clauses_used[0] if clauses_used else ""}


def _extract_canonical_unit(clauses: Sequence[str], fields: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    cue = re.compile(r"(?i)canonical\s+unit|unit\s+column|report\s+.*\bunit\b|统一单位|单位列|规范单位")
    for clause in clauses:
        if not cue.search(clause):
            continue
        units = _unit_tokens_in(clause)
        if units:
            # In "Convert ug/mL to mg/L ... report a canonical unit column",
            # the canonical target is the last unit, not the source unit.
            out.append({"unit": units[-1], "clause": clause})
    return out


# ---------------------------------------------------------------------------
# Applying extraction results
# ---------------------------------------------------------------------------


def interpret_workorder(texts: Sequence[Mapping[str, str]], fields: Sequence[Mapping[str, Any]], unit_table: Mapping[tuple[str, str], Mapping[str, Any]] | None = None, additional_sources_present: bool = False, row_rules_present: bool = False) -> dict[str, Any]:
    unit_table = unit_table or _load_units()
    clauses: list[dict[str, str]] = []
    for block in texts:
        src = block.get("source") or "workorder"
        for c in _split_clauses(_as_text(block.get("text"))):
            if c:
                clauses.append({"source": src, "text": c})
    plain = [c["text"] for c in clauses]
    result: dict[str, Any] = {
        "schema_version": "science-clean-workorder/1",
        "sources": [b.get("source") for b in texts],
        "clauses": clauses,
        "unit_conversions": [],
        "duplicates": None,
        "qc_rules": [],
        "lod_rules": [],
        "outliers": None,
        "missing_tokens": [],
        "canonical_unit": [],
        "row_filters": None,
        "row_rules": None,
        "precision": None,
        "format_options": None,
        "output_columns": None,
        "no_impute": False,
        "audit_trail": False,
        "unresolved": [],
        "notes": [],
    }
    result["unit_conversions"] = _extract_unit_conversions(plain, fields)
    result["duplicates"] = _extract_duplicates(plain, fields)
    result["qc_rules"], result["lod_rules"] = _extract_qc(plain, fields, unit_table)
    result["outliers"] = _extract_outliers(plain)
    result["missing_tokens"] = _extract_missing_tokens(plain, fields)
    result["canonical_unit"] = _extract_canonical_unit(plain, fields)
    result["row_filters"] = _extract_row_filters(plain, fields)
    result["row_rules"] = _extract_row_rules(plain, fields)
    result["precision"] = _extract_precision(plain, fields)
    result["format_options"] = _extract_format_options(plain)
    result["output_columns"] = _extract_output_columns(plain, fields)
    result["no_impute"] = bool(re.search(r"(?i)do\s+not\s+impute|no\s+imputation|never\s+impute|不插补|不得插补|禁止插补", "\n".join(plain)))
    result["audit_trail"] = bool(re.search(r"(?i)audit\s+trail|preserve\s+all\s+source|源值|原始值|审计", "\n".join(plain)))

    # Unresolved unit/duplicate/QC instructions are reported for Agent review.
    for item in result["unit_conversions"]:
        if item.get("unresolved"):
            result["unresolved"].append({"kind": "unit_conversion", "detail": item.get("reason") or "could not map conversion", "clause": item.get("clause")})
        else:
            conv = _lookup_unit(item["from"], item["to"], unit_table)
            hint = item.get("factor_hint")
            if not conv and not hint:
                result["unresolved"].append({"kind": "unit_conversion", "detail": f"no built-in factor for {item['from']} -> {item['to']}", "clause": item.get("clause")})
    dup = result.get("duplicates")
    if dup and dup.get("unresolved"):
        result["unresolved"].append({"kind": "duplicates", "detail": "deduplication key could not be mapped to fields", "clause": dup.get("clause"), "key_text": dup.get("key_text")})
    for q in result["qc_rules"]:
        if q.get("unresolved"):
            result["unresolved"].append({"kind": "qc", "detail": q.get("reason") or "QC rule target unresolved", "clause": q.get("clause")})
    if result["outliers"] and result["outliers"].get("unresolved"):
        result["unresolved"].append({"kind": "outlier_action", "detail": result["outliers"].get("reason"), "clause": result["outliers"].get("clause")})
    if result.get("output_columns") and result["output_columns"].get("missing"):
        result["unresolved"].append({"kind": "output_columns", "detail": "unknown output column(s): " + ", ".join(result["output_columns"]["missing"]), "clause": result["output_columns"].get("clause")})

    # Report strong imperative clauses that this interpreter did not handle,
    # so the Agent can implement them explicitly instead of assuming coverage.
    matched_clauses: set[str] = set()
    for key in ("unit_conversions", "qc_rules", "lod_rules", "missing_tokens", "canonical_unit"):
        for item in result.get(key) or []:
            if item.get("clause"):
                matched_clauses.add(_norm_text(item["clause"]))
    for key in ("duplicates", "outliers", "row_filters", "row_rules", "precision", "format_options", "output_columns"):
        item = result.get(key)
        if isinstance(item, Mapping):
            if item.get("clause"):
                matched_clauses.add(_norm_text(item["clause"]))
            for c in item.get("clauses") or []:
                if c:
                    matched_clauses.add(_norm_text(c))
    unsupported_cue = re.compile(
        r"(?i)(?:remove|drop|delete|exclude|filter)\s+(?:the\s+)?(?:rows?|records?|entries?|observations?)\b|"
        r"\brow\s+filter|\bexclude\s+(?:records?|rows?)\b|\bkeep\s+only\s+rows?\b|\bcap\s+outliers?\b|\bwinsor\w*|"
        r"\b(?:fill|impute|interpolate)\s+(?:the\s+)?(?:missing|values?)\b|\brename\b|\brecode\b|\bpivot\b|"
        r"\bsplit\s+(?:into|by)\b|\bderive\b|\bcalculated?\s+column|\b新建列|剔除|删除行|过滤|插补|重命名|映射|"
        r"\boutput\s+columns?\b|\binclude\s+(?:only\s+)?(?:the\s+)?columns?\b|\bselect\s+columns?\b|\bwrite\s+\S+\.(?:csv|json|md)\b|"
        r"\bsave\s+(?:as|to)\b|\bfile\s*name\b|输出列|输出文件|另存为|"
        r"\bround\b|\bdecimal\s+places?\b|\bdecimal\s+separator\b|\bthousands\s+separator\b|\bsignificant\s+figures?\b|舍入|小数位|千分位|"
        r"\bsheet\b|\bworksheet\b|\bheader\s+(?:row|starts?)\b|\bheader_row\b|\bskip\s+rows?\b|工作表|表头|"
        r"\bper[-\s]?(?:metric|field|analyte|pollutant)\b|\bfor\s+each\s+(?:metric|analyte|pollutant|field)\b|每个指标|逐指标|每个字段|"
        r"\bexact\s+duplicate\b"
    )
    merge_cue = re.compile(r"(?i)\bmerge\b|\bjoin\b|\bcombine\b|\bappend\b|\bconcatenat\w*|\bunion\b|\balign\b|合并|连接|拼接|对齐")
    safe_cue = re.compile(
        r"(?i)\breport\b|\bpreserve\b|\baudit\b|\bdo\s+not\s+impute\b|\bno\s+imputation\b|\bnever\s+(?:delete|drop|remove)\b|"
        r"\bcanonical\s+unit|^\s*#|报告|保留|审计|不插补"
    )
    has_additional = bool(additional_sources_present)
    for c in clauses:
        text = c["text"]
        key = _norm_text(text)
        if key in matched_clauses or safe_cue.search(text):
            continue
        if merge_cue.search(text) and has_additional:
            continue
        if (row_rules_present or bool(result.get("row_rules"))) and re.search(r"(?i)\bper[-\s]?metric\b|\bmetric[-\s]?specific\b|\bby\s+metric\b|逐指标|每个指标", text):
            continue
        if re.search(r"(?i)\bstandard\s+deviation\b|\bscale[-\s]?only\b|\blong[-\s]?format\b", text):
            # Handled by dictionary/row-rule semantics (standard_deviation /
            # width) and long-table row_rules; not a failure if rules exist.
            continue
        if unsupported_cue.search(text) or merge_cue.search(text):
            result["unresolved"].append({"kind": "unsupported_clause", "detail": "not handled automatically: " + text, "clause": text})
        elif re.search(r"(?i)\bfor\s+[A-Za-z][A-Za-z0-9_.\-]{1,30}\b", text) and not re.search(r"(?i)\bfor\s+(?:each|every|all|the\s+values?|values?|rows?)\b", text):
            # A metric/field-specific instruction that did not map to a rule.
            result["unresolved"].append({"kind": "unmapped_scope", "detail": "clause names a scope/field that was not applied automatically: " + text, "clause": text})
    return result


def _merge_rule_refs(spec: dict[str, Any], rule_id: str) -> None:
    refs = list(spec.get("rule_refs") or [])
    if rule_id not in refs:
        refs.append(rule_id)
    spec["rule_refs"] = refs


def apply_workorder_to_plan(
    plan: dict[str, Any],
    case_data: Any,
    profile: Mapping[str, Any] | None,
    case_dir: Path,
    unit_table: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Mutate a draft plan with high-confidence workorder rules; return interpretation."""
    texts = collect_workorder_texts(case_data, profile, case_dir)
    fields = _field_lookup(plan.get("columns") or [])
    interpretation = interpret_workorder(texts, fields, unit_table=unit_table, additional_sources_present=bool(plan.get("additional_sources")), row_rules_present=bool(plan.get("row_rules")))
    if not texts:
        interpretation["notes"].append("No explicit workorder text was found; plan was not enriched from free text.")
        plan["workorder_interpretation"] = interpretation
        return interpretation

    rules = plan.setdefault("rules", [])
    rules_by_id = {str(r.get("id")): r for r in rules if isinstance(r, Mapping)}

    def add_rule(rule_id: str, description: str, source_clause: str) -> None:
        if rule_id in rules_by_id:
            return
        rule = {"id": rule_id, "description": description, "source": "workorder", "workorder_text": source_clause}
        rules.append(rule)
        rules_by_id[rule_id] = rule

    # --- unit conversions -------------------------------------------------
    for i, item in enumerate(interpretation["unit_conversions"], start=1):
        if item.get("unresolved"):
            continue
        rule_id = f"WO-UNIT-{i}"
        f = next((x for x in fields if x["name"] == item.get("field")), None)
        if not f:
            continue
        conv = _lookup_unit(item["from"], item["to"], unit_table or _load_units())
        hint = item.get("factor_hint")
        if hint:
            try:
                conv = {"from": _normalize_unit(item["from"]), "to": _normalize_unit(item["to"]), "factor": str(hint.get("factor", "1")), "offset": str(hint.get("offset", "0")), "source": hint.get("source", "workorder")}
            except Exception:
                pass
        if not conv:
            continue
        spec = f["spec"]
        from_u = conv.get("from") or _normalize_unit(item["from"])
        to_u = conv.get("to") or _normalize_unit(item["to"])
        unit = spec.get("unit")
        table_for_factors = unit_table or _load_units()
        unit_col = _find_unit_column(fields, f)
        if unit_col:
            # Row-wise unit column: convert each row by its own source unit.
            # This avoids applying a fixed ug/mL->mg/L factor to rows that
            # actually carry ng/mL or already mg/L.
            factors = _unit_factors_for_target(to_u, from_u, hint, table_for_factors)
            if factors:
                new_unit = dict(unit) if isinstance(unit, Mapping) else {}
                new_unit.pop("from", None)
                new_unit.pop("factor", None)
                new_unit.pop("offset", None)
                new_unit.update({
                    "from_column": unit_col,
                    "to": to_u,
                    "factors": factors,
                    "source": "workorder",
                })
                spec["unit"] = new_unit
            else:
                spec["unit"] = {"from": from_u, "to": to_u, "factor": conv["factor"], "offset": conv.get("offset", "0"), "source": "workorder"}
        elif isinstance(unit, Mapping):
            new_unit = dict(unit)
            if new_unit.get("factors") is not None:
                factors = dict(new_unit.get("factors") or {})
                # Match both normalized and raw keys in factors.
                replaced = False
                for k in list(factors):
                    if _normalize_unit(k) == from_u:
                        factors[k] = {"factor": conv["factor"], "offset": conv.get("offset", "0"), "to": to_u}
                        replaced = True
                if not replaced:
                    factors[from_u] = {"factor": conv["factor"], "offset": conv.get("offset", "0"), "to": to_u}
                new_unit["factors"] = factors
                # If a single fixed target exists, make the workorder target explicit.
                if new_unit.get("to") in (None, "", to_u):
                    new_unit["to"] = to_u
                new_unit["source"] = "workorder"
            elif new_unit.get("from_column"):
                new_unit["to"] = to_u
                new_unit["source"] = "workorder"
                factors = dict(new_unit.get("factors") or {})
                factors[from_u] = {"factor": conv["factor"], "offset": conv.get("offset", "0"), "to": to_u}
                new_unit["factors"] = factors
            else:
                new_unit.update({"from": from_u, "to": to_u, "factor": conv["factor"], "offset": conv.get("offset", "0"), "source": "workorder"})
            spec["unit"] = new_unit
        elif isinstance(unit, str):
            spec["unit"] = {"from": unit, "to": to_u, "factor": conv["factor"], "offset": conv.get("offset", "0"), "source": "workorder"}
        else:
            # The workorder's "from" unit overrides a dictionary target-unit
            # hint (e.g. dictionary says output mg/L while source rows include
            # ug/mL).  Preserve the raw dictionary unit separately below.
            src_hint = spec.get("unit_source")
            if src_hint and _normalize_unit(src_hint) == to_u:
                spec.setdefault("unit_source_dictionary", src_hint)
            spec["unit"] = {"from": from_u, "to": to_u, "factor": conv["factor"], "offset": conv.get("offset", "0"), "source": "workorder"}
        _merge_rule_refs(spec, rule_id)
        add_rule(rule_id, f"Convert {item['field']} from {from_u} to {to_u} (factor {conv['factor']}).", item.get("clause", ""))

    # --- duplicates -------------------------------------------------------
    dup = interpretation.get("duplicates")
    if dup and dup.get("enabled"):
        if dup.get("unresolved"):
            plan.setdefault("plan_notes", []).append(
                f"Workorder asks to deduplicate by {dup.get('key_text')!r}, but key fields could not be mapped; duplicates remain flag-only."
            )
        elif dup.get("exact"):
            d = plan.setdefault("duplicates", {})
            d.update({
                "enabled": True,
                "action": dup.get("action", "drop"),
                "key": [],
                "exact": True,
                "keep": dup.get("keep", "first"),
                "casefold": True,
                "allow_missing_in_key": False,
                "source": "workorder",
            })
            add_rule("WO-DEDUPE", f"Handle exact/full-row duplicates; action={dup.get('action')}, keep={dup.get('keep')}.", dup.get("clause", ""))
        elif dup.get("key"):
            d = plan.setdefault("duplicates", {})
            d.update({
                "enabled": True,
                "action": dup.get("action", "drop"),
                "key": list(dup.get("key") or []),
                "keep": dup.get("keep", "first"),
                "casefold": True,
                "allow_missing_in_key": False,
                "source": "workorder",
            })
            add_rule("WO-DEDUPE", f"Deduplicate by {', '.join(dup['key'])}; action={dup.get('action')}, keep={dup.get('keep')}.", dup.get("clause", ""))
        elif dup.get("source") == "workorder:no_automatic_dedupe":
            plan.setdefault("plan_notes", []).append("Workorder says deduplication only when explicitly asked; duplicates remain flag-only.")
        elif dup.get("action") == "flag":
            plan.setdefault("plan_notes", []).append("Workorder asks to report/flag duplicates without dropping them; duplicates remain flag-only.")

    rf = interpretation.get("row_filters")
    if rf and rf.get("require_nonempty"):
        plan["row_filters"] = {"require_nonempty": list(rf["require_nonempty"])}
        add_rule("WO-ROW-FILTER", "Exclude rows that fail explicit workorder row requirements (e.g. missing key); excluded rows remain auditable.", rf.get("clause", ""))
    rr = interpretation.get("row_rules")
    if rr and rr.get("rules"):
        existing = plan.get("row_rules") if isinstance(plan.get("row_rules"), Mapping) else {}
        merged_rules = dict(existing.get("rules") or {})
        merged_rules.update(rr.get("rules") or {})
        plan["row_rules"] = {
            "selector": rr.get("selector") or existing.get("selector"),
            "default_field": rr.get("default_field") or existing.get("default_field"),
            "rules": merged_rules,
        }
        add_rule("WO-METRIC-RULES", "Apply per-metric (row-level) unit/QC/LOD rules selected by a metric/analyte column.", rr.get("clause", ""))
        interpretation["notes"].append("Per-metric row rules configured for: " + ", ".join((rr.get("rules") or {}).keys()))

    # --- output columns ---------------------------------------------------
    oc = interpretation.get("output_columns")
    if oc and oc.get("fields") and not oc.get("unresolved"):
        by_name = {f["name"]: f for f in fields}
        ordered = [by_name[n]["spec"] for n in oc["fields"] if n in by_name]
        if ordered:
            plan["columns"] = ordered
            plan["include_unlisted"] = False
            plan.setdefault("outputs", {})["include_provenance_columns"] = False
            add_rule("WO-OUTPUT-COLUMNS", "Restrict/reorder cleaned output columns as listed in the workorder; source-only columns remain in raw_snapshot/audit.", oc.get("clause", ""))
            interpretation["notes"].append("Output columns restricted to: " + ", ".join(oc["fields"]) + "; provenance columns disabled in cleaned.csv.")

    # --- precision / numeric format --------------------------------------
    prec = interpretation.get("precision")
    if prec:
        for f in fields:
            if f["name"] in set(prec.get("fields") or []):
                f["spec"]["precision"] = prec["precision"]
                _merge_rule_refs(f["spec"], "WO-PRECISION")
        add_rule("WO-PRECISION", f"Round numeric output to {prec['precision']} decimal places.", prec.get("clause", ""))
    fmt_opts = interpretation.get("format_options")
    if fmt_opts:
        opts = fmt_opts.get("options") or {}
        for f in _numeric_fields(fields):
            parse_cfg = dict(f["spec"].get("parse") or {})
            parse_cfg.update(opts)
            f["spec"]["parse"] = parse_cfg
            if opts.get("decimal_sep") and opts["decimal_sep"] != ".":
                _merge_rule_refs(f["spec"], "WO-DECIMAL")
        add_rule("WO-DECIMAL", "Apply explicit numeric decimal/thousands separator convention.", fmt_opts.get("clause", ""))

    # --- QC ---------------------------------------------------------------
    rule_counter: dict[str, int] = {}
    for q in interpretation["qc_rules"]:
        if q.get("unresolved"):
            continue
        rule_id = "WO-QC"
        add_rule(rule_id, "Apply workorder QC bounds/actions.", q.get("clause", ""))
        spec_field = next((x for x in fields if x["name"] == q.get("field")), None)
        if not spec_field:
            continue
        spec = spec_field["spec"]
        qc = dict(spec.get("qc") or {})
        # A QC bound declared in a source unit must be interpreted in that
        # unit, not compared blindly after conversion to the target unit.
        target_u = ""
        if isinstance(spec.get("unit"), Mapping):
            target_u = _normalize_unit(spec["unit"].get("to") or "")
        rule_u = _normalize_unit(q.get("unit") or "")
        min_v, max_v = q.get("min"), q.get("max")
        if rule_u and target_u and rule_u != target_u:
            table_units = unit_table or _load_units()
            if min_v is not None:
                conv_min = _convert_numeric(min_v, rule_u, target_u, table_units)
                if conv_min is not None:
                    min_v = conv_min
            if max_v is not None:
                conv_max = _convert_numeric(max_v, rule_u, target_u, table_units)
                if conv_max is not None:
                    max_v = conv_max
        if min_v is not None:
            qc["min"] = min_v
        if max_v is not None:
            qc["max"] = max_v
        # Bounds are now expressed in target_u; keep the stored QC unit in sync
        # so _validate_qc_bounds does not convert them a second time.
        if target_u:
            qc["unit"] = target_u
        elif rule_u:
            qc["unit"] = rule_u
        qc.setdefault("inclusive", True)
        qc["on_violation"] = q.get("on_violation") or qc.get("on_violation", "keep")
        spec["qc"] = qc
        _merge_rule_refs(spec, rule_id)
    for lod in interpretation.get("lod_rules") or []:
        spec_field = next((x for x in fields if x["name"] == lod.get("field")), None)
        if not spec_field:
            continue
        spec = spec_field["spec"]
        lod_v = lod.get("lod")
        target_u = _normalize_unit((spec.get("unit") or {}).get("to") or "") if isinstance(spec.get("unit"), Mapping) else ""
        rule_u = _normalize_unit(lod.get("unit") or "")
        if rule_u and target_u and rule_u != target_u:
            conv_lod = _convert_numeric(lod_v, rule_u, target_u, unit_table or _load_units())
            if conv_lod is not None:
                lod_v = conv_lod
        spec["lod"] = lod_v
        add_rule("WO-LOD", "Treat values below the declared detection limit as below_lod (retained in audit).", lod.get("clause", ""))
        _merge_rule_refs(spec, "WO-LOD")

    # --- outliers ---------------------------------------------------------
    out = interpretation.get("outliers")
    if out:
        anomalies = plan.setdefault("anomalies", {})
        anomalies["enabled"] = True
        anomalies["flag_only"] = True
        anomalies["source"] = "workorder"
        add_rule("WO-OUTLIER", "Flag statistical outlier candidates; never delete or winsorise without an explicit supported action.", out.get("clause", ""))

    # --- missing tokens ---------------------------------------------------
    # Defaults already cover ND/-999/<LOD; add explicit custom tokens not in
    # the default set without deleting existing mappings.
    known_default = {"", "na", "n/a", "nan", "null", "none", "missing", "nr", "n.r.", "n.a.", "n.a", "not available", "not reported", "not recorded", "unavailable", "not applicable", "not measured", "not determined", "n.m.", "n.m", "no data", "no value", "no measurement", "below lod", "below loq", "nd", "n.d.", "n.d", "not detected", "not found", "bdl", "bld", "blq", "trace", "-", "--", "缺失", "未检测", "未检出", "低于检出限", "未测", "未测到"}
    for block in interpretation.get("missing_tokens") or []:
        scoped_field = block.get("field")
        for tok in block.get("tokens") or []:
            low = tok.casefold()
            reason = "not_recorded" if low in {"na", "n/a", "missing"} else ("not_detected" if low in {"nd", "n.d."} else "below_lod" if tok.startswith("<") else "sentinel_suspect" if re.fullmatch(r"-?999(?:\.0+)?|-9999|-8888|999999", low) else "suspected_missing")
            if scoped_field:
                spec_field = next((x for x in fields if x["name"] == scoped_field), None)
                if spec_field:
                    existing = dict(spec_field["spec"].get("missing_tokens") or {})
                    existing[tok] = reason
                    spec_field["spec"]["missing_tokens"] = existing
                    _merge_rule_refs(spec_field["spec"], "WO-MISSING")
                continue
            if low in known_default or re.fullmatch(r"-?999(?:\.0+)?|-9999|-8888|999999", low):
                # Already covered by default missing/sentinel handling; do not
                # add a global token that could affect free-text fields.
                continue
            plan.setdefault("missing_tokens", {})[tok] = reason
        if scoped_field:
            add_rule("WO-MISSING", f"Treat declared token(s) {block.get('tokens')} as missing for field {scoped_field}.", block.get("clause", ""))

    # --- canonical unit column -------------------------------------------
    canon = interpretation.get("canonical_unit") or []
    if canon:
        unit_value = canon[0].get("unit")
        columns = plan.setdefault("columns", [])
        const_units = [f for f in columns if f.get("constant") is not None and (f.get("role") == "unit" or "unit" in _loose_key(f.get("name")))]
        if not const_units:
            used = {_loose_key(f.get("name")) for f in columns}
            new_name = "unit" if "unit" not in used else "unit_canonical"
            new_field = {"name": new_name, "type": "string", "role": "unit", "constant": unit_value, "rule_refs": ["WO-UNIT"]}
            # Place the canonical unit before the raw source-unit column (or
            # after the converted numeric field) for a natural output order.
            raw_unit_idx = next((idx for idx, f in enumerate(columns) if f.get("constant") is None and (f.get("role") == "unit" or "unit" in _loose_key(f.get("name"))) and any(w in _loose_key(f.get("name")) for w in ("original", "raw", "source", "input"))), None)
            if raw_unit_idx is not None:
                columns.insert(raw_unit_idx, new_field)
            else:
                target_names = {c.get("field") for c in interpretation.get("unit_conversions") or [] if c.get("field")}
                target_idx = next((idx for idx, f in enumerate(columns) if f.get("name") in target_names), None)
                if target_idx is None:
                    # after the last numeric field
                    nums = [idx for idx, f in enumerate(columns) if f.get("constant") is None and str(f.get("type") or "").casefold() in {"number", "integer"}]
                    target_idx = nums[-1] if nums else None
                if target_idx is not None:
                    columns.insert(target_idx + 1, new_field)
                else:
                    columns.append(new_field)
            add_rule("WO-UNIT", f"Report canonical unit column with constant value {unit_value}.", canon[0].get("clause", ""))
            interpretation["notes"].append(f"Added canonical unit column '{new_name}' with constant {unit_value}; adjust its name only if the output contract specifies another.")
            # If the dedupe key was mapped to the raw source-unit column before
            # the canonical column existed, replace it with the canonical field.
            dup_cfg = plan.get("duplicates") or {}
            key_names = list(dup_cfg.get("key") or [])
            changed = False
            for idx, k in enumerate(key_names):
                field = next((f for f in columns if f.get("name") == k), None)
                if field is not None and field.get("constant") is None and ("unit" in _loose_key(k) or field.get("role") == "unit"):
                    key_names[idx] = new_name
                    changed = True
            if changed:
                dup_cfg["key"] = list(dict.fromkeys(key_names))
                plan["duplicates"] = dup_cfg

    # --- notes / unresolved ----------------------------------------------
    if interpretation.get("no_impute"):
        plan.setdefault("plan_notes", []).append("Workorder explicitly forbids imputation; missing/invalid source values remain blank.")
    if interpretation.get("audit_trail"):
        plan.setdefault("plan_notes", []).append("Workorder requires an audit trail; per-cell audit/raw snapshot remain enabled.")
    if interpretation.get("unresolved"):
        plan.setdefault("plan_notes", []).append("Workorder items not applied automatically (review before final delivery): " + "; ".join(u.get("detail", "") for u in interpretation["unresolved"]))
    matched_count = sum(1 for k in ("unit_conversions", "qc_rules", "lod_rules", "missing_tokens") if interpretation.get(k)) + (1 if dup else 0) + (1 if out else 0)
    if matched_count:
        plan.setdefault("plan_notes", []).append(
            f"Workorder interpreter applied {matched_count} rule group(s); see workorder_interpretation for clause-level provenance."
        )
    plan["workorder_interpretation"] = interpretation
    return interpretation
