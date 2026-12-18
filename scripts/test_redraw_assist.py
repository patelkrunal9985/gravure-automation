#!/usr/bin/env python3
"""Offline tests for the redraw-assist helpers (no OCR model, no network).

Run:  py scripts/test_redraw_assist.py
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "redraw_assist.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("redraw_assist", TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["redraw_assist"] = mod
    spec.loader.exec_module(mod)
    return mod


class RedrawAssistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ra = load_tool()

    def test_decode_pdf_name(self):
        self.assertEqual(self.ra.decode_pdf_name("PANTONE#203125#20C"), "PANTONE 3125 C")
        self.assertEqual(self.ra.decode_pdf_name("PANTONE#20Reflex#20Blue#20C"), "PANTONE Reflex Blue C")

    def test_parse_clip_is_one_based_and_keeps_label(self):
        r = self.ra.parse_clip("1:10,20,110,220:Label side (left)", 0)
        self.assertEqual(r.page_index, 0)
        self.assertEqual(r.label, "Label side (left)")
        self.assertEqual((r.rect.x0, r.rect.y0, r.rect.x1, r.rect.y1), (10, 20, 110, 220))
        with self.assertRaises(ValueError):
            self.ra.parse_clip("0:10,20,110,220:bad", 0)
        with self.assertRaises(ValueError):
            self.ra.parse_clip("1:110,20,10,220:bad", 0)

    def test_classification_uses_measured_content(self):
        base = {
            "font_count": 0, "text_chars": 0, "image_count": 0, "drawings": 5,
        }
        c, _ = self.ra.classify_page(base)
        self.assertEqual(c, "VECTOR_OUTLINED_TEXT")
        c, _ = self.ra.classify_page({**base, "drawings": 0, "image_count": 1})
        self.assertEqual(c, "PICTURE_ONLY_NO_LIVE_TEXT")
        c, _ = self.ra.classify_page({**base, "image_count": 2, "drawings": 600})
        self.assertEqual(c, "HYBRID_RASTER_VECTOR_OUTLINED_TEXT")
        c, _ = self.ra.classify_page({**base, "font_count": 1, "text_chars": 12})
        self.assertEqual(c, "LIVE_TEXT_PRESENT")

    def test_score_pair_is_symmetric_shape_similarity(self):
        a = self.ra.np.zeros((64, 200), dtype=self.ra.np.float32)
        a[15:50, 20:180] = 1.0
        s_same, dice_same, ar_same = self.ra.FontCatalog._score_pair(a, a.copy())
        self.assertAlmostEqual(s_same, 1.0, places=5)
        self.assertAlmostEqual(dice_same, 1.0, places=5)
        self.assertAlmostEqual(ar_same, 1.0, places=5)
        b = self.ra.np.zeros((64, 200), dtype=self.ra.np.float32)
        b[10:22, 20:80] = 1.0
        s_diff, _, _ = self.ra.FontCatalog._score_pair(a, b)
        self.assertLess(s_diff, s_same)

    def test_top_per_family_keeps_best_style_per_family(self):
        entries = [
            {"family": "Alpha", "style": "Regular", "score": 0.90},
            {"family": "Alpha", "style": "Bold", "score": 0.95},
            {"family": "Beta", "style": "Regular", "score": 0.92},
        ]
        top = self.ra._top_per_family(entries, 2)
        self.assertEqual([(c["family"], c["style"]) for c in top],
                         [("Alpha", "Bold"), ("Beta", "Regular")])

    def test_match_many_empty_input(self):
        catalog = object.__new__(self.ra.FontCatalog)
        self.assertEqual(catalog.match_many([], top_n=3, workers=1), [])

    def test_candidate_note_never_claims_confirmed(self):
        for score in (0.99, 0.85, 0.4, None):
            note = self.ra.candidate_note(score)
            self.assertNotIn("confirmed", note.lower())
        self.assertIn("VERIFY", self.ra.candidate_note(0.95))
        self.assertIn("VERIFY", self.ra.candidate_note(0.85))
        self.assertIn("no close installed font", self.ra.candidate_note(0.4))

    def test_inspect_generated_outlined_pdf_readonly(self):
        with tempfile.TemporaryDirectory() as td:
            pdf = Path(td) / "outlined.pdf"
            doc = self.ra.pymupdf.open()
            page = doc.new_page(width=300, height=200)
            page.draw_rect(self.ra.pymupdf.Rect(20, 20, 120, 80), color=(0, 0, 0.5), fill=(0, 0, 0.5))
            page.draw_line((20, 120), (280, 120), color=(0, 0, 0))
            doc.save(str(pdf), garbage=3, deflate=True)
            doc.close()
            before = pdf.read_bytes()
            info = self.ra.inspect_document(pdf)
            self.assertEqual(info["classification"], "VECTOR_OUTLINED_TEXT")
            self.assertEqual(info["pages"][0]["font_count"], 0)
            self.assertEqual(info["pages"][0]["image_count"], 0)
            self.assertGreater(info["pages"][0]["drawings"], 0)
            self.assertEqual(before, pdf.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
