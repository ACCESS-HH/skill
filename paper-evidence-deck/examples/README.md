# Illustrative example (synthetic, not an official case)

Everything in this folder is **illustrative**. The "ThermoGate" paper, figures,
table, results and lab are fictional and were created only to exercise the
pipeline. Nothing here is an official Playground case, official gold standard or
official score.

Files:

- `make_demo.py` — creates the synthetic input PDF, template, starting deck and
  case.json under an output directory. Requires `PyMuPDF`, `python-pptx`,
  `matplotlib` and `numpy` (demo-only dependencies).
- `synthetic_thermogate/case.json` — the synthetic case contract.
- `synthetic_thermogate/task.md` — the synthetic task description.
- `synthetic_thermogate/deck_plan.json` — an authored illustrative plan that
  preserves the synthetic cover/outline and appends six evidence pages (8 slides
  total, matching `max_slides=8`). It demonstrates exact values, schematic vs
  experimental handling, notes and a native table.
- `synthetic_thermogate/example_result.json` — a labelled example output from a
  complete successful local run; paths are mapped to `/input` and `/app/output`.
- `synthetic_thermogate/example_report.md` — the corresponding page/evidence/
  rendering report, also labelled illustrative.

## Run the example locally

From the package root (replace `/skills/weekly-skill` with your install path):

```bash
python3 -X utf8 examples/make_demo.py /tmp/pe-demo
python3 -X utf8 scripts/prepare_case.py \
  --input /tmp/pe-demo/inputs --work /tmp/pe-demo/work
mkdir -p /tmp/pe-demo/work
cp /tmp/pe-demo/deck_plan.json /tmp/pe-demo/work/deck_plan.json

python3 -X utf8 scripts/validate_plan.py \
  --plan /tmp/pe-demo/work/deck_plan.json \
  --paper-evidence /tmp/pe-demo/work/paper_evidence.json \
  --case-context /tmp/pe-demo/work/case_context.json \
  --template-profile /tmp/pe-demo/work/template_profile.json \
  --out /tmp/pe-demo/work/validation_report.json

python3 -X utf8 scripts/build_deck.py \
  --plan /tmp/pe-demo/work/deck_plan.json \
  --case-context /tmp/pe-demo/work/case_context.json \
  --paper-evidence /tmp/pe-demo/work/paper_evidence.json \
  --template-profile /tmp/pe-demo/work/template_profile.json \
  --out /tmp/pe-demo/output

# Option 1: LibreOffice auto-render
python3 -X utf8 scripts/render_check.py \
  --pptx /tmp/pe-demo/output/slides.pptx \
  --case-context /tmp/pe-demo/work/case_context.json \
  --out /tmp/pe-demo/output

# Option 2: use the platform office renderer, then pass real outputs:
# python3 -X utf8 scripts/render_check.py ... \
#   --pdf /tmp/pe-demo/render/document.pdf \
#   --png-dir /tmp/pe-demo/render/pages

python3 -X utf8 scripts/finalize_result.py \
  --case-context /tmp/pe-demo/work/case_context.json \
  --plan /tmp/pe-demo/work/deck_plan.json \
  --paper-evidence /tmp/pe-demo/work/paper_evidence.json \
  --template-profile /tmp/pe-demo/work/template_profile.json \
  --out /tmp/pe-demo/output
```

On the platform, inputs are mounted at `/input`, work is `/app/work`, and final
artifacts go to `/app/output`; the generator is only for local reproduction.

## What the illustrative run shows

In our local synthetic run (Linux/Windows office rendering supplied by the
harness's office-renderer):

- validation: `valid=true`, 0 errors, 0 warnings; 8 total slides = 2 preserved +
  6 new, max 8; 6 evidence-bearing content pages;
- build: preserved the title/agenda starting pages, used the actual template
  layouts, added the 6 planned pages, native Table 1, figure captions and notes;
- render check: 8/8 PPTX/PDF/PNG pages, `checked=true`, no blank pages, rendered-
  text coverage 1.0 on every page (footer chrome excluded), fonts present;
- preserve audit: all audited preserved pages unchanged (image/text/notes/geometry/
  XML); template audit: layouts/theme compatible;
- final result: `status=success`, 0 validation errors, 0 uncertainty for this
  illustrative complete run, six evidence records.

The example does not imply that official hidden cases will have these values;
they are different papers/templates/contracts. Actual scores are only those
reported by the Playground platform.

## Why this example is useful

It demonstrates the intended contract without bundling binary files:

- a real (synthetic) PDF, real PPTX template, real starting deck and real case
  json created locally;
- one page per claim, with source anchors, exact values and notes;
- both a schematic and an experimental-result figure, plus a native table;
- preserved starting pages and a bounded page count;
- final rendering and audit files.

It is not a substitute for reading the actual paper or hiding a check failure.
If a crop or quote in a real case cannot be verified, follow the honest-failure
rules in `../references/`.
