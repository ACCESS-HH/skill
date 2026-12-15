"""Static, text-only tests for the Paper Evidence Deck helpers.

Run from the package root:
    python3 -m unittest discover -s tests -v

These tests do not use official cases or binary artefacts. They cover the
contract/ref/caption/schema helpers that are otherwise easy to regress.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from common import canonical_refs, normalize_plan  # noqa: E402
from case_probe import extract_contract  # noqa: E402
from build_deck import _caption_text_for_item, _font_plan  # noqa: E402
from finalize_result import _adapt_value, _top_level_strict  # noqa: E402
from render_check import _text_coverage  # noqa: E402


class CanonicalRefTests(unittest.TestCase):
    def test_english_and_chinese_refs(self) -> None:
        cases = {
            "Fig. 1": ["Fig. 1"],
            "Figs. 2 and 3": ["Fig. 2", "Fig. 3"],
            "Figure 2A": ["Fig. 2"],
            "Fig. S1": ["Fig. S1"],
            "Table 1": ["Table 1"],
            "表 2": ["Table 2"],
            "图 1-1": ["Fig. 1"],
        }
        for raw, expected in cases.items():
            self.assertEqual(canonical_refs(raw), expected, raw)


class PlanNormalizationTests(unittest.TestCase):
    def test_aliases_and_bullets(self) -> None:
        plan = {
            "deck": {"title": "T"},
            "slides": [
                {
                    "role": "cover", "headline": "Headline", "points": ["A", "B"],
                    "speaker_notes": "Narration", "evidence_map": {
                        "kind": "quoted_statement", "source_anchor": "p. 1", "quote": "Q"
                    },
                }
            ],
        }
        s = normalize_plan(plan)["slides"][0]
        self.assertEqual(s["role"], "title")
        self.assertEqual(s["title"], "Headline")
        self.assertEqual(s["claim"], "Headline")
        self.assertEqual([b["text"] for b in s["bullets"]], ["A", "B"])
        self.assertEqual(s["notes"], "Narration")
        self.assertEqual(s["evidence"]["verbatim_quote"], "Q")
        self.assertEqual(s["evidence"]["source_anchor"], "p. 1")


class ContractTests(unittest.TestCase):
    def test_extract_contract_strict_and_enum(self) -> None:
        contract = {
            "type": "object",
            "additionalProperties": False,
            "required": ["case_id", "result"],
            "properties": {
                "case_id": {"type": "string"},
                "result": {"type": "object", "properties": {"slides": {"type": "array"}}},
                "status": {"type": "string", "enum": ["completed", "partial"]},
            },
        }
        oc = extract_contract({"output_contract": contract})
        self.assertTrue(oc["present"])
        self.assertTrue(oc["strict"])
        self.assertIn("case_id", oc["required_fields"])
        self.assertIn("result", oc["required_fields"])
        self.assertIn("status", oc["properties"])
        self.assertEqual(oc.get("enums", {}).get("status"), ["completed", "partial"])

    def test_strict_object_adaptation(self) -> None:
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["a", "b"],
            "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
        }
        out = _adapt_value({"a": "x", "c": 9, "b": 2}, schema, {})
        self.assertEqual(out, {"a": "x", "b": 2})
        self.assertTrue(_top_level_strict({"type": "object", "additionalProperties": False, "properties": {}}))
        self.assertFalse(_top_level_strict({"type": "object", "properties": {}}))


class CaptionTests(unittest.TestCase):
    def test_caption_does_not_duplicate_figure_prefix(self) -> None:
        caption = _caption_text_for_item({
            "paper_ref": "Fig. 2", "page": 2, "kind": "experimental_result",
            "caption": "Figure 2: P95 inference latency. Lower is better.",
        })
        self.assertEqual(caption, "Fig. 2 (p. 2): P95 inference latency. Lower is better.")
        self.assertNotIn("Figure 2: Fig.", caption)

    def test_schematic_is_labelled(self) -> None:
        caption = _caption_text_for_item({
            "paper_ref": "Fig. 1", "page": 1, "kind": "schematic",
            "caption": "Figure 1: ThermoGate system overview.",
        })
        self.assertEqual(caption, "Schematic — Fig. 1 (p. 1): ThermoGate system overview.")


class RenderTextTests(unittest.TestCase):
    def test_hyphenated_line_break_does_not_hide_terms(self) -> None:
        expected = "Next steps: evaluate more hardware and long-term thermal conditions."
        actual = "Next steps: evaluate more hardware and long-\nterm thermal conditions."
        result = _text_coverage(expected, actual)
        self.assertEqual(result["coverage"], 1.0)
        self.assertEqual(result["missing_count"], 0)


class FontPlanTests(unittest.TestCase):
    def test_new_deck_font_plan_has_names(self) -> None:
        plan = _font_plan(None, "new")
        self.assertTrue(plan.get("major_latin"))
        self.assertTrue(plan.get("minor_latin"))
        self.assertTrue(plan.get("cjk_body"))


if __name__ == "__main__":
    unittest.main()
