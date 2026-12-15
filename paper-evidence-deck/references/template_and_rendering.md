# Template, layout, fonts and rendering

## What "template compliance" means here

The output is built by opening the actual supplied `.pptx`/`.potx` in
python-pptx and adding slides from its real layouts. The slide masters, layouts,
theme colors, theme fonts, placeholders and any master decoration remain in the
file. New content uses real title/body placeholders wherever the layout provides
them. Sample/example slides are removed from a template-only base; a starting
deck's existing pages are preserved instead.

Inspect `template_profile.json` for:

- slide size, masters, layouts and their placeholders;
- theme colors and major/minor fonts;
- `fonts_used`, `missing_fonts`, font substitutions and
  `recommended_cjk_font`;
- starting-deck slide snapshots and the preserved-pages baseline.

The finalizer compares the output's used layouts, slide size, and (when a
profile is available) theme colors/fonts with the supplied template. It records
this in `template_audit.json`; a missing/incompatible template cannot be reported
as `template_used`.

## Layout selection

Unless a plan slide names a `layout` (or index), the builder scores real layouts
against role and content:

- `title`: prefers layouts with a centered title and subtitle (Title Slide-like);
- `section`: prefers Section Header-like layouts;
- content roles: prefer title + body/object layouts with no subtitle and no
  extra content columns;
- `closing`: title-slide-like if no bullets/assets, otherwise content-like.

The result records the layout used for each new slide in `build_report.json` and
`slide_manifest.json`. If a request cannot be honored (unknown name, missing
title/body placeholder), the builder adds a fallback text box and records a
warning. Those warnings should be reviewed; they are not a license to ignore the
template.

## Placeholders, fitting and media

- Title/subtitle/body placeholders are filled and the text frame is fitted
  against available width/height. The fitter shrinks font sizes down to a
  readable floor (body about 14 pt, title about 20 pt) and warns if the estimate
  still overflows. It does not replace the template's placeholder shapes with
  custom text boxes when real placeholders exist.
- When a content slide has shared text + visuals, the builder splits the layout's
  content area:
  - `side`: bullets left, assets right;
  - `top`: wide assets above, bullets below;
  - `full`: assets use the region (with a text band if bullets exist);
  - auto picks top for wide/table images and side otherwise.
  Images preserve their native aspect ratio and are centered with their caption
  directly beneath the rendered image/table. Do not use forced fill/crop that
  distorts the figure.
- Tall or low-resolution images are flagged. Raster figures are recorded with
  pixel dimensions and effective PPI; review low-PPI crops visually.
- Native tables are sized to fit with small cell margins and a readable font.
  Very tall tables are warning candidates; `use_image` or `use_native_table`
  can force the intended representation. Table content must come from the paper.
- Speaker notes are written through the real notes slide. Missing notes are a
  validation error; preserved slides keep their original notes.

## Footer, date, page-number modes

The default is `--footer-mode static`. For new slides only, the builder copies
the master's footer/date/slide-number placeholder style and geometry as ordinary
editable text boxes, uses the real page number and writes a date/page where the
layout has those placeholders. This avoids placeholder guide artifacts in some
renderers (e.g. LibreOffice showing dashed outlines) while keeping visible
template chrome.

- `placeholder`: clone layout footer/date/page placeholders with placeholder
  semantics. This preserves live fields but may show guide outlines in some
  rendered exports. Inspect and choose.
- `none`: do not add footer/date/page-number chrome; fixed master decoration
  still shows. Use only if the template does not rely on those placeholders.

The static footer is intentional and documented in the result's `limits`: it is
editable but not an automatic field, so reordering slides later will not update
the numbers.
For slides that are preserved, no footer shapes are added; their original footer
state is part of the preserve audit.

Template footer text is discovered from the starting deck/layout when available;
if no footer text exists, only date/page-number material is created when the
layout provides those placeholders. A fixed footer/logo shape on the master is
untouched and still renders.

## Fonts

The builder reads theme major/minor Latin fonts and theme EA fonts. If a theme
font is unavailable, it selects an installed substitution (from the profile's
font substitutions or common fallbacks) where content is rewritten; it keeps the
template's fonts when available. CJK runs get an explicit East Asian typeface
when the theme's EA font is unavailable/not CJK-capable. A `--cjk-font` override
is available if the environment requires a different installed font.

The PDF font list and missing-font report are recorded in
`render_report.json`/`result.rendering.font_check`. If a source font was missing,
the limitation belongs in `uncertainty`; do not claim an identical font
environment. A font shown in the PDF is evidence of what the renderer actually
used.

## Rendering and checking

1. Try local auto-render:

   ```bash
   python3 -X utf8 scripts/render_check.py \
     --pptx /app/output/slides.pptx --case-context /app/work/case_context.json \
     --out /app/output
   ```

   The script looks for `soffice`/`libreoffice` (including common Windows/Linux
   paths), converts the PPTX to PDF, then renders page PNGs with PyMuPDF if
   available, else `pdftoppm`. It never creates a fake preview.

2. If the platform exposes its `office-renderer` resource (check
   `environment/resources.yaml` and available tools), use it to export the final
   PPTX to a PDF and per-page PNGs into a temp/work directory, then:

   ```bash
   python3 -X utf8 scripts/render_check.py \
     --pptx /app/output/slides.pptx --case-context /app/work/case_context.json \
     --out /app/output --pdf <export.pdf> --png-dir <page-pngs-dir>
   ```

   Passing only `--pdf` is enough if PyMuPDF/pdftoppm can make the PNGs. Passing
   external PDF and PNGs avoids requiring local LibreOffice. The script copies
   the real PDF/PNGs to the case target paths and creates any explicitly
   required PNG names by page number.

3. If no renderer is available, the render check writes an honest failed report
   and exits nonzero. Continue to finalization only if you accept a `partial`
   result with evidence missing; never create empty or copied images and call
   them previews.

`render_report.json` records:

- renderer mode/command and page counts for PPTX/PDF/PNG;
- blank/near-blank PNG checks;
- per-page rendered-text coverage (token/bigram recall against the actual PPTX
  text blocks; title coverage separately);
- image presence per page;
- PDF font list and missing-font notes;
- errors/warnings and `checked`.

`checked=true` requires matching page counts plus real PDF and PNG output. Text
coverage below 0.90 or blank PNGs produce warnings; inspect the affected pages
and fix content/layout. Text extraction is fallible (glyph/line issues), so a
warning is a reason to look, not proof of a bug; a clean coverage does not replace
visual review.

## Visual review checklist

Open the rendered PNGs (or the platform preview) and check:

- every page's title is fully visible and not clipped, including its last line;
- bullets end inside their box and no text runs into the footer, images or slide
  edge; no overlapping panels;
- figures have correct axes/legend/aspect and are legible at slide size;
- table headers/values are readable; cells are not cut off;
- captions sit under the correct figure/table and include the source label;
- footer/date/page numbers are consistent with the template, and preserved pages
  are unchanged;
- images/notes are absent from the edit view? They should be present;
- if a template has a cover-only footer rule, verify the title page matches it.

The scripts flag estimated overflow, blank pages, low text coverage and absent
images, but only the page image shows real visual quality. Fix the plan/build and
re-render; do not accept a known cropped title or illegible table.

## Preserve, template and result audits

- `preserve_audit.json` compares the requested preserved starting slides against
  the output: text, shape/placeholder structure, image hashes, tables/charts,
  notes, geometry/XML, layout and hidden-slide state. All audited pages must
  match. Pages named in `existing_edits` are intentionally excluded.
- `template_audit.json` compares slide size, used layouts and, when the profile is
  available, theme colors/major/minor fonts with the target template.
- `finalize_result.py` uses these audits and the validation/build/render reports
  to choose status and build `uncertainty`/`limits`. A failed preserve audit,
  template mismatch, missing previews, required files or validation errors cannot
  be reported as `success`.
