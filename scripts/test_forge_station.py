#!/usr/bin/env python3
"""Offline tests for the Forge station (prepress core + Run Script wrapper).

No ERP, no NAS, no workflow engine: a temp staging folder, a small generated
PDF and the real station files.

Run:  python scripts/test_forge_station.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
STATION = ROOT / "station"
PREPRESS = STATION / "Forge-Prepress.py"
PROCESS = STATION / "Forge-Process.ps1"
PROFILES = STATION / "profiles.json"

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
PYTHON = sys.executable

MM_TO_PT = 72.0 / 25.4


def make_pdf(path: Path, width_mm: float = 210.0, height_mm: float = 178.5,
             bleed_mm: float = 2.0) -> None:
    """A one page PDF with a MediaBox, a TrimBox and a BleedBox."""
    from pypdf import PdfWriter
    from pypdf.generic import RectangleObject

    writer = PdfWriter()
    writer.add_blank_page(width=width_mm * MM_TO_PT, height=height_mm * MM_TO_PT)
    page = writer.pages[0]
    page.mediabox = RectangleObject((0, 0, width_mm * MM_TO_PT, height_mm * MM_TO_PT))
    page.trimbox = RectangleObject((0, 0, width_mm * MM_TO_PT, height_mm * MM_TO_PT))
    page.bleedbox = RectangleObject((0, 0, width_mm * MM_TO_PT, height_mm * MM_TO_PT))
    with path.open("wb") as handle:
        writer.write(handle)


def make_pdf_with_bleed(path: Path, width_mm: float = 210.0,
                         height_mm: float = 178.5, bleed_mm: float = 7.0) -> None:
    """A one page PDF whose media box is larger than its trim box.

    The default bleed is 7 mm so that the artwork still carries 5 mm after
    it is scaled down to the repeat the order asks for.
    """
    from pypdf import PdfWriter
    from pypdf.generic import RectangleObject

    writer = PdfWriter()
    writer.add_blank_page(width=(width_mm + 2 * bleed_mm) * MM_TO_PT,
                           height=(height_mm + 2 * bleed_mm) * MM_TO_PT)
    page = writer.pages[0]
    page.mediabox = RectangleObject((0, 0, (width_mm + 2 * bleed_mm) * MM_TO_PT,
                                     (height_mm + 2 * bleed_mm) * MM_TO_PT))
    page.trimbox = RectangleObject((bleed_mm * MM_TO_PT, bleed_mm * MM_TO_PT,
                                    (bleed_mm + width_mm) * MM_TO_PT,
                                    (bleed_mm + height_mm) * MM_TO_PT))
    page.bleedbox = RectangleObject((0, 0, (width_mm + 2 * bleed_mm) * MM_TO_PT,
                                     (height_mm + 2 * bleed_mm) * MM_TO_PT))
    with path.open("wb") as handle:
        writer.write(handle)


def make_pdf_with_thin_lines(path: Path, width_mm: float = 210.0,
                             height_mm: float = 178.5) -> None:
    """A one page PDF with a hairline, a thin rule and a small text run."""
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                                NameObject)

    writer = PdfWriter()
    writer.add_blank_page(width=width_mm * MM_TO_PT, height=height_mm * MM_TO_PT)
    page = writer.pages[0]

    fonts = DictionaryObject({
        NameObject("/F1"): writer._add_object(DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })),
    })
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})

    content = DecodedStreamObject()
    # 0.2 pt hairline, a 0.5 pt rule, a 1.5 pt filled bar and 6 pt text
    content.set_data(
        b"0.2 w 10 10 m 200 10 l S\n"
        b"0.5 w 10 20 m 200 20 l S\n"
        b"1 0 0 RG 10 30 100 1.5 re f\n"
        b"BT /F1 6 Tf 10 50 Td (small) Tj ET\n"
        b"BT /F1 24 Tf 10 70 Td (large) Tj ET\n"
    )
    page[NameObject("/Contents")] = ArrayObject([writer._add_object(content)])

    with path.open("wb") as handle:
        writer.write(handle)


def run_prepress(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([PYTHON, str(PREPRESS)] + args,
                          capture_output=True, text=True)


def load_prepress_module():
    """The prepress core as a module, so its internals can be tested."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("forge_prepress_core", PREPRESS)
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while the class is built
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def make_pdf_with_content(path: Path, content: bytes,
                           width_mm: float = 210.0, height_mm: float = 178.5) -> None:
    """A one page PDF whose content is an array of one stream."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject

    writer = PdfWriter()
    writer.add_blank_page(width=width_mm * MM_TO_PT, height=height_mm * MM_TO_PT)
    stream = DecodedStreamObject()
    stream.set_data(content)
    writer.pages[0][NameObject("/Contents")] = ArrayObject(
        [writer._add_object(stream)])
    with path.open("wb") as handle:
        writer.write(handle)


def make_pdf_with_image(path: Path, width_mm: float = 210.0,
                         height_mm: float = 178.5) -> None:
    """A one page PDF with a 100 x 100 pixel image in the resources."""
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject,
                                NameObject, NumberObject)

    writer = PdfWriter()
    writer.add_blank_page(width=width_mm * MM_TO_PT, height=height_mm * MM_TO_PT)
    page = writer.pages[0]

    image = DecodedStreamObject()
    image.set_data(b"\x00" * (100 * 100))
    image[NameObject("/Type")] = NameObject("/XObject")
    image[NameObject("/Subtype")] = NameObject("/Image")
    image[NameObject("/Width")] = NumberObject(100)
    image[NameObject("/Height")] = NumberObject(100)
    image[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
    image[NameObject("/BitsPerComponent")] = NumberObject(8)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/XObject"): DictionaryObject({
            NameObject("/Im1"): writer._add_object(image),
        }),
    })

    content = DecodedStreamObject()
    content.set_data(b"q 100 0 0 100 0 0 cm /Im1 Do Q\n")
    page[NameObject("/Contents")] = ArrayObject([writer._add_object(content)])

    with path.open("wb") as handle:
        writer.write(handle)


class StationTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-station-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self.station_dir = self.tmp / "station"
        self.station_dir.mkdir()
        shutil.copy2(PROCESS, self.station_dir / "Forge-Process.ps1")

        self.inbox = self.tmp / "staging" / "inbox"
        self.outbox = self.tmp / "staging" / "outbox"
        self.ae_out = self.tmp / "ae-out"
        for folder in (self.inbox / "process", self.outbox / "process", self.ae_out):
            folder.mkdir(parents=True)

        self.config = {
            "version": 1,
            "enabled": True,
            "station": "TEST",
            "inbox_root": str(self.inbox),
            "outbox_root": str(self.outbox),
            "profiles_path": str(PROFILES),
            "python": PYTHON,
            "prepress_script": str(PREPRESS),
            "log_dir": str(self.tmp / "log"),
            "output_suffix": "_processed",
            "cdr_converter": {"command": "", "args": []},
        }
        (self.station_dir / "forge-station.json").write_text(
            json.dumps(self.config, indent=2), encoding="utf-8")

        self.pass_id = "FP-2026-0009001"
        self.staged = self.inbox / "process" / f"{self.pass_id}__artwork.pdf"
        make_pdf_with_bleed(self.staged)

    def job_spec(self, **overrides) -> dict:
        spec = {
            "pass_id": self.pass_id,
            "action_code": "process",
            "action_label": "Process",
            "output_suffix": "_processed",
            "job": "KG2627070043",
            "customer": "BULLION FLEXI PACK PVT LTD",
            "job_type": "DCRC",
            "source_filename": "artwork.pdf",
            "source_sha256": "",
            "source_size": self.staged.stat().st_size,
            "design_width_mm": 175.0,
            "design_height_mm": 148.75,
            "repeats": 3.0,
            "steps": 5.0,
            "cylinder_diameter_mm": 172.84,
            "full_width_mm": 720.0,
            "material_width_mm": 525.0,
            "print_on": "Polyester",
            "printing_side": "Reverse",
            "target_width_mm": 175.0,
            "target_height_mm": 148.75,
            "target_source": "design_width/design_height",
            "job_checks": [],
            "generated_on": "2026-12-17 00:00:00",
        }
        spec.update(overrides)
        return spec

    def write_spec(self, **overrides) -> Path:
        path = self.inbox / "process" / f"{self.pass_id}.job.json"
        path.write_text(json.dumps(self.job_spec(**overrides), indent=2), encoding="utf-8")
        return path

    def run_station(self, paths: list[Path] | None = None):
        if not POWERSHELL:
            self.skipTest("powershell is not available")
        if paths is None:
            paths = [self.staged]
        joined = ":".join(str(p) for p in paths)
        return subprocess.run(
            [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(self.station_dir / "Forge-Process.ps1"), joined, str(self.ae_out)],
            capture_output=True, text=True)


class TestPrepressCore(StationTestBase):
    def test_trim_box_reaches_the_requested_repeat(self):
        spec = self.write_spec()
        out = self.tmp / "out.pdf"
        report = self.tmp / "report.json"
        result = run_prepress([
            "--input", str(self.staged),
            "--job-spec", str(spec),
            "--output", str(out),
            "--profiles", str(PROFILES),
            "--report", str(report),
        ])
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertTrue(out.is_file())
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertTrue(data["ok"])
        page = data["pages"][0]
        self.assertAlmostEqual(page["output_repeat_mm"]["width"], 175.0, places=2)
        self.assertAlmostEqual(page["output_repeat_mm"]["height"], 148.75, places=2)
        # the boxes on disk
        from pypdf import PdfReader
        pdf = PdfReader(str(out))
        box = pdf.pages[0]
        self.assertAlmostEqual(float(box.trimbox.width) / MM_TO_PT, 175.0, places=2)
        self.assertAlmostEqual(float(box.trimbox.height) / MM_TO_PT, 148.75, places=2)
        # the job is on Polyester, so the film profile applies: 5 mm bleed and
        # a 3 mm safety margin outside it
        self.assertAlmostEqual(float(box.bleedbox.width) / MM_TO_PT, 185.0, places=2)
        self.assertAlmostEqual(float(box.mediabox.width) / MM_TO_PT, 191.0, places=2)

    def test_profile_is_resolved_from_the_job(self):
        spec = self.write_spec()
        report = self.tmp / "report.json"
        run_prepress([
            "--input", str(self.staged),
            "--job-spec", str(spec),
            "--output", str(self.tmp / "out.pdf"),
            "--profiles", str(PROFILES),
            "--report", str(report),
        ])
        data = json.loads(report.read_text(encoding="utf-8"))
        # Polyester is a film, so the film trap profile applies
        self.assertEqual(data["profile"]["trap_profile"], "gravure_film")
        self.assertEqual(data["profile"]["sep_order"], ["C", "M", "Y", "K"])

    def test_missing_target_size_is_refused(self):
        spec = self.write_spec(target_width_mm=None, target_height_mm=None)
        result = run_prepress([
            "--input", str(self.staged),
            "--job-spec", str(spec),
            "--output", str(self.tmp / "out.pdf"),
            "--profiles", str(PROFILES),
        ])
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.tmp / "out.pdf").exists())

    def test_job_disagreement_is_reported_not_corrected(self):
        spec = self.write_spec(job_checks=["material width 520 mm does not match"])
        report = self.tmp / "report.json"
        run_prepress([
            "--input", str(self.staged),
            "--job-spec", str(spec),
            "--output", str(self.tmp / "out.pdf"),
            "--profiles", str(PROFILES),
            "--report", str(report),
        ])
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertTrue(any("disagrees with itself" in w for w in data["warnings"]))

    def test_the_content_of_the_artwork_is_copied_not_rebuilt(self):
        # The artwork content must survive byte for byte. A big Illustrator
        # file cannot be parsed and written back, so the scale is put in a
        # small stream in front of the original one.
        from pypdf import PdfReader

        source = self.tmp / "content.pdf"
        make_pdf_with_content(source, b"1 0 0 1 10 20 cm\n0 0 100 100 re\nf\n")

        spec = self.write_spec()
        out = self.tmp / "out.pdf"
        result = run_prepress([
            "--input", str(source),
            "--job-spec", str(spec),
            "--output", str(out),
            "--profiles", str(PROFILES),
        ])
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertTrue(out.is_file())

        pdf = PdfReader(str(out))
        contents = pdf.pages[0].get("/Contents")
        streams = [item.get_object().get_data()
                   for item in (contents if isinstance(contents, list) else [contents])]
        # the original bytes are still there, unchanged
        self.assertTrue(any(b"0 0 100 100 re" in data for data in streams))
        # the scale is in front and the graphics state is closed behind
        self.assertTrue(streams[0].startswith(b"q "))
        self.assertTrue(streams[0].rstrip().endswith(b"cm"))
        self.assertTrue(streams[-1].strip().endswith(b"Q"))

    def test_a_content_stream_that_is_too_big_is_not_read(self):
        # The content stream of a big file is not parsed at all: the images
        # are then collected from the resource dictionaries and the report
        # says that the resolution could not be measured.
        module = load_prepress_module()
        source = self.tmp / "image.pdf"
        make_pdf_with_image(source)

        profile = {
            "bleed_mm": 0.5,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "min_effective_dpi": 200,
            "trap_profile": "gravure_film",
        }
        out = self.tmp / "out.pdf"
        old_limit = module.CONTENT_WALK_LIMIT
        module.CONTENT_WALK_LIMIT = 0
        try:
            result = module.prepress(source, out, self.job_spec(), profile)
        finally:
            module.CONTENT_WALK_LIMIT = old_limit

        self.assertTrue(result.ok, result.errors)
        self.assertTrue(out.is_file())
        images = result.pages[0]["images"]
        self.assertTrue(images, "the image in the resources was not found")
        self.assertTrue(images[0].get("placement_approximated"))
        self.assertTrue(any("resolution could not be measured" in w
                            for w in result.warnings), result.warnings)

    def test_an_artwork_over_the_profile_limit_is_refused(self):
        module = load_prepress_module()
        profile = {
            "bleed_mm": 0.5,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "max_source_mb": 0.000001,
        }
        out = self.tmp / "out.pdf"
        result = module.prepress(self.staged, out, self.job_spec(), profile)
        self.assertFalse(result.ok)
        self.assertFalse(out.exists())
        self.assertTrue(any("the profile allows" in e for e in result.errors),
                        result.errors)

    def test_a_line_thinner_than_the_stylus_is_reported(self):
        # The Ohio GT engraves with a 120 micron stylus: a line thinner than
        # that holds no ink and has to be reported.
        module = load_prepress_module()
        source = self.tmp / "thin.pdf"
        make_pdf_with_thin_lines(source)

        profile = {
            "bleed_mm": 0.0,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "min_stroke_mm": 0.12,
            "min_text_pt": 8.0,
        }
        out = self.tmp / "out.pdf"
        result = module.prepress(source, out, self.job_spec(), profile)
        self.assertTrue(result.ok, result.errors)
        strokes = result.pages[0]["strokes"]
        self.assertGreater(strokes["count"], 0)
        self.assertGreater(strokes["below_limit"], 0)
        self.assertTrue(any("engraving stylus" in w for w in result.warnings),
                        result.warnings)
        # the 6 pt text is reported as well, the 24 pt text is not
        text = result.pages[0]["text"]
        self.assertEqual(text["below_limit"], 1)
        self.assertTrue(any("smaller than 8 pt" in w for w in result.warnings),
                        result.warnings)

    def test_no_live_text_artwork_is_flagged_for_redraw_triage(self):
        # A picture-only PDF is still processed, but the report must say it has
        # no live text so a customer proof/picture file is not treated as
        # editable press-ready artwork.
        module = load_prepress_module()
        source = self.tmp / "picture.pdf"
        make_pdf_with_image(source)
        profile = {
            "bleed_mm": 0.5,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "min_effective_dpi": 50,
        }
        out = self.tmp / "out.pdf"
        result = module.prepress(source, out, self.job_spec(), profile)
        self.assertTrue(result.ok, result.errors)
        self.assertTrue(out.is_file())
        page = result.pages[0]
        self.assertEqual(page["content_profile"]["classification"],
                         "NO_LIVE_TEXT_RASTER_ONLY")
        self.assertEqual(page["content_profile"]["live_text_runs"], 0)
        self.assertEqual(page["content_profile"]["raster_images"], 1)
        self.assertTrue(any("no live text" in w.lower() for w in result.warnings),
                        result.warnings)

    def test_the_output_carries_the_output_intent(self):
        # The cylinder maker needs the profile of the print condition in the
        # file, and the PDF/X-4 identification.
        from pypdf import PdfReader

        module = load_prepress_module()
        source = self.tmp / "oi.pdf"
        make_pdf_with_content(source, b"1 0 0 1 10 20 cm\n0 0 100 100 re\nf\n")

        icc = self.tmp / "test.icc"
        icc.write_bytes(b"\x00\x00\x02\x0c" + b"fake icc profile")
        profile = {
            "bleed_mm": 0.0,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "output_intent": {"name": "Test Profile", "icc_path": str(icc)},
        }
        out = self.tmp / "out.pdf"
        result = module.prepress(source, out, self.job_spec(), profile)
        self.assertTrue(result.ok, result.errors)
        self.assertTrue(result.output_intent.get("embedded"))

        pdf = PdfReader(str(out))
        intents = pdf.root_object.get("/OutputIntents")
        self.assertIsNotNone(intents)
        intent = intents[0].get_object()
        self.assertEqual(str(intent.get("/S")), "/GTS_PDFX")
        self.assertEqual(str(intent.get("/OutputConditionIdentifier")), "Test Profile")
        profile_stream = intent["/DestOutputProfile"].get_object()
        self.assertIn(b"fake icc profile", profile_stream.get_data())
        # the PDF/X-4 identification is in the metadata
        metadata = pdf.root_object.get("/Metadata")
        self.assertIsNotNone(metadata)
        xmp = metadata.get_object().get_data().decode("utf-8", "replace")
        self.assertIn("PDF/X-4", xmp)

    def test_the_profile_from_the_file_reaches_the_prepress(self):
        # The keys the prepress works with have to survive the resolution of
        # the profile, otherwise the checks and the output intent silently
        # do nothing.
        module = load_prepress_module()
        profiles = json.loads(PROFILES.read_text(encoding="utf-8"))
        context = {
            "customer": "BULLION FLEXI PACK PVT LTD",
            "substrate": module.substrate_class("Polyester",
                                                profiles.get("substrate_map") or {}),
            "press": profiles.get("press"),
            "job_type": "DCRC",
        }
        resolved = module.resolve_profile(profiles, context)
        self.assertEqual(resolved["min_stroke_mm"], 0.12)
        self.assertEqual(resolved["min_text_pt"], 8.0)
        self.assertEqual(resolved["max_source_mb"], 4096.0)
        self.assertEqual(resolved["screen_lpi"], 150)
        self.assertEqual(resolved["pdf_standard"], "PDF/X-4")
        self.assertTrue(resolved["output_intent"]["name"])
        self.assertEqual(resolved["trap_distance_mm"], 0.15)  # film

    def test_the_same_artwork_gives_the_same_bytes(self):
        # The station refuses a second result with different content, so the
        # output of a pass must not depend on the moment of the run.
        module = load_prepress_module()
        source = self.tmp / "stable.pdf"
        make_pdf_with_content(source, b"1 0 0 1 10 20 cm\n0 0 100 100 re\nf\n")

        icc = self.tmp / "test.icc"
        icc.write_bytes(b"\x00\x00\x02\x0c" + b"fake icc profile")
        profile = {
            "bleed_mm": 0.0,
            "safety_margin_mm": 0.0,
            "design_box_source": "trim",
            "output_intent": {"name": "Test Profile", "icc_path": str(icc)},
        }
        first = self.tmp / "first.pdf"
        second = self.tmp / "second.pdf"
        self.assertTrue(module.prepress(source, first, self.job_spec(), profile).ok)
        self.assertTrue(module.prepress(source, second, self.job_spec(), profile).ok)
        self.assertEqual(first.read_bytes(), second.read_bytes())


def make_plate_artwork(path: Path) -> None:
    """A one page 100 x 50 mm artwork with every construct a plate must separate.

    DeviceCMYK / DeviceGray / DeviceRGB fills, a Separation and a DeviceN
    group, a coloured tiling pattern, a form with its own resources, a form
    that inherits its colour space from the caller, a form holding an image,
    a Flate CMYK image with an SMask, a single ink Separation image, an image
    mask, two optional content layers, a transparency group and a PieceInfo.
    """
    import zlib

    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject,
                               DictionaryObject, EncodedStreamObject, FloatObject,
                               NameObject, NumberObject, RectangleObject,
                               TextStringObject)

    writer = PdfWriter()
    width_mm, height_mm = 100.0, 50.0
    pt = MM_TO_PT
    writer.add_blank_page(width=width_mm * pt, height=height_mm * pt)
    page = writer.pages[0]
    media = RectangleObject((-5 * pt, -5 * pt, (width_mm + 5) * pt, (height_mm + 5) * pt))
    page.mediabox = media
    page.cropbox = RectangleObject(tuple(media))
    page.trimbox = RectangleObject((0, 0, width_mm * pt, height_mm * pt))
    page.bleedbox = RectangleObject(tuple(media))

    def preview(c1):
        return writer._add_object(DictionaryObject({
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): ArrayObject([NumberObject(0), NumberObject(1)]),
            NameObject("/C0"): ArrayObject([NumberObject(0)] * 4),
            NameObject("/C1"): ArrayObject([FloatObject(v) for v in c1]),
            NameObject("/N"): NumberObject(1),
        }))

    spot = writer._add_object(ArrayObject([
        NameObject("/Separation"), NameObject("/PANTONE 265 C"),
        NameObject("/DeviceCMYK"), preview([0.55, 0.73, 0.0, 0.0]),
    ]))
    black_spot = writer._add_object(ArrayObject([
        NameObject("/Separation"), NameObject("/Black"),
        NameObject("/DeviceCMYK"), preview([0.0, 0.0, 0.0, 1.0]),
    ]))
    devicen = writer._add_object(ArrayObject([
        NameObject("/DeviceN"),
        ArrayObject([NameObject("/SP GREEN"), NameObject("/Cyan"), NameObject("/WHITE")]),
        NameObject("/DeviceCMYK"),
        writer._add_object(DictionaryObject({
            NameObject("/FunctionType"): NumberObject(2),
            NameObject("/Domain"): ArrayObject([NumberObject(0), NumberObject(1)] * 3),
            NameObject("/C0"): ArrayObject([NumberObject(0)] * 4),
            NameObject("/C1"): ArrayObject([NumberObject(1)] * 4),
            NameObject("/N"): NumberObject(1),
        })),
    ]))

    # CMYK image stored with FlateDecode, with a DeviceGray SMask
    pixels = bytes([255, 0, 0, 0, 0, 255, 0, 0,
                    0, 0, 255, 0, 0, 0, 0, 255])
    image_c = EncodedStreamObject()
    image_c._data = zlib.compress(pixels, 6)
    image_c[NameObject("/Type")] = NameObject("/XObject")
    image_c[NameObject("/Subtype")] = NameObject("/Image")
    image_c[NameObject("/Width")] = NumberObject(2)
    image_c[NameObject("/Height")] = NumberObject(2)
    image_c[NameObject("/ColorSpace")] = NameObject("/DeviceCMYK")
    image_c[NameObject("/BitsPerComponent")] = NumberObject(8)
    image_c[NameObject("/Filter")] = NameObject("/FlateDecode")
    smask = DecodedStreamObject()
    smask.set_data(bytes([0, 255, 0, 255]))
    smask[NameObject("/Type")] = NameObject("/XObject")
    smask[NameObject("/Subtype")] = NameObject("/Image")
    smask[NameObject("/Width")] = NumberObject(2)
    smask[NameObject("/Height")] = NumberObject(2)
    smask[NameObject("/ColorSpace")] = NameObject("/DeviceGray")
    smask[NameObject("/BitsPerComponent")] = NumberObject(8)
    image_c[NameObject("/SMask")] = writer._add_object(smask)
    image_c_ref = writer._add_object(image_c)

    # single ink Separation image: only the Black plate keeps it as it is
    image_k = DecodedStreamObject()
    image_k.set_data(bytes([0, 64, 128, 255]))
    image_k[NameObject("/Type")] = NameObject("/XObject")
    image_k[NameObject("/Subtype")] = NameObject("/Image")
    image_k[NameObject("/Width")] = NumberObject(2)
    image_k[NameObject("/Height")] = NumberObject(2)
    image_k[NameObject("/ColorSpace")] = NameObject("/SepBlack")
    image_k[NameObject("/BitsPerComponent")] = NumberObject(8)
    image_k_ref = writer._add_object(image_k)

    image_mask = DecodedStreamObject()
    mask_pixels = bytes([0b10101010, 0b01010101, 0b11110000, 0b00001111,
                         0, 0, 0, 0])
    image_mask.set_data(mask_pixels)
    image_mask[NameObject("/Type")] = NameObject("/XObject")
    image_mask[NameObject("/Subtype")] = NameObject("/Image")
    image_mask[NameObject("/Width")] = NumberObject(8)
    image_mask[NameObject("/Height")] = NumberObject(8)
    image_mask[NameObject("/ImageMask")] = BooleanObject(True)
    image_mask[NameObject("/BitsPerComponent")] = NumberObject(1)
    image_mask[NameObject("/Decode")] = ArrayObject([NumberObject(0), NumberObject(1)])
    image_mask_ref = writer._add_object(image_mask)

    # coloured tiling pattern with its own resources (no /ColorSpace)
    pattern = DecodedStreamObject()
    pattern.set_data(b"q 0 0.5 0.5 0 k 0 0 5 5 re f Q\n")
    pattern[NameObject("/PatternType")] = NumberObject(1)
    pattern[NameObject("/PaintType")] = NumberObject(1)
    pattern[NameObject("/TilingType")] = NumberObject(1)
    pattern[NameObject("/BBox")] = ArrayObject([NumberObject(0), NumberObject(0),
                                                NumberObject(10), NumberObject(10)])
    pattern[NameObject("/XStep")] = NumberObject(10)
    pattern[NameObject("/YStep")] = NumberObject(10)
    pattern[NameObject("/Resources")] = DictionaryObject({
        NameObject("/ProcSet"): ArrayObject([NameObject("/PDF")]),
    })
    pattern_ref = writer._add_object(pattern)

    def form(content: bytes, resources) -> Any:
        stream = DecodedStreamObject()
        stream.set_data(content)
        stream[NameObject("/Type")] = NameObject("/XObject")
        stream[NameObject("/Subtype")] = NameObject("/Form")
        stream[NameObject("/BBox")] = ArrayObject([NumberObject(0), NumberObject(0),
                                                   NumberObject(3600), NumberObject(1800)])
        stream[NameObject("/Resources")] = resources
        return writer._add_object(stream)

    form_own = form(
        b"q /CS1 cs 0.25 scn 10 10 20 20 re f 0 1 0 0 k 0 0 5 5 re f Q\n",
        DictionaryObject({
            NameObject("/ColorSpace"): DictionaryObject({NameObject("/CS1"): spot}),
        }),
    )
    form_inherit = form(
        b"q 0 0.27 1 0.1 sc 0 0 30 20 re f Q\n",
        DictionaryObject({NameObject("/ProcSet"): ArrayObject([NameObject("/PDF")])}),
    )
    form_image = form(
        b"q 1 0 0 1 0 0 cm /ImC Do Q\n",
        DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/ImC"): image_c_ref}),
        }),
    )

    ocg_final = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"),
        NameObject("/Name"): TextStringObject("FINAL"),
    }))
    ocg_trap = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"),
        NameObject("/Name"): TextStringObject("Trap Layer 1"),
    }))
    ocg_white = writer._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/OCG"),
        NameObject("/Name"): TextStringObject("White Underprint"),
    }))
    writer.root_object[NameObject("/OCProperties")] = DictionaryObject({
        NameObject("/OCGs"): ArrayObject([ocg_final, ocg_trap, ocg_white]),
        NameObject("/D"): DictionaryObject({
            NameObject("/Name"): TextStringObject("Layers"),
            NameObject("/Order"): ArrayObject([ocg_final, ocg_trap, ocg_white]),
            NameObject("/ON"): ArrayObject([ocg_final, ocg_trap]),
            NameObject("/OFF"): ArrayObject([ocg_white]),
        }),
    })

    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/ColorSpace"): DictionaryObject({
            NameObject("/CS1"): spot,
            NameObject("/CS2"): devicen,
            NameObject("/SepBlack"): black_spot,
        }),
        NameObject("/XObject"): DictionaryObject({
            NameObject("/ImC"): image_c_ref,
            NameObject("/ImK"): image_k_ref,
            NameObject("/ImM"): image_mask_ref,
            NameObject("/FmOwn"): form_own,
            NameObject("/FmInherit"): form_inherit,
            NameObject("/FmImage"): form_image,
        }),
        NameObject("/Pattern"): DictionaryObject({NameObject("/Pa1"): pattern_ref}),
        NameObject("/Properties"): DictionaryObject({
            NameObject("/Prop1"): ocg_final,
            NameObject("/Prop2"): ocg_trap,
        }),
        NameObject("/ProcSet"): ArrayObject([
            NameObject("/PDF"), NameObject("/Text"), NameObject("/ImageC"),
        ]),
    })
    page[NameObject("/Group")] = DictionaryObject({
        NameObject("/S"): NameObject("/Transparency"),
        NameObject("/CS"): NameObject("/DeviceCMYK"),
        NameObject("/I"): BooleanObject(False),
        NameObject("/K"): BooleanObject(False),
    })
    page[NameObject("/PieceInfo")] = DictionaryObject({
        NameObject("/Illustrator"): DictionaryObject({
            NameObject("/Private"): TextStringObject("source application data"),
        }),
    })

    stream_1 = DecodedStreamObject()
    stream_1.set_data(
        b"q\n"
        b"/OC /Prop1 BDC\n"
        b"0 1 1 0 k\n"
        b"0 0 30 20 re f\n"
        b"0.2 G\n"
        b"0 0 m 30 0 l S\n"
        b"EMC\n"
        b"/CS1 cs 0.5 scn\n"
        b"35 0 20 20 re f\n"
        b"/CS2 cs 0.3 0.4 0.1 scn\n"
        b"60 0 20 20 re f\n"
        b"1 0 0 rg\n"
        b"85 0 10 20 re f\n"
        b"Q\n"
        b"1 0 1 0 k\n"
    )
    stream_2 = DecodedStreamObject()
    stream_2.set_data(
        b"q\n"
        b"5 45 10 4 re f\n"
        b"0 0.5 0.5 0.2 k\n"
        b"10 25 20 20 re f\n"
        b"q /Pattern cs /Pa1 scn 40 25 20 20 re f Q\n"
        b"/ImC Do\n"
        b"/ImK Do\n"
        b"/ImM Do\n"
        b"/FmOwn Do\n"
        b"0.4 0.1 0.9 0.05 k\n"
        b"/FmInherit Do\n"
        b"/FmImage Do\n"
        b"Q\n"
    )
    page[NameObject("/Contents")] = ArrayObject([
        writer._add_object(stream_1), writer._add_object(stream_2),
    ])
    with path.open("wb") as handle:
        writer.write(handle)


class TestSinglePageSeparation(StationTestBase):
    """Single-page separated output: all inks in one file, like the artist's
    CorelDRAW file that the Ohio GT Vision 3 engraves from."""

    SEPARATIONS = [
        {"cylinder": 1, "color": "P 265", "row": 1},
        {"cylinder": 2, "color": "CYAN", "row": 2},
        {"cylinder": 3, "color": "MAGENTA", "row": 3},
        {"cylinder": 4, "color": "YELLOW", "row": 4},
        {"cylinder": 5, "color": "BLACK", "row": 5},
        {"cylinder": 6, "color": "WHITE", "row": 6},
        {"cylinder": 7, "color": "SP GREEN", "row": 7},
    ]
    INKS = ["PANTONE 265 C", "Cyan", "Magenta", "Yellow", "Black", "WHITE", "SP GREEN"]

    def setUp(self):
        super().setUp()
        self.artwork = self.tmp / "plate-artwork.pdf"
        make_plate_artwork(self.artwork)
        self.artwork_sha = self.artwork.read_bytes()

    # -- helpers -----------------------------------------------------------

    def plate_spec(self, separations=None, **overrides):
        spec = self.job_spec(
            source_filename="plate-artwork.pdf",
            source_size=self.artwork.stat().st_size,
            design_width_mm=100.0,
            design_height_mm=50.0,
            repeats=2.0,
            steps=3.0,
            cylinder_diameter_mm=47.746,
            full_width_mm=210.0,
            material_width_mm=200.0,
            additional_width_mm=10.0,
            circumference_mm=150.0,
            panel_width_mm=200.0,
            panel_height_mm=150.0,
            target_width_mm=100.0,
            target_height_mm=50.0,
            print_on="Polyester",
            separations=list(self.SEPARATIONS if separations is None else separations),
        )
        spec.update(overrides)
        return spec

    def run_single(self, name="out", separations=None, artwork=None, **overrides):
        artwork = artwork or self.artwork
        spec_path = self.tmp / f"{name}.job.json"
        spec_path.write_text(json.dumps(self.plate_spec(separations, **overrides)), encoding="utf-8")
        out = self.tmp / f"{name}.pdf"
        report = self.tmp / f"{name}.report.json"
        proc = run_prepress([
            "--input", str(artwork), "--job-spec", str(spec_path),
            "--output", str(out), "--profiles", str(PROFILES),
            "--report", str(report),
        ])
        data = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
        return proc, out, data

    def assert_run_ok(self, proc, report, label=""):
        """A successful run may have warnings (exit 1) but never errors."""
        self.assertIn(proc.returncode, (0, 1), f"{label}: {proc.stdout} {proc.stderr}")
        self.assertTrue(report["ok"], f"{label}: {report['errors']}")
        self.assertEqual(report["errors"], [], f"{label}: {report['errors']}")

    @staticmethod
    def resolve(value):
        from pypdf.generic import IndirectObject

        while isinstance(value, IndirectObject):
            value = value.get_object()
        return value

    def page_resources(self, page):
        res = self.resolve(page["/Resources"])
        return res

    def find_colour_spaces(self, res):
        """Return dict of cs_name -> space info for all named colour spaces."""
        cs = self.resolve(res["/ColorSpace"]) if res and "/ColorSpace" in res else None
        out = {}
        if cs:
            for key in cs.keys():
                val = cs.raw_get(key)
                try:
                    val = val.get_object()
                except Exception:
                    pass
                out[str(key)] = val
        return out

    @classmethod
    def setUpClass(cls):
        cls.module = load_prepress_module()

    # -- tests -------------------------------------------------------------

    def test_single_page_output_with_all_separations(self):
        """One page in, one page out: all separations stay in a single file."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        self.assertEqual(report["version"], 2)
        pdf = PdfReader(str(out))
        self.assertEqual(len(pdf.pages), 1)
        self.assertEqual(len(report["pages"]), 1)

    def test_colour_spaces_are_preserved_not_split(self):
        """DeviceN and Separation colour spaces are kept as-is, not converted
        to per-plate ForgePlate separations."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        pdf = PdfReader(str(out))
        page = pdf.pages[0]
        res = self.page_resources(page)
        css = self.find_colour_spaces(res)

        # DeviceN groups are preserved
        devicen = [k for k, v in css.items() if "/DeviceN" in str(v)]
        self.assertGreaterEqual(len(devicen), 1, f"no DeviceN colour spaces found: {list(css.keys())}")

        # Separation spaces are preserved
        separations = [k for k, v in css.items() if "/Separation" in str(v)]
        self.assertGreaterEqual(len(separations), 1, f"no Separation colour spaces found: {list(css.keys())}")

        # No ForgePlate colour space should exist (we don't split per plate)
        forgeplate = [k for k, v in css.items() if "ForgePlate" in str(k)]
        self.assertEqual(len(forgeplate), 0, f"ForgePlate should not be in single-page output: {forgeplate}")

    def test_artwork_report_has_plate_mapping(self):
        """The report's artwork block lists the plate mapping (cylinder -> ink)."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        artwork = report["artwork"]
        self.assertIn("plates", artwork)
        plates = artwork["plates"]
        self.assertEqual(len(plates), 7)
        for i, plate in enumerate(plates):
            self.assertEqual(plate["cylinder"], i + 1)
            self.assertEqual(plate["order_color"], self.SEPARATIONS[i]["color"])
            self.assertEqual(plate["artwork_ink"], self.INKS[i])
            self.assertEqual(plate["row"], self.SEPARATIONS[i]["row"])

    def test_artwork_report_lists_all_inks(self):
        """artwork_inks lists every ink found in the source artwork."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        artwork = report["artwork"]
        inks = artwork["artwork_inks"]
        for ink in self.INKS:
            self.assertIn(ink, inks, f"{ink} not in artwork_inks: {inks}")

    def test_unassigned_artwork_inks_reported(self):
        """Artwork inks that no cylinder prints are listed as unassigned."""
        # Only map 6 of the 7 inks, leaving SP GREEN unassigned
        separations = [s for s in self.SEPARATIONS if s["color"] != "SP GREEN"]
        proc, out, report = self.run_single(separations=separations)
        self.assert_run_ok(proc, report)
        artwork = report["artwork"]
        self.assertIn("SP GREEN", artwork["unassigned_artwork_inks"])

    def test_missing_ordered_ink_warns(self):
        """An ordered colour that matches no artwork ink produces a clear error."""
        proc, out, report = self.run_single(
            separations=[{"cylinder": 1, "color": "P 3272", "row": 1}])
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertFalse(out.exists())
        self.assertFalse(report["ok"])
        message = " ".join(report["errors"])
        self.assertIn("P 3272", message)
        self.assertIn("ink_map", message)
        self.assertNotIn("Kre", message)

    def test_boxes_are_set_correctly(self):
        """TrimBox, BleedBox and MediaBox follow the spec (safety + bleed).
        Polyester maps to film substrate, so bleed_mm = 5.0 from the override."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        pdf = PdfReader(str(out))
        page = pdf.pages[0]
        mm_pt = 72.0 / 25.4

        trim = [round(float(x) / mm_pt, 2) for x in page.trimbox]
        bleed = [round(float(x) / mm_pt, 2) for x in page.bleedbox]
        media = [round(float(x) / mm_pt, 2) for x in page.mediabox]

        # trim = safety(3) + bleed(5) to target(100x50) + bleed(5) + safety(3)
        self.assertAlmostEqual(trim[2] - trim[0], 100.0, places=1, msg=f"trim width: {trim}")
        self.assertAlmostEqual(trim[3] - trim[1], 50.0, places=1, msg=f"trim height: {trim}")
        self.assertAlmostEqual(trim[0], 8.0, places=1, msg=f"trim left: {trim}")
        self.assertAlmostEqual(trim[1], 8.0, places=1, msg=f"trim bottom: {trim}")

        # bleed extends bleed_mm(5) beyond trim, starting at safety(3)
        self.assertAlmostEqual(bleed[0], 3.0, places=1, msg=f"bleed left: {bleed}")
        self.assertAlmostEqual(bleed[2] - bleed[0], 110.0, places=1, msg=f"bleed width: {bleed}")

        # media extends safety(3) beyond bleed
        self.assertAlmostEqual(media[0], 0.0, places=1, msg=f"media left: {media}")
        self.assertAlmostEqual(media[2] - media[0], 116.0, places=1, msg=f"media width: {media}")

    def test_output_intent_embedded(self):
        """The output carries the PDF/X-4 output intent with embedded ICC."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        self.assertTrue(report["output_intent"].get("embedded"))
        pdf = PdfReader(str(out))
        intents = pdf.root_object.get("/OutputIntents")
        self.assertIsNotNone(intents)
        intent = intents[0].get_object()
        self.assertEqual(str(intent.get("/S")), "/GTS_PDFX")
        self.assertEqual(str(intent.get("/OutputConditionIdentifier")), "PSO Coated v3 (FOGRA51)")

    def test_ocg_layers_preserved(self):
        """Optional content groups (layers) are kept in the output."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        artwork = report["artwork"]
        self.assertIn("FINAL", artwork["ocg_layers"])
        self.assertIn("Trap Layer 1", artwork["ocg_layers"])
        self.assertIn("White Underprint", artwork["ocg_layers"])

    def test_forms_and_images_preserved(self):
        """Forms and images are kept as-is, not rewritten per plate."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        pdf = PdfReader(str(out))
        page = pdf.pages[0]
        res = self.page_resources(page)
        xo = self.resolve(res["/XObject"])
        # forms should still be there
        form_names = [k for k in xo.keys() if str(k).startswith("/Fm")]
        self.assertGreaterEqual(len(form_names), 3, f"forms missing: {list(xo.keys())}")

    def test_source_file_unchanged(self):
        """The source artwork is never modified."""
        proc, out, report = self.run_single()
        self.assert_run_ok(proc, report)
        self.assertEqual(self.artwork.read_bytes(), self.artwork_sha)

    def test_deterministic_output(self):
        """Same input always gives the same output bytes."""
        first_proc, first, _ = self.run_single("first")
        second_proc, second, _ = self.run_single("second")
        self.assert_run_ok(first_proc, {"ok": True, "errors": []}, "first")
        self.assert_run_ok(second_proc, {"ok": True, "errors": []}, "second")
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_output_cannot_be_source(self):
        """Refusing to write when output path is the source artwork."""
        same = self.tmp / "same.pdf"
        same.write_bytes(self.artwork_sha)
        proc, out, report = self.run_single("same", artwork=same)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(report["ok"])
        self.assertIn("same as the source", " ".join(report["errors"]))
        self.assertEqual(same.read_bytes(), self.artwork_sha)

    def test_no_cylinder_number_is_refused(self):
        """A colour row without a cylinder number fails before writing."""
        proc, out, report = self.run_single(
            separations=[{"cylinder": None, "color": "CYAN", "row": 1}])
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(out.exists())
        self.assertIn("no cylinder number", " ".join(report["errors"]))

    def test_duplicate_cylinder_is_refused(self):
        """Two colour rows with the same cylinder number fail."""
        proc, out, report = self.run_single(
            separations=[
                {"cylinder": 1, "color": "CYAN", "row": 1},
                {"cylinder": 1, "color": "MAGENTA", "row": 2},
            ])
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(out.exists())
        self.assertIn("two colour rows use cylinder 1", " ".join(report["errors"]))

    def test_ink_matching_normalises_names(self):
        """Order colours are matched to artwork inks case/punctuation-insensitive."""
        module = self.module
        ink_names = {
            "pantone265c": "PANTONE 265 C",
            "pantoneorange021c": "PANTONE Orange 021 C",
            "spgreen": "SP GREEN",
            "cyan": "Cyan",
            "black": "Black",
            "krered": "Kre Red",
            "dimensionsandtext": "Dimensions and text",
        }
        # Exact matches
        self.assertEqual(module._match_order_color("P 265", ink_names, {}), "pantone265c")
        self.assertEqual(module._match_order_color("SP GREEN", ink_names, {}), "spgreen")
        self.assertEqual(module._match_order_color("CYAN", ink_names, {}), "cyan")
        # Approval ink Kre Red is never matched
        with self.assertRaises(module._PlateError) as ctx:
            module._match_order_color("Kre Red", ink_names, {})
        message = str(ctx.exception)
        self.assertIn("does not match any ink", message)
        self.assertIn("ink_map", message)
        offered = message.split("artwork inks:", 1)[1].split(");", 1)[0]
        self.assertNotIn("Kre Red", offered)
        self.assertNotIn("Dimensions and text", offered)


class TestStationScript(StationTestBase):
    def test_run_writes_the_result_and_the_done_marker(self):
        self.write_spec()
        result = self.run_station()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out_dir = self.outbox / "process"
        produced = out_dir / f"{self.pass_id}__artwork_processed.pdf"
        self.assertTrue(produced.is_file())
        self.assertTrue((out_dir / f"{self.pass_id}.done").is_file())
        self.assertTrue((out_dir / f"{self.pass_id}.report.json").is_file())
        self.assertFalse((out_dir / f"{self.pass_id}.error").exists())
        # the result is also visible in the engine output folder
        self.assertTrue((self.ae_out / produced.name).is_file())

    def test_second_run_with_the_same_content_is_accepted(self):
        self.write_spec()
        self.run_station()
        result = self.run_station()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.outbox / "process" / f"{self.pass_id}.error").exists())

    def test_a_different_file_is_never_overwritten(self):
        self.write_spec()
        target = self.outbox / "process" / f"{self.pass_id}__artwork_processed.pdf"
        target.write_bytes(b"someone else's file")
        result = self.run_station()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(target.read_bytes(), b"someone else's file")
        error = self.outbox / "process" / f"{self.pass_id}.error"
        self.assertTrue(error.is_file())
        self.assertIn("different file", error.read_text(encoding="utf-8"))

    def test_cdr_without_a_converter_is_refused_with_a_reason(self):
        cdr = self.inbox / "process" / f"{self.pass_id}__drawing.cdr"
        shutil.copy2(self.staged, cdr)
        self.write_spec()
        result = self.run_station([cdr])
        self.assertEqual(result.returncode, 2)
        error = self.outbox / "process" / f"{self.pass_id}.error"
        self.assertTrue(error.is_file())
        self.assertIn("CDR", error.read_text(encoding="utf-8"))

    def test_a_file_outside_the_inbox_is_refused(self):
        self.write_spec()
        outsider = self.tmp / f"{self.pass_id}__artwork.pdf"
        shutil.copy2(self.staged, outsider)
        result = self.run_station([outsider])
        self.assertEqual(result.returncode, 2)
        error = self.outbox / "process" / f"{self.pass_id}.error"
        self.assertTrue(error.is_file())
        self.assertIn("not in the configured inbox", error.read_text(encoding="utf-8"))

    def test_a_file_without_a_pass_prefix_is_refused(self):
        self.write_spec()
        plain = self.inbox / "process" / "artwork.pdf"
        shutil.copy2(self.staged, plain)
        result = self.run_station([plain])
        self.assertEqual(result.returncode, 2)
        # the failure is attributed to the only pass in the folder and logged
        error = self.outbox / "process" / f"{self.pass_id}.error"
        self.assertTrue(error.is_file())
        self.assertIn("Forge Pass id", error.read_text(encoding="utf-8"))
        log = self.tmp / "log" / "forge-events.jsonl"
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]
        self.assertTrue(any(e["event"] == "pass-failed" for e in events))

    def test_the_run_is_logged(self):
        self.write_spec()
        self.run_station()
        log = self.tmp / "log" / "forge-events.jsonl"
        self.assertTrue(log.is_file())
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]
        names = [e["event"] for e in events]
        self.assertIn("run-start", names)
        self.assertIn("pass-done", names)
        self.assertIn("run-end", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
