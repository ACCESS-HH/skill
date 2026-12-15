# Evidence, quotation and data rules

The scientific claim layer has priority over visual polish. This skill is built
to make every page checkable against a paper figure, table, section or sentence
while leaving the editable source open to inspection.

## Source hierarchy

1. The actual paper PDF and original figures/tables in it.
2. The paper's own text and captions as extracted into `paper_evidence.json`.
3. The case's explicit instructions/required questions/limits.
4. Only if a required fact is absent: label it "Not reported" / "未报告" and
   record it in `uncertainty`; do not fill gaps from background knowledge.

Template, starting deck and prior versions are not scientific sources. A quote
from a starting deck is material provenance, not a paper quote; say so in the
anchor. The case's domain labels must not override the actual PDF. Never
fabricate a figure, table, metric or citation.

## Page evidence record

Each evidence-bearing content page carries:

- `claim`: the one-sentence assertion on that page.
- `subject_and_control`: what is being evaluated and the comparison/control;
  write "No control reported" when none exists. Do not invent a baseline.
- `value_and_unit`: exact original values, units, and significant digits.
  Distinguish a percent change from percentage points; do not drop units.
  If the page is conceptual, say what is not reported.
- `condition_qualifier`: sample size, devices/datasets, load, seeds, statistical
  significance or other condition that limits generalization (as stated).
- `source_anchor`: section/figure/table and page. Use the paper's own numbering.
- `verbatim_quote`: a short exact quote from the paper. The validator normalizes
  ligatures, whitespace and line-break hyphenation before checking. Quotes that
  are not in the extracted source will fail. If you cannot find an exact quote,
  pick a caption/adjacent sentence that is actually present; do not paraphrase
  into quotes.
- `kind`: `experimental_result`, `schematic`, `quoted_statement`, or `derived`.
- `figure_policy`: `original_cropped`, `redrawn_from_table`,
  `missing_or_unextractable`, or `none`.
- `verification_status`: `verified`, `needs_review`, or `missing`.

The four-element review is: subject/control, value/unit, condition qualifier and
source. A claim with a beautiful figure but no comparable control or condition is
still an unverified claim; qualify it.

## Classifying evidence

| Kind | Use it for | Do not use it for |
|---|---|---|
| `experimental_result` | A measured comparison, metric, ablation, table, performance plot | An architecture diagram, a hypothetical example, a hand-redrawn schematic |
| `schematic` | Architecture, pipeline, workflow, formal definition | Measured performance numbers; these need a result source |
| `quoted_statement` | A prose claim, limitation, definition, motivation, conclusion | Turning a study result into prose to avoid quoting numbers |
| `derived` | A value computed from reported numbers (e.g. percentage reduction), explicitly showing the arithmetic | A value copied directly from the paper |

A schematic is shown as a schematic, with a visible `Schematic —` caption label.
A result figure is shown with its original caption and source label. The evidence
map's `kind` must match the dominant asset/claim. A page may contain both a
schematic and a quoted claim; choose the kind of the page's core claim and put
the exact anchors in `source_anchor`/`value_and_unit`.

## Numbers, units and derivations

- Copy values with the same decimal precision and units as the paper. Do not
  round 99.2% to 99% or change ms to s without a stated conversion.
- Keep the comparison direction clear: baseline → condition. State the condition
  (e.g. sustained load, three devices).
- Relative vs absolute: 82.0 ms → 62.8 ms is a 23.4% relative reduction and a
  19.2 ms absolute reduction. Do not call a 0.1 percentage point accuracy gap a
  "0.1% improvement" or imply statistical significance the paper did not claim.
- A derived value needs a visible arithmetic statement and the source values.
  If no exact values are reported, write "Not reported" or "not quantified";
  do not compute from plots.
- The validator warns about numbers absent from the extracted text. Some values
  may be in a figure or table whose text is not extractable; inspect the actual
  paper and source. If a value is truly derived, mark the claim derived and add
  the arithmetic/condition, then record uncertainty when appropriate.
- Preserve the paper's qualifiers: "in these runs", "within observed variation",
  "on the tested devices", "not statistically significant", etc. Do not strengthen
  "may" to "does" or "associated" to "caused".

## Figures and tables

- Use only assets from `paper_evidence.figures`/`tables` or a verified page crop.
  Keep the canonical reference (`Fig. 1`, `Table 1`, Chinese equivalents) and
  the page number. Do not cite a figure/table that does not exist.
- Inspect every crop against its page render for axes, legend, panel letters,
  caption, scale, and completeness. Crops are only candidates until verified.
  If a crop is wrong, refine its bbox in a manifest and rerun; if impossible, use
  a faithful page crop or mark it missing. Never draw replacement data.
- A figure you cannot trust must not be presented as evidence. A page can say
  "not reported / figure unextractable" and still be an honest result page, but
  the result's `uncertainty` should expose it.
- Native tables preserve editability. Use `table.rows` exactly from the paper
  (including headers and units); do not change cells. For large tables where
  native text would become too small, use a faithful table image or split the
  table across pages; the builder warns and can choose the image.
- Captions in the plan are visible; keep them concise but faithful. The builder
  de-duplicates a leading `Figure N`/`Fig. N` and appends the page locator.
  Verify the final capture; the evidence map retains the full caption.
- `figure_policy = "redrawn_from_table"` is used for native tables rebuilt from
  reported cells; it does not allow inventing cells.
- `figure_policy = "missing_or_unextractable"` or `verification_status =
  "missing"` must be reflected in `uncertainty` and the final report.

## Missing results and negative findings

If the paper does not report a requested metric, do not turn absence into a
placeholder number. Options:

- Write "Not reported" in the slide (and in `value_and_unit`), explain the
  boundary in notes, and add an uncertainty item.
- If the required question asks for a limitation, use a direct limitations quote
  from the paper and cite it.
- A negative/non-significant result (e.g. a 0.1 point accuracy difference) is a
  finding, not a reason to claim a robust improvement. Present the strength of
  the evidence accurately.

## Required questions

Check `case_context.constraints.required_questions` and the case task language.
Answer each in visible text (bullets/titles) where possible, and reinforce in
notes/evidence. The validator performs a token-coverage check on the deck text,
but token hits are only a warning mechanism; read the question and answer it
substantively, not just by keyword matching. Do not hide an answer only in a
speaker note when the page visibly ignores the question.

## Notes and presentation copy

- Speaker notes are narration: transitions, emphasis, likely questions, and how
  to handle uncertainty. They must not repeat the claim/title verbatim or mostly
  duplicate the slide text. The validator errors for a verbatim claim repeat on
  content pages.
- Page bullets are phrases for the audience, not paragraphs cut from the paper.
  One page, one claim; use 3-4 short evidence-bearing bullets.
- Keep the source's technical terms, method names and abbreviations consistent.
  Do not rename a method or change a unit.
- Any page-level claim should be supported by its evidence record; if it is a
  synthesis across pages, cite the specific anchors and qualify it.

## Starting images that are not paper evidence

Preserved starting-deck pages may show images or claims from the input deck. The
finalizer treats the starting deck as material provenance, not as a paper result.
If a preserved page is a content page, include its own plan `preserve` evidence
metadata only when you have checked it; otherwise the evidence map records the
page as preserved input material. Do not attribute starting-deck claims to the
paper without a paper check.
