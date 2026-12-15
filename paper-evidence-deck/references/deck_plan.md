# Deck plan reference

The plan is the single source of truth that the agent authors after reading the
paper, template and case. `build_deck.py` never invents narrative content. The
JSON Schema is `assets/deck_plan.schema.json`; a fill-in skeleton is
`assets/deck_plan.template.json`.

## Ordering and preservation semantics

- Starting-deck slides **stay at the front in their original order**, unchanged,
  unless an explicit `existing_edits` entry names one.
- New `slides` entries are appended in plan order. `preserve: true` entries are
  metadata for existing pages and do not add slides or reorder anything.
- `max_slides` counts the existing starting slides plus new pages. A plan whose
  total exceeds it is rejected by the validator; the builder may truncate the
  tail with a warning so the output stays within the limit, but that is a
  degraded result (partial). Trim the plan yourself.
- `preserve_slides`/`plan.slides[preserve]` indices are the starting deck's
  1-based indices. The builder blocks edits to them.
- A preserved page is never stripped of its notes, hidden state, text, tables,
  images or XML formatting. `finalize_result.py` runs a content/notes/geometry
  audit for preserved pages and records it in `preserve_audit.json`.

If a preserved page must appear *after* newly generated pages, the current
in-place/append builder cannot reorder it. Prefer a preserved cover/agenda at the
front; otherwise record the ordering limitation in `uncertainty`.

## Top level

| Key | Purpose |
|---|---|
| `deck` | Talk title, main line, audience/time/slide limits, language. |
| `slides` | Ordered generated slides, plus optional `preserve` entries for starting slides. |
| `existing_edits` | Optional in-place edits of non-preserved starting slides. |
| `limitations` | Honest limitations copied into `limits` and the report. |
| `uncertainty` | Strings or `{item,status,reason,impact}` objects copied into `uncertainty`. |

### `deck`

- `title`: paper title or a faithful audience-facing talk title.
- `main_line`: one sentence chain: problem/gap → mechanism → evidence → limit →
  takeaway.
- `audience`, `time_minutes`, `max_slides`: use case constraints when present.
- `language`: `en`, `zh`, etc.; controls defaults in the result/evidence map.
- `source_paper`: actual paper path or identifier.
- `narrative_arc` (optional): concise list of intended roles/pages for reviewers.

### Generated slide

| Key | Guidance |
|---|---|
| `role` | `title`, `agenda`, `context`, `gap`, `method`, `result`, `comparison`, `limitation`, `conclusion`, `closing`, `section`, `takeaway`, `appendix`, `other`. |
| `layout` | Optional real layout name (or 1-based index) from `template_profile.json`; otherwise the builder chooses a role-appropriate layout. |
| `title`, `claim` | One-sentence assertion, not a topic label. For content pages the title itself should be the claim; `claim` may restate it for the result. |
| `subtitle` | Optional cover/section subtitle. |
| `bullets` | 3-4 short points; validator warns above 4 and errors above 6. Strings or `{text, level}`. |
| `figures`, `tables` | Assets with `paper_ref`, `page`, `kind`, `image_path`, `caption`, optional `placement`. |
| `evidence` | Page-level evidence record; see below. Required for content pages. |
| `notes` | Independent speaker notes, 60-140 words: transition, emphasis, Q&A; not a restatement. |
| `source` | Optional source metadata. |
| `preserve`, `slide_index` | Only on metadata entries for existing starting slides. |

Roles expected by the narrative checks: at least one `title` (unless a preserved
cover supplies it), at least one `result`/`finding`, one `limitation`/`discussion`
and one `conclusion`/takeaway. The validator treats these as warnings, but the
talk normally needs them. Required answers should be visible rather than only in
notes.

### Evidence object

```json
{
  "kind": "experimental_result",
  "source_anchor": "Results, p. 2; Fig. 2, p. 2",
  "verbatim_quote": "Under sustained load, ThermoGate reduces P95 latency from 82.0 ms to 62.8 ms, ...",
  "subject_and_control": "ThermoGate vs utilization-only baseline",
  "value_and_unit": "P95 82.0 ms -> 62.8 ms (23.4% relative; 19.2 ms absolute); accuracy 99.2% vs 99.1%",
  "condition_qualifier": "three edge devices; three load profiles",
  "figure_policy": "original_cropped",
  "verification_status": "verified",
  "items": [
    {"paper_ref": "Fig. 2", "page": 2, "kind": "experimental_result",
     "verbatim_anchor": "Figure 2: ..."}
  ]
}
```

`kind`:

- `experimental_result`: a measured result, usually with a figure/table, using
  the actual comparison/control.
- `schematic`: architecture, workflow, definition, or method diagram. State that
  it is schematic and not a performance result.
- `quoted_statement`: a claim, limitation, definition or conclusion taken
  verbatim from prose.
- `derived`: a number/value computed from reported values; state the arithmetic
  and condition. Do not mark a direct reported result as derived to evade exact
  matching.

`figure_policy`: `original_cropped`, `redrawn_from_table`, `none`, or
`missing_or_unextractable` for an honest unresolved crop. Native tables created
from `table.rows` should use `redrawn_from_table`.

`verification_status`: `verified`, `needs_review` or `missing`. For plan content
use these public values; the builder's internal `preserved` marker is for
untouched starting pages only.

`items` are optional item-level anchors for multi-figure/table pages; the
top-level fields are still the page mapping consumed by the result.

### Assets

- Use real files returned by `extract_paper.py` or a verified manual crop.
  Set `paper_ref` and `page` to the caption's exact source location.
- `caption` should come from `paper_evidence.json`. The builder adds a visible
  `ref (p. N)` label and removes duplicate label prefixes; a schematic or
  derived item gets a small `Schematic —` / `Derived —` prefix.
- `placement`: `auto` (default), `side`, `top`, or `full`. Auto chooses top for
  wide/table assets and side otherwise when there are bullets; no-bullet pages
  get the full region. Explicit placement is respected, so choose `top` for wide
  images that would become illegible in a narrow side column.
- Native tables: include `table: {"rows": [...]}` copied from
  `paper_evidence.tables[].native_rows` or set `use_native_table: true` with a
  matching `paper_ref`/`image_path`. Use `use_image: true` to force a faithful
  table image. The builder removes old media on edits when new assets are given.
- Source captions are visible text, and images are inserted with native aspect
  ratio.

### Speaker notes

Notes explain what to emphasize and how to answer a question. The validator
errors if a content-page claim or title appears verbatim in its notes, and warns
on high word overlap. The builder does not auto-write notes; missing notes are a
validation error and a build warning.

## `existing_edits`

Use only when the task explicitly requires changing existing starting pages
(typically `edit_slides` plus real instructions). Example:

```json
"existing_edits": [
  {
    "slide_index": 2,
    "action": "edit",
    "role": "agenda",
    "title": "Talk outline: findings first, then limits",
    "claim": "Talk outline: findings first, then limits",
    "bullets": ["1. Why thermal state matters", "2. Mechanism and evidence", "3. Limits and takeaway"],
    "notes": "Preview the three-part argument. This page was previously a draft agenda.",
    "clear_media": false,
    "clear_textboxes": false
  }
]
```

Semantics:

- The target index must be an existing starting slide and must not be in
  `preserve_slides` or a plan `preserve` entry. Protected edits are skipped with
  a warning; the validator reports an error.
- Fields present replace that component: title (and claim), subtitle, bullets,
  figures/tables, notes, evidence metadata. Omitted components remain; omitted
  notes are kept. Use the spec as a complete target page if you want a full
  replacement.
- New assets replace old media by default (`clear_media` defaults to true when
  new assets are provided). Set `clear_media` false to keep prior pictures while
  editing text. `clear_textboxes`/`clear_captions` control removal of old text
  boxes/captions; builder-style `Title`/`Body`/`Subtitle` fallback boxes are
  removed only for components being rewritten.
- Existing slide layout is kept; a requested `layout` change is not applied and
  is reported. Asset placement uses the current layout's content area.
- The page keeps its original 1-based index; `max_slides` is unchanged. The
  builder records a `modified` change record and the finalizer excludes that page
  from preserve audit while auditing the true preserved pages.
- Set `action: "keep"` to explicitly leave a page alone (optional). Other actions
  are not supported; in-place text/media adaptation is the supported edit.

## Validator feedback

Run:

```bash
python3 -X utf8 scripts/validate_plan.py \
  --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json \
  --case-context /app/work/case_context.json \
  --template-profile /app/work/template_profile.json \
  --out /app/work/validation_report.json
```

Exit 1 = errors. Typical revisions:

- `missing_evidence`/`missing_anchor`/`missing_quote`: add a verified evidence
  record; do not invent a quote. The quote must occur in the extracted paper
  text/captions (normalized whitespace/hyphenation).
- `numeric_not_found`: verify units/precision or mark the number as derived with
  arithmetic; never round silently.
- `slide_limit`: reduce/recombine pages; preserved pages count.
- `no_title_role` etc.: add/preserve the missing role page.
- `notes_repeat_claim`/`notes_repeat_title`: rewrite notes as narration, not a
  transcript.
- `caption_kind_mismatch`: the page's asset and evidence kind disagree about
  schematic vs experimental data.

Warnings are not automatically fatal, but the final delivery should explain or
fix them. `finalize_result.py` re-runs the validator, so do not ship with errors.
