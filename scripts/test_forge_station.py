#!/usr/bin/env python3
"""Offline tests for the Forge station (prepress core + Run Script wrapper).

No ERP, no NAS, no workflow engine: a temp staging folder, a small generated
PDF and the real station files.

Run:  python scripts/test_forge_station.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
                         height_mm: float = 178.5, bleed_mm: float = 2.0) -> None:
    """A one page PDF whose media box is larger than its trim box."""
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
        self.assertAlmostEqual(float(box.bleedbox.width) / MM_TO_PT, 176.0, places=2)
        self.assertAlmostEqual(float(box.mediabox.width) / MM_TO_PT, 186.0, places=2)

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
