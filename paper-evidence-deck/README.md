# Paper Evidence Deck

An agent skill and deterministic toolkit for converting a research paper into an
**editable, template-compliant academic presentation** with page-level claims,
traceable evidence, independent speaker notes, real rendered previews and an
honest, contract-aware `result.json`.

The Skill is designed for the "论文转学术 PPT / From Research Paper to Academic
Presentation" family of tasks, and works with any paper/template pair where the
case supplies a PDF (or research text), an optional PowerPoint template, an
optional starting deck, and a `case.json` with audience/time/slide limits and an
optional structured output contract.

Public work link: <https://github.com/ACCESS-HH/skill/tree/main/paper-evidence-deck>
(also in `GITHUB_URL.txt`).

It does **not** contain prepared answers or official test cases, and it makes no
claim of official benchmark scores. The bundled demo is synthetic and clearly
labelled.

## What it solves

Turning a paper into slides fails in predictable ways: paragraph-order dumping,
invented or mismatched figures, changed units and sample scopes, schematics shown
as experimental proof, template/master breakage, clipped text, missing or
repetitive notes, and fake "rendered" outputs. This Skill addresses those failure
modes with a reviewable pipeline:

1. **Read the real case and inputs** (`case_probe.py`): case_id, mode, audience,
   time, slide cap, preserve/edit indices, required questions, template/starting
   deck, target filenames, dynamic `output_contract`.
2. **Extract paper evidence** (`extract_paper.py`): page text, section headings,
   figure/table captions, raster and vector figure regions, table cells, page
   renders and candidate crops. No generated content or outside facts.
3. **Read the real template and starting deck** (`inspect_template.py`): masters,
   layouts, placeholders, theme, fonts, missing fonts, CJK fallback, slide
   snapshots and preserved-page baseline.
4. **Agent authors the narrative** (user/agent authored `deck_plan.json`): one
   claim per page, method/results/limits/conclusion, source-grounded values,
   speaker notes and evidence mapping. Scripts never write scientific claims for
   the agent.
5. **Validate before building** (`validate_plan.py`): slide limit, role coverage,
   density, note independence, required questions, evidence anchors and exact
   quotes, figure/table whitelist/pages, asset paths, table data, preserve/edit
   conflicts and referenced layout/placeholder availability.
6. **Build in the real template** (`build_deck.py`): use actual layouts and
   placeholders, preserve starting pages, optionally edit non-preserved pages,
   fit text, place figures/tables with aspect ratio and source captions, write
   notes, materialise template footer/date/page chrome, and record page-level
   manifest/change/build reports.
7. **Render and check** (`render_check.py`): real PDF and PNG output with
   three-way page-count checks, blank-page detection, text-coverage verification,
   image presence, actual fonts and honest failure reporting.
8. **Finalize** (`finalize_result.py`): contract-aware result, evidence map,
   page-level report, validator/audits, source and change records, uncertainty
   and limits. Strict output schemas and status enums are respected; no schema
   meta keys leak into the result.

## Installation and dependencies

Skill package: **text files only** (no binaries). At platform runtime the skill is
installed at `/skills/weekly-skill`; manual installs can use any directory that
contains this `SKILL.md`.

```bash
python3 -m pip install -r requirements.txt
```

Core Python libraries (also see `requirements.txt`):

- Python 3.10+ (tested on 3.12)
- `python-pptx` (tested 1.0.2) with `lxml`
- `Pillow`
- `PyMuPDF` (`fitz`) — PDF text/image rendering, table/image rect detection and
  crop extraction; if unavailable, extraction falls back to `pdftotext` but
  cannot make geometric figure crops
- `pypdf` (optional fallback PDF page/text reader)

Rendering/office tools:

- LibreOffice (`soffice`/`libreoffice`) and `pdftoppm` are recommended for local
  auto-rendering. The renderer also uses PyMuPDF for PDF→PNG when available.
- On the platform, the provided `office-renderer` resource/tool can export the
  final PPTX; pass its PDF/PNG outputs with `--pdf`/`--png-dir`.
- No network access or external API keys are required by the Skill.

The optional demo generator also uses `matplotlib`, `numpy` and `fitz`; those are
not needed for normal use if a case already supplies inputs.

## Quick start (platform-style)

```bash
python3 -X utf8 /skills/weekly-skill/scripts/prepare_case.py \
  --input /input --work /app/work

# read case_context.json, paper_outline.md, paper_evidence.json,
# template_profile.json and the actual paper pages
# author /app/work/deck_plan.json (see SKILL.md, assets/, examples/)

python3 -X utf8 /skills/weekly-skill/scripts/validate_plan.py \
  --plan /app/work/deck_plan.json \
  --paper-evidence /app/work/paper_evidence.json \
  --case-context /app/work/case_context.json \
  --template-profile /app/work/template_profile.json \
  --out /app/work/validation_report.json

python3 -X utf8 /skills/weekly-skill/scripts/build_deck.py \
  --plan /app/work/deck_plan.json \
  --case-context /app/work/case_context.json \
  --paper-evidence /app/work/paper_evidence.json \
  --template-profile /app/work/template_profile.json \
  --out /app/output

# If soffice is available:
python3 -X utf8 /skills/weekly-skill/scripts/render_check.py \
  --pptx /app/output/slides.pptx \
  --case-context /app/work/case_context.json --out /app/output

# Otherwise, use the platform office renderer and pass real outputs:
# python3 .../render_check.py ... --pdf /path/export.pdf --png-dir /path/pages

python3 -X utf8 /skills/weekly-skill/scripts/finalize_result.py \
  --case-context /app/work/case_context.json \
  --plan /app/work/deck_plan.json \
  --paper-evidence /app/work/paper_evidence.json \
  --template-profile /app/work/template_profile.json \
  --out /app/output
```

`prepare_case.py` wraps `case_probe.py`, `extract_paper.py` and
`inspect_template.py`; run them individually for custom extraction options.
Paths in the examples use `/app/...`; on the platform these are the real input,
work and output roots. The skill directory may be different in a manual install.

### Local interface summary

| Script | Main flags | Purpose |
|---|---|---|
| `case_probe.py` | `--input` `--work` | Read case/contract/inputs, write `case_context.json` |
| `extract_paper.py` | `--paper` or `--case-context`, `--work`, optional `--manifest` | Page evidence, crops, candidate manifest |
| `inspect_template.py` | `--case-context` (or `--template`/`--starting`), `--out` | Masters/layouts/theme/fonts/preserve baseline |
| `validate_plan.py` | `--plan` `--paper-evidence` `--case-context` `--template-profile` | Semantic content/evidence/limit checks |
| `build_deck.py` | `--plan` `--case-context` `--out` (+ optional paper evidence/profile) | Editable PPTX + manifest/change/build reports |
| `render_check.py` | `--pptx` `--case-context` `--out`; optional `--pdf`/`--png-dir` | Real export + page/text/image/font checks |
| `finalize_result.py` | `--case-context` `--plan` `--out` (+ optional inputs) | Contract-aware result, evidence map, reports/audits |
| `prepare_case.py` | `--input` `--work` | Run the three preparation steps in one call |

`build_deck.py` automatically prefers a starting deck when one exists (preserve
it and append), otherwise a template (remove sample slides and build in its
layouts), otherwise a clean custom deck. Override with `--base
starting|template|new` only when the task calls for it.

### Key build options

- `--base auto|starting|template|new`
- `--footer-mode static|placeholder|none` (default `static`: visible editable
  master-style footer/date/page material without renderer guide outlines)
- `--keep-template-slides`
- `--cjk-font <installed font>`
- `--strict-slide-limit` (fail instead of truncating a plan that exceeds the cap)
- In plan: `existing_edits` optionally edits non-preserved starting slides in place.

### Rendering options

`render_check.py` tries: external PDF/PNG supplied → local LibreOffice → PDF→PNG
by PyMuPDF or `pdftoppm`. It writes `render_report.json` and real preview files.
If nothing is available, it writes an honest failed report and exits nonzero;
`finalize_result.py` then cannot claim `success`.

## Outputs

Under `/app/output` (or the case target paths):

- `slides.pptx` — editable, real-template/master/layout presentation (filename
  may be specified by the case)
- `preview/preview.pdf` — real export
- `preview/slide-01.png`, ... — real page previews (additional required names
  are copied by page number)
- `result.json` — all case `output_contract` fields + case_id; no schema meta keys
- `evidence_map.json` — page-level evidence records
- `slide_manifest.json` — actual text/notes/assets per final page
- `change_log.json` — preserved/modified/added/removed page records
- `report.md` — human-readable run report and reproduction commands
- `validation_report.json`, `build_report.json`, `render_report.json`
- `preserve_audit.json` — when a starting deck is used
- `template_audit.json` — when a template is supplied
- `deck_plan.json` — text provenance snapshot

The result and report deliberately separate **what the paper reports**,
**what was generated**, **what was rendered**, and **what remains uncertain**.

## Plan and evidence model

The full field reference is `references/deck_plan.md`; the illustrative schema is
`assets/deck_plan.schema.json`, and a fill-in skeleton is
`assets/deck_plan.template.json`.

- Every generated content page: one assertion (title/claim), 3–4 concise
  bullets, evidence kind/source/quote/four-part mapping, optional figures/tables,
  and independent notes.
- Evidence kinds: `experimental_result`, `schematic`, `quoted_statement`,
  `derived`. Schematics are labelled as schematics, not data. Source quotes must
  occur in the extracted paper text/captions; values should match the paper's
  numbers/units. Relative percent vs absolute percentage points are kept
  distinct. "Not reported" and uncertainty are preferred to invented data.
- Figures/tables are extracted from the actual PDF with page/index/captions;
  candidates must be visually verified. Large tables can be native or faithful
  table crops; content is never invented. Native tables remain editable.
- Speaker notes are narration (transitions, emphasis, Q&A, conditions), not a
  restatement of the slide; the validator errors on verbatim claim repeats.

## Template, starting deck and edit behavior

- **Template inheritance is real**: opens the actual template, uses its masters
  and layouts, preserves theme colors/fonts, and records the used layouts.
- **Starting deck is preserved by default**: all existing slides stay unchanged
  and new slides append; max-slide count includes them. Preserve metadata entries
  help role coverage and the manifest.
- **Optional in-place edits**: `existing_edits` can update non-preserved starting
  pages (text components, notes, media, evidence metadata) when the task
  explicitly requires editing/adaptation. Preserve-listed indices are blocked.
  The existing layout is kept. Old media is replaced when new assets are supplied.
  This makes the Skill usable for both generate and edit/adapt cases without
  guessing at destructive edits.
- **No page reordering**: preserved pages stay at the front in original order;
  generated slides append. A preserved trailing page cannot currently be moved
  after new pages; this is reported as a limitation rather than handled
  destructively.
- **Footer** materialises master footer/date/page style as editable static shapes
  (default) or real placeholders (`--footer-mode placeholder`); preserved pages
  keep their original chrome. Static page numbers do not auto-update on reorder,
  which is recorded in result limits.
- **Fonts**: missing template fonts are detected; installed fallbacks and an
  explicit CJK EA font are used where needed. The PDF's actual font list and
  missing-font state are reported. The Skill does not claim an original font
  loaded when it did not.

## Verification and honesty

- `validate_plan.py`: errors vs warnings, with explicit codes for limit,
  evidence, quote/number, caption-kind, note overlap, roles, figures/tables,
  assets and numeric/table fidelity.
- `build_report.json`: actual base, layout, additions, warnings, edits,
  replacement/truncation, font plan.
- `render_report.json`: page counts, checked status, blank PNGs, text coverage,
  image presence, PDF fonts, renderer commands/errors.
- `preserve_audit.json`: text, notes, shape/placeholder structure, images,
  tables/charts, geometry/XML, layout and hidden state against the starting deck.
  Edited pages are excluded from "preserved" audit by design.
- `template_audit.json`: used layouts, slide size, theme colors/fonts vs the
  supplied template.
- `result.json`: status is `success` only when the PPTX opens, count fits,
  previews are real/checked, validation has no errors, preserve/template checks
  pass and required files exist. Otherwise `partial`/`failed` with uncertainties;
  source facts that are unreported alone do not force a downgrade.
- Renderer unavailable → never fake PDF/PNGs. Unresolved scan/OCR, missing crops,
  fonts, template mismatch, required files or placeholders are exposed.
- No external calls, no hidden prepared answers, no scoring claims.

## Examples and tests

- `examples/` contains a clearly labelled **synthetic** ThermoGate paper/talk
  case, plan, expected-shape result and report excerpts. It is illustrative, not
  an official test case. See `examples/README.md`.
- `tests/` contains text-only static tests for canonical refs, contract parsing,
  plan normalization, caption de-duplication, strict object adaptation and
  rendered-text comparison.
- The package contains no PDF/PPTX/PNG binaries; the synthetic demo generator can
  create its inputs at run time if the optional scientific Python packages are
  installed.

```bash
python3 -m unittest discover -s tests -v
```

### Packaging preflight

Before uploading the Skill itself, run:

```bash
python3 -X utf8 scripts/check_package.py
```

It checks the submission package for hidden/dot files (for example an accidental
`.gitignore`), extensionless files, unsupported extensions, symlinks, binary or
non-UTF-8 content, the 50-file limit, the 500 KB per-file limit and the 2 MB
total limit. The platform's own format precheck can reject an unsupported Skill
resource **before any case runs**, so repository-only files such as `.gitignore`
must not be inside the submitted Skill directory. This check is local and
advisory; the platform precheck remains authoritative.

## Scope, limitations and maintenance

- The extraction/table/vector heuristics are not a substitute for reading the
  paper; crop boundaries and table cells must be inspected, and questionable
  figures should be marked `needs_review`.
- OCR is not automatic. Scanned/encrypted PDFs and unextractable figures are
  reported honestly; use the platform OCR tool if available.
- Formula semantics are not type-set or algebraically validated; formula images
  must be treated as assets/derived questions and checked by the human reviewer.
- The Skill cannot change a preserved page's layout, reorder preserved pages, or
  transplant preserved slides into a different master. If such a case arises, an
  honest limitation is recorded.
- Template fonts/measurements can vary across operating systems; use the rendered
  preview and font reports, and keep the original template.
- Case output contracts may use arbitrary schema composition; the finalizer
  supports common JSON Schema features, but exotic contracts should be inspected
  and validated externally.
- The scripts are deterministic and versioned in `SKILL.md`; scripts prefer
  explicit re-run of validate/build/render/finalize after any content change.
- The working platform path in this package is `/skills/weekly-skill`; adapt
  commands if installed elsewhere. No network is needed.

## Files

```text
SKILL.md                         agent-facing operating instructions
README.md                        this human guide
SUBMISSION.md                    task-oriented submission explanation
GITHUB_URL.txt                   public repository/folder link
LICENSE.txt                      MIT
requirements.txt                 Python dependencies
scripts/                         deterministic pipeline
assets/                          plan schema and fill-in template
references/                      detailed field/evidence/template/contract/QA rules
examples/                        synthetic illustrative demo and outputs
tests/                           text-only static tests
```

## License and acknowledgements

Original code and documentation in this package are released under the MIT
License (see `LICENSE.txt`). It uses open-source libraries (python-pptx, PyMuPDF,
Pillow, pypdf, LibreOffice/poppler); their licenses and attribution remain with
their projects. The synthetic demo paper is fictional and included only to
exercise the pipeline, not as a real research contribution.
