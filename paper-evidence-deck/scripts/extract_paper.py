#!/usr/bin/env python3
"""Build a page-indexed evidence file from a research paper PDF.

Usage:
    python3 extract_paper.py --paper /input/paper.pdf --work /app/work

Outputs (under --work):
  paper_evidence.json   structured pages, headings, captions, figure/table crops, numbers
  paper_text.txt        full text with [Page N] markers
  paper_outline.md      compact human-readable outline
  pages/page-NNN.png    page renders for visual inspection
  figures/*.png         candidate figure/table crops (auto or manifest-driven)

PyMuPDF is preferred and is required for image/table crops.  If only plain
PDF text tools are available the script still writes an evidence file with
text, pages and caption metadata but marks figure extraction as unavailable.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    canonical_refs, compact_ws, dump_json, load_json, normalize_for_match, parse_int,
    read_text_maybe, sha256_file, text_stats, utc_now,
)

try:
    import fitz  # type: ignore
    FITZ_AVAILABLE = True
except Exception:  # pragma: no cover
    fitz = None  # type: ignore
    FITZ_AVAILABLE = False

try:
    from PIL import Image  # type: ignore
    PIL_AVAILABLE = True
except Exception:  # pragma: no cover
    Image = None  # type: ignore
    PIL_AVAILABLE = False


CAPTION_RE = re.compile(
    r"^\s*(?P<label>(?:Supplementary\s+|Supplemental\s+)?(?:Figure|Fig\.?|Table|Tab\.?|图|表))\s*"
    r"(?P<num>[SA]?\d+(?:[.\-–—]\d+)?[a-zA-Z]?)\s*(?P<sep>[.:：|—–-])?\s*(?P<rest>.*)$",
    re.I | re.S,
)
CAPTION_VERBS = (
    "shows", "show", "illustrates", "illustrate", "presents", "present", "depicts",
    "depict", "summarizes", "summarize", "reports", "report", "reported", "compares",
    "compare", "demonstrates", "demonstrate", "indicates", "indicate", "is", "are",
    "was", "were", "can", "may", "will", "highlights", "highlight", "gives", "give",
)
NUMBER_RE = re.compile(
    r"(?<![\w.])(?:[-+−]\s*)?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?\s*%?"
)
HEADING_RE = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*)[.)]?\s+|(?:Section|SECTION)\s+\d+[.:]?\s+|(?:[IVXLC]+)[.)]\s+|[A-Z][A-Z0-9 \-]{3,})"
)


def _fitz_import_error() -> str:
    return "PyMuPDF (fitz) is unavailable; page rendering and automatic figure/table crops are skipped."


def _span_text(span: Mapping[str, Any]) -> str:
    return str(span.get("text", "") or "")


def _line_text(line: Mapping[str, Any]) -> str:
    return "".join(_span_text(s) for s in line.get("spans", []))


def _block_text(block: Mapping[str, Any]) -> str:
    return "\n".join(_line_text(line) for line in block.get("lines", []))


def _block_style(block: Mapping[str, Any]) -> tuple[float, bool]:
    sizes: list[float] = []
    bold = False
    for line in block.get("lines", []):
        for span in line.get("spans", []):
            try:
                sizes.append(float(span.get("size", 0) or 0))
            except Exception:
                pass
            try:
                flags = int(span.get("flags", 0) or 0)
                if flags & 16:
                    bold = True
            except Exception:
                pass
    if not sizes:
        return 0.0, bold
    return max(sizes), bold


def _median(values: Iterable[float]) -> float:
    xs = sorted(float(v) for v in values if v is not None and float(v) > 0)
    if not xs:
        return 0.0
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def _caption_kind(label: str) -> str:
    s = label.lower()
    if s.startswith(("table", "tab", "表")):
        return "table"
    return "figure"


def _caption_match(block_text: str) -> dict[str, Any] | None:
    text = re.sub(r"[ \t]+", " ", (block_text or "").strip())
    if not text:
        return None
    m = CAPTION_RE.match(text)
    if not m:
        return None
    label = m.group("label")
    num = m.group("num")
    sep = m.group("sep")
    rest = m.group("rest") or ""
    # Reject obvious in-text references that begin a paragraph: "Figure 1
    # shows that ..." (caption labels usually have punctuation or a title).
    first = re.split(r"\s+", rest.strip(), maxsplit=1)[0].lower() if rest.strip() else ""
    if not sep and first in CAPTION_VERBS and len(text) > 90:
        return None
    if first in CAPTION_VERBS and not sep and len(text) > 120:
        return None
    kind = _caption_kind(label)
    refs = canonical_refs(f"{'Table' if kind == 'table' else 'Fig.'} {num}")
    ref = refs[0] if refs else None
    if not ref:
        return None
    has_punct = bool(sep)
    confidence = "high" if has_punct and len(text) <= 800 else ("medium" if len(text) <= 500 else "low")
    return {
        "paper_ref": ref, "kind": kind, "label": label, "number": num,
        "caption": compact_ws(text), "separator": sep,
        "has_caption_punctuation": has_punct, "confidence": confidence,
    }


def _find_sections(pages: list[dict[str, Any]], body_size: float) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for page in pages:
        for block in page.get("_blocks", []):
            text = compact_ws(_block_text(block))
            if not text or len(text) > 150 or "\n" in text and len(text) > 100:
                continue
            if _caption_match(text):
                continue
            size, bold = _block_style(block)
            heading = size >= body_size * 1.18 or bold
            if not heading:
                heading = bool(HEADING_RE.match(text)) and (size >= body_size * 0.95 or bold)
            if not heading:
                continue
            if re.match(r"^(?:references|acknowledg|author contribution|funding|conflict of interest)", text, re.I):
                level = 1
            else:
                level = 1 if size >= body_size * 1.35 or text.isupper() else 2
            sections.append({
                "title": text, "level": level, "page": page["page"],
                "font_size": round(size, 2), "bold": bold,
                "bbox": [round(float(v), 2) for v in block.get("bbox", [])],
            })
    # Keep unique consecutive headings.
    out: list[dict[str, Any]] = []
    for s in sections:
        if out and out[-1]["title"].lower() == s["title"].lower() and out[-1]["page"] == s["page"]:
            continue
        out.append(s)
    return out


def _caption_candidates(page: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in page.get("_blocks", []):
        text = _block_text(block)
        c = _caption_match(text)
        if not c:
            continue
        size, bold = _block_style(block)
        c.update({
            "page": page["page"],
            "bbox": [float(v) for v in block.get("bbox", [])],
            "font_size": round(size, 2),
            "bold": bold,
            "block_text": compact_ws(text),
        })
        out.append(c)
    return out


def _image_rects(page_obj: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not FITZ_AVAILABLE:
        return out
    seen: set[tuple[int, int, int, int, int, int]] = set()
    try:
        images = page_obj.get_images(full=True)
    except Exception:
        return out
    for info in images:
        try:
            xref = info[0]
            rects = page_obj.get_image_rects(xref)
        except Exception:
            rects = []
        for r in rects or []:
            try:
                key = (xref, round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1), 0)
                if key in seen:
                    continue
                seen.add(key)
                w = float(r.width)
                h = float(r.height)
                if w < 12 or h < 12:
                    continue
                out.append({
                    "xref": xref, "bbox": [float(r.x0), float(r.y0), float(r.x1), float(r.y1)],
                    "width_pt": w, "height_pt": h,
                    "pixel_width": int(info[2]) if len(info) > 2 and info[2] else None,
                    "pixel_height": int(info[3]) if len(info) > 3 and info[3] else None,
                })
            except Exception:
                continue
    out.sort(key=lambda x: (x["bbox"][1], x["bbox"][0]))
    return out


def _drawing_rects(page_obj: Any) -> list[dict[str, Any]]:
    """Bounding boxes of vector drawing objects (lines/boxes/paths)."""
    if not FITZ_AVAILABLE:
        return []
    out: list[dict[str, Any]] = []
    try:
        drawings = page_obj.get_drawings()
    except Exception:
        return out
    pw, ph = float(page_obj.rect.width), float(page_obj.rect.height)
    for d in drawings or []:
        try:
            r = d.get("rect")
            if r is None:
                continue
            x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
            w, h = x1 - x0, y1 - y0
            if w < 2 or h < 2:
                continue
            area = w * h
            if area > 0.65 * pw * ph:
                continue
            if w > 0.92 * pw and h > 0.92 * ph:
                continue
            out.append({"bbox": [x0, y0, x1, y1], "area": area, "width": w, "height": h})
        except Exception:
            continue
    return out


def _find_tables(page_obj: Any) -> list[dict[str, Any]]:
    if not FITZ_AVAILABLE:
        return []
    try:
        finder = page_obj.find_tables()
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    try:
        tables = list(finder.tables)
    except Exception:
        tables = []
    for t in tables:
        try:
            bbox = [float(v) for v in t.bbox]
            rows = t.extract()
            cleaned = [[compact_ws(str(c or "")) for c in row] for row in rows]
            out.append({"bbox": bbox, "rows": cleaned, "row_count": len(cleaned), "col_count": max((len(r) for r in cleaned), default=0)})
        except Exception:
            continue
    return out


def _rects_union(rects: list[list[float]]) -> list[float] | None:
    if not rects:
        return None
    return [
        min(r[0] for r in rects), min(r[1] for r in rects),
        max(r[2] for r in rects), max(r[3] for r in rects),
    ]


def _choose_figure_bbox(caption: Mapping[str, Any], page: Mapping[str, Any]) -> tuple[list[float] | None, str, bool]:
    cap = caption["bbox"]
    pw, ph = float(page["width_pt"]), float(page["height_pt"])
    images = page.get("_image_rects", []) or []
    tables = page.get("_tables", []) or []
    kind = caption["kind"]
    if kind == "table":
        # Prefer a real table object adjacent to the caption, else below it.
        candidates = []
        for t in tables:
            tb = t["bbox"]
            dx = max(0.0, max(cap[0], tb[0]) - min(cap[2], tb[2]))
            dy = tb[1] - cap[3] if tb[1] >= cap[3] else cap[1] - tb[3] if cap[1] >= tb[3] else 0.0
            if dx <= pw * 0.25 and dy <= 180:
                candidates.append((dy + dx * 0.2, tb))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            tb = candidates[0][1]
            return [max(0.0, tb[0] - 3), max(0.0, tb[1] - 3), min(pw, tb[2] + 3), min(ph, tb[3] + 3)], "table_object", False
        # Crop below the caption until the next caption or bottom.
        y0 = min(ph, cap[3] + 4)
        y1 = ph * 0.97
        if y1 - y0 < 24:
            return None, "no_room_below_caption", True
        x0 = max(0.0, cap[0] - 25)
        x1 = min(pw, cap[2] + 25)
        return [x0, y0, x1, y1], "caption_below_region", True
    # Figure: use raster image rects above the caption when available.
    selected = []
    for im in images:
        r = im["bbox"]
        if r[3] <= cap[1] + 4 and r[1] >= cap[1] - ph * 0.70:
            # Require horizontal overlap with the caption or its column.
            if min(r[2], cap[2]) - max(r[0], cap[0]) > -pw * 0.25:
                if (r[2] - r[0]) * (r[3] - r[1]) >= 220:
                    selected.append(r)
    if selected:
        union = _rects_union(selected)
        ux0, uy0, ux1, uy1 = union
        # Include nearby caption width for panel labels, but do not swallow
        # the caption itself.
        x0 = max(0.0, min(ux0, cap[0] - 6))
        x1 = min(pw, max(ux1, cap[2] + 6))
        y1b = max(0.0, cap[1] - 4)
        y0b = max(0.0, uy0 - 6)
        if y1b - y0b < 20:
            y0b = max(0.0, y1b - 20)
        return [x0, y0b, x1, y1b], "image_rects", False
    # Vector figures: use the union of drawing objects above the caption.
    # This can exclude body text, which is a common failure mode of naive
    # "crop everything above the caption" heuristics.
    drawings = page.get("_drawing_rects", []) or []
    chosen_drawings: list[list[float]] = []
    for d in drawings:
        r = d["bbox"]
        if r[3] <= cap[1] + 4 and r[1] >= cap[1] - ph * 0.65:
            if min(r[2], cap[2]) - max(r[0], cap[0]) > -pw * 0.25:
                if d.get("area", 0) >= 120:
                    chosen_drawings.append(r)
    if chosen_drawings:
        union = _rects_union(chosen_drawings)
        ux0, uy0, ux1, uy1 = union
        x0 = max(0.0, min(ux0, cap[0] - 12) - 6)
        x1 = min(pw, max(ux1, cap[2] + 12) + 6)
        y1b = max(0.0, cap[1] - 4)
        y0b = max(0.0, uy0 - 14)
        if y1b - y0b >= 24:
            return [x0, y0b, x1, y1b], "vector_drawings", False
    # Vector figure without raster image objects: provide a conservative
    # column-above-caption candidate.  This is intentionally marked for
    # review, because vector labels/neighbouring text cannot be safely
    # separated without visual inspection.
    x0 = max(0.0, min(cap[0] - 30, pw * 0.08))
    x1 = min(pw, max(cap[2] + 30, pw * 0.92))
    if cap[0] > pw * 0.45 and cap[2] <= pw * 0.99:
        x0 = pw * 0.48
    y1 = max(0.0, cap[1] - 4)
    y0 = max(0.0, y1 - ph * 0.45)
    if y1 - y0 < 30:
        return None, "no_room_above_caption", True
    return [x0, y0, x1, y1], "caption_column_region", True


def _crop_pdf_region(page_obj: Any, bbox: Sequence[float], out_path: Path, dpi: int) -> dict[str, Any] | None:
    if not FITZ_AVAILABLE:
        return None
    try:
        rect = fitz.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        pix = page_obj.get_pixmap(dpi=dpi, clip=rect, alpha=False)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_path))
        return {"path": out_path, "width": pix.width, "height": pix.height, "dpi": dpi}
    except Exception:
        return None


def _render_page(page_obj: Any, out_path: Path, dpi: int) -> dict[str, Any] | None:
    if not FITZ_AVAILABLE:
        return None
    try:
        pix = page_obj.get_pixmap(dpi=dpi, alpha=False)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_path))
        return {"path": out_path, "width": pix.width, "height": pix.height, "dpi": dpi}
    except Exception:
        return None


def _crop_filename(ref: str, kind: str, page: int, used: set[str]) -> str:
    if kind == "table":
        stem = re.sub(r"^Table\s+", "Table_", ref)
    else:
        stem = re.sub(r"^Fig\.\s*", "Fig_", ref)
    stem = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_") or ("Table" if kind == "table" else "Fig")
    name = f"{stem}.png"
    if name in used:
        name = f"{stem}_p{page}.png"
    used.add(name)
    return name


def _numbers(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    text = page["text"]
    for m in NUMBER_RE.finditer(text):
        token = m.group(0)
        # Ignore plain reference citations (e.g. [12]) and dense page numbers.
        start, end = m.span()
        before = text[max(0, start - 1):start]
        after = text[end:end + 1]
        if before in {"[", "("} and after in {"]", ")"} and len(token) <= 3:
            continue
        ctx = compact_ws(text[max(0, start - 80): min(len(text), end + 80)])
        out.append({"text": token, "page": page["page"], "context": ctx})
    return out


def _extract_with_fitz(pdf_path: Path, work_dir: Path, page_dpi: int, crop_dpi: int, max_pages: int,
                       manifest: Any = None) -> dict[str, Any]:
    assert fitz is not None
    doc = fitz.open(str(pdf_path))
    if getattr(doc, "needs_pass", False):
        return {
            "source": {"path": str(pdf_path), "page_count": doc.page_count, "encrypted": True, "scanned": False,
                       "sha256": sha256_file(pdf_path), "metadata": getattr(doc, "metadata", {}) or {}},
            "pages": [], "sections": [], "captions": [], "figures": [], "tables": [],
            "figure_refs": [], "table_refs": [], "numbers": [], "warnings": ["PDF is encrypted and requires a password; extraction skipped."],
            "error": "encrypted_pdf",
        }
    pages_dir = work_dir / "pages"
    figures_dir = work_dir / "figures"
    pages_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    pages: list[dict[str, Any]] = []
    render_records: dict[str, list[int]] = {}
    metadata = dict(getattr(doc, "metadata", {}) or {})
    page_objs: list[Any] = []
    total_pages = doc.page_count
    for idx in range(total_pages):
        page_obj = doc.load_page(idx)
        page_objs.append(page_obj)
        if idx >= max_pages:
            continue
        text = _safe_page_text(page_obj)
        blocks: list[dict[str, Any]] = []
        try:
            d = page_obj.get_text("dict")
            for b in d.get("blocks", []):
                if b.get("type") == 0:
                    blocks.append(b)
        except Exception:
            blocks = []
        page_info: dict[str, Any] = {
            "page": idx + 1, "width_pt": float(page_obj.rect.width), "height_pt": float(page_obj.rect.height),
            "text": text, "char_count": len(text), "_blocks": blocks,
        }
        pages.append(page_info)
    # body text size, based on span sizes weighted by characters
    weighted: list[tuple[float, int]] = []
    for p in pages:
        for b in p.get("_blocks", []):
            for line in b.get("lines", []):
                for span in line.get("spans", []):
                    t = _span_text(span)
                    if not t.strip():
                        continue
                    try:
                        weighted.append((float(span.get("size", 0) or 0), len(t)))
                    except Exception:
                        pass
    if weighted:
        weighted_sorted = sorted(weighted, key=lambda x: (x[0], x[1]))
        total = sum(n for _, n in weighted_sorted)
        acc = 0
        body_size = 0.0
        for size, n in weighted_sorted:
            acc += n
            if acc >= total * 0.5:
                body_size = size
                break
    else:
        body_size = 0.0
    if body_size <= 0:
        body_size = 10.0

    sections = _find_sections(pages, body_size)
    captions: list[dict[str, Any]] = []
    for p in pages:
        p["_image_rects"] = _image_rects(page_objs[p["page"] - 1])
        p["_drawing_rects"] = _drawing_rects(page_objs[p["page"] - 1])
        p["_tables"] = _find_tables(page_objs[p["page"] - 1])
        for c in _caption_candidates(p):
            c["_page_obj_index"] = p["page"] - 1
            captions.append(c)

    # Choose the best caption for each reference.  Duplicate references (for
    # example an in-text mention that happened to look like a caption) are
    # retained in caption_candidates but only the best is cropped/whitelisted.
    chosen: dict[str, dict[str, Any]] = {}
    for c in captions:
        ref = c["paper_ref"]
        score = (
            0 if c["confidence"] == "high" else (1 if c["confidence"] == "medium" else 2),
            -min(len(c["caption"]), 600),
        )
        if ref not in chosen or score < chosen[ref].get("_score", (9, 0)):
            c["_score"] = score
            chosen[ref] = c
    figure_candidates = [c for c in chosen.values() if c["kind"] == "figure"]
    table_candidates = [c for c in chosen.values() if c["kind"] == "table"]
    figure_candidates.sort(key=lambda c: tuple(int(x) if x.isdigit() else 999 for x in re.findall(r"\d+", c["paper_ref"])))
    table_candidates.sort(key=lambda c: tuple(int(x) if x.isdigit() else 999 for x in re.findall(r"\d+", c["paper_ref"])))

    # Render pages (only up to max_pages; page entries beyond have no image).
    for p in pages:
        page_obj = page_objs[p["page"] - 1]
        out = pages_dir / f"page-{p['page']:03d}.png"
        rec = _render_page(page_obj, out, page_dpi)
        if rec:
            p["page_png"] = str(out)
            p["_page_render"] = rec
    # Auto or manifest crops.
    manifest_items: list[dict[str, Any]] | None = None
    if manifest is not None:
        if isinstance(manifest, Mapping):
            manifest_items = list(manifest.get("figures") or manifest.get("tables") or manifest.get("items") or [])
        elif isinstance(manifest, list):
            manifest_items = manifest
        else:
            manifest_items = []
    used_names: set[str] = set()
    if manifest_items is not None:
        figure_candidates = []
        table_candidates = []
        for item in manifest_items:
            if not isinstance(item, Mapping):
                continue
            ref = canonical_refs(item.get("paper_ref") or item.get("ref"))
            if not ref:
                continue
            kind = "table" if (str(item.get("kind", "")).lower() in {"table", "tabular"} or ref[0].startswith("Table")) else "figure"
            cap = compact_ws(str(item.get("caption") or item.get("caption_verbatim") or ""))
            bbox = item.get("bbox")
            page_no = parse_int(item.get("page")) or 1
            rec = {
                "paper_ref": ref[0], "kind": kind, "page": page_no,
                "caption": cap, "bbox": [float(x) for x in bbox] if isinstance(bbox, (list, tuple)) and len(bbox) == 4 else None,
                "confidence": "manifest", "font_size": None, "bold": None,
                "block_text": cap, "needs_review": False, "crop_method": "manifest",
            }
            if page_no > total_pages:
                rec["needs_review"] = True
                rec["crop_method"] = "page_out_of_range"
            (figure_candidates if kind == "figure" else table_candidates).append(rec)
    figures: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    for caption_list, target in ((figure_candidates, figures), (table_candidates, tables)):
        for c in caption_list:
            page_no = int(c.get("page", 1))
            page_rec = next((p for p in pages if p["page"] == page_no), None)
            item = dict(c)
            item.pop("_page_obj_index", None)
            item.pop("_score", None)
            bbox = item.get("bbox")
            bbox_source = "manifest" if manifest_items is not None else "auto"
            needs_review = bool(item.get("needs_review", False))
            if manifest_items is None and page_rec is not None:
                chosen_bbox, method, review = _choose_figure_bbox(c, page_rec)
                bbox = chosen_bbox or bbox
                bbox_source = method
                needs_review = review
            item["bbox"] = bbox
            item["bbox_source"] = bbox_source
            item["needs_review"] = needs_review
            item["image_path"] = None
            if bbox and page_rec is not None and page_no <= len(page_objs):
                fname = _crop_filename(item["paper_ref"], item["kind"], page_no, used_names)
                out_path = figures_dir / fname
                rec = _crop_pdf_region(page_objs[page_no - 1], bbox, out_path, crop_dpi)
                if rec:
                    item["image_path"] = str(out_path.relative_to(work_dir)).replace("\\", "/")
                    item["pixel_width"] = rec["width"]
                    item["pixel_height"] = rec["height"]
                    item["crop_dpi"] = crop_dpi
                else:
                    item["needs_review"] = True
                    item["crop_error"] = "crop_render_failed"
            if item["kind"] == "table":
                # Find a native table near the caption if available.
                tables_on_page = page_rec.get("_tables", []) if page_rec else []
                if tables_on_page:
                    nearest = None
                    best = 1e9
                    for t in tables_on_page:
                        tb = t["bbox"]
                        if not bbox:
                            continue
                        dx = max(0.0, max(bbox[0], tb[0]) - min(bbox[2], tb[2]))
                        dy = 0.0
                        if tb[1] >= bbox[3]:
                            dy = tb[1] - bbox[3]
                        elif bbox[1] >= tb[3]:
                            dy = bbox[1] - tb[3]
                        d = dx + dy
                        if d < best:
                            best = d
                            nearest = t
                    if nearest is not None and best <= 100:
                        item["native_rows"] = nearest.get("rows")
                        item["native_row_count"] = nearest.get("row_count")
                        item["native_col_count"] = nearest.get("col_count")
                # For tables whose caption is above the table, a native table
                # object may be below; the crop already used it when possible.
            # Strip internal render helpers.
            for k in ("_image_rects", "_tables", "_page_render", "_blocks"):
                item.pop(k, None)
            target.append(item)
    for p in pages:
        p.pop("_image_rects", None)
        p.pop("_drawing_rects", None)
        p.pop("_tables", None)
        p.pop("_blocks", None)
        p.pop("blocks", None)
        p.pop("_page_render", None)
    # Drop bold labels that live inside figure/table crop regions (e.g. a box
    # label "Thermal predictor" in a schematic), so they are not mistaken for
    # document section headings.
    crop_boxes: dict[int, list[list[float]]] = {}
    for item in figures + tables:
        if item.get("bbox"):
            crop_boxes.setdefault(int(item.get("page", 0)), []).append(item["bbox"])
    filtered_sections = []
    for s in sections:
        sb = s.get("bbox")
        drop = False
        if sb and len(sb) == 4:
            for fb in crop_boxes.get(int(s.get("page", 0)), []):
                ix = max(0.0, min(sb[2], fb[2]) - max(sb[0], fb[0]))
                iy = max(0.0, min(sb[3], fb[3]) - max(sb[1], fb[1]))
                area = max(1.0, (sb[2] - sb[0]) * (sb[3] - sb[1]))
                if ix * iy >= area * 0.35:
                    drop = True
                    break
        if not drop:
            filtered_sections.append(s)
    sections = filtered_sections
    # title guess
    title_guess = metadata.get("title") or ""
    if not title_guess and pages:
        best = ("", 0.0)
        for b in pages[0].get("_blocks", []):
            txt = compact_ws(_block_text(b))
            if not txt or len(txt) > 250 or _caption_match(txt):
                continue
            size, _ = _block_style(b)
            if len(txt) > 5 and size > best[1]:
                best = (txt, size)
        title_guess = best[0]
    # numbers
    all_numbers: list[dict[str, Any]] = []
    for p in pages:
        all_numbers.extend(_numbers(p))
    full_text = "\n".join(f"[Page {p['page']}]\n{p['text']}" for p in pages)
    (work_dir / "paper_text.txt").write_text(full_text, encoding="utf-8")
    scanned = bool(pages) and sum(1 for p in pages if p["char_count"] < 30) >= max(1, len(pages) // 2)
    return {
        "source": {
            "path": str(pdf_path.resolve()), "sha256": sha256_file(pdf_path),
            "page_count": total_pages, "metadata": metadata,
            "encrypted": False, "scanned": scanned, "body_font_size_pt": round(body_size, 2),
            "text_chars": sum(p["char_count"] for p in pages),
            "pages_rendered": len([p for p in pages if p.get("page_png")]),
            "max_pages_rendered": max_pages,
        },
        "title_guess": title_guess,
        "sections": sections,
        "pages": pages,
        "captions": captions,
        "figures": figures,
        "tables": tables,
        "figure_refs": [f["paper_ref"] for f in figures],
        "table_refs": [t["paper_ref"] for t in tables],
        "numbers": all_numbers,
        "warnings": (
            ["PDF appears to be scanned or has almost no text layer; OCR is required for reliable evidence."]
            if scanned else []
        ),
    }


def _safe_page_text(page_obj: Any) -> str:
    try:
        return page_obj.get_text("text") or ""
    except Exception:
        return ""


def _extract_text_fallback(pdf_path: Path, work_dir: Path) -> dict[str, Any]:
    """Minimal PDF text extraction without PyMuPDF.

    It uses the platform's command-line PDF tools when present.  It cannot
    produce caption bounding boxes or image crops, and says so explicitly.
    """
    text_path = work_dir / "paper_text.txt"
    warnings: list[str] = []
    source_txt = None
    for cmd, out in (
        (["pdftotext", str(pdf_path), str(text_path)], text_path),
        (["pdftotext", "-layout", str(pdf_path), str(text_path)], text_path),
    ):
        from common import run_command
        r = run_command(cmd, timeout=180)
        if r["returncode"] == 0 and out.is_file():
            source_txt = out
            break
        warnings.append(f"{cmd[0]} failed: {r.get('error') or r.get('stderr','')[:120]}")
    if not source_txt:
        return {
            "source": {"path": str(pdf_path.resolve()), "sha256": sha256_file(pdf_path),
                       "page_count": None, "encrypted": False, "scanned": True, "metadata": {}},
            "title_guess": "", "sections": [], "pages": [], "captions": [], "figures": [],
            "tables": [], "figure_refs": [], "table_refs": [], "numbers": [],
            "warnings": ["PyMuPDF is unavailable and pdftotext could not read the PDF."],
            "error": "pdf_extraction_unavailable",
        }
    raw = source_txt.read_text(encoding="utf-8", errors="replace")
    page_texts = raw.split("\f")
    pages: list[dict[str, Any]] = []
    for i, t in enumerate(page_texts):
        if i == len(page_texts) - 1 and not t.strip():
            continue
        pages.append({"page": i + 1, "width_pt": None, "height_pt": None, "text": t,
                      "char_count": len(t), "blocks": []})
    full_text = "\n".join(f"[Page {p['page']}]\n{p['text']}" for p in pages)
    text_path.write_text(full_text, encoding="utf-8")
    scanned = bool(pages) and sum(1 for p in pages if p["char_count"] < 30) >= max(1, len(pages) // 2)
    if scanned:
        warnings.append("PDF appears scanned/no text layer; OCR is required.")
    return {
        "source": {"path": str(pdf_path.resolve()), "sha256": sha256_file(pdf_path),
                   "page_count": len(pages), "encrypted": False, "scanned": scanned,
                   "metadata": {}, "body_font_size_pt": None, "text_chars": sum(p["char_count"] for p in pages),
                   "pages_rendered": 0},
        "title_guess": pages[0]["text"].strip().splitlines()[0] if pages and pages[0]["text"].strip() else "",
        "sections": [], "pages": pages, "captions": [], "figures": [], "tables": [],
        "figure_refs": [], "table_refs": [], "numbers": [],
        "warnings": warnings + [_fitz_import_error()[:160]],
    }


def _extract_markdown_or_text(path: Path, work_dir: Path) -> dict[str, Any]:
    text = read_text_maybe(path) or ""
    # Basic Markdown heading-based pseudo-sections.
    sections = []
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if m:
            sections.append({"title": m.group(2).strip(), "level": len(m.group(1)), "page": 1,
                             "line": i, "font_size": None, "bold": False,
                             "bbox": None})
    pages = [{"page": 1, "width_pt": None, "height_pt": None, "text": text,
              "char_count": len(text), "blocks": []}]
    (work_dir / "paper_text.txt").write_text(f"[Page 1]\n{text}", encoding="utf-8")
    return {
        "source": {"path": str(path.resolve()), "sha256": sha256_file(path),
                   "page_count": 1, "metadata": {}, "encrypted": False, "scanned": False,
                   "body_font_size_pt": None, "text_chars": len(text), "pages_rendered": 0},
        "title_guess": next((l.strip("# ").strip() for l in text.splitlines() if l.startswith("#")), path.stem),
        "sections": sections, "pages": pages, "captions": [], "figures": [], "tables": [],
        "figure_refs": [], "table_refs": [], "numbers": [], "warnings": ["Source is a text/markdown file; no page geometry or figure crops were available."],
    }


def _write_outline(ev: Mapping[str, Any], path: Path) -> None:
    lines = [f"# Paper outline: {ev.get('title_guess') or ''}", ""]
    src = ev.get("source") or {}
    lines.append(f"- Source: {src.get('path')}")
    lines.append(f"- PDF pages: {src.get('page_count')}")
    if src.get("scanned"):
        lines.append("- WARNING: scanned/no text layer; OCR required.")
    lines.append("")
    lines.append("## Sections")
    for s in ev.get("sections", []):
        lines.append(f"- p.{s.get('page')} L{s.get('level')}: {s.get('title')}")
    if not ev.get("sections"):
        lines.append("- (section headings were not identified reliably; read the paper text)")
    lines.append("")
    lines.append("## Figures")
    for f in ev.get("figures", []):
        lines.append(f"- {f['paper_ref']} p.{f['page']} [{f.get('crop_method') or f.get('bbox_source')}{', needs_review' if f.get('needs_review') else ''}]: {f.get('caption','')[:300]}")
    if not ev.get("figures"):
        lines.append("- (none detected)")
    lines.append("")
    lines.append("## Tables")
    for t in ev.get("tables", []):
        lines.append(f"- {t['paper_ref']} p.{t['page']} [{t.get('crop_method') or t.get('bbox_source')}{', needs_review' if t.get('needs_review') else ''}]: {t.get('caption','')[:300]}")
    if not ev.get("tables"):
        lines.append("- (none detected)")
    lines.append("")
    lines.append("## Page text")
    lines.append("See paper_text.txt for the full text with [Page N] markers.")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _load_manifest(path: str | None) -> Any:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"manifest not found: {p}")
    return json.loads(p.read_text(encoding="utf-8-sig"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Extract page-indexed evidence and figure/table crops from a paper.")
    ap.add_argument("--paper", help="paper PDF, markdown or text file (defaults to case_context.paper_main)")
    ap.add_argument("--case-context", help="case_context.json; supplies --paper when omitted")
    ap.add_argument("--work", default="/app/work", help="work directory for evidence and crops")
    ap.add_argument("--page-dpi", type=int, default=120, help="page preview render DPI")
    ap.add_argument("--crop-dpi", type=int, default=240, help="figure/table crop render DPI")
    ap.add_argument("--max-pages", type=int, default=60, help="maximum pages to render")
    ap.add_argument("--manifest", help="JSON list/dict of exact figure/table crops (paper_ref, page, bbox, caption)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    paper_value = args.paper
    if not paper_value and args.case_context:
        try:
            ctx = load_json(args.case_context)
            paper_value = ctx.get("paper_main") if isinstance(ctx, Mapping) else None
        except Exception as exc:
            print(f"ERROR: could not read case context: {exc}", file=sys.stderr)
            return 2
    if not paper_value:
        print("ERROR: specify --paper or a --case-context with paper_main", file=sys.stderr)
        return 2
    paper = Path(str(paper_value))
    if not paper.is_file():
        print(f"ERROR: paper not found: {paper}", file=sys.stderr)
        return 2
    work_dir = Path(args.work)
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        manifest = _load_manifest(args.manifest)
    except Exception as exc:
        print(f"ERROR: invalid manifest: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    suffix = paper.suffix.lower()
    if suffix == ".pdf":
        if FITZ_AVAILABLE:
            ev = _extract_with_fitz(paper, work_dir, args.page_dpi, args.crop_dpi, args.max_pages, manifest)
        else:
            ev = _extract_text_fallback(paper, work_dir)
    elif suffix in {".md", ".markdown", ".txt", ".tex", ".rtf"}:
        ev = _extract_markdown_or_text(paper, work_dir)
    else:
        print(f"ERROR: unsupported paper type: {paper.suffix}", file=sys.stderr)
        return 2
    ev["schema_version"] = "1.0.0"
    ev["generated_at_utc"] = utc_now()
    ev["work_dir"] = str(work_dir.resolve())
    out_path = work_dir / "paper_evidence.json"
    dump_json(out_path, ev)
    _write_outline(ev, work_dir / "paper_outline.md")
    # A manifest draft for visual review/manual refinement.
    manifest_draft = {
        "note": "Candidate crops only. Verify the PNGs against the page renders. To refine, edit bbox (PDF points; origin top-left) and rerun with --manifest.",
        "figures": [{"paper_ref": f["paper_ref"], "page": f["page"], "bbox": f.get("bbox"), "image_path": f.get("image_path"),
                     "caption": f.get("caption"), "needs_review": f.get("needs_review", False), "crop_method": f.get("crop_method") or f.get("bbox_source")} for f in ev.get("figures", [])],
        "tables": [{"paper_ref": t["paper_ref"], "page": t["page"], "bbox": t.get("bbox"), "image_path": t.get("image_path"),
                    "caption": t.get("caption"), "needs_review": t.get("needs_review", False), "crop_method": t.get("crop_method") or t.get("bbox_source")} for t in ev.get("tables", [])],
    }
    dump_json(work_dir / "figure_manifest_draft.json", manifest_draft)
    if not args.quiet:
        print(json.dumps({
            "source": ev["source"]["path"], "pages": ev["source"]["page_count"],
            "scanned": ev["source"].get("scanned"), "sections": len(ev.get("sections", [])),
            "figures": len(ev.get("figures", [])), "tables": len(ev.get("tables", [])),
            "figure_refs": ev.get("figure_refs", []), "table_refs": ev.get("table_refs", []),
            "page_pngs": ev["source"].get("pages_rendered"),
            "paper_evidence": str(out_path), "figure_manifest_draft": str(work_dir / "figure_manifest_draft.json"),
            "warnings": ev.get("warnings", []),
        }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
