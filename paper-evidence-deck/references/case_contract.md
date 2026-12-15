# Case contract, result.json and output files

## Case discovery

`case_probe.py` reads the actual `/input/case.json` (UTF-8 BOM safe), discovers
paper/template/starting-deck files and writes `/app/work/case_context.json`.
Important sections:

- `case_id`, `mode`, `mode_reason`;
- `constraints`: audience, time, max/target slides, preserve/edit indices,
  language, required questions, raw constraints;
- `paper_main`, `template_file`, `starting_deck`, supporting files and materials;
- `output_contract`: `present`, `required_fields`, `required_files`,
  `properties`, `strict`, `enums`, and the original `contract`;
- `targets`: paths for pptx/pdf/png/evidence/manifest/change log/report/result;
- `warnings` and next steps.

`mode` is `edit` when a starting deck or preserve/edit indices are present;
otherwise `generate`. The source's `edit_slides` is a hint about editable pages,
not an automatic content specification. Real instructions in `task.md`/case
text take precedence. See `references/deck_plan.md` for the opt-in
`existing_edits` mechanism.

## Output target names

If the contract names required files, their names are used for PPTX/PDF/PNG and
for common JSON/Markdown artefacts. Defaults are:

- `slides.pptx`
- `preview/preview.pdf`
- `preview/slide-01.png` ...
- `evidence_map.json`
- `slide_manifest.json`
- `change_log.json`
- `report.md`
- `result.json`

`render_check.py` can produce additional required PNG names by copying the
matching page by number; `finalize_result.py` tries common required JSON/MD
aliases. If a contract requires an exotic file that cannot be derived, it records
the limitation rather than fabricating it.

## What `result.json` is

`finalize_result.py` assembles `result.json` from the actual plan, manifest,
build, validation and render reports. It is not a hand-written claim. The default
fallback shape (when a case has no custom contract) is:

```json
{
  "case_id": "...",
  "mode": "generate|edit",
  "status": "success|partial|failed",
  "deck": {
    "title": "...", "audience": "...", "time_minutes": 8,
    "max_slides": 8, "slide_count_actual": 8,
    "main_line": "...", "template_used": "...|null",
    "starting_deck_used": "...|null",
    "slides": [
      {"index": 1, "role": "title", "layout": "Title Slide",
       "title": "...", "claim": "...", "bullets": [],
       "figures": [], "notes": "...", "preserved": false}
    ]
  },
  "evidence_map": [
    {"slide_index": 2, "claim": "...", "subject_and_control": "...",
     "value_and_unit": "...", "condition_qualifier": "...",
     "source_anchor": "...", "verbatim_quote": "...",
     "kind": "experimental_result", "figure_policy": "original_cropped",
     "verification_status": "verified"}
  ],
  "rendering": {
    "pptx_path": "/app/output/slides.pptx",
    "pdf_path": "/app/output/preview/preview.pdf",
    "png_paths": ["/app/output/preview/slide-01.png"],
    "page_counts": {"pptx": 8, "pdf": 8, "png": 8},
    "font_check": {"required_fonts": [], "missing_fonts": []},
    "renderer_cmd": "...", "checked": true
  },
  "change_records": [
    {"slide_index": 1, "action": "preserved", "what": "...", "why": "...",
     "before_summary": "...", "after_summary": "..."}
  ],
  "sources": ["/input/case.json", "/input/paper.pdf"],
  "uncertainty": [],
  "limits": []
}
```

The finalizer also emits common top-level field aliases when a permissive
contract uses them (e.g. `pptx_path`, `pdf_path`, `preview_pngs`, `slide_count`,
`template_used`, `starting_deck_used`).

### Dynamic contract priority

The case's `output_contract` wins:

- Every top-level field declared by `properties` or required by `required` is
  included. Missing derivable values are `null` plus an uncertainty item.
- If the top-level schema explicitly sets `additionalProperties: false`, extra
  top-level fields are omitted. If the contract is permissive, the standard
  result fields are also present so users get the full default review shape.
- `case_id` is always present; status is always preserved (honesty requirement).
- Nested object schemas with `additionalProperties: false` are pruned to their
  declared properties; arrays are adapted by item schema. Sources are converted
  to path strings or `{path,role,sha256,bytes}` objects according to the contract;
  uncertainty items convert to strings if the schema asks for strings.
- If a status enum exists (e.g. `success|partial|failed`,
  `completed|needs_revision|failed`), the honest internal status is mapped into
  that enum. No invented status words.
- JSON-schema meta keys (`$schema`, `$id`, `$defs`, `allOf`,
  `additionalProperties`, ...) are never placed in the result payload.
- If the optional `jsonschema` library is installed, the finalizer runs a schema
  validation and records the outcome in `report.md` and its stdout summary. The
  audit does not replace a real external validator; inspect the contract if your
  case uses unusual schema composition.

### Status decision

`success`: the PPTX opens, the total slide count fits the max, real PDF and PNG
previews pass page-count/blank/text checks, the plan validator has no errors, the
preserve audit passes, the supplied template is actually reflected, and required
files exist.

`partial`: one or more of the above is incomplete, or build/render warnings
indicate lost assets/text, truncation, layout/template mismatch, missing notes,
missing required files, or a render/text review limitation. An honest partial
must have non-empty `uncertainty` and/or `limits`.

`failed`: no openable PPTX (or core contracts cannot be produced).

Source facts that the paper does not report are not a reason to downgrade a
complete deliverable; represent them as "Not reported" with an uncertainty item.
A missing renderer is a real delivery limitation and is `partial` unless a valid
external office renderer output is supplied.

### Evidence map

Each evidence-bearing content page gets one record with the public fields plus
optional `items`. Preserved structural pages (cover/agenda) are normally omitted.
A preserved content page without paper-specific evidence gets a material
provenance record (starting-deck source) rather than a fabricated paper quote.
The finalizer writes this same array to `evidence_map.json`; the `items` field is
an internal audit trail retained when present.

### Change records

`change_log.json` is page-level: `preserved`, `modified`, `added`, `removed`.
Existing starting pages that are not edited are preserved; pages in
`existing_edits` are `modified`, with before/after summaries. Template sample
slides removed before building and plan slides truncated to fit the page limit
are recorded as `removed`. The result's `change_records` is a normalized copy
with string summaries.

### Sources

`sources` lists the original input materials actually relied on: case, task,
paper PDF, template, starting deck and supplied support files. It excludes
generated work/output copies and duplicates. In object mode each source carries
`role`, bytes and SHA-256 (read from the input file, not invented).

### Uncertainty and limits

`uncertainty` uses `{item, status, reason, impact}` objects with status
`missing|needs_review|degraded`; it is populated from plan uncertainty, build
warnings (missing assets, truncation, font fallback, layout fallback, overflow,
missing notes), validation errors, render/text/blank-page warnings, preserve/
template audit failures, required-file gaps and missing font information.
`limits` is a string list of scope/known-method limitations plus any plan
limitations.

## Output files and verification trail

`finalize_result.py` writes:

- `result.json` (and any required result alias) — contract-compliant payload;
- `evidence_map.json` — the evidence-entry array;
- `report.md` — human-readable run report (page map, evidence, checks, change log,
  sources, uncertainty, limits, reproduction commands);
- `validation_report.json` — fresh validator result;
- `preserve_audit.json` when a starting deck is used;
- `template_audit.json` when a template is supplied;
- `deck_plan.json` once (text provenance) if not already present.

The builder also writes `slide_manifest.json` (actual visible text/notes per
final slide, exact content and sources), `change_log.json`,
`build_report.json`; the renderer writes `render_report.json`, the real PDF and
page PNGs. These files support independent review even when the result JSON is
filtered by a strict contract.

## Contract examples and limits

- `fields` lists, `required_fields` lists and JSON Schema `properties` /
  `allOf` / `$defs` are supported by `case_probe.py`; unusual nested definitions
  may need manual inspection.
- If a contract demands a scientific metric not reported by the source, use
  "Not reported" and `uncertainty`; do not synthesize a value just to satisfy a
  type.
- If the contract asks for a custom file format or external service not available
  in the environment, record the missing state; do not create a fake artifact.
- Re-running finalization overwrites report/audit/result files. It is safe when
  the plan, PPTX and render report are the current version. Re-run the full
  validate → build → render → finalize sequence after any content or template
  change.
