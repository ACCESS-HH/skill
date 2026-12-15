#!/usr/bin/env python3
"""Assemble the final result.json, evidence map, report and verification records.

The assembler is intentionally contract-first:
  * every case output_contract top-level field is present and case_id is kept;
  * if the contract is a strict JSON Schema (top-level additionalProperties=false)
    undeclared top-level fields are omitted;
  * schema-reported status enums are respected;
  * all numeric/visual content comes from actual build/render artefacts; missing
    renderer output is reported honestly as partial/failed rather than invented.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    dump_json, load_json, parse_int, parse_preserve, sha256_file, utc_now,
)

try:
    from pptx import Presentation  # type: ignore
    PPTX_AVAILABLE = True
except Exception:
    Presentation = None  # type: ignore
    PPTX_AVAILABLE = False

try:
    from validate_plan import validate as validate_plan_fn  # type: ignore
    VALIDATOR_AVAILABLE = True
except Exception:
    validate_plan_fn = None  # type: ignore
    VALIDATOR_AVAILABLE = False

try:
    import jsonschema  # type: ignore
    JSONSCHEMA_AVAILABLE = True
except Exception:
    jsonschema = None  # type: ignore
    JSONSCHEMA_AVAILABLE = False


SCHEMA_META = {
    "$schema", "$id", "$defs", "definitions", "allOf", "anyOf", "oneOf", "not",
    "additionalProperties", "type", "title", "description", "version", "$ref",
    "properties", "required", "items", "enum", "format", "default", "examples",
    "example", "deprecated", "const", "nullable", "minItems", "maxItems",
    "uniqueItems", "pattern", "minimum", "maximum", "minLength", "maxLength",
    "prefixItems", "contains", "if", "then", "else", "dependentRequired",
}
STRUCTURAL_ROLES = {"title", "agenda", "section", "closing", "other", "outline", "divider"}
STANDARD_TOP_KEYS = [
    "case_id", "mode", "status", "deck", "evidence_map", "rendering",
    "change_records", "sources", "uncertainty", "limits", "pptx_path",
    "pdf_path", "preview_pngs", "slide_count", "template_used",
    "starting_deck_used",
]
MODES = {"generate", "edit"}


def _now() -> str:
    return utc_now()


def _as_posix(p: Any) -> str | None:
    if p is None:
        return None
    try:
        return Path(str(p)).as_posix()
    except Exception:
        return str(p)


def _norm_key(k: Any) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(k)).lower()
    return "_".join(re.findall(r"[a-z0-9]+", s))


def _find_file(base: Path, name: str) -> Path:
    return base / name


def _clean_for_json(value: Any) -> Any:
    """Convert sets, Paths and other non-JSON values in a deterministic way."""
    if isinstance(value, Path):
        return _as_posix(value)
    if isinstance(value, Mapping):
        return {str(k): _clean_for_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_clean_for_json(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# ---------------------------------------------------------------------------
# Schema helpers (optional, for strict output contracts)
# ---------------------------------------------------------------------------

def _collect_defs(obj: Any) -> dict[str, Any]:
    defs: dict[str, Any] = {}
    if isinstance(obj, Mapping):
        for key in ("$defs", "definitions"):
            if isinstance(obj.get(key), Mapping):
                defs.update(obj[key])
        for key in ("allOf", "anyOf", "oneOf"):
            for sub in obj.get(key) or []:
                defs.update(_collect_defs(sub))
        if isinstance(obj.get("schema"), Mapping):
            defs.update(_collect_defs(obj["schema"]))
    return defs


def _resolve_schema(schema: Any, defs: Mapping[str, Any], depth: int = 0) -> dict[str, Any]:
    if not isinstance(schema, Mapping) or depth > 8:
        return {}
    out = dict(schema)
    ref = out.get("$ref")
    if isinstance(ref, str):
        name = ref.split("/")[-1]
        target = defs.get(name)
        if isinstance(target, Mapping):
            resolved = _resolve_schema(target, defs, depth + 1)
            resolved.update({k: v for k, v in out.items() if k != "$ref"})
            return resolved
    # Merge allOf conservatively for type/properties.  This is for adaptation,
    # not a general JSON Schema implementation.
    if isinstance(out.get("allOf"), list):
        merged: dict[str, Any] = {k: v for k, v in out.items() if k != "allOf"}
        props = dict(merged.get("properties") or {})
        required: list[str] = []
        for sub in out["allOf"]:
            rs = _resolve_schema(sub, defs, depth + 1)
            props.update(rs.get("properties") or {})
            if isinstance(rs.get("required"), list):
                required.extend(str(x) for x in rs["required"])
            if "additionalProperties" in rs:
                if rs.get("additionalProperties") is False or merged.get("additionalProperties") is False:
                    merged["additionalProperties"] = False
                elif "additionalProperties" not in merged:
                    merged["additionalProperties"] = rs["additionalProperties"]
            if "type" not in merged and "type" in rs:
                merged["type"] = rs["type"]
        if props:
            merged["properties"] = props
        if required:
            merged["required"] = list(dict.fromkeys(str(x) for x in merged.get("required", []) + required))
        return merged
    return out


def _schema_type(schema: Mapping[str, Any]) -> str | None:
    t = schema.get("type")
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        for c in t:
            if c != "null":
                return str(c)
    if "properties" in schema or "additionalProperties" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return None


def _object_info(schema: Mapping[str, Any], defs: Mapping[str, Any]) -> tuple[dict[str, Any], list[str], Any]:
    s = _resolve_schema(schema, defs)
    props = s.get("properties") if isinstance(s.get("properties"), Mapping) else {}
    req = [str(x) for x in (s.get("required") or [])] if isinstance(s.get("required"), list) else []
    addl = s.get("additionalProperties", True)
    return dict(props), req, addl


def _top_level_strict(contract: Any) -> bool:
    """Whether the contract root explicitly forbids additional top-level keys."""
    if not isinstance(contract, Mapping):
        return False
    defs = _collect_defs(contract)
    root = _resolve_schema(contract, defs)
    if root.get("additionalProperties") is False:
        return True
    # Some contracts wrap schema in a "schema" key.
    if isinstance(root.get("schema"), Mapping):
        return _top_level_strict(root["schema"])
    # A JSON Schema object that declares fields without additionalProperties=False
    # is permissive; we include standard fields as well.
    return False


def _adapt_value(value: Any, schema: Any, defs: Mapping[str, Any]) -> Any:
    """Best-effort adaptation of our standard objects to a declared schema."""
    if not isinstance(schema, Mapping):
        return value
    # Prefer a concrete branch for unions.
    for key in ("oneOf", "anyOf"):
        branches = schema.get(key)
        if isinstance(branches, list):
            # choose a branch whose type matches our value
            for b in branches:
                bs = _resolve_schema(b, defs)
                st = _schema_type(bs)
                if st == "array" and isinstance(value, list):
                    return _adapt_value(value, bs, defs)
                if st == "object" and isinstance(value, Mapping):
                    return _adapt_value(value, bs, defs)
                if st == "string" and isinstance(value, str):
                    return _adapt_value(value, bs, defs)
    s = _resolve_schema(schema, defs)
    typ = _schema_type(s)
    if value is None:
        return None
    if typ == "object" and isinstance(value, Mapping):
        props, req, addl = _object_info(s, defs)
        if addl is False and props:
            value = {k: v for k, v in value.items() if k in props}
        elif isinstance(addl, Mapping):
            # Keep known keys; unknown keys must still fit the declared extra schema,
            # but dropping them would lose data.  Recurse only on known keys.
            pass
        out = {}
        for k, v in value.items():
            if k in props:
                out[k] = _adapt_value(v, props[k], defs)
            else:
                out[k] = v
        for k in req:
            if k not in out:
                out[k] = None
        return out
    if typ == "array" and isinstance(value, list):
        item_schema = s.get("items")
        if isinstance(item_schema, list):
            # prefixItems
            return [_adapt_value(v, item_schema[i], defs) if i < len(item_schema) else v for i, v in enumerate(value)]
        if isinstance(item_schema, Mapping):
            return [_adapt_value(v, item_schema, defs) for v in value]
        return value
    if typ == "string":
        if isinstance(value, str):
            return value
        if value is None:
            return None
        try:
            return json.dumps(value, ensure_ascii=False)
        except Exception:
            return str(value)
    if typ == "integer":
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            try:
                return int(value)
            except Exception:
                return value
        m = re.search(r"-?\d+", str(value))
        return int(m.group(0)) if m else value
    if typ == "number":
        if isinstance(value, (int, float)):
            return value
        try:
            return float(value)
        except Exception:
            return value
    if typ == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            if value.strip().lower() in {"true", "yes", "1"}:
                return True
            if value.strip().lower() in {"false", "no", "0"}:
                return False
        return bool(value)
    if typ == "null":
        return None
    return value


# ---------------------------------------------------------------------------
# Audits
# ---------------------------------------------------------------------------

def _slide_hidden(prs: Any, idx: int) -> str | None:
    try:
        sldId = list(prs.slides._sldIdLst)[idx]
        return sldId.get("show")
    except Exception:
        return None


def _slide_fingerprint(slide: Any) -> dict[str, Any]:
    shapes = []
    try:
        for sh in slide.shapes:
            rec: dict[str, Any] = {
                "name": str(getattr(sh, "name", "")),
                "type": str(getattr(sh, "shape_type", "")),
                "is_placeholder": bool(getattr(sh, "is_placeholder", False)),
                "placeholder_type": "",
                "text": "",
                "table": [],
                "images": [],
                "has_chart": False,
            }
            try:
                if sh.is_placeholder:
                    rec["placeholder_type"] = str(sh.placeholder_format.type)
            except Exception:
                pass
            try:
                if getattr(sh, "has_text_frame", False):
                    rec["text"] = str(sh.text or "")
            except Exception:
                pass
            try:
                if getattr(sh, "has_table", False):
                    rec["table"] = [[str(cell.text or "") for cell in row.cells] for row in sh.table.rows]
            except Exception:
                pass
            try:
                if getattr(sh, "has_chart", False):
                    rec["has_chart"] = True
                    try:
                        xml = sh.chart._chartSpace.xml  # type: ignore[attr-defined]
                        rec["chart_xml_sha256"] = hashlib.sha256(xml.encode("utf-8")).hexdigest()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                if hasattr(sh, "image"):
                    blob = sh.image.blob
                    rec["images"].append(hashlib.sha256(blob).hexdigest())
            except Exception:
                pass
            shapes.append(rec)
    except Exception:
        pass
    notes = ""
    has_notes = False
    try:
        has_notes = bool(slide.has_notes_slide)
        if has_notes:
            notes = str(slide.notes_slide.notes_text_frame.text or "")
    except Exception:
        pass
    layout = ""
    try:
        layout = str(slide.slide_layout.name or "")
    except Exception:
        pass
    raw_xml_sha = ""
    try:
        raw_xml_sha = hashlib.sha256(slide._element.xml.encode("utf-8")).hexdigest()
    except Exception:
        pass
    return {
        "layout": layout, "notes": notes, "has_notes": has_notes, "shapes": shapes,
        "hidden": _slide_hidden(slide.part.package.presentation_part.presentation, 0) if False else None,
        "raw_xml_sha256": raw_xml_sha,
    }


def _compare_slide_fingerprints(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[str]:
    diffs: list[str] = []
    if a.get("layout") != b.get("layout"):
        diffs.append("layout")
    if (a.get("has_notes"), a.get("notes")) != (b.get("has_notes"), b.get("notes")):
        diffs.append("notes")
    if a.get("raw_xml_sha256") != b.get("raw_xml_sha256"):
        diffs.append("raw_xml")
    ashapes, bshapes = a.get("shapes") or [], b.get("shapes") or []
    if len(ashapes) != len(bshapes):
        diffs.append("shape_count")
    else:
        for i, (x, y) in enumerate(zip(ashapes, bshapes)):
            if x != y:
                # Identify the most useful diff category.
                for key in ("text", "table", "images", "name", "type", "placeholder_type",
                            "is_placeholder", "has_chart", "chart_xml_sha256"):
                    if x.get(key) != y.get(key):
                        diffs.append(f"shape[{i}].{key}")
                        break
                else:
                    diffs.append(f"shape[{i}]")
                break
    return list(dict.fromkeys(diffs))


def _preserve_audit(start_path: Path, output_path: Path, existing_count: int,
                    requested: Sequence[int], check_indices: Sequence[int] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schema_version": "1.0.0", "generated_at_utc": _now(),
        "starting_deck": _as_posix(start_path), "output": _as_posix(output_path),
        "existing_slide_count": existing_count,
        "requested_preserve_indices": sorted(set(int(x) for x in requested)),
        "applicable": False, "all_preserved": None, "slides": [], "mismatches": [],
    }
    if not PPTX_AVAILABLE:
        result["error"] = "python-pptx unavailable"
        return result
    if not start_path.is_file() or not output_path.is_file():
        result["error"] = "starting deck or output missing"
        return result
    try:
        src = Presentation(str(start_path))
        out = Presentation(str(output_path))
    except Exception as exc:
        result["error"] = f"open failed: {type(exc).__name__}: {exc}"
        return result
    n = min(existing_count, len(src.slides), len(out.slides))
    if check_indices is None:
        check_indices = list(range(1, n + 1))
    requested_indices = sorted(set(int(x) for x in check_indices if 1 <= int(x) <= n))
    result["checked_indices"] = requested_indices
    result["not_checked_indices"] = [i for i in range(1, existing_count + 1) if i not in requested_indices]
    if not requested_indices:
        result["applicable"] = False
        result["all_preserved"] = True
        return result
    result["applicable"] = True
    for i in requested_indices:
        s1, s2 = list(src.slides)[i - 1], list(out.slides)[i - 1]
        f1, f2 = _slide_fingerprint(s1), _slide_fingerprint(s2)
        diffs = _compare_slide_fingerprints(f1, f2)
        # Include hidden state as a real semantic property.
        h1 = _slide_hidden(src, i - 1)
        h2 = _slide_hidden(out, i - 1)
        if h1 != h2:
            diffs.append("hidden_state")
        preserved = not diffs
        row = {
            "index": i,
            "preserved": preserved,
            "mismatches": diffs,
            "raw_xml_equal": f1.get("raw_xml_sha256") == f2.get("raw_xml_sha256"),
            "text_equal": [s.get("text") for s in f1.get("shapes", [])] == [s.get("text") for s in f2.get("shapes", [])],
            "notes_equal": f1.get("notes") == f2.get("notes"),
        }
        result["slides"].append(row)
        if not preserved:
            result["mismatches"].append(row)
    result["all_preserved"] = not result["mismatches"]
    return result


def _slide_texts(prs: Any) -> list[list[str]]:
    pages = []
    for slide in prs.slides:
        texts = []
        for sh in slide.shapes:
            try:
                if getattr(sh, "has_text_frame", False):
                    t = str(sh.text or "").strip()
                    if t:
                        texts.append(t)
                elif getattr(sh, "has_table", False):
                    for row in sh.table.rows:
                        for cell in row.cells:
                            t = str(cell.text or "").strip()
                            if t:
                                texts.append(t)
            except Exception:
                continue
        pages.append(texts)
    return pages


def _template_audit(template_path: Path | None, output_path: Path, profile: Mapping[str, Any] | None,
                    build_report: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schema_version": "1.0.0", "generated_at_utc": _now(),
        "template_file": _as_posix(template_path), "output": _as_posix(output_path),
        "available": False, "compatible": None, "theme_match": None,
        "slide_size_match": None, "used_layouts": [], "output_layout_names": [],
        "template_layout_names": [], "layouts_used_in_template": None,
    }
    if template_path is None or not template_path.is_file():
        return result
    if not PPTX_AVAILABLE or not output_path.is_file():
        result["error"] = "python-pptx unavailable or output missing"
        return result
    try:
        tpl = Presentation(str(template_path))
        out = Presentation(str(output_path))
    except Exception as exc:
        result["error"] = f"open failed: {type(exc).__name__}: {exc}"
        return result
    result["available"] = True
    tpl_layouts = {str(lo.name) for lo in tpl.slide_layouts}
    out_slides = list(out.slides)
    used = []
    for s in out_slides:
        try:
            name = str(s.slide_layout.name or "")
            if name and name not in used:
                used.append(name)
        except Exception:
            pass
    result["used_layouts"] = used
    result["output_layout_names"] = [str(lo.name) for lo in out.slide_layouts]
    result["template_layout_names"] = [str(lo.name) for lo in tpl.slide_layouts]
    result["layouts_used_in_template"] = all(u in tpl_layouts for u in used)
    result["layout_instance_count"] = len(used)
    try:
        result["slide_size_match"] = (int(out.slide_width), int(out.slide_height)) == (int(tpl.slide_width), int(tpl.slide_height))
    except Exception:
        pass
    if isinstance(profile, Mapping):
        tp = (profile.get("template") or {}).get("theme") if isinstance(profile.get("template"), Mapping) else None
        sp = (profile.get("starting_deck") or {}).get("theme") if isinstance(profile.get("starting_deck"), Mapping) else None
        if isinstance(tp, Mapping) and isinstance(sp, Mapping):
            tf = tp.get("fonts") or {}
            sf = sp.get("fonts") or {}
            match = (tp.get("colors") == sp.get("colors")) and (tf.get("major") == sf.get("major")) and (tf.get("minor") == sf.get("minor"))
            result["theme_match"] = bool(match)
        else:
            result["theme_match"] = None
    base_mode = str(build_report.get("base_mode") or "")
    if base_mode == "template":
        result["compatible"] = bool(result["layouts_used_in_template"] and result["slide_size_match"] in (True, None))
    else:
        compatible = bool(result["layouts_used_in_template"] and result["slide_size_match"] in (True, None))
        if result["theme_match"] is False:
            compatible = False
        result["compatible"] = compatible
    return result


# ---------------------------------------------------------------------------
# Result assembly helpers
# ---------------------------------------------------------------------------

def _logical_evidence_entries(manifest: Mapping[str, Any], plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Turn slide-level evidence metadata into the public evidence_map records."""
    lang = str((manifest.get("deck") or {}).get("language") or (plan.get("deck") or {}).get("language") or "en").lower()
    is_zh = lang.startswith("zh")
    defaults = {
        "subject_and_control": "无对照组（未报告）" if is_zh else "No control reported",
        "value_and_unit": "未报告" if is_zh else "Not reported",
        "condition_qualifier": "未报告" if is_zh else "Not reported",
    }
    entries: list[dict[str, Any]] = []
    for ms in manifest.get("slides") or []:
        if not isinstance(ms, Mapping):
            continue
        slide_index = parse_int(ms.get("index")) or 0
        role = str(ms.get("role") or "").lower()
        preserved = bool(ms.get("preserved"))
        ev = ms.get("evidence")
        ev = dict(ev) if isinstance(ev, Mapping) else {}
        meaningful = bool(ev) and any(ev.get(k) for k in (
            "kind", "source_anchor", "locator", "verbatim_quote", "quote",
            "subject_and_control", "value_and_unit", "condition_qualifier",
            "figure_policy", "verification_status",
        )) or bool(ev.get("items"))
        if not meaningful:
            # Structural pages do not carry an empirical claim.  Preserved
            # content pages still get a material-location record (the starting
            # deck itself is the source material); generated content pages are
            # exposed as needing review rather than silently dropped.
            if role in STRUCTURAL_ROLES:
                continue
            if preserved:
                actual = str(ms.get("title") or "")
                if not actual:
                    for b in ms.get("bullets") or []:
                        if isinstance(b, Mapping) and b.get("text"):
                            actual = str(b["text"])
                            break
                ev = {
                    "kind": "quoted_statement",
                    "source_anchor": f"starting deck slide {slide_index} (preserved input material; not paper evidence)",
                    "verbatim_quote": actual,
                    "figure_policy": "none",
                    "verification_status": "verified" if actual else "needs_review",
                }
            else:
                ev = {}
        if preserved and ev.get("kind") == "preserved" and not ev.get("verbatim_quote"):
            # A preserved structural page does not have paper evidence metadata.
            if role in STRUCTURAL_ROLES:
                continue
        claim = str(ms.get("claim") or ms.get("title") or ev.get("claim") or "")
        if not claim:
            claim = str(ms.get("title") or "")
        entry: dict[str, Any] = {
            "slide_index": slide_index,
            "claim": claim,
            "subject_and_control": str(ev.get("subject_and_control") or defaults["subject_and_control"]),
            "value_and_unit": str(ev.get("value_and_unit") or defaults["value_and_unit"]),
            "condition_qualifier": str(ev.get("condition_qualifier") or defaults["condition_qualifier"]),
            "source_anchor": str(ev.get("source_anchor") or ev.get("locator") or ""),
            "verbatim_quote": str(ev.get("verbatim_quote") or ev.get("quote") or ""),
            "kind": str(ev.get("kind") or "quoted_statement"),
            "figure_policy": str(ev.get("figure_policy") or ("none" if not ms.get("assets") else "original_cropped")),
            "verification_status": str(ev.get("verification_status") or ("verified" if ev.get("verbatim_quote") and (ev.get("source_anchor") or ev.get("items")) else "needs_review")),
        }
        # The four-character style anchors in some templates use a different
        # spelling; preserve the standard field names above and retain the
        # item-level anchors as a nested audit trail.
        items = ev.get("items")
        if isinstance(items, list) and items:
            entry["items"] = [dict(it) for it in items if isinstance(it, Mapping)]
        entries.append(entry)
    return entries


def _deck_slides(manifest: Mapping[str, Any], plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    slides: list[dict[str, Any]] = []
    for ms in manifest.get("slides") or []:
        if not isinstance(ms, Mapping):
            continue
        preserved = bool(ms.get("preserved"))
        bullets: list[str] = []
        for b in ms.get("bullets") or []:
            txt = str(b.get("text") or "") if isinstance(b, Mapping) else str(b)
            for line in txt.splitlines():
                line = line.strip()
                if line:
                    bullets.append(line)
        figures = []
        for a in ms.get("assets") or []:
            if not isinstance(a, Mapping):
                continue
            figures.append({
                "paper_ref": a.get("paper_ref"),
                "page": parse_int(a.get("page")),
                "kind": a.get("kind"),
                "asset_kind": a.get("asset_kind"),
                "image_path": a.get("image_path"),
                "caption": a.get("caption"),
            })
        slides.append({
            "index": parse_int(ms.get("index")) or (len(slides) + 1),
            "role": str(ms.get("role") or ""),
            "layout": ms.get("layout"),
            "title": str(ms.get("title") or ""),
            "claim": str(ms.get("claim") or ms.get("title") or ""),
            "bullets": bullets,
            "figures": figures,
            "notes": str(ms.get("notes") or ""),
            "preserved": preserved,
        })
    return slides


def _source_objects(context: Mapping[str, Any], out_dir: Path) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    seen: set[str] = set()
    out_abs = str(out_dir.resolve())
    for rec in context.get("materials") or []:
        if not isinstance(rec, Mapping) or not rec.get("path"):
            continue
        p = Path(str(rec["path"]))
        try:
            pa = str(p.resolve())
        except Exception:
            pa = str(p)
        if pa in seen or pa == out_abs or pa.startswith(out_abs + "/") or pa.startswith(out_abs + "\\"):
            continue
        seen.add(pa)
        recs.append({
            "path": _as_posix(p),
            "role": rec.get("role") or "input",
            "bytes": rec.get("bytes"),
            "sha256": rec.get("sha256"),
        })
    # Ensure the primary inputs are present even if the material inventory was
    # incomplete.  This is explicit input provenance, not invented metadata.
    for key, role in (("case_file", "case"), ("task_file", "task"), ("paper_main", "paper"),
                      ("template_file", "template"), ("starting_deck", "starting_deck")):
        val = context.get(key)
        if not val:
            continue
        p = Path(str(val))
        pa = str(p.resolve()) if p.exists() else str(p)
        if pa in seen:
            continue
        seen.add(pa)
        recs.append({"path": _as_posix(p), "role": role,
                     "bytes": p.stat().st_size if p.is_file() else None,
                     "sha256": sha256_file(p) if p.is_file() else None})
    for f in context.get("supporting_files") or []:
        p = Path(str(f))
        if not p.is_file():
            continue
        pa = str(p.resolve())
        if pa in seen:
            continue
        seen.add(pa)
        recs.append({"path": _as_posix(p), "role": "supporting", "bytes": p.stat().st_size,
                     "sha256": sha256_file(p)})
    return recs


def _warnings_to_uncertainty(warnings: Iterable[Any], source: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for w in warnings or []:
        if isinstance(w, Mapping):
            code = str(w.get("code") or "warning")
            msg = str(w.get("message") or w.get("reason") or json.dumps(w, ensure_ascii=False))
            title = w.get("title")
            if title:
                msg = f"{msg} ({str(title)[:120]})"
        else:
            code = "warning"
            msg = str(w)
        status = "needs_review"
        impact = "Review the generated presentation before circulation."
        if code in {"asset_missing", "picture_failed", "native_table_failed", "slide_limit", "missing_notes", "preserve_failed", "preserve_mismatch"}:
            status = "missing"
            impact = "This item affects deck completeness or source fidelity."
        elif code in {"template_missing", "template_not_compatible", "template_open_failed", "renderer_unavailable", "no_pdf", "no_png", "renderer_failed", "render_unavailable"}:
            status = "degraded"
            impact = "The deliverable may lack rendered previews or target-template fidelity."
        elif code in {"low_effective_ppi", "large_native_table", "body_overflow", "title_overflow", "subtitle_overflow", "layout_not_found", "layout_no_title", "missing_font"}:
            status = "needs_review"
            impact = "Check visual fidelity and readability of the affected page(s)."
        elif code in {"slide_limit", "no_new_slides"}:
            status = "missing"
            impact = "Some planned content may be absent."
        elif code in {"low_text_coverage", "blank_page", "page_count_mismatch"}:
            status = "needs_review"
            impact = "The export may not match the editable deck; inspect preview pages."
        out.append({
            "item": code,
            "status": status,
            "reason": msg,
            "impact": impact,
        })
    return out


def _dedupe_uncertainty(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for it in items:
        item = str(it.get("item") or "")
        reason = str(it.get("reason") or "")
        status = str(it.get("status") or "needs_review")
        key = (item, reason, status)
        if key in seen:
            continue
        seen.add(key)
        out.append({"item": item, "status": status, "reason": reason,
                    "impact": str(it.get("impact") or "")})
    return out


def _artifact_status(context: Mapping[str, Any], manifest: Mapping[str, Any],
                     build_report: Mapping[str, Any] | None, render_report: Mapping[str, Any] | None,
                     validation_report: Mapping[str, Any] | None, preserve_audit: Mapping[str, Any],
                     template_audit: Mapping[str, Any], out_dir: Path) -> dict[str, Any]:
    reasons: list[str] = []
    failed = False
    partial = False
    pptx_rel = str((context.get("targets") or {}).get("pptx") or "slides.pptx").replace("\\", "/").lstrip("/")
    pptx_path = out_dir / pptx_rel
    # Prefer a build report path if present.
    if build_report and build_report.get("pptx_path"):
        cand = Path(str(build_report["pptx_path"]))
        if cand.is_file():
            pptx_path = cand
    pptx_ok = False
    slide_count_ok = None
    if pptx_path.is_file() and PPTX_AVAILABLE:
        try:
            prs = Presentation(str(pptx_path))
            pptx_ok = len(prs.slides) > 0
            max_slides = parse_int((context.get("constraints") or {}).get("max_slides"))
            if max_slides is not None:
                slide_count_ok = len(prs.slides) <= max_slides
                if not slide_count_ok:
                    partial = True
                    reasons.append(f"Slide count {len(prs.slides)} exceeds max_slides={max_slides}.")
        except Exception:
            pptx_ok = False
    else:
        reasons.append("No openable PPTX output found.")
    if not pptx_ok:
        failed = True
    # Render completeness.
    checked = bool(render_report and render_report.get("checked"))
    if not checked:
        partial = True
        reasons.append("Rendering/export was not fully verified (PDF/PNG page counts or previews incomplete).")
    else:
        checks = render_report.get("checks") or {}
        blanks = [p for p in checks.get("pngs") or [] if p.get("blank")]
        if blanks:
            partial = True
            reasons.append(f"{len(blanks)} preview page(s) look blank.")
        text = checks.get("text") or {}
        min_cov = text.get("min_coverage")
        if isinstance(min_cov, (int, float)) and min_cov < 0.85:
            partial = True
            reasons.append(f"Rendered text coverage is low (minimum {min_cov}).")
    # Preserve audit.
    if preserve_audit.get("applicable") and preserve_audit.get("all_preserved") is False:
        partial = True
        reasons.append("A preserved starting-deck slide appears modified.")
    # Template compatibility.
    if template_audit.get("available"):
        if template_audit.get("compatible") is False:
            partial = True
            reasons.append("The output does not fully match the supplied template's theme/layouts.")
    # Build warnings and validation errors.
    if build_report:
        for w in build_report.get("warnings") or []:
            if not isinstance(w, Mapping):
                continue
            code = str(w.get("code") or "")
            if code in {"slide_limit", "asset_missing", "picture_failed", "native_table_failed",
                        "template_missing", "template_open_failed", "missing_notes", "notes_write",
                        "body_overflow", "title_overflow", "subtitle_overflow"}:
                partial = True
                reasons.append(f"Build warning {code}: {w.get('message', '')}")
    if validation_report and validation_report.get("error_count"):
        partial = True
        reasons.append(f"Deck-plan validator reported {validation_report['error_count']} error(s).")
    # Required files (result is written after this check; exclude it here).
    required = []
    oc = context.get("output_contract") or {}
    for f in oc.get("required_files") or []:
        if isinstance(f, str) and f.strip():
            required.append(f.strip().replace("\\", "/"))
    required_missing = []
    for f in required:
        p = Path(f)
        target = p if p.is_absolute() else out_dir / p
        if p.name.lower() == "result.json" or (p.suffix.lower() == ".json" and "result" in p.stem.lower()):
            continue
        if not target.is_file():
            required_missing.append(f)
    if required_missing:
        partial = True
        reasons.append(f"Required file(s) missing: {required_missing}")
    raw_status = "failed" if failed else "partial" if partial else "success"
    return {"raw_status": raw_status, "pptx_ok": pptx_ok, "slide_count_ok": slide_count_ok,
            "render_checked": checked, "reasons": reasons, "required_missing": required_missing}


def _status_enum(contract: Any) -> list[Any]:
    if not isinstance(contract, Mapping):
        return []
    defs = _collect_defs(contract)
    root = _resolve_schema(contract, defs)
    props = root.get("properties") if isinstance(root.get("properties"), Mapping) else {}
    status_schema = props.get("status") or props.get("outcome")
    if isinstance(status_schema, Mapping):
        s = _resolve_schema(status_schema, defs)
        enum = s.get("enum")
        if isinstance(enum, list):
            return enum
    # Fallback: find a property named status in nested contract shapes.
    def walk(obj: Any) -> list[Any]:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                if _norm_key(k) in {"status", "outcome"} and isinstance(v, Mapping):
                    e = v.get("enum")
                    if isinstance(e, list):
                        return e
                found = walk(v)
                if found:
                    return found
        elif isinstance(obj, list):
            for v in obj:
                found = walk(v)
                if found:
                    return found
        return []
    return walk(contract)


def _map_status(raw: str, allowed: Sequence[Any]) -> str:
    choices = [str(x) for x in allowed if isinstance(x, (str, int, float))]
    if not choices:
        return raw
    if raw in choices:
        return raw
    aliases = {
        "success": ["success", "completed", "complete", "done", "ok", "succeeded", "pass", "passed"],
        "partial": ["partial", "completed_with_limits", "completed_with_issues", "incomplete", "degraded", "needs_review", "partly_done", "partial_success"],
        "failed": ["failed", "failure", "error", "unable", "blocked"],
    }
    for candidate in aliases.get(raw, []):
        for choice in choices:
            if choice.lower() == candidate:
                return choice
    # Sensible fallbacks constrained to the enum.  Never silently upgrade a
    # partial/failed outcome to a complete/success one just because the enum is
    # coarse.
    if raw == "success":
        for c in choices:
            if c.lower() in {"completed", "ok", "done", "complete", "passed"}:
                return c
    if raw == "partial":
        for c in choices:
            if "part" in c.lower() or "limit" in c.lower() or "incomplet" in c.lower() or "review" in c.lower():
                return c
        for candidate in aliases.get("failed", []):
            for c in choices:
                if c.lower() == candidate:
                    return c
    if raw == "failed":
        for candidate in aliases.get("failed", []):
            for c in choices:
                if c.lower() == candidate:
                    return c
        for c in choices:
            if "part" in c.lower() or "limit" in c.lower() or "incomplet" in c.lower():
                return c
    return choices[0]


# ---------------------------------------------------------------------------
# Main assembly
# ---------------------------------------------------------------------------

def _load_optional(path: Path | None) -> Any:
    if path is None:
        return None
    try:
        if path.is_file():
            return load_json(path)
    except Exception:
        pass
    return None


def _required_fields(context: Mapping[str, Any]) -> list[str]:
    oc = context.get("output_contract") or {}
    out = []
    for f in oc.get("required_fields") or []:
        if isinstance(f, str) and f not in SCHEMA_META and f not in out:
            out.append(f)
    for f in (oc.get("properties") or {}).keys():
        if isinstance(f, str) and f not in SCHEMA_META and f not in out:
            out.append(f)
    return out


def _field_value(field: str, std: Mapping[str, Any]) -> Any:
    if field in std:
        return std[field]
    k = _norm_key(field)
    alias = {
        "caseid": "case_id", "mode": "mode", "taskmode": "mode", "status": "status",
        "outcome": "status", "deck": "deck", "presentation": "deck", "slides": "deck",
        "evidence": "evidence_map", "evidence_mapping": "evidence_map", "page_evidence": "evidence_map",
        "rendering": "rendering", "render": "rendering", "rendering_report": "rendering",
        "changes": "change_records", "change_log": "change_records",
        "sources": "sources", "source_files": "sources", "inputs": "sources",
        "uncertainty": "uncertainty", "uncertainties": "uncertainty",
        "limits": "limits", "limitations": "limits",
        "pptx_path": "pptx_path", "slides_path": "pptx_path", "presentation_path": "pptx_path",
        "pptx": "pptx_path", "deck_file": "pptx_path", "slides_file": "pptx_path",
        "pdf_path": "pdf_path", "preview_pdf_path": "pdf_path", "pdf": "pdf_path",
        "preview_pngs": "preview_pngs", "png_paths": "preview_pngs", "slide_images": "preview_pngs",
        "page_images": "preview_pngs", "previews": "preview_pngs",
        "evidence_map_path": "evidence_map_path", "evidence_path": "evidence_map_path",
        "slide_manifest_path": "slide_manifest_path", "manifest_path": "slide_manifest_path",
        "slide_manifest": "slide_manifest_path", "manifest": "slide_manifest_path",
        "change_log_path": "change_log_path", "changes_path": "change_log_path",
        "report_path": "report_path", "report_file": "report_path", "report": "report_path",
        "build_report_path": "build_report_path", "render_report_path": "render_report_path",
        "validation_report_path": "validation_report_path",
        "preserve_audit_path": "preserve_audit_path", "template_audit_path": "template_audit_path",
        "required_questions": "required_questions",
        "slide_count": "slide_count", "slide_count_actual": "slide_count", "slides_count": "slide_count",
        "template_used": "template_used", "template": "template_used",
        "starting_deck_used": "starting_deck_used", "starting_deck": "starting_deck_used",
        "title": "deck_title", "deck_title": "deck_title", "audience": "audience",
        "time_minutes": "time_minutes", "max_slides": "max_slides", "main_line": "main_line",
        "rendering_checked": "render_checked", "render_checked": "render_checked",
        "rendered": "render_checked", "preview_ready": "render_checked",
    }.get(k, field)
    if alias in std:
        return std[alias]
    return None


def finalize(case_context: Mapping[str, Any], plan: Mapping[str, Any], paper_evidence: Mapping[str, Any] | None,
             template_profile: Mapping[str, Any] | None, out_dir: Path, *,
             build_report_path: Path | None = None, render_report_path: Path | None = None,
             manifest_path: Path | None = None, change_log_path: Path | None = None,
             validation_report_path: Path | None = None) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    build_report = _load_optional(build_report_path or out_dir / "build_report.json") or {}
    render_report = _load_optional(render_report_path or out_dir / "render_report.json") or {}
    manifest = _load_optional(manifest_path or out_dir / "slide_manifest.json") or {}
    change_log = _load_optional(change_log_path or out_dir / "change_log.json") or {}
    # Fresh validation is authoritative for final status.
    validation_report = None
    if VALIDATOR_AVAILABLE and paper_evidence is not None:
        try:
            validation_report = validate_plan_fn(plan, paper_evidence, case_context, template_profile)
            dump_json(out_dir / "validation_report.json", validation_report)
        except Exception as exc:
            validation_report = {"valid": False, "error_count": 1, "warning_count": 0,
                                 "errors": [{"code": "validator_exception", "message": f"{type(exc).__name__}: {exc}"}],
                                 "warnings": [], "summary": {}}
    elif validation_report_path:
        validation_report = _load_optional(validation_report_path)
        if validation_report is not None:
            dump_json(out_dir / "validation_report.json", validation_report)
    if isinstance(validation_report, Mapping):
        validation_report = dict(validation_report)
        if "error_count" not in validation_report:
            validation_report["error_count"] = len(validation_report.get("errors") or [])
        if "warning_count" not in validation_report:
            validation_report["warning_count"] = len(validation_report.get("warnings") or [])
        validation_report["valid"] = validation_report.get("valid", validation_report["error_count"] == 0)
    if not manifest:
        manifest = {"slides": [], "deck": {}, "case_id": case_context.get("case_id")}
    # Paths.
    targets = case_context.get("targets") or {}
    pptx_rel = str(targets.get("pptx") or "slides.pptx").replace("\\", "/").lstrip("/")
    pptx_path = out_dir / pptx_rel
    if build_report.get("pptx_path"):
        cand = Path(str(build_report["pptx_path"]))
        if cand.is_file():
            pptx_path = cand
    # Prefer the render report's actual PDF path if it exists.
    pdf_path: Path | None = None
    if render_report.get("pdf_path"):
        cand = Path(str(render_report["pdf_path"]))
        if cand.is_file():
            pdf_path = cand
    if pdf_path is None:
        target_pdf = out_dir / str(targets.get("pdf") or "preview/preview.pdf").replace("\\", "/").lstrip("/")
        if target_pdf.is_file():
            pdf_path = target_pdf
    png_paths = []
    for p in (render_report.get("png_paths") or []):
        try:
            pp = Path(str(p))
            if pp.is_file():
                png_paths.append(pp)
        except Exception:
            pass
    # Audits.
    requested_preserve = parse_preserve((case_context.get("constraints") or {}).get("preserve_slides"))
    starting_path = Path(str(case_context["starting_deck"])) if case_context.get("starting_deck") else None
    existing_count = parse_int(build_report.get("existing_slides")) if build_report else None
    if existing_count is None and starting_path and starting_path.is_file() and PPTX_AVAILABLE:
        try:
            existing_count = len(Presentation(str(starting_path)).slides)
        except Exception:
            existing_count = None
    if existing_count is None:
        existing_count = 0
    preserve_audit = {"applicable": False, "all_preserved": None}
    if build_report.get("starting_deck_used") and starting_path and starting_path.is_file():
        if "preserved_existing_indices" in build_report:
            check_indices = [int(x) for x in (build_report.get("preserved_existing_indices") or []) if parse_int(x)]
        else:
            edited_indices = set()
            for rec in manifest.get("slides") or []:
                if isinstance(rec, Mapping) and rec.get("edited"):
                    si = parse_int(rec.get("index"))
                    if si:
                        edited_indices.add(si)
            check_indices = [i for i in range(1, existing_count + 1) if i not in edited_indices]
        preserve_audit = _preserve_audit(starting_path, pptx_path, existing_count, requested_preserve, check_indices)
        dump_json(out_dir / "preserve_audit.json", preserve_audit)
    template_path = Path(str(case_context["template_file"])) if case_context.get("template_file") else None
    template_audit = _template_audit(template_path, pptx_path, template_profile, build_report)
    if template_audit.get("available"):
        dump_json(out_dir / "template_audit.json", template_audit)
    # Status / checks.
    status_info = _artifact_status(case_context, manifest, build_report, render_report, validation_report,
                                   preserve_audit, template_audit, out_dir)
    raw_status = status_info["raw_status"]
    # Some build warnings are informational rather than deliverable blockers.
    allowed_status = _status_enum((case_context.get("output_contract") or {}).get("contract"))
    status = _map_status(raw_status, allowed_status)
    # Evidence map.
    evidence_entries = _logical_evidence_entries(manifest, plan)
    # Deck object.
    new_specs = [s for s in (plan.get("slides") or []) if not s.get("preserve")]
    deck_slides = _deck_slides(manifest, plan)
    base_mode = str(build_report.get("base_mode") or "")
    deck = {
        "title": str((plan.get("deck") or {}).get("title") or (manifest.get("deck") or {}).get("title") or ""),
        "audience": (plan.get("deck") or {}).get("audience") or (case_context.get("constraints") or {}).get("audience"),
        "time_minutes": parse_int((plan.get("deck") or {}).get("time_minutes")) if (plan.get("deck") or {}).get("time_minutes") is not None else parse_int((case_context.get("constraints") or {}).get("time_minutes")),
        "max_slides": parse_int((case_context.get("constraints") or {}).get("max_slides")),
        "slide_count_actual": len(deck_slides),
        "main_line": str((plan.get("deck") or {}).get("main_line") or (manifest.get("deck") or {}).get("main_line") or ""),
        "template_used": _as_posix(template_path) if template_audit.get("compatible") else None,
        "starting_deck_used": _as_posix(starting_path) if base_mode == "starting" else None,
        "slides": deck_slides,
    }
    if deck["time_minutes"] is None:
        deck["time_minutes"] = None
    if deck["max_slides"] is None:
        deck["max_slides"] = None
    # Rendering object.
    render_checked = bool(render_report.get("checked"))
    font_plan = (build_report or {}).get("font_plan") or {}
    required_fonts: list[str] = []
    any_cjk = False
    for ms in manifest.get("slides") or []:
        for t in (ms.get("notes"), ms.get("title"), ms.get("claim")):
            if isinstance(t, str) and re.search(r"[\u3400-\u9fff]", t):
                any_cjk = True
        for b in ms.get("bullets") or []:
            if isinstance(b, Mapping) and re.search(r"[\u3400-\u9fff]", str(b.get("text") or "")):
                any_cjk = True
    for k in ("major_latin", "minor_latin") + (("cjk_title", "cjk_body") if any_cjk else ()):
        v = font_plan.get(k)
        if isinstance(v, str) and v and v not in required_fonts:
            required_fonts.append(v)
    missing_fonts = []
    try:
        missing_fonts = [str(x) for x in ((render_report.get("checks") or {}).get("fonts") or {}).get("missing_fonts") or font_plan.get("missing_fonts") or []]
    except Exception:
        missing_fonts = []
    fonts_block = {"required_fonts": required_fonts, "missing_fonts": list(dict.fromkeys(missing_fonts))}
    renderer_info = render_report.get("renderer") or {}
    renderer_cmd = ""
    if renderer_info.get("mode") == "soffice":
        cmd = (renderer_info.get("result") or {}).get("command")
        if isinstance(cmd, list):
            renderer_cmd = " ".join(str(x) for x in cmd)
        else:
            renderer_cmd = "soffice --headless --convert-to pdf"
        if renderer_info.get("pdf_to_png") and renderer_info["pdf_to_png"].get("dpi"):
            renderer_cmd += f" + PDF->PNG ({renderer_info.get('png_source', 'auto')}, {renderer_info['pdf_to_png'].get('dpi')} dpi)"
    elif renderer_info.get("mode"):
        renderer_cmd = f"{renderer_info.get('mode')} (external platform office renderer) + {renderer_info.get('png_source', 'png')}"
    page_counts = render_report.get("page_counts") if isinstance(render_report.get("page_counts"), Mapping) else {}
    rendering = {
        "pptx_path": _as_posix(pptx_path),
        "pdf_path": _as_posix(pdf_path) if pdf_path else None,
        "png_paths": [_as_posix(p) for p in png_paths],
        "page_counts": {
            "pptx": parse_int(page_counts.get("pptx")) if page_counts.get("pptx") is not None else None,
            "pdf": parse_int(page_counts.get("pdf")) if page_counts.get("pdf") is not None else None,
            "png": parse_int(page_counts.get("png")) if page_counts.get("png") is not None else None,
        },
        "font_check": fonts_block,
        "renderer_cmd": renderer_cmd or "...",
        "checked": render_checked,
    }
    # Sources.
    source_objs = _source_objects(case_context, out_dir)
    # Change records.
    changes = []
    for c in (change_log.get("changes") if isinstance(change_log, Mapping) else []) or []:
        if not isinstance(c, Mapping):
            continue
        before = c.get("before_summary")
        after = c.get("after_summary")
        if isinstance(before, (list, tuple)):
            before = " | ".join(str(x) for x in before)
        if isinstance(after, (list, tuple)):
            after = " | ".join(str(x) for x in after)
        changes.append({
            "slide_index": parse_int(c.get("slide_index")) if c.get("slide_index") is not None else None,
            "action": str(c.get("action") or "modified"),
            "what": str(c.get("what") or ""),
            "why": str(c.get("why") or ""),
            "before_summary": str(before or ""),
            "after_summary": str(after or ""),
        })
    # Uncertainty and limits.
    uncertainty_items: list[dict[str, Any]] = []
    # Plan-supplied uncertainty.
    for u in plan.get("uncertainty") or []:
        if isinstance(u, Mapping):
            uncertainty_items.append({
                "item": str(u.get("item") or "Plan uncertainty"),
                "status": str(u.get("status") or "needs_review"),
                "reason": str(u.get("reason") or u.get("message") or ""),
                "impact": str(u.get("impact") or ""),
            })
        elif u:
            uncertainty_items.append({"item": "Plan uncertainty", "status": "needs_review",
                                      "reason": str(u), "impact": "Review before use."})
    if build_report:
        uncertainty_items.extend(_warnings_to_uncertainty(build_report.get("warnings") or [], "build"))
    if validation_report:
        for err in validation_report.get("errors") or []:
            if isinstance(err, Mapping):
                uncertainty_items.append({
                    "item": f"Validation error: {err.get('code') or 'error'}",
                    "status": "needs_review",
                    "reason": str(err.get("message") or ""),
                    "impact": "The plan or deck may not satisfy the task constraints.",
                })
        for err in validation_report.get("warnings") or []:
            if isinstance(err, Mapping) and str(err.get("code") or "") in {"numeric_not_found", "quote_not_found", "figure_caption_mismatch", "figure_ref_unknown", "caption_kind_mismatch", "required_question", "preserve_range"}:
                uncertainty_items.append({
                    "item": f"Validation warning: {err.get('code') or 'warning'}",
                    "status": "needs_review",
                    "reason": str(err.get("message") or ""),
                    "impact": "Check source anchor / claim fidelity for the flagged slide.",
                })
    if render_report:
        for err in render_report.get("errors") or []:
            uncertainty_items.append({"item": "Rendering error", "status": "degraded",
                                      "reason": str(err), "impact": "Preview/export may be incomplete."})
        for w in render_report.get("warnings") or []:
            if "blank" in str(w).lower() or "coverage" in str(w).lower() or "mismatch" in str(w).lower():
                uncertainty_items.append({"item": "Render check warning", "status": "needs_review",
                                          "reason": str(w), "impact": "Inspect the exported preview against the editable PPTX."})
    if preserve_audit.get("applicable") and preserve_audit.get("all_preserved") is False:
        uncertainty_items.append({
            "item": "Preserved starting-deck slide changed",
            "status": "missing",
            "reason": "Content or metadata differs from the starting deck baseline: " + ", ".join(str(m.get("index")) for m in preserve_audit.get("mismatches") or []),
            "impact": "Preservation constraint may be violated; inspect preserve_audit.json.",
        })
    if template_audit.get("available") and template_audit.get("compatible") is False:
        uncertainty_items.append({
            "item": "Template compatibility",
            "status": "degraded",
            "reason": "The output does not fully match the supplied template's layouts/theme.",
            "impact": "Institution-specific template constraints may not be met; inspect template_audit.json.",
        })
    for f in status_info.get("required_missing") or []:
        uncertainty_items.append({
            "item": "Required output file",
            "status": "missing",
            "reason": f"Required file not found: {f}",
            "impact": "Contract completeness may be affected.",
        })
    # Font/missing font context.
    if missing_fonts:
        uncertainty_items.append({
            "item": "Font availability",
            "status": "needs_review",
            "reason": "Template fonts reported missing in the runtime: " + ", ".join(missing_fonts[:10]),
            "impact": "Fallback fonts may change text metrics; the rendered preview was checked, but a machine with the original fonts may differ.",
        })
    if not render_checked and not (render_report.get("errors") or []):
        uncertainty_items.append({
            "item": "Rendering check",
            "status": "degraded",
            "reason": "The PDF/PNG export could not be fully verified (page counts or preview files incomplete).",
            "impact": "Deliverable includes an editable PPTX but preview/completeness is not certified.",
        })
    if status == "partial" and not uncertainty_items:
        uncertainty_items.append({
            "item": "Partial delivery",
            "status": "needs_review",
            "reason": "; ".join(status_info.get("reasons") or []) or "One or more checks were incomplete.",
            "impact": "Review before formal use.",
        })
    if status == "failed" and not uncertainty_items:
        uncertainty_items.append({
            "item": "Failed delivery",
            "status": "missing",
            "reason": "; ".join(status_info.get("reasons") or []) or "No openable PPTX was produced.",
            "impact": "The task output is incomplete.",
        })
    uncertainty = _dedupe_uncertainty(uncertainty_items)
    limits: list[str] = []
    for l in plan.get("limitations") or []:
        if l:
            limits.append(str(l))
    if build_report.get("starting_deck_used"):
        limits.append("Preserved starting-deck slides were kept unchanged; their existing speaker notes and formatting reflect the input deck.")
    if build_report.get("template_slides_removed"):
        limits.append(f"{build_report.get('template_slides_removed')} template sample slide(s) were removed so the new deck does not carry example content.")
    if (build_report.get("footer_mode") or "") == "static":
        limits.append("Footer, date and page-number placeholders were materialised as editable static text derived from the template master to keep rendered exports clean; they are not automatic fields and will not update if the deck is later reordered.")
    limits.append("Slide copy and narrative were generated from the supplied paper PDF; scientific intent and wording should be reviewed by the presenter before formal circulation.")
    limits.append("Figures and tables are reproduced from the source paper for scholarly presentation; rights remain with the original authors.")
    limits.append("Automated checks verify file structure, rendering page counts, text coverage and preservation; they do not replace a human review of scientific accuracy or visual design.")
    # Some extra generic entries only when relevant.
    if template_audit.get("available") and template_audit.get("theme_match") is False:
        limits.append("The starting deck and supplied template have different theme palettes/fonts; new slides follow the base presentation's layouts.")
    # Standard payload.
    _ev_rel = str(targets.get("evidence_map") or "evidence_map.json").replace("\\", "/").lstrip("/")
    _man_rel = str(targets.get("manifest") or "slide_manifest.json").replace("\\", "/").lstrip("/")
    _chg_rel = str(targets.get("change_log") or "change_log.json").replace("\\", "/").lstrip("/")
    _rep_rel = str(targets.get("report") or "report.md").replace("\\", "/").lstrip("/")
    std: dict[str, Any] = {
        "case_id": str(case_context.get("case_id") or manifest.get("case_id") or ""),
        "mode": "edit" if (case_context.get("mode") == "edit") else "generate",
        "status": status,
        "deck": deck,
        "evidence_map": evidence_entries,
        "rendering": rendering,
        "change_records": changes,
        "sources": [s["path"] for s in source_objs],
        "uncertainty": uncertainty,
        "limits": limits,
        "pptx_path": _as_posix(pptx_path),
        "pdf_path": _as_posix(pdf_path) if pdf_path else None,
        "preview_pngs": [_as_posix(p) for p in png_paths],
        "slide_count": len(deck_slides),
        "template_used": _as_posix(template_path) if template_audit.get("compatible") else None,
        "starting_deck_used": _as_posix(starting_path) if base_mode == "starting" else None,
        "evidence_map_path": _as_posix(out_dir / _ev_rel),
        "slide_manifest_path": _as_posix(out_dir / _man_rel),
        "change_log_path": _as_posix(out_dir / _chg_rel),
        "report_path": _as_posix(out_dir / _rep_rel),
        "build_report_path": _as_posix(Path(build_report_path) if build_report_path else out_dir / "build_report.json"),
        "render_report_path": _as_posix(Path(render_report_path) if render_report_path else out_dir / "render_report.json"),
        "validation_report_path": _as_posix(out_dir / "validation_report.json"),
        "preserve_audit_path": _as_posix(out_dir / "preserve_audit.json") if preserve_audit.get("applicable") else None,
        "template_audit_path": _as_posix(out_dir / "template_audit.json") if template_audit.get("available") else None,
        "required_questions": (case_context.get("constraints") or {}).get("required_questions") or [],
        # useful non-public aliases for custom contracts
        "deck_title": deck.get("title"),
        "audience": deck.get("audience"),
        "time_minutes": deck.get("time_minutes"),
        "max_slides": deck.get("max_slides"),
        "main_line": deck.get("main_line"),
        "render_checked": bool(render_checked),
        "sources_detail": source_objs,
    }
    # Output contract field selection.
    oc = case_context.get("output_contract") or {}
    contract = oc.get("contract")
    declared = list((oc.get("properties") or {}).keys()) if isinstance(oc.get("properties"), Mapping) else []
    required = list(oc.get("required_fields") or [])
    top_strict = _top_level_strict(contract) if contract is not None else False
    field_order: list[str] = []
    if top_strict and (declared or required):
        for f in required:
            if f not in field_order:
                field_order.append(f)
        for f in declared:
            if f not in field_order:
                field_order.append(f)
        for f in ("case_id", "status"):
            if f not in field_order:
                field_order.append(f)
    else:
        for f in required:
            if f not in field_order:
                field_order.append(f)
        for f in declared:
            if f not in field_order:
                field_order.append(f)
        for f in STANDARD_TOP_KEYS:
            if f not in field_order:
                field_order.append(f)
        for f in ("deck_title", "audience", "time_minutes", "max_slides", "main_line",
                  "render_checked", "sources_detail", "evidence_map_path",
                  "slide_manifest_path", "change_log_path", "report_path",
                  "build_report_path", "render_report_path", "validation_report_path",
                  "preserve_audit_path", "template_audit_path", "required_questions"):
            if f not in field_order:
                field_order.append(f)
    result: OrderedDict[str, Any] = OrderedDict()
    # Ensure case_id first, then contract order. Status placed after case_id if not ordered.
    result["case_id"] = std["case_id"]
    if "status" not in field_order:
        result["status"] = std["status"]
    for field in field_order:
        if field == "case_id":
            continue
        value = _field_value(field, std)
        if value is None and field in std:
            value = std[field]
        result[field] = value
    # If a strict contract did not declare status, retain it so the task's
    # honesty requirement is still met; note that schema validation may reject it.
    if "status" not in result:
        result["status"] = status
    # Unknown required fields get an explicit null and an uncertainty note.
    unknown_required = []
    for field in required:
        if field not in result:
            result[field] = None
            unknown_required.append(field)
    if unknown_required:
        result.setdefault("uncertainty", [])
        if isinstance(result["uncertainty"], list):
            result["uncertainty"].append({
                "item": "Unprovided contract field(s)",
                "status": "missing",
                "reason": "The output contract requires field(s) not derivable from the run: " + ", ".join(unknown_required),
                "impact": "The result may be contract-incomplete; inspect the case contract.",
            })
    # Adapt nested shape if we can resolve top-level field schemas.
    defs = _collect_defs(contract) if contract is not None else {}
    props = oc.get("properties") if isinstance(oc.get("properties"), Mapping) else {}
    sroot = _resolve_schema(contract, defs) if isinstance(contract, Mapping) else {}
    root_props = sroot.get("properties") if isinstance(sroot.get("properties"), Mapping) else {}

    def _field_schema(name: str) -> Any:
        if name in props:
            return props[name]
        if name in root_props:
            return root_props[name]
        return None

    # Field-specific reshaping before generic schema adaptation.
    for field in list(result.keys()):
        if field in ("case_id", "status"):
            continue
        sch = _field_schema(field)
        if sch is None:
            continue
        try:
            s = _resolve_schema(sch, defs)
            typ = _schema_type(s)
            item_schema = s.get("items") if isinstance(s.get("items"), Mapping) else None
            item_type = _schema_type(_resolve_schema(item_schema, defs)) if item_schema is not None else None
            nk = _norm_key(field)
            if nk in {"slides", "pages"} and typ == "array":
                dv = result[field]
                if isinstance(dv, Mapping) and isinstance(dv.get("slides"), list):
                    result[field] = dv["slides"]
                else:
                    result[field] = deck_slides
            elif nk in {"sources", "source_files", "inputs", "references"} and typ == "array":
                if item_type == "object":
                    result[field] = source_objs
                else:
                    result[field] = [str(x) for x in (std.get("sources") or [])]
            elif nk in {"uncertainty", "uncertainties"} and typ == "array" and item_type == "string":
                result[field] = [
                    f"[{u.get('status')}] {u.get('item')}: {u.get('reason')} — {u.get('impact')}"
                    for u in uncertainty
                ]
            elif nk in {"evidence_map", "evidence", "page_evidence", "evidence_mapping"} and typ == "object":
                entries_val = result[field]
                if isinstance(entries_val, list):
                    eprops, ereq, eaddl = _object_info(s, defs)
                    wrapper_key = None
                    for cand in ("entries", "items", "records", "evidence", "pages", "slides", "map"):
                        csch = eprops.get(cand)
                        if csch is not None and _schema_type(_resolve_schema(csch, defs)) == "array":
                            wrapper_key = cand
                            break
                    if wrapper_key:
                        wrapper = {wrapper_key: entries_val}
                        for cnt in ("count", "total", "slide_count", "n"):
                            if cnt in eprops and cnt not in wrapper:
                                wrapper[cnt] = len(entries_val)
                        for r in ereq:
                            wrapper.setdefault(r, None)
                        result[field] = wrapper
                    elif isinstance(eaddl, Mapping):
                        result[field] = {str(i + 1): e for i, e in enumerate(entries_val)}
                    else:
                        result[field] = {"entries": entries_val, "count": len(entries_val)}
            elif nk in {"limits", "limitations"} and typ == "array" and item_type == "object":
                lprops, _, _ = _object_info(s, defs)
                key = "text" if "text" in lprops else ("value" if "value" in lprops else "item")
                result[field] = [{key: str(x)} for x in (result[field] or [])]
            elif nk in {"deck", "presentation"} and typ == "array":
                dv = result[field]
                result[field] = dv.get("slides", []) if isinstance(dv, Mapping) else dv
        except Exception:
            pass
    for field in list(result.keys()):
        if field in ("case_id",):
            continue
        sch = _field_schema(field)
        if sch is not None:
            try:
                result[field] = _adapt_value(result[field], sch, defs)
            except Exception:
                pass
    # Remove any accidental JSON-schema meta keys from the payload.
    result = OrderedDict((k, v) for k, v in result.items() if k not in SCHEMA_META and not str(k).startswith("$"))
    result = _clean_for_json(result)
    # Optional schema validation if jsonschema happens to be installed.
    schema_check = {"available": JSONSCHEMA_AVAILABLE, "valid": None, "errors": []}
    if JSONSCHEMA_AVAILABLE and isinstance(contract, Mapping) and ("properties" in contract or "type" in contract):
        try:
            jsonschema.validate(instance=result, schema=contract)
            schema_check["valid"] = True
        except Exception as exc:
            schema_check["valid"] = False
            schema_check["errors"] = [str(exc)[:500]]
    # Files.
    # Evidence map as a top-level array (matching the public evidence_map field).
    evidence_target = out_dir / str(targets.get("evidence_map") or "evidence_map.json").replace("\\", "/").lstrip("/")
    dump_json(evidence_target, evidence_entries)
    # Plan snapshot (text only; aids reproducibility).
    try:
        plan_out = out_dir / "deck_plan.json"
        if not plan_out.exists():
            dump_json(plan_out, plan)
    except Exception:
        pass
    # required-file aliases (do this before final result so completeness is reflected)
    required = [str(x).replace("\\", "/") for x in ((case_context.get("output_contract") or {}).get("required_files") or []) if isinstance(x, str) and x.strip()]
    copies = {
        "evidence_map.json": evidence_target,
        "change_log.json": change_log_path or out_dir / "change_log.json",
        "slide_manifest.json": manifest_path or out_dir / "slide_manifest.json",
        "render_report.json": render_report_path or out_dir / "render_report.json",
        "build_report.json": build_report_path or out_dir / "build_report.json",
        "validation_report.json": out_dir / "validation_report.json",
        "preserve_audit.json": out_dir / "preserve_audit.json",
        "template_audit.json": out_dir / "template_audit.json",
    }
    for req in required:
        p = Path(req)
        dst = p if p.is_absolute() else out_dir / p
        if dst.is_file():
            continue
        stem = p.stem.lower()
        low = p.name.lower()
        src: Path | None = None
        if low.endswith(".json") or low.endswith(".md"):
            if "evidence" in stem:
                src = evidence_target
            elif "manifest" in stem:
                src = manifest_path or out_dir / "slide_manifest.json"
            elif "change" in stem:
                src = change_log_path or out_dir / "change_log.json"
            elif "render" in stem:
                src = render_report_path or out_dir / "render_report.json"
            elif "build" in stem:
                src = build_report_path or out_dir / "build_report.json"
            elif "validation" in stem or "audit" in stem:
                src = out_dir / "validation_report.json" if "validation" in stem else None
            elif "report" in stem or low.endswith(".md"):
                src = out_dir / "report.md"
        if src is not None and src.is_file():
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
            except Exception:
                pass
    # Determine result path(s).
    result_targets = []
    target_result = out_dir / str(targets.get("result") or "result.json").replace("\\", "/").lstrip("/")
    result_targets.append(target_result)
    for req in required:
        p = Path(req)
        if p.name.lower() == "result.json" or (p.suffix.lower() == ".json" and "result" in p.stem.lower()):
            dst = p if p.is_absolute() else out_dir / p
            if dst not in result_targets:
                result_targets.append(dst)
    # Write report.md before copying alias.
    report_text = _report_markdown(case_context, plan, manifest, deck, evidence_entries, rendering,
                                   changes, source_objs, uncertainty, limits, validation_report,
                                   preserve_audit, template_audit, status_info, schema_check, status)
    report_target = out_dir / str(targets.get("report") or "report.md").replace("\\", "/").lstrip("/")
    report_target.parent.mkdir(parents=True, exist_ok=True)
    report_target.write_text(report_text, encoding="utf-8")
    for req in required:
        p = Path(req)
        if p.suffix.lower() == ".md" and "report" in p.stem.lower():
            dst = p if p.is_absolute() else out_dir / p
            if dst != report_target:
                try:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_text(report_text, encoding="utf-8")
                except Exception:
                    pass
        if p.suffix.lower() == ".png":
            # Handled by render_check; absence is recorded.
            pass
    # Ensure evidence aliases by path (required file may say "evidence.json").
    for req in required:
        p = Path(req)
        dst = p if p.is_absolute() else out_dir / p
        if dst.is_file():
            continue
        low = p.name.lower()
        if low.endswith(".json"):
            stem = p.stem.lower()
            key = None
            if "evidence" in stem:
                key = "@evidence"
            elif "manifest" in stem:
                key = "@manifest"
            elif "change" in stem:
                key = "@change"
            elif "render" in stem:
                key = "@render"
            elif "build" in stem:
                key = "@build"
            if key:
                src = {"@evidence": evidence_target,
                       "@manifest": manifest_path or out_dir / "slide_manifest.json",
                       "@change": change_log_path or out_dir / "change_log.json",
                       "@render": render_report_path or out_dir / "render_report.json",
                       "@build": build_report_path or out_dir / "build_report.json"}[key]
                if src.is_file():
                    try:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(src.read_bytes())
                    except Exception:
                        pass
    # Write result after all checks; include required missing files in uncertainty (if not already).
    for dst in result_targets:
        try:
            dump_json(dst, result)
        except Exception:
            # ensure parent exists then retry
            dst.parent.mkdir(parents=True, exist_ok=True)
            dump_json(dst, result)
    # Final completeness check; if required files are now present that's good.
    # We cannot add new fields after writing without rewriting; do a second pass
    # only when a required non-result file is still missing.
    still_missing = []
    for req in required:
        p = Path(req)
        dst = p if p.is_absolute() else out_dir / p
        if not dst.is_file():
            still_missing.append(req)
    if still_missing:
        # Record in report.md as a final note; result uncertainty already notes
        # files missing before result write.  Rewrite report if needed.
        try:
            with report_target.open("a", encoding="utf-8") as fh:
                fh.write("\n## Final file check\n\n")
                fh.write("The following required output files were still missing after assembly:\n")
                for f in still_missing:
                    fh.write(f"- `{f}`\n")
        except Exception:
            pass
    return {
        "result": result, "status": result.get("status"), "case_id": result.get("case_id"),
        "result_paths": [_as_posix(p) for p in result_targets],
        "evidence_map_path": _as_posix(evidence_target), "report_path": _as_posix(report_target),
        "preserve_audit": preserve_audit, "template_audit": template_audit,
        "validation_errors": (validation_report or {}).get("error_count"),
        "schema_check": schema_check, "still_missing": still_missing,
        "uncertainty": uncertainty,
    }


def _report_markdown(case_context: Mapping[str, Any], plan: Mapping[str, Any], manifest: Mapping[str, Any],
                     deck: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]], rendering: Mapping[str, Any],
                     changes: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, Any]],
                     uncertainty: Sequence[Mapping[str, Any]], limits: Sequence[str],
                     validation_report: Mapping[str, Any] | None, preserve_audit: Mapping[str, Any],
                     template_audit: Mapping[str, Any], status_info: Mapping[str, Any],
                     schema_check: Mapping[str, Any], status: str = "") -> str:
    lines: list[str] = []
    case_id = str(case_context.get("case_id") or "")
    lines.append("# Paper → Academic Presentation: run report")
    lines.append("")
    lines.append(f"- **Case id**: `{case_id}`")
    lines.append(f"- **Status**: `{status or 'unknown'}`")
    lines.append("")
    lines.append("## Deck")
    lines.append("")
    lines.append(f"- Title: {deck.get('title') or ''}")
    lines.append(f"- Audience: {deck.get('audience') or ''}")
    lines.append(f"- Time: {deck.get('time_minutes')} minutes; max slides: {deck.get('max_slides')}; actual: {deck.get('slide_count_actual')}")
    lines.append(f"- Main line: {deck.get('main_line') or ''}")
    lines.append(f"- Template used: {deck.get('template_used') or 'not used / unavailable'}")
    lines.append(f"- Starting deck used: {deck.get('starting_deck_used') or 'no'}")
    lines.append("")
    lines.append("## Page map")
    lines.append("")
    lines.append("| # | Role | Title / claim | Evidence anchor | Preserved | Notes chars |")
    lines.append("|---|---|---|---|---|---|")
    for s in deck.get("slides") or []:
        if not isinstance(s, Mapping):
            continue
        ev = next((e for e in evidence if e.get("slide_index") == s.get("index")), None)
        anchor = ev.get("source_anchor") if ev else ""
        title = str(s.get("title") or s.get("claim") or "").replace("|", "\\|")
        lines.append(f"| {s.get('index')} | {s.get('role')} | {title} | {anchor} | {'yes' if s.get('preserved') else 'no'} | {len(str(s.get('notes') or ''))} |")
    lines.append("")
    lines.append("## Evidence map")
    lines.append("")
    for e in evidence:
        lines.append(f"### Slide {e.get('slide_index')}")
        lines.append("")
        lines.append(f"- Claim: {e.get('claim')}")
        lines.append(f"- Source anchor: {e.get('source_anchor')}")
        lines.append(f"- Verbatim quote: {e.get('verbatim_quote')}")
        lines.append(f"- Kind: {e.get('kind')}; figure policy: {e.get('figure_policy')}; verification: {e.get('verification_status')}")
        lines.append(f"- Subject/control: {e.get('subject_and_control')}")
        lines.append(f"- Value/unit: {e.get('value_and_unit')}")
        lines.append(f"- Condition: {e.get('condition_qualifier')}")
        lines.append("")
    lines.append("## Rendering and verification")
    lines.append("")
    lines.append(f"- PPTX: `{rendering.get('pptx_path')}`")
    lines.append(f"- PDF: `{rendering.get('pdf_path')}`")
    lines.append(f"- Page counts: {rendering.get('page_counts')}")
    lines.append(f"- Checked: {rendering.get('checked')}")
    lines.append(f"- Renderer: {rendering.get('renderer_cmd')}")
    lines.append(f"- Fonts: {rendering.get('font_check')}")
    lines.append(f"- Preserve audit: applicable={preserve_audit.get('applicable')}, all_preserved={preserve_audit.get('all_preserved')}")
    if preserve_audit.get("mismatches"):
        lines.append(f"- Preserve mismatches: {preserve_audit.get('mismatches')}")
    lines.append(f"- Template audit: available={template_audit.get('available')}, compatible={template_audit.get('compatible')}, layouts_used_in_template={template_audit.get('layouts_used_in_template')}")
    if validation_report:
        lines.append(f"- Plan validation: valid={validation_report.get('valid')}, errors={validation_report.get('error_count')}, warnings={validation_report.get('warning_count')}")
        for err in validation_report.get("errors") or []:
            lines.append(f"  - ERROR {err.get('code')}: {err.get('message')}")
    if schema_check:
        lines.append(f"- Output schema quick check: {schema_check}")
    lines.append("")
    lines.append("## Change records")
    lines.append("")
    for c in changes:
        lines.append(f"- slide {c.get('slide_index')}: {c.get('action')} — {c.get('what')} ({c.get('why')})")
    lines.append("")
    lines.append("## Sources")
    lines.append("")
    for s in sources:
        lines.append(f"- `{s.get('path')}` ({s.get('role')}; sha256 `{str(s.get('sha256'))[:16]}…`)")
    lines.append("")
    lines.append("## Uncertainty")
    lines.append("")
    if uncertainty:
        for u in uncertainty:
            lines.append(f"- [{u.get('status')}] {u.get('item')}: {u.get('reason')} — {u.get('impact')}")
    else:
        lines.append("- None recorded by automated checks.")
    lines.append("")
    lines.append("## Limits")
    lines.append("")
    for l in limits:
        lines.append(f"- {l}")
    lines.append("")
    lines.append("## Reproduction")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 scripts/case_probe.py --input /input --work /app/work")
    lines.append("python3 scripts/extract_paper.py --case-context /app/work/case_context.json --work /app/work")
    lines.append("python3 scripts/inspect_template.py --case-context /app/work/case_context.json --out /app/work/template_profile.json")
    lines.append("# author /app/work/deck_plan.json, then:")
    lines.append("python3 scripts/validate_plan.py --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json --case-context /app/work/case_context.json --template-profile /app/work/template_profile.json")
    lines.append("python3 scripts/build_deck.py --plan /app/work/deck_plan.json --case-context /app/work/case_context.json --paper-evidence /app/work/paper_evidence.json --template-profile /app/work/template_profile.json --out /app/output")
    lines.append("python3 scripts/render_check.py --pptx /app/output/slides.pptx --case-context /app/work/case_context.json --out /app/output")
    lines.append("python3 scripts/finalize_result.py --case-context /app/work/case_context.json --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json --template-profile /app/work/template_profile.json --out /app/output")
    lines.append("```")
    lines.append("")
    lines.append("*This report was assembled automatically from the actual build, validation and render artefacts. Automated checks do not replace a human scientific review.*")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Assemble result.json, evidence map and report from real build/render artifacts.")
    ap.add_argument("--case-context", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--paper-evidence")
    ap.add_argument("--template-profile")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--build-report")
    ap.add_argument("--render-report")
    ap.add_argument("--slide-manifest")
    ap.add_argument("--change-log")
    ap.add_argument("--validation-report")
    args = ap.parse_args(argv)
    try:
        ctx = load_json(args.case_context)
        plan_path = Path(args.plan).resolve()
        plan = load_json(plan_path)
        ev_path = Path(args.paper_evidence) if args.paper_evidence else (plan_path.parent / "paper_evidence.json")
        prof_path = Path(args.template_profile) if args.template_profile else (plan_path.parent / "template_profile.json")
        ev = load_json(ev_path) if ev_path.is_file() else None
        profile = load_json(prof_path) if prof_path.is_file() else None
    except Exception as exc:
        print(f"ERROR: could not load inputs: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    try:
        info = finalize(
            ctx, plan, ev, profile, Path(args.out),
            build_report_path=Path(args.build_report) if args.build_report else None,
            render_report_path=Path(args.render_report) if args.render_report else None,
            manifest_path=Path(args.slide_manifest) if args.slide_manifest else None,
            change_log_path=Path(args.change_log) if args.change_log else None,
            validation_report_path=Path(args.validation_report) if args.validation_report else None,
        )
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "case_id": info.get("case_id"), "status": info.get("status"),
        "result_paths": info.get("result_paths"), "evidence_map": info.get("evidence_map_path"),
        "report": info.get("report_path"), "validation_errors": info.get("validation_errors"),
        "schema_check": info.get("schema_check"), "still_missing": info.get("still_missing"),
        "uncertainty_count": len(info.get("uncertainty") or []),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
