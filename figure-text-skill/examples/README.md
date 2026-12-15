# Examples

All examples here are **self-made synthetic cases** created from the public G04 task description.
They are not official hidden test inputs, and the demo SVGs are not official benchmark outputs.
They show the input contract, a portable plan, and the expected style of output.

## 1. `english-symbol/` — English label + unit-symbol correction

- `figure.svg`: synthetic lab-flow diagram with non-target shapes and labels.
- `case.json`: case task, three target labels (`Temperture effect → Temperature effect`,
  `10 ul → 10 µL`, plus a `Sample tube` label that must retain its wording), embedded font
  requirements (`Arial 14`), and an output contract with required fields/files.
- `task.md`: human-readable task statement.
- `plan.example.json`: portable plan using relative source paths and the required output names.

Run:

```bash
SKILL_DIR=/path/to/skill
python3 "$SKILL_DIR/scripts/text_forge.py" inspect \
  --case "$SKILL_DIR/examples/english-symbol/case.json"
python3 "$SKILL_DIR/scripts/text_forge.py" apply \
  --case "$SKILL_DIR/examples/english-symbol/case.json" \
  --plan "$SKILL_DIR/examples/english-symbol/plan.example.json" \
  --out /tmp/figure-text-en-out --work /tmp/figure-text-en-work
python3 "$SKILL_DIR/scripts/text_forge.py" verify \
  --result /tmp/figure-text-en-out/result.json
```

Local synthetic validation: exit status 0, `status=completed`, `label_check.passed=true`;
required files `figures/figure_en.svg`, `figures/figure_en.png`, `label_check.json`, and
`result.json` exist; non-target labels/graphics stay unchanged. The resulting SVG is copied to
`demo/english-symbol.svg`.

## 2. `bilingual/` — Chinese/English bilingual typesetting

- `figure.svg`: synthetic assay diagram with labels in boxes and open space for a long label.
- `labels.csv`: four target labels with `id, old, zh, en, max_width, font_size`; one label is
  identified by its SVG id with no old text, and one uses a 150 px width for wrap testing.
- `fonts.json`: separate Chinese/English font families and sizes (`zh_size=14`, `en_size=13`,
  `line_height=1.2`).
- `case.json`, `task.md`: synthetic bilingual requirement and a contract with nested output paths
  (`outputs/figure_bilingual.svg`, `outputs/figure_bilingual.png`, `outputs/label_check.json`,
  `outputs/fonts.json`, `result.json`) plus extra required field names.
- `plan.example.json`: plan with relative input paths and an explicit `target_language`.

Run:

```bash
python3 "$SKILL_DIR/scripts/text_forge.py" inspect \
  --case "$SKILL_DIR/examples/bilingual/case.json"
python3 "$SKILL_DIR/scripts/text_forge.py" apply \
  --case "$SKILL_DIR/examples/bilingual/case.json" \
  --plan "$SKILL_DIR/examples/bilingual/plan.example.json" \
  --out /tmp/figure-text-bi-out --work /tmp/figure-text-bi-work
python3 "$SKILL_DIR/scripts/text_forge.py" verify \
  --result /tmp/figure-text-bi-out/result.json
```

Local synthetic validation: exit status 0, `status=completed`, `label_check.passed=true`; four
target labels check; no unmatched labels; bilingual lines are `zh` then `en`; the long label
wraps; contract-required files/fields are present; non-target `Buffer`/`Plate A`/note/graphics
stay unchanged. The resulting SVG is copied to `demo/bilingual.svg`.

## Notes

- These are input-to-output checks on the repository's public synthetic materials. They do not
  provide a hidden-case score.
- The example plans are portable (source paths are relative to each example directory). For a
  real `/input` case, let `draft-plan` write a new plan using the actual paths and then edit it
  as needed.
- The sample demos are SVG text files; platform runs will also produce PNG previews. The Skill
  package itself contains no PNG/PDF/binary files.
- Do not copy target strings from these synthetic examples into a real case; always use the
  case's own supplied labels/translations and target-language field.
