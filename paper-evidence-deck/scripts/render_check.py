#!/usr/bin/env python3
"""Render the final PPTX to a real PDF and page PNGs, then inspect the export.

Usage:
    python3 render_check.py --pptx /app/output/slides.pptx \
        --case-context /app/work/case_context.json --out /app/output

It tries, in order:
  * externally rendered PDF/PNG artefacts via --pdf / --png-dir (e.g. a platform
    office renderer);
  * a local LibreOffice (`soffice`/`libreoffice`) headless conversion;
  * PDF -> PNG with PyMuPDF or `pdftoppm`.

The script never invents previews.  If no renderer is usable, it writes an
honest failure report and exits nonzero.  On success it writes
`render_report.json` and the required preview artefacts under --out.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import dump_json, load_json, parse_int, utc_now  # noqa: E402

try:
    from pptx import Presentation  # type: ignore
    PPTX_AVAILABLE = True
except Exception:
    Presentation = None  # type: ignore
    PPTX_AVAILABLE = False

try:
    import fitz  # type: ignore  # PyMuPDF
    FITZ_AVAILABLE = True
except Exception:
    fitz = None  # type: ignore
    FITZ_AVAILABLE = False

try:
    from pypdf import PdfReader  # type: ignore
    PYPDF_AVAILABLE = True
except Exception:
    try:
        from PyPDF2 import PdfReader  # type: ignore
        PYPDF_AVAILABLE = True
    except Exception:
        PdfReader = None  # type: ignore
        PYPDF_AVAILABLE = False

try:
    from PIL import Image, ImageStat  # type: ignore
    PIL_AVAILABLE = True
except Exception:
    Image = ImageStat = None  # type: ignore
    PIL_AVAILABLE = False


def _resolve_out_path(out_dir: Path, target: str | None) -> Path:
    if not target:
        target = "preview/preview.pdf"
    p = Path(str(target).replace("\\", "/"))
    if p.is_absolute():
        return p
    return out_dir / p


def _natural_pngs(directory: Path) -> list[Path]:
    files = [p for p in directory.iterdir() if p.is_file() and p.suffix.lower() == ".png"]
    if not files:
        return []
    patterned = [p for p in files if re.search(r"(?:page|slide)[-_]?0*(\d+)", p.stem, re.I)]
    pool = patterned or files
    def key(p: Path) -> tuple[int, str]:
        m = re.search(r"(\d+)(?!.*\d)", p.stem)
        return (int(m.group(1)) if m else 10**9, p.name.lower())
    return sorted(pool, key=key)


def _find_soffice(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for name in ("soffice", "libreoffice", "soffice.bin", "libreoffice7.6", "libreoffice7.5",
                 "soffice.exe", "libreoffice.exe"):
        found = shutil.which(name)
        if found:
            return found
    common = [
        "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice",
        "/opt/libreoffice/program/soffice", "/snap/bin/libreoffice",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    for p in common:
        if Path(p).is_file():
            return p
    return None


def _run(cmd: Sequence[str], timeout: int, env: Mapping[str, str] | None = None) -> dict[str, Any]:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, env=dict(env) if env else None)
        return {"command": [str(x) for x in cmd], "returncode": proc.returncode,
                "stdout": (proc.stdout or "")[-8000:], "stderr": (proc.stderr or "")[-8000:], "ok": proc.returncode == 0}
    except subprocess.TimeoutExpired as exc:
        return {"command": [str(x) for x in cmd], "returncode": -9, "stdout": (exc.stdout or "")[-4000:] if isinstance(exc.stdout, str) else "",
                "stderr": "Renderer timed out", "ok": False}
    except Exception as exc:
        return {"command": [str(x) for x in cmd], "returncode": -1, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}", "ok": False}


def _soffice_to_pdf(exe: str, pptx_path: Path, tmp: Path, timeout: int) -> tuple[Path | None, dict[str, Any]]:
    tmp.mkdir(parents=True, exist_ok=True)
    profile = tmp / "lo_profile"
    try:
        profile.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    before = set(tmp.glob("*.pdf"))
    cmd = [exe, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", str(tmp),
           f"-env:UserInstallation={profile.resolve().as_uri()}", str(pptx_path)]
    result = _run(cmd, timeout=timeout)
    pdfs = [p for p in tmp.glob("*.pdf") if p not in before]
    if not pdfs:
        # Some launchers put the output elsewhere or take a moment.
        candidates = [tmp / (pptx_path.stem + ".pdf")]
        pdfs = [p for p in candidates if p.is_file()]
    if pdfs:
        return pdfs[0], result
    return None, result


def _pdf_to_png_fitz(pdf: Path, png_dir: Path, dpi: int, prefix: str = "slide") -> tuple[list[Path], dict[str, Any]]:
    if not FITZ_AVAILABLE:
        return [], {"error": "PyMuPDF not available"}
    doc = fitz.open(str(pdf))
    out: list[Path] = []
    try:
        total = len(doc)
        width = max(2, len(str(total)))
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            fp = png_dir / f"{prefix}-{i:0{width}d}.png"
            pix.save(str(fp))
            out.append(fp)
    finally:
        doc.close()
    return out, {"pages": len(out), "dpi": dpi}


def _pdf_to_png_pdftoppm(exe: str, pdf: Path, png_dir: Path, dpi: int, timeout: int) -> tuple[list[Path], dict[str, Any]]:
    tmp = png_dir / "_pdftoppm_tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    prefix = tmp / "render"
    res = _run([exe, "-png", "-r", str(dpi), str(pdf), str(prefix)], timeout=timeout)
    files = sorted(tmp.glob("render-*.png"), key=lambda p: int(re.search(r"(\d+)$", p.stem).group(1)) if re.search(r"(\d+)$", p.stem) else 0)
    out: list[Path] = []
    try:
        width = max(2, len(str(len(files))))
        for i, f in enumerate(files, 1):
            dst = png_dir / f"slide-{i:0{width}d}.png"
            shutil.copy2(f, dst)
            out.append(dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out, res


def _load_pptx(pptx_path: Path) -> Any:
    if not PPTX_AVAILABLE:
        raise RuntimeError("python-pptx is not available")
    return Presentation(str(pptx_path))


def _slide_text_blocks(prs: Any) -> list[list[str]]:
    pages: list[list[str]] = []
    for slide in prs.slides:
        blocks: list[str] = []
        for shape in slide.shapes:
            try:
                nm = (getattr(shape, "name", "") or "").lower()
            except Exception:
                nm = ""
            # Exclude chrome that the template or our materialised footer adds;
            # content overflow/missing text is what this check is for.
            if any(k in nm for k in ("date placeholder", "footer placeholder", "slide number placeholder")):
                continue
            if getattr(shape, "has_text_frame", False):
                txt = str(shape.text or "").strip()
                if txt:
                    blocks.append(txt)
            elif getattr(shape, "has_table", False):
                try:
                    for row in shape.table.rows:
                        for cell in row.cells:
                            txt = str(cell.text or "").strip()
                            if txt:
                                blocks.append(txt)
                except Exception:
                    pass
        pages.append(blocks)
    return pages


def _slide_title_text(slide: Any) -> str:
    try:
        if slide.shapes.title is not None and slide.shapes.title.has_text_frame:
            return str(slide.shapes.title.text or "").strip()
    except Exception:
        pass
    try:
        for ph in slide.placeholders:
            t = str(ph.placeholder_format.type)
            if "TITLE" in t and "SUBTITLE" not in t and ph.has_text_frame:
                return str(ph.text or "").strip()
    except Exception:
        pass
    return ""


def _pdf_page_texts(pdf: Path) -> list[str]:
    if FITZ_AVAILABLE:
        doc = fitz.open(str(pdf))
        try:
            return [str(page.get_text("text") or "") for page in doc]
        finally:
            doc.close()
    if PYPDF_AVAILABLE:
        reader = PdfReader(str(pdf))
        texts = []
        for p in reader.pages:
            try:
                texts.append(str(p.extract_text() or ""))
            except Exception:
                texts.append("")
        return texts
    return []


def _pdf_page_count(pdf: Path) -> int | None:
    if FITZ_AVAILABLE:
        try:
            doc = fitz.open(str(pdf))
            try:
                return len(doc)
            finally:
                doc.close()
        except Exception:
            pass
    if PYPDF_AVAILABLE:
        try:
            return len(PdfReader(str(pdf)).pages)
        except Exception:
            pass
    return None


def _normalise_tokens(text: str) -> tuple[list[str], list[str]]:
    s = unicodedata.normalize("NFKC", text or "").lower()
    # Normalise common line-break hyphenation from PDF extraction without
    # fusing the two halves into a different token ("long-\nterm" -> "long term").
    s = re.sub(r"([a-z])-\s*\n\s*([a-z])", r"\1 \2", s)
    latin = re.findall(r"[a-z0-9]+", s)
    latin = [t for t in latin if len(t) >= 2 or t.isdigit()]
    cjk_chars = re.findall(r"[\u3400-\u9fff]", s)
    cjk_bigrams = ["".join(cjk_chars[i:i + 2]) for i in range(max(0, len(cjk_chars) - 1))]
    return latin, cjk_bigrams


def _text_coverage(expected_text: str, actual_text: str) -> dict[str, Any]:
    e_lat, e_cjk = _normalise_tokens(expected_text)
    a_lat, a_cjk = _normalise_tokens(actual_text)
    a_lat_set, a_cjk_set = set(a_lat), set(a_cjk)
    missing_lat = sorted(set(e_lat) - a_lat_set)
    missing_cjk = sorted(set(e_cjk) - a_cjk_set)
    total = len(set(e_lat)) + len(set(e_cjk))
    missing = len(missing_lat) + len(missing_cjk)
    coverage = 1.0 if total == 0 else (total - missing) / total
    return {
        "coverage": round(coverage, 4),
        "expected_latin_tokens": len(set(e_lat)),
        "expected_cjk_bigrams": len(set(e_cjk)),
        "missing_latin_tokens": missing_lat[:30],
        "missing_cjk_bigrams": missing_cjk[:20],
        "missing_count": missing,
    }


def _png_blank(path: Path) -> dict[str, Any]:
    if not PIL_AVAILABLE:
        return {"checked": False, "reason": "Pillow unavailable"}
    try:
        with Image.open(path) as im:
            gray = im.convert("L")
            stat = ImageStat.Stat(gray)
            width, height = im.size
            # A blank/near-blank page has almost no tonal variance or only a
            # single flat tone.  Text pages always exceed this.
            std = float(stat.stddev[0]) if stat.stddev else 0.0
            hist = gray.histogram()
            tones = sum(1 for v in hist if v > 0)
            mean = float(stat.mean[0]) if stat.mean else 0.0
            return {"checked": True, "width": width, "height": height, "mean_gray": round(mean, 2),
                    "std_gray": round(std, 2), "tones": tones,
                    "blank": bool(std < 1.5 or tones <= 2)}
    except Exception as exc:
        return {"checked": False, "reason": f"{type(exc).__name__}: {exc}"}


def _count_shapes(slide: Any) -> dict[str, int]:
    out = {"pictures": 0, "tables": 0, "charts": 0, "shapes": 0}
    try:
        for sh in slide.shapes:
            out["shapes"] += 1
            if getattr(sh, "shape_type", None) is not None:
                st = str(sh.shape_type)
                if "PICTURE" in st:
                    out["pictures"] += 1
                if "TABLE" in st or getattr(sh, "has_table", False):
                    out["tables"] += 1
                if "CHART" in st or getattr(sh, "has_chart", False):
                    out["charts"] += 1
    except Exception:
        pass
    return out


def _pdf_fonts(pdf: Path) -> list[str]:
    if not FITZ_AVAILABLE:
        return []
    fonts: set[str] = set()
    try:
        doc = fitz.open(str(pdf))
        try:
            for page in doc:
                for font in page.get_fonts(full=True) or []:
                    name = ""
                    if isinstance(font, (tuple, list)):
                        # (xref, ext, type, basefont, name, encoding, ...)
                        if len(font) > 3:
                            name = str(font[3])
                        elif font:
                            name = str(font[0])
                    else:
                        name = str(font)
                    name = re.sub(r"^[A-Z]{6}\+", "", name).strip()
                    if name:
                        fonts.add(name)
        finally:
            doc.close()
    except Exception:
        pass
    return sorted(fonts)


def _pdf_page_images(pdf: Path) -> list[int]:
    if not FITZ_AVAILABLE:
        return []
    counts = []
    try:
        doc = fitz.open(str(pdf))
        try:
            for page in doc:
                try:
                    counts.append(len(page.get_images(full=True) or []))
                except Exception:
                    counts.append(0)
        finally:
            doc.close()
    except Exception:
        return []
    return counts


def _pdf_images_from_pngs(png_paths: list[Path]) -> list[dict[str, Any]]:
    out = []
    for p in png_paths:
        out.append({"path": str(p), **_png_blank(p)})
    return out


def _optional_build_report(out_dir: Path, explicit: str | None) -> Mapping[str, Any] | None:
    for cand in ([Path(explicit)] if explicit else []) + [out_dir / "build_report.json", out_dir.parent / "work" / "build_report.json"]:
        try:
            if cand.is_file():
                data = load_json(cand)
                if isinstance(data, Mapping):
                    return data
        except Exception:
            pass
    return None


def render_check(pptx_path: Path, out_dir: Path, context: Mapping[str, Any] | None = None,
                 *, external_pdf: Path | None = None, external_png_dir: Path | None = None,
                 dpi: int = 150, renderer: str | None = None, timeout: int = 300,
                 build_report_path: str | None = None) -> dict[str, Any]:
    context = context or {}
    targets = context.get("targets") or {}
    out_dir = out_dir.resolve()
    pdf_out = _resolve_out_path(out_dir, targets.get("pdf") or "preview/preview.pdf")
    png_dir_rel = str(targets.get("png_dir") or Path(str(targets.get("pdf") or "preview/preview.pdf")).parent)
    if png_dir_rel in (".", ""):
        png_dir_rel = "preview"
    png_dir = out_dir / png_dir_rel
    pdf_out.parent.mkdir(parents=True, exist_ok=True)
    png_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now(),
        "pptx_path": str(pptx_path),
        "pdf_path": str(pdf_out),
        "png_dir": str(png_dir),
        "png_paths": [],
        "renderer": {},
        "page_counts": {"pptx": None, "pdf": None, "png": None},
        "checks": {},
        "errors": [], "warnings": [],
        "checked": False,
        "status_note": "",
    }

    # PPTX open + page count (and content readers) ---------------------------
    prs = None
    try:
        prs = _load_pptx(pptx_path)
        report["page_counts"]["pptx"] = len(prs.slides)
    except Exception as exc:
        report["errors"].append(f"PPTX could not be opened: {type(exc).__name__}: {exc}")
        report["checked"] = False
        report["status_note"] = "pptx_unreadable"
        dump_json(out_dir / "render_report.json", report)
        return report

    # Acquire PDF ------------------------------------------------------------
    temp_root = Path(tempfile.mkdtemp(prefix="pe-deck-render-"))
    source_pdf: Path | None = None
    try:
        if external_pdf is not None:
            if not external_pdf.is_file():
                report["errors"].append(f"External PDF not found: {external_pdf}")
            else:
                source_pdf = external_pdf
                shutil.copy2(source_pdf, pdf_out)
                report["renderer"] = {"mode": "external-pdf", "path": str(external_pdf)}
        else:
            exe = _find_soffice(renderer)
            if exe is None:
                report["errors"].append("No LibreOffice/soffice executable found and no --pdf was supplied.")
                report["status_note"] = "renderer_unavailable"
            else:
                pdf_tmp, res = _soffice_to_pdf(exe, pptx_path, temp_root, timeout)
                report["renderer"] = {"mode": "soffice", "executable": exe, "result": res}
                if pdf_tmp is not None:
                    source_pdf = pdf_tmp
                    shutil.copy2(pdf_tmp, pdf_out)
                else:
                    report["errors"].append("LibreOffice did not produce a PDF; see renderer.result.")
                    report["status_note"] = "soffice_failed"
    except Exception as exc:
        report["errors"].append(f"PDF rendering failed: {type(exc).__name__}: {exc}")
        report["status_note"] = "pdf_render_error"

    # page count of PDF
    if pdf_out.is_file():
        report["page_counts"]["pdf"] = _pdf_page_count(pdf_out)
    else:
        report["page_counts"]["pdf"] = None

    # Acquire PNGs -----------------------------------------------------------
    png_paths: list[Path] = []
    png_source = "none"
    if external_png_dir is not None:
        if not external_png_dir.is_dir():
            report["errors"].append(f"External PNG directory not found: {external_png_dir}")
        else:
            png_paths = _natural_pngs(external_png_dir)
            png_source = "external-png-dir"
    if not png_paths and source_pdf is not None:
        if external_png_dir is not None:
            # fall through to PDF conversion when external PNGs are absent
            pass
        if FITZ_AVAILABLE:
            try:
                # clean our standard names first to avoid stale pages
                for old in png_dir.glob("slide-*.png"):
                    try:
                        old.unlink()
                    except OSError:
                        pass
                converted, fitz_info = _pdf_to_png_fitz(source_pdf, png_dir, dpi)
                png_paths = converted
                png_source = "pymupdf"
                report["renderer"]["pdf_to_png"] = fitz_info
            except Exception as exc:
                report["warnings"].append(f"PyMuPDF PDF->PNG failed: {type(exc).__name__}: {exc}")
        if not png_paths:
            pdftoppm = shutil.which("pdftoppm")
            if pdftoppm:
                try:
                    for old in png_dir.glob("slide-*.png"):
                        try:
                            old.unlink()
                        except OSError:
                            pass
                    converted, pop_info = _pdf_to_png_pdftoppm(pdftoppm, source_pdf, png_dir, dpi, timeout)
                    png_paths = converted
                    png_source = "pdftoppm"
                    report["renderer"]["pdf_to_png"] = pop_info
                except Exception as exc:
                    report["warnings"].append(f"pdftoppm PDF->PNG failed: {type(exc).__name__}: {exc}")
    if not png_paths and external_png_dir is not None:
        # Use whatever external PNG directory contained, if any, even if PDF is missing.
        png_paths = _natural_pngs(external_png_dir) if external_png_dir.is_dir() else []
        png_source = "external-png-dir"
    # Copy/generate standard names for external pngs.
    if png_paths and png_source == "external-png-dir":
        try:
            for old in png_dir.glob("slide-*.png"):
                try:
                    old.unlink()
                except OSError:
                    pass
            width = max(2, len(str(len(png_paths))))
            standard: list[Path] = []
            for i, src in enumerate(png_paths, 1):
                dst = png_dir / f"slide-{i:0{width}d}.png"
                shutil.copy2(src, dst)
                standard.append(dst)
            png_paths = standard
        except Exception as exc:
            report["warnings"].append(f"Could not copy external PNGs to preview/standard names: {type(exc).__name__}: {exc}")
    report["renderer"]["png_source"] = png_source
    report["png_paths"] = [str(p) for p in png_paths]
    report["page_counts"]["png"] = len(png_paths)

    # Optional: satisfy explicitly required PNG filenames from the contract.
    required_files = (context.get("output_contract") or {}).get("required_files") or []
    req_pngs = [str(f) for f in required_files if str(f).lower().endswith(".png")]
    for f in req_pngs:
        rel = Path(f.replace("\\", "/"))
        dst = rel if rel.is_absolute() else out_dir / rel
        # If it is a standard slide-XX.png name, it already exists.  Otherwise
        # map by page number or default to page 1 when only one image is listed.
        if dst.exists():
            continue
        m = re.search(r"(\d+)(?!.*\d)", dst.stem)
        idx = int(m.group(1)) if m else 1
        if 1 <= idx <= len(png_paths):
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(png_paths[idx - 1], dst)
            except Exception:
                pass

    # Checks -----------------------------------------------------------------
    checks: dict[str, Any] = {}
    if prs is not None:
        checks["pptx_pages"] = len(prs.slides)
        checks["pptx_shapes"] = [_count_shapes(s) for s in prs.slides]
    checks["page_counts_match"] = bool(
        report["page_counts"]["pptx"] is not None and report["page_counts"]["pdf"] is not None
        and report["page_counts"]["png"] is not None
        and report["page_counts"]["pptx"] == report["page_counts"]["pdf"] == report["page_counts"]["png"]
    )
    if not checks["page_counts_match"]:
        report["warnings"].append(f"Page count mismatch: {report['page_counts']}")
    if pdf_out.is_file():
        report["checks"]["pdf_pages"] = report["page_counts"]["pdf"]

    pdf_texts = _pdf_page_texts(pdf_out) if pdf_out.is_file() else []
    if not pdf_texts and pdf_out.is_file():
        report["warnings"].append("No PDF text extractor (PyMuPDF/pypdf) available or PDF has no extractable text.")
    # Text coverage per page
    if prs is not None and pdf_texts:
        pages_text = _slide_text_blocks(prs)
        text_rows = []
        min_cov = 1.0
        for i, (slide, blocks) in enumerate(zip(prs.slides, pages_text), 1):
            expected = "\n".join(blocks)
            actual = pdf_texts[i - 1] if i - 1 < len(pdf_texts) else ""
            cov = _text_coverage(expected, actual)
            title = _slide_title_text(slide)
            title_cov = None
            if title:
                title_cov = _text_coverage(title, actual)
            row = {"slide": i, "blocks": len(blocks), "text": cov, "title": title_cov}
            text_rows.append(row)
            min_cov = min(min_cov, cov["coverage"])
        checks["text"] = {"pages": text_rows, "min_coverage": min_cov,
                          "threshold": 0.90}
        if min_cov < 0.90:
            report["warnings"].append(f"Low rendered-text coverage on at least one slide (min={min_cov:.3f}). Inspect missing tokens; PDF extraction may omit some glyphs.")
    elif prs is not None and not pdf_texts:
        checks["text"] = {"available": False}

    # PNG blank / size checks
    png_info = _pdf_images_from_pngs(png_paths)
    checks["pngs"] = png_info
    blanks = [p for p in png_info if p.get("checked") and p.get("blank")]
    if blanks:
        report["warnings"].append(f"{len(blanks)} PNG page(s) look blank/near-blank: {[Path(p['path']).name for p in blanks][:8]}")
    if not png_paths:
        report["errors"].append("No page PNG previews were generated.")
    if report["page_counts"]["pptx"] and len(png_paths) and report["page_counts"]["pptx"] != len(png_paths):
        report["warnings"].append(f"PNG count {len(png_paths)} != PPTX slides {report['page_counts']['pptx']}.")

    # Image presence check (expected pictures vs PDF embedded images, where available)
    if prs is not None and pdf_out.is_file():
        try:
            pdf_imgs = _pdf_page_images(pdf_out) if FITZ_AVAILABLE else []
            pic_rows = []
            for i, slide in enumerate(prs.slides):
                info = checks["pptx_shapes"][i] if i < len(checks["pptx_shapes"]) else {}
                pic_rows.append({"slide": i + 1, "pptx_pictures": info.get("pictures", 0),
                                 "pptx_tables": info.get("tables", 0),
                                 "pdf_images": pdf_imgs[i] if i < len(pdf_imgs) else None})
            checks["images"] = pic_rows
            if pdf_imgs:
                for r in pic_rows:
                    if r["pptx_pictures"] > 0 and (r["pdf_images"] or 0) == 0:
                        report["warnings"].append(f"Slide {r['slide']} has a PPTX picture but the PDF page exposes 0 images; inspect the export.")
        except Exception:
            pass

    # Font check
    fonts = _pdf_fonts(pdf_out) if pdf_out.is_file() else []
    build_report = _optional_build_report(out_dir, build_report_path)
    required_fonts: list[str] = []
    missing_fonts: list[str] = []
    if build_report:
        fp = build_report.get("font_plan") or {}
        for k in ("major_latin", "minor_latin", "cjk_title", "cjk_body"):
            v = fp.get(k)
            if isinstance(v, str) and v and v not in required_fonts:
                required_fonts.append(v)
        missing = fp.get("missing_fonts") or []
        if isinstance(missing, list):
            missing_fonts = [str(x) for x in missing]
    checks["fonts"] = {"pdf_fonts": fonts, "required_fonts": required_fonts, "missing_fonts": missing_fonts}
    if missing_fonts:
        report["warnings"].append(f"The template used fonts unavailable at build time: {missing_fonts}. Fallbacks may have been applied; inspect the PDF.")

    # Three-way page count + actual PDF + PNG presence.
    counts_ok = checks.get("page_counts_match", False)
    report["checks"] = checks
    report["checked"] = bool(counts_ok and pdf_out.is_file() and bool(png_paths))
    if report["checked"]:
        report["status_note"] = "rendered and checked"
    elif report["errors"]:
        report["status_note"] = report["status_note"] or "render_failed"
    else:
        report["status_note"] = "page_count_or_preview_incomplete"
    report["page_counts_ok"] = counts_ok
    report["preview_ready"] = bool(pdf_out.is_file() and png_paths)
    report["build_report_path"] = str(build_report_path) if build_report_path else None
    dump_json(out_dir / "render_report.json", report)
    try:
        shutil.rmtree(temp_root, ignore_errors=True)
    except Exception:
        pass
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render and inspect the final PPTX using real export tools.")
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--case-context", default="/app/work/case_context.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--pdf", help="Externally rendered PDF preview to use")
    ap.add_argument("--png-dir", help="Directory of externally rendered per-page PNGs")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--renderer", help="Explicit soffice/libreoffice executable")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--build-report")
    args = ap.parse_args(argv)
    context = None
    try:
        if Path(args.case_context).is_file():
            context = load_json(args.case_context)
    except Exception as exc:
        print(f"WARNING: could not load case context: {exc}", file=sys.stderr)
    report = render_check(Path(args.pptx), Path(args.out), context,
                          external_pdf=Path(args.pdf) if args.pdf else None,
                          external_png_dir=Path(args.png_dir) if args.png_dir else None,
                          dpi=args.dpi, renderer=args.renderer, timeout=args.timeout,
                          build_report_path=args.build_report)
    summary = {
        "checked": report["checked"], "page_counts": report["page_counts"],
        "pdf_path": report["pdf_path"], "png_count": report["page_counts"].get("png"),
        "errors": report["errors"][:5], "warnings": report["warnings"][:8],
        "render_report": str(Path(args.out) / "render_report.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if report["checked"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
