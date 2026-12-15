> **ILLUSTRATIVE SYNTHETIC DEMO REPORT ONLY** — generated from the fictional ThermoGate demo, not an official case result. Paths are mapped to illustrative /app locations.

# Paper → Academic Presentation: run report

- **Case id**: `synthetic-thermogate-001`
- **Status**: `success`

## Deck

- Title: ThermoGate: Thermal-Aware Scheduling for Edge Inference
- Audience: systems research group seminar
- Time: 8 minutes; max slides: 8; actual: 8
- Main line: Thermal tail-latency risk -> ThermoGate thermal-aware admission -> latency/accuracy/energy evidence -> scope limits
- Template used: /input/template.pptx
- Starting deck used: /input/starting_deck.pptx

## Page map

| # | Role | Title / claim | Evidence anchor | Preserved | Notes chars |
|---|---|---|---|---|---|
| 1 | title | ThermoGate — Seminar |  | yes | 43 |
| 2 | agenda | Draft outline (preserve) |  | yes | 46 |
| 3 | gap | The paper asks whether thermal-aware admission control prevents latency spikes without losing accuracy. | Introduction, p. 1 | no | 218 |
| 4 | method | ThermoGate combines a 4 ms thermal predictor with threshold-based admission control. | Section 2, p. 2; Fig. 1, p. 1 | no | 234 |
| 5 | result | ThermoGate cuts p95 latency by 23.4% while maintaining 99.2% accuracy. | Results, p. 2; Fig. 2, p. 2 | no | 247 |
| 6 | comparison | Accuracy, energy, and latency all improve, but the accuracy gain is small. | Section 4, p. 3; Table 1, p. 3 | no | 262 |
| 7 | limitation | The evaluation covers three devices and does not test outdoor or long-term conditions. | Section 5, p. 3 | no | 242 |
| 8 | conclusion | Lightweight thermal feedback reduces p95 latency on the tested devices without losing accuracy. | Section 6, p. 3 | no | 242 |

## Evidence map

### Slide 3

- Claim: The paper asks whether thermal-aware admission control prevents latency spikes without losing accuracy.
- Source anchor: Introduction, p. 1
- Verbatim quote: This paper asks: can thermal-aware admission control prevent latency spikes without sacrificing accuracy?
- Kind: quoted_statement; figure policy: none; verification: verified
- Subject/control: Thermal-aware admission control vs utilization-only scheduling
- Value/unit: No target value reported on this page
- Condition: Framed as a research question; evaluated on three edge platforms

### Slide 4

- Claim: ThermoGate combines a 4 ms thermal predictor with threshold-based admission control.
- Source anchor: Section 2, p. 2; Fig. 1, p. 1
- Verbatim quote: Figure 1: ThermoGate system overview. The thermal predictor feeds an admission controller that throttles non-critical work before the edge runtime.
- Kind: schematic; figure policy: original_cropped; verification: verified
- Subject/control: Thermal predictor + admission controller + edge runtime (schematic, no experimental control)
- Value/unit: 4 ms sampling; 78 C threshold; 8 ms maximum delay
- Condition: Schematic overview, not an experimental result

### Slide 5

- Claim: ThermoGate cuts p95 latency by 23.4% while maintaining 99.2% accuracy.
- Source anchor: Results, p. 2; Fig. 2, p. 2
- Verbatim quote: Under sustained load, ThermoGate reduces P95 latency from 82.0 ms to 62.8 ms, a relative reduction of 23.4% and an absolute reduction of 19.2 ms (Fig. 2).
- Kind: experimental_result; figure policy: original_cropped; verification: verified
- Subject/control: ThermoGate vs utilization-only baseline on three edge devices
- Value/unit: P95 latency 82.0 ms -> 62.8 ms (23.4% relative reduction; 19.2 ms absolute reduction); accuracy 99.2% vs 99.1%; energy 4.8 W vs 5.1 W
- Condition: Three edge devices and three load profiles; sustained-load results reported on p. 2

### Slide 6

- Claim: Accuracy, energy, and latency all improve, but the accuracy gain is small.
- Source anchor: Section 4, p. 3; Table 1, p. 3
- Verbatim quote: ThermoGate is slightly more accurate and uses less energy than the baseline, although the accuracy difference is within the observed variation.
- Kind: experimental_result; figure policy: redrawn_from_table; verification: verified
- Subject/control: ThermoGate vs baseline; accuracy and energy per request
- Value/unit: Accuracy 99.2% vs 99.1%; energy 4.8 W vs 5.1 W; P95 latency 62.8 ms vs 82.0 ms
- Condition: Three edge devices; accuracy difference 0.1 percentage point described as within observed variation

### Slide 7

- Claim: The evaluation covers three devices and does not test outdoor or long-term conditions.
- Source anchor: Section 5, p. 3
- Verbatim quote: Our evaluation covers only three edge devices and three load profiles. We do not measure outdoor environments, long-term battery aging, or workloads with hard real-time guarantees.
- Kind: quoted_statement; figure policy: none; verification: verified
- Subject/control: No additional control; limitations of the evaluated setup
- Value/unit: Three devices; three load profiles; no outdoor or long-term aging measurements
- Condition: Explicitly stated by the paper; not inferred

### Slide 8

- Claim: Lightweight thermal feedback reduces p95 latency on the tested devices without losing accuracy.
- Source anchor: Section 6, p. 3
- Verbatim quote: ThermoGate shows that lightweight thermal feedback can reduce P95 inference latency while preserving accuracy on the tested edge devices.
- Kind: quoted_statement; figure policy: none; verification: verified
- Subject/control: Tested edge devices; no cross-hardware generalization claimed
- Value/unit: 82.0 ms -> 62.8 ms; accuracy 99.2%; energy 5.1 W -> 4.8 W
- Condition: Claims limited to the tested devices; future work is explicitly called out

## Rendering and verification

- PPTX: `/app/output/slides.pptx`
- PDF: `/app/output/preview/preview.pdf`
- Page counts: {'pptx': 8, 'pdf': 8, 'png': 8}
- Checked: True
- Renderer: external-pdf (external platform office renderer) + external-png-dir
- Fonts: {'required_fonts': ['Calibri'], 'missing_fonts': []}
- Preserve audit: applicable=True, all_preserved=True
- Template audit: available=True, compatible=True, layouts_used_in_template=True
- Plan validation: valid=True, errors=0, warnings=0
- Output schema quick check: {'available': False, 'valid': None, 'errors': []}

## Change records

- slide 1: preserved — Existing starting-deck slide kept unchanged (preserve_slides / starting deck)
- slide 2: preserved — Existing starting-deck slide kept unchanged (preserve_slides / starting deck)
- slide 3: added — Built slide: The paper asks whether thermal-aware admission control prevents latency spikes w (narrative role=gap)
- slide 4: added — Built slide: ThermoGate combines a 4 ms thermal predictor with threshold-based admission cont (narrative role=method)
- slide 5: added — Built slide: ThermoGate cuts p95 latency by 23.4% while maintaining 99.2% accuracy. (narrative role=result)
- slide 6: added — Built slide: Accuracy, energy, and latency all improve, but the accuracy gain is small. (narrative role=comparison)
- slide 7: added — Built slide: The evaluation covers three devices and does not test outdoor or long-term condi (narrative role=limitation)
- slide 8: added — Built slide: Lightweight thermal feedback reduces p95 latency on the tested devices without l (narrative role=conclusion)

## Sources

- `/input/case.json` (case; sha256 `21aecb3e039e155e…`)
- `/input/paper.pdf` (paper; sha256 `ccd8f30a3f76b5f3…`)
- `/input/starting_deck.pptx` (starting_deck; sha256 `c177af0d5e266d7b…`)
- `/input/task.md` (task; sha256 `c0ca92c45d92a508…`)
- `/input/template.pptx` (template; sha256 `1c9acbd0364b3a0c…`)

## Uncertainty

- None recorded by automated checks.

## Limits

- The synthetic self-test uses a short paper; the fixed evaluation cases will be different.
- Preserved starting-deck slides were kept unchanged; their existing speaker notes and formatting reflect the input deck.
- Footer, date and page-number placeholders were materialised as editable static text derived from the template master to keep rendered exports clean; they are not automatic fields and will not update if the deck is later reordered.
- Slide copy and narrative were generated from the supplied paper PDF; scientific intent and wording should be reviewed by the presenter before formal circulation.
- Figures and tables are reproduced from the source paper for scholarly presentation; rights remain with the original authors.
- Automated checks verify file structure, rendering page counts, text coverage and preservation; they do not replace a human review of scientific accuracy or visual design.

## Reproduction

```bash
python3 scripts/case_probe.py --input /input --work /app/work
python3 scripts/extract_paper.py --case-context /app/work/case_context.json --work /app/work
python3 scripts/inspect_template.py --case-context /app/work/case_context.json --out /app/work/template_profile.json
# author /app/work/deck_plan.json, then:
python3 scripts/validate_plan.py --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json --case-context /app/work/case_context.json --template-profile /app/work/template_profile.json
python3 scripts/build_deck.py --plan /app/work/deck_plan.json --case-context /app/work/case_context.json --paper-evidence /app/work/paper_evidence.json --template-profile /app/work/template_profile.json --out /app/output
python3 scripts/render_check.py --pptx /app/output/slides.pptx --case-context /app/work/case_context.json --out /app/output
python3 scripts/finalize_result.py --case-context /app/work/case_context.json --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json --template-profile /app/work/template_profile.json --out /app/output
```

*This report was assembled automatically from the actual build, validation and render artefacts. Automated checks do not replace a human scientific review.*
