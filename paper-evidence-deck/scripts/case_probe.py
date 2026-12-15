#!/usr/bin/env python3
"""Discover the actual inputs, constraints and output contract of a case.

Usage:
    python3 case_probe.py --input /input --work /app/work

The script is intentionally heuristic.  It reads the actual /input/case.json,
task.md and files; it never invents a paper, template or slide constraint.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    detect_language, dump_json, file_record, find_files, load_json, parse_int,
    parse_language, parse_preserve, pick_text, print_json, read_text_maybe,
    resolver_path, sha256_file, utc_now, which,
)

SCHEMA_META = {
    "$schema", "$id", "$defs", "definitions", "allOf", "anyOf", "oneOf",
    "additionalProperties", "type", "title", "description", "version", "$ref",
    "properties", "required", "items", "enum", "format", "default", "examples",
    "example", "deprecated", "const", "nullable", "minItems", "maxItems",
    "uniqueItems", "pattern", "minimum", "maximum", "minLength", "maxLength",
}

CONTRACT_KEYS = ("output_contract", "outputContract", "result_schema", "expected_output", "contract", "output_schema")
PPTX_SUFFIXES = (".pptx", ".pptm", ".potx")
PAPER_SUFFIXES = (".pdf",)
TEXT_SUFFIXES = (".md", ".markdown", ".txt", ".docx", ".doc", ".tex", ".rtf")
SUPPORT_SUFFIXES = (".csv", ".xlsx", ".xls", ".json", ".bib")


def _norm_key(k: Any) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(k)).lower()
    return "_".join(re.findall(r"[a-z0-9]+", s))


def _find_key(obj: Any, names: tuple[str, ...]) -> Any:
    target = {n.lower().replace("-", "_") for n in names}
    found: list[Any] = []

    def walk(x: Any) -> None:
        if isinstance(x, Mapping):
            for k, v in x.items():
                if _norm_key(k) in target:
                    found.append(v)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return found[0] if found else None


def _find_nested_mapping(obj: Any, names: tuple[str, ...]) -> Any:
    return _find_key(obj, names)


def _schema_fields(obj: Any, defs: Mapping[str, Any], seen: set[str]) -> tuple[list[str], dict[str, Any]]:
    """Return (required/declared field names, property schema map)."""
    if isinstance(obj, list):
        names: list[str] = []
        for item in obj:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, Mapping):
                n = item.get("name") or item.get("field") or item.get("key")
                if isinstance(n, str):
                    names.append(n)
        return names, {}
    if not isinstance(obj, Mapping):
        return [], {}
    if isinstance(obj.get("$ref"), str):
        rn = obj["$ref"].split("/")[-1]
        if rn in defs and rn not in seen:
            return _schema_fields(defs[rn], defs, seen | {rn})
        return [], {}
    names: list[str] = []
    props: dict[str, Any] = {}
    for key in ("allOf", "anyOf", "oneOf"):
        for sub in obj.get(key) or []:
            n, p = _schema_fields(sub, defs, seen)
            names.extend(n)
            props.update(p)
    if isinstance(obj.get("schema"), (Mapping, list)):
        n, p = _schema_fields(obj["schema"], defs, seen)
        names.extend(n)
        props.update(p)
    for key in ("fields", "required_fields", "requiredFields", "result_fields", "output_fields"):
        if key in obj:
            n, p = _schema_fields(obj[key], defs, seen)
            names.extend(n)
            props.update(p)
    if isinstance(obj.get("required"), list):
        names.extend(str(x) for x in obj["required"] if isinstance(x, (str, int)))
    if isinstance(obj.get("properties"), Mapping):
        for k, v in obj["properties"].items():
            props[str(k)] = v
            # A schema with properties but no 'required' should still expose
            # its declared output fields to the assembler.
            if "required" not in obj and not any(k2 in obj for k2 in ("fields", "required_fields")):
                names.append(str(k))
    # A simple {field: default/spec} contract is also common.
    if not names and not props:
        names.extend(str(k) for k in obj if k not in SCHEMA_META)
    return list(dict.fromkeys(names)), props


def _collect_defs(obj: Any) -> dict[str, Any]:
    defs: dict[str, Any] = {}
    if isinstance(obj, Mapping):
        for key in ("$defs", "definitions"):
            d = obj.get(key)
            if isinstance(d, Mapping):
                defs.update(d)
        for key in ("schema",):
            if isinstance(obj.get(key), Mapping):
                defs.update(_collect_defs(obj[key]))
        for key in ("allOf", "anyOf", "oneOf"):
            for sub in obj.get(key) or []:
                defs.update(_collect_defs(sub))
    return defs


def _strict_contract(obj: Any) -> bool:
    if isinstance(obj, Mapping):
        if obj.get("additionalProperties") is False:
            return True
        return any(_strict_contract(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_strict_contract(v) for v in obj)
    return False


def extract_contract(case: Mapping[str, Any]) -> dict[str, Any]:
    contract = None
    for k in CONTRACT_KEYS:
        for obj in [case] + list(_walk_paths(case)):
            if obj is not None and obj.get(k) is not None:
                contract = obj[k]
                break
        if contract is not None:
            break
    out: dict[str, Any] = {
        "present": contract is not None,
        "required_fields": [],
        "required_files": [],
        "properties": {},
        "strict": False,
        "contract": contract,
    }
    if contract is None:
        return out
    defs = _collect_defs(contract)
    fields, props = _schema_fields(contract, defs, set())
    # JSON Schema properties may directly carry the enum/type needed later.
    out["required_fields"] = fields
    out["properties"] = props
    out["strict"] = _strict_contract(contract)

    files: list[str] = []
    if isinstance(contract, Mapping):
        for fk in ("required_files", "files", "output_files", "artifacts", "deliverables", "requiredFiles"):
            val = contract.get(fk) or (contract.get("schema") or {}).get(fk) if isinstance(contract.get("schema"), Mapping) else contract.get(fk)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        files.append(item)
                    elif isinstance(item, Mapping):
                        for k2 in ("path", "file", "name"):
                            if isinstance(item.get(k2), str):
                                files.append(item[k2])
    files.extend(_contract_files_from_paths(contract))
    out["required_files"] = list(dict.fromkeys(files))
    # Status enum, if present in the schema, is useful for an honest status
    # choice without changing the meaning of any other metric.
    for key in ("status", "outcome"):
        p = props.get(key) if isinstance(props, Mapping) else None
        if isinstance(p, Mapping) and isinstance(p.get("enum"), list):
            out.setdefault("enums", {})[key] = p["enum"]
    return out


def _contract_files_from_paths(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if k in {"required_files", "requiredFiles"} and isinstance(v, list):
                out.extend(str(x) for x in v if isinstance(x, str))
            # Recurse into nested schema/contract shapes as well.
            out.extend(_contract_files_from_paths(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(_contract_files_from_paths(v))
    return out


def _walk_paths(obj: Any, prefix: tuple[str, ...] = ()):
    if isinstance(obj, Mapping):
        yield obj
        for k, v in obj.items():
            yield from _walk_paths(v, prefix + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_paths(v, prefix + (str(i),))


def _bases(case_path: Path, input_dir: Path) -> list[Path]:
    out: list[Path] = []
    for p in (case_path.parent, input_dir, Path.cwd()):
        p = p.resolve()
        if p not in out:
            out.append(p)
    return out


def _resolve_value(value: Any, bases: list[Path]) -> Path | None:
    return resolver_path(value, bases)


def _discover(case: Mapping[str, Any], case_path: Path, input_dir: Path) -> dict[str, Any]:
    bases = _bases(case_path, input_dir)
    files: list[Path] = []
    for root in (case_path.parent, input_dir):
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix.lower() in (PAPER_SUFFIXES + PPTX_SUFFIXES + TEXT_SUFFIXES + SUPPORT_SUFFIXES):
                try:
                    # Skip our own output / temp folders when an input tree is
                    # unexpectedly broad.
                    rel = p.relative_to(root)
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    files.append(p.resolve())
                except Exception:
                    continue
    files = sorted(set(files))
    existence = {p for p in files}

    def exists(path: Path | None) -> bool:
        return path is not None and path.is_file()

    def values_for(tokens: set[str]) -> list[Path]:
        out: list[Path] = []
        for obj in _walk_paths(case):
            if not isinstance(obj, Mapping):
                continue
            for k, v in obj.items():
                ks = _norm_key(k)
                toks = set(ks.split("_"))
                if toks & tokens and isinstance(v, str):
                    p = _resolve_value(v, bases)
                    if p:
                        out.append(p)
        return out

    start_aliases = {"starting_deck", "initial_deck", "draft_pptx", "source_deck", "input_pptx", "existing_deck", "start_deck", "base_deck"}
    template_aliases = {"template", "template_pptx", "template_path", "target_template", "master_template", "theme_pptx", "pptx_template", "slide_template"}
    paper_aliases = {"paper", "paper_pdf", "paper_path", "source_paper", "manuscript", "article_pdf", "input_pdf", "paper_file", "main_paper", "source_pdf"}

    start_paths = values_for(start_aliases)
    tpl_paths = values_for(template_aliases)
    paper_paths = values_for(paper_aliases)

    # Filename fallbacks.
    pptx_files = [p for p in files if p.suffix.lower() in PPTX_SUFFIXES]
    pdf_files = [p for p in files if p.suffix.lower() in PAPER_SUFFIXES]
    if not start_paths:
        start_paths = [p for p in pptx_files if any(w in p.name.lower() for w in ("starting", "initial", "draft", "existing", "start", "base"))]
    if not tpl_paths:
        tpl_paths = [p for p in pptx_files if any(w in p.name.lower() for w in ("template", "master", "theme", "layout"))]
    if not paper_paths:
        paper_paths = pdf_files[:1]

    # Remove accidental role collisions and duplicates.
    def uniq(paths: list[Path]) -> list[Path]:
        out: list[Path] = []
        for p in paths:
            if p not in out:
                out.append(p)
        return out

    start_paths = uniq([p for p in start_paths if exists(p)])
    tpl_paths = uniq([p for p in tpl_paths if exists(p)])
    paper_paths = uniq([p for p in paper_paths if exists(p)])
    # A file named "template" might be picked as start fallback if the input
    # uses a nonstandard name.  Prefer explicit keys.
    if start_paths and tpl_paths and start_paths[0] == tpl_paths[0]:
        tpl_paths = [p for p in tpl_paths if p != start_paths[0]]
    all_pptx = uniq(pptx_files)
    if not start_paths and len(all_pptx) == 1 and not tpl_paths and not any(p.suffix.lower() == ".potx" for p in all_pptx):
        # With one PPTX and no explicit role, inspect the case text to decide
        # whether it is a template or a starting draft.
        hint = " ".join(_collect_text(case)).lower()
        if any(w in hint for w in ("starting deck", "starting_deck", "edit the existing", "draft deck", "preserve")):
            start_paths = [all_pptx[0]]
        else:
            tpl_paths = [all_pptx[0]]
    if not tpl_paths and len(all_pptx) >= 1:
        remaining = [p for p in all_pptx if p not in start_paths]
        # Prefer a file whose name says template; otherwise use the first
        # remaining deck as the source of layouts when there is a start deck.
        remote = [p for p in remaining if any(w in p.name.lower() for w in ("template", "master", "theme"))]
        if remote:
            tpl_paths = remote[:1]
        elif start_paths:
            tpl_paths = remaining[:1]
    if not paper_paths and pdf_files:
        paper_paths = [max(pdf_files, key=lambda p: p.stat().st_size)]

    paper_main = paper_paths[0] if paper_paths else None
    start = start_paths[0] if start_paths else None
    template = tpl_paths[0] if tpl_paths else None

    # text/support documents
    text_docs = [p for p in files if p.suffix.lower() in TEXT_SUFFIXES and p not in (paper_main, start, template)]
    support = [p for p in files if p.suffix.lower() in SUPPORT_SUFFIXES]

    preserve = parse_preserve(_find_key(case, ("preserve_slides", "preserveSlides")))
    edit_slides = parse_preserve(_find_key(case, ("edit_slides", "editSlides")))
    mode_raw = _find_key(case, ("mode", "task_mode"))
    mode_value = str(mode_raw).strip().lower() if isinstance(mode_raw, str) else ""
    edit_hint = (
        bool(start) or bool(preserve) or bool(edit_slides)
        or mode_value in {"edit", "adapt", "adapt_existing", "modify"}
    )
    mode = "edit" if edit_hint else "generate"

    audience_raw = pick_text(case, ("audience", "target_audience", "listeners", "audience_profile", "audience_type"))
    audience = audience_raw if isinstance(audience_raw, (str, Mapping)) else None
    time_value = pick_text(case, ("time_minutes", "duration_minutes", "duration_min", "talk_minutes", "presentation_minutes", "time_limit_min", "minutes"))
    time_minutes = parse_int(time_value)
    max_slides_value = pick_text(case, ("max_slides", "slide_limit", "page_limit", "slide_count_max", "max_slide_count", "max_pages", "slide_limit_max"))
    max_slides = parse_int(max_slides_value)
    target_slides = parse_int(pick_text(case, ("slide_count", "target_slides", "num_slides", "slide_number")))
    language = parse_language(pick_text(case, ("language", "lang", "locale")))
    required_questions = _find_key(case, ("required_questions", "requiredQuestions", "must_answer_questions"))
    if not isinstance(required_questions, list):
        required_questions = [] if required_questions is None else [required_questions]

    # Output target names.  The contract may list required files; explicit
    # output_* keys override them.
    output_pptx = pick_text(case, ("output_pptx", "output_pptx_path", "pptx_filename", "output_filename", "output_name", "deck_filename"))
    output_pdf = pick_text(case, ("output_pdf", "output_pdf_path", "pdf_filename", "preview_pdf_filename"))
    contract = extract_contract(case)
    req_files = list(contract.get("required_files") or [])
    if not output_pptx:
        for f in req_files:
            if str(f).lower().endswith(PPTX_SUFFIXES):
                output_pptx = f
                break
    if not output_pdf:
        for f in req_files:
            if str(f).lower().endswith(".pdf"):
                output_pdf = f
                break
    if not output_pptx:
        output_pptx = "slides.pptx"
    if not output_pdf:
        output_pdf = "preview/preview.pdf"
    targets = {
        "pptx": str(output_pptx).replace("\\", "/"),
        "pdf": str(output_pdf).replace("\\", "/"),
        "png_dir": "preview",
        "evidence_map": "evidence_map.json",
        "manifest": "slide_manifest.json",
        "report": "report.md",
        "change_log": "change_log.json",
        "result": "result.json",
    }
    if any("slide_manifest" in str(f) for f in req_files):
        targets["manifest"] = "slide_manifest.json"
    # Required file names for non-media JSON/Markdown artefacts may be custom.
    for rf in req_files:
        low = str(rf).lower().replace("\\", "/")
        stem = Path(low).stem
        if low.endswith(".json"):
            if stem == "result" or ("result" in stem and "render" not in stem and "preserve" not in stem):
                targets["result"] = str(rf).replace("\\", "/")
            elif "evidence" in stem:
                targets["evidence_map"] = str(rf).replace("\\", "/")
            elif "manifest" in stem:
                targets["manifest"] = str(rf).replace("\\", "/")
            elif "change" in stem:
                targets["change_log"] = str(rf).replace("\\", "/")
            elif "validation" in stem:
                targets["validation_report"] = str(rf).replace("\\", "/")
        elif low.endswith(".md") and "report" in stem:
            targets["report"] = str(rf).replace("\\", "/")
    # An explicit preview folder is usually the directory of the required PDF.
    targets["png_dir"] = str(Path(targets["pdf"]).parent).replace("\\", "/")
    if targets["png_dir"] == ".":
        targets["png_dir"] = "preview"

    # Case/task language fallback.
    task_path = None
    for cand in (case_path.parent / "task.md", input_dir / "task.md"):
        if cand.is_file():
            task_path = cand.resolve()
            break
    task_text = read_text_maybe(task_path) if task_path else None
    if language is None:
        language = detect_language((task_text or "") + " " + " ".join(_collect_text(case)))
    if not audience:
        audience = "academic audience"

    case_text = " ".join(_collect_text(case))
    task_language_text = task_text or ""
    all_text = case_text + "\n" + task_language_text
    numbers_hint = None

    all_materials: list[dict[str, Any]] = []
    for p in files:
        role = "other"
        if p == paper_main:
            role = "paper"
        elif p in paper_paths:
            role = "supporting_pdf"
        elif p == template:
            role = "template"
        elif p == start:
            role = "starting_deck"
        elif p == task_path:
            role = "task"
        elif p.name.lower() == "case.json" or p == case_path:
            role = "case"
        elif p.suffix.lower() in TEXT_SUFFIXES:
            role = "supporting_text"
        elif p.suffix.lower() in SUPPORT_SUFFIXES:
            role = "supporting_data"
        rec = file_record(p, input_dir)
        rec["role"] = role
        all_materials.append(rec)

    warnings: list[str] = []
    if not paper_main:
        warnings.append("No paper PDF found in the input; the Skill must use a supplied text/document or mark missing material honestly.")
    if not contract["present"]:
        warnings.append("No output_contract/result_schema was found in case.json; use the documented fallback result structure.")
    if len(pptx_files) > 2:
        warnings.append(f"More than two PPTX files were found; primary roles were chosen heuristically. Candidates: {[str(p) for p in pptx_files]}")
    if start and template and start == template:
        warnings.append("starting_deck and template resolve to the same file.")
    if max_slides is not None and target_slides is not None and max_slides < target_slides:
        warnings.append(f"max_slides ({max_slides}) is smaller than target slide count ({target_slides}).")

    context = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now(),
        "case_id": str(_find_key(case, ("case_id", "caseId", "task_id", "challenge_id")) or _find_key(case, ("id",)) or ""),
        "input_dir": str(input_dir.resolve()),
        "case_file": str(case_path.resolve()),
        "task_file": str(task_path) if task_path else None,
        "task_excerpt": (task_text or "")[:3000],
        "mode": mode,
        "mode_reason": "starting_deck/preserve_slides/edit_slides present" if edit_hint else "no preserved starting deck indicated",
        "constraints": {
            "audience": audience,
            "time_minutes": time_minutes,
            "max_slides": max_slides,
            "target_slides": target_slides,
            "language": language,
            "preserve_slides": preserve,
            "edit_slides": edit_slides,
            "required_questions": required_questions,
            "case_mode": mode_value or None,
            "raw": _find_key(case, ("constraints", "requirements", "setting", "settings")) or {},
        },
        "paper_files": [str(p) for p in paper_paths],
        "paper_main": str(paper_main) if paper_main else None,
        "template_file": str(template) if template else None,
        "starting_deck": str(start) if start else None,
        "pptx_candidates": [str(p) for p in pptx_files],
        "pdf_candidates": [str(p) for p in pdf_files],
        "supporting_files": [str(p) for p in text_docs + support],
        "materials": all_materials,
        "output_contract": contract,
        "targets": targets,
        "output_dir_default": "/app/output",
        "work_dir_default": "/app/work",
        "warnings": warnings,
        "next_steps": [
            "Read the paper and template yourself; use extract_paper.py and inspect_template.py for deterministic structure.",
            "Write deck_plan.json using assets/deck_plan.template.json; keep every claim and value traceable to the paper.",
            "Run validate_plan.py, then build_deck.py, render the PPTX with the platform office renderer, and run finalize_result.py.",
        ],
    }
    return context


def _collect_text(obj: Any) -> list[str]:
    out: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, Mapping):
            for k, v in x.items():
                if isinstance(v, str):
                    out.append(v)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect PPT case inputs, constraints and output contract.")
    ap.add_argument("--input", default="/input", help="directory containing case.json and materials")
    ap.add_argument("--case", help="explicit case.json path")
    ap.add_argument("--work", default="/app/work", help="work directory for case_context.json")
    ap.add_argument("--out", help="explicit case_context.json path")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    input_dir = Path(args.input)
    case_path = Path(args.case) if args.case else None
    if case_path is None:
        for cand in (input_dir / "case.json", input_dir / "case.jsonc"):
            if cand.is_file():
                case_path = cand
                break
    if case_path is None or not case_path.is_file():
        print(f"ERROR: case.json not found under {input_dir}", file=sys.stderr)
        return 2
    try:
        case = load_json(case_path)
    except Exception as exc:
        print(f"ERROR: cannot read {case_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(case, Mapping):
        print(f"ERROR: {case_path} must contain a JSON object", file=sys.stderr)
        return 2
    if not input_dir.is_dir():
        input_dir = case_path.parent
    context = _discover(case, case_path.resolve(), input_dir.resolve())
    out_path = Path(args.out) if args.out else Path(args.work) / "case_context.json"
    try:
        dump_json(out_path, context)
    except Exception as exc:
        print(f"ERROR: cannot write {out_path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        print_json({
            "case_id": context["case_id"],
            "mode": context["mode"],
            "constraints": {k: context["constraints"][k] for k in ("audience", "time_minutes", "max_slides", "language", "preserve_slides")},
            "paper_main": context["paper_main"],
            "template_file": context["template_file"],
            "starting_deck": context["starting_deck"],
            "required_fields": context["output_contract"]["required_fields"],
            "required_files": context["output_contract"]["required_files"],
            "targets": context["targets"],
            "warnings": context["warnings"],
        })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
