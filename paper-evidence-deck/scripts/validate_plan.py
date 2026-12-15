#!/usr/bin/env python3
"""Validate the narrative/evidence plan before building the PPTX.

Usage:
    python3 validate_plan.py --plan /app/work/deck_plan.json \
        --paper-evidence /app/work/paper_evidence.json \
        --case-context /app/work/case_context.json \
        [--template-profile /app/work/template_profile.json] \
        [--out /app/work/plan_validation.json]

This tool is deliberately conservative about blocking errors: structural
problems, missing evidence anchors, fabricated citations and missing notes are
errors; style/length/numeric warnings are reported so the presenter can decide
whether to shorten a page.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    canonical_refs, compact_for_match, compact_ws, dump_json, load_json,
    normalize_for_match, normalize_plan, notes_to_text, parse_int,
    slide_assets, slide_text, text_stats,
)

try:
    from pptx import Presentation  # type: ignore
    PPTX_AVAILABLE = True
except Exception:  # pragma: no cover
    PPTX_AVAILABLE = False


REF_IN_TEXT_RE = re.compile(
    r"(?:Supplementary\s+|Supplemental\s+)?(?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*"
    r"[SA]?\d+(?:[.\-–—]\d+)?(?:[a-zA-Z]|\([a-zA-Z]\))?",
    re.I,
)
QUOTE_VERBS = {
    "experimental_result", "schematic", "quoted_statement", "derived", "prior_work",
    "limitation", "mixed",
}
TITLE_EXEMPT = {"title", "agenda", "section", "closing"}


def _err(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def _note_terms(text: str) -> set[str]:
    s = normalize_for_match(text)
    words = re.findall(r"[a-z0-9]+", s)
    cjk = "".join(re.findall(r"[\u3400-\u9fff]", s))
    bigrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)} if len(cjk) > 1 else set()
    return {w for w in words if len(w) > 1} | bigrams


def _overlap_ratio(a: str, b: str) -> float:
    ta, tb = _note_terms(a), _note_terms(b)
    if not ta:
        return 0.0
    return len(ta & tb) / max(1, len(ta))


def _load_existing_slide_count(ctx: Mapping[str, Any], profile: Mapping[str, Any] | None) -> tuple[int, list[str]]:
    warnings: list[str] = []
    start = ctx.get("starting_deck")
    if not start:
        return 0, warnings
    if profile and isinstance(profile.get("starting_deck"), Mapping) and profile["starting_deck"].get("slide_count") is not None:
        return int(profile["starting_deck"]["slide_count"]), warnings
    if PPTX_AVAILABLE and Path(str(start)).is_file():
        try:
            return len(Presentation(str(start)).slides), warnings
        except Exception as exc:
            warnings.append(f"Could not open starting deck to count slides: {type(exc).__name__}: {exc}")
    warnings.append("Starting deck exists but its slide count could not be read; existing slides were treated as unknown for count checks.")
    return 0, warnings


def validate(plan_raw: Mapping[str, Any], evidence: Mapping[str, Any], ctx: Mapping[str, Any],
             profile: Mapping[str, Any] | None = None) -> dict[str, Any]:
    plan = normalize_plan(plan_raw)
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    deck = plan["deck"]
    slides = plan["slides"]
    language = str(deck.get("language") or (ctx.get("constraints") or {}).get("language") or "en")
    is_zh = language.lower().startswith("zh")
    max_slides = parse_int((ctx.get("constraints") or {}).get("max_slides"))
    target_slides = parse_int((ctx.get("constraints") or {}).get("target_slides"))
    start_preserved = bool((ctx.get("mode") == "edit") and ctx.get("starting_deck"))
    existing_count, ex_warn = _load_existing_slide_count(ctx, profile)
    warnings.extend(_err("existing_slide_count", w) for w in ex_warn)
    preserve_entries = [s for s in slides if s.get("preserve")]
    new_slides = [s for s in slides if not s.get("preserve")]
    total_count = (existing_count if start_preserved else 0) + len(new_slides)
    if max_slides is not None and total_count > max_slides:
        errors.append(_err("slide_limit", f"Planned total slides {total_count} exceeds max_slides={max_slides} (existing {existing_count if start_preserved else 0}, new {len(new_slides)})."))
    if not new_slides:
        errors.append(_err("empty_plan", "No new slides were planned."))
    if target_slides is not None and max_slides is not None and max_slides < target_slides:
        warnings.append(_err("inconsistent_case_limit", f"Case says target_slides={target_slides} but max_slides={max_slides}."))

    # Basic deck metadata.
    if not str(deck.get("title") or "").strip():
        warnings.append(_err("deck_title", "deck.title is empty; the cover will need a title."))
    if not str(deck.get("main_line") or "").strip():
        warnings.append(_err("main_line", "deck.main_line is not stated; readers will not see the narrative spine."))
    if not deck.get("audience"):
        warnings.append(_err("audience", "deck.audience is empty; use the case constraints if available."))
    if parse_int(deck.get("time_minutes")) is None and parse_int((ctx.get("constraints") or {}).get("time_minutes")) is not None:
        warnings.append(_err("time", "deck.time_minutes is empty; the case specifies a time budget."))

    # Paper text and reference whitelist.
    pages = evidence.get("pages") or []
    paper_full = "\n".join(str(p.get("text") or "") for p in pages)
    captions_text = "\n".join(str(c.get("caption") or "") for c in (evidence.get("captions") or []))
    paper_match = normalize_for_match(paper_full + "\n" + captions_text)
    paper_compact = compact_for_match(paper_full + "\n" + captions_text)
    scanned = bool((evidence.get("source") or {}).get("scanned"))
    page_count = parse_int((evidence.get("source") or {}).get("page_count"))
    known_caption_refs = set()
    caption_page: dict[str, int] = {}
    for key in ("figures", "tables"):
        for item in evidence.get(key) or []:
            ref = item.get("paper_ref")
            if ref:
                known_caption_refs.add(ref)
                if item.get("page") is not None:
                    caption_page[ref] = int(item["page"])
    for c in evidence.get("captions") or []:
        ref = c.get("paper_ref")
        if ref:
            known_caption_refs.add(ref)
            caption_page.setdefault(ref, int(c.get("page") or 0))
    in_text_refs: set[str] = set()
    for m in REF_IN_TEXT_RE.finditer(paper_full):
        in_text_refs.update(canonical_refs(m.group(0)))
    known_refs = known_caption_refs | in_text_refs

    # Caption heuristic for schematic vs experimental sources.
    caption_kind_hint: dict[str, str] = {}
    schematic_words = ("overview", "architecture", "workflow", "schematic", "framework", "pipeline diagram", "illustration", "示意图", "流程", "架构")
    data_words = ("result", "performance", "latency", "accuracy", "energy", "measurement", "benchmark", "table", "ablation", "结果", "性能", "测量")
    for key in ("figures", "tables"):
        for item in evidence.get(key) or []:
            cap = str(item.get("caption") or "").lower()
            if any(w in cap for w in schematic_words):
                caption_kind_hint[item.get("paper_ref")] = "schematic"
            elif any(w in cap for w in data_words):
                caption_kind_hint[item.get("paper_ref")] = "experimental_result"

    required_questions = (ctx.get("constraints") or {}).get("required_questions") or []
    if not isinstance(required_questions, list):
        required_questions = [required_questions]
    all_presenter_text = "\n".join(
        "\n".join([s.get("title", ""), s.get("claim", ""), s.get("notes", ""),
                   " ".join(b["text"] for b in s.get("bullets", []))]) for s in slides
    )
    question_coverage = []
    for q in required_questions:
        q_text = str(q)
        tokens = _note_terms(q_text)
        # Ignore very common question words for the coverage hint.
        stop = {"what", "which", "does", "the", "and", "for", "with", "about", "how", "are", "this", "that", "from"}
        tokens = {t for t in tokens if t not in stop}
        hit = bool(tokens and any(t in normalize_for_match(all_presenter_text) for t in tokens))
        question_coverage.append({"question": q_text, "tokens_hit": hit})
        if not hit and tokens:
            warnings.append(_err("required_question", "A case-required question is not visibly addressed in titles, bullets or notes.", question=q_text))

    role_set = set()
    image_assets_total = 0
    evidence_items_total = 0
    duplicate_texts = []
    for idx, s in enumerate(slides, 1):
        ordinal = s.get("_ordinal", idx)
        if s.get("preserve"):
            si = parse_int(s.get("slide_index"))
            if start_preserved and (si is None or si < 1 or si > existing_count):
                errors.append(_err("preserve_index", f"Preserved slide entry {ordinal} must reference an existing starting-deck slide index 1..{existing_count}.", slide=ordinal))
            if s.get("role"):
                role_set.add(str(s.get("role")))
            # A preserved entry may carry evidence metadata; do not require a
            # new title/claim/notes because the original slide is authoritative.
            continue
        role = s.get("role") or "other"
        role_set.add(role)
        title = s.get("title") or ""
        claim = s.get("claim") or ""
        bullets = s.get("bullets") or []
        notes = s.get("notes") or ""
        text = slide_text(s)
        stats = text_stats(text)
        asset_list = s.get("assets") or []
        image_assets_total += len(asset_list)
        evd = s.get("evidence") if isinstance(s.get("evidence"), Mapping) else {}
        items = evd.get("items") if isinstance(evd.get("items"), list) else []

        if not title:
            errors.append(_err("missing_title", "Every generated slide needs a visible title.", slide=ordinal, role=role))
        if role not in {"title", "agenda", "section", "closing"} and not claim:
            errors.append(_err("missing_claim", "A content slide needs a one-sentence claim, not just a topic label.", slide=ordinal))
        if role in TITLE_EXEMPT and bullets:
            warnings.append(_err("title_slide_bullets", "Title/section/closing slide carries bullets; check whether they should be on a content slide.", slide=ordinal))
        if len(bullets) > 6:
            errors.append(_err("bullet_count", f"{len(bullets)} bullets is too dense for one page (>6); split or shorten the page.", slide=ordinal, count=len(bullets)))
        elif len(bullets) > 4:
            warnings.append(_err("bullet_density", f"{len(bullets)} bullets may be dense on one page; prefer 3-4 short points.", slide=ordinal, count=len(bullets)))
        for b in bullets:
            bt = b["text"]
            tstat = text_stats(bt)
            if tstat["cjk_chars"] >= 10 and tstat["chars"] > 80:
                warnings.append(_err("bullet_length", "A Chinese bullet is long (>80 chars); split it or move detail to notes.", slide=ordinal, preview=bt[:80]))
            elif tstat["latin_words"] >= 8 and tstat["chars"] > 200:
                warnings.append(_err("bullet_length", "An English bullet is long (>200 chars); split it or move detail to notes.", slide=ordinal, preview=bt[:90]))
        if stats["chars"] > 1500:
            errors.append(_err("page_density", "Page text is extremely long (>1500 chars); split the page rather than shrinking it.", slide=ordinal, chars=stats["chars"]))
        elif stats["chars"] > 1000:
            warnings.append(_err("page_density", "Page text is dense (>1000 chars); consider moving detail to speaker notes.", slide=ordinal, chars=stats["chars"]))

        if not notes or not notes.strip():
            if role not in {"title"}:
                errors.append(_err("missing_notes", "Speaker notes are required and must explain transitions/conditions, not restate slide text.", slide=ordinal))
            else:
                warnings.append(_err("missing_notes", "Title slide has no speaker notes.", slide=ordinal))
        else:
            if len(notes.strip()) < 30:
                warnings.append(_err("short_notes", "Speaker notes are very short (<30 chars).", slide=ordinal))
            if claim and len(claim) > 20 and normalize_for_match(claim) in normalize_for_match(notes):
                target = warnings if role in TITLE_EXEMPT else errors
                target.append(_err("notes_repeat_claim", "Speaker notes repeat the slide claim verbatim; use them for transition/context/Q&A instead.", slide=ordinal))
            elif title and len(title) > 20 and normalize_for_match(title) in normalize_for_match(notes):
                warnings.append(_err("notes_repeat_title", "Speaker notes contain the slide title verbatim.", slide=ordinal))
            if _overlap_ratio(text, notes) > 0.78:
                warnings.append(_err("notes_overlap", "Speaker notes have very high word overlap with the slide text.", slide=ordinal))
            if not s.get("notes_source") and s.get("evidence", {}).get("source_anchor"):
                # Not a requirement, but flag missing provenance in notes only if
                # the author wants strict narration provenance.  Kept as a soft
                # hint because evidence_map is the primary provenance record.
                pass

        # Evidence anchors ---------------------------------------------------
        top_quote = str(evd.get("verbatim_quote") or evd.get("quote") or "").strip()
        top_anchor = str(evd.get("source_anchor") or evd.get("locator") or "").strip()
        ev_kind = str(evd.get("kind") or "").strip()
        quotes: list[str] = []
        if top_quote:
            quotes.append(top_quote)
        for it in items:
            if not isinstance(it, Mapping):
                continue
            for qk in ("verbatim_anchor", "verbatim_quote", "quote"):
                if it.get(qk):
                    quotes.append(str(it[qk]))
            if it.get("caption") and not it.get("verbatim_anchor"):
                # A caption is evidence only when explicitly marked as a quote.
                pass
        if not evd and role not in {"title", "agenda", "section", "closing"}:
            errors.append(_err("missing_evidence", "Content slide has no evidence mapping.", slide=ordinal))
        elif role not in {"title", "agenda", "section", "closing"}:
            if not top_anchor and not items:
                errors.append(_err("missing_anchor", "Evidence mapping needs a locator/source_anchor and/or evidence items.", slide=ordinal))
            if not quotes:
                errors.append(_err("missing_quote", "Evidence mapping needs a verbatim quote/anchor from the paper.", slide=ordinal))
            if ev_kind and ev_kind not in QUOTE_VERBS:
                warnings.append(_err("unknown_evidence_kind", f"Unknown evidence kind {ev_kind!r}; use one of {sorted(QUOTE_VERBS)}.", slide=ordinal))
            if not ev_kind:
                warnings.append(_err("missing_evidence_kind", "Evidence kind (experimental_result/schematic/derived/etc.) is not stated.", slide=ordinal))
            for q in quotes:
                if len(q.strip()) < 8:
                    warnings.append(_err("short_quote", "Evidence quote is very short; consider a more diagnostic verbatim anchor.", slide=ordinal, quote=q[:100]))
                    continue
                if scanned or not paper_full.strip():
                    warnings.append(_err("quote_unchecked", "Source text layer is missing/scanned, so a verbatim quote could not be verified.", slide=ordinal))
                    continue
                parts = [p.strip() for p in re.split(r"…|\.\.\.", q) if p.strip() and len(p.strip()) >= 6]
                if not parts:
                    parts = [q]
                found = all(normalize_for_match(p) in paper_match or compact_for_match(p) in paper_compact for p in parts)
                if not found:
                    # Also try the caption-only text in case the page text
                    # extraction reflows the caption.
                    cap_match = normalize_for_match(captions_text)
                    found = all(normalize_for_match(p) in cap_match or compact_for_match(p) in compact_for_match(captions_text) for p in parts)
                if not found:
                    errors.append(_err("quote_not_found", "Evidence quote was not found verbatim in the paper text/captions.", slide=ordinal, quote=q[:160]))
            # kind versus caption/claim heuristics
            refs_in_use = set()
            for it in items:
                if isinstance(it, Mapping) and it.get("paper_ref"):
                    refs_in_use.update(canonical_refs(it.get("paper_ref")))
            for a in asset_list:
                if a.get("paper_ref"):
                    refs_in_use.update(canonical_refs(a.get("paper_ref")))
            for ref in refs_in_use:
                hint = caption_kind_hint.get(ref)
                if hint == "schematic" and ev_kind in {"experimental_result", "derived"}:
                    combined = (text + " " + notes).lower()
                    if re.search(r"reduce|reduc|increase|improv|outperform|latency|accuracy|energy|%|percent|ms\b|w\b", combined):
                        warnings.append(_err("schematic_as_data", "A schematic figure appears to support a numeric/performance claim; verify the figure type or move the claim to a data figure/table.", slide=ordinal, ref=ref))
                if hint == "experimental_result" and ev_kind == "schematic":
                    warnings.append(_err("data_as_schematic", "Evidence kind is schematic but the cited caption looks like a data/result figure; verify the classification.", slide=ordinal, ref=ref))

        # Assets and numeric checks -----------------------------------------
        slide_refs: set[str] = set()
        for a in asset_list:
            ref = a.get("paper_ref") or a.get("ref")
            refs = canonical_refs(ref) if ref else []
            slide_refs.update(refs)
            for r in refs:
                if r not in known_refs:
                    errors.append(_err("unknown_ref", "Asset cites a figure/table reference absent from the paper.", slide=ordinal, ref=r))
                if r in caption_page and a.get("page") is not None and parse_int(a.get("page")) not in {caption_page[r], caption_page.get(r + "a")}:
                    if parse_int(a.get("page")) != caption_page[r]:
                        warnings.append(_err("ref_page_mismatch", "Asset page differs from the detected caption page.", slide=ordinal, ref=r, stated=a.get("page"), detected=caption_page[r]))
            if not a.get("image_path"):
                if a.get("table") or a.get("native_rows"):
                    pass
                elif a.get("asset_kind") == "asset":
                    warnings.append(_err("asset_missing_path", "Generic asset has no image_path.", slide=ordinal))
                else:
                    errors.append(_err("asset_missing_image", "Figure/table asset has no image_path and no native table data.", slide=ordinal, ref=str(ref or "")))
            else:
                ip = str(a.get("image_path"))
                candidates = [Path(ip)] if Path(ip).is_absolute() else [Path(ip), Path(str(s.get("_plan_dir", ""))) / ip if s.get("_plan_dir") else None]
                # Case/work-relative resolution is also checked in the builder.
                # Here, report only when an obvious local candidate is absent.
                # A relative path is resolved against plan directory later by build_deck.py.
                if Path(ip).is_absolute() and not Path(ip).is_file():
                    errors.append(_err("missing_image", "Asset image_path does not exist.", slide=ordinal, path=ip))
            # Table row numeric text check.
            if a.get("table") and isinstance(a["table"], Mapping):
                rows = a["table"].get("rows") or a["table"].get("data") or []
                if not rows:
                    errors.append(_err("empty_native_table", "Native table is empty; provide rows or use the table crop image.", slide=ordinal, ref=str(ref or "")))
                else:
                    for row in rows:
                        for cell in (row if isinstance(row, (list, tuple)) else [row]):
                            if not paper_full:
                                break
                            raw = str(cell)
                            nums = re.findall(r"[-+]?\d+(?:\.\d+)?%?", raw)
                            for n in nums:
                                if n not in paper_full and n not in paper_match:
                                    warnings.append(_err("table_value_not_found", "A number in the native table was not found in the paper text.", slide=ordinal, number=n))
            if a.get("needs_review") is not None and a.get("needs_review"):
                warnings.append(_err("needs_review_crop", "A figure/table crop is marked needs_review; inspect it before delivery.", slide=ordinal, ref=str(ref or "")))

        # Refs mentioned in text.
        for m in REF_IN_TEXT_RE.finditer(text):
            for r in canonical_refs(m.group(0)):
                if r not in known_refs:
                    errors.append(_err("unknown_ref_in_text", "Slide text cites a figure/table reference absent from the paper.", slide=ordinal, ref=r))
        for it in items:
            if not isinstance(it, Mapping):
                continue
            for key in ("paper_ref", "ref"):
                if it.get(key):
                    refs = canonical_refs(it.get(key))
                    slide_refs.update(refs)
                    for r in refs:
                        if r not in known_refs:
                            errors.append(_err("unknown_ref", "Evidence item cites a figure/table reference absent from the paper.", slide=ordinal, ref=r))
                    if it.get("page") is not None:
                        p = parse_int(it.get("page"))
                        if page_count and p and p > page_count:
                            errors.append(_err("page_out_of_range", "Evidence page number exceeds the paper page count.", slide=ordinal, ref=it.get("paper_ref"), page=p))
                        for r in refs:
                            if r in caption_page and p and p != caption_page[r]:
                                warnings.append(_err("ref_page_mismatch", "Evidence item page differs from the detected caption page.", slide=ordinal, ref=r, stated=p, detected=caption_page[r]))
            for qk in ("verbatim_anchor", "verbatim_quote", "quote"):
                if it.get(qk) and len(str(it[qk]).strip()) >= 8 and not scanned and paper_full.strip():
                    # Items quotes are normally already covered above; still
                    # check any that only appear in items.
                    pass
        if slide_refs:
            evidence_items_total += len(items)

        # Numeric fidelity warnings (derived numbers are allowed but flagged).
        if paper_full.strip():
            source_compact = compact_for_match(paper_full + "\n" + captions_text)
            for num in re.findall(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?%?", text):
                token = num.replace(",", "")
                if token in {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9"}:
                    continue
                # Ignore years used in citation-like text only when clearly a
                # four-digit year not present in source? Keep it visible as a
                # warning instead of hiding a potentially edited number.
                if token not in source_compact and token.rstrip("%") not in source_compact:
                    warnings.append(_err("numeric_not_found", "A number on this slide was not found verbatim in the paper text; verify it or label it as derived.", slide=ordinal, number=token))

    # Optional in-place edits of non-preserved starting-deck slides.
    raw_edits = plan_raw.get("existing_edits")
    if isinstance(raw_edits, Mapping):
        edit_items = list(raw_edits.values())
    elif isinstance(raw_edits, list):
        edit_items = raw_edits
    else:
        edit_items = []
    edit_count = 0
    if edit_items:
        if not start_preserved:
            errors.append(_err("existing_edits_unusable", "existing_edits requires a starting deck in edit mode."))
        protected = set()
        if start_preserved:
            protected |= set(parse_int(x) for x in ((ctx.get("constraints") or {}).get("preserve_slides") or []) if parse_int(x))
        for ps in preserve_entries:
            pidx = parse_int(ps.get("slide_index"))
            if pidx:
                protected.add(pidx)
        for it in edit_items:
            if not isinstance(it, Mapping):
                errors.append(_err("existing_edits_entry", "existing_edits entries must be objects."))
                continue
            edit_count += 1
            si = parse_int(it.get("slide_index") or it.get("index") or it.get("existing_slide"))
            action = str(it.get("action") or "edit").strip().lower()
            if action in {"keep", "none", "unchanged"}:
                continue
            if si is None or si < 1 or si > existing_count:
                errors.append(_err("existing_edit_index", f"existing_edits must target an existing starting-deck slide 1..{existing_count}."))
                continue
            if si in protected:
                errors.append(_err("existing_edit_preserved", f"existing_edits targets slide {si}, which is listed as preserved; preserving wins.", slide=si))
            erole = str(it.get("role") or "edited").strip().lower()
            role_set.add(erole)
            if not (it.get("title") or it.get("claim")):
                warnings.append(_err("existing_edit_title", "An existing-slide edit does not specify a replacement title/claim; the original title may remain.", slide=si))
            if erole not in {"title", "agenda", "section", "closing"} and not it.get("evidence"):
                warnings.append(_err("existing_edit_evidence", "An existing content-slide edit has no replacement evidence mapping.", slide=si))

    # Narrative coverage hints.
    if "title" not in role_set:
        warnings.append(_err("no_title_role", "No slide has role=title."))
    if not ({"result", "results", "finding"} & role_set):
        warnings.append(_err("no_result_role", "No slide is marked as a result/evidence slide."))
    if not ({"limitation", "limitations", "discussion"} & role_set):
        warnings.append(_err("no_limitation_role", "No slide is marked as limitation/discussion."))
    if not ({"conclusion", "closing", "takeaway"} & role_set):
        warnings.append(_err("no_conclusion_role", "No slide is marked as a conclusion/takeaway."))
    if start_preserved:
        expected_preserve = set(parse_int(x) for x in ((ctx.get("constraints") or {}).get("preserve_slides") or []) if parse_int(x))
        if expected_preserve:
            # We append, so all existing pages are preserved.  Verify that the
            # plan does not point at a missing preserve index.
            for idxp in sorted(expected_preserve):
                if idxp < 1 or idxp > existing_count:
                    warnings.append(_err("preserve_range", f"Case preserve_slides includes {idxp}, but starting deck has {existing_count} slides."))

    summary = {
        "new_slide_count": len(new_slides),
        "existing_starting_slides": existing_count if start_preserved else 0,
        "total_slide_count": total_count,
        "max_slides": max_slides,
        "preserve_entries": len(preserve_entries),
        "image_assets": image_assets_total,
        "existing_edit_count": edit_count,
        "required_questions": question_coverage,
        "known_refs": sorted(known_refs),
        "scanned": scanned,
    }
    return {"valid": not errors, "errors": errors, "warnings": warnings, "summary": summary}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate a deck plan against paper evidence and case constraints.")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--paper-evidence", required=True)
    ap.add_argument("--case-context", required=True)
    ap.add_argument("--template-profile")
    ap.add_argument("--out", default="/app/work/plan_validation.json")
    args = ap.parse_args(argv)
    try:
        plan = load_json(args.plan)
        ev = load_json(args.paper_evidence)
        ctx = load_json(args.case_context)
        profile = load_json(args.template_profile) if args.template_profile and Path(args.template_profile).is_file() else None
    except Exception as exc:
        print(f"ERROR: could not load inputs: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(plan, Mapping):
        print("ERROR: deck plan must be a JSON object", file=sys.stderr)
        return 2
    result = validate(plan, ev, ctx, profile)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    dump_json(out, result)
    print(json.dumps({
        "valid": result["valid"], "error_count": len(result["errors"]), "warning_count": len(result["warnings"]),
        "errors": result["errors"][:12], "warnings": result["warnings"][:12],
        "summary": result["summary"], "out": str(out),
    }, ensure_ascii=False, indent=2))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
