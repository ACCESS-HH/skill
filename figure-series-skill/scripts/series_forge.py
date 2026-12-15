#!/usr/bin/env python3
"""Series Forge — deterministic vector-first workflow for a series of scientific figures.

Goals:
  * preserve scientific content, labels, layout orientation and object/node counts;
  * lock palette, typography, stroke weights, backgrounds and object styles;
  * reuse provided assets and terminology;
  * produce editable SVG plus PNG previews (when a renderer is available);
  * emit reusable style/asset configurations and a contract-aware result.json.

The script never invents scientific content.  A vector edit is preferred when
the inputs are editable SVG.  The runtime's image-generation/editing tool is
used for genuinely new pictorial content (see references/image_model.md), and
its outputs can be supplied to `apply` as external figures for validation and
packaging.

Only the Python standard library is required; cairosvg/Chromium/Edge or other
local converters are optional PNG renderers.
"""
from __future__ import annotations

import argparse
import colorsys
import copy
import csv
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
VERSION = "1.1.0"
PLAN_SCHEMA = "figure-series-plan/1"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

# Presentation attributes that participate in SVG inheritance.
PRESENTATION_ATTRS = [
    "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "stroke-dasharray", "stroke-opacity", "fill-opacity", "font-family",
    "font-size", "font-weight", "font-style", "text-anchor", "visibility",
    "color", "marker-start", "marker-end", "opacity",
]
INHERITED_KEYS = {
    "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "stroke-dasharray", "stroke-opacity", "fill-opacity", "font-family",
    "font-size", "font-weight", "font-style", "text-anchor", "visibility",
    "color", "marker-start", "marker-end",
}
DEFAULT_STYLE = {
    "fill": "black", "stroke": "none", "stroke-width": "1",
    "fill-opacity": "1", "stroke-opacity": "1",
    "font-family": "DejaVu Sans", "font-size": "16", "font-weight": "normal",
    "font-style": "normal", "text-anchor": "start", "visibility": "visible",
    "color": "black",
}

CSS_COLORS = {
    "aliceblue": "#f0f8ff", "antiquewhite": "#faebd7", "aqua": "#00ffff",
    "aquamarine": "#7fffd4", "azure": "#f0ffff", "beige": "#f5f5dc",
    "bisque": "#ffe4c4", "black": "#000000", "blanchedalmond": "#ffebcd",
    "blue": "#0000ff", "blueviolet": "#8a2be2", "brown": "#a52a2a",
    "burlywood": "#deb887", "cadetblue": "#5f9ea0", "chartreuse": "#7fff00",
    "chocolate": "#d2691e", "coral": "#ff7f50", "cornflowerblue": "#6495ed",
    "cornsilk": "#fff8dc", "crimson": "#dc143c", "cyan": "#00ffff",
    "darkblue": "#00008b", "darkcyan": "#008b8b", "darkgoldenrod": "#b8860b",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "darkgreen": "#006400",
    "darkkhaki": "#bdb76b", "darkmagenta": "#8b008b", "darkolivegreen": "#556b2f",
    "darkorange": "#ff8c00", "darkorchid": "#9932cc", "darkred": "#8b0000",
    "darksalmon": "#e9967a", "darkseagreen": "#8fbc8f", "darkslateblue": "#483d8b",
    "darkslategray": "#2f4f4f", "darkslategrey": "#2f4f4f", "darkturquoise": "#00ced1",
    "darkviolet": "#9400d3", "deeppink": "#ff1493", "deepskyblue": "#00bfff",
    "dimgray": "#696969", "dimgrey": "#696969", "dodgerblue": "#1e90ff",
    "firebrick": "#b22222", "floralwhite": "#fffaf0", "forestgreen": "#228b22",
    "fuchsia": "#ff00ff", "gainsboro": "#dcdcdc", "ghostwhite": "#f8f8ff",
    "gold": "#ffd700", "goldenrod": "#daa520", "gray": "#808080",
    "grey": "#808080", "green": "#008000", "greenyellow": "#adff2f",
    "honeydew": "#f0fff0", "hotpink": "#ff69b4", "indianred": "#cd5c5c",
    "indigo": "#4b0082", "ivory": "#fffff0", "khaki": "#f0e68c",
    "lavender": "#e6e6fa", "lavenderblush": "#fff0f5", "lawngreen": "#7cfc00",
    "lemonchiffon": "#fffacd", "lightblue": "#add8e6", "lightcoral": "#f08080",
    "lightcyan": "#e0ffff", "lightgoldenrodyellow": "#fafad2", "lightgray": "#d3d3d3",
    "lightgrey": "#d3d3d3", "lightgreen": "#90ee90", "lightpink": "#ffb6c1",
    "lightsalmon": "#ffa07a", "lightseagreen": "#20b2aa", "lightskyblue": "#87cefa",
    "lightslategray": "#778899", "lightslategrey": "#778899", "lightsteelblue": "#b0c4de",
    "lightyellow": "#ffffe0", "lime": "#00ff00", "limegreen": "#32cd32",
    "linen": "#faf0e6", "magenta": "#ff00ff", "maroon": "#800000",
    "mediumaquamarine": "#66cdaa", "mediumblue": "#0000cd", "mediumorchid": "#ba55d3",
    "mediumpurple": "#9370db", "mediumseagreen": "#3cb371", "mediumslateblue": "#7b68ee",
    "mediumspringgreen": "#00fa9a", "mediumturquoise": "#48d1cc", "mediumvioletred": "#c71585",
    "midnightblue": "#191970", "mintcream": "#f5fffa", "mistyrose": "#ffe4e1",
    "moccasin": "#ffe4b5", "navajowhite": "#ffdead", "navy": "#000080",
    "oldlace": "#fdf5e6", "olive": "#808000", "olivedrab": "#6b8e23",
    "orange": "#ffa500", "orangered": "#ff4500", "orchid": "#da70d6",
    "palegoldenrod": "#eee8aa", "palegreen": "#98fb98", "paleturquoise": "#afeeee",
    "palevioletred": "#db7093", "papayawhip": "#ffefd5", "peachpuff": "#ffdab9",
    "peru": "#cd853f", "pink": "#ffc0cb", "plum": "#dda0dd",
    "powderblue": "#b0e0e6", "purple": "#800080", "rebeccapurple": "#663399",
    "red": "#ff0000", "rosybrown": "#bc8f8f", "royalblue": "#4169e1",
    "saddlebrown": "#8b4513", "salmon": "#fa8072", "sandybrown": "#f4a460",
    "seagreen": "#2e8b57", "seashell": "#fff5ee", "sienna": "#a0522d",
    "silver": "#c0c0c0", "skyblue": "#87ceeb", "slateblue": "#6a5acd",
    "slategray": "#708090", "slategrey": "#708090", "snow": "#fffafa",
    "springgreen": "#00ff7f", "steelblue": "#4682b4", "tan": "#d2b48c",
    "teal": "#008080", "thistle": "#d8bfd8", "tomato": "#ff6347",
    "turquoise": "#40e0d0", "violet": "#ee82ee", "wheat": "#f5deb3",
    "white": "#ffffff", "whitesmoke": "#f5f5f5", "yellow": "#ffff00",
    "yellowgreen": "#9acd32",
}


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def _now() -> str:
    import datetime as dt
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _jload(path: Path) -> Any:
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


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug(text: Any, fallback: str = "item") -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(text)).strip("._-")
    return s[:100] or fallback


def _resolve(value: Any, dirs: Sequence[Path]) -> Path | None:
    if value is None:
        return None
    p = Path(str(value)).expanduser()
    if p.is_absolute():
        return p.resolve()
    for base in dirs:
        if base is None:
            continue
        cand = Path(base) / p
        if cand.exists():
            return cand.resolve()
    if dirs:
        return (Path(dirs[0]) / p).resolve()
    return p.resolve()


def _local(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _norm_key(text: Any) -> str:
    s = str(text).strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    return s.strip("_")


def _esc(text: Any) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _num(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    m = re.search(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", str(value))
    return float(m.group(0)) if m else default


# ---------------------------------------------------------------------------
# Colors
# ---------------------------------------------------------------------------

def normalize_color(value: Any) -> str | None:
    """Return #rrggbb for a valid color; return None for none/url/unknown."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    low = s.lower()
    if low in {"none", "transparent", "currentcolor", "inherit", "initial"}:
        return None
    if low.startswith("url("):
        return None
    if s.startswith("#"):
        h = s[1:]
        if re.fullmatch(r"[0-9a-fA-F]{3}", h):
            h = "".join(c * 2 for c in h)
        elif re.fullmatch(r"[0-9a-fA-F]{4}", h):
            h = "".join(c * 2 for c in h[:3])
        elif re.fullmatch(r"[0-9a-fA-F]{6}", h):
            pass
        elif re.fullmatch(r"[0-9a-fA-F]{8}", h):
            h = h[:6]
        else:
            return None
        return "#" + h.lower()
    m = re.fullmatch(r"rgba?\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)(?:\s*,\s*([0-9.]+))?\s*\)", low)
    if m:
        vals = [max(0, min(255, int(round(float(m.group(i)))))) for i in (1, 2, 3)]
        return "#" + "".join(f"{v:02x}" for v in vals)
    m = re.fullmatch(
        r"hsla?\(\s*(-?[0-9.]+)(?:deg|rad|turn)?\s*[, ]\s*([0-9.]+)%\s*[, ]\s*([0-9.]+)%"
        r"(?:\s*[,/]\s*[0-9.]+%?)?\s*\)", low)
    if m:
        h = float(m.group(1))
        s = max(0.0, min(100.0, float(m.group(2)))) / 100.0
        l = max(0.0, min(100.0, float(m.group(3)))) / 100.0
        if "turn" in low:
            h *= 360.0
        elif "rad" in low:
            h = math.degrees(h)
        r, g, b = colorsys.hls_to_rgb((h % 360.0) / 360.0, l, s)
        return "#" + "".join(f"{max(0, min(255, int(round(c * 255)))):02x}" for c in (r, g, b))
    if low in CSS_COLORS:
        return CSS_COLORS[low]
    return None


def _rgb(color: str) -> tuple[int, int, int]:
    color = normalize_color(color) or "#000000"
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _nearest(color: str | None, palette: Sequence[str]) -> str | None:
    color = normalize_color(color)
    if color is None or not palette:
        return color
    r, g, b = _rgb(color)
    best = palette[0]
    bestd = 10**18
    for p in palette:
        pn = normalize_color(p)
        if pn is None:
            continue
        pr, pg, pb = _rgb(pn)
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d < bestd:
            bestd, best = d, pn
    return best


def _is_near_white(color: str | None, threshold: int = 8) -> bool:
    c = normalize_color(color)
    if not c:
        return False
    r, g, b = _rgb(c)
    return r >= 255 - threshold and g >= 255 - threshold and b >= 255 - threshold


# ---------------------------------------------------------------------------
# CSS / effective style analysis
# ---------------------------------------------------------------------------

def _decls(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(text).split(";"):
        if ":" not in part:
            continue
        key, val = part.split(":", 1)
        key = key.strip().lower()
        val = re.sub(r"\s*!important\s*$", "", val.strip(), flags=re.I)
        if key and val:
            out[key] = val
    return out


def _parse_css_rules(root: ET.Element) -> list[tuple[str, dict[str, str], int, int]]:
    rules: list[tuple[str, dict[str, str], int, int]] = []
    order = 0
    for el in root.iter():
        if _local(el.tag) != "style":
            continue
        css = "".join(el.itertext())
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            sels = m.group(1).strip()
            decls = _decls(m.group(2))
            for sel in sels.split(","):
                sel = sel.strip()
                if not sel or sel.startswith("@"):
                    continue
                spec = 0
                spec += 100 * len(re.findall(r"#[A-Za-z_][\w-]*", sel))
                spec += 10 * len(re.findall(r"\.[A-Za-z_][\w-]*", sel))
                spec += 1 if re.match(r"^[A-Za-z_][\w:-]*", sel) else 0
                rules.append((sel, decls, spec, order))
                order += 1
    rules.sort(key=lambda r: (r[2], r[3]))
    return rules


def _class_tokens(el: ET.Element) -> list[str]:
    return [c for c in re.split(r"\s+", el.get("class", "") or "") if c]


def _simple_selector(sel: str) -> tuple[str | None, str | None, set[str]] | None:
    sel = sel.strip()
    sel = re.sub(r"::?[A-Za-z-]+(?:\([^)]*\))?", "", sel)
    sel = re.sub(r"\[[^\]]*\]", "", sel)
    if not sel:
        return None
    # Use the right-most compound selector for descendant/child selectors.
    part = re.split(r"\s+|>|\+|~", sel)[-1]
    if not part:
        return None
    tag = None
    m = re.match(r"^(\*|[A-Za-z_][\w:-]*)", part)
    if m:
        tag = m.group(1).lower()
        if tag == "*":
            tag = None
    ids = re.findall(r"#([A-Za-z_][\w-]*)", part)
    classes = re.findall(r"\.([A-Za-z_][\w-]*)", part)
    if tag is None and not ids and not classes:
        return None
    return tag, (ids[0] if ids else None), set(classes)


def _selector_matches(el: ET.Element, parsed: tuple[str | None, str | None, set[str]]) -> bool:
    tag, ident, classes = parsed
    if tag and _local(el.tag).lower() != tag:
        return False
    if ident and el.get("id") != ident:
        return False
    if classes:
        have = set(_class_tokens(el))
        if not classes.issubset(have):
            return False
    return True


def _split_selector_list(sel: str) -> list[str]:
    """Split a CSS selector list at top-level commas."""
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    for ch in sel:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
        elif ch in "([":
            depth += 1
            buf.append(ch)
        elif ch in ")]":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf).strip())
    return [x for x in out if x]


def _split_selector_chain(sel: str) -> tuple[list[str], list[str]] | None:
    """Split one complex selector into compound selectors and combinators.

    Supports descendant (space) and child (>) combinators.  Selectors using
    sibling combinators are left to the simple/general fallback and skipped by
    the path matcher (rather than being applied to the wrong element).
    """
    compounds: list[str] = []
    combinators: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    pending_space = False

    def flush_compound() -> None:
        nonlocal buf
        part = "".join(buf).strip()
        if part:
            compounds.append(part)
        buf = []

    for ch in sel:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
            continue
        if ch in "([":
            depth += 1
            buf.append(ch)
            continue
        if ch in ")]":
            depth = max(0, depth - 1)
            buf.append(ch)
            continue
        if depth == 0 and ch in ">+~":
            flush_compound()
            if ch in "+~":
                return None
            if combinators and len(combinators) >= len(compounds):
                combinators[-1] = ch
            elif compounds:
                combinators.append(ch)
            pending_space = False
            continue
        if depth == 0 and ch.isspace():
            if buf:
                flush_compound()
                pending_space = True
            continue
        if pending_space and compounds and len(combinators) < len(compounds):
            combinators.append(" ")
        pending_space = False
        buf.append(ch)
    flush_compound()
    if len(combinators) >= len(compounds):
        combinators = combinators[:max(0, len(compounds) - 1)]
    if len(combinators) != max(0, len(compounds) - 1):
        return None
    return compounds, combinators


def _parse_compound_selector(part: str) -> dict[str, Any] | None:
    raw = part.strip()
    if not raw:
        return None
    # Preserve whether this is a root-like selector for custom-property lookup.
    is_root = ":root" in raw
    raw = re.sub(r"::?[A-Za-z-]+(?:\([^)]*\))?", "", raw)
    attrs: list[tuple[str, str | None, str | None]] = []
    def take_attr(m: re.Match[str]) -> str:
        body = m.group(1).strip()
        am = re.fullmatch(r"([A-Za-z_][\w:.-]*)\s*([~|^$*]?=)?\s*(?:(?:'([^']*)'|\"([^\"]*)\"|([^\s\]]+)))?", body)
        if am:
            name = am.group(1)
            op = am.group(2) or None
            val = am.group(3) if am.group(3) is not None else (am.group(4) if am.group(4) is not None else am.group(5))
            attrs.append((name, op, val))
        return ""
    raw = re.sub(r"\[([^\]]*)\]", take_attr, raw)
    raw = re.sub(r"\[[^\]]*\]", "", raw)
    tag = None
    m = re.match(r"^(\*|[A-Za-z_][\w:-]*)", raw)
    if m:
        tag = m.group(1).lower()
        raw = raw[m.end():]
    ids = re.findall(r"#([A-Za-z_][\w-]*)", raw)
    classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", raw))
    raw = re.sub(r"[#.][A-Za-z_][\w-]*", "", raw)
    remaining = raw.strip()
    # Unknown syntax (e.g. :not() content or namespace constructs) is ignored;
    # this is a display-consistency tool, not a browser CSS engine.
    if not tag and not ids and not classes and not attrs:
        return None
    return {"tag": tag, "ids": ids, "classes": classes, "attrs": attrs, "is_root": is_root}


def _attr_matches(el: ET.Element, name: str, op: str | None, val: str | None) -> bool:
    actual = el.get(name)
    if actual is None:
        return False
    if op is None:
        return True
    if val is None:
        return True
    if op == "=":
        return actual == val
    if op == "~=":
        return val in actual.split()
    if op == "^=":
        return actual.startswith(val)
    if op == "$=":
        return actual.endswith(val)
    if op == "*=":
        return val in actual
    if op == "|=":
        return actual == val or actual.startswith(val + "-")
    return False


def _compound_matches(el: ET.Element, comp: Mapping[str, Any]) -> bool:
    tag = comp.get("tag")
    if tag and tag != "*" and _local(el.tag).lower() != tag:
        return False
    for ident in comp.get("ids") or []:
        if el.get("id") != ident:
            return False
    have = set(_class_tokens(el))
    if not set(comp.get("classes") or []).issubset(have):
        return False
    for name, op, val in comp.get("attrs") or []:
        if not _attr_matches(el, name, op, val):
            return False
    return True


def _selector_path_matches(compounds: Sequence[Mapping[str, Any]], combinators: Sequence[str],
                           el: ET.Element, ancestors: Sequence[ET.Element]) -> bool:
    chain = list(ancestors) + [el]
    if not compounds:
        return False

    def rec(ci: int, pos: int) -> bool:
        if not _compound_matches(chain[pos], compounds[ci]):
            return False
        if ci == 0:
            return True
        comb = combinators[ci - 1] if ci - 1 < len(combinators) else " "
        if comb == ">":
            return pos > 0 and rec(ci - 1, pos - 1)
        # descendant combinator
        for k in range(pos - 1, -1, -1):
            if rec(ci - 1, k):
                return True
        return False

    return rec(len(compounds) - 1, len(chain) - 1)


def _parse_css_selector_list(sel: str) -> list[tuple[list[dict[str, Any]], list[str]]]:
    out: list[tuple[list[dict[str, Any]], list[str]]] = []
    for one in _split_selector_list(sel):
        split = _split_selector_chain(one)
        if split is None:
            continue
        raw_parts, combs = split
        comps = [_parse_compound_selector(p) for p in raw_parts]
        if any(c is None for c in comps):
            continue
        out.append(([c for c in comps if c is not None], combs))
    return out


def _resolve_css_var_value(value: Any, variables: Mapping[str, str], depth: int = 0) -> str:
    if not isinstance(value, str) or "var(" not in value or depth > 12:
        return str(value) if not isinstance(value, str) else value
    pat = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^()]*))?\)")

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name in variables:
            return _resolve_css_var_value(str(variables[name]), variables, depth + 1)
        fallback = m.group(2)
        return fallback.strip() if fallback is not None else m.group(0)

    return pat.sub(repl, value)


def _canvas_info(root: ET.Element) -> dict[str, Any]:
    vb = root.get("viewBox") or root.get("viewbox")
    view_box = None
    if vb:
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", vb)]
        if len(nums) == 4:
            view_box = nums
    w = _num(root.get("width"))
    h = _num(root.get("height"))
    if view_box:
        w = w if w is not None else view_box[2]
        h = h if h is not None else view_box[3]
    if w is None:
        w = 1200.0
    if h is None:
        h = 800.0
    return {"width": float(w), "height": float(h), "viewBox": view_box}


def _own_keys(el: ET.Element) -> list[str]:
    raw: list[str] = []
    for attr in ("data-object", "data-name", "data-asset", "id"):
        val = el.get(attr)
        if val:
            raw.append(val)
    for cls in _class_tokens(el):
        raw.append(cls)
    out = []
    generic = re.compile(r"^(?:layer|group|g|path|rect|circle|ellipse|line|polyline|polygon|text|tspan|svg|defs|style|shape|node|item|el)[_-]?\d*$", re.I)
    for item in raw:
        n = _norm_key(item)
        if not n or generic.match(n) or n in {"root", "background", "bg"}:
            continue
        out.append(n)
    return list(dict.fromkeys(out))


def analyze_svg(path: Path, include_records: bool = False) -> dict[str, Any]:
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as exc:
        return {"path": str(path), "error": f"{type(exc).__name__}: {exc}", "canvas": {"width": 1200, "height": 800, "viewBox": None}}
    canvas = _canvas_info(root)
    rules = _parse_css_rules(root)
    parsed_rules: list[tuple[list[dict[str, Any]], list[str], dict[str, str], int, int]] = []
    root_vars: dict[str, str] = {}
    for sel, decls, spec, order in rules:
        if ":root" in sel:
            for k, v in decls.items():
                if k.startswith("--"):
                    root_vars[k] = v
            continue
        for comps, combs in _parse_css_selector_list(sel):
            parsed_rules.append((comps, combs, decls, spec, order))
    records: list[dict[str, Any]] = []

    def walk(el: ET.Element, parent_style: Mapping[str, str], parent_keys: list[str], depth: int,
             ancestor_tags: list[str], ancestors: list[ET.Element], parent_vars: Mapping[str, str]) -> None:
        local: dict[str, str] = {}
        for attr in PRESENTATION_ATTRS:
            val = el.get(attr)
            if val is not None:
                local[attr.lower()] = val
        local_vars = dict(parent_vars)
        for comps, combs, decls, _spec, _order in parsed_rules:
            if _selector_path_matches(comps, combs, el, ancestors):
                for k, v in decls.items():
                    if k.startswith("--"):
                        local_vars[k] = v
                    else:
                        local[k] = v
        if el.get("style"):
            for k, v in _decls(el.get("style")).items():
                if k.startswith("--"):
                    local_vars[k] = v
                else:
                    local[k] = v
        # Resolve CSS var() references using inherited and element-owned custom
        # properties before inheritance/colour normalization.
        if any("var(" in str(v) for v in local.values()):
            local = {k: _resolve_css_var_value(v, local_vars) for k, v in local.items()}
        # Parent style is used for inheritance; only fill/stroke/font/visibility
        # and related properties are inherited by SVG.
        style = dict(parent_style)
        for k, v in local.items():
            if k in INHERITED_KEYS:
                if v.lower() == "inherit":
                    style[k] = parent_style.get(k, DEFAULT_STYLE.get(k, ""))
                else:
                    style[k] = v
            else:
                style[k] = v
        keys = parent_keys + _own_keys(el)
        rec = {
            "element": el, "tag": _local(el.tag), "style": style,
            "object_keys": list(dict.fromkeys(keys)), "depth": depth,
            "own_keys": _own_keys(el), "is_background": False,
            "ancestor_tags": list(ancestor_tags),
            "ancestors": list(ancestors),
        }
        records.append(rec)
        for child in list(el):
            walk(child, style, keys, depth + 1, ancestor_tags + [_local(el.tag)], ancestors + [el], local_vars)

    walk(root, DEFAULT_STYLE, [], 0, [], [], root_vars)
    canvas_w = canvas["width"]; canvas_h = canvas["height"]

    def _rect_geom(el: ET.Element) -> tuple[float | None, float | None, float | None, float | None]:
        return (_num(el.get("x"), 0.0), _num(el.get("y"), 0.0), _num(el.get("width")), _num(el.get("height")))

    bg_rec = None
    for rec in records:
        if rec["tag"] != "rect":
            continue
        el = rec["element"]
        x, y, w, h = _rect_geom(el)
        if w is None or h is None:
            continue
        if w >= canvas_w * 0.80 and h >= canvas_h * 0.80 and (x is None or x <= canvas_w * 0.1) and (y is None or y <= canvas_h * 0.1):
            fill = normalize_color(rec["style"].get("fill", "black"))
            if fill is not None:
                rec["is_background"] = True
                bg_rec = rec
                break
    background = normalize_color(bg_rec["style"].get("fill")) if bg_rec else None
    shape_tags = {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "use"}
    shape_colors: Counter = Counter()
    text_colors: Counter = Counter()
    font_families: Counter = Counter()
    font_sizes: Counter = Counter()
    font_weights: Counter = Counter()
    stroke_widths: Counter = Counter()
    texts: list[str] = []
    object_keys_set: set[str] = set()
    asset_refs: list[str] = []
    markers: list[dict[str, Any]] = []
    tag_counts: Counter = Counter()
    text_els = 0
    for rec in records:
        el = rec["element"]
        tag = rec["tag"]
        tag_counts[tag] += 1
        if tag == "marker":
            markers.append({k: el.get(k) for k in ("id", "markerWidth", "markerHeight", "refX", "refY", "orient", "markerUnits") if el.get(k) is not None})
        if rec.get("is_background"):
            continue
        if tag in shape_tags:
            for prop in ("fill", "stroke"):
                c = normalize_color(rec["style"].get(prop))
                if c is not None:
                    shape_colors[c] += 1
            sw = rec["style"].get("stroke-width")
            if sw is not None and rec["style"].get("stroke", "none").lower() != "none":
                try:
                    stroke_widths[round(float(re.sub(r"[^0-9.\-eE]", "", str(sw))), 4)] += 1
                except Exception:
                    pass
        if tag in {"text", "tspan"}:
            if tag == "text":
                text_els += 1
                texts.append("".join(el.itertext()))
            c = normalize_color(rec["style"].get("fill"))
            if c is not None:
                text_colors[c] += 1
            ff = rec["style"].get("font-family")
            if ff:
                font_families[str(ff)] += 1
            fs = rec["style"].get("font-size")
            if fs:
                try:
                    font_sizes[str(round(float(re.sub(r"[^0-9.\-eE]", "", str(fs))), 3))] += 1
                except Exception:
                    pass
            fw = rec["style"].get("font-weight")
            if fw:
                font_weights[str(fw)] += 1
        if tag in {"image", "use"}:
            href = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href")
            if href:
                asset_refs.append(str(href))
        object_keys_set.update(rec["object_keys"])
    out = {
        "path": str(path), "canvas": canvas, "viewBox": canvas.get("viewBox"),
        "background": background,
        "shape_colors": dict(shape_colors.most_common()),
        "text_colors": dict(text_colors.most_common()),
        "font_families": dict(font_families.most_common()),
        "font_sizes": dict(font_sizes.most_common()),
        "font_weights": dict(font_weights.most_common()),
        "stroke_widths": dict(stroke_widths.most_common()),
        "texts": texts, "text_count": text_els, "objects": sorted(object_keys_set),
        "asset_refs": list(dict.fromkeys(asset_refs)), "tag_counts": dict(tag_counts),
        "markers": markers, "element_count": len(records), "background_found": bg_rec is not None,
    }
    if include_records:
        out["records"] = records
        out["root"] = root
    return out


# ---------------------------------------------------------------------------
# Case discovery, style and plans
# ---------------------------------------------------------------------------

def _find_contract(case_data: Any) -> tuple[Mapping[str, Any] | None, str | None]:
    candidates: list[tuple[str, Any]] = []
    def walk(obj: Any, prefix: str = "") -> None:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                if str(k).split(".")[-1] == "output_contract":
                    candidates.append((path, v))
                walk(v, path)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, f"{prefix}[{i}]")
    walk(case_data)
    for path, val in candidates:
        if isinstance(val, Mapping):
            return val, path
        if isinstance(val, str):
            p = Path(val)
            if p.exists() and p.suffix.lower() == ".json":
                try:
                    loaded = _jload(p)
                    if isinstance(loaded, Mapping):
                        return loaded, f"{path} -> {p}"
                except Exception:
                    pass
    return None, None


def _contract_fields(contract: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(contract, Mapping):
        return names
    for key in ("required_fields", "result_fields", "top_level_fields", "fields", "required_keys", "required_json_keys"):
        val = contract.get(key)
        if isinstance(val, list):
            for x in val:
                if isinstance(x, Mapping):
                    nm = x.get("name") or x.get("field") or x.get("key")
                    if nm:
                        names.append(str(nm))
                elif x is not None:
                    names.append(str(x))
        elif isinstance(val, Mapping):
            names.extend(str(k) for k in val.keys())
    props = contract.get("properties")
    if isinstance(props, Mapping):
        names.extend(str(k) for k in props.keys())
    req = contract.get("required")
    if isinstance(req, list):
        names.extend(str(x) for x in req if isinstance(x, str))
    return list(dict.fromkeys(names))


def _contract_files(contract: Any) -> list[str]:
    names: list[str] = []
    if not isinstance(contract, Mapping):
        return names
    for key in ("required_files", "files", "output_files", "artifacts", "deliverables"):
        val = contract.get(key)
        if isinstance(val, list):
            for x in val:
                if isinstance(x, Mapping):
                    nm = x.get("path") or x.get("name") or x.get("file")
                    if nm:
                        names.append(str(nm))
                elif x is not None:
                    names.append(str(x))
        elif isinstance(val, Mapping):
            names.extend(str(k) for k in val.keys())
        elif isinstance(val, str):
            names.append(val)
    return list(dict.fromkeys(names))


def _find_case_id(case_data: Any, case_path: Path, manifest: Any) -> str:
    if isinstance(case_data, Mapping):
        for key in ("case_id", "id", "caseId"):
            if case_data.get(key) is not None:
                return str(case_data[key])
    if isinstance(manifest, Mapping) and manifest.get("case_id") is not None:
        return str(manifest["case_id"])
    if isinstance(case_data, Mapping) and "task" in case_data and isinstance(case_data["task"], str):
        m = re.search(r"(?:case[_ ]?id|案例)[：:\s]+([A-Za-z0-9_.-]+)", case_data["task"], re.I)
        if m:
            return m.group(1)
    return case_path.parent.name


def _apply_terms_text(text: str, mapping: Mapping[str, str]) -> str:
    out = str(text)
    for old, new in mapping.items():
        if old:
            out = out.replace(old, str(new))
    return out


def _read_terms(path: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    rows: list[dict[str, Any]] = []
    mapping: dict[str, str] = {}
    if not path or not Path(path).exists():
        return rows, mapping
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except Exception as exc:
        return [{"error": str(exc)}], mapping
    try:
        reader = csv.DictReader(raw.splitlines())
        headers = [str(h or "").strip() for h in (reader.fieldnames or [])]
        if headers:
            low = [h.lower() for h in headers]
            from_candidates = ("from", "source", "old", "incorrect", "wrong", "variant", "term", "before", "replace", "alias")
            to_candidates = ("to", "target", "new", "correct", "canonical", "replacement", "after", "corrected", "preferred", "use")
            fi = next((i for i, h in enumerate(low) if any(x == h or x in h for x in from_candidates)), None)
            ti = next((i for i, h in enumerate(low) if any(x == h or x in h for x in to_candidates)), None)
            for row in reader:
                vals = [str(row.get(h, "") or "").strip() for h in headers]
                rows.append({"fields": dict(zip(headers, vals))})
                if fi is not None and ti is not None and ti != fi and vals[fi] and vals[ti]:
                    mapping[vals[fi]] = vals[ti]
        if not headers:
            for row in csv.reader(raw.splitlines()):
                if len(row) >= 2 and row[0].strip() and row[1].strip():
                    mapping[row[0].strip()] = row[1].strip()
                    rows.append({"fields": {"from": row[0].strip(), "to": row[1].strip()}})
    except Exception as exc:
        rows.append({"error": str(exc)})
    return rows, mapping


_ASSET_IMAGE_SUFFIXES = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _looks_like_image_ref(value: Any) -> bool:
    """True for an existing-looking image path or filename (used for asset discovery)."""
    if not isinstance(value, str):
        return False
    s = value.strip()
    if not s or s.startswith(("data:", "http://", "https://", "#")):
        return False
    return Path(s).suffix.lower() in _ASSET_IMAGE_SUFFIXES


def _asset_path_value(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, Mapping):
        for key in ("path", "file", "asset", "svg", "image", "source", "filename", "src"):
            v = value.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _collect_asset_entries(raw: Any) -> tuple[dict[str, str], list[str]]:
    """Extract asset mappings from flexible ``assets_map.json`` shapes.

    Returns:
      entries: object/asset key -> asset filename/path/reference
      refs:    every image-looking reference found in the document (used to
               classify supporting SVGs even when a nonstandard entry layout
               hides the object key)
    """
    entries: dict[str, str] = {}
    refs: list[str] = []
    skip_keys = {"name", "description", "notes", "version", "schema_version", "case_id",
                 "figure", "series", "panel", "scope", "target_figure", "used_in"}

    def add_ref(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            refs.append(value.strip())

    def walk(obj: Any, context: tuple[str, ...] = ()) -> None:
        if isinstance(obj, Mapping):
            av = _asset_path_value(obj)
            object_key = obj.get("object") or obj.get("target") or obj.get("object_id") or obj.get("id")
            if av and object_key:
                entries.setdefault(_norm_key(object_key), av)
                add_ref(av)
                return
            if av and context:
                # Nested mapping whose key already names the object:
                # {"sample_tube": {"path": "..."}} is handled by the parent
                # loop; this branch catches deeper per-figure nesting.
                entries.setdefault(_norm_key(context[-1]), av)
                add_ref(av)
                return
            for k, v in obj.items():
                skey = _norm_key(k)
                if isinstance(v, str):
                    if skey not in skip_keys:
                        entries.setdefault(skey, v.strip())
                    add_ref(v)
                elif isinstance(v, Mapping):
                    child_av = _asset_path_value(v)
                    if child_av and not any(isinstance(x, (Mapping, list, tuple)) for x in v.values()):
                        entries.setdefault(skey, child_av)
                        add_ref(child_av)
                    else:
                        walk(v, context + (str(k),))
                elif isinstance(v, (list, tuple)):
                    walk(v, context + (str(k),))
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                if isinstance(item, Mapping):
                    av = _asset_path_value(item)
                    object_key = item.get("object") or item.get("target") or item.get("object_id") or item.get("id")
                    if av and object_key:
                        entries.setdefault(_norm_key(object_key), av)
                        add_ref(av)
                    else:
                        walk(item, context)
                elif isinstance(item, str):
                    add_ref(item)

    walk(raw)
    # Keep refs unique in discovery order.
    refs = list(dict.fromkeys(refs))
    return entries, refs


def discover(case_path: Path) -> dict[str, Any]:
    case_path = Path(case_path).resolve()
    case_dir = case_path.parent
    case_data = _jload(case_path) if case_path.exists() and case_path.suffix.lower() == ".json" else {}
    files = sorted(p for p in case_dir.rglob("*") if p.is_file())
    # Exclude hidden/git-output, but include all user inputs under /input.
    files = [p for p in files if not any(part in {".git", "__pycache__"} for part in p.parts)]
    manifest: Any = None
    manifest_path = None
    for p in files:
        if p.name.lower() == "input_manifest.json":
            try:
                manifest = _jload(p)
                manifest_path = p
            except Exception:
                manifest = None
    style_candidates = [p for p in files if p.name.lower() == "style.json"]
    if not style_candidates:
        style_candidates = [p for p in files if "style" in p.name.lower() and p.suffix.lower() == ".json"]
    style_candidates.sort(key=lambda p: (len(p.parts), p.as_posix()))
    style_path = style_candidates[0] if style_candidates else None
    style_raw = None
    if style_path:
        try:
            style_raw = _jload(style_path)
        except Exception:
            style_raw = {"_read_error": style_path.read_text(encoding="utf-8", errors="replace")[:2000]}
    assets_map_path = next((p for p in files if p.name.lower() in {"assets_map.json", "asset_map.json", "assets.json", "assetmap.json"}), None)
    if assets_map_path is None:
        assets_map_path = next((p for p in files if ("asset" in p.name.lower() and p.suffix.lower() == ".json")), None)
    assets_raw = None
    if assets_map_path:
        try:
            assets_raw = _jload(assets_map_path)
        except Exception:
            assets_raw = None
    terms_path = next((p for p in files if p.name.lower() in {"terms.csv", "term_map.csv", "terms_map.csv"}), None)
    if terms_path is None:
        terms_path = next((p for p in files if "term" in p.name.lower() and p.suffix.lower() == ".csv"), None)
    terms_rows, terms_map = _read_terms(terms_path) if terms_path else ([], {})
    # Assets map: accept flat maps, lists of entries, and nested per-figure maps.
    asset_map, asset_entry_refs = _collect_asset_entries(assets_raw) if assets_raw is not None else ({}, [])
    # Resolve asset files relative to assets-map directory then case dir.
    asset_paths: dict[str, Path | None] = {}
    asset_base_dirs = [assets_map_path.parent if assets_map_path else case_dir, case_dir]
    asset_file_candidates: set[Path] = set()
    for k, v in asset_map.items():
        p = _resolve(v, asset_base_dirs)
        if p is not None and not p.exists():
            # Match by basename/stem among files.
            stem = Path(v).stem.lower()
            match = next((f for f in files if f.stem.lower() == stem and f.suffix.lower() in _ASSET_IMAGE_SUFFIXES), None)
            if match is not None:
                p = match.resolve()
        if p is not None and p.exists() and p.suffix.lower() in _ASSET_IMAGE_SUFFIXES:
            asset_paths[k] = p
            asset_file_candidates.add(p.resolve())
        else:
            asset_paths[k] = None
    # Every image reference in assets_map also contributes to asset classification,
    # even when the document uses an unfamiliar entry shape.
    for ref in asset_entry_refs:
        p = _resolve(ref, asset_base_dirs)
        if p is not None and not p.exists():
            stem = Path(ref).stem.lower()
            match = next((f for f in files if f.stem.lower() == stem and f.suffix.lower() in _ASSET_IMAGE_SUFFIXES), None)
            if match is not None:
                p = match.resolve()
        if p is not None and p.exists() and p.suffix.lower() in _ASSET_IMAGE_SUFFIXES:
            asset_file_candidates.add(p.resolve())
    # Drop metadata-like/unresolved entries so they cannot masquerade as objects.
    asset_map = {k: v for k, v in asset_map.items() if k in asset_paths and asset_paths[k] is not None}
    asset_files = sorted({p for p in asset_paths.values() if p is not None})
    # Also discover images under an assets directory.
    extra_assets = [p for p in files if p.suffix.lower() in _ASSET_IMAGE_SUFFIXES
                    and ("/assets/" in p.as_posix().lower() or p.parent.name.lower() == "assets")]
    all_assets = set(asset_files + extra_assets + sorted(asset_file_candidates))
    svg_files = [p for p in files if p.suffix.lower() == ".svg"]
    candidates = [p for p in svg_files if p.resolve() not in {a.resolve() for a in all_assets}]
    # Series naming is the strongest signal.  Do NOT treat every SVG in a
    # directory named "series" as a series member: official inputs can place
    # object assets (sample_tube.svg etc.) beside the series files.
    series_like = [p for p in candidates if "series" in p.stem.lower()]
    series_method = "series_stems" if series_like else "input_candidates"
    if series_like:
        series_candidates = series_like
        # If an assets_map exists, SVGs beside those series files that are not
        # series-like are supporting object assets, not extra series figures.
        if assets_map_path is not None:
            series_parents = {p.parent for p in series_like}
            for p in candidates:
                if p not in series_like and p.parent in series_parents:
                    all_assets.add(p.resolve())
                    asset_file_candidates.add(p.resolve())
                    if p not in asset_files:
                        asset_files.append(p)
        # Manifest entries are authoritative input names; include any SVG series
        # named in the manifest that is not an asset, while keeping asset files
        # out of the figure list.
        series_members = set(series_like)
        if isinstance(manifest, Mapping):
            for rel in manifest.get("files") or []:
                if isinstance(rel, str):
                    p = _resolve(rel, [case_dir, manifest_path.parent if manifest_path else case_dir])
                    if (p and p.exists() and p.suffix.lower() == ".svg"
                            and p.resolve() not in {a.resolve() for a in all_assets}
                            and p not in series_members
                            and "series" in p.stem.lower()):
                        series_members.add(p)
        series_candidates = sorted(series_members)
    else:
        series_candidates = candidates
        series_method = "manifest_or_all_svgs"
    series_paths = sorted(set(series_candidates))
    # Input manifest files can name the case inputs.
    manifest_series = []
    if isinstance(manifest, Mapping):
        for rel in manifest.get("files") or []:
            if isinstance(rel, str):
                p = _resolve(rel, [case_dir, manifest_path.parent if manifest_path else case_dir])
                if p and p.exists() and p.suffix.lower() == ".svg" and p.resolve() not in {a.resolve() for a in all_assets}:
                    manifest_series.append(p)
    for p in manifest_series:
        if series_method != "series_stems" and p not in series_paths:
            series_paths.append(p)
    series_paths = sorted(set(series_paths), key=lambda p: p.as_posix())
    excluded_svgs = sorted(p.as_posix() for p in svg_files if p.resolve() not in {s.resolve() for s in series_paths})
    all_assets = sorted(all_assets)
    series_detection = {
        "method": series_method,
        "asset_files": [p.as_posix() for p in all_assets],
        "excluded_svgs": excluded_svgs,
    }
    contract, contract_source = _find_contract(case_data)
    task_md = case_dir / "task.md"
    task_text = ""
    if task_md.exists():
        try:
            task_text = task_md.read_text(encoding="utf-8-sig")
        except Exception:
            task_text = ""
    if not task_text and isinstance(case_data, Mapping):
        task_text = str(case_data.get("task") or "")
    resources_text = ""
    for p in files:
        if p.name.lower() == "resources.yaml":
            try:
                resources_text = p.read_text(encoding="utf-8-sig")
            except Exception:
                resources_text = ""
    return {
        "case_path": case_path, "case_dir": case_dir, "case_data": case_data,
        "case_id": _find_case_id(case_data, case_path, manifest),
        "manifest": manifest, "manifest_path": manifest_path,
        "files": files, "style_path": style_path, "style_raw": style_raw,
        "phase_style_candidates": style_candidates,
        "assets_map_path": assets_map_path, "assets_raw": assets_raw,
        "asset_map_raw": asset_map, "asset_paths": asset_paths,
        "asset_files": all_assets, "asset_map": {k: (str(p) if p else v) for k, (v, p) in
                                                  [(k, (asset_map.get(k), asset_paths.get(k))) for k in asset_map]},
        "terms_path": terms_path, "terms_rows": terms_rows, "terms_map": terms_map,
        "contract": contract, "contract_source": contract_source,
        "series_paths": series_paths, "task_text": task_text,
        "series_detection": series_detection,
        "resources_text": resources_text,
    }


def _style_tokens(raw: Any) -> dict[str, Any]:
    """Extract style tokens from a loose style JSON without requiring a schema."""
    out: dict[str, Any] = {}
    if not isinstance(raw, Mapping):
        if isinstance(raw, str):
            for c in re.findall(r"#[0-9a-fA-F]{3,8}\b", raw):
                n = normalize_color(c)
                if n:
                    out.setdefault("palette", []).append(n)
            m = re.search(r"font-family\s*:\s*([^;\n]+)", raw, re.I)
            if m:
                out["font_family"] = m.group(1).strip().strip("'\"")
        return out

    def walk(obj: Any, prefix: str = "") -> Iterable[tuple[str, Any]]:
        if isinstance(obj, Mapping):
            for k, v in obj.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                yield path, v
                yield from walk(v, path)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                path = f"{prefix}[{i}]" if prefix else f"[{i}]"
                yield path, v
                yield from walk(v, path)

    flat = list(walk(raw))
    palette: list[str] = []
    named: dict[str, str] = {}
    role_colors: dict[str, str] = {}
    # Explicit palette-like top-level keys.
    for p, v in flat:
        key = re.split(r"[.\[]", p)[-1].split("[", 1)[0].lower()
        parent_key = p.split(".")[-2].lower() if "." in p else ""
        if parent_key in {"palette", "colors", "colours", "color_palette", "colour_palette", "color_scheme"} or key in {"colors", "colours", "palette", "color_palette", "colour_palette", "color_scheme"}:
            if isinstance(v, str):
                c = normalize_color(v)
                if c:
                    palette.append(c)
            elif isinstance(v, Mapping):
                for kk, vv in v.items():
                    if isinstance(vv, str):
                        c = normalize_color(vv)
                        if c:
                            named[_norm_key(kk)] = c
                            palette.append(c)
    # All colors as fallback.
    if not palette:
        for p, v in flat:
            if isinstance(v, str):
                c = normalize_color(v)
                if c:
                    palette.append(c)
    # Role colors and typography.
    for p, v in flat:
        low = p.lower()
        key = re.split(r"[.\[]", p)[-1].split("[", 1)[0].lower()
        if isinstance(v, str):
            c = normalize_color(v)
            if c:
                if "background" in low or key in {"bg", "backdrop"}:
                    out.setdefault("background", c)
                elif key in {"text", "text_color", "foreground", "ink", "label_color", "font_color"} or "text_color" in low or "foreground" in low or (("text" in low or "label" in low or "font" in low) and ("color" in low or "fill" in low) and "background" not in low):
                    out.setdefault("text_color", c)
                elif "connector" in low or "arrow" in low or "edge" in low:
                    if "color" in low or "colour" in low:
                        out.setdefault("connector_color", c)
                elif key in {"primary", "secondary", "accent", "muted", "neutral", "success", "warning", "danger"}:
                    role_colors.setdefault(key, c)
            if "font" in low:
                if "size" in low or key in {"size", "font_size", "fontsize"}:
                    n = _num(v)
                    if n is not None:
                        out.setdefault("font_size", n)
                elif "family" in low or key in {"family", "font_family", "fontfamily"} or key == "font":
                    if not re.match(r"^https?://", v):
                        out.setdefault("font_family", v)
                elif "weight" in low:
                    out.setdefault("font_weight", v)
            if ("stroke" in low or "line" in low or "border" in low) and ("width" in low or "weight" in low):
                n = _num(v)
                if n is not None:
                    if "connector" in low or "arrow" in low or "edge" in low:
                        out.setdefault("connector_width", n)
                    else:
                        out.setdefault("stroke_width", n)
            if "rounded" in low or "corner_radius" in low or "border_radius" in low:
                n = _num(v)
                if n is not None:
                    out.setdefault("corner_radius", n)
        if isinstance(v, Mapping):
            for sub_key in ("width", "height"):
                if sub_key in v and ("canvas" in low or "artboard" in low or "figure" in low or "page" in low or not low):
                    n = _num(v.get(sub_key))
                    if n is not None:
                        out.setdefault("canvas_" + sub_key, n)
            if ("font" in low or key == "typography") and isinstance(v, Mapping):
                for kk, vv in v.items():
                    lk = str(kk).lower()
                    if "family" in lk or lk in {"name", "face", "typeface"}:
                        out.setdefault("font_family", str(vv))
                    elif "size" in lk:
                        n = _num(vv)
                        if n is not None:
                            out.setdefault("font_size", n)
                    elif "weight" in lk:
                        out.setdefault("font_weight", str(vv))
    # Nested text sizes for titles/captions.
    for p, v in flat:
        low = p.lower()
        if "title" in low and "size" in low:
            n = _num(v)
            if n is not None:
                out.setdefault("title_font_size", n)
        if ("caption" in low or "label" in low) and "size" in low:
            n = _num(v)
            if n is not None:
                out.setdefault("label_font_size", n)
        if "stroke" in low and "width" in low and "connector" not in low:
            n = _num(v)
            if n is not None:
                out.setdefault("stroke_width", n)
        # Numeric typography/connector values are common in style JSON; the
        # string branch above intentionally only handles textual values.
        if "font" in low and "size" in low and not any(x in low for x in ("title", "heading", "subtitle", "label", "caption")):
            n = _num(v)
            if n is not None:
                out.setdefault("font_size", n)
        if ("connector" in low or "arrow" in low or "edge" in low) and ("width" in low or "weight" in low):
            n = _num(v)
            if n is not None:
                out.setdefault("connector_width", n)
        if ("stroke" in low or "line" in low) and "width" in low and "font" not in low and "connector" not in low and "arrow" not in low and "edge" not in low:
            n = _num(v)
            if n is not None:
                out.setdefault("stroke_width", n)
        if ("connector" in low or "arrow" in low or "edge" in low or "line" in low) and "dash" in low:
            if isinstance(v, str) and v.strip():
                out.setdefault("connector_dasharray", v.strip())
            elif isinstance(v, (list, tuple)):
                out.setdefault("connector_dasharray", " ".join(str(x) for x in v))
        if ("connector" in low or "arrow" in low or "edge" in low or "line" in low) and ("linecap" in low or "line_cap" in low):
            if isinstance(v, str) and v.strip():
                out.setdefault("connector_linecap", v.strip())
        if ("connector" in low or "arrow" in low or "edge" in low or "line" in low) and ("linejoin" in low or "line_join" in low):
            if isinstance(v, str) and v.strip():
                out.setdefault("connector_linejoin", v.strip())
        if "title" in low and "weight" in low and isinstance(v, str):
            out.setdefault("title_font_weight", v.strip())
    # Object/component style mapping.
    object_styles: dict[str, Any] = {}
    for p, v in flat:
        if not isinstance(v, Mapping):
            continue
        last = re.split(r"[.\[]", p)[-1].split("[", 1)[0].lower()
        if last in {"objects", "object_styles", "asset_styles", "components", "icons", "assets", "objects_styles"}:
            for k, vv in v.items():
                if isinstance(vv, str):
                    c = normalize_color(vv)
                    if c:
                        object_styles[_norm_key(k)] = {"fill": c}
                elif isinstance(vv, Mapping):
                    st = {}
                    for kk in ("fill", "stroke", "stroke_width", "font_family", "font_size", "opacity"):
                        if kk in vv and isinstance(vv[kk], (str, int, float)):
                            st[kk] = vv[kk]
                    if st:
                        object_styles[_norm_key(k)] = st
    if palette:
        # Preserve order, remove duplicates.
        palette = list(dict.fromkeys(palette))
        out["palette"] = palette
    if named:
        out["palette_named"] = named
    if role_colors:
        out["role_colors"] = role_colors
    if object_styles:
        out["object_styles"] = object_styles
    return out


def _reference_connector_tokens(ref: Mapping[str, Any] | None) -> dict[str, Any]:
    if not ref or not ref.get("records"):
        return {}
    dash: Counter = Counter(); caps: Counter = Counter(); joins: Counter = Counter()
    for rec in ref.get("records", []):
        if not _is_connector(rec):
            continue
        st = rec.get("style", {})
        dash[str(st.get("stroke-dasharray") or "none").strip().lower()] += 1
        caps[str(st.get("stroke-linecap") or "butt").strip().lower()] += 1
        joins[str(st.get("stroke-linejoin") or "miter").strip().lower()] += 1
    out: dict[str, Any] = {}
    if dash:
        out["connector_dasharray"] = dash.most_common(1)[0][0]
    if caps:
        out["connector_linecap"] = caps.most_common(1)[0][0]
    if joins:
        out["connector_linejoin"] = joins.most_common(1)[0][0]
    return out


def _reference_marker_tokens(ref: Mapping[str, Any] | None) -> dict[str, Any]:
    if not ref:
        return {}
    markers = ref.get("markers") or []
    if not markers:
        return {}
    out: dict[str, Any] = {}
    for src, dst in (("markerWidth", "width"), ("markerHeight", "height"), ("refX", "refX"), ("refY", "refY")):
        vals = Counter(str(m.get(src)) for m in markers if m.get(src) is not None)
        if vals:
            out[dst] = vals.most_common(1)[0][0]
    return out


def build_style_lock(style_raw: Any, reference_analysis: Mapping[str, Any] | None,
                     overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    tokens = _style_tokens(style_raw or {})
    ref = reference_analysis or {}
    if not tokens.get("palette"):
        colors = list((ref.get("shape_colors") or {}).keys())
        colors = [c for c in colors if not _is_near_white(c, 4)]
        if colors:
            tokens["palette"] = colors[:8]
    if not tokens.get("font_family"):
        fam = list((ref.get("font_families") or {}).keys())
        if fam:
            tokens["font_family"] = fam[0]
    if tokens.get("font_size") is None:
        sizes = list((ref.get("font_sizes") or {}).keys())
        if sizes:
            try:
                tokens["font_size"] = float(sizes[0])
            except Exception:
                pass
    if not tokens.get("background"):
        tokens["background"] = ref.get("background") or "#ffffff"
    if not tokens.get("text_color"):
        colors = list((ref.get("text_colors") or {}).keys())
        tokens["text_color"] = colors[0] if colors else "#222222"
    if tokens.get("stroke_width") is None:
        widths = list((ref.get("stroke_widths") or {}).keys())
        if widths:
            try:
                tokens["stroke_width"] = float(widths[0])
            except Exception:
                pass
    if tokens.get("connector_width") is None and tokens.get("stroke_width") is not None:
        tokens["connector_width"] = tokens["stroke_width"]
    if not tokens.get("connector_color"):
        tokens["connector_color"] = tokens.get("text_color") or "#444444"
    ref_conn = _reference_connector_tokens(ref)
    for k, v in ref_conn.items():
        tokens.setdefault(k, v)
    ref_marker = _reference_marker_tokens(ref)
    if not tokens.get("title_font_weight") and ref.get("records"):
        wcount: Counter = Counter()
        for rec in ref.get("records", []):
            if rec.get("tag") not in {"text", "tspan"}:
                continue
            keys = " ".join(rec.get("object_keys") or [])
            if re.search(r"(title|heading|header|figtitle)", keys):
                fw = rec.get("style", {}).get("font-weight")
                if fw:
                    wcount[str(fw)] += 1
        if wcount:
            tokens["title_font_weight"] = wcount.most_common(1)[0][0]
    if not tokens.get("font_weight"):
        weights = list((ref.get("font_weights") or {}).keys())
        if weights:
            tokens["font_weight"] = weights[0]
    canvas = {}
    if ref.get("canvas"):
        canvas = ref["canvas"]
    if tokens.get("canvas_width") is not None:
        canvas["width"] = tokens.pop("canvas_width")
    if tokens.get("canvas_height") is not None:
        canvas["height"] = tokens.pop("canvas_height")
    # merge explicit plan overrides (style_overrides)
    if isinstance(overrides, Mapping):
        for k, v in overrides.items():
            if k in {"palette", "background", "text_color", "font_family", "font_size", "font_weight",
                     "stroke_width", "connector_color", "connector_width", "title_font_size",
                     "label_font_size", "object_styles", "role_colors", "palette_named",
                     "title_font_weight", "connector_dasharray", "connector_linecap",
                     "connector_linejoin", "marker"}:
                tokens[k] = v
            elif k in {"canvas"} and isinstance(v, Mapping):
                canvas.update(v)
    palette = [c for c in (tokens.get("palette") or []) if normalize_color(c)]
    tokens["palette"] = list(dict.fromkeys(palette))
    if not tokens.get("font_family"):
        tokens["font_family"] = "DejaVu Sans"
    if tokens.get("font_size") is None:
        tokens["font_size"] = 16
    if not tokens.get("text_color"):
        tokens["text_color"] = "#222222"
    if not tokens.get("background"):
        tokens["background"] = "#ffffff"
    marker = dict(ref_marker)
    if isinstance(tokens.get("marker"), Mapping):
        marker.update(tokens["marker"])
    bg_norm = normalize_color(tokens.get("background")) or "#ffffff"
    text_norm = normalize_color(tokens.get("text_color")) or "#222222"
    shape_palette = [c for c in (tokens.get("palette") or []) if c not in {bg_norm}]
    if not shape_palette:
        shape_palette = list(tokens.get("palette") or [])
    lock = {
        "schema_version": "figure-series-style/1",
        "generated_at": _now(),
        "sources": {"style_path": None, "reference_svg": (ref.get("path") if ref else None)},
        "raw_style": style_raw,
        "palette": tokens.get("palette") or [],
        "shape_palette": shape_palette,
        "palette_named": tokens.get("palette_named") or {},
        "role_colors": tokens.get("role_colors") or {},
        "background": normalize_color(tokens.get("background")) or "#ffffff",
        "text_color": normalize_color(tokens.get("text_color")) or "#222222",
        "font_family": str(tokens.get("font_family") or "DejaVu Sans"),
        "font_size": tokens.get("font_size") or 16,
        "font_weight": tokens.get("font_weight"),
        "title_font_size": tokens.get("title_font_size"),
        "title_font_weight": tokens.get("title_font_weight"),
        "label_font_size": tokens.get("label_font_size"),
        "stroke_width": tokens.get("stroke_width"),
        "connector_width": tokens.get("connector_width"),
        "connector_color": normalize_color(tokens.get("connector_color")) or normalize_color(tokens.get("text_color")) or "#444444",
        "connector_dasharray": tokens.get("connector_dasharray"),
        "connector_linecap": tokens.get("connector_linecap"),
        "connector_linejoin": tokens.get("connector_linejoin"),
        "marker": marker,
        "object_styles": tokens.get("object_styles") or {},
        "canvas": canvas,
        "notes": tokens.get("notes"),
    }
    lock["image_model_prompt"] = _style_prompt(lock)
    return lock


def _style_prompt(lock: Mapping[str, Any]) -> str:
    pal = ", ".join(lock.get("palette") or []) or "use the source palette"
    return (
        "Consistent scientific figure series style. Use one shared visual system across every figure: "
        f"flat/clean vector illustration, canvas aspect {lock.get('canvas', {}).get('viewBox') or 'the source figures'}, "
        f"background {lock.get('background')}, palette {pal}; "
        f"text font family {lock.get('font_family')} at size {lock.get('font_size')}, text color {lock.get('text_color')}; "
        f"consistent stroke width {lock.get('stroke_width')} and connector width {lock.get('connector_width')}; "
        "same icon/object rendering, same arrow/line style, same label treatment, same spacing and margins. "
        "Preserve the exact scientific content, labels, layout orientation, object/node counts and relationships. "
        "Do not add, remove, rename or reinterpret objects or labels; do not invent text; keep every label legible; "
        "use only the provided assets and the locked palette."
    )


# ---------------------------------------------------------------------------
# Restyling SVG
# ---------------------------------------------------------------------------

def _parse_style_attr(value: str | None) -> dict[str, str]:
    return _decls(value or "")


def _set_inline(el: ET.Element, updates: Mapping[str, Any]) -> None:
    if not updates:
        return
    style = _parse_style_attr(el.get("style"))
    for k, v in updates.items():
        if v is None:
            continue
        style[str(k).lower()] = str(v)
    el.set("style", "; ".join(f"{k}:{v}" for k, v in style.items()))


def _set_attr(el: ET.Element, updates: Mapping[str, Any]) -> None:
    for k, v in updates.items():
        if v is None:
            continue
        el.set(str(k), str(v))


# ---------------------------------------------------------------------------
# Reusable SVG assets: bounding boxes, inline nesting, composition
# ---------------------------------------------------------------------------

_SHAPE_TAGS = {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path"}
_GRAPHIC_TAGS = _SHAPE_TAGS | {"image", "use"}
_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(m1: tuple[float, ...], m2: tuple[float, ...]) -> tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def _parse_transform(value: str | None) -> tuple[float, ...]:
    m = _IDENTITY
    if not value:
        return m
    for name, args in re.findall(r"([A-Za-z]+)\s*\(([^)]*)\)", value):
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", args)]
        t = _IDENTITY
        nm = name.lower()
        if nm == "translate" and nums:
            t = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif nm == "scale" and nums:
            t = (nums[0], 0.0, 0.0, nums[1] if len(nums) > 1 else nums[0], 0.0, 0.0)
        elif nm == "rotate" and nums:
            ang = math.radians(nums[0]); ca, sa = math.cos(ang), math.sin(ang)
            t = (ca, sa, -sa, ca, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                t = _mat_mul(_mat_mul((1, 0, 0, 1, cx, cy), t), (1, 0, 0, 1, -cx, -cy))
        elif nm == "matrix" and len(nums) >= 6:
            t = tuple(nums[:6])
        elif nm == "skewx" and nums:
            t = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
        elif nm == "skewy" and nums:
            t = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        m = _mat_mul(m, t)
    return m


def _pt(m: tuple[float, ...], x: float, y: float) -> tuple[float, float]:
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _union_bbox(a: tuple[float, float, float, float] | None, b: tuple[float, float, float, float] | None) -> tuple[float, float, float, float] | None:
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _transform_bbox(bbox: tuple[float, float, float, float] | None, m: tuple[float, ...]) -> tuple[float, float, float, float] | None:
    if bbox is None:
        return None
    x0, y0, x1, y1 = bbox
    pts = [_pt(m, x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def _path_bbox(d: str) -> tuple[float, float, float, float] | None:
    toks = re.findall(r"[A-Za-z]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", d or "")
    i = 0
    cmd = ""
    x = y = 0.0
    sx = sy = 0.0
    pts: list[tuple[float, float]] = []
    arity = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
    prev = ""
    def take(n: int) -> list[float] | None:
        nonlocal i
        if i + n > len(toks):
            return None
        vals = []
        for j in range(n):
            if re.fullmatch(r"[A-Za-z]", toks[i + j]):
                return None
            vals.append(float(toks[i + j]))
        i += n
        return vals
    while i < len(toks):
        if re.fullmatch(r"[A-Za-z]", toks[i]):
            cmd = toks[i]
            i += 1
            if cmd.upper() not in arity:
                break
        up = cmd.upper()
        rel = cmd.islower()
        if up == "Z":
            x, y = sx, sy
            pts.append((x, y))
            prev = "Z"
            continue
        n = arity[up]
        vals = take(n)
        if vals is None:
            break
        if up == "M":
            nx, ny = vals[0], vals[1]
            if rel:
                nx += x; ny += y
            x, y = nx, ny; sx, sy = x, y
            pts.append((x, y))
            cmd = "l" if rel else "L"
        elif up == "L":
            nx, ny = vals[0], vals[1]
            if rel:
                nx += x; ny += y
            x, y = nx, ny
            pts.append((x, y))
        elif up == "H":
            x = vals[0] + (x if rel else 0.0)
            pts.append((x, y))
        elif up == "V":
            y = vals[0] + (y if rel else 0.0)
            pts.append((x, y))
        elif up == "C":
            c1 = (vals[0] + (x if rel else 0.0), vals[1] + (y if rel else 0.0))
            c2 = (vals[2] + (x if rel else 0.0), vals[3] + (y if rel else 0.0))
            nx, ny = vals[4] + (x if rel else 0.0), vals[5] + (y if rel else 0.0)
            pts.extend([c1, c2, (nx, ny)])
            x, y = nx, ny
        elif up == "S":
            c2 = (vals[0] + (x if rel else 0.0), vals[1] + (y if rel else 0.0))
            nx, ny = vals[2] + (x if rel else 0.0), vals[3] + (y if rel else 0.0)
            pts.extend([c2, (nx, ny)]); x, y = nx, ny
        elif up == "Q":
            c1 = (vals[0] + (x if rel else 0.0), vals[1] + (y if rel else 0.0))
            nx, ny = vals[2] + (x if rel else 0.0), vals[3] + (y if rel else 0.0)
            pts.extend([c1, (nx, ny)]); x, y = nx, ny
        elif up == "T":
            nx, ny = vals[0] + (x if rel else 0.0), vals[1] + (y if rel else 0.0)
            pts.append((nx, ny)); x, y = nx, ny
        elif up == "A":
            nx, ny = vals[5] + (x if rel else 0.0), vals[6] + (y if rel else 0.0)
            rx, ry = abs(vals[0]), abs(vals[1])
            pts.extend([(x - rx, y - ry), (x + rx, y + ry), (nx - rx, ny - ry), (nx + rx, ny + ry), (nx, ny)])
            x, y = nx, ny
        prev = up
    if not pts:
        return None
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _shape_local_bbox(el: ET.Element) -> tuple[float, float, float, float] | None:
    tag = _local(el.tag)
    if tag == "rect":
        x = _num(el.get("x"), 0.0) or 0.0; y = _num(el.get("y"), 0.0) or 0.0
        w = _num(el.get("width")) or 0.0; h = _num(el.get("height")) or 0.0
        return (x, y, x + w, y + h) if w > 0 and h > 0 else None
    if tag == "circle":
        cx = _num(el.get("cx"), 0.0) or 0.0; cy = _num(el.get("cy"), 0.0) or 0.0; r = _num(el.get("r")) or 0.0
        return (cx - r, cy - r, cx + r, cy + r) if r > 0 else None
    if tag == "ellipse":
        cx = _num(el.get("cx"), 0.0) or 0.0; cy = _num(el.get("cy"), 0.0) or 0.0
        rx = _num(el.get("rx")) or 0.0; ry = _num(el.get("ry")) or 0.0
        return (cx - rx, cy - ry, cx + rx, cy + ry) if rx > 0 and ry > 0 else None
    if tag == "line":
        x1 = _num(el.get("x1"), 0.0) or 0.0; y1 = _num(el.get("y1"), 0.0) or 0.0
        x2 = _num(el.get("x2"), 0.0) or 0.0; y2 = _num(el.get("y2"), 0.0) or 0.0
        return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    if tag in {"polyline", "polygon"}:
        nums = [float(v) for v in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", el.get("points") or "")]
        if len(nums) >= 2:
            xs = nums[0::2]; ys = nums[1::2]
            return (min(xs), min(ys), max(xs), max(ys))
        return None
    if tag == "path":
        return _path_bbox(el.get("d") or "")
    if tag in {"image", "use", "svg"}:
        x = _num(el.get("x"), 0.0) or 0.0; y = _num(el.get("y"), 0.0) or 0.0
        w = _num(el.get("width")) or 0.0; h = _num(el.get("height")) or 0.0
        return (x, y, x + w, y + h) if w > 0 and h > 0 else None
    return None


def _graphic_bbox(target: ET.Element, include_target_transform: bool = False) -> tuple[float, float, float, float] | None:
    """Approximate bbox in the target's parent/current coordinate system."""
    tag = _local(target.tag)
    if tag in _GRAPHIC_TAGS:
        bb = _shape_local_bbox(target)
        return _transform_bbox(bb, _parse_transform(target.get("transform"))) if include_target_transform else bb
    base = _parse_transform(target.get("transform")) if include_target_transform else _IDENTITY
    acc: tuple[float, float, float, float] | None = None

    def walk(el: ET.Element, m: tuple[float, ...]) -> None:
        nonlocal acc
        for ch in list(el):
            ct = _local(ch.tag)
            if ct in {"text", "tspan", "defs", "style", "metadata", "title", "desc", "marker", "clipPath", "mask"}:
                continue
            cm = _mat_mul(m, _parse_transform(ch.get("transform")))
            if ct in _GRAPHIC_TAGS:
                bb = _shape_local_bbox(ch)
                acc = _union_bbox(acc, _transform_bbox(bb, cm))
            elif ct in {"g", "svg", "a", "switch"}:
                walk(ch, cm)
    walk(target, base)
    return acc


def _graphic_descendants(el: ET.Element) -> list[tuple[ET.Element, ET.Element]]:
    """Return (parent, child) pairs for graphic leaves inside el (text kept)."""
    out: list[tuple[ET.Element, ET.Element]] = []

    def walk(node: ET.Element) -> None:
        for ch in list(node):
            ct = _local(ch.tag)
            if ct in {"text", "tspan", "defs", "style", "metadata", "title", "desc"}:
                continue
            if ct in _GRAPHIC_TAGS:
                out.append((node, ch))
            elif ct in {"g", "a", "switch"}:
                walk(ch)
    walk(el)
    return out


def _element_depth_map(root: ET.Element) -> dict[int, ET.Element]:
    return {id(e): p for p in root.iter() for e in list(p)}


def _prefix_asset_ids(elements: Sequence[ET.Element], prefix: str) -> None:
    all_els: list[ET.Element] = []
    for el in elements:
        all_els.extend(el.iter())
    id_map: dict[str, str] = {}
    for el in all_els:
        old = el.get("id")
        if old:
            id_map[old] = prefix + old
    if not id_map:
        return

    def fix(val: str) -> str:
        val = re.sub(r"url\(\s*#([^)]+)\)", lambda m: "url(#" + id_map.get(m.group(1), m.group(1)) + ")", val)
        if val.startswith("#") and val[1:] in id_map:
            val = "#" + id_map[val[1:]]
        return val

    for el in all_els:
        old = el.get("id")
        if old in id_map:
            el.set("id", id_map[old])
        for attr, val in list(el.attrib.items()):
            if not isinstance(val, str):
                continue
            if attr in {"href", "{http://www.w3.org/1999/xlink}href"}:
                if val.startswith("#") and val[1:] in id_map:
                    el.set(attr, "#" + id_map[val[1:]])
            elif "#" in val:
                nv = fix(val)
                if nv != val:
                    el.set(attr, nv)


def _asset_payload(asset_path: Path) -> dict[str, Any]:
    tree = ET.parse(asset_path); root = tree.getroot()
    canvas = _canvas_info(root)
    vb = canvas.get("viewBox")
    if vb:
        vx, vy, vw, vh = [float(x) for x in vb]
    else:
        vx, vy, vw, vh = 0.0, 0.0, float(canvas["width"]), float(canvas["height"])
    kids: list[ET.Element] = []
    for ch in list(root):
        if _local(ch.tag) == "rect":
            x = _num(ch.get("x"), 0.0) or 0.0; y = _num(ch.get("y"), 0.0) or 0.0
            w = _num(ch.get("width")) or 0.0; h = _num(ch.get("height")) or 0.0
            fill = normalize_color(ch.get("fill"))
            style_fill = normalize_color(_decls(ch.get("style") or "").get("fill"))
            if (fill or style_fill) and w >= vw * 0.85 and h >= vh * 0.85 and x <= vw * 0.12 and y <= vh * 0.12:
                continue
        kids.append(copy.deepcopy(ch))
    return {"path": asset_path, "viewBox": (vx, vy, vw, vh), "children": kids, "canvas": canvas}


_ASSET_COUNTER = 0


def _nested_asset(asset_path: Path, bbox: tuple[float, float, float, float], key: str,
                  prefix: str | None = None) -> ET.Element:
    global _ASSET_COUNTER
    _ASSET_COUNTER += 1
    if prefix is None:
        prefix = f"sf{_ASSET_COUNTER}_"
    payload = _asset_payload(asset_path)
    vx, vy, vw, vh = payload["viewBox"]
    x0, y0, x1, y1 = bbox
    w = max(1.0, x1 - x0); h = max(1.0, y1 - y0)
    el = ET.Element(f"{{{SVG_NS}}}svg", {
        "x": f"{x0:g}", "y": f"{y0:g}", "width": f"{w:g}", "height": f"{h:g}",
        "viewBox": f"{vx:g} {vy:g} {vw:g} {vh:g}",
        "preserveAspectRatio": "xMidYMid meet",
        "data-asset": key,
        "data-asset-source": str(asset_path.name),
    })
    for ch in payload["children"]:
        el.append(copy.deepcopy(ch))
    _prefix_asset_ids([el], prefix)
    return el


def _asset_paths_from_discovery(prof: Mapping[str, Any], assets_raw: Any, assets_map_path: Path | None) -> dict[str, Path]:
    lookup: dict[str, Path] = {}
    if isinstance(assets_raw, Mapping):
        for k, v in assets_raw.items():
            val = v
            if isinstance(v, Mapping):
                val = v.get("path") or v.get("file") or v.get("asset") or v.get("svg") or v.get("name")
            p = _resolve(val, [assets_map_path.parent if assets_map_path else prof["case_dir"], prof["case_dir"]]) if val else None
            if p and Path(p).exists():
                lookup[_norm_key(k)] = Path(p)
    if not lookup:
        for p in prof.get("asset_files", []):
            lookup[_norm_key(Path(p).stem)] = Path(p)
    # Also make file stems available as keys.
    for k, p in list(lookup.items()):
        lookup.setdefault(_norm_key(p.stem), p)
    return lookup


def _resolve_asset_key(value: Any, lookup: Mapping[str, Path], base_dirs: Sequence[Path]) -> tuple[str, Path | None]:
    if value is None:
        return "", None
    if isinstance(value, Mapping):
        value = value.get("asset") or value.get("key") or value.get("path") or value.get("file")
    s = str(value)
    nk = _norm_key(s)
    if nk in lookup:
        return nk, lookup[nk]
    p = _resolve(s, list(base_dirs))
    if p and Path(p).exists():
        for k, v in lookup.items():
            if Path(v).resolve() == Path(p).resolve():
                return k, Path(p)
        return _norm_key(Path(p).stem), Path(p)
    # A raw filename or relative path from the task is common in compose specs;
    # match it against the discovered asset relation by filename or stem.
    target_name = Path(s).name.lower()
    target_stem = _norm_key(Path(s).stem)
    for k, v in lookup.items():
        if v.name.lower() == target_name or k == target_stem:
            return k, v
    return nk, None


def replace_assets_with_payloads(input_svg: Path, replace_map: Mapping[str, str], lookup: Mapping[str, Path],
                                 work_dir: Path, figure_id: str) -> tuple[Path, list[dict[str, Any]]]:
    """Replace matched object graphics with provided SVG assets, keeping labels.

    replace_map maps an object key (id/class/data-object) to an asset key/path.
    Returns a staged SVG and a list of asset-use records.
    """
    analysis = analyze_svg(input_svg, include_records=True)
    if analysis.get("error"):
        raise RuntimeError(analysis["error"])
    root = analysis["root"]
    records = analysis["records"]
    parent_map = _element_depth_map(root)
    records_by_element = {id(rec.get("element")): rec for rec in records}
    used: list[dict[str, Any]] = []
    handled: set[int] = set()
    text_records = [rec for rec in records if rec.get("tag") in {"text", "tspan"}]
    for object_key, asset_value in replace_map.items():
        ok = _norm_key(object_key)
        targets: list[dict[str, Any]] = []
        for rec in records:
            if ok in (rec.get("own_keys") or []) and rec.get("tag") in {"g", "a", "switch"}:
                targets.append(rec)
        match_method = "id_or_class"
        if not targets:
            for rec in records:
                if ok in (rec.get("own_keys") or []) and rec.get("tag") in _GRAPHIC_TAGS:
                    targets.append(rec)
        if not targets:
            # Fallback for object groups whose id/class/data-object were not
            # exposed but whose label is visible: locate the nearest ancestor
            # group of a label matching the asset key.
            label_targets: list[dict[str, Any]] = []
            for trec in text_records:
                text = " ".join(trec.get("element").itertext()) if trec.get("element") is not None else ""
                if _norm_key(text) != ok:
                    continue
                for anc in reversed(trec.get("ancestors") or []):
                    arec = records_by_element.get(id(anc))
                    if arec and arec.get("tag") in {"g", "a", "switch"}:
                        label_targets.append(arec)
                        break
            if label_targets:
                targets = label_targets
                match_method = "label_ancestor"
        if not targets:
            continue
        asset_key, asset_path = _resolve_asset_key(asset_value, lookup, [work_dir, input_svg.parent])
        if asset_path is None:
            used.append({"object": object_key, "asset": str(asset_value), "status": "missing"})
            continue
        for rec in targets:
            el = rec["element"]
            if id(el) in handled:
                continue
            handled.add(id(el))
            if match_method == "label_ancestor":
                # Give the previously anonymous object group a stable reusable
                # identity so style locks and later series figures can address it.
                if not el.get("id"):
                    el.set("id", ok)
                if not el.get("data-object"):
                    el.set("data-object", ok)
            if rec["tag"] in {"g", "a", "switch"}:
                bbox = _graphic_bbox(el, include_target_transform=False)
            else:
                bbox = _graphic_bbox(el, include_target_transform=True)
            if bbox is None or bbox[2] - bbox[0] <= 0.5 or bbox[3] - bbox[1] <= 0.5:
                used.append({"object": object_key, "asset": asset_key, "status": "bbox_unavailable"})
                continue
            nested = _nested_asset(asset_path, bbox, asset_key)
            if rec["tag"] in {"g", "a", "switch"}:
                for parent, child in _graphic_descendants(el):
                    parent.remove(child)
                el.insert(0, nested)
            else:
                parent = parent_map.get(id(el))
                if parent is None:
                    continue
                idx = list(parent).index(el)
                wrapper = ET.Element(f"{{{SVG_NS}}}g", {"id": str(object_key), "data-object": str(object_key)})
                wrapper.append(nested)
                parent.remove(el)
                parent.insert(idx, wrapper)
            used.append({"object": object_key, "asset": asset_key, "status": "replaced", "path": str(asset_path),
                         "match": match_method})
    tmp = work_dir / f"staged-{_slug(figure_id)}.svg"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        ET.indent(root, space="  ")
    except Exception:
        pass
    ET.ElementTree(root).write(tmp, encoding="utf-8", xml_declaration=True)
    return tmp, used


def _fit_rect(x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
    return (x, y, w, h)


def _compose_figure(spec: Mapping[str, Any], lock: Mapping[str, Any], lookup: Mapping[str, Path],
                    terms_map: Mapping[str, str], object_styles: Mapping[str, Mapping[str, Any]],
                    work_dir: Path, figure_id: str, output_svg: Path,
                    terms_usage: dict | None = None) -> dict[str, Any]:
    layout = spec.get("layout") if isinstance(spec.get("layout"), Mapping) else {}
    canvas = layout.get("canvas") or spec.get("canvas") or lock.get("canvas") or {}
    if isinstance(canvas, Mapping):
        W = float(canvas.get("width") or 1100); H = float(canvas.get("height") or 640)
    elif isinstance(canvas, (list, tuple)) and len(canvas) >= 2:
        W, H = float(canvas[0]), float(canvas[1])
    else:
        W, H = 1100.0, 640.0
    objects_spec = spec.get("objects") or spec.get("nodes") or []
    objs: list[dict[str, Any]] = []
    for i, o in enumerate(objects_spec):
        if isinstance(o, str):
            o = {"asset": o, "label": o}
        if not isinstance(o, Mapping):
            continue
        d = dict(o)
        d.setdefault("id", d.get("object") or d.get("asset") or f"object_{i+1}")
        d.setdefault("label", d.get("name") or str(d["id"]))
        objs.append(d)
    if not objs:
        raise ValueError("compose figure needs at least one object")
    n = len(objs)
    ltype = str(layout.get("type") or ("row" if n > 1 else "row")).lower()
    margin = float(layout.get("margin", 80))
    gap = float(layout.get("gap", 60))
    top = float(layout.get("top", 150))
    bottom = float(layout.get("bottom", 95))
    title = spec.get("title") or layout.get("title")
    caption = spec.get("caption") or layout.get("caption")
    node_h = float(layout.get("node_height", 250 if ltype != "column" else (H - top - bottom - gap * (n - 1)) / max(1, n)))
    if ltype == "column":
        node_w = float(layout.get("node_width", min(260.0, W - 2 * margin)))
        node_h = float(layout.get("node_height", (H - top - bottom - gap * (n - 1)) / max(1, n)))
    elif ltype == "grid":
        cols = max(1, int(layout.get("cols", math.ceil(math.sqrt(n)))))
        rows = math.ceil(n / cols)
        node_w = float(layout.get("node_width", (W - 2 * margin - gap * (cols - 1)) / cols))
        node_h = float(layout.get("node_height", (H - top - bottom - gap * (rows - 1)) / rows))
    else:
        node_w = float(layout.get("node_width", (W - 2 * margin - gap * (n - 1)) / max(1, n)))
    if "node_width" in layout:
        node_w = float(layout["node_width"])
    if "node_height" in layout:
        node_h = float(layout["node_height"])
    positions: list[dict[str, float]] = []
    if all(all(k in o for k in ("x", "y")) for o in objs):
        for o in objs:
            x = float(o["x"]); y = float(o["y"])
            w = float(o.get("w", o.get("width", node_w))); h = float(o.get("h", o.get("height", node_h)))
            positions.append({"x": x, "y": y, "w": w, "h": h})
    elif ltype == "column":
        total_h = n * node_h + (n - 1) * gap
        y0 = top + max(0.0, (H - top - bottom - total_h) / 2)
        x0 = (W - node_w) / 2
        positions = [{"x": x0, "y": y0 + i * (node_h + gap), "w": node_w, "h": node_h} for i in range(n)]
    elif ltype == "grid":
        cols = max(1, int(layout.get("cols", math.ceil(math.sqrt(n)))))
        rows = math.ceil(n / cols)
        total_h = rows * node_h + (rows - 1) * gap
        y0 = top + max(0.0, (H - top - bottom - total_h) / 2)
        x0 = margin
        positions = [{"x": x0 + (i % cols) * (node_w + gap), "y": y0 + (i // cols) * (node_h + gap), "w": node_w, "h": node_h} for i in range(n)]
    else:
        total_w = n * node_w + (n - 1) * gap
        x0 = margin + max(0.0, (W - 2 * margin - total_w) / 2)
        y0 = top + max(0.0, (H - top - bottom - node_h) / 2)
        positions = [{"x": x0 + i * (node_w + gap), "y": y0, "w": node_w, "h": node_h} for i in range(n)]
    # Basic style helpers
    palette = [normalize_color(c) for c in (lock.get("shape_palette") or lock.get("palette") or []) if normalize_color(c)]
    bg = normalize_color(lock.get("background")) or "#ffffff"
    text_color = normalize_color(lock.get("text_color")) or "#222222"
    font_family = lock.get("font_family") or "DejaVu Sans"
    title_size = lock.get("title_font_size") or lock.get("font_size") or 26
    base_size = lock.get("font_size") or 16
    conn_color = normalize_color(lock.get("connector_color")) or text_color
    conn_width = lock.get("connector_width") or lock.get("stroke_width") or 2
    primary = (lock.get("palette_named") or {}).get("primary") or (palette[0] if palette else "#2F5D8A")
    root = ET.Element(f"{{{SVG_NS}}}svg", {"width": f"{W:g}", "height": f"{H:g}", "viewBox": f"0 0 {W:g} {H:g}"})
    defs = ET.SubElement(root, f"{{{SVG_NS}}}defs")
    marker = ET.SubElement(defs, f"{{{SVG_NS}}}marker", {"id": "arrow_marker", "markerWidth": "10", "markerHeight": "10", "refX": "8", "refY": "4", "orient": "auto", "markerUnits": "strokeWidth"})
    ET.SubElement(marker, f"{{{SVG_NS}}}path", {"d": "M0,0 L8,4 L0,8 z", "fill": conn_color})
    if title:
        t = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": f"{margin:g}", "y": f"74", "class": "title", "font-family": font_family, "font-size": str(title_size), "font-weight": "bold", "fill": text_color})
        t.text = str(title)
    # Object lookup for labels / assets
    objs_by_id = {str(o["id"]): (o, positions[i]) for i, o in enumerate(objs)}
    # Edges first (under nodes)
    edges = spec.get("edges")
    if edges is None and (layout.get("connect_sequence") or spec.get("connect_sequence")):
        edges = [{"from": str(objs[i]["id"]), "to": str(objs[i + 1]["id"])} for i in range(n - 1)]
    edges = edges or []
    def edge_points(a: Mapping[str, float], b: Mapping[str, float]) -> tuple[tuple[float, float], tuple[float, float]]:
        acx, acy = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
        bcx, bcy = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
        if abs(bcx - acx) >= abs(bcy - acy):
            if bcx >= acx:
                return (a["x"] + a["w"], acy), (b["x"], bcy)
            return (a["x"], acy), (b["x"] + b["w"], bcy)
        if bcy >= acy:
            return (acx, a["y"] + a["h"]), (bcx, b["y"])
        return (acx, a["y"]), (bcx, b["y"] + b["h"])
    for ei, e in enumerate(edges):
        if not isinstance(e, Mapping):
            continue
        src = objs_by_id.get(str(e.get("from")))
        dst = objs_by_id.get(str(e.get("to")))
        if not src or not dst:
            continue
        p0, p1 = edge_points(src[1], dst[1])
        if ltype == "row":
            midx = (p0[0] + p1[0]) / 2
            d = f"M {p0[0]:g} {p0[1]:g} L {p1[0]:g} {p1[1]:g}"
            lx, ly = midx, p0[1] - 10
        elif ltype == "column":
            midy = (p0[1] + p1[1]) / 2
            d = f"M {p0[0]:g} {p0[1]:g} L {p1[0]:g} {p1[1]:g}"
            lx, ly = p0[0] + 14, midy
        else:
            d = f"M {p0[0]:g} {p0[1]:g} L {p1[0]:g} {p1[1]:g}"
            lx, ly = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2 - 8
        path = ET.SubElement(root, f"{{{SVG_NS}}}path", {"id": f"edge_{ei+1}", "class": "connector", "d": d, "fill": "none", "stroke": conn_color, "stroke-width": f"{conn_width:g}", "marker-end": "url(#arrow_marker)"})
        if e.get("label"):
            lt = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": f"{lx:g}", "y": f"{ly:g}", "text-anchor": "middle", "class": "label", "font-family": font_family, "font-size": str(base_size), "fill": text_color})
            lt.text = str(e["label"])
    used_assets: list[dict[str, Any]] = []
    for i, o in enumerate(objs):
        p = positions[i]
        x, y, w, h = p["x"], p["y"], p["w"], p["h"]
        oid = str(o["id"])
        label = str(o.get("label", oid))
        asset_key, asset_path = _resolve_asset_key(o.get("asset") or o.get("asset_key") or o.get("asset_path"), lookup, [work_dir])
        if o.get("asset") and asset_path is None:
            used_assets.append({"object": oid, "asset": str(o.get("asset")), "status": "missing"})
        box = bool(o.get("box", layout.get("box", asset_path is None)))
        if box:
            card = ET.SubElement(root, f"{{{SVG_NS}}}rect", {"x": f"{x:g}", "y": f"{y:g}", "width": f"{w:g}", "height": f"{h:g}", "rx": "16", "fill": primary, "fill-opacity": "0.10", "stroke": primary, "stroke-width": "2", "class": "node-card"})
        label_h = 38.0
        pad = 10.0
        if box:
            label_h = 34.0
        asset_x = x + pad
        asset_y = y + pad
        asset_w = max(1.0, w - 2 * pad)
        asset_h = max(1.0, h - label_h - 2 * pad)
        asset_area = (asset_x, asset_y, asset_x + asset_w, asset_y + asset_h)
        g = ET.SubElement(root, f"{{{SVG_NS}}}g", {"id": oid, "data-object": oid})
        if asset_path is not None:
            nested = _nested_asset(asset_path, asset_area, asset_key)
            g.append(nested)
            used_assets.append({"object": oid, "asset": asset_key, "status": "used", "path": str(asset_path)})
        if label:
            ly = y + h - (14 if box else 8)
            txt = ET.SubElement(g, f"{{{SVG_NS}}}text", {"x": f"{x + w/2:g}", "y": f"{ly:g}", "text-anchor": "middle", "class": "label", "font-family": font_family, "font-size": str(base_size), "fill": text_color})
            txt.text = label
    if caption:
        cap = ET.SubElement(root, f"{{{SVG_NS}}}text", {"x": f"{margin:g}", "y": f"{H - 40:g}", "class": "caption", "font-family": font_family, "font-size": str(base_size), "fill": text_color})
        cap.text = str(caption)
    tmp = work_dir / f"composed-{_slug(figure_id)}.svg"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        ET.indent(root, space="  ")
    except Exception:
        pass
    ET.ElementTree(root).write(tmp, encoding="utf-8", xml_declaration=True)
    result = restyle_svg(tmp, lock, terms_map, object_styles, output_svg, terms_usage=terms_usage)
    return {"used_assets": used_assets, "objects": [str(o["id"]) for o in objs], "edges": len(edges), "staged": str(tmp), "restyle": result}


def _is_connector(rec: Mapping[str, Any]) -> bool:
    tag = rec["tag"]
    el = rec["element"]
    style = rec["style"]
    if "marker" in (rec.get("ancestor_tags") or []):
        # Marker artwork is an arrowhead, not a connector path itself.
        return False
    if tag == "line":
        return True
    if el.get("marker-end") or el.get("marker-start"):
        return True
    keys = " ".join(rec.get("object_keys") or [])
    if re.search(r"(arrow|connector|edge|flow|axis|leader|link)", keys):
        return True
    if tag in {"path", "polyline"} and (style.get("marker-end") or style.get("marker-start")):
        return True
    if tag in {"path", "polyline"} and style.get("fill", "black").lower() in {"none", "transparent"} and not rec.get("object_keys"):
        return True
    return False


def _raster_pixel_size(path: Path) -> tuple[int, int] | None:
    """Best-effort intrinsic size for PNG/JPEG without third-party packages."""
    try:
        data = Path(path).read_bytes()
    except Exception:
        return None
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            i += 2
            if marker in {0xD8, 0xD9}:
                continue
            if i + 2 > n:
                break
            seglen = int.from_bytes(data[i:i + 2], "big")
            if seglen < 2:
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                if i + 7 <= n:
                    return int.from_bytes(data[i + 5:i + 7], "big"), int.from_bytes(data[i + 3:i + 5], "big")
            i += seglen
    return None


def _write_embedded_raster_svg(raster_path: Path, out_svg: Path, width: int | float | None = None,
                               height: int | float | None = None) -> None:
    """Wrap a generated raster in a self-contained SVG (no local file:// reference)."""
    import base64
    suffix = raster_path.suffix.lower()
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".gif": "image/gif"}.get(suffix, "image/png")
    if width is None or height is None:
        dims = _raster_pixel_size(raster_path)
        if dims:
            width, height = dims
    w = float(width) if width else 1200.0
    h = float(height) if height else 800.0
    data = base64.b64encode(raster_path.read_bytes()).decode("ascii")
    svg = (f'<svg xmlns="{SVG_NS}" width="{w:g}" height="{h:g}" viewBox="0 0 {w:g} {h:g}">'
           f'<image href="data:{mime};base64,{data}" x="0" y="0" width="{w:g}" height="{h:g}" '
           'preserveAspectRatio="xMidYMid meet"/></svg>\n')
    _write_text(out_svg, svg)


def _materialize_raster_figure(src: Path, out_svg: Path, out_png: Path, entry: dict[str, Any],
                               source_kind: str = "external-raster") -> None:
    """Copy a generated/external raster to PNG and write a self-contained SVG wrapper.

    A raster wrapper is deliberately marked partial: it preserves the generated
    image but is not an editable vector figure.  The caller/Agent should keep
    vector labels or rebuild needed objects when the task requires editable SVG.
    """
    out_png.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, out_png)
    _write_embedded_raster_svg(src, out_svg)
    entry["source"] = source_kind
    entry["status"] = "partial"
    entry["warning"] = ("raster figure wrapped as a self-contained SVG; no editable scientific vector "
                        "content and no vector labels were reconstructed")
    entry["png_renderer"] = "copied generated raster"
    entry["_skip_png_render"] = True


def _image_request_for_figure(spec: Mapping[str, Any], prof: Mapping[str, Any], plan: Mapping[str, Any],
                              lock: Mapping[str, Any], references: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Build one runtime image-generation request for an image/new figure."""
    fig_id = str(spec.get("id") or "new_figure")
    explicit = spec.get("image_prompt") or spec.get("prompt")
    task_text = str(prof.get("task_text") or "").strip()
    content_bits = []
    for key in ("description", "content", "content_spec", "required_content", "caption", "title"):
        val = spec.get(key)
        if isinstance(val, str) and val.strip():
            content_bits.append(val.strip())
    objects = spec.get("objects") or spec.get("nodes") or spec.get("required_objects") or []
    object_lines = []
    if isinstance(objects, list):
        for o in objects:
            if isinstance(o, str):
                object_lines.append(f"- {o}")
            elif isinstance(o, Mapping):
                label = o.get("label") or o.get("name") or o.get("id") or o.get("asset")
                asset = o.get("asset") or o.get("asset_key")
                count = o.get("count")
                bit = f"- {label}" if label else "- object"
                if asset:
                    bit += f" (use provided asset: {asset})"
                if count:
                    bit += f" [quantity: {count}]"
                object_lines.append(bit)
    labels = spec.get("labels") or spec.get("texts") or []
    if isinstance(labels, list):
        label_lines = [str(l.get("text") if isinstance(l, Mapping) else l) for l in labels]
    else:
        label_lines = [str(labels)] if labels else []
    style_bits = []
    for key in ("palette", "background", "font_family", "font_size", "stroke_width",
                "connector_width", "connector_color", "canvas"):
        val = lock.get(key)
        if val not in (None, "", [], {}):
            style_bits.append(f"{key}: {json.dumps(val, ensure_ascii=False)}")
    style_prompt = str(lock.get("image_model_prompt") or "").strip()
    # Prefer explicit figure-level prompt; otherwise synthesize a precise brief
    # from the case task, content fields, objects and the locked style.
    prompt_parts = []
    if explicit:
        prompt_parts.append(str(explicit).strip())
    else:
        prompt_parts.append(f"Create the new scientific figure '{fig_id}' for this figure series.")
        if content_bits:
            prompt_parts.append("Requested content: " + " ".join(content_bits))
    if task_text:
        excerpt = task_text if len(task_text) <= 5000 else task_text[:5000] + "\n…(truncated; read task.md for the rest)"
        prompt_parts.append("Case requirements / task context:\n" + excerpt)
    if object_lines:
        prompt_parts.append("Required objects (preserve quantity and identity):\n" + "\n".join(object_lines))
    if label_lines:
        prompt_parts.append("Required or preserved labels:\n" + "\n".join(f"- {x}" for x in label_lines if x))
    if style_bits:
        prompt_parts.append("Locked visual style (also see style_sheet.svg / style_prompt.txt):\n" + "\n".join(style_bits))
    prompt_parts.append(
        "Use the supplied reference files (style sheet, already-unified series figures and provided assets) as visual "
        "references. Keep object drawing style, palette, typography, line widths and layout direction consistent with "
        "the existing series. Reuse provided assets rather than inventing substitute artwork. Do not add unrelated "
        "science content, extra titles, watermarks, or extra objects. Keep the requested canvas/aspect ratio. "
        "Do not introduce text that conflicts with the required labels; where labels must be exact, leave clean "
        "space or produce exact text so the Agent can verify and, if needed, overlay vector labels."
    )
    prompt = "\n\n".join(p for p in prompt_parts if p)
    canvas = spec.get("canvas") or lock.get("canvas") or {}
    if isinstance(canvas, Mapping):
        canvas_out = {"width": canvas.get("width"), "height": canvas.get("height")}
    elif isinstance(canvas, (list, tuple)) and len(canvas) >= 2:
        canvas_out = {"width": canvas[0], "height": canvas[1]}
    else:
        canvas_out = {}
    output_png = spec.get("output_png") or f"figures/{_slug(fig_id)}.png"
    output_svg = spec.get("output_svg") or f"figures/{_slug(fig_id)}.svg"
    return {
        "figure_id": fig_id,
        "mode": "image",
        "status": "pending",
        "prompt": prompt,
        "title": spec.get("title"),
        "content": " ".join(content_bits),
        "objects": objects,
        "labels": labels,
        "canvas": canvas_out,
        "seed": (spec.get("seed") if spec.get("seed") is not None
                 else (plan.get("image_model") or {}).get("seed")
                 if isinstance(plan.get("image_model"), Mapping) else None),
        "references": list(references),
        "expected_outputs": {"svg": output_svg, "png": output_png},
        "generated_svg": f"/app/work/generated/{_slug(fig_id)}.svg",
        "generated_image": f"/app/work/generated/{_slug(fig_id)}.png",
        "next_action": (
            "Call the runtime image generation/editing tool with the references; save the result. "
            "Prefer an SVG or a clean pictorial result. Add generated_svg (or generated_image) to this figure in "
            "the plan and rerun apply; then inspect and verify."
        ),
        "acceptance": [
            "Same palette/font/line/object-drawing language as the existing series and style sheet",
            "Specified objects, assets and quantities are visible and not replaced by invented artwork",
            "Scientific content and layout direction remain consistent with the task",
            "No unrelated labels, watermarks, extra objects or unrequested figures",
            "Labels/text match task requirements and are not clipped or overlapped",
        ],
        "style_prompt": "style_prompt.txt",
        "style_sheet": "style_sheet.svg",
    }


def _ref_object_styles(ref: Mapping[str, Any] | None, lock: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    explicit = lock.get("object_styles") or {}
    palette = [normalize_color(c) for c in (lock.get("shape_palette") or lock.get("palette") or []) if normalize_color(c)]
    fills: dict[str, Counter] = {}
    strokes: dict[str, Counter] = {}
    for rec in (ref or {}).get("records", []) or []:
        tag = rec.get("tag")
        if tag in {"text", "tspan", "svg", "style", "metadata", "title", "desc"}:
            continue
        if rec.get("is_background"):
            continue
        if "marker" in (rec.get("ancestor_tags") or []):
            continue
        if _is_connector(rec):
            continue
        style = rec.get("style", {})
        source_fill = normalize_color(style.get("fill"))
        source_stroke = normalize_color(style.get("stroke"))
        for key in rec.get("object_keys", []):
            if source_fill:
                fills.setdefault(key, Counter())[_nearest(source_fill, palette) or source_fill] += 1
            if source_stroke:
                strokes.setdefault(key, Counter())[_nearest(source_stroke, palette) or source_stroke] += 1
    for key in set(fills) | set(strokes):
        entry: dict[str, Any] = {"source": "reference"}
        if fills.get(key):
            entry["fill"] = fills[key].most_common(1)[0][0]
        if strokes.get(key):
            entry["stroke"] = strokes[key].most_common(1)[0][0]
        out[key] = entry
    # Explicit object styles take precedence.
    for key, val in explicit.items():
        nk = _norm_key(key)
        if isinstance(val, str):
            c = normalize_color(val) or (lock.get("palette_named") or {}).get(_norm_key(val))
            if c:
                out.setdefault(nk, {})["fill"] = c
                out[nk]["source"] = "style"
        elif isinstance(val, Mapping):
            entry = out.setdefault(nk, {"source": "style"})
            for kk in ("fill", "stroke", "stroke_width"):
                if kk in val:
                    vv = val[kk]
                    if isinstance(vv, str) and kk in {"fill", "stroke"}:
                        c = normalize_color(vv) or (lock.get("palette_named") or {}).get(_norm_key(vv))
                        if c:
                            entry[kk] = c
                    else:
                        entry[kk] = vv
    return out


def restyle_svg(input_svg: Path, lock: Mapping[str, Any], terms_map: Mapping[str, str],
                object_styles: Mapping[str, Mapping[str, Any]], output_svg: Path,
                terms_usage: dict | None = None) -> dict[str, Any]:
    analysis = analyze_svg(input_svg, include_records=True)
    if analysis.get("error"):
        raise RuntimeError(f"cannot parse SVG {input_svg}: {analysis['error']}")
    root = analysis["root"]
    records = analysis["records"]
    palette = [normalize_color(c) for c in (lock.get("shape_palette") or lock.get("palette") or []) if normalize_color(c)]
    background = normalize_color(lock.get("background")) or "#ffffff"
    text_color = normalize_color(lock.get("text_color")) or "#222222"
    connector_color = normalize_color(lock.get("connector_color")) or text_color
    font_family = lock.get("font_family")
    font_size = lock.get("font_size")
    font_weight = lock.get("font_weight")
    title_weight = lock.get("title_font_weight")
    title_size = lock.get("title_font_size")
    label_size = lock.get("label_font_size")
    stroke_width = lock.get("stroke_width")
    connector_width = lock.get("connector_width") if lock.get("connector_width") is not None else stroke_width
    if terms_usage is None:
        terms_usage = {}
    changed = {"elements": 0, "colors": 0, "fonts": 0, "strokes": 0, "terms": 0}
    # Terms first: preserve all non-text content.
    if terms_map:
        for el in root.iter():
            if _local(el.tag) in {"style", "script"}:
                continue
            for attr in ("aria-label", "data-label", "title"):
                val = el.get(attr)
                if isinstance(val, str) and val:
                    new = val
                    for old, target in terms_map.items():
                        if old and old in new:
                            n = new.count(old)
                            new = new.replace(old, target)
                            terms_usage[old] = terms_usage.get(old, 0) + n
                            changed["terms"] += n
                    if new != val:
                        el.set(attr, new)
            if el.text:
                new = el.text
                for old, target in terms_map.items():
                    if old and old in new:
                        n = new.count(old)
                        new = new.replace(old, target)
                        terms_usage[old] = terms_usage.get(old, 0) + n
                        changed["terms"] += n
                el.text = new
            for child in list(el):
                if child.tail:
                    new = child.tail
                    for old, target in terms_map.items():
                        if old and old in new:
                            n = new.count(old)
                            new = new.replace(old, target)
                            terms_usage[old] = terms_usage.get(old, 0) + n
                            changed["terms"] += n
                    child.tail = new

    for rec in records:
        el = rec["element"]
        tag = rec["tag"]
        if tag in {"svg", "style", "metadata", "title", "desc"}:
            continue
        if tag in {"text", "tspan"}:
            updates: dict[str, Any] = {}
            keys = " ".join(rec.get("object_keys") or [])
            is_title = bool(re.search(r"(title|heading|header|figtitle)", keys))
            is_caption = bool(re.search(r"(caption|label|legend|note)", keys))
            if text_color:
                updates["fill"] = text_color
            if font_family:
                updates["font-family"] = font_family
            if font_size is not None:
                # Preserve a little hierarchy when the locked style names it.
                tsize = title_size if (title_size is not None and is_title) else (
                    label_size if (label_size is not None and is_caption) else font_size)
                updates["font-size"] = tsize
            # A title's weight is a separate role; fall back to the derived
            # reference title weight before the base weight.
            if is_title and title_weight:
                updates["font-weight"] = title_weight
            elif font_weight:
                updates["font-weight"] = font_weight
            if updates:
                _set_inline(el, updates)
                _set_attr(el, {k: v for k, v in updates.items() if k in {"fill", "font-family", "font-size", "font-weight"}})
                changed["elements"] += 1
                if "fill" in updates:
                    changed["fonts"] += 1
            continue
        if rec.get("is_background"):
            updates = {"fill": background, "stroke": "none"}
            if tag == "rect":
                _set_inline(el, updates)
                _set_attr(el, updates)
                changed["elements"] += 1
            continue
        if tag == "marker":
            marker_cfg = lock.get("marker") or {}
            upd = {}
            for src, dst in (("width", "markerWidth"), ("height", "markerHeight"), ("refX", "refX"), ("refY", "refY")):
                if marker_cfg.get(src) is not None:
                    upd[dst] = marker_cfg[src]
            if upd:
                _set_attr(el, upd)
                changed["elements"] += 1
            continue
        if tag in {"image"}:
            # Raster/embedded figures cannot be recolored safely; keep them.
            continue
        # Shape-like elements.
        if tag not in {"rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "use"}:
            continue
        style = rec.get("style", {})
        src_fill = style.get("fill", "black")
        src_stroke = style.get("stroke", "none")
        fill_c = normalize_color(src_fill)
        stroke_c = normalize_color(src_stroke)
        if "marker" in (rec.get("ancestor_tags") or []):
            upd: dict[str, Any] = {}
            if src_fill.lower() not in {"none", "transparent"}:
                upd["fill"] = connector_color
            else:
                upd["fill"] = "none"
            if src_stroke.lower() not in {"none", "transparent"}:
                upd["stroke"] = connector_color
                upd["stroke-width"] = connector_width if connector_width is not None else stroke_width
            else:
                upd["stroke"] = "none"
            _set_inline(el, upd)
            _set_attr(el, {k: v for k, v in upd.items() if k in {"fill", "stroke", "stroke-width"}})
            changed["elements"] += 1
            continue
        keys = [k for k in rec.get("object_keys", []) if k]
        obj_style: dict[str, Any] = {}
        for k in keys:
            if k in object_styles:
                obj_style = dict(object_styles[k])
                break
        connector = _is_connector(rec)
        if connector:
            # Connectors are global style elements: lock colour, width, dash,
            # caps and joins across every figure.  Do not inherit per-object
            # colour roles here.
            updates = {
                "fill": "none",
                "stroke": connector_color,
                "stroke-width": connector_width if connector_width is not None else None,
            }
            if lock.get("connector_dasharray") is not None:
                updates["stroke-dasharray"] = lock["connector_dasharray"]
            if lock.get("connector_linecap") is not None:
                updates["stroke-linecap"] = lock["connector_linecap"]
            if lock.get("connector_linejoin") is not None:
                updates["stroke-linejoin"] = lock["connector_linejoin"]
        else:
            # Target fill.
            if src_fill.lower() in {"none", "transparent"}:
                target_fill = "none"
            elif src_fill.lower() == "currentcolor":
                target_fill = normalize_color(obj_style.get("fill")) or text_color
            elif fill_c is None:
                target_fill = src_fill
            elif obj_style.get("fill"):
                target_fill = obj_style["fill"]
            elif palette:
                target_fill = _nearest(fill_c, palette)
            else:
                target_fill = fill_c
            # Target stroke.
            if src_stroke.lower() in {"none", "transparent"}:
                target_stroke = "none"
            elif src_stroke.lower() == "currentcolor":
                target_stroke = normalize_color(obj_style.get("stroke")) or text_color
            elif stroke_c is None:
                target_stroke = src_stroke
            elif obj_style.get("stroke"):
                target_stroke = obj_style["stroke"]
            elif palette:
                target_stroke = _nearest(stroke_c, palette)
            else:
                target_stroke = stroke_c
            updates = {
                "fill": target_fill,
                "stroke": target_stroke,
                "stroke-width": obj_style.get("stroke_width", stroke_width) if stroke_width is not None or obj_style.get("stroke_width") is not None else None,
            }
            # Preserve dash/linecap etc. But normalize widths.
            if not isinstance(stroke_width, (int, float)) and not obj_style.get("stroke_width"):
                updates.pop("stroke-width", None)
        if updates:
            _set_inline(el, updates)
            _set_attr(el, {k: v for k, v in updates.items() if k in {"fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin"}})
            changed["elements"] += 1
            if "fill" in updates:
                changed["colors"] += 1
            if "stroke" in updates or "stroke-width" in updates:
                changed["strokes"] += 1

    # Add a background rect if the target requests one and none exists.
    if background and not analysis.get("background_found"):
        w = analysis["canvas"]["width"]; h = analysis["canvas"]["height"]
        vb = analysis["canvas"].get("viewBox")
        if vb:
            x, y, w, h = vb[0], vb[1], vb[2], vb[3]
        else:
            x, y = 0.0, 0.0
        bg = ET.Element(f"{{{SVG_NS}}}rect", {
            "x": f"{x:g}", "y": f"{y:g}", "width": f"{w:g}", "height": f"{h:g}",
            "fill": background, "stroke": "none",
        })
        bg.set("style", f"fill:{background};stroke:none")
        root.insert(0, bg)
        changed["elements"] += 1

    output_svg = Path(output_svg)
    output_svg.parent.mkdir(parents=True, exist_ok=True)
    try:
        ET.indent(root, space="  ")
    except Exception:
        pass
    tree = ET.ElementTree(root)
    tree.write(output_svg, encoding="utf-8", xml_declaration=True)
    analysis_out = analyze_svg(output_svg)
    return {
        "input": str(input_svg), "output": str(output_svg),
        "changed": changed, "style": analysis_out,
        "terms_usage": terms_usage,
    }


# ---------------------------------------------------------------------------
# Style board and PNG preview
# ---------------------------------------------------------------------------

def write_style_sheet(lock: Mapping[str, Any], path: Path, reference_name: str | None = None) -> None:
    w = 1200
    h = 760
    bg = lock.get("background") or "#ffffff"
    text = lock.get("text_color") or "#222222"
    font = lock.get("font_family") or "DejaVu Sans"
    palette = lock.get("palette") or []
    sw = 140
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="{_esc(bg)}"/>',
        f'<text x="60" y="76" font-family="{_esc(font)}" font-size="34" font-weight="bold" fill="{_esc(text)}">Figure series style lock</text>',
        f'<text x="60" y="110" font-family="{_esc(font)}" font-size="16" fill="{_esc(text)}">Reference: {_esc(reference_name or "derived from inputs")} · font: {_esc(font)} · stroke: {_esc(lock.get("stroke_width") or "—")}</text>',
    ]
    # Palette swatches
    parts.append(f'<text x="60" y="160" font-family="{_esc(font)}" font-size="20" font-weight="bold" fill="{_esc(text)}">Palette</text>')
    for i, col in enumerate(palette[:8]):
        x = 60 + i * (sw + 16)
        parts.append(f'<rect x="{x}" y="180" width="{sw}" height="80" rx="10" fill="{_esc(col)}" stroke="{_esc(text)}" stroke-width="1"/>')
        parts.append(f'<text x="{x}" y="286" font-family="{_esc(font)}" font-size="14" fill="{_esc(text)}">{_esc(col)}</text>')
    # Typography and line samples
    parts.append(f'<text x="60" y="350" font-family="{_esc(font)}" font-size="30" font-weight="bold" fill="{_esc(text)}">Title sample · Aa Bb 0123</text>')
    parts.append(f'<text x="60" y="388" font-family="{_esc(font)}" font-size="18" fill="{_esc(text)}">Body label sample: sample tube → incubator → plate reader</text>')
    y = 450
    parts.append(f'<text x="60" y="{y}" font-family="{_esc(font)}" font-size="20" font-weight="bold" fill="{_esc(text)}">Stroke and connector samples</text>')
    for i, swidth in enumerate([0.75, 1, 1.5, 2, 3, 4]):
        yy = y + 30 + i * 30
        parts.append(f'<line x1="60" y1="{yy}" x2="720" y2="{yy}" stroke="{_esc(lock.get("connector_color") or text)}" stroke-width="{swidth}" stroke-linecap="round"/>')
        parts.append(f'<text x="760" y="{yy+5}" font-family="{_esc(font)}" font-size="14" fill="{_esc(text)}">stroke {swidth}</text>')
    # Object styles listed compactly
    ostyles = lock.get("object_styles") or {}
    parts.append(f'<text x="60" y="670" font-family="{_esc(font)}" font-size="20" font-weight="bold" fill="{_esc(text)}">Object roles / reusable mappings</text>')
    if ostyles:
        items = []
        for k, v in list(ostyles.items())[:8]:
            items.append(f"{k}: {', '.join(str(x) for x in (v.values() if isinstance(v, dict) else [v]))}")
        for i, item in enumerate(items):
            parts.append(f'<text x="60" y="{700+i*20}" font-family="{_esc(font)}" font-size="13" fill="{_esc(text)}">{_esc(item)}</text>')
    else:
        parts.append(f'<text x="60" y="700" font-family="{_esc(font)}" font-size="14" fill="{_esc(text)}">No object-specific overrides; dominant reference object colors are enforced across the series.</text>')
    parts.append('</svg>')
    _write_text(path, "\n".join(parts) + "\n")


def _browser_candidates() -> list[str]:
    env = os.environ
    cands: list[str] = []
    for key in ("CHROME_PATH", "EDGE_PATH", "BROWSER", "BROWSER_PATH"):
        val = env.get(key)
        if val:
            cands.append(val)
    for name in ("msedge", "microsoft-edge", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    if os.name == "nt":
        for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
            if Path(p).exists():
                cands.append(p)
    return list(dict.fromkeys(cands))


def render_png(svg_path: Path, png_path: Path, width: int | None = None, height: int | None = None) -> tuple[bool, str]:
    svg_path = Path(svg_path); png_path = Path(png_path)
    try:
        ana = analyze_svg(svg_path)
        vb = ana.get("viewBox") or []
        w = int(width or (vb[2] if len(vb) == 4 else ana.get("canvas", {}).get("width", 1200)))
        h = int(height or (vb[3] if len(vb) == 4 else ana.get("canvas", {}).get("height", 800)))
    except Exception:
        w, h = int(width or 1200), int(height or 800)
    # 1) cairosvg
    try:
        import cairosvg  # type: ignore
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=w, output_height=h)
        return True, "cairosvg"
    except Exception:
        pass
    # 2) external converters
    for name, cmd in (
        ("rsvg-convert", ["rsvg-convert", "-w", str(w), "-h", str(h), "-o", str(png_path), str(svg_path)]),
        ("inkscape", ["inkscape", str(svg_path), "--export-type=png", f"--export-filename={png_path}", f"--export-width={w}"]),
        ("magick", ["magick", str(svg_path), "-resize", f"{w}x{h}", str(png_path)]),
    ):
        exe = shutil.which(name)
        if exe:
            try:
                p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
                if p.returncode == 0 and png_path.exists() and png_path.stat().st_size > 0:
                    return True, name
            except Exception:
                pass
    # 3) Headless Edge/Chrome
    for browser in _browser_candidates():
        try:
            with tempfile.TemporaryDirectory(prefix="series-forge-browser-") as td:
                profile = Path(td) / "profile"
                png_path.parent.mkdir(parents=True, exist_ok=True)
                cmd = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                       "--force-device-scale-factor=1", f"--window-size={w},{h}",
                       f"--user-data-dir={profile}", "--no-first-run", "--disable-extensions",
                       f"--screenshot={png_path}", svg_path.as_uri()]
                p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
                if p.returncode == 0 and png_path.exists() and png_path.stat().st_size > 0:
                    return True, browser
        except Exception:
            continue
    return False, "no PNG renderer found (tried cairosvg, rsvg-convert, inkscape, ImageMagick, Edge/Chrome)"


# ---------------------------------------------------------------------------
# Plan and output
# ---------------------------------------------------------------------------

def _infer_missing_new_figures(prof: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Find output figures required by the contract/task but absent from inputs.

    These are returned as image-mode placeholders so an Agent does not silently
    omit a requested new figure.  The Agent must review them and either fill in
    an image-generation request or replace them with a compose/restyle plan as
    the task requires.
    """
    existing = {p.stem.lower() for p in prof.get("series_paths", [])}
    task_text = str(prof.get("task_text") or "")
    if not task_text:
        case_data = prof.get("case_data")
        task_text = str(case_data.get("task") or "") if isinstance(case_data, Mapping) else ""
    required_files = _contract_files(prof.get("contract"))
    image_suffixes = {".svg", ".png", ".jpg", ".jpeg", ".webp"}
    required_by_stem: dict[str, dict[str, str]] = {}
    for rel in required_files:
        p = Path(rel)
        if p.suffix.lower() not in image_suffixes:
            continue
        if p.stem.lower() in {"style_sheet", "style_sheet_preview", "style_prompt", "thumbnail",
                              "preview", "contact_sheet", "montage"}:
            continue
        required_by_stem.setdefault(p.stem.lower(), {})[p.suffix.lower()] = rel
    new_language = bool(re.search(
        r"\b(?:add|new|additional|extra|another|create|extend|generate)\b|新增|添加|补充|待增补|待补|新图|新增图|创建|扩展",
        task_text, re.I))
    mentions = {m.lower() for m in re.findall(r"(?:series|figure|fig|panel)[ _-]?[A-Za-z0-9]+", task_text, re.I)}
    norm_task = _norm_key(task_text)
    candidates: dict[str, dict[str, str]] = dict(required_by_stem)
    out: list[dict[str, Any]] = []
    for stem, paths in sorted(candidates.items()):
        if stem in existing:
            continue
        if not re.fullmatch(r"(?:series|figure|fig|panel)[_-]?[A-Za-z0-9]+", stem, re.I):
            continue
        # Skip alternate-output names such as series_a_final when series_a exists.
        if any(stem.startswith(e + "_") or stem.endswith("_" + e) for e in existing):
            continue
        mentioned = any(_norm_key(m) == _norm_key(stem) for m in mentions) or _norm_key(stem) in norm_task
        prefix = re.match(r"(series|figure|fig|panel)", stem, re.I)
        # A required missing series_* image is authoritative evidence of a new
        # output figure.  Other prefixes are added only when the task clearly
        # asks for a new/named figure, avoiding renamed-alternate false hits.
        if not prefix or (prefix.group(1).lower() != "series" and not (new_language or mentioned)):
            continue
        svg_path = paths.get(".svg") or f"figures/{stem}.svg"
        png_path = paths.get(".png") or f"figures/{stem}.png"
        out.append({
            "id": stem,
            "mode": "image",
            "output_svg": svg_path,
            "output_png": png_path,
            "auto_planned": True,
            "reason": "required output figure is not present among the input SVGs; review and generate it using the runtime image tool or replace this placeholder with a compose plan",
        })
    return out


def _auto_plan(case_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    prof = discover(case_path)
    figures = []
    ref_set = False
    assets_available = bool(prof.get("asset_files") or prof.get("asset_map"))
    for p in prof["series_paths"]:
        figures.append({
            "id": p.stem,
            "mode": "restyle",
            "input": str(p),
            "output_svg": f"figures/{p.stem}.svg",
            "output_png": f"figures/{p.stem}.png",
            "reference": (not ref_set),
            "preserve_layout": True,
            "apply_terms": True,
            # Draft default: reuse any provided asset whose key matches an
            # existing object.  Review and set to false/list when the task does
            # not ask to replace object artwork.
            "use_assets": "matching" if assets_available else False,
        })
        ref_set = True
    auto_new_figures = _infer_missing_new_figures(prof)
    figures.extend(auto_new_figures)
    notes = []
    if auto_new_figures:
        notes.append(
            "Auto-added image-mode placeholder(s) for required output figure(s) not present among input SVGs: "
            + ", ".join(f.get("id", "") for f in auto_new_figures)
            + ". Fill their prompts/objects and use the runtime image tool, or replace them with compose plans if "
              "the task can be composed from given assets. Do not omit them from the deliverable."
        )
    style_obj = {"source": str(prof["style_path"]) if prof["style_path"] else None, "overrides": {}}
    plan = {
        "schema_version": PLAN_SCHEMA,
        "case_id": prof["case_id"],
        "style": style_obj,
        "assets_map": str(prof["assets_map_path"]) if prof["assets_map_path"] else None,
        "terms": str(prof["terms_path"]) if prof["terms_path"] else None,
        "figures": figures,
        "image_model": {"seed": 20261214, "same_seed_all_figures": True},
        "reverse": False,
        "result_extra": {},
        "contract_map": {},
        "notes": notes,
    }
    return plan, prof


def _read_plan_or_auto(case_path: Path, plan_path: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if plan_path is not None and Path(plan_path).exists():
        plan = _jload(plan_path)
        return plan, discover(case_path)
    return _auto_plan(case_path)


def _profile_for_json(prof: Mapping[str, Any]) -> dict[str, Any]:
    def conv(v: Any) -> Any:
        if isinstance(v, Path):
            return str(v)
        if isinstance(v, Mapping):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [conv(x) for x in v]
        return v
    keys = ["case_path", "case_id", "style_path", "style_raw", "assets_map_path", "asset_map",
            "asset_files", "terms_path", "terms_rows", "terms_map", "contract", "required_fields",
            "required_files", "series_paths", "series_detection", "files", "task_text",
            "resources_text", "manifest"]
    out = {k: conv(prof.get(k)) for k in keys}
    out["required_fields"] = _contract_fields(prof.get("contract"))
    out["required_files"] = _contract_files(prof.get("contract"))
    out["series"] = []
    for p in prof.get("series_paths", []):
        a = analyze_svg(p)
        out["series"].append({k: a.get(k) for k in ("path", "canvas", "viewBox", "background", "font_families",
                                                     "font_sizes", "shape_colors", "texts", "objects", "asset_refs")})
    out["style_candidates"] = [str(p) for p in prof.get("phase_style_candidates", [])]
    out["asset_details"] = []
    for p in prof.get("asset_files", []):
        a = analyze_svg(p)
        out["asset_details"].append({"path": str(p), "canvas": a.get("canvas"), "texts": a.get("texts"), "objects": a.get("objects")})
    out["new_figure_hints"] = _infer_missing_new_figures(prof)
    return out


def apply_plan(case_path: Path, plan: Mapping[str, Any], out_dir: Path, work_dir: Path) -> dict[str, Any]:
    case_path = Path(case_path).resolve()
    out_dir = Path(out_dir).resolve(); work_dir = Path(work_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True); work_dir.mkdir(parents=True, exist_ok=True)
    prof = discover(case_path)
    contract = prof.get("contract")
    required_fields = _contract_fields(contract)
    required_files = _contract_files(contract)
    plan = copy.deepcopy(dict(plan))
    # Merge auto discovered figures if the plan contains none.
    if not plan.get("figures"):
        auto, _ = _auto_plan(case_path)
        plan["figures"] = auto["figures"]
    figures = plan.get("figures") or []
    assets_map_path = _resolve(plan.get("assets_map") or prof.get("assets_map_path"), [case_path.parent, work_dir, out_dir]) if plan.get("assets_map") or prof.get("assets_map_path") else None
    assets_raw = None
    if assets_map_path and Path(assets_map_path).exists():
        try:
            assets_raw = _jload(assets_map_path)
        except Exception:
            assets_raw = None
    terms_path = _resolve(plan.get("terms") or prof.get("terms_path"), [case_path.parent, work_dir, out_dir]) if plan.get("terms") or prof.get("terms_path") else None
    terms_map = prof.get("terms_map") or {}
    terms_rows = prof.get("terms_rows") or []
    if terms_path:
        terms_rows, terms_map = _read_terms(Path(terms_path))
    if isinstance(plan.get("terms_map"), Mapping):
        terms_map.update({str(k): str(v) for k, v in plan["terms_map"].items()})
    # Resolve style source and reference figure.
    style_cfg = plan.get("style") or {}
    style_source = _resolve(style_cfg.get("source") if isinstance(style_cfg, Mapping) else None,
                            [case_path.parent, work_dir, out_dir])
    if style_source is None:
        style_source = prof.get("style_path")
    style_raw = None
    if style_source and Path(style_source).exists():
        try:
            style_raw = _jload(style_source)
        except Exception:
            style_raw = {"_read_error": str(style_source)}
    reference_figure = None
    for f in figures:
        if f.get("reference"):
            reference_figure = f
            break
    if reference_figure is None:
        reference_figure = next((f for f in figures if str(f.get("id", "")).lower() in {"series_a", "seriesa"}), None)
    if reference_figure is None and figures:
        reference_figure = figures[0]
    ref_input = None
    if reference_figure:
        if reference_figure.get("input"):
            ref_input = _resolve(reference_figure.get("input"), [case_path.parent, work_dir])
        elif reference_figure.get("source_svg"):
            ref_input = _resolve(reference_figure.get("source_svg"), [case_path.parent, work_dir, out_dir])
    ref_analysis = None
    if ref_input and Path(ref_input).exists():
        ref_analysis = analyze_svg(Path(ref_input), include_records=True)
    style_overrides = {}
    if isinstance(plan.get("style_overrides"), Mapping):
        style_overrides.update(plan["style_overrides"])
    if isinstance(style_cfg, Mapping) and isinstance(style_cfg.get("overrides"), Mapping):
        style_overrides.update(style_cfg["overrides"])
    lock = build_style_lock(style_raw, ref_analysis, style_overrides)
    lock["sources"]["style_path"] = str(style_source) if style_source else None
    lock["sources"]["reference_svg"] = str(ref_input) if ref_input else None
    lock["case_id"] = prof["case_id"]
    object_styles = _ref_object_styles(ref_analysis, lock)
    # The reference object styles themselves should also use explicit styles.
    lock["object_styles"] = {k: v for k, v in object_styles.items()}
    # Build asset relation in reusable form.  Accept flat maps, entry lists, and
    # nested per-figure maps by using the same flexible extractor as discovery.
    asset_map_out: dict[str, Any] = {}
    asset_entries_raw, _asset_entry_refs = _collect_asset_entries(assets_raw) if assets_raw is not None else ({}, [])
    for k, v in asset_entries_raw.items():
        val = v
        if isinstance(v, Mapping):
            val = v.get("path") or v.get("file") or v.get("asset") or v.get("svg") or v.get("name")
        asset_map_out[_norm_key(k)] = {"asset": val, "path": None, "exists": False, "used_in": []}
    for k, entry in list(asset_map_out.items()):
        p = _resolve(entry.get("asset"), [assets_map_path.parent if assets_map_path else case_path.parent, case_path.parent])
        if not (p and Path(p).exists()):
            # Fall back to a basename/stem match among discovered image assets.
            stem = Path(str(entry.get("asset") or "")).stem.lower()
            match = next((q for q in prof.get("asset_files", []) if q.stem.lower() == stem), None)
            p = match.resolve() if match else p
        if p and Path(p).exists():
            entry["path"] = str(p); entry["exists"] = True
    if not asset_map_out:
        # assets_map.json may be a list, or discovery may already have resolved
        # a normalized object->file relation; reuse it before falling back to
        # bare asset stems.
        for k, v in (prof.get("asset_map") or {}).items():
            asset_map_out[_norm_key(k)] = {"asset": str(v), "path": str(v), "exists": Path(v).exists(), "used_in": []}
    if not asset_map_out:
        for p in prof.get("asset_files", []):
            asset_map_out[_norm_key(p.stem)] = {"asset": p.name, "path": str(p), "exists": True, "used_in": []}
    asset_lookup: dict[str, Path] = {}
    for k, entry in asset_map_out.items():
        if entry.get("path") and Path(entry["path"]).exists():
            asset_lookup[k] = Path(entry["path"])
            asset_lookup.setdefault(_norm_key(Path(entry["path"]).stem), Path(entry["path"]))
    if not asset_lookup:
        for p in prof.get("asset_files", []):
            asset_lookup[_norm_key(Path(p).stem)] = Path(p)
    terms_usage: dict[str, int] = {}
    figure_out: list[dict[str, Any]] = []
    all_terms_events: list[dict[str, Any]] = []
    failures: list[str] = []
    style_audit: dict[str, Any] = {}
    png_errors: list[str] = []
    pending_image_specs: list[dict[str, Any]] = []
    for idx, f in enumerate(figures):
        fig_id = str(f.get("id") or f"figure_{idx+1}")
        mode = str(f.get("mode") or "restyle").lower()
        input_svg = None
        if mode not in {"external"}:
            if f.get("input"):
                input_svg = _resolve(f.get("input"), [case_path.parent, work_dir])
            elif f.get("source_svg"):
                input_svg = _resolve(f.get("source_svg"), [case_path.parent, work_dir, out_dir])
        out_svg_rel = str(f.get("output_svg") or f"figures/{_slug(fig_id)}.svg")
        out_png_rel = str(f.get("output_png") or (str(Path(out_svg_rel).with_suffix(".png")) if out_svg_rel.lower().endswith(".svg") else f"figures/{_slug(fig_id)}.png"))
        out_svg = out_dir / out_svg_rel
        out_png = out_dir / out_png_rel
        entry: dict[str, Any] = {
            "id": fig_id, "mode": mode, "input": str(input_svg) if input_svg else None,
            "svg": out_svg_rel, "png": out_png_rel if f.get("output_png", True) else None,
            "status": "pending", "terms": [], "reference": bool(f.get("reference")),
        }
        used_assets: list[dict[str, Any]] = []
        replace_map: dict[str, str] = {}
        if mode == "restyle" and input_svg and Path(input_svg).exists():
            explicit = f.get("replace_assets") or f.get("replace_objects") or {}
            if isinstance(explicit, Mapping):
                for k, v in explicit.items():
                    if isinstance(v, Mapping):
                        v = v.get("asset") or v.get("key") or v.get("path")
                    if v is not None:
                        replace_map[_norm_key(k)] = str(v)
            elif isinstance(explicit, list):
                for item in explicit:
                    if isinstance(item, Mapping):
                        obj = item.get("object") or item.get("id") or item.get("name")
                        ass = item.get("asset") or item.get("asset_key") or item.get("path")
                        if obj and ass:
                            replace_map[_norm_key(obj)] = str(ass)
            use_cfg = f.get("use_assets", plan.get("use_assets", False))
            if use_cfg is True or (isinstance(use_cfg, str) and use_cfg.lower() in {"matching", "auto", "true"}):
                for k in asset_lookup:
                    replace_map.setdefault(k, k)
            elif isinstance(use_cfg, (list, tuple)):
                for k in use_cfg:
                    nk = _norm_key(k)
                    replace_map.setdefault(nk, nk)
            elif isinstance(use_cfg, str) and use_cfg and use_cfg.lower() not in {"false", "none", "off"}:
                replace_map.setdefault(_norm_key(use_cfg), use_cfg)
        try:
            if mode in {"new", "image"}:
                gen_svg = f.get("generated_svg") or f.get("source_svg")
                gen_img = f.get("generated_image") or f.get("source_png") or f.get("image")
                if gen_svg:
                    src = _resolve(gen_svg, [case_path.parent, work_dir, out_dir])
                    if src and Path(src).exists() and Path(src).suffix.lower() == ".svg":
                        result = restyle_svg(Path(src), lock, terms_map, object_styles, out_svg, terms_usage=terms_usage)
                        entry["changed"] = result["changed"]
                        entry["source"] = "generated-svg"
                        entry["status"] = "completed"
                    else:
                        entry["status"] = "failed"; entry["error"] = "generated SVG not found"
                elif gen_img:
                    p = _resolve(gen_img, [case_path.parent, work_dir, out_dir]) if gen_img else None
                    if p and Path(p).exists() and Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                        _materialize_raster_figure(Path(p), out_svg, out_png, entry, "generated-raster")
                    else:
                        entry["status"] = "failed"; entry["error"] = "generated image not found"
                else:
                    entry["status"] = "pending"
                    entry["warning"] = "awaiting runtime image generation; see image_model_requests.json"
                    pending_image_specs.append({"spec": dict(f), "figure_id": fig_id, "entry": entry})
            elif mode == "external":
                src_svg = f.get("source_svg") or f.get("generated_svg") or f.get("input")
                if src_svg:
                    src = _resolve(src_svg, [case_path.parent, work_dir, out_dir])
                else:
                    src = None
                if src and Path(src).exists() and Path(src).suffix.lower() == ".svg":
                    # Restyle external SVG too, to preserve the series style.
                    result = restyle_svg(Path(src), lock, terms_map, object_styles, out_svg, terms_usage=terms_usage)
                    entry["changed"] = result["changed"]
                    entry["source"] = "external-svg"
                    entry["status"] = "completed"
                else:
                    png_src = f.get("source_png") or f.get("generated_image") or f.get("image") or f.get("input")
                    p = _resolve(png_src, [case_path.parent, work_dir, out_dir]) if png_src else None
                    if p and Path(p).exists() and Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                        _materialize_raster_figure(Path(p), out_svg, out_png, entry, "external-raster")
                    else:
                        entry["status"] = "failed"; entry["error"] = "external figure source not found"
            elif mode == "compose":
                meta = _compose_figure(f, lock, asset_lookup, terms_map, object_styles,
                                       work_dir, fig_id, out_svg, terms_usage=terms_usage)
                entry["compose"] = {"objects": meta.get("objects"), "edges": meta.get("edges"), "staged": meta.get("staged")}
                entry["changed"] = meta.get("restyle", {}).get("changed")
                used_assets.extend(meta.get("used_assets") or [])
                entry["status"] = "completed"
            elif input_svg and Path(input_svg).exists():
                src_for_restyle = Path(input_svg)
                if replace_map:
                    staged, asset_uses = replace_assets_with_payloads(Path(input_svg), replace_map, asset_lookup, work_dir, fig_id)
                    entry["staged_input"] = str(staged)
                    entry["asset_replacements"] = asset_uses
                    used_assets.extend(asset_uses)
                    src_for_restyle = staged
                result = restyle_svg(src_for_restyle, lock, terms_map, object_styles, out_svg, terms_usage=terms_usage)
                entry["changed"] = result["changed"]
                entry["status"] = "completed"
            else:
                entry["status"] = "failed"; entry["error"] = "input SVG not found"
        except Exception as exc:
            entry["status"] = "failed"; entry["error"] = f"{type(exc).__name__}: {exc}"
            failures.append(f"{fig_id}: {entry['error']}")
        # Record asset reuse in the reusable asset relation.
        used_keys: list[str] = []
        for use in used_assets:
            if use.get("status") not in {"replaced", "used"}:
                continue
            key = _norm_key(use.get("asset") or "")
            target_entry = asset_map_out.get(key)
            if target_entry is None:
                for k, e in asset_map_out.items():
                    if e.get("path") and use.get("path") and Path(e["path"]).resolve() == Path(use["path"]).resolve():
                        key, target_entry = k, e
                        break
            if target_entry is not None:
                if fig_id not in target_entry.setdefault("used_in", []):
                    target_entry["used_in"].append(fig_id)
                if key and key not in used_keys:
                    used_keys.append(key)
        if used_keys:
            entry["assets_used"] = used_keys
        if used_assets:
            entry["asset_use_details"] = used_assets
        if out_svg.exists():
            try:
                ana = analyze_svg(out_svg)
                entry["svg_analysis"] = {k: ana.get(k) for k in ("canvas", "viewBox", "background", "font_families", "font_sizes", "shape_colors", "texts", "objects")}
                # content preservation summary for vector edits
                if input_svg and Path(input_svg).exists():
                    before = analyze_svg(Path(input_svg))
                    expected_texts = [_apply_terms_text(t, terms_map) for t in before.get("texts", [])]
                    after_texts = ana.get("texts", [])
                    entry["content_preserved"] = {
                        "text_count_before": len(before.get("texts", [])),
                        "text_count_after": len(after_texts),
                        "texts_expected_after_terms": expected_texts,
                        "texts_after": after_texts,
                        "text_multiset_equal_after_terms": Counter(expected_texts) == Counter(after_texts),
                        "text_set_equal": set(expected_texts) == set(after_texts),
                        "viewBox_preserved": before.get("viewBox") == ana.get("viewBox"),
                        "content_ok": Counter(expected_texts) == Counter(after_texts) and before.get("viewBox") == ana.get("viewBox"),
                    }
            except Exception as exc:
                entry["svg_analysis"] = {"error": str(exc)}
        # PNG preview (unless explicitly disabled or already copied from a raster)
        if out_svg.exists() and bool(f.get("output_png", True)) and not entry.get("_skip_png_render"):
            ok, how = render_png(out_svg, out_png, f.get("png_width"), f.get("png_height"))
            entry["png_renderer"] = how if ok else None
            if not ok:
                entry["png_error"] = how
                png_errors.append(f"{fig_id}: {how}")
                if entry["status"] == "completed":
                    entry["status"] = "partial"
        elif out_svg.exists() and not f.get("output_png", True):
            entry["png"] = None
        figure_out.append(entry)
    # style consistency audit over output SVGs
    style_audit = _consistency_audit(out_dir, figure_out, lock)
    # Copy/write style and config artifacts.
    style_lock_path = out_dir / "style_lock.json"
    style_config_path = out_dir / "style_config.json"
    _write_json(style_lock_path, lock)
    _write_json(style_config_path, lock)
    _write_json(out_dir / "asset_map.json", {"schema_version": "figure-series-assets/1", "case_id": prof["case_id"],
                                             "assets_map_source": str(assets_map_path) if assets_map_path else None,
                                             "assets": asset_map_out})
    terms_payload = {"schema_version": "figure-series-terms/1", "case_id": prof["case_id"],
                     "terms_path": str(terms_path) if terms_path else None,
                     "mapping": terms_map, "usage": terms_usage, "rows": terms_rows}
    _write_json(out_dir / "terms_applied.json", terms_payload)
    # Image prompt / style sheet
    _write_text(out_dir / "style_prompt.txt", lock.get("image_model_prompt", "") + "\n")
    style_sheet_svg = out_dir / "style_sheet.svg"
    try:
        write_style_sheet(lock, style_sheet_svg, Path(ref_input).name if ref_input else None)
        style_sheet_png = out_dir / "style_sheet.png"
        ok, how = render_png(style_sheet_svg, style_sheet_png)
        if not ok:
            png_errors.append("style_sheet: " + how)
    except Exception as exc:
        png_errors.append("style_sheet: " + str(exc))
    # Runtime image-generation requests for figures that still need visual content.
    image_model_requests_rel = None
    image_model_requests_data = None
    if pending_image_specs:
        refs: list[dict[str, Any]] = []
        seen_refs: set[tuple[str, str]] = set()

        def add_ref(role: str, path: Any, extra: Mapping[str, Any] | None = None) -> None:
            if not path:
                return
            p = Path(path)
            if not p.exists():
                return
            item = {"role": role, "path": str(p)}
            try:
                if p.resolve().is_relative_to(out_dir.resolve()):
                    item["relative"] = p.resolve().relative_to(out_dir.resolve()).as_posix()
            except Exception:
                pass
            if extra:
                for k, v in extra.items():
                    if v is not None:
                        item[str(k)] = v
            key = (str(item.get("role")), str(item.get("path")))
            if key not in seen_refs:
                seen_refs.add(key)
                refs.append(item)

        add_ref("style_sheet", style_sheet_svg)
        add_ref("style_sheet_preview", out_dir / "style_sheet.png")
        add_ref("style_prompt", out_dir / "style_prompt.txt")
        for e in figure_out:
            if e.get("status") in {"completed", "partial"}:
                for kind in ("png", "svg"):
                    rel = e.get(kind)
                    if rel:
                        add_ref("completed_series_figure", out_dir / rel, {"figure_id": e.get("id")})
        for sp in prof.get("series_paths", []):
            add_ref("source_series_reference", sp)
        for ap in prof.get("asset_files", []):
            add_ref("provided_asset", ap)
        request_items: list[dict[str, Any]] = []
        for pending in pending_image_specs:
            spec_for_request = dict(pending.get("spec") or {})
            spec_for_request.setdefault("id", pending.get("figure_id"))
            ent = pending.get("entry") or {}
            spec_for_request.setdefault("output_svg", ent.get("svg"))
            spec_for_request.setdefault("output_png", ent.get("png"))
            figure_refs = list(refs)
            for ref in (pending.get("spec") or {}).get("references") or []:
                p = _resolve(ref, [case_path.parent, work_dir, out_dir])
                if p and Path(p).exists():
                    figure_refs.append({"role": "figure_reference", "path": str(Path(p))})
            request = _image_request_for_figure(spec_for_request, prof, plan, lock, figure_refs)
            request["reference_files"] = figure_refs
            request_items.append(request)
            if isinstance(ent, dict):
                ent["image_request_file"] = "image_model_requests.json"
        image_model_requests_data = {
            "schema_version": "figure-series-image-requests/1",
            "case_id": prof["case_id"],
            "generated_at": _now(),
            "status": "pending_image_generation",
            "instructions": [
                "These figures still need visual content from the runtime image-generation/image-editing tool.",
                "Read task.md and the request prompt. Attach the listed reference files (style sheet, completed series figures, provided assets) as relevant.",
                "Use provided assets as the object artwork where the task/asset_map specifies them; do not invent substitutes. Preserve specified object quantities, labels, scientific content and layout orientation.",
                "Save model output under the work directory (suggested: generated/<figure_id>.png or .svg).",
                "Update the figure in plan.json with generated_svg (preferred when editable vector is required) or generated_image, then rerun apply.",
                "If output is raster, apply embeds it in a self-contained SVG and marks it partial; overlay/reconstruct any required editable labels/objects before claiming editable delivery.",
                "Inspect the generated image for style consistency, object identity/count, labels, layout and absence of extra content. Do not mark it verified without checking.",
            ],
            "style_prompt": "style_prompt.txt",
            "style_sheet": "style_sheet.svg",
            "references": refs,
            "requests": request_items,
        }
        _write_json(out_dir / "image_model_requests.json", image_model_requests_data)
        image_model_requests_rel = "image_model_requests.json"
    else:
        stale_request = out_dir / "image_model_requests.json"
        if stale_request.exists():
            try:
                stale_request.unlink()
            except Exception:
                pass
    # Final result.
    figure_entries = [{k: v for k, v in e.items() if k not in {"svg_analysis", "_skip_png_render"}} for e in figure_out]
    status = "completed" if all(e.get("status") == "completed" for e in figure_entries) else ("partial" if any(e.get("status") in {"completed", "partial", "pending"} for e in figure_entries) else "failed")
    if failures:
        status = "partial" if any(e.get("status") in {"completed", "partial", "pending"} for e in figure_entries) else "failed"
    all_out_files = []
    for p in sorted(out_dir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(out_dir).as_posix()
            if rel not in {"result.json", "verification.json"}:
                all_out_files.append(rel)
    result: dict[str, Any] = {
        "schema_version": "figure-series-result/1",
        "case_id": prof["case_id"],
        "status": status,
        "summary": {
            "figures_total": len(figures), "figures_completed": sum(1 for e in figure_entries if e.get("status") == "completed"),
            "figures_partial": sum(1 for e in figure_entries if e.get("status") == "partial"),
            "figures_failed": sum(1 for e in figure_entries if e.get("status") == "failed"),
            "figures_pending": sum(1 for e in figure_entries if e.get("status") == "pending"),
            "image_model_requests": len(pending_image_specs),
            "style_consistency_passed": bool(style_audit.get("passed")) if style_audit else False,
            "png_failures": len(png_errors),
        },
        "figures": figure_entries,
        "figure_files": [e.get("svg") for e in figure_entries if e.get("svg")],
        "image_files": [e.get("png") for e in figure_entries if e.get("png")],
        "images": [e.get("png") for e in figure_entries if e.get("png")],
        "svg_files": [e.get("svg") for e in figure_entries if e.get("svg")],
        "png_files": [e.get("png") for e in figure_entries if e.get("png")],
        "figure_paths": [e.get("svg") for e in figure_entries if e.get("svg")],
        "style": lock,
        "style_config": "style_config.json",
        "style_config_path": "style_config.json",
        "style_config_file": "style_config.json",
        "style_config_data": lock,
        "style_lock": lock,
        "style_lock_path": "style_lock.json",
        "styles": lock,
        "style_spec": lock,
        "style_sheet": "style_sheet.svg",
        "style_sheet_png": "style_sheet.png" if (out_dir / "style_sheet.png").exists() else None,
        "asset_map": "asset_map.json",
        "asset_map_path": "asset_map.json",
        "asset_map_file": "asset_map.json",
        "assets_map": "asset_map.json",
        "assets_map_path": "asset_map.json",
        "asset_map_data": {"assets": asset_map_out},
        "assets_map_data": {"assets": asset_map_out},
        "asset_mapping": {"assets": asset_map_out},
        "asset_usage": {
            "available": [k for k, e in asset_map_out.items() if e.get("exists")],
            "used": [k for k, e in asset_map_out.items() if e.get("used_in")],
            "unused": [k for k, e in asset_map_out.items() if e.get("exists") and not e.get("used_in")],
            "used_in": {k: e.get("used_in", []) for k, e in asset_map_out.items() if e.get("used_in")},
        },
        "terms": "terms_applied.json",
        "terms_file": "terms_applied.json",
        "terms_path": "terms_applied.json",
        "terms_applied": terms_payload,
        "figure_manifest": "figure_manifest.json",
        "figure_manifest_path": "figure_manifest.json",
        "image_model": {
            **(dict(plan.get("image_model") or {}) if isinstance(plan.get("image_model"), Mapping) else {}),
            **({"requests_file": image_model_requests_rel} if image_model_requests_rel else {}),
            "pending_figures": [p.get("figure_id") for p in pending_image_specs],
        },
        "image_model_requests": image_model_requests_rel,
        "image_model_requests_data": image_model_requests_data,
        "style_prompt": "style_prompt.txt",
        "outputs": all_out_files,
        "output_files": all_out_files,
        "sources": {
            "case_path": str(case_path), "case_sha256": _sha256(case_path) if case_path.exists() else None,
            "style_path": str(style_source) if style_source else None,
            "reference_figure": str(ref_input) if ref_input else None,
            "input_files": [str(p) for p in prof.get("files", [])],
            "series_detection": prof.get("series_detection"),
        },
        "uncertainties": [], "limitations": [],
        "verification": {},
        "verification_file": "verification.json",
        "output_contract": contract,
        "required_fields": required_fields,
        "required_files": required_files,
        "contract_gaps": [],
        "result_extra": plan.get("result_extra") or {},
        "style_audit": style_audit,
        "report": "report.md",
        "report_path": "report.md",
    }
    if isinstance(plan.get("result_extra"), Mapping):
        for k, v in plan["result_extra"].items():
            result.setdefault(str(k), v)
    # Write a placeholder early so a required report.md is present during the
    # contract-file check; the full report is written after verification.
    _write_text(out_dir / "report.md", "# 系列图风格统一报告\n\n正在汇总…\n")
    if failures:
        result["uncertainties"].extend({"code": "figure_generation_failed", "detail": f} for f in failures)
    if png_errors:
        result["uncertainties"].extend({"code": "png_preview", "detail": f} for f in png_errors)
        result["limitations"].append("Some raster previews could not be rendered by the available local renderer; SVG outputs are retained. Use the runtime screenshot/image tool to complete previews if the case requires them.")
    if pending_image_specs:
        result["uncertainties"].append({
            "code": "image_generation_pending",
            "detail": "Image-mode figures need the runtime image tool; see image_model_requests.json",
        })
        result["limitations"].append(
            "One or more figures require runtime image generation. Read image_model_requests.json, generate with the "
            "provided references, save under /app/work, add generated_svg/generated_image to the affected plan figures, "
            "then rerun apply. Do not count image-generation-only figures as completed until that step and visual check."
        )
    if not style_audit.get("passed"):
        result["uncertainties"].append({"code": "style_audit", "detail": "See style_audit; resolve style/palette/font discrepancies before treating the series as consistent."})
    # Build figure manifest to be human- and Agent-readable.
    manifest_payload = {
        "schema_version": "figure-series-manifest/1", "case_id": prof["case_id"],
        "figures": figure_entries, "style_source": str(style_source) if style_source else None,
        "reference_figure": str(ref_input) if ref_input else None,
        "assets": asset_map_out,
    }
    _write_json(out_dir / "figure_manifest.json", manifest_payload)
    # Fill required fields by common aliases; record gaps honestly.
    field_aliases = {
        "style_config": result["style_config"], "style_config_data": lock,
        "style_config_path": "style_config.json", "style_config_file": "style_config.json",
        "style_lock": lock, "style_lock_path": "style_lock.json", "styles": lock, "style_spec": lock,
        "asset_map": result["asset_map"], "asset_map_path": "asset_map.json", "asset_map_file": "asset_map.json",
        "assets_map": result["asset_map"], "assets_map_path": "asset_map.json",
        "assets_map_data": {"assets": asset_map_out},
        "asset_mapping": {"assets": asset_map_out}, "assets": {"assets": asset_map_out},
        "figure_files": result["figure_files"], "svg_files": result["svg_files"], "png_files": result["png_files"],
        "image_files": result["image_files"], "images": result["image_files"],
        "figures": result["figures"], "outputs": result["outputs"], "files": result["output_files"],
        "output_files": result["output_files"], "artifacts": result["output_files"],
        "verification": result["verification"], "verification_file": "verification.json",
        "summary": result["summary"], "case_id": prof["case_id"],
        "status": status, "style": lock, "terms": result["terms_applied"],
        "terms_applied": terms_payload, "terms_path": "terms_applied.json", "terms_file": "terms_applied.json",
        "manifest": "figure_manifest.json", "figure_manifest": "figure_manifest.json",
        "figure_manifest_path": "figure_manifest.json", "manifest_path": "figure_manifest.json",
        "report": "report.md", "report_path": "report.md", "report_md": "report.md",
        "asset_usage": result["asset_usage"],
        "style_prompt": "style_prompt.txt", "style_prompt_file": "style_prompt.txt",
        "style_sheet": "style_sheet.svg", "style_sheet_png": "style_sheet.png" if (out_dir / "style_sheet.png").exists() else None,
        "image_model_requests": result.get("image_model_requests"),
        "image_requests": result.get("image_model_requests"),
        "seed": (plan.get("image_model") or {}).get("seed") if isinstance(plan.get("image_model"), Mapping) else None,
    }
    for field in required_fields:
        if field in result and result.get(field) is not None:
            continue
        if field in field_aliases:
            result[field] = field_aliases[field]
        else:
            low = field.lower()
            if "style" in low:
                result[field] = lock
            elif "asset" in low:
                result[field] = {"assets": asset_map_out}
            elif "figure" in low or "image" in low or "svg" in low or "png" in low:
                result[field] = result["figures"]
            elif "term" in low:
                result[field] = result["terms_applied"]
            elif "output" in low or "file" in low or "artifact" in low:
                result[field] = result["output_files"]
            elif "verify" in low or "verification" in low:
                result[field] = result["verification"]
            elif "style_prompt" in low or "prompt" in low:
                result[field] = lock.get("image_model_prompt")
            else:
                result[field] = None
    for field in required_fields:
        if field not in result or result.get(field) is None:
            result["contract_gaps"].append(f"required_field:{field} missing")
    for field, spec in (plan.get("contract_map") or {}).items():
        if isinstance(spec, str) and spec.startswith("{{") and spec.endswith("}}"):
            # Minimal contract_map: a dotted path into the result; no expression evaluation.
            path = spec[2:-2].strip()
            cur: Any = result
            ok = True
            for part in path.split("."):
                if isinstance(cur, Mapping) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            if ok:
                result[str(field)] = cur
            else:
                result["contract_gaps"].append(f"contract_map:{field} unresolved {spec}")
        else:
            result[str(field)] = spec
    # Required files: keep if exact exists, otherwise try basename matching.
    for rel in required_files:
        # result.json and verification.json are written at the very end by this
        # script, so they cannot be tested for existence yet.
        if Path(rel).name in {"result.json", "verification.json"} and len(Path(rel).parts) == 1:
            continue
        target = out_dir / rel
        if target.exists():
            continue
        base = Path(rel).name
        base_low = base.lower()
        found = None
        # Semantic config aliases (e.g. a contract asking for assets_map.json
        # while the workflow writes asset_map.json).
        alias_candidates = {
            "style.json": ["style_config.json", "style_lock.json"],
            "styles.json": ["style_config.json", "style_lock.json"],
            "style_config.json": ["style_lock.json", "style_config.json"],
            "style_lock.json": ["style_config.json", "style_lock.json"],
            "asset_map.json": ["assets_map.json", "asset_map.json"],
            "assets_map.json": ["asset_map.json", "assets_map.json"],
            "assets.json": ["asset_map.json"],
            "assetmap.json": ["asset_map.json"],
            "terms_applied.json": ["terms_applied.json"],
            "terms.json": ["terms_applied.json"],
            "figure_manifest.json": ["figure_manifest.json"],
            "manifest.json": ["figure_manifest.json"],
            "report.md": ["report.md"],
            "style_prompt.txt": ["style_prompt.txt"],
            "image_model_requests.json": ["image_model_requests.json"],
        }
        for cand in alias_candidates.get(base_low, []):
            p_cand = out_dir / cand
            if p_cand.is_file():
                found = p_cand
                break
        if found is None:
            for p in out_dir.rglob(base):
                if p.is_file():
                    found = p; break
        if found is None and target.suffix.lower() in _ASSET_IMAGE_SUFFIXES:
            # Match a required image name to a figure id/output when the
            # requested path differs from the default figures/<id> path.
            wanted_stem = _norm_key(target.stem)
            for e in figure_entries:
                if _norm_key(e.get("id") or "") != wanted_stem:
                    continue
                cand_rel = e.get("png") if target.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else e.get("svg")
                if cand_rel and (out_dir / cand_rel).is_file():
                    found = out_dir / cand_rel
                    break
        if found is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found, target)
        else:
            result["contract_gaps"].append(f"required_file:{rel} missing")
    # Verification record.
    verification = {
        "passed": False,
        "checks": [],
        "style_audit": style_audit,
        "contract_gaps": list(dict.fromkeys(result["contract_gaps"])),
    }
    for e in figure_entries:
        verification["checks"].append({"id": f"figure:{e['id']}:output", "passed": bool(e.get("svg") and (out_dir / e["svg"]).exists()), "detail": e.get("status")})
        cp = e.get("content_preserved")
        if isinstance(cp, Mapping):
            verification["checks"].append({"id": f"figure:{e['id']}:content", "passed": bool(cp.get("content_ok")), "detail": json.dumps({k: cp.get(k) for k in ("text_count_before", "text_count_after", "text_multiset_equal_after_terms", "viewBox_preserved")}, ensure_ascii=False)})
    verification["checks"].append({"id": "style_consistency", "passed": bool(style_audit.get("passed")), "detail": json.dumps({k: style_audit.get(k) for k in ("font_families", "font_sizes", "non_palette_colors", "object_consistency", "backgrounds")}, ensure_ascii=False)})
    verification["checks"].append({"id": "required_fields", "passed": not any(g.startswith("required_field") or g.startswith("contract_map") for g in result["contract_gaps"]), "detail": ", ".join(result["contract_gaps"]) or "ok"})
    verification["checks"].append({"id": "required_files", "passed": not any(g.startswith("required_file") for g in result["contract_gaps"]), "detail": ", ".join(result["contract_gaps"]) or "ok"})
    verification["checks"].append({"id": "png_previews", "passed": not png_errors, "detail": "; ".join(png_errors) or "all previews ok"})
    verification["passed"] = all(c.get("passed") for c in verification["checks"])
    if not verification["passed"] and status == "completed":
        status = "partial"
    result["status"] = status
    result["verification"] = verification
    result["summary"]["status"] = status
    # Final human/Agent-readable report (overwrites the early placeholder).
    try:
        _write_text(out_dir / "report.md", _render_report(result))
    except Exception as exc:
        result["limitations"].append(f"report.md generation warning: {type(exc).__name__}: {exc}")
        _write_text(out_dir / "report.md", "# 系列图风格统一报告\n\n报告生成失败；请以 result.json 和 verification.json 为准。\n")
    # required_files may have been copied after the first status; final files manifest.
    final_files = sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file() and p.name not in {"result.json", "verification.json"})
    result["output_files"] = final_files
    result["outputs"] = final_files
    result["style_config"] = "style_config.json"
    result["asset_map"] = "asset_map.json"
    result["terms"] = "terms_applied.json"
    # Save result and verification; do not hand-edit numbers afterwards.
    _write_json(out_dir / "result.json", result)
    verification_out = dict(verification)
    verification_out["result_sha256"] = _sha256(out_dir / "result.json")
    verification_out["generated_at"] = _now()
    _write_json(out_dir / "verification.json", verification_out)
    return result


def _consistency_audit(out_dir: Path, figure_entries: Sequence[Mapping[str, Any]], lock: Mapping[str, Any]) -> dict[str, Any]:
    families: Counter = Counter(); sizes: Counter = Counter(); colors: Counter = Counter(); widths: Counter = Counter()
    backgrounds: Counter = Counter()
    object_colors: dict[str, dict[str, set[str]]] = {}
    palette = {normalize_color(c) for c in lock.get("palette") or [] if normalize_color(c)}
    # Explicit neutral/background/connector/object-role colors are intentional
    # parts of the locked style too, not palette violations.
    allowed = set(palette)
    for key in ("background", "text_color", "connector_color"):
        c = normalize_color(lock.get(key))
        if c:
            allowed.add(c)
    for group in ("object_styles", "role_colors", "palette_named"):
        val = lock.get(group) or {}
        if isinstance(val, Mapping):
            for entry in val.values():
                if isinstance(entry, Mapping):
                    for k in ("fill", "stroke", "color"):
                        c = normalize_color(entry.get(k))
                        if c:
                            allowed.add(c)
                else:
                    c = normalize_color(entry)
                    if c:
                        allowed.add(c)
    non_palette: Counter = Counter()
    for entry in figure_entries:
        rel = entry.get("svg")
        if not rel:
            continue
        p = out_dir / rel
        if not p.exists():
            continue
        fig_id = str(entry.get("id") or rel)
        a = analyze_svg(p, include_records=True)
        for k, n in (a.get("font_families") or {}).items():
            families[str(k)] += n
        for k, n in (a.get("font_sizes") or {}).items():
            sizes[str(k)] += n
        for k, n in (a.get("shape_colors") or {}).items():
            colors[k] += n
            if palette and normalize_color(k) not in allowed:
                non_palette[k] += n
        for k, n in (a.get("stroke_widths") or {}).items():
            widths[str(k)] += n
        if a.get("background"):
            backgrounds[a["background"]] += 1
        # Same semantic object key across figures must use the same fill set.
        for rec in a.get("records", []) or []:
            if rec.get("tag") in {"text", "tspan", "svg", "style", "metadata", "title", "desc", "marker"}:
                continue
            if rec.get("is_background") or "marker" in (rec.get("ancestor_tags") or []):
                continue
            if _is_connector(rec):
                continue
            fill = normalize_color(rec.get("style", {}).get("fill"))
            if not fill:
                continue
            for key in rec.get("object_keys", []) or []:
                object_colors.setdefault(key, {}).setdefault(fig_id, set()).add(fill)
    inconsistent_objects: dict[str, Any] = {}
    for key, by_fig in object_colors.items():
        sets = [frozenset(v) for v in by_fig.values()]
        if len(sets) > 1 and len(set(sets)) > 1:
            inconsistent_objects[key] = {f: sorted(v) for f, v in by_fig.items()}
    allowed_sizes: set[float] = set()
    for key in ("font_size", "title_font_size", "label_font_size"):
        val = lock.get(key)
        if isinstance(val, (int, float)):
            allowed_sizes.add(round(float(val), 3))
    observed_sizes: set[float] = set()
    for k in sizes:
        try:
            observed_sizes.add(round(float(k), 3))
        except Exception:
            pass
    allowed_widths: set[float] = set()
    for key in ("stroke_width", "connector_width"):
        val = lock.get(key)
        if isinstance(val, (int, float)):
            allowed_widths.add(round(float(val), 3))
    for entry in (lock.get("object_styles") or {}).values():
        if isinstance(entry, Mapping) and isinstance(entry.get("stroke_width"), (int, float)):
            allowed_widths.add(round(float(entry["stroke_width"]), 3))
    observed_widths: set[float] = set()
    for k in widths:
        try:
            observed_widths.add(round(float(k), 3))
        except Exception:
            pass
    passed = True
    if len(families) > 1:
        passed = False
    if palette and non_palette:
        passed = False
    if backgrounds and len(backgrounds) > 1:
        passed = False
    if backgrounds and normalize_color(lock.get("background")) and set(backgrounds) != {normalize_color(lock.get("background"))}:
        passed = False
    if "title_font_weight" in lock and lock.get("title_font_weight") and lock.get("font_weight") and lock.get("title_font_weight") != lock.get("font_weight"):
        # title/body hierarchy is expected; no failure
        pass
    if allowed_sizes:
        if observed_sizes and not observed_sizes.issubset(allowed_sizes):
            passed = False
    elif len(observed_sizes) > 2:
        passed = False
    if allowed_widths:
        if observed_widths and not observed_widths.issubset(allowed_widths):
            passed = False
    elif len(observed_widths) > 2:
        passed = False
    if inconsistent_objects:
        passed = False
    return {
        "passed": passed,
        "font_families": dict(families),
        "font_sizes": dict(sizes),
        "shape_colors": dict(colors),
        "stroke_widths": dict(widths),
        "backgrounds": dict(backgrounds),
        "object_consistency": {
            "passed": not inconsistent_objects,
            "checked_objects": len(object_colors),
            "inconsistent_objects": inconsistent_objects,
        },
        "non_palette_colors": dict(non_palette),
        "target_palette": sorted(palette),
        "target_sizes": sorted(allowed_sizes),
        "target_stroke_widths": sorted(allowed_widths),
    }


def _render_report(result: Mapping[str, Any]) -> str:
    """Small, honest, human/Agent-readable summary of what was produced."""
    s = result.get("summary") or {}
    lines: list[str] = [
        "# 系列图风格统一报告",
        "",
        f"- 案例：`{result.get('case_id')}`",
        f"- 状态：**{result.get('status')}**",
        f"- 图稿：{s.get('figures_completed', 0)}/{s.get('figures_total', 0)} 完成；"
        f"风格一致性检查：{'通过' if s.get('style_consistency_passed') else '未通过'}",
        f"- 案例交付字段：见 `result.json`；契约缺口：{len(result.get('contract_gaps') or [])}",
        "",
        "## 图稿",
        "",
        "| 图 | 模式 | SVG | PNG | 状态 | 复用素材 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for f in result.get("figures") or []:
        assets = ", ".join(f.get("assets_used") or []) or "—"
        lines.append(f"| {f.get('id')} | {f.get('mode')} | `{f.get('svg')}` | `{f.get('png') or '—'}` | {f.get('status')} | {assets} |")
    style = result.get("style") or {}
    lines += [
        "",
        "## 锁定的样式",
        "",
        f"- 字体：`{style.get('font_family')}`；正文 {style.get('font_size')}，标题 {style.get('title_font_size') or '同正文'}；"
        f"正文粗细 {style.get('font_weight') or '继承'}，标题粗细 {style.get('title_font_weight') or '继承'}",
        f"- 背景：`{style.get('background')}`；正文颜色：`{style.get('text_color')}`",
        f"- 调色板：{', '.join(f'`{c}`' for c in (style.get('palette') or [])) or '—'}",
        f"- 描边/连接线：{style.get('stroke_width')} / {style.get('connector_width')}；连接线颜色 `{style.get('connector_color')}`"
        f"，虚线 `{style.get('connector_dasharray') or '继承'}`",
        f"- 复用配置：`style_config.json`、`style_lock.json`、`asset_map.json`、`terms_applied.json`、`figure_manifest.json`",
        f"- 图像模型提示：`style_prompt.txt`；风格板：`style_sheet.svg`"
        + (f"（预览 `{result.get('style_sheet_png')}`）" if result.get("style_sheet_png") else ""),
        "",
        "## 素材复用",
        "",
    ]
    usage = result.get("asset_usage") or {}
    if usage.get("available"):
        lines.append("| 素材 | 使用图稿 | 状态 |")
        lines.append("| --- | --- | --- |")
        for k in usage.get("available") or []:
            used = usage.get("used_in", {}).get(k) or []
            detail = (result.get("asset_map_data") or {}).get("assets", {}).get(k, {})
            lines.append(f"| {k} | {', '.join(used) or '未使用'} | {'存在' if detail.get('exists') else '缺失'} |")
    else:
        lines.append("本案例没有提供单独的素材映射。")
    terms = (result.get("terms_applied") or {}).get("usage") or {}
    lines += ["", "## 术语替换", ""]
    if terms:
        for old, count in terms.items():
            new = ((result.get("terms_applied") or {}).get("mapping") or {}).get(old, "")
            lines.append(f"- `{old}` → `{new}`：{count} 处")
    else:
        lines.append("未检测到已应用的术语替换。")
    v = result.get("verification") or {}
    image_model = result.get("image_model") if isinstance(result.get("image_model"), Mapping) else {}
    pending_images = image_model.get("pending_figures") or []
    if result.get("image_model_requests") or pending_images:
        lines += [
            "",
            "## 等待生图模型",
            "",
            f"- 请求文件：`{result.get('image_model_requests') or 'image_model_requests.json'}`",
            f"- 待生成图稿：{', '.join(str(x) for x in pending_images) or '—'}",
            "- 读取请求文件并用运行时图像生成/编辑工具，附上其中列出的风格板、已统一系列图和给定素材；"
            "生成后把 `generated_svg` 或 `generated_image` 写入对应 figure，再重跑 `apply`。",
            "- 标为 partial 的位图包装不等同于可编辑矢量；若任务要求可编辑 SVG，需补矢量标签/对象。",
        ]
    lines += ["", "## 验证", "", f"整体验证：{'通过' if v.get('passed') else '未通过'}", ""]
    for c in v.get("checks") or []:
        lines.append(f"- {'✅' if c.get('passed') else '❌'} `{c.get('id')}` — {c.get('detail')}")
    lines += [
        "",
        "## 复用到新增或替换图稿",
        "",
        "1. 复用 `style_config.json` 和 `asset_map.json`，不要重新从零定义字体、配色、线宽或素材关系。",
        "2. 已有 SVG 的改版：在 `figures` 中新增一条 `mode=restyle`，标注新图是否需要 `use_assets`（或明确 `replace_assets`）。",
        "3. 由素材编排的新图：在 `figures` 中新增一条 `mode=compose`，在 `objects` 中列出对象、素材与标签，在 `edges` 中列出连接；保持与现有系列相同的画布方向和节点数量。",
        "4. 需要生图模型绘制的新图：使用 `style_prompt.txt` + `style_sheet.svg` + `figures/` 中已统一的参考图 + `asset_map.json` 指定素材作为参考，使用同一模型、随机种子、比例与背景生成；调用协议见 `references/image_model.md`。`apply` 会为 mode=image 图生成 `image_model_requests.json`；生成后把 `generated_svg`（优先）或 `generated_image` 写入对应 figure，再重跑 `apply`。",
        "5. 运行 `python scripts/series_forge.py verify --case ... --result .../result.json` 复核，任何未解决的差异都应写入 `result.json` 的 `uncertainties`/`limitations`。",
    ]
    if result.get("uncertainties"):
        lines += ["", "## 未确定性", ""]
        for u in result["uncertainties"]:
            lines.append(f"- `{u.get('code')}`: {u.get('detail')}")
    if result.get("limitations"):
        lines += ["", "## 限制", ""]
        for item in result["limitations"]:
            lines.append(f"- {item}")
    lines += ["", "---", "", "由 Series Forge（`scripts/series_forge.py`）生成。报告具体的数据与路径以 `result.json` 为准。", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Series Forge: vector-first style unification, asset/term reuse and reusable style config for a series of scientific figures.")
    parser.add_argument("--version", action="version", version=f"series_forge {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    p_inspect = sub.add_parser("inspect", help="discover case files, series SVGs, assets, style, terms and output contract")
    p_inspect.add_argument("--case", required=True)
    p_inspect.add_argument("--work", required=True)
    p_inspect.add_argument("--json", action="store_true")
    p_draft = sub.add_parser("draft-plan", help="write an editable starting plan (restyle all discovered series)")
    p_draft.add_argument("--case", required=True)
    p_draft.add_argument("--work", required=True)
    p_draft.add_argument("--out", required=True)
    p_run = sub.add_parser("apply", help="apply a plan; produces editable SVGs, previews, style config and result.json")
    p_run.add_argument("--case", required=True)
    p_run.add_argument("--plan", default=None)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--work", required=True)
    p_run.add_argument("--json", action="store_true")
    p_verify = sub.add_parser("verify", help="recheck a finished result.json and its outputs")
    p_verify.add_argument("--case", required=True)
    p_verify.add_argument("--result", required=True)
    p_verify.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            prof = discover(Path(args.case))
            Path(args.work).mkdir(parents=True, exist_ok=True)
            payload = _profile_for_json(prof)
            _write_json(Path(args.work) / "case_profile.json", payload)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"case_id: {prof['case_id']}")
                print(f"style: {prof['style_path']}")
                print(f"series: {[p.name for p in prof['series_paths']]}")
                print(f"assets: {[p.name for p in prof['asset_files']]}")
                print(f"terms: {prof['terms_path']}")
                print(f"required_fields: {_contract_fields(prof.get('contract'))}")
                print(f"required_files: {_contract_files(prof.get('contract'))}")
                hints = _infer_missing_new_figures(prof)
                if hints:
                    print("new figure hints (required output not found among input SVGs): " + ", ".join(h["id"] for h in hints))
                    print("  Use image mode (or a compose plan) for these figures; do not omit them.")
                print(f"profile: {Path(args.work).resolve() / 'case_profile.json'}")
            return 0
        if args.command == "draft-plan":
            plan, prof = _auto_plan(Path(args.case))
            _write_json(Path(args.out), plan)
            print(f"starter plan written: {Path(args.out).resolve()}")
            print(f"figures: {[f.get('id') for f in plan.get('figures', [])]}")
            for note in plan.get("notes") or []:
                print(f"NOTE: {note}")
            image_placeholders = [f.get("id") for f in plan.get("figures", []) if str(f.get("mode", "")).lower() in {"image", "new"}]
            if image_placeholders:
                print("image-mode placeholders: " + ", ".join(str(x) for x in image_placeholders))
                print("  Run apply to produce image_model_requests.json, use the runtime image tool, set generated_svg or "
                      "generated_image on those figures (or replace them with a compose plan), then rerun apply and verify.")
            print("Review the style source, reference figure, modes, object/asset specs and output paths before final delivery.")
            return 0
        if args.command == "apply":
            plan, prof = _read_plan_or_auto(Path(args.case), Path(args.plan) if args.plan else None)
            result = apply_plan(Path(args.case), plan, Path(args.out), Path(args.work))
            if args.json:
                print(json.dumps({"case_id": result.get("case_id"), "status": result.get("status"),
                                  "summary": result.get("summary"), "contract_gaps": result.get("contract_gaps"),
                                  "image_model_requests": result.get("image_model_requests"),
                                  "pending_image_figures": (result.get("image_model") or {}).get("pending_figures") if isinstance(result.get("image_model"), Mapping) else None,
                                  "out": str(Path(args.out).resolve())}, ensure_ascii=False, indent=2))
            else:
                print(f"case_id: {result.get('case_id')}")
                print(f"status: {result.get('status')}")
                print(f"figures: {result.get('summary', {}).get('figures_completed')}/{result.get('summary', {}).get('figures_total')} completed")
                if result.get("image_model_requests"):
                    pending = (result.get("image_model") or {}).get("pending_figures") if isinstance(result.get("image_model"), Mapping) else None
                    print(f"image-mode requests: {result.get('image_model_requests')} (pending figures: {pending})")
                    print("  Read image_model_requests.json, call the runtime image tool with the reference files, add "
                          "generated_svg/generated_image to those figures, and rerun apply; then verify.")
                if result.get("contract_gaps"): print("contract gaps: " + "; ".join(result["contract_gaps"]))
                print(f"outputs: {Path(args.out).resolve()}")
            return 0
        if args.command == "verify":
            verification = verify_result(Path(args.case), Path(args.result), Path(args.out) if args.out else None)
            print(json.dumps(verification, ensure_ascii=False, indent=2))
            return 0 if verification.get("passed") else 1
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        if os.environ.get("SERIES_FORGE_DEBUG"):
            traceback.print_exc()
        return 2
    return 2


def verify_result(case_path: Path, result_path: Path, out_path: Path | None = None) -> dict[str, Any]:
    case_path = Path(case_path).resolve(); result_path = Path(result_path).resolve(); out_dir = result_path.parent
    result = _jload(result_path)
    prof = discover(case_path)
    contract = prof.get("contract")
    checks: list[dict[str, Any]] = []
    checks.append({"id": "case_id", "passed": result.get("case_id") == prof.get("case_id"), "detail": result.get("case_id")})
    # Re-analyze output SVG consistency.
    lock = result.get("style") if isinstance(result.get("style"), Mapping) else {}
    figure_entries = result.get("figures") or []
    audit = _consistency_audit(out_dir, figure_entries, lock)
    checks.append({"id": "style_consistency", "passed": bool(audit.get("passed")), "detail": json.dumps({k: audit.get(k) for k in ("font_families", "font_sizes", "non_palette_colors")}, ensure_ascii=False)})
    # files
    for e in figure_entries:
        checks.append({"id": f"figure:{e.get('id')}:svg", "passed": bool(e.get("svg") and (out_dir / e["svg"]).exists()), "detail": e.get("svg")})
        if e.get("png"):
            checks.append({"id": f"figure:{e.get('id')}:png", "passed": (out_dir / e["png"]).exists() and (out_dir / e["png"]).stat().st_size > 0, "detail": e.get("png")})
    # contract
    required_fields = _contract_fields(contract)
    missing_fields = [f for f in required_fields if f not in result or result.get(f) is None]
    checks.append({"id": "required_fields", "passed": not missing_fields, "detail": "missing: " + ", ".join(missing_fields) if missing_fields else "all present"})
    required_files = _contract_files(contract)
    missing_files = [f for f in required_files if not (out_dir / f).exists()]
    checks.append({"id": "required_files", "passed": not missing_files, "detail": "missing: " + ", ".join(missing_files) if missing_files else "all present"})
    # verify result hash from verification.json if present
    vfile = out_dir / "verification.json"
    if vfile.exists():
        try:
            v = _jload(vfile)
            checks.append({"id": "result_sha256", "passed": v.get("result_sha256") == _sha256(result_path), "detail": v.get("result_sha256")})
        except Exception as exc:
            checks.append({"id": "verification_read", "passed": False, "detail": str(exc)})
    verification = {"passed": all(c.get("passed") for c in checks), "checks": checks,
                    "generated_at": _now(), "style_audit": audit, "result_sha256": _sha256(result_path)}
    if out_path is not None:
        _write_json(Path(out_path), verification)
    return verification


if __name__ == "__main__":
    raise SystemExit(main())
