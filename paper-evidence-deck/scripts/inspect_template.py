#!/usr/bin/env python3
"""Inspect a PowerPoint template / starting deck without changing it.

Usage:
    python3 inspect_template.py --template /input/template.pptx --out /app/work/template_profile.json

The output records masters, layouts, placeholder geometry, theme colours/fonts,
existing slides (including their current text and notes), and installed/missing
fonts.  It is read-only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, Iterable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    dump_json, file_record, load_json, print_json, utc_now, which, run_command,
)

try:
    from pptx import Presentation  # type: ignore
    from pptx.util import Emu  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE_TYPE  # type: ignore
    PPTX_AVAILABLE = True
except Exception:  # pragma: no cover
    Presentation = None  # type: ignore
    Emu = None  # type: ignore
    MSO_SHAPE_TYPE = None  # type: ignore
    PPTX_AVAILABLE = False

try:
    from lxml import etree  # type: ignore
    LXML_AVAILABLE = True
except Exception:  # pragma: no cover
    import xml.etree.ElementTree as etree  # type: ignore
    LXML_AVAILABLE = False

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

CJK_CANDIDATES = [
    "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Source Han Sans CN",
    "Noto Serif CJK SC", "Noto Serif SC", "Microsoft YaHei", "Microsoft YaHei UI",
    "SimHei", "SimSun", "NSimSun", "PingFang SC", "Heiti SC", "STHeiti",
    "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Arial Unicode MS",
]
LATIN_SUBSTITUTES = {
    "arial": ["Liberation Sans", "Arimo", "DejaVu Sans"],
    "times new roman": ["Liberation Serif", "DejaVu Serif"],
    "calibri": ["Carlito", "DejaVu Sans"],
    "cambria": ["Caladea", "DejaVu Serif"],
    "courier new": ["Liberation Mono", "DejaVu Sans Mono"],
    "consolas": ["Liberation Mono", "DejaVu Sans Mono"],
}


def _available_fonts() -> tuple[set[str], dict[str, Any]]:
    """Best-effort installed font discovery using system tools and matplotlib."""
    names: set[str] = set()
    sources: dict[str, Any] = {}

    # fc-list on Linux/macOS
    if which("fc-list"):
        r = run_command(["fc-list", "--format", "%{family}\n"], timeout=30)
        if r["returncode"] == 0:
            for line in (r["stdout"] or "").splitlines():
                for part in line.split(","):
                    part = part.strip()
                    if part:
                        names.add(part)
            sources["fc-list"] = len(names)

    # Windows registry font display names (often "Arial (TrueType)").
    if os.name == "nt":
        try:
            import winreg  # type: ignore
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                i = 0
                while True:
                    try:
                        value_name, _value, _type = winreg.EnumValue(key, i)
                        i += 1
                        name = re.sub(r"\s*\([^)]*\)\s*$", "", value_name).strip()
                        if name:
                            names.add(name)
                    except OSError:
                        break
            sources["windows-registry"] = len(names)
        except Exception:
            pass

    # Matplotlib's manager is a useful last resort for installed/bundled fonts.
    try:
        from matplotlib import font_manager  # type: ignore
        for entry in font_manager.fontManager.ttflist:
            if getattr(entry, "name", None):
                names.add(str(entry.name))
        sources["matplotlib"] = len(names)
    except Exception:
        pass
    return names, sources


def _installed_font_map() -> tuple[dict[str, str], dict[str, Any]]:
    raw, sources = _available_fonts()
    mp: dict[str, str] = {}
    for n in raw:
        mp.setdefault(n.casefold(), n)
    return mp, sources


def _font_substitution(name: str, available: Mapping[str, str]) -> str | None:
    low = name.casefold()
    if low in available:
        return available[low]
    for candidate in LATIN_SUBSTITUTES.get(low, []):
        if candidate.casefold() in available:
            return available[candidate.casefold()]
    for alias, candidates in LATIN_SUBSTITUTES.items():
        if alias in low:
            for c in candidates:
                if c.casefold() in available:
                    return available[c.casefold()]
    return None


def _theme_from_zip(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"colors": {}, "fonts": {"major": {}, "minor": {}}, "fonts_used": [], "themes": []}
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if not re.match(r"ppt/theme/theme\d+\.xml$", name):
                    continue
                try:
                    root = etree.fromstring(zf.read(name))
                except Exception:
                    continue
                result["themes"].append(name)
                # Color scheme
                cs = root.find(f".//{{{NS_A}}}clrScheme")
                if cs is not None:
                    for child in cs:
                        tag = child.tag.split("}")[-1]
                        for sub in child:
                            val = sub.get("val") or sub.get("lastClr")
                            if val:
                                result["colors"][tag] = val
                                break
                # Font scheme
                fs = root.find(f".//{{{NS_A}}}fontScheme")
                if fs is not None:
                    for kind in ("majorFont", "minorFont"):
                        node = fs.find(f"{{{NS_A}}}{kind}")
                        if node is None:
                            continue
                        key = kind.replace("Font", "")
                        for script in ("latin", "ea", "cs"):
                            n = node.find(f"{{{NS_A}}}{script}")
                            if n is not None and n.get("typeface"):
                                result["fonts"][key][script] = n.get("typeface")
                # Collect every typeface declaration (including +mn/-lt placeholders).
                for node in root.iter():
                    if not isinstance(node.tag, str):
                        continue
                    if node.tag.endswith(("}latin", "}ea", "}cs")) and node.get("typeface"):
                        tf = node.get("typeface")
                        if tf and tf not in result["fonts_used"]:
                            result["fonts_used"].append(tf)
    except Exception as exc:
        result["zip_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _shape_type_name(shape: Any) -> str:
    try:
        return str(shape.shape_type)
    except Exception:
        return type(shape).__name__


def _placeholder_name(shape: Any) -> str | None:
    try:
        if shape.is_placeholder:
            return str(shape.placeholder_format.type)
    except Exception:
        pass
    return None


def _inches(v: Any) -> float | None:
    try:
        return round(float(Emu(int(v)).inches), 3)
    except Exception:
        return None


def _shape_record(shape: Any) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "name": getattr(shape, "name", None),
        "shape_type": _shape_type_name(shape),
        "shape_class": type(shape).__name__,
        "placeholder_type": _placeholder_name(shape),
        "left_in": _inches(getattr(shape, "left", None)),
        "top_in": _inches(getattr(shape, "top", None)),
        "width_in": _inches(getattr(shape, "width", None)),
        "height_in": _inches(getattr(shape, "height", None)),
        "rotation": getattr(shape, "rotation", None),
    }
    try:
        if getattr(shape, "has_text_frame", False):
            text = str(shape.text or "")
            rec["text"] = text[:2000]
            rec["text_chars"] = len(text)
        elif getattr(shape, "has_table", False):
            t = shape.table
            rec["table_rows"] = len(t.rows)
            rec["table_cols"] = len(t.columns)
            rec["text"] = " | ".join(" / ".join(cell.text for cell in row.cells) for row in t.rows)[:2000]
    except Exception:
        pass
    try:
        if rec["shape_type"] and "PICTURE" in rec["shape_type"]:
            rec["has_picture"] = True
    except Exception:
        pass
    return rec


def _walk_shapes(shapes: Iterable[Any]) -> Iterable[Any]:
    for sh in shapes:
        yield sh
        try:
            if getattr(sh, "shape_type", None) == MSO_SHAPE_TYPE.GROUP or type(sh).__name__ == "GroupShape":
                yield from _walk_shapes(sh.shapes)
        except Exception:
            continue


def _slide_snapshot(slide: Any) -> dict[str, Any]:
    texts: list[str] = []
    pics = 0
    tables = 0
    notes = ""
    try:
        for sh in _walk_shapes(slide.shapes):
            if getattr(sh, "has_text_frame", False) and (sh.text or "").strip():
                texts.append(str(sh.text))
            if "PICTURE" in _shape_type_name(sh):
                pics += 1
            if getattr(sh, "has_table", False):
                tables += 1
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text or ""
    except Exception:
        pass
    xml_hash = None
    try:
        xml_hash = hashlib.sha256(slide._element.xml.encode("utf-8")).hexdigest()
    except Exception:
        pass
    return {
        "texts": texts,
        "picture_count": pics,
        "table_count": tables,
        "notes_chars": len(notes),
        "notes_preview": notes[:500],
        "xml_sha256": xml_hash,
        "shape_count": len(list(_walk_shapes(slide.shapes))),
    }


def _layout_record(layout: Any, idx: int) -> dict[str, Any]:
    phs = []
    try:
        for ph in layout.placeholders:
            phs.append({
                "idx": ph.placeholder_format.idx,
                "name": getattr(ph, "name", None),
                "type": str(ph.placeholder_format.type),
                "left_in": _inches(getattr(ph, "left", None)),
                "top_in": _inches(getattr(ph, "top", None)),
                "width_in": _inches(getattr(ph, "width", None)),
                "height_in": _inches(getattr(ph, "height", None)),
                "text": (str(ph.text) if getattr(ph, "has_text_frame", False) else "")[:300],
            })
    except Exception:
        pass
    non_ph = []
    try:
        for sh in _walk_shapes(layout.shapes):
            try:
                if sh.is_placeholder:
                    continue
            except Exception:
                pass
            rec = _shape_record(sh)
            # Keep only compact information for non-placeholder decoration.
            non_ph.append({k: rec.get(k) for k in ("name", "shape_type", "left_in", "top_in", "width_in", "height_in")})
    except Exception:
        pass
    return {
        "index": idx + 1, "name": getattr(layout, "name", None) or f"Layout {idx + 1}",
        "placeholders": phs, "non_placeholder_shapes": non_ph,
    }


def inspect_pptx(path: Path, role: str = "template") -> dict[str, Any]:
    if not PPTX_AVAILABLE:
        return {"available": False, "role": role, "file": str(path),
                "error": "python-pptx is not installed; template inspection is unavailable."}
    prs = Presentation(str(path))
    theme = _theme_from_zip(path)
    layouts = [_layout_record(lo, i) for i, lo in enumerate(prs.slide_layouts)]
    masters = []
    for i, master in enumerate(prs.slide_masters):
        masters.append({"index": i + 1, "name": getattr(master, "name", f"Master {i + 1}"),
                        "layout_count": len(master.slide_layouts) if hasattr(master, "slide_layouts") else None})
    slides = []
    for i, s in enumerate(prs.slides):
        snap = _slide_snapshot(s)
        layout_name = None
        try:
            layout_name = s.slide_layout.name
        except Exception:
            pass
        hidden = None
        try:
            hidden = s._element.get("show")
        except Exception:
            pass
        snap.update({"index": i + 1, "layout": layout_name, "hidden": hidden})
        slides.append(snap)
    fonts_used = list(theme.get("fonts_used") or [])
    # Also collect run-level fonts from slides and layouts (theme-based runs may
    # not name a font explicitly, so this is supplementary).
    try:
        for sl in prs.slides:
            for sh in _walk_shapes(sl.shapes):
                if not getattr(sh, "has_text_frame", False):
                    continue
                for para in sh.text_frame.paragraphs:
                    for run in para.runs:
                        f = getattr(run.font, "name", None)
                        if f and f not in fonts_used:
                            fonts_used.append(f)
    except Exception:
        pass
    available, sources = _installed_font_map()
    missing = [f for f in fonts_used if f and not f.startswith("+") and f.casefold() not in available]
    subs = {f: _font_substitution(f, available) for f in missing}
    cjk_available = [c for c in CJK_CANDIDATES if c.casefold() in available]
    recommended_cjk = cjk_available[0] if cjk_available else None
    try:
        suffix = "starting-deck" if role == "starting_deck" else "template"
    except Exception:
        suffix = role
    return {
        "available": True,
        "role": role,
        "file": str(path.resolve()),
        "sha256": file_hash(path),
        "bytes": path.stat().st_size,
        "slide_width_in": round(float(prs.slide_width) / 914400, 3),
        "slide_height_in": round(float(prs.slide_height) / 914400, 3),
        "slide_count": len(prs.slides),
        "masters": masters,
        "layouts": layouts,
        "slides": slides,
        "theme": theme,
        "fonts_used": sorted(set(fonts_used)),
        "available_fonts_source": sources,
        "available_font_count": len(available),
        "missing_fonts": missing,
        "font_substitutions": subs,
        "cjk_available": cjk_available,
        "recommended_cjk_font": recommended_cjk,
        "master_name": getattr(prs.slide_master, "name", None) if len(prs.slide_masters) else None,
        "summary": {
            "layout_names": [lo["name"] for lo in layouts],
            "existing_slide_count": len(slides),
            "has_footer_placeholders": any(
                any(p.get("type") in {"FOOTER (15)", "SLIDE_NUMBER (13)", "DATE (10)", "PLACEHOLDER (15)"} for p in lo["placeholders"])
                for lo in layouts
            ),
            "fonts_missing_count": len(missing),
        },
    }


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect a PPTX template or starting deck (read-only).")
    ap.add_argument("--template", help="template PPTX path")
    ap.add_argument("--starting", help="starting deck PPTX path")
    ap.add_argument("--case-context", help="optional case_context.json for preserve_slides constraints")
    ap.add_argument("--out", default="/app/work/template_profile.json")
    args = ap.parse_args(argv)
    profile: dict[str, Any] = {"generated_at_utc": utc_now(), "schema_version": "1.0.0"}
    ctx = None
    if args.case_context and Path(args.case_context).is_file():
        try:
            ctx = load_json(args.case_context)
        except Exception:
            ctx = None
    if isinstance(ctx, Mapping):
        # A case context is enough: fill omitted template/starting paths from it.
        if not args.template and ctx.get("template_file"):
            args.template = str(ctx.get("template_file"))
        if not args.starting and ctx.get("starting_deck"):
            args.starting = str(ctx.get("starting_deck"))
    if not args.template and not args.starting:
        print("ERROR: specify --template and/or --starting (or --case-context with those inputs)", file=sys.stderr)
        return 2
    preserve = []
    if isinstance(ctx, Mapping):
        preserve = list((ctx.get("constraints") or {}).get("preserve_slides") or [])
    if args.template:
        p = Path(args.template)
        if p.is_file():
            profile["template"] = inspect_pptx(p, "template")
        else:
            profile["template"] = {"available": False, "file": str(p), "error": "file not found"}
    if args.starting:
        p = Path(args.starting)
        if p.is_file():
            profile["starting_deck"] = inspect_pptx(p, "starting_deck")
            if preserve:
                baseline = {}
                for idx in preserve:
                    if 1 <= idx <= len(profile["starting_deck"].get("slides", [])):
                        baseline[str(idx)] = profile["starting_deck"]["slides"][idx - 1]
                    else:
                        baseline[str(idx)] = {"error": "preserve index out of range"}
                profile["preserved_slides_baseline"] = baseline
        else:
            profile["starting_deck"] = {"available": False, "file": str(p), "error": "file not found"}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    dump_json(out, profile)
    summary = {"out": str(out)}
    for k in ("template", "starting_deck"):
        if k in profile:
            v = profile[k]
            summary[k] = {
                "available": v.get("available"), "file": v.get("file"), "slides": v.get("slide_count"),
                "layouts": (v.get("summary") or {}).get("layout_names"),
                "missing_fonts": v.get("missing_fonts"), "recommended_cjk_font": v.get("recommended_cjk_font"),
                "error": v.get("error"),
            }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
