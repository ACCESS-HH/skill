# Figure Text Forge

**科研绘图 · 文字修正与中英双语排版** — a reusable Skill for correcting scientific figure text and producing the requested Chinese, English, or bilingual version while preserving non-target graphics.

This repository directory contains a complete, text-only Skill package for the G04 task
(`challenge-f2630d48`). It was built from the public task description and tested on self-made
synthetic cases; official hidden case files were not available to the author.

## What it does

- **Text/number/unit/symbol corrections** using the case's exact target strings (spelling,
  numerals, `µ`/`μ`, `°C`, `±`, `×`, subscripts/superscripts, units, statistical notation).
- **Chinese / English / bilingual versions**, including line breaks, font family/size selection,
  wrap and fit controls, and label positioning.
- **Non-target preservation**: SVG edits touch only matched `<text>` elements and are checked by
  a structural graphics signature and non-target text comparison.
- **Label checks**: per-label source/expected/actual, matching method, language lines, font,
  warnings, and pass/fail, delivered as `label_check.json` and `label_check.csv`.
- **Contract-aware result**: reads `output_contract`, writes the deliverable images, check
  files, `result.json`, `verification.json`, `report.md`, and `figure_manifest.json`, and reports
  real `contract_gaps`.
- **Two routes**:
  1. **SVG vector path** (preferred when the text is still editable `<text>`): deterministic
     label replacement, line layout, fonts and structural checks.
  2. **Image-model path** for raster/PDF or text flattened to paths: the Skill instructs the
     Agent to call the runtime image generation/editing tool with the original figure, then
     inspect every target label and non-target graphic before setting `visual_verified`.
- **No invented translations**: only the case's supplied target text or bilingual mapping is used.
- **No blind language switching**: the output language is read from the case materials, never
  from the conversation/prompt language; generic challenge text that mentions all possible
  language options is not treated as a case requirement.

## Repository map

| Path | Purpose |
|---|---|
| [`SKILL.md`](SKILL.md) | Entry point: mandatory rules, quickstart, SVG and image-model workflows, acceptance checks |
| [`scripts/text_forge.py`](scripts/text_forge.py) | Main engine: `inspect`, `draft-plan`, `apply`, `verify` |
| [`scripts/svg_support.py`](scripts/svg_support.py) | Shared SVG parsing / style / PNG rendering support library |
| [`references/workflow.md`](references/workflow.md) | Detailed step-by-step workflow |
| [`references/plan_schema.md`](references/plan_schema.md) | Plan schema, label matching, fonts, layout keys |
| [`references/text_rules.md`](references/text_rules.md) | Scientific text/unit/symbol and language rules |
| [`references/layout_and_fonts.md`](references/layout_and_fonts.md) | Wrapping, font selection, fitting, positioning |
| [`references/image_model.md`](references/image_model.md) | Raster/PDF image-model workflow, prompts, visual checks |
| [`references/verification.md`](references/verification.md) | Label check schema, result fields, delivery checks |
| [`references/troubleshooting.md`](references/troubleshooting.md) | Common failure modes and fixes |
| [`examples/`](examples/) | Two synthetic input cases, portable plans, and demo SVG outputs |
| [`SUBMISSION.md`](SUBMISSION.md) | Task, work and effect statement for reviewers |
| [`GITHUB_URL.txt`](GITHUB_URL.txt) | Public GitHub link |
| [`LICENSE`](LICENSE) | MIT license |

## Requirements

- Python 3.10+ (standard library). No pip package is required for the core logic.
- Optional for PNG previews and format conversion: `cairosvg`, `rsvg-convert`, Inkscape,
  ImageMagick, Chrome/Edge, Pillow, PyYAML. The engine tries available tools and records real
  failures; it does not claim a PNG was produced if no renderer exists.
- For raster/PDF figures: the runtime's own image generation/editing tool and an image-view
  capability. The Skill does not bundle or call an external API, and it contains no credentials.

## Quickstart

```bash
SKILL_DIR=/path/to/skill

# Discover the actual inputs, labels, fonts, language evidence and output contract
python3 "$SKILL_DIR/scripts/text_forge.py" inspect \
  --case /input/case.json --work /app/work --json

# Create an editable draft plan
python3 "$SKILL_DIR/scripts/text_forge.py" draft-plan \
  --case /input/case.json --work /app/work --out /app/work/plan.json

# Review task.md/case.json and plan.json. Confirm the target language; choose the label
# mapping; edit output names or label constraints where needed.

# Apply and produce images + label checks + result.json
python3 "$SKILL_DIR/scripts/text_forge.py" apply \
  --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work

# Independent re-check; inspect the actual SVG/PNG visually as well
python3 "$SKILL_DIR/scripts/text_forge.py" verify \
  --case /input/case.json --result /app/output/result.json
```

For raster/PDF inputs, the first `apply` creates `image_edit_requests.json` and leaves those
figures pending. Use the runtime image tool with the original figure and prompt, visually check
the result, set `edited_image` and `visual_verified: true` in the plan, and re-run `apply`.
See [`references/image_model.md`](references/image_model.md).

## Synthetic examples

- `examples/english-symbol/`: English spelling + unit symbol correction
  (`Temperture effect → Temperature effect`, `10 ul → 10 µL`), font requirement, non-target
  content, output contract.
- `examples/bilingual/`: Chinese/English bilingual typesetting with separate CJK/Latin fonts,
  a long label (`Reaction rate increases with temperature`) wrapped at a specified width,
  a label identified by SVG id with no old text, and nested contract output paths.

Both examples include portable `plan.example.json` files and generated demo SVGs in
`examples/demo/`. They are synthetic, not official benchmark results. See
[`examples/README.md`](examples/README.md).

## Design notes

- The SVG parser/PNG renderer in `svg_support.py` is reused from the author's Series Forge
  skill; all G04 label matching, language selection, bilingual layout, checks and contract
  adaptation live in `text_forge.py`.
- `draft-plan` is a starting point, not a substitute for reading the case. It records
  `language_evidence`: explicit case fields outrank task-derived directives, which outrank
  filename/column guesses. The public G04 prompt's generic language-option lists are filtered
  out of language inference.
- The output language is used to choose `zh`/`en` fields. Mixed targets and bilingual targets are
  checked for the requested language representation.
- Label table understanding is schema-tolerant (JSON/CSV/TSV, case-embedded or separate, common
  header aliases, ID/position-only labels); unsupported structures can always be supplied
  manually in the plan.
- If a label is missing language text, the engine reports an issue rather than inventing it.
  `use_source_for_missing` exists only for cases where preserving the existing other language
  is approved.
- `result.json` includes both path-style fields (e.g. `label_check`, `font_config`) and data
  fields (e.g. `label_check_results`, `font_config_data`) to cover common contract styles.
- Honest limitations are kept in `result.json` (`uncertainties`, `limitations`, `contract_gaps`,
  verification checks) and in the label check records.

## License

MIT. See [`LICENSE`](LICENSE).
