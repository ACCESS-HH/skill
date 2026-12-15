# Troubleshooting and exception handling

## Preparation and extraction

**`case_probe.py` cannot find a paper/template/starting deck**
Check the actual key names and filenames in `/input/case.json` and list `/input`.
`case_probe.py` supports common aliases and filename hints. Never silently use
an unrelated PPTX or a README as the paper. If only some materials exist, the
case context records that; the final result must expose the missing state.

**The paper is a scan / has no extractable text**
`paper_evidence.source.scanned` will be true and/or pages have very low character
counts. The platform lists an OCR tool; use it if available to obtain page-level
text, label the OCR provenance and uncertainty, and inspect all page renders.
Without OCR, do not invent quotes or claims. A figure-rich but text-free paper
can still supply page crops, but the evidence map cannot claim verified quotes;
finalization should be `partial`/`failed` with limits.

**The PDF is encrypted or cannot open**
Extraction records an error rather than a paper. Do not bypass access controls.
Report the blocker and deliver only an honest partial or failed result.

**Figure crops are wrong or include body text**
Run extraction again with a corrected `--manifest` whose figure/table entries
use `paper_ref`, `page`, `bbox` (PDF points; origin top-left), optional `caption`
and `image_path`. Compare against `pages/page-NNN.png` at the crop boundary. If a
reliable crop cannot be made, use a clean page-region crop or mark the asset
`needs_review`/`missing_or_unextractable`; never draw fake data. A crop may show
`Schematic` in the caption; keep that label.

**Table rows contain merged/multi-line cells**
Native table rows from PDF table detection are heuristic. Inspect every cell.
If a table has complex merges, use a table image crop or a carefully authored
native table from visually verified cells. Do not silently drop cells; preserve
units and headers. Large tables may be more legible as images.

**A required value is not in the extracted text**
Check the actual page/figure. It may be in an unextractable image/table. If you
can verify it visually, cite the figure and explain. If it is not reported, write
"Not reported" and add uncertainty. Do not use a value from memory or an outside
paper.

## Plan validation

Run `validate_plan.py` and read errors before `build_deck.py`.

| Symptom | Fix |
|---|---|
| `slide_limit` | Reduce new pages; preserved pages count. Do not edit/delete preserved pages to fit. |
| `missing_evidence`, `missing_anchor`, `missing_quote` | Add a page evidence object with an actual source anchor/quote. |
| `quote_not_found`/`numeric_not_found` | Use the exact source text/value; if derived, mark `derived` and give arithmetic. Inspect page/figure text extraction. |
| `caption_kind_mismatch`/schema vs data | If it is a schematic, set `kind: schematic`, figure policy and captions accordingly; do not call it an experimental result. |
| `notes_repeat_claim`/`notes_repeat_title` | Rewrite notes as narration/transition/Q&A. |
| `no_title_role`/`no_result_role`/`no_limitation_role`/`no_conclusion_role` | Add/protect the role pages. Include preserve entries for preserved cover/agenda/closing roles. |
| `existing_edit_preserved` | The edit target is a preserved page. Leave it alone; only edit non-preserved pages when the task allows. |
| `notes` short/missing | Write substantive notes (60-140 words) per generated content slide. |
| title/body width warnings | Shorten titles, split dense pages, or reduce bullet count; do not rely on auto-shrink. |

Warnings not listed as errors still matter for quality; read the actual paper.
`build_deck.py` may truncate a plan that exceeds the slide limit, but that output
is partial—fix the plan instead.

## Building and templates

**`ERROR: ... --base starting requested but no starting_deck`**
Use `--base template` (template-only) or `--base new` only if there is no required
starting deck/template. Check `case_context.starting_deck`/`template_file`.

**Unexpected slide count / template sample content**
Template sample slides are removed by default. If a template keep mode was
requested without intent, remove `--keep-template-slides`. For starting decks,
existing pages are retained; max counts include them.

**Starting deck and supplied template look different**
Preserving the required starting pages takes precedence unless the task says
otherwise. The builder can only build new slides on the base it opened; it does
not transplant preserved slides across masters. Record a template limitation if
the starting deck's layouts/theme do not match the target and do not claim
`template_used`. If the case explicitly prioritizes the template and does not
require the starting deck, use `--base template` after confirming no preserve
constraints.

**Footer is missing or shows placeholder guides**
Default static footer mode materializes the master footer/date/page style; a
master with a fixed footer shape renders even if no footer text is entered. A
template with placeholder fields may use `--footer-mode placeholder` but inspect
rendered output for LibreOffice guide outlines. If the template has no footer
placeholders, there may be no footer to copy; do not invent one. Preserved slides
keep their original chrome.

**A preserved page changed**
The builder never intentionally edits preserved pages. Ensure no plan/
`existing_edits` entry targets a preserve-listed index. `preserve_audit.json`
lists exact mismatches (text, image hash, notes, geometry/XML or hidden state).
If a preserved page was corrupt in the input, report that; do not “fix” it.

**Page order**
Existing starting pages stay in their original order at the front; new pages
append in plan order. Preserve entries do not reorder. If a preserved page must
appear after newly generated pages, this version cannot reorder it; record this
limitation rather than deleting or duplicating content.

## Rendering

**`No LibreOffice/soffice executable found and no --pdf supplied`**
Use the platform office-renderer resource to produce a real PDF and per-page
PNGs, then rerun with `--pdf`/`--png-dir`. If only a PDF is available, the script
can convert it with PyMuPDF/pdftoppm. If the platform has no renderer either,
finalization must be partial; do not fake previews.

**`External PDF not found`**
Pass an actually existing exported PDF path. Paths are relative to the current
shell; use absolute paths when unsure. A blank/missing path cannot certify the
export.

**Page counts differ**
The platform renderer or PDF conversion may include a hidden slide, a cover, or
a stale file. Remove stale previews/regenerate after the final build. Ensure the
rendered PPTX is `/app/output/slides.pptx` (or the contract target), not an older
copy. Keep `/app/output/preview` clean of unrelated page images. A page count
mismatch makes `checked=false`; finalization is partial until fixed.

**Text coverage warning**
Check the specific page PNG and PDF text. A few missing tokens may be a PDF
extraction artifact; real clipped/overflowed text must be fixed in the plan
(shorter title/bullets, split page) and rebuilt. The checker excludes footer
names; other text is compared as normalized tokens/CJK bigrams. A low coverage
on a content page is a reason to inspect visually, not something to explain away.

**Blank/near-blank page**
Inspect the PPTX page and slide manifest. Common causes: no content on a title/
section page, an empty template layout, or all text clipped outside slide. Add
real content or remove the empty page; do not leave a blank preview.

**Image missing in preview**
Check the plan asset path (absolute, or relative to work/plan), file existence,
and picture count. A missing image produces a visible placeholder and a build
warning; fix the source/crop or use `missing_or_unextractable` with uncertainty.
PDF image count differences can include master/theme decorations; inspect the
page visually rather than trusting only image counts.

**Fonts differ / missing fonts**
`template_profile.missing_fonts` and `render_report.checks.fonts` report
unavailable fonts. The builder selects installed fallbacks where possible,
including EA fonts for CJK. Check rendered page metrics and note the substitution
in honesty/limits. Do not assert the original font loaded if it did not.

**Title/body overflow**
The fitter estimates and shrinks only to readable floors; warnings mean the
layout may still clip. Shorten title to one/two lines, cut bullets to 3-4, split
the page or move detail to notes. Rebuild and inspect the actual page; do not
increase beyond the slide area.

## Contracts and final result

**The case requires a field not present in `result.json`**
Read the required field schema. The finalizer includes required/declared fields
and maps common aliases. If an exotic field cannot be derived, it will be `null`
with an uncertainty and may cause validation failure. Do not hide it; either
derive it from real artefacts or deliver an honest partial and report the gap.
If the contract requires a file, ensure `required_files` targets are written; the
renderer/finalizer create common aliases but cannot invent arbitrary files.

**`result.json` has extra fields**
If the top-level contract has `additionalProperties: false`, the finalizer
strips undeclared keys. If the contract is permissive, extra review fields are
allowed. JSON-schema meta keys are always removed. If an external validator
still complains about an extension, inspect the exact schema branch; do not put
the schema object itself into the result.

**The contract's status enum differs (`completed`, etc.)**
The finalizer maps the honest internal status into the contract enum; the report
may show the mapped word. Missing previews/assets/preserve/template errors remain
partial/degraded under the allowed vocabulary.

**Required file names differ from defaults**
`case_probe.py` picks required PPTX/PDF/PNG targets; `render_check.py` writes
required PNG names by page number; `finalize_result.py` copies common JSON/MD
aliases. If a required file cannot be mapped, it is reported missing. Never
rename an unrelated artefact to satisfy a filename check.

**Finalizer says failed**
At minimum create/open a valid PPTX; failure to open or missing core artefacts
is failed. If no PPTX can be produced, inspect build stderr and template/starting
deck validity. Use a real template/starting deck; do not ship an empty file.

## Re-run discipline

After changing the plan, run **validate → build → render → finalize** again. Do
not manually edit `result.json` to hide a failed check. The plan, PPTX, previews
and reports must describe the same version; version hashes are recorded in
`build_report.json`/`render_report.json` and the report. Always inspect the final
result and the rendered pages before declaring success.
