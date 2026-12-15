#!/usr/bin/env python3
"""Build an editable academic PPTX from a validated deck plan and a real template.

Usage:
    python3 build_deck.py --plan /app/work/deck_plan.json \
        --case-context /app/work/case_context.json \
        --paper-evidence /app/work/paper_evidence.json \
        --template-profile /app/work/template_profile.json \
        --out /app/output

Key properties:
  * the template's masters/layouts/theme are kept (no new blank presentation
    replaces them);
  * a starting deck's existing slides are preserved and never rewritten;
  * title/body placeholders are used, body text is fitted and images keep their
    native aspect ratio;
  * figures/tables are placed with source captions, and the visible page text
    plus notes are written to slide_manifest.json for downstream rendering
    verification;
  * footer/date/page-number placeholders are materialised as editable static
    shapes derived from the master (avoiding renderer placeholder-guide
    artifacts), with real page numbers; this can be switched to real slide
    placeholders or disabled.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
import unicodedata
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ROLE_ALIASES, canonical_refs, compact_ws, dump_json, load_json, normalize_plan,
    notes_to_text, parse_bullets, parse_int, parse_preserve, slide_assets, slide_text,
    utc_now,
)

try:
    from pptx import Presentation  # type: ignore
    from pptx.util import Inches, Pt, Emu  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR  # type: ignore
    from pptx.oxml.ns import qn  # type: ignore
    from PIL import Image  # type: ignore
    PPTX_AVAILABLE = True
except Exception as exc:  # pragma: no cover
    Presentation = None  # type: ignore
    Inches = Pt = Emu = None  # type: ignore
    RGBColor = None  # type: ignore
    PP_ALIGN = MSO_ANCHOR = None  # type: ignore
    qn = None  # type: ignore
    Image = None  # type: ignore
    PPTX_AVAILABLE = False

try:
    from lxml import etree  # type: ignore
    LXML_AVAILABLE = True
except Exception:  # pragma: no cover
    etree = None  # type: ignore
    LXML_AVAILABLE = False

try:
    import inspect_template as _template_inspector  # type: ignore
except Exception:
    _template_inspector = None  # type: ignore

EMU_PER_INCH = 914400
EMU_PER_PT = 12700
BUILDER_VERSION = "1.0.0"

DEFAULT_LATIN_TITLE = ["Aptos", "Calibri", "Arial", "Liberation Sans", "DejaVu Sans"]
DEFAULT_LATIN_BODY = ["Aptos", "Calibri", "Arial", "Liberation Sans", "DejaVu Sans"]
DEFAULT_CJK = [
    "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", "Source Han Sans CN",
    "Microsoft YaHei", "Microsoft YaHei UI", "SimHei", "SimSun", "PingFang SC",
    "Heiti SC", "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "Arial Unicode MS",
]
FOOTER_TYPES = ("DATE", "FOOTER", "SLIDE_NUMBER", "HEADER")
DEFAULT_ACCENT = (15, 118, 110)
DEFAULT_NAVY = (15, 42, 68)
DEFAULT_TEXT = (31, 41, 55)
DEFAULT_MUTED = (71, 85, 105)


class BuildError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------

def _in(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        return float(Emu(int(value)).inches)
    except Exception:
        return float(value) / EMU_PER_INCH


def _pt_value(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        return float(Emu(int(value)).pt)
    except Exception:
        try:
            return float(value)
        except Exception:
            return 0.0


def _shape_type(shape: Any) -> str:
    try:
        return str(shape.shape_type)
    except Exception:
        return type(shape).__name__


def _ph_type(shape: Any) -> str:
    try:
        if shape.is_placeholder:
            return str(shape.placeholder_format.type)
    except Exception:
        pass
    return ""


def _is_title(shape: Any) -> bool:
    t = _ph_type(shape)
    return "TITLE" in t and "SUBTITLE" not in t


def _is_subtitle(shape: Any) -> bool:
    return "SUBTITLE" in _ph_type(shape)


def _is_body(shape: Any) -> bool:
    t = _ph_type(shape)
    return "BODY" in t or "OBJECT" in t


def _is_footer_type(t: str) -> bool:
    return any(k in t for k in FOOTER_TYPES)


def _find_placeholder(slide: Any, predicate) -> Any | None:
    try:
        for ph in slide.placeholders:
            if predicate(ph):
                return ph
    except Exception:
        pass
    return None


def _find_title(slide: Any) -> Any | None:
    t = _find_placeholder(slide, _is_title)
    if t is not None:
        return t
    try:
        return slide.shapes.title
    except Exception:
        return None


def _find_subtitle(slide: Any) -> Any | None:
    return _find_placeholder(slide, _is_subtitle)


def _find_body(slide: Any) -> Any | None:
    return _find_placeholder(slide, _is_body)


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff\uf900-\ufaff]", text or ""))


def _is_cjk_font_name(name: str) -> bool:
    s = (name or "").lower()
    keys = ("noto sans cjk", "noto serif cjk", "noto sans sc", "noto serif sc", "source han",
            "simsun", "simhei", "nsimsun", "microsoft yahei", "pingfang", "heiti", "songti",
            "wenquanyi", "arial unicode", "ms gothic", "malgun", "meiryo", "yu gothic",
            "stsong", "stheit", "华文", "宋体", "黑体", "微软雅黑", "思源", "方正")
    return any(k in s for k in keys)


def _shorten(text: str, limit: int) -> str:
    text = compact_ws(text)
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _hex_to_rgb(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    v = str(value).strip().lstrip("#")
    if len(v) == 6:
        try:
            return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
        except ValueError:
            return None
    return None


def _rgb(t: tuple[int, int, int]) -> Any:
    return RGBColor(t[0], t[1], t[2])


def _next_shape_id(slide: Any) -> int:
    ids: list[int] = []
    try:
        for sh in slide.shapes:
            try:
                ids.append(int(sh.shape_id))
            except Exception:
                pass
    except Exception:
        pass
    return max(ids or [1]) + 1


def _empty_placeholder(shape: Any) -> bool:
    try:
        if not getattr(shape, "has_text_frame", False):
            return True
        return not str(shape.text or "").strip()
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Fonts and style resolution
# ---------------------------------------------------------------------------

def _installed_fonts() -> dict[str, str]:
    if _template_inspector is not None:
        try:
            mp, _ = _template_inspector._installed_font_map()
            return mp
        except Exception:
            pass
    # Basic fallback: try matplotlib, then common font availability.
    names: set[str] = set()
    try:
        from matplotlib import font_manager  # type: ignore
        for e in font_manager.fontManager.ttflist:
            if e.name:
                names.add(e.name)
    except Exception:
        pass
    for name in DEFAULT_LATIN_BODY + DEFAULT_CJK + ["Liberation Serif", "DejaVu Serif"]:
        # If nothing is known, assume common names; this is only a best-effort
        # fallback for a new template-free deck.
        names.add(name)
    return {n.casefold(): n for n in names}


def _pick_installed(candidates: Sequence[str], installed: Mapping[str, str]) -> str:
    for c in candidates:
        if c.casefold() in installed:
            return installed[c.casefold()]
    for name in installed.values():
        return name
    return candidates[0] if candidates else "DejaVu Sans"


def _profile_part(profile: Mapping[str, Any] | None, role: str) -> Mapping[str, Any]:
    if not isinstance(profile, Mapping):
        return {}
    if role == "starting_deck" and isinstance(profile.get("starting_deck"), Mapping):
        return profile["starting_deck"]
    if role == "template" and isinstance(profile.get("template"), Mapping):
        return profile["template"]
    if isinstance(profile.get(role), Mapping):
        return profile[role]
    return {}


def _font_plan(profile: Mapping[str, Any] | None, base_role: str) -> dict[str, Any]:
    installed = _installed_fonts()
    info = _profile_part(profile, base_role)
    theme = info.get("theme") or {}
    major = (theme.get("fonts") or {}).get("major") or {}
    minor = (theme.get("fonts") or {}).get("minor") or {}
    missing = set(info.get("missing_fonts") or [])
    subs = info.get("font_substitutions") or {}
    cjk_candidates = [c for c in DEFAULT_CJK if c.casefold() in installed]
    recommended_cjk = cjk_candidates[0] if cjk_candidates else _pick_installed(DEFAULT_CJK, installed)

    def choose_cjk(theme_name: str | None) -> str:
        if theme_name and theme_name.casefold() in installed and _is_cjk_font_name(theme_name):
            return installed[theme_name.casefold()]
        return recommended_cjk

    def choose_latin(theme_name: str | None, default_candidates: Sequence[str]) -> tuple[str, bool]:
        if theme_name:
            if theme_name.casefold() in installed and theme_name not in missing:
                return installed[theme_name.casefold()], False
            sub = subs.get(theme_name)
            if isinstance(sub, str) and sub.casefold() in installed:
                return installed[sub.casefold()], True
            if theme_name.casefold() in installed:
                return installed[theme_name.casefold()], True
        # If the theme doesn't name a usable font, pick a common available one.
        found = None
        for c in default_candidates:
            if c.casefold() in installed and c not in missing:
                found = installed[c.casefold()]
                break
        return (found or _pick_installed(default_candidates, installed)), True

    major_latin, major_override = choose_latin(major.get("latin"), DEFAULT_LATIN_TITLE)
    minor_latin, minor_override = choose_latin(minor.get("latin"), DEFAULT_LATIN_BODY)
    cjk_title = choose_cjk(major.get("ea"))
    cjk_body = choose_cjk(minor.get("ea"))
    # If the theme already names an installed CJK font, do not override all
    # runs; only apply when needed (missing / non-CJK / empty).
    apply_cjk_title = not (major.get("ea") and _is_cjk_font_name(major.get("ea")) and major.get("ea") not in missing and major.get("ea").casefold() in installed)
    apply_cjk_body = not (minor.get("ea") and _is_cjk_font_name(minor.get("ea")) and minor.get("ea") not in missing and minor.get("ea").casefold() in installed)
    return {
        "installed_source": "system/matplotlib",
        "major_latin": major_latin,
        "minor_latin": minor_latin,
        "major_latin_override": major_override if (major.get("latin") in missing or not major.get("latin")) else False,
        "minor_latin_override": minor_override if (minor.get("latin") in missing or not minor.get("latin")) else False,
        "cjk_title": cjk_title,
        "cjk_body": cjk_body,
        "apply_cjk_title": apply_cjk_title,
        "apply_cjk_body": apply_cjk_body,
        "theme": theme,
        "missing_fonts": sorted(missing),
        "font_substitutions": subs,
        "base_role": base_role,
    }


def _theme_major(profile: Mapping[str, Any] | None, base_role: str) -> str:
    info = _profile_part(profile, base_role)
    return ((info.get("theme") or {}).get("fonts") or {}).get("major", {}).get("latin") or ""


def _theme_major_ea(profile: Mapping[str, Any] | None, base_role: str) -> str:
    info = _profile_part(profile, base_role)
    return ((info.get("theme") or {}).get("fonts") or {}).get("major", {}).get("ea") or ""


def _set_ea_font(run: Any, typeface: str | None) -> None:
    if not typeface:
        return
    try:
        rPr = run._r.get_or_add_rPr()
        for el in rPr.findall(qn("a:ea")):
            rPr.remove(el)
        ea = rPr.makeelement(qn("a:ea"), {"typeface": typeface})
        latin = rPr.find(qn("a:latin"))
        if latin is not None:
            latin.addnext(ea)
        else:
            rPr.append(ea)
    except Exception:
        pass


def _apply_run_fonts(shape: Any, font_plan: Mapping[str, Any], kind: str,
                     force_latin: bool = False, force_cjk: bool = False) -> None:
    """Apply theme/fallback fonts to runs in a shape.

    Only override Latin if asked or if the theme font is missing; CJK runs are
    set when the theme's EA font is missing or a fallback is chosen.
    """
    if not getattr(shape, "has_text_frame", False):
        return
    latin = font_plan.get("major_latin") if kind == "title" else font_plan.get("minor_latin")
    cjk = font_plan.get("cjk_title") if kind == "title" else font_plan.get("cjk_body")
    override_latin = bool(font_plan.get("major_latin_override" if kind == "title" else "minor_latin_override")) or force_latin
    apply_cjk = bool(font_plan.get("apply_cjk_title" if kind == "title" else "apply_cjk_body")) or force_cjk
    try:
        for para in shape.text_frame.paragraphs:
            for run in para.runs:
                if override_latin and latin:
                    run.font.name = latin
                if apply_cjk and cjk and _has_cjk(run.text):
                    _set_ea_font(run, cjk)
    except Exception:
        pass


def _master_text_style_size(prs: Any, kind: str) -> float:
    """Read the default title/body point size from the slide master XML."""
    try:
        master = prs.slide_master.element
        style = "titleStyle" if kind == "title" else "bodyStyle"
        nodes = master.xpath(f".//p:txStyles/p:{style}/a:lvl1pPr/a:defRPr")
        for n in nodes:
            sz = n.get("sz")
            if sz:
                return float(sz) / 100.0
        nodes = master.xpath(f".//p:txStyles/p:{style}/a:lvl1pPr")
        for n in nodes:
            for ch in n:
                if ch.tag.endswith("}defRPr"):
                    sz = ch.get("sz")
                    if sz:
                        return float(sz) / 100.0
    except Exception:
        pass
    return 32.0 if kind == "title" else 18.0


def _shape_available_pt(shape: Any) -> tuple[float, float]:
    try:
        tf = shape.text_frame
        width = (shape.width or 0) - (tf.margin_left or 0) - (tf.margin_right or 0)
        height = (shape.height or 0) - (tf.margin_top or 0) - (tf.margin_bottom or 0)
        return max(1.0, _pt_value(width)), max(1.0, _pt_value(height))
    except Exception:
        return 300.0, 200.0


def _char_em(ch: str) -> float:
    if ch.isspace():
        return 0.32
    if unicodedata.east_asian_width(ch) in {"W", "F"}:
        return 1.0
    if ch in "il.,:;'|!":
        return 0.28
    if ch in "mwMW@":
        return 0.85
    return 0.55


def _estimate_text_height_pt(paragraphs: list[tuple[str, float]], width_pt: float) -> float:
    used = 0.0
    for text, size in paragraphs:
        units = sum(_char_em(ch) for ch in text)
        capacity_em = max(1.0, width_pt / max(1.0, size))
        lines = max(1, int(math.ceil(units / capacity_em)))
        used += lines * size * 1.22
        used += 2.0
    return used


def _fit_text(shape: Any, base_size_pt: float, min_size_pt: float,
              fit: bool = True, force_apply: bool = False) -> dict[str, Any]:
    """Shrink a text frame's font size until the rough estimate fits.

    When fit succeeds at the inherited size and force_apply is False, styles are
    left untouched to preserve the template.  If shrinking is necessary, all
    runs are assigned an explicit size.
    """
    info = {"base_pt": round(base_size_pt, 2), "chosen_pt": round(base_size_pt, 2),
            "overflow": False, "applied": False}
    if not getattr(shape, "has_text_frame", False):
        return info
    try:
        tf = shape.text_frame
        tf.word_wrap = True
        width_pt, height_pt = _shape_available_pt(shape)
        paragraphs: list[tuple[str, float]] = []
        for p in tf.paragraphs:
            text = str(p.text or "")
            if not text.strip():
                continue
            # Use any explicit run size for a better estimate; otherwise base.
            sizes = []
            for r in p.runs:
                try:
                    if r.font.size is not None:
                        sizes.append(float(r.font.size.pt))
                except Exception:
                    pass
            paragraphs.append((text, max(sizes) if sizes else base_size_pt))
        if not paragraphs:
            return info
        chosen = base_size_pt
        base_paras = [(t, base_size_pt) for t, _ in paragraphs]
        fits = _estimate_text_height_pt(base_paras, width_pt) <= height_pt
        if fit and not fits:
            while chosen > min_size_pt:
                chosen -= 1.0
                if _estimate_text_height_pt([(t, chosen) for t, _ in paragraphs], width_pt) <= height_pt:
                    fits = True
                    break
        if not fit:
            fits = True
        if fits and (chosen < base_size_pt or force_apply):
            for p in tf.paragraphs:
                for r in p.runs:
                    try:
                        r.font.size = Pt(chosen)
                    except Exception:
                        pass
            info["applied"] = True
        info["chosen_pt"] = round(chosen, 2)
        info["overflow"] = not fits
        if fit and not fits and chosen <= min_size_pt + 0.01:
            info["overflow"] = _estimate_text_height_pt([(t, chosen) for t, _ in paragraphs], width_pt) > height_pt
        return info
    except Exception:
        return info


# ---------------------------------------------------------------------------
# Layout selection
# ---------------------------------------------------------------------------

def _layout_score(layout: Any, role: str, want_assets: bool = False, want_bullets: bool = False) -> float:
    try:
        phs = list(layout.placeholders)
    except Exception:
        phs = []
    types = [_ph_type(ph) for ph in phs]
    has_center = any("CENTER_TITLE" in t for t in types)
    has_title = any("TITLE" in t and "SUBTITLE" not in t for t in types)
    has_sub = any("SUBTITLE" in t for t in types)
    body_count = sum(1 for t in types if "BODY" in t or "OBJECT" in t)
    has_body = body_count > 0
    name = (getattr(layout, "name", "") or "").lower()
    score = 0.0
    if role == "title":
        if has_center:
            score += 6
        if has_sub:
            score += 4
        if "title slide" in name or "title" in name or "封面" in name:
            score += 4
        if has_body:
            score -= 1
        if want_assets or want_bullets:
            score -= 2
    elif role == "section":
        if "section" in name or "章节" in name or "过渡" in name or "divider" in name:
            score += 8
        if has_title:
            score += 4
        if has_body:
            score += 1
        if has_center:
            score += 1
        if has_sub:
            score -= 1
    else:
        if has_title:
            score += 6
        if has_body:
            score += 5
        if has_title and has_body:
            score += 4
        if has_sub:
            score -= 2
        if body_count > 1:
            score -= 3
        if "title and content" in name or "标题和内容" in name or name.strip() == "content":
            score += 4
        if "caption" in name or "vertical" in name:
            score -= 2
        if "blank" in name or "空白" in name:
            score -= 4
        if "two content" in name or "比较" in name:
            score -= 2
        if want_bullets and has_body:
            score += 1
        if want_assets and has_body:
            score += 1
    return score


def _choose_layout(prs: Any, spec: Mapping[str, Any], role: str, want_assets: bool, want_bullets: bool) -> tuple[Any, dict[str, Any]]:
    layouts = list(prs.slide_layouts)
    if not layouts:
        raise BuildError("The base presentation has no slide layouts.")
    warnings: list[dict[str, Any]] = []
    explicit = spec.get("layout")
    explicit_index = spec.get("layout_index")
    chosen = None
    if explicit_index is not None:
        idx = parse_int(explicit_index)
        if idx is not None:
            # Accept 1-based indices from the profile; 0 means first.
            i = 0 if idx == 0 else idx - 1
            if 0 <= i < len(layouts):
                chosen = layouts[i]
            else:
                warnings.append({"code": "layout_index", "message": f"layout_index={explicit_index} is out of range; falling back."})
    if chosen is None and isinstance(explicit, int):
        idx = explicit
        i = 0 if idx == 0 else idx - 1
        if 0 <= i < len(layouts):
            chosen = layouts[i]
    if chosen is None and isinstance(explicit, str) and explicit.strip():
        target = explicit.strip().casefold()
        for layout in layouts:
            if (getattr(layout, "name", "") or "").casefold() == target:
                chosen = layout
                break
        if chosen is None:
            for layout in layouts:
                if target in (getattr(layout, "name", "") or "").casefold():
                    chosen = layout
                    break
        if chosen is None:
            warnings.append({"code": "layout_not_found", "message": f"Layout {explicit!r} not found; selected a role-appropriate fallback."})
    if chosen is None:
        scored = sorted((( _layout_score(lo, role, want_assets, want_bullets), i, lo) for i, lo in enumerate(layouts)), key=lambda x: (-x[0], x[1]))
        chosen = scored[0][2]
        if not any("TITLE" in _ph_type(ph) for ph in getattr(chosen, "placeholders", [])):
            warnings.append({"code": "layout_no_title", "message": f"Selected layout {getattr(chosen, 'name', chosen)!r} has no title placeholder; title will be added as a text box."})
    return chosen, {"warnings": warnings, "layout_name": getattr(chosen, "name", None)}


# ---------------------------------------------------------------------------
# Text and placeholder helpers
# ---------------------------------------------------------------------------

def _fill_plain(shape: Any, text: str) -> None:
    tf = shape.text_frame
    tf.clear()
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = str(text or "")


def _fill_bullets(shape: Any, bullets: Sequence[Mapping[str, Any]], manual_bullets: bool = False) -> None:
    tf = shape.text_frame
    tf.clear()
    tf.word_wrap = True
    first = True
    for b in bullets:
        text = str(b.get("text", ""))
        if manual_bullets:
            text = "• " + text
        if first:
            p = tf.paragraphs[0]
            first = False
        else:
            p = tf.add_paragraph()
        p.text = text
        try:
            p.level = int(b.get("level", 0) or 0)
        except Exception:
            p.level = 0


def _apply_placeholder_fonts(shape: Any, font_plan: Mapping[str, Any], kind: str) -> None:
    _apply_run_fonts(shape, font_plan, kind)


def _style_shape_text(shape: Any, text: str, size_pt: float, *, bold: bool = False,
                      color: tuple[int, int, int] | None = None, font: str | None = None,
                      cjk_font: str | None = None, align: Any = None,
                      anchor: Any = None, margins_in: tuple[float, float, float, float] | None = None,
                      word_wrap: bool = True) -> None:
    tf = shape.text_frame
    tf.clear()
    tf.word_wrap = word_wrap
    if margins_in is not None:
        try:
            tf.margin_left = Inches(margins_in[0]); tf.margin_top = Inches(margins_in[1])
            tf.margin_right = Inches(margins_in[2]); tf.margin_bottom = Inches(margins_in[3])
        except Exception:
            pass
    if anchor is not None:
        try:
            tf.vertical_anchor = anchor
        except Exception:
            pass
    p = tf.paragraphs[0]
    p.text = str(text or "")
    if align is not None:
        try:
            p.alignment = align
        except Exception:
            pass
    for r in p.runs:
        try:
            r.font.size = Pt(size_pt)
            r.font.bold = bool(bold)
            if color is not None:
                r.font.color.rgb = _rgb(color)
            if font:
                r.font.name = font
            if cjk_font and _has_cjk(r.text):
                _set_ea_font(r, cjk_font)
        except Exception:
            pass


def _add_textbox(slide: Any, left: float, top: float, width: float, height: float,
                 text: str, size_pt: float, *, bold: bool = False,
                 color: tuple[int, int, int] | None = DEFAULT_TEXT,
                 font: str | None = None, cjk_font: str | None = None,
                 align: Any = None, anchor: Any = None,
                 margins_in: tuple[float, float, float, float] = (0.02, 0.02, 0.02, 0.02),
                 name: str | None = None) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    if name:
        try:
            tb.name = name
        except Exception:
            pass
    _style_shape_text(tb, text, size_pt, bold=bold, color=color, font=font, cjk_font=cjk_font,
                      align=align, anchor=anchor, margins_in=margins_in)
    return tb


def _add_textbox_paragraphs(slide: Any, left: float, top: float, width: float, height: float,
                            paragraphs: Sequence[Mapping[str, Any]], *, size_pt: float,
                            font: str | None = None, cjk_font: str | None = None,
                            color: tuple[int, int, int] | None = DEFAULT_TEXT,
                            bullet_char: bool = True, align: Any = None,
                            anchor: Any = None,
                            margins_in: tuple[float, float, float, float] = (0.02, 0.02, 0.02, 0.02),
                            name: str | None = None) -> Any:
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    if name:
        try:
            tb.name = name
        except Exception:
            pass
    tf = tb.text_frame
    tf.clear()
    tf.word_wrap = True
    try:
        tf.margin_left = Inches(margins_in[0]); tf.margin_top = Inches(margins_in[1])
        tf.margin_right = Inches(margins_in[2]); tf.margin_bottom = Inches(margins_in[3])
    except Exception:
        pass
    if anchor is not None:
        try:
            tf.vertical_anchor = anchor
        except Exception:
            pass
    first = True
    for item in paragraphs:
        text = str(item.get("text", ""))
        if bullet_char:
            text = "• " + text
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.text = text
        try:
            p.level = int(item.get("level", 0) or 0)
        except Exception:
            p.level = 0
        if align is not None:
            try:
                p.alignment = align
            except Exception:
                pass
        for r in p.runs:
            try:
                r.font.size = Pt(size_pt)
                if color is not None:
                    r.font.color.rgb = _rgb(color)
                if font:
                    r.font.name = font
                if cjk_font and _has_cjk(r.text):
                    _set_ea_font(r, cjk_font)
            except Exception:
                pass
    return tb


def _remove_empty_content_placeholders(slide: Any) -> list[str]:
    removed: list[str] = []
    try:
        for shape in list(slide.placeholders):
            typ = _ph_type(shape)
            if _is_footer_type(typ):
                continue
            if _is_title(shape):
                continue
            if _empty_placeholder(shape):
                try:
                    el = shape._element
                    el.getparent().remove(el)
                    removed.append(typ or "placeholder")
                except Exception:
                    pass
    except Exception:
        pass
    return removed


# ---------------------------------------------------------------------------
# Footer / date / slide-number materialisation
# ---------------------------------------------------------------------------

def _footer_texts(prs: Any) -> dict[str, str]:
    """Find layout/starting-deck footer text by type."""
    values: dict[str, list[str]] = {}
    try:
        for slide in prs.slides:
            for ph in slide.placeholders:
                t = _ph_type(ph)
                key = "FOOTER" if "FOOTER" in t else ("DATE" if "DATE" in t else ("SLIDE_NUMBER" if "SLIDE_NUMBER" in t else ""))
                if key and ph.has_text_frame and (ph.text or "").strip():
                    values.setdefault(key, []).append(str(ph.text).strip())
    except Exception:
        pass
    try:
        for layout in prs.slide_layouts:
            for ph in layout.placeholders:
                t = _ph_type(ph)
                key = "FOOTER" if "FOOTER" in t else ("DATE" if "DATE" in t else ("SLIDE_NUMBER" if "SLIDE_NUMBER" in t else ""))
                if key and ph.has_text_frame and (ph.text or "").strip():
                    values.setdefault(key, []).append(str(ph.text).strip())
    except Exception:
        pass
    out: dict[str, str] = {}
    for k, vals in values.items():
        # Prefer the most frequent text from actual slides; this is more likely
        # to be the institution's footer than a prompt sample on a layout.
        counts: dict[str, int] = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        out[k] = sorted(counts, key=lambda x: (-counts[x], -len(x)))[0]
    return out


def _set_sp_geometry(sp: Any, left_emu: int, top_emu: int, width_emu: int, height_emu: int) -> None:
    spPr = sp.find(qn("p:spPr"))
    if spPr is None:
        spPr = sp.makeelement(qn("p:spPr"), {})
        # Insert after nvSpPr.
        nv = sp.find(qn("p:nvSpPr"))
        if nv is not None:
            nv.addnext(spPr)
        else:
            sp.insert(0, spPr)
    xfrm = spPr.find(qn("a:xfrm"))
    if xfrm is None:
        xfrm = spPr.makeelement(qn("a:xfrm"), {})
        spPr.insert(0, xfrm)
    for child in list(xfrm):
        xfrm.remove(child)
    off = xfrm.makeelement(qn("a:off"), {"x": str(int(left_emu)), "y": str(int(top_emu))})
    ext = xfrm.makeelement(qn("a:ext"), {"cx": str(int(width_emu)), "cy": str(int(height_emu))})
    xfrm.append(off); xfrm.append(ext)


def _replace_sp_text(sp: Any, text: str) -> None:
    tx = sp.find(qn("p:txBody"))
    if tx is None:
        return
    for ap in list(tx.findall(qn("a:p"))):
        tx.remove(ap)
    ap = tx.makeelement(qn("a:p"), {})
    run = ap.makeelement(qn("a:r"), {})
    t = run.makeelement(qn("a:t"), {})
    t.text = text
    run.append(t)
    ap.append(run)
    tx.append(ap)


def _add_static_footer_shapes(prs: Any, slide: Any, layout: Any, slide_number: int,
                              footer_text: str | None = None, mode: str = "static") -> list[dict[str, Any]]:
    """Add footer/date/page-number material.

    mode='static' copies the *master* placeholder style/geometry as a plain
    editable shape (no placeholder-guide artifacts in rendered exports).
    mode='placeholder' clones the layout placeholder with p:ph semantics.
    mode='none' skips.
    """
    added: list[dict[str, Any]] = []
    if mode == "none":
        return added
    if mode not in {"static", "placeholder"}:
        mode = "static"
    layout_ph_by_key: dict[str, Any] = {}
    for ph in layout.placeholders:
        t = _ph_type(ph)
        for key in FOOTER_TYPES:
            if key in t:
                layout_ph_by_key[key] = ph
    master_ph_by_key: dict[str, Any] = {}
    try:
        for ph in prs.slide_master.placeholders:
            t = _ph_type(ph)
            for key in FOOTER_TYPES:
                if key in t:
                    master_ph_by_key[key] = ph
    except Exception:
        pass
    for key, lph in layout_ph_by_key.items():
        if key == "FOOTER" and not footer_text:
            # Preserve a template footer only when there is text to show.
            # A fixed footer shape on the master will still render.
            continue
        if mode == "placeholder":
            try:
                el = deepcopy(lph._element)
                # Update paragraph text while retaining p:ph semantics.
                _replace_sp_text(el, str(slide_number) if key == "SLIDE_NUMBER" else (footer_text or lph.text or date.today().isoformat()))
                # Ensure a shape text body exists.
                cn = el.xpath("./p:nvSpPr/p:cNvPr")
                if cn:
                    cn[0].set("id", str(_next_shape_id(slide)))
                slide.shapes._spTree.append(el)
                # re-fetch shape? Not needed for footer geometry checks.
                added.append({"type": key, "mode": "placeholder"})
            except Exception:
                pass
            continue
        # static mode: copy master placeholder style/geometry, but drop p:ph.
        mph = master_ph_by_key.get(key)
        try:
            if mph is not None:
                sp = deepcopy(mph._element)
                for ph_el in sp.xpath("./p:nvSpPr/p:nvPr/p:ph"):
                    ph_el.getparent().remove(ph_el)
                # Use effective layout geometry (layout can override master).
                try:
                    _set_sp_geometry(sp, int(lph.left), int(lph.top), int(lph.width), int(lph.height))
                except Exception:
                    pass
                if key == "SLIDE_NUMBER":
                    text = str(slide_number)
                elif key == "DATE":
                    text = date.today().isoformat()
                elif key == "FOOTER":
                    text = footer_text or str(lph.text or "")
                else:
                    text = str(lph.text or mph.text or "")
                _replace_sp_text(sp, text)
                cn = sp.xpath("./p:nvSpPr/p:cNvPr")
                if cn:
                    cn[0].set("id", str(_next_shape_id(slide)))
                slide.shapes._spTree.append(sp)
                added.append({"type": key, "mode": "static", "text": text})
            else:
                # No master placeholder; make a modest static text box from the
                # layout's effective geometry.
                if key == "FOOTER" and not footer_text:
                    continue
                text = footer_text or (str(lph.text or "") if key == "FOOTER" else str(slide_number) if key == "SLIDE_NUMBER" else date.today().isoformat())
                _add_textbox(slide, _in(lph.left), _in(lph.top), _in(lph.width), _in(lph.height),
                             text, 10.0, color=DEFAULT_MUTED, name=f"{key.title()} Footer")
                added.append({"type": key, "mode": "static-fallback", "text": text})
        except Exception:
            continue
    return added


# ---------------------------------------------------------------------------
# Image/table placement
# ---------------------------------------------------------------------------

def _resolve_image(image_path: str | None, plan_path: Path, work_dir: Path,
                   input_dir: Path, context: Mapping[str, Any]) -> Path | None:
    if not image_path:
        return None
    raw = str(image_path).strip()
    p = Path(raw)
    candidates: list[Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.extend([
            plan_path.parent / p, work_dir / p, input_dir / p, input_dir / "figures" / p,
            plan_path.parent / "figures" / p,
        ])
        for key in ("paper_main", "template_file", "starting_deck"):
            val = context.get(key)
            if val:
                candidates.append(Path(str(val)).parent / p)
    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
        except OSError:
            continue
    return None


def _image_size(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        return 640, 480


_CAPTION_LABEL_RE = re.compile(
    r"^\s*((?:Supplementary\s+)?(?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*[A-Za-z]?\s*\d+)\s*[:.\-—]?\s*(.*)$",
    re.IGNORECASE,
)


def _caption_from_parts(label: str, rest: str, page: int | None) -> str:
    lead = label + (f" (p. {page})" if page else "")
    rest = compact_ws(rest)
    return f"{lead}: {rest}" if rest else lead


def _caption_text_for_item(item: Mapping[str, Any], short_limit: int = 190) -> str:
    ref = str(item.get("paper_ref") or item.get("ref") or "").strip()
    page = parse_int(item.get("page"))
    cap = compact_ws(str(item.get("caption") or item.get("caption_verbatim") or ""))
    kind = str(item.get("kind") or "").lower()
    prefix = ""
    if kind == "schematic":
        prefix = "Schematic — "
    elif kind == "derived":
        prefix = "Derived — "
    elif kind == "prior_work":
        prefix = "Prior work — "
    if cap:
        m = _CAPTION_LABEL_RE.match(cap)
        if m:
            label = ref or m.group(1)
            body = m.group(2)
            # If the original caption already embeds a page locator, avoid
            # inventing a second one.
            if page and not re.search(r"\(\s*p\.?\s*\d+\s*\)", body, re.IGNORECASE):
                cap = _caption_from_parts(label, body, page)
            else:
                cap = _caption_from_parts(label, body, None)
        elif ref:
            cap = _caption_from_parts(ref, cap, page)
        else:
            cap = f"{cap}" + (f" (p. {page})" if page else "")
        cap = prefix + cap
    else:
        if ref:
            cap = prefix + _caption_from_parts(ref, "", page)
        else:
            cap = prefix + "Source figure/table"
    # Avoid huge visible captions; the evidence map retains the full caption.
    return _shorten(cap.replace("\n", " "), short_limit)


def _asset_desired_aspect(item: Mapping[str, Any], image_path: Path | None) -> float | None:
    if image_path is not None:
        w, h = _image_size(image_path)
        if w and h:
            return float(w) / float(h)
    rows = _native_rows(item)
    if rows:
        cols = max((len(r) for r in rows), default=1)
        return max(0.5, min(4.0, (cols * 1.4) / max(0.5, len(rows))))
    return None


def _native_rows(item: Mapping[str, Any]) -> list[list[str]] | None:
    data = item.get("table")
    if isinstance(data, Mapping):
        data = data.get("rows") or data.get("data") or data.get("values")
    if data is None:
        data = item.get("native_rows") or item.get("rows")
    if data is None:
        return None
    if isinstance(data, Mapping):
        data = data.get("rows") or data.get("data") or []
    if not isinstance(data, list):
        return None
    rows: list[list[str]] = []
    for row in data:
        if isinstance(row, Mapping):
            rows.append([str(v) for v in row.values()])
        elif isinstance(row, (list, tuple)):
            rows.append([str(v) for v in row])
        else:
            rows.append([str(row)])
    if not rows:
        return None
    ncol = max(len(r) for r in rows)
    return [r + [""] * (ncol - len(r)) for r in rows]


def _allocate_grid(region: tuple[float, float, float, float], count: int,
                   aspects: Sequence[float | None]) -> list[tuple[float, float, float, float]]:
    x, y, w, h = region
    if count <= 0:
        return []
    if count == 1:
        return [(x, y, w, h)]
    wide = w / max(0.01, h) >= 1.25
    if count == 2:
        if wide:
            gap = min(0.12, w * 0.02)
            cw = (w - gap) / 2.0
            return [(x, y, cw, h), (x + cw + gap, y, cw, h)]
        gap = min(0.10, h * 0.02)
        ch = (h - gap) / 2.0
        return [(x, y, w, ch), (x, y + ch + gap, w, ch)]
    # 2-column grid for 3+ assets; tall regions get one column.
    if w / max(0.01, h) < 0.9:
        cols = 1
    else:
        cols = 2
    rows = int(math.ceil(count / cols))
    gap = 0.10
    cw = (w - gap * (cols - 1)) / cols
    ch = (h - gap * (rows - 1)) / rows
    boxes = []
    for i in range(count):
        r, c = divmod(i, cols)
        boxes.append((x + c * (cw + gap), y + r * (ch + gap), cw, ch))
    return boxes


def _add_caption(slide: Any, left: float, top: float, width: float, height: float,
                 text: str, font_plan: Mapping[str, Any], *, size: float = 9.0) -> Any | None:
    if not text.strip() or width <= 0.1 or height <= 0.05:
        return None
    tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    try:
        tb.name = "Source Caption"
    except Exception:
        pass
    _style_shape_text(tb, text, size, bold=False, color=DEFAULT_MUTED,
                      font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"),
                      margins_in=(0.01, 0.005, 0.01, 0.005))
    return tb


def _add_picture_fitted(slide: Any, image_path: Path, left: float, top: float, width: float, height: float) -> tuple[Any, dict[str, Any]]:
    iw, ih = _image_size(image_path)
    aspect = iw / ih if ih else 1.0
    box_aspect = width / height if height else 1.0
    if aspect >= box_aspect:
        w = width; h = width / aspect
    else:
        h = height; w = height * aspect
    px = left + (width - w) / 2.0
    py = top + (height - h) / 2.0
    pic = slide.shapes.add_picture(str(image_path), Inches(px), Inches(py), Inches(w), Inches(h))
    effective_ppi = iw / w if w > 0 else None
    return pic, {"box_in": [round(px, 3), round(py, 3), round(w, 3), round(h, 3)],
                 "aspect": round(aspect, 4), "pixel_width": iw, "pixel_height": ih,
                 "effective_ppi": round(effective_ppi, 1) if effective_ppi else None,
                 "distortion": 0.0}


def _add_native_table(slide: Any, rows: list[list[str]], left: float, top: float,
                      width: float, height: float, font_plan: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
    nrows = len(rows)
    ncols = max((len(r) for r in rows), default=1)
    if nrows == 0 or ncols == 0:
        raise BuildError("Native table rows are empty")
    # Make rows readable: use a fixed reasonable font size based on table shape.
    base_font = 11.0 if nrows <= 6 else 10.0 if nrows <= 9 else 9.0
    base_font = max(8.0, min(base_font, 13.0))
    row_h = min(0.42, max(0.24, height / max(1, nrows)))
    actual_height = row_h * nrows
    shape = slide.shapes.add_table(nrows, ncols, Inches(left), Inches(top), Inches(width), Inches(max(0.5, actual_height)))
    table = shape.table
    cw = width / ncols
    for i in range(ncols):
        table.columns[i].width = Inches(cw)
    for ri in range(nrows):
        try:
            table.rows[ri].height = Inches(row_h)
        except Exception:
            pass
        for ci in range(ncols):
            cell = table.cell(ri, ci)
            txt = str(rows[ri][ci] if ci < len(rows[ri]) else "")
            cell.text = txt
            try:
                cell.margin_left = Inches(0.04); cell.margin_right = Inches(0.04)
                cell.margin_top = Inches(0.02); cell.margin_bottom = Inches(0.02)
            except Exception:
                pass
            try:
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            except Exception:
                pass
            for p in cell.text_frame.paragraphs:
                for r in p.runs:
                    try:
                        r.font.size = Pt(base_font)
                        if font_plan.get("minor_latin"):
                            r.font.name = font_plan["minor_latin"]
                        if font_plan.get("cjk_body") and _has_cjk(r.text):
                            _set_ea_font(r, font_plan["cjk_body"])
                        if ri == 0:
                            r.font.bold = True
                    except Exception:
                        pass
    try:
        table.first_row = True
        table.horz_banding = True
    except Exception:
        pass
    return shape, {"box_in": [round(left, 3), round(top, 3), round(width, 3), round(actual_height, 3)],
                   "rows": nrows, "cols": ncols, "font_pt": base_font,
                   "render_height_in": round(actual_height, 3)}


def _content_region(prs: Any, slide: Any, title_shape: Any, subtitle_shape: Any,
                    body_shape: Any, role: str, footer_top: float) -> dict[str, Any]:
    W, H = _in(prs.slide_width), _in(prs.slide_height)
    top = 0.25
    bottom = min(H - 0.30, footer_top - 0.10) if footer_top else H - 0.45
    left, width = 0.05 * W, 0.90 * W
    if body_shape is not None:
        bx, by, bw, bh = _in(body_shape.left), _in(body_shape.top), _in(body_shape.width), _in(body_shape.height)
        left, top, width = bx, by, bw
        bottom = min(bottom, by + bh)
    else:
        title_bottom = None
        if title_shape is not None:
            title_bottom = _in(title_shape.top) + _in(title_shape.height)
        sub_bottom = None
        if subtitle_shape is not None:
            sub_bottom = _in(subtitle_shape.top) + _in(subtitle_shape.height)
        base_top = max(v for v in [title_bottom, sub_bottom, top] if v is not None)
        if role == "title":
            top = max(base_top + 0.12, H * 0.56)
        else:
            top = max(base_top + 0.10, 0.25)
        bottom = min(H - 0.45, footer_top - 0.10) if footer_top else H - 0.45
    # Avoid absurd regions if the layout is unusual.
    if bottom - top < 0.8:
        # Prefer full slide margins below title, still above footer.
        top = 0.9
        bottom = max(top + 0.8, H - 0.55)
    return {"left": max(0.0, left), "top": max(0.0, top),
            "width": max(0.5, width), "height": max(0.4, bottom - top),
            "slide_width": W, "slide_height": H, "footer_top": footer_top}


def _body_and_asset_regions(region: Mapping[str, Any], placement: str, has_bullets: bool,
                            asset_count: int) -> dict[str, Any]:
    x, y, w, h = region["left"], region["top"], region["width"], region["height"]
    if asset_count <= 0:
        return {"body": (x, y, w, h), "assets": None}
    if not has_bullets:
        return {"body": None, "assets": (x, y, w, h)}
    if placement == "top":
        asset_h = max(0.8, h * 0.56)
        gap = 0.10
        body_top = y + asset_h + gap
        body_h = max(0.6, y + h - body_top)
        return {"body": (x, body_top, w, body_h), "assets": (x, y, w, asset_h)}
    if placement == "full":
        asset_h = max(0.8, h * 0.64)
        gap = 0.10
        body_top = y + asset_h + gap
        body_h = max(0.6, y + h - body_top)
        return {"body": (x, body_top, w, body_h), "assets": (x, y, w, asset_h)}
    # default side
    gap = 0.16
    body_w = max(1.2, w * 0.44)
    asset_x = x + body_w + gap
    asset_w = max(1.0, w - body_w - gap)
    return {"body": (x, y, body_w, h), "assets": (asset_x, y, asset_w, h)}


def _choose_placement(spec: Mapping[str, Any], assets: Sequence[Mapping[str, Any]],
                      has_bullets: bool, image_paths: Mapping[int, Path | None]) -> tuple[str, str]:
    explicit = spec.get("placement") or next((a.get("placement") for a in assets if a.get("placement")), None)
    if explicit:
        p = str(explicit).lower()
        if p in {"side", "top", "full", "auto"}:
            if p != "auto":
                return p, "explicit"
    if not has_bullets:
        return "full", "no_bullets"
    if len(assets) >= 2:
        return "top", "multiple_assets"
    if assets:
        first = assets[0]
        aspect = _asset_desired_aspect(first, image_paths.get(0))
        if first.get("asset_kind") == "table" or (aspect is not None and aspect > 1.7):
            return "top", "wide_or_table"
        if aspect is not None and aspect < 0.7:
            return "side", "portrait"
    return "side", "default"


def _caption_height_in(text: str, width_in: float, slot_height_in: float) -> float:
    if not text:
        return 0.0
    # 9 pt caption: roughly 14 ordinary characters per inch of width.
    chars_per_line = max(12.0, width_in * 14.0)
    lines = max(1, int(math.ceil(len(text) / chars_per_line)))
    height = lines * 0.145 + 0.06
    return min(max(0.17, slot_height_in * 0.38), max(0.17, height))


def _fit_image_dims(iw: int, ih: int, max_w: float, max_h: float) -> tuple[float, float]:
    aspect = (iw / ih) if ih else 1.0
    box_aspect = max_w / max(0.01, max_h)
    if aspect >= box_aspect:
        return max_w, max_w / aspect
    return max_h * aspect, max_h


def _add_assets(slide: Any, assets: Sequence[Mapping[str, Any]], asset_region: tuple[float, float, float, float] | None,
                image_paths: Mapping[int, Path | None], font_plan: Mapping[str, Any],
                paper_tables: Mapping[str, list[list[str]]] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"placements": [], "warnings": [], "captions": [], "images": 0, "tables": 0}
    if not assets or asset_region is None:
        return result
    x, y, w, h = asset_region
    aspect_hints = [_asset_desired_aspect(a, image_paths.get(i)) for i, a in enumerate(assets)]
    boxes = _allocate_grid((x, y, w, h), len(assets), aspect_hints)
    for i, (item, box) in enumerate(zip(assets, boxes)):
        bx, by, bw, slot_h = box
        cap_text = _caption_text_for_item(item)
        cap_h = _caption_height_in(cap_text, bw, slot_h)
        image_area_h = max(0.20, slot_h - cap_h)
        ref = str(item.get("paper_ref") or item.get("ref") or "")
        ip = image_paths.get(i)
        entry: dict[str, Any] = {
            "paper_ref": ref, "type": item.get("asset_kind") or item.get("kind") or "asset",
            "image_path": str(ip) if ip else None,
            "caption": cap_text,
        }
        rows = _native_rows(item)
        if rows is None and item.get("use_native_table") and paper_tables and ref:
            rows = paper_tables.get(ref)
            if rows is None:
                for cr in canonical_refs(ref):
                    candidate = paper_tables.get(cr)
                    if candidate:
                        rows = candidate
                        break
        # Prefer native tables whenever row data is supplied.  Use the image
        # only when explicitly requested or when no table data is available.
        if ip is None:
            use_image = False if rows is not None else True
        else:
            use_image = bool(item.get("use_image")) or rows is None
        if rows is not None and len(rows) > 12:
            result["warnings"].append({"code": "large_native_table", "message": f"{ref}: native table has {len(rows)} rows; check legibility or switch to use_image."})
        group_top = by
        render_bottom = by
        if rows is not None and not use_image:
            try:
                shape, trec = _add_native_table(slide, rows, bx, by, bw, image_area_h, font_plan)
                actual_h = float(trec.get("render_height_in") or min(image_area_h, 0.42 * len(rows)))
                group_h = actual_h + cap_h
                group_top = by + max(0.0, (slot_h - group_h) / 2.0)
                # Move the table up to the centred group position.
                try:
                    shape.top = Inches(group_top)
                except Exception:
                    pass
                trec.update({"paper_ref": ref, "caption": cap_text, "type": "table"})
                result["placements"].append(trec)
                result["tables"] += 1
                entry.update({"rendered": "native_table", "box_in": trec["box_in"]})
                render_bottom = group_top + actual_h
            except Exception as exc:
                result["warnings"].append({"code": "native_table_failed", "message": f"{ref}: {type(exc).__name__}: {exc}"})
                rows = None
        if rows is None or use_image:
            if ip is not None:
                try:
                    iw, ih = _image_size(ip)
                    pic_w, pic_h = _fit_image_dims(iw, ih, bw, max(0.2, image_area_h))
                    group_h = pic_h + cap_h
                    group_top = by + max(0.0, (slot_h - group_h) / 2.0)
                    pic_left = bx + (bw - pic_w) / 2.0
                    pic = slide.shapes.add_picture(str(ip), Inches(pic_left), Inches(group_top), Inches(pic_w), Inches(pic_h))
                    try:
                        pic.name = f"Source Figure {ref}".strip()
                    except Exception:
                        pass
                    aspect = (iw / ih) if ih else 1.0
                    effective_ppi = iw / pic_w if pic_w > 0 else None
                    prec = {
                        "box_in": [round(pic_left, 3), round(group_top, 3), round(pic_w, 3), round(pic_h, 3)],
                        "aspect": round(aspect, 4), "pixel_width": iw, "pixel_height": ih,
                        "effective_ppi": round(effective_ppi, 1) if effective_ppi else None,
                        "distortion": 0.0,
                    }
                    prec.update({"paper_ref": ref, "caption": cap_text, "type": item.get("kind") or "image"})
                    result["placements"].append(prec)
                    result["images"] += 1
                    entry.update({"rendered": "image", "box_in": prec["box_in"], "effective_ppi": prec.get("effective_ppi")})
                    if effective_ppi is not None and effective_ppi < 100:
                        result["warnings"].append({"code": "low_effective_ppi", "message": f"{ref}: raster image is only {effective_ppi:.0f} ppi at slide size."})
                    render_bottom = group_top + pic_h
                except Exception as exc:
                    result["warnings"].append({"code": "picture_failed", "message": f"{ref}: {type(exc).__name__}: {exc}"})
                    _add_textbox(slide, bx, by, bw, image_area_h, f"[Figure unavailable: {ref}]", 11, color=DEFAULT_MUTED, font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"))
                    entry["rendered"] = "missing"
                    render_bottom = by + image_area_h
            else:
                _add_textbox(slide, bx, by, bw, image_area_h, f"[Figure/table not extracted: {ref or 'unnamed'}]", 11, color=DEFAULT_MUTED, font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"))
                result["warnings"].append({"code": "asset_missing", "message": f"{ref or 'unnamed'}: no image or native table data; placeholder placed."})
                entry["rendered"] = "missing"
                render_bottom = by + image_area_h
        if cap_text:
            # Caption sits directly under the actual rendered figure/table, not
            # at the bottom of a possibly much taller layout slot.
            capt = _add_caption(slide, bx, render_bottom + 0.015, bw, max(0.12, cap_h - 0.015), cap_text, font_plan, size=9.0)
            if capt is not None:
                result["captions"].append(cap_text)
                entry["caption_visible"] = True
        result["placements"].append(entry)
    return result


# ---------------------------------------------------------------------------
# Base presentation setup and slide creation
# ---------------------------------------------------------------------------

def _remove_all_slides(prs: Any) -> int:
    n = len(prs.slides)
    try:
        sldIdLst = prs.slides._sldIdLst
        for sldId in list(sldIdLst):
            rId = sldId.get(qn("r:id"))
            if rId:
                try:
                    prs.part.drop_rel(rId)
                except Exception:
                    pass
            sldIdLst.remove(sldId)
    except Exception:
        # Fall back to a manual XML removal.
        try:
            slides = list(prs.slides)
            for sl in slides:
                sldId = sl._element.getparent()
                sldId.remove(sl._element)
        except Exception:
            raise
    return n


def _base_profile(profile: Mapping[str, Any] | None, base_role: str) -> Mapping[str, Any]:
    return _profile_part(profile, base_role)


def _scan_footer_top(layout: Any) -> float | None:
    tops = []
    try:
        for ph in layout.placeholders:
            t = _ph_type(ph)
            if "FOOTER" in t or "DATE" in t or "SLIDE_NUMBER" in t:
                try:
                    tops.append(_in(ph.top))
                except Exception:
                    pass
    except Exception:
        pass
    return min(tops) if tops else None


def _is_media_shape(shape: Any) -> bool:
    st = _shape_type(shape).upper()
    if any(k in st for k in ("PICTURE", "TABLE", "CHART", "MEDIA", "VIDEO", "AUDIO")):
        return True
    try:
        if getattr(shape, "has_table", False) or getattr(shape, "has_chart", False):
            return True
    except Exception:
        pass
    return False


def _clear_existing_slide_content(slide: Any, spec: Mapping[str, Any]) -> list[str]:
    """Remove old media (and optionally text boxes/captions) from an edited slide.

    Title/body placeholders stay so that the normal placeholder-filling path can
    rewrite them in place.  Selection of what to remove is deliberately explicit
    so that decorative template shapes are not silently stripped.
    """
    new_assets = bool(spec.get("assets"))
    clear_media = spec.get("clear_media")
    if clear_media is None:
        clear_media = new_assets
    clear_media = bool(clear_media)
    clear_textboxes = bool(spec.get("clear_textboxes", False))
    clear_captions = spec.get("clear_captions")
    if clear_captions is None:
        clear_captions = clear_media
    clear_captions = bool(clear_captions)
    removed: list[str] = []
    protected_names = ("footer", "date placeholder", "slide number", "page number")
    for sh in list(slide.shapes):
        name = str(getattr(sh, "name", "") or "")
        lname = name.lower()
        if any(k in lname for k in protected_names):
            continue
        is_placeholder = False
        pht = ""
        try:
            is_placeholder = bool(sh.is_placeholder)
            if is_placeholder:
                pht = _ph_type(sh)
        except Exception:
            pass
        remove = False
        if is_placeholder:
            if clear_media and any(k in pht for k in ("PICTURE", "CHART", "TABLE", "MEDIA", "VIDEO")):
                remove = True
        else:
            if clear_media and _is_media_shape(sh):
                remove = True
            elif clear_captions and name == "Source Caption":
                remove = True
            elif name in {"Body", "Title", "Subtitle"}:
                # Remove builder-style fallback boxes only when that component is
                # being rewritten (or when the caller explicitly clears text).
                if clear_textboxes:
                    remove = True
                elif name == "Title" and (spec.get("title") or spec.get("claim")):
                    remove = True
                elif name == "Subtitle" and spec.get("subtitle"):
                    remove = True
                elif name == "Body" and spec.get("bullets"):
                    remove = True
            elif clear_textboxes and getattr(sh, "has_text_frame", False):
                remove = True
        if remove:
            try:
                el = sh._element
                el.getparent().remove(el)
                removed.append(name or "shape")
            except Exception:
                pass
    return removed


def _populate_placeholders(slide: Any, spec: Mapping[str, Any], role: str,
                           font_plan: Mapping[str, Any], title_base: float, body_base: float,
                           has_assets: bool, has_bullets: bool) -> dict[str, Any]:
    """Fill existing placeholders and fit text.  New text boxes are added if
    the chosen layout lacks a needed placeholder."""
    info: dict[str, Any] = {"title_placeholder": False, "body_placeholder": False, "subtitle_placeholder": False,
                            "title_added": False, "body_added": False, "subtitle_added": False,
                            "fit": {}, "warnings": []}
    title = str(spec.get("title") or spec.get("claim") or "")
    claim = str(spec.get("claim") or title)
    subtitle = str(spec.get("subtitle") or "")
    bullets = spec.get("bullets") or []
    body = spec.get("body")  # optional free text
    title_shape = _find_title(slide)
    subtitle_shape = _find_subtitle(slide)
    body_shape = _find_body(slide)

    # Title.
    if title:
        if title_shape is not None:
            _fill_plain(title_shape, title)
            _apply_placeholder_fonts(title_shape, font_plan, "title")
            info["title_placeholder"] = True
            info["fit"]["title"] = _fit_text(title_shape, title_base, 20.0)
        else:
            # Add a title box using the template's title style size if no
            # placeholder exists on this layout.
            _add_textbox(slide, 0.55, 0.35, max(2.0, _in(slide.part.package.presentation_part.presentation.slide_width) - 1.1), 0.85,
                         title, title_base, bold=True, color=DEFAULT_NAVY,
                         font=font_plan.get("major_latin"), cjk_font=font_plan.get("cjk_title"), name="Title")
            info["title_added"] = True
    # Subtitle.
    if role == "title":
        if not subtitle and claim and claim != title:
            subtitle = claim
        if not subtitle:
            # Use a deck-level subtitle when the plan has one.
            pass
    if subtitle:
        if subtitle_shape is not None:
            _fill_plain(subtitle_shape, subtitle)
            _apply_placeholder_fonts(subtitle_shape, font_plan, "body")
            info["subtitle_placeholder"] = True
            info["fit"]["subtitle"] = _fit_text(subtitle_shape, body_base, 14.0)
        elif role == "title":
            _add_textbox(slide, 1.2, 3.2, max(2.0, _in(slide.part.package.presentation_part.presentation.slide_width) - 2.4), 0.9,
                         subtitle, min(body_base, 24.0), bold=False, color=DEFAULT_MUTED,
                         font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"), name="Subtitle")
            info["subtitle_added"] = True
    # Body / bullets.
    if body and bullets:
        # unusual: use body text as a lead line followed by bullets
        bullets = [{"text": str(body), "level": 0}] + list(bullets)
    if bullets:
        if body_shape is not None:
            _fill_bullets(body_shape, bullets)
            _apply_placeholder_fonts(body_shape, font_plan, "body")
            info["body_placeholder"] = True
        else:
            # Add a generic body textbox later, after regions are known.  We
            # still record the need here.
            info["body_added"] = True
    return info


def _finalize_new_slide(slide: Any, spec: Mapping[str, Any], role: str, prs: Any,
                        font_plan: Mapping[str, Any], title_base: float, body_base: float,
                        footer_top: float | None, image_paths: Mapping[int, Path | None],
                        paper_tables: Mapping[str, list[list[str]]] | None,
                        layout_name: str | None, build_warnings: list[dict[str, Any]]) -> dict[str, Any]:
    """Move body and place assets/captions, fit, notes.  Returns placement data."""
    title_shape = _find_title(slide)
    subtitle_shape = _find_subtitle(slide)
    body_shape = _find_body(slide)
    bullets = spec.get("bullets") or []
    text = str(spec.get("claim") or spec.get("title") or "")
    role_raw = role
    assets = list(spec.get("assets") or [])
    region = _content_region(prs, slide, title_shape, subtitle_shape, body_shape, role_raw, footer_top or 0.0)
    placement, placement_reason = _choose_placement(spec, assets, bool(bullets), image_paths)
    regions = _body_and_asset_regions(region, placement, bool(bullets), len(assets))
    # Reposition body placeholder if we are splitting it around assets; if no
    # assets, leave its original geometry to respect the template.
    body_region = regions.get("body")
    if body_shape is not None and assets and body_region is not None:
        bx, by, bw, bh = body_region
        try:
            body_shape.left = Inches(bx); body_shape.top = Inches(by)
            body_shape.width = Inches(bw); body_shape.height = Inches(bh)
        except Exception:
            pass
    # If no body placeholder and bullets exist, add a text box in the body
    # region and clear the title's vertical space for images.
    if bullets and body_shape is None:
        br = body_region or (region["left"], region["top"], region["width"], region["height"])
        bx, by, bw, bh = br
        tb = _add_textbox_paragraphs(slide, bx, by, bw, bh, bullets,
                                     size_pt=max(14.0, min(body_base, 22.0)),
                                     font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"),
                                     bullet_char=True, name="Body")
        body_shape = tb
        build_warnings.append({"code": "body_added", "message": "A layout without a body placeholder required an added body text box."})
    # Fit title and body after final geometry.
    if title_shape is not None:
        _fit_text(title_shape, title_base, 20.0)
    if subtitle_shape is not None:
        _fit_text(subtitle_shape, body_base, 14.0)
    if body_shape is not None and bullets:
        # Estimate base size: use body_base but if body is a newly added box,
        # the fit is still useful.
        fit = _fit_text(body_shape, body_base, 14.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "body_overflow", "message": "Body text may still overflow after shrinking to the readable floor; shorten the bullets.", "title": text[:80]})
    if subtitle_shape is not None:
        fit = _fit_text(subtitle_shape, body_base, 14.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "subtitle_overflow", "message": "Subtitle may overflow.", "title": text[:80]})
    if title_shape is not None:
        fit = _fit_text(title_shape, title_base, 20.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "title_overflow", "message": "Title may overflow after shrinking to the readable floor; shorten it.", "title": text[:80]})
    asset_region = regions.get("assets")
    asset_result = _add_assets(slide, assets, asset_region, image_paths, font_plan, paper_tables) if assets else {"placements": [], "warnings": [], "captions": [], "images": 0, "tables": 0}
    for w in asset_result.get("warnings", []):
        build_warnings.append(w)
    # Notes.
    notes = str(spec.get("notes") or "").strip()
    if notes:
        try:
            slide.notes_slide.notes_text_frame.text = notes
        except Exception:
            build_warnings.append({"code": "notes_write", "message": "Speaker notes could not be written."})
    else:
        build_warnings.append({"code": "missing_notes", "message": "Generated slide has no speaker notes.", "title": text[:80]})
    # Remove unused content placeholders after assets/captions.
    removed = _remove_empty_content_placeholders(slide)
    return {
        "placement": placement, "placement_reason": placement_reason,
        "region": {k: round(float(v), 3) for k, v in region.items() if k in {"left", "top", "width", "height"}},
        "asset_result": asset_result, "removed_placeholders": removed,
        "notes_chars": len(notes), "layout": layout_name, "title": text,
    }


# ---------------------------------------------------------------------------
# Custom (no template) presentation
# ---------------------------------------------------------------------------

def _blank_layout(prs: Any) -> Any:
    layouts = list(prs.slide_layouts)
    # Prefer a layout without title/body/content/picture placeholders.  Date,
    # footer and slide-number placeholders are chrome and do not make a layout
    # non-blank for our custom canvas.
    for lo in layouts:
        try:
            types = [_ph_type(ph) for ph in lo.placeholders]
            if not any(not _is_footer_type(t) for t in types):
                return lo
        except Exception:
            pass
    return layouts[-1] if layouts else None


def _custom_deck() -> Any:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    return prs


def _custom_slide(prs: Any, spec: Mapping[str, Any], role: str, slides_total_hint: int,
                  font_plan: Mapping[str, Any], image_paths: Mapping[int, Path | None],
                  paper_tables: Mapping[str, list[list[str]]] | None,
                  title_base: float, body_base: float, build_warnings: list[dict[str, Any]],
                  deck_title: str = "") -> dict[str, Any]:
    slide = prs.slides.add_slide(_blank_layout(prs))
    # Background that is restrained and projection-safe.
    try:
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = _rgb((255, 255, 255))
    except Exception:
        pass
    # Decorative left accent rule; avoid images/body crossing it.
    try:
        bar = slide.shapes.add_shape(1, Inches(0), Inches(0), Inches(0.12), prs.slide_height)
        bar.fill.solid(); bar.fill.fore_color.rgb = _rgb(DEFAULT_ACCENT); bar.line.fill.background()
        bar.name = "Theme Accent"
    except Exception:
        pass
    title = str(spec.get("title") or spec.get("claim") or "")
    subtitle = str(spec.get("subtitle") or "")
    bullets = spec.get("bullets") or []
    assets = list(spec.get("assets") or [])
    title_shape = None
    subtitle_shape = None
    body_shape = None
    if role == "title":
        # Cover.
        cover_title_size = max(28.0, min(title_base, 36.0))
        title_shape = _add_textbox(slide, 0.75, 1.20, 11.6, 1.85, title or "Academic Presentation",
                                   cover_title_size, bold=True, color=DEFAULT_NAVY,
                                   font=font_plan.get("major_latin"), cjk_font=font_plan.get("cjk_title"), name="Title")
        fit = _fit_text(title_shape, cover_title_size, 24.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "title_overflow", "message": "Cover title may overflow after shrinking to the readable floor.", "title": title[:80]})
        sub = subtitle or (str(spec.get("claim") or "") if str(spec.get("claim") or "") != title else "")
        if sub:
            sub_size = max(14.0, min(body_base, 22.0))
            subtitle_shape = _add_textbox(slide, 0.78, 3.32, 11.4, 0.85, sub, sub_size, color=DEFAULT_MUTED,
                                          font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"), name="Subtitle")
            fit = _fit_text(subtitle_shape, sub_size, 14.0)
            if fit.get("overflow"):
                build_warnings.append({"code": "subtitle_overflow", "message": "Cover subtitle may overflow.", "title": sub[:80]})
        try:
            rule = slide.shapes.add_shape(1, Inches(0.78), Inches(3.16), Inches(2.4), Inches(0.045))
            rule.fill.solid(); rule.fill.fore_color.rgb = _rgb(DEFAULT_ACCENT); rule.line.fill.background()
        except Exception:
            pass
        # Cover images (if any) live in a low band; rarely used.
        footer_top = 6.8
        region = {"left": 0.75, "top": 4.35, "width": 11.8, "height": 2.15}
    else:
        # Content.
        content_title_size = max(20.0, min(title_base, 28.0))
        title_shape = _add_textbox(slide, 0.55, 0.35, 12.2, 1.15, title, content_title_size, bold=True,
                                   color=DEFAULT_NAVY, font=font_plan.get("major_latin"), cjk_font=font_plan.get("cjk_title"), name="Title")
        fit = _fit_text(title_shape, content_title_size, 20.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "title_overflow", "message": "Slide title may overflow after shrinking to the readable floor.", "title": title[:80]})
        try:
            rule = slide.shapes.add_shape(1, Inches(0.55), Inches(1.56), Inches(1.4), Inches(0.035))
            rule.fill.solid(); rule.fill.fore_color.rgb = _rgb(DEFAULT_ACCENT); rule.line.fill.background()
        except Exception:
            pass
        footer_top = 6.85
        region = {"left": 0.55, "top": 1.74, "width": 12.2, "height": 4.98}
    # Body text and assets with the same region logic.
    placement, reason = _choose_placement(spec, assets, bool(bullets), image_paths)
    regions = _body_and_asset_regions(region, placement, bool(bullets), len(assets))
    body_region = regions.get("body")
    if bullets and body_region is not None:
        bx, by, bw, bh = body_region
        body_size = max(14.0, min(18.0, body_base))
        body_shape = _add_textbox_paragraphs(slide, bx, by, bw, bh, bullets, size_pt=body_size,
                                             font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"),
                                             bullet_char=True, name="Body")
        fit = _fit_text(body_shape, body_size, 14.0)
        if fit.get("overflow"):
            build_warnings.append({"code": "body_overflow", "message": "Custom body text may overflow after shrinking.", "title": title[:80]})
    if assets and regions.get("assets") is not None:
        ar = regions["assets"]
        asset_region = (ar[0], ar[1], ar[2], ar[3])
    else:
        asset_region = None
    asset_result = _add_assets(slide, assets, asset_region, image_paths, font_plan, paper_tables) if assets else {"placements": [], "warnings": [], "captions": [], "images": 0, "tables": 0}
    for w in asset_result.get("warnings", []):
        build_warnings.append(w)
    # Notes.
    notes = str(spec.get("notes") or "").strip()
    if notes:
        try:
            slide.notes_slide.notes_text_frame.text = notes
        except Exception:
            pass
    # Footer: page number and deck title on the custom canvas.
    try:
        index = len(prs.slides)
        _add_textbox(slide, 0.55, 6.95, 7.0, 0.3, str(spec.get("deck_title") or deck_title or ""), 9.0, color=DEFAULT_MUTED,
                     font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"), name="Footer")
        _add_textbox(slide, 11.7, 6.95, 1.0, 0.3, str(index), 9.0, color=DEFAULT_MUTED,
                     font=font_plan.get("minor_latin"), cjk_font=font_plan.get("cjk_body"), name="Slide Number", align=PP_ALIGN.RIGHT)
    except Exception:
        pass
    return {"placement": placement, "placement_reason": reason,
            "region": region, "asset_result": asset_result, "removed_placeholders": [],
            "notes_chars": len(notes), "layout": "custom-blank", "title": title, "role": role}


# ---------------------------------------------------------------------------
# Manifest extraction
# ---------------------------------------------------------------------------

def _shape_texts(slide: Any) -> list[str]:
    out: list[str] = []
    try:
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                txt = str(shape.text or "").strip()
                if txt:
                    out.append(txt)
            elif getattr(shape, "has_table", False):
                try:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            txt = str(cell.text or "").strip()
                            if txt:
                                out.append(txt)
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _slide_notes(slide: Any) -> str:
    try:
        if slide.has_notes_slide:
            return str(slide.notes_slide.notes_text_frame.text or "")
    except Exception:
        pass
    return ""


def _existing_slide_records(prs: Any, count: int, plan: Mapping[str, Any],
                            edit_by_idx: Mapping[int, Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    preserve_by_idx: dict[int, Mapping[str, Any]] = {}
    for s in plan.get("slides", []):
        if s.get("preserve"):
            si = parse_int(s.get("slide_index"))
            if si:
                preserve_by_idx[si] = s
    edit_by_idx = edit_by_idx or {}
    records = []
    for i, slide in enumerate(list(prs.slides)[:count], 1):
        edited = i in edit_by_idx
        spec = edit_by_idx.get(i) if edited else preserve_by_idx.get(i, {})
        texts = _shape_texts(slide)
        title_shape = _find_title(slide)
        actual_title = ""
        try:
            if title_shape is not None and getattr(title_shape, "has_text_frame", False):
                actual_title = str(title_shape.text or "").strip()
        except Exception:
            pass
        title = str(spec.get("title") or actual_title or (texts[0] if texts else ""))
        claim = str(spec.get("claim") or title)
        # For an edited slide, report the actual body bullets now on the slide;
        # for preserved slides, fall back to their visible text.
        actual_bullets: list[dict[str, Any]] = []
        try:
            body_shape = _find_body(slide)
            if body_shape is not None and getattr(body_shape, "has_text_frame", False):
                for p in body_shape.text_frame.paragraphs:
                    txt = str(p.text or "").strip()
                    if txt:
                        actual_bullets.append({"text": txt, "level": int(getattr(p, "level", 0) or 0)})
        except Exception:
            pass
        bullets = spec.get("bullets") if isinstance(spec.get("bullets"), list) else []
        if edited:
            # Actual bullets represent what is really on the slide; if the edit
            # placed bullets in a custom text box, fall back to the spec.
            if actual_bullets:
                bullets = actual_bullets
            elif not bullets:
                bullets = [{"text": t, "level": 0} for t in texts[1:]]
        else:
            if not bullets:
                bullets = [{"text": t, "level": 0} for t in texts[1:]]
        evidence = spec.get("evidence") if isinstance(spec.get("evidence"), Mapping) else {}
        meaningful_evidence = bool(evidence) and (
            any(evidence.get(k) for k in (
                "kind", "source_anchor", "locator", "verbatim_quote", "quote",
                "subject_and_control", "value_and_unit", "condition_qualifier",
                "figure_policy", "verification_status",
            )) or bool(evidence.get("items"))
        )
        if not meaningful_evidence and not edited:
            evidence = {"kind": "preserved", "source_anchor": f"starting deck slide {i}",
                        "verbatim_quote": "", "verification_status": "preserved",
                        "figure_policy": "none"}
        layout_name = None
        try:
            layout_name = slide.slide_layout.name
        except Exception:
            pass
        records.append({
            "index": i, "origin": "starting_deck_edited" if edited else "starting_deck",
            "preserved": not edited, "edited": edited,
            "role": spec.get("role") or ("edited" if edited else "preserved"),
            "layout": layout_name,
            "title": title, "claim": claim, "bullets": bullets,
            "assets": spec.get("assets") or [], "evidence": evidence,
            "notes": _slide_notes(slide), "visible_text_blocks": texts,
            "source": spec.get("source") or "",
            "slide_number": i,
        })
    return records


def _new_slide_record(spec: Mapping[str, Any], final_index: int, slide: Any, layout_name: str | None,
                      placement_info: Mapping[str, Any], role: str) -> dict[str, Any]:
    assets = []
    for a in spec.get("assets") or []:
        assets.append({k: a.get(k) for k in ("paper_ref", "page", "kind", "asset_kind", "image_path", "caption", "caption_verbatim")})
    return {
        "index": final_index, "origin": "generated", "preserved": False, "role": role,
        "layout": layout_name, "title": spec.get("title") or spec.get("claim") or "",
        "claim": spec.get("claim") or spec.get("title") or "", "bullets": spec.get("bullets") or [],
        "assets": assets, "evidence": spec.get("evidence") or {},
        "notes": _slide_notes(slide), "visible_text_blocks": _shape_texts(slide),
        "source": spec.get("source") or "", "slide_number": final_index,
        "placement": placement_info.get("placement"),
        "placement_reason": placement_info.get("placement_reason"),
        "asset_result": placement_info.get("asset_result"),
    }


# ---------------------------------------------------------------------------
# Main build
# ---------------------------------------------------------------------------

def build(plan_raw: Mapping[str, Any], context: Mapping[str, Any], evidence: Mapping[str, Any] | None,
          profile: Mapping[str, Any] | None, plan_path: Path, out_dir: Path, *,
          base: str = "auto", footer_mode: str = "static",
          keep_template_slides: bool = False, cjk_font: str | None = None,
          allow_truncate: bool = True) -> dict[str, Any]:
    if not PPTX_AVAILABLE:
        raise BuildError("python-pptx and Pillow are required to build the PPTX. Install with: pip install python-pptx Pillow")
    plan = normalize_plan(plan_raw)
    deck = plan["deck"]
    plan_slides = list(plan["slides"])
    constraints = context.get("constraints") or {}
    max_slides = parse_int(constraints.get("max_slides"))
    warnings: list[dict[str, Any]] = []
    input_dir = Path(str(context.get("input_dir") or "/input"))
    plan_path = plan_path.resolve()
    work_dir = plan_path.parent

    starting_path = Path(str(context.get("starting_deck"))) if context.get("starting_deck") else None
    template_path = Path(str(context.get("template_file"))) if context.get("template_file") else None
    if template_path and not template_path.is_file():
        warnings.append({"code": "template_missing", "message": f"Template file not found: {template_path}"})
        template_path = None
    if starting_path and not starting_path.is_file():
        warnings.append({"code": "starting_deck_missing", "message": f"Starting deck not found: {starting_path}"})
        starting_path = None

    # Base choice.
    chosen_base = base
    if chosen_base == "auto":
        if starting_path:
            chosen_base = "starting"
        elif template_path:
            chosen_base = "template"
        else:
            chosen_base = "new"
    if chosen_base == "starting" and not starting_path:
        raise BuildError("--base starting requested but no starting_deck file is available.")
    if chosen_base == "template" and not template_path:
        raise BuildError("--base template requested but no template file is available.")
    if chosen_base == "new":
        prs = _custom_deck()
        existing_count = 0
        template_slides_removed = 0
        base_role = "new"
        base_path = None
    elif chosen_base == "starting":
        base_path = starting_path
        prs = Presentation(str(starting_path))
        existing_count = len(prs.slides)
        template_slides_removed = 0
        base_role = "starting_deck"
    else:
        base_path = template_path
        prs = Presentation(str(template_path))
        existing_count = len(prs.slides)
        template_slides_removed = 0
        if not keep_template_slides:
            template_slides_removed = _remove_all_slides(prs)
            existing_count = 0
        base_role = "template"
    preserve_mode = chosen_base == "starting"

    # If the plan has preserve entries but we are not preserving a starting
    # deck, ignore them with a warning (they cannot be fulfilled).
    preserve_plan = [s for s in plan_slides if s.get("preserve")]
    if preserve_plan and not preserve_mode:
        warnings.append({"code": "preserve_unusable", "message": "Plan has preserve entries but no starting deck is being used; those entries were treated as metadata only."})

    # Slide budget.  New slides are the non-preserve entries.
    new_plan = [s for s in plan_slides if not s.get("preserve")]
    if max_slides is not None and existing_count + len(new_plan) > max_slides:
        allowed = max(0, max_slides - existing_count)
        if allow_truncate:
            dropped = new_plan[allowed:]
            new_plan = new_plan[:allowed]
            warnings.append({"code": "slide_limit", "message": f"Plan exceeds max_slides={max_slides}; truncated {len(dropped)} new slide(s).", "dropped_titles": [str(s.get("title") or "") for s in dropped]})
        else:
            raise BuildError(f"Plan total {existing_count + len(new_plan)} exceeds max_slides={max_slides}.")
    if len(new_plan) == 0:
        warnings.append({"code": "no_new_slides", "message": "No new slides remain to build."})

    # Profile fallback for font/style resolution.
    if not isinstance(profile, Mapping) or not _profile_part(profile, base_role):
        # Try to inspect the actual base on the fly.
        if _template_inspector is not None and base_path is not None:
            try:
                fresh = {}
                if template_path and template_path.is_file():
                    fresh["template"] = _template_inspector.inspect_pptx(template_path, "template")
                if starting_path and starting_path.is_file():
                    fresh["starting_deck"] = _template_inspector.inspect_pptx(starting_path, "starting_deck")
                profile = fresh or profile
            except Exception:
                pass
    font_plan = _font_plan(profile, base_role)
    if cjk_font:
        font_plan["cjk_title"] = cjk_font
        font_plan["cjk_body"] = cjk_font
        font_plan["apply_cjk_title"] = True
        font_plan["apply_cjk_body"] = True
    title_base = _master_text_style_size(prs, "title") if chosen_base != "new" else 38.0
    body_base = _master_text_style_size(prs, "body") if chosen_base != "new" else 20.0
    if base_role == "new":
        font_plan["major_latin"] = _pick_installed([c for c in DEFAULT_LATIN_TITLE if c.casefold() in _installed_fonts()] or DEFAULT_LATIN_TITLE, _installed_fonts())
        font_plan["minor_latin"] = _pick_installed([c for c in DEFAULT_LATIN_BODY if c.casefold() in _installed_fonts()] or DEFAULT_LATIN_BODY, _installed_fonts())

    # Footer text available on the base (existing slides/layout).  This is used
    # for the editable static footer shapes on new slides.
    ftexts = _footer_texts(prs) if chosen_base != "new" else {}
    footer_text = ftexts.get("FOOTER") or ""

    # Tables indexed from paper evidence for optional native rebuilding.
    paper_tables: dict[str, list[list[str]]] = {}
    if isinstance(evidence, Mapping):
        for t in evidence.get("tables") or []:
            if isinstance(t, Mapping) and t.get("paper_ref") and t.get("native_rows"):
                rows = t.get("native_rows")
                if isinstance(rows, list) and rows:
                    normalized_rows = [[str(c) for c in row] for row in rows]
                    paper_tables[str(t["paper_ref"])] = normalized_rows
                    for cr in canonical_refs(str(t["paper_ref"])):
                        paper_tables.setdefault(cr, normalized_rows)

    # Optional in-place edits of non-preserved starting-deck slides.  This is
    # deliberately opt-in: the default behavior preserves every existing page.
    protected_indices: set[int] = set(parse_preserve(constraints.get("preserve_slides")))
    for ps in preserve_plan:
        pidx = parse_int(ps.get("slide_index"))
        if pidx:
            protected_indices.add(pidx)
    edit_by_idx: dict[int, dict[str, Any]] = {}
    edit_infos: list[dict[str, Any]] = []
    raw_edits = plan.get("existing_edits")
    if raw_edits:
        if not preserve_mode:
            warnings.append({"code": "edit_unusable", "message": "Plan has existing_edits but no starting deck is being used; edits were ignored."})
        else:
            raw_items: list[Any] = []
            if isinstance(raw_edits, Mapping):
                for k, v in raw_edits.items():
                    if isinstance(v, Mapping):
                        d = dict(v)
                        d.setdefault("slide_index", k)
                        raw_items.append(d)
            elif isinstance(raw_edits, list):
                raw_items = list(raw_edits)
            try:
                normalized_edits = normalize_plan({"deck": deck, "slides": raw_items})["slides"]
            except Exception as exc:
                normalized_edits = []
                warnings.append({"code": "edit_normalization", "message": f"Could not parse existing_edits: {type(exc).__name__}: {exc}"})
            seen_edits: set[int] = set()
            for spec in normalized_edits:
                e = dict(spec)
                action = str(e.get("action") or "edit").strip().lower()
                si = parse_int(e.get("slide_index"))
                if action in {"keep", "none", "unchanged"}:
                    continue
                if action not in {"edit", "modify", "replace_text", "adapt"}:
                    warnings.append({"code": "edit_action_unsupported", "message": f"existing_edits action {action!r} is not supported; only in-place edits are applied.", "slide_index": si})
                    continue
                if si is None or si < 1 or si > existing_count:
                    warnings.append({"code": "edit_index", "message": f"existing_edits slide_index {si} is out of range 1..{existing_count}; skipped."})
                    continue
                if si in protected_indices:
                    warnings.append({"code": "edit_preserved_skipped", "message": f"Slide {si} is listed as preserved; its edit request was ignored.", "slide_index": si})
                    continue
                if si in seen_edits:
                    warnings.append({"code": "edit_duplicate", "message": f"Multiple existing_edits entries target slide {si}; only the first was applied.", "slide_index": si})
                    continue
                seen_edits.add(si)
                target = list(prs.slides)[si - 1]
                before_texts = _shape_texts(target)
                before_notes = _slide_notes(target)
                layout_name = ""
                try:
                    layout_name = str(target.slide_layout.name or "")
                except Exception:
                    pass
                if e.get("layout") and str(e.get("layout")) != layout_name:
                    warnings.append({"code": "edit_layout_not_changed", "message": f"existing layout of slide {si} kept as {layout_name!r}; requested {e.get('layout')!r} is not applied.", "slide_index": si})
                if not e.get("notes") and before_notes:
                    e["notes"] = before_notes
                removed = _clear_existing_slide_content(target, e)
                assets = list(e.get("assets") or [])
                e_image_paths: dict[int, Path | None] = {}
                for ai, a in enumerate(assets):
                    e_image_paths[ai] = _resolve_image(a.get("image_path"), plan_path, work_dir, input_dir, context)
                has_assets = bool(assets)
                has_bullets = bool(e.get("bullets"))
                role = str(e.get("role") or "edited")
                ph_info = _populate_placeholders(target, e, role, font_plan, title_base, body_base, has_assets, has_bullets)
                for w in ph_info.get("warnings", []):
                    warnings.append(w)
                placement_info = _finalize_new_slide(
                    target, e, role, prs, font_plan, title_base, body_base,
                    _scan_footer_top(target.slide_layout), e_image_paths, paper_tables,
                    layout_name, warnings,
                )
                after_texts = _shape_texts(target)
                after_notes = _slide_notes(target)
                edit_by_idx[si] = e
                edit_infos.append({
                    "slide_index": si, "action": "modified", "role": role,
                    "title": str(e.get("title") or (after_texts[0] if after_texts else "")),
                    "before_summary": " | ".join(before_texts[:2])[:240],
                    "after_summary": " | ".join(after_texts[:2])[:240],
                    "notes_changed": before_notes != after_notes,
                    "removed_shapes": removed,
                    "placement": placement_info.get("placement"),
                })

    new_records: list[dict[str, Any]] = []
    slide_meta: list[dict[str, Any]] = []
    # Footer/page numbers for an existing starting deck should continue after
    # the preserved pages.  For a template-only base, the first new slide is 1.
    base_existing_index = len(prs.slides)
    for pos, spec in enumerate(new_plan, 1):
        role = spec.get("role") or "other"
        assets = list(spec.get("assets") or [])
        image_paths: dict[int, Path | None] = {}
        for ai, a in enumerate(assets):
            ip = _resolve_image(a.get("image_path"), plan_path, work_dir, input_dir, context)
            image_paths[ai] = ip
            if ip is None and a.get("image_path"):
                build_warnings_local = None
        has_assets = bool(assets)
        has_bullets = bool(spec.get("bullets"))
        final_index = base_existing_index + pos
        if chosen_base == "new":
            placement_info = _custom_slide(prs, spec, role, final_index, font_plan, image_paths, paper_tables,
                                           title_base, body_base, warnings, deck_title=str(deck.get("title") or ""))
            layout_name = "custom-blank"
            slide_obj = prs.slides[-1]
            slide_meta.append({"layout_used": layout_name, "role": role, "placement": placement_info.get("placement"), "notes_chars": placement_info.get("notes_chars")})
            new_records.append(_new_slide_record(spec, final_index, slide_obj, layout_name, placement_info, role))
            continue
        layout, layout_info = _choose_layout(prs, spec, role, has_assets, has_bullets)
        layout_name = layout_info.get("layout_name")
        for w in layout_info.get("warnings", []):
            warnings.append(w)
        slide = prs.slides.add_slide(layout)
        # Add footer/date/page-number material before content so we know the
        # safe content boundary from the layout.
        footer_top = _scan_footer_top(layout)
        footer_added = _add_static_footer_shapes(prs, slide, layout, final_index, footer_text, footer_mode)
        # Fill existing placeholders / add missing title/subtitle/body.
        ph_info = _populate_placeholders(slide, spec, role, font_plan, title_base, body_base, has_assets, has_bullets)
        for w in ph_info.get("warnings", []):
            warnings.append(w)
        # Place assets/captions, footer/date aside; finalise.
        placement_info = _finalize_new_slide(slide, spec, role, prs, font_plan, title_base, body_base,
                                             footer_top if footer_mode != "none" else None,
                                             image_paths, paper_tables, layout_name, warnings)
        slide_meta.append({
            "layout_used": layout_name, "role": role, "placement": placement_info.get("placement"),
            "placement_reason": placement_info.get("placement_reason"), "notes_chars": placement_info.get("notes_chars"),
            "removed_placeholders": placement_info.get("removed_placeholders"), "footer": footer_added,
        })
        new_records.append(_new_slide_record(spec, final_index, slide, layout_name, placement_info, role))
        new_records[-1]["footer_placeholders_added"] = footer_added

    # Save.
    out_dir.mkdir(parents=True, exist_ok=True)
    pptx_rel = str((context.get("targets") or {}).get("pptx") or "slides.pptx").replace("\\", "/")
    if pptx_rel.startswith("/"):
        pptx_rel = pptx_rel.lstrip("/")
    pptx_path = out_dir / pptx_rel
    pptx_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        prs.save(str(pptx_path))
    except Exception as exc:
        raise BuildError(f"Could not save PPTX: {type(exc).__name__}: {exc}")

    # Manifest: existing preserved/edited + generated.
    existing_records = _existing_slide_records(prs, existing_count if preserve_mode else 0, plan, edit_by_idx=edit_by_idx) if (existing_count if preserve_mode else 0) else []
    all_slides = existing_records + new_records
    # If a kept template deck has existing slides (no preserve semantics), add
    # generic preserved records for them; this branch is only reachable with
    # --keep-template-slides.
    if chosen_base == "template" and keep_template_slides and existing_count:
        tmpl_records = _existing_slide_records(prs, existing_count, {"slides": []})
        for rec in tmpl_records:
            rec["origin"] = "template_slides"
            rec["evidence"] = {"kind": "preserved", "source_anchor": f"template slide {rec['index']}", "verbatim_quote": "", "verification_status": "preserved", "figure_policy": "none"}
        all_slides = tmpl_records + all_slides
    # Ensure final indices match actual current slide order.
    for i, rec in enumerate(all_slides, 1):
        rec["index"] = i
        rec["slide_number"] = i
    slide_manifest = {
        "schema_version": "1.0.0", "case_id": str(context.get("case_id") or ""),
        "generated_at_utc": utc_now(), "builder_version": BUILDER_VERSION,
        "base_mode": chosen_base, "base_file": str(base_path) if base_path else None,
        "template_file": str(template_path) if template_path else None,
        "starting_deck_file": str(starting_path) if starting_path else None,
        "existing_preserved_count": sum(1 for r in existing_records if r.get("preserved")),
        "existing_edited_count": sum(1 for r in existing_records if r.get("edited")),
        "existing_edits": edit_infos,
        "total_slide_count": len(prs.slides),
        "deck": {
            "title": str(deck.get("title") or ""),
            "main_line": str(deck.get("main_line") or ""),
            "audience": deck.get("audience"),
            "time_minutes": parse_int(deck.get("time_minutes")),
            "language": deck.get("language"),
            "max_slides": max_slides,
            "slide_count_actual": len(prs.slides),
            "source_paper": context.get("paper_main"),
            "template_used": str(template_path) if template_path else None,
            "starting_deck_used": str(starting_path) if preserve_mode else None,
        },
        "slides": all_slides,
        "warnings": warnings,
    }
    dump_json(out_dir / "slide_manifest.json", slide_manifest)

    # Change log for reproducibility / page-level diffing.
    change_log = {
        "schema_version": "1.0.0", "case_id": str(context.get("case_id") or ""),
        "generated_at_utc": utc_now(), "base_mode": chosen_base,
        "changes": [],
    }
    edit_info_by_idx = {int(e["slide_index"]): e for e in edit_infos if e.get("slide_index")}
    for rec in existing_records:
        if rec.get("edited"):
            info = edit_info_by_idx.get(int(rec["index"]), {})
            change_log["changes"].append({
                "slide_index": rec["index"], "action": "modified",
                "what": f"Edited existing starting-deck slide: {rec.get('title','')[:80]}",
                "why": "explicit existing_edits request; preserved pages untouched",
                "before_summary": info.get("before_summary", ""),
                "after_summary": info.get("after_summary", ""),
            })
        else:
            change_log["changes"].append({"slide_index": rec["index"], "action": "preserved", "what": "Existing starting-deck slide kept unchanged",
                                          "why": "preserve_slides / starting deck", "before_summary": rec.get("visible_text_blocks", [])[:1], "after_summary": rec.get("visible_text_blocks", [])[:1]})
    if chosen_base == "template" and template_slides_removed:
        change_log["changes"].append({"slide_index": None, "action": "removed", "what": "Removed template sample/example slides before building",
                                      "why": "use template masters/layouts without carrying sample content", "before_summary": f"{template_slides_removed} template slide(s)", "after_summary": "0 template sample slides"})
    for rec in new_records:
        change_log["changes"].append({"slide_index": rec["index"], "action": "added", "what": f"Built slide: {rec.get('title','')[:80]}",
                                      "why": f"narrative role={rec.get('role')}", "before_summary": "none", "after_summary": (rec.get("visible_text_blocks") or [""])[0][:200]})
    if len(new_plan) < len([s for s in plan_slides if not s.get("preserve")]):
        change_log["changes"].append({"slide_index": None, "action": "removed", "what": "Truncated plan slides to respect max_slides", "why": "slide limit", "before_summary": f"{len(plan_slides)} plan slides", "after_summary": f"{len(new_plan)} generated slides"})
    dump_json(out_dir / "change_log.json", change_log)

    # Build report.
    build_report = {
        "schema_version": "1.0.0", "builder_version": BUILDER_VERSION, "generated_at_utc": utc_now(),
        "base_mode": chosen_base, "base_file": str(base_path) if base_path else None,
        "template_used": chosen_base == "template", "starting_deck_used": preserve_mode,
        "template_file": str(template_path) if template_path else None,
        "starting_deck_file": str(starting_path) if starting_path else None,
        "existing_slides": existing_count, "template_slides_removed": template_slides_removed,
        "existing_edits": edit_infos,
        "edited_existing_indices": sorted(edit_by_idx),
        "preserved_existing_indices": sorted(set(range(1, existing_count + 1)) - set(edit_by_idx)) if preserve_mode else [],
        "new_slides": len(new_records), "total_slides": len(prs.slides),
        "max_slides": max_slides, "planned_new_slides": len([s for s in plan_slides if not s.get("preserve")]),
        "pptx_path": str(pptx_path), "pptx_relative": pptx_rel,
        "footer_mode": footer_mode, "footer_text": footer_text,
        "font_plan": font_plan, "title_base_pt": title_base, "body_base_pt": body_base,
        "slide_meta": slide_meta,
        "warnings": warnings,
        "errors": [],
    }
    dump_json(out_dir / "build_report.json", build_report)
    return {"pptx_path": str(pptx_path), "pptx_relative": pptx_rel, "total_slides": len(prs.slides),
            "new_slides": len(new_records), "build_report": str(out_dir / "build_report.json"),
            "slide_manifest": str(out_dir / "slide_manifest.json"), "warnings": warnings,
            "base_mode": chosen_base, "existing_slides": existing_count}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build an editable academic PPTX from a deck plan and real template.")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--case-context", required=True)
    ap.add_argument("--paper-evidence")
    ap.add_argument("--template-profile")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--base", choices=["auto", "starting", "template", "new"], default="auto")
    ap.add_argument("--footer-mode", choices=["static", "placeholder", "none"], default="static")
    ap.add_argument("--keep-template-slides", action="store_true")
    ap.add_argument("--cjk-font")
    ap.add_argument("--strict-slide-limit", action="store_true")
    args = ap.parse_args(argv)
    try:
        plan_path = Path(args.plan).resolve()
        plan_raw = load_json(plan_path)
        ctx = load_json(args.case_context)
        evidence_path = Path(args.paper_evidence) if args.paper_evidence else (plan_path.parent / "paper_evidence.json")
        profile_path = Path(args.template_profile) if args.template_profile else (plan_path.parent / "template_profile.json")
        evidence = load_json(evidence_path) if evidence_path.is_file() else None
        profile = load_json(profile_path) if profile_path.is_file() else None
    except Exception as exc:
        print(f"ERROR: could not load inputs: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    try:
        if not isinstance(plan_raw, Mapping):
            raise BuildError("deck plan must be a JSON object")
        result = build(plan_raw, ctx, evidence, profile, plan_path, Path(args.out).resolve(),
                       base=args.base, footer_mode=args.footer_mode,
                       keep_template_slides=args.keep_template_slides,
                       cjk_font=args.cjk_font, allow_truncate=not args.strict_slide_limit)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "pptx": result["pptx_path"], "total_slides": result["total_slides"], "new_slides": result["new_slides"],
        "base_mode": result["base_mode"], "existing_slides": result["existing_slides"],
        "warnings": len(result["warnings"]), "warning_details": result["warnings"][:8],
        "build_report": result["build_report"], "slide_manifest": result["slide_manifest"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
