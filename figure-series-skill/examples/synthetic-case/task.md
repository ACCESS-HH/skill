# Task

Unify the visual style of the existing lab-workflow series and extend it with one new figure.

## Existing figures

- `inputs/series/series_a.svg` and `inputs/series/series_b.svg` show the same three-step lab workflow:
  Sample Tube → Incubator → Microplate reader.
- Keep their scientific content, labels (apart from the terminology map), layout orientation, object
  counts and arrow relationships unchanged. Normalize the visual style to `inputs/series/style.json`.
- Where a provided asset in `inputs/assets_map.json` corresponds to an existing object id, reuse that
  asset in place of the old object artwork while keeping its label and position.

## Terminology

Apply the terminology map in `inputs/terms.csv` consistently to all figure labels and captions.

## New figure

Add `series_c`: a clean left-to-right workflow with the three provided assets in this exact order:
Sample Tube → Incubator → Microplate reader. Use a title and caption consistent with the series style.
Do not add extra objects, labels or arrows beyond the two workflow arrows.

## Deliverables

- Editable SVG and PNG previews for `series_a`, `series_b` and `series_c`.
- Reusable style configuration and asset relation.
- Reuse the same confirmed assets and style rules for any later replacement or addition.
