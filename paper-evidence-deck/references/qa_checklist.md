# Pre-delivery QA checklist

Use this after finalization and before declaring the result complete.

## Contract and identity

- [ ] `case_context.json` is from the current case; `case_id` in result matches
      `case.json` exactly.
- [ ] All `output_contract.required_fields` are present in `result.json`; all
      `required_files` exist at the current target paths.
- [ ] If the contract has a top-level `additionalProperties:false`, no undeclared
      top-level keys were added; no schema meta keys (`$schema`, `$defs`,
      `allOf`, ...) appear in the result payload.
- [ ] The status word follows the contract enum, and `status` is honest:
      renderer missing, required asset missing, preserved-page mismatch, template
      mismatch, validation errors, or missing notes cannot be `success`.
- [ ] `rendering.checked` is true only when the PDF and all page PNGs exist and
      page counts match.

## Paper and evidence

- [ ] The narrative line matches the paper's actual contribution and evidence;
      it is not a paragraph dump or a topic outline.
- [ ] Every content page has one claim, 3-4 concise bullets (never a wall of
      text), and independent speaker notes that do not repeat the claim/title.
- [ ] Every number, unit, method name, comparison direction, and qualifier is
      consistent with the source paper; relative percent vs absolute percentage
      points are not conflated.
- [ ] Every content page has a page-level evidence record with the four elements
      (subject/control, value/unit, condition, source) and a real verbatim anchor.
- [ ] Figure/table references, pages, captions and content agree with the
      extracted paper and actual renders.
- [ ] Schematic assets are labelled and not used as experimental results; a
      result page does not hide a schematic as data.
- [ ] "Not reported"/"未报告" is used for absent facts; no invented numbers,
      figures, tables, quotes or references.
- [ ] Required questions are answered visibly and substantively; required pages
      (title/result/limitation/conclusion) are covered or explicitly preserved.
- [ ] Preserved pages are unchanged; any in-place edits target only non-preserved
      pages and are recorded as `modified`.

## Template, files and render

- [ ] `build_report.json` shows the actual template/starting deck and no unknown
      layout error; `template_audit.json` supports any `template_used` claim.
- [ ] Start/footer/page-number behavior matches the template; preserved slide
      notes, hidden state, images, tables and formatting are untouched.
- [ ] Images preserve aspect ratio and captions sit directly below their sources.
- [ ] Rendered page PNGs have been visually inspected for clipping, overlap,
      illegibility, blank pages, broken fonts and footer/title consistency.
- [ ] Text coverage warnings are inspected and resolved or honestly explained;
      no blank/duplicate unexpected page is present.
- [ ] Missing fonts/fallbacks are recorded in uncertainty; no false claim of
      exact font identity.
- [ ] Required preview names (including custom names) are real exported pages,
      not fabricated/copied unrelated images.
- [ ] `slides.pptx` opens and is editable; notes are editable; native tables are
      real tables when applicable; no source input under `/input` was modified.

## Report and transparency

- [ ] `report.md` includes the page map, evidence map, rendering/audit summary,
      change records, sources, uncertainty and limits.
- [ ] `slide_manifest.json` reflects the final visible page text/notes; it is
      consistent with the PPTX and preview.
- [ ] `change_log.json`/`change_records` describe preserved, modified, added and
      removed pages accurately.
- [ ] `sources` contain actual input files (paper, template/deck, case/task), not
      generated output copies; no duplicates.
- [ ] `uncertainty`/`limits` are non-empty when partial and accurately identify
      the missing state; they do not contain credentials or secrets.
- [ ] No account tokens, API keys, session logs, or unrelated user data are in
      any output or package file.
- [ ] No claim of an official score/benchmark was made without platform output.

## Package (only for submitting the Skill itself)

- [ ] Only text files; no PDF/DOCX/PPTX/PNG binaries, symlinks or credentials.
- [ ] ≤50 UTF-8 text files, each ≤500 KB, total ≤2 MB.
- [ ] `python3 -X utf8 scripts/check_package.py` passes (hidden/dot files,
      extensionless files, unsupported extensions, binary/non-UTF-8 content,
      symlinks and limits are checked).
- [ ] No `.gitignore`, `.DS_Store` or other hidden dot files are inside the
      submitted Skill; the platform precheck rejects unsupported Skill resources
      before running cases (keep repo-only ignore files out of the package).
- [ ] `SKILL.md` has valid name/description frontmatter and is executable by the
      instructions.
- [ ] `SUBMISSION.md` covers 好任务 / 好作品 / 好效果 honestly.
- [ ] `GITHUB_URL.txt` first line is a public URL that opens in a logged-out
      browser; the linked folder contains the submitted work.
- [ ] Examples are labelled illustrative/synthetic, not official cases.
- [ ] The package's scripts and docs refer to the same CLI interfaces and paths.

## Final delivery

Report the produced paths, slide count, status, evidence coverage, rendering
verification and honest limitations. If the platform supplies a score, report
the platform's score rather than estimating it.
