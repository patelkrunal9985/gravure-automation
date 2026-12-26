#!/usr/bin/env python3
"""Offline tests for the Forge Separation action.

Covers the PDF colour-space checker (inventory + validation), the Separation
workflow/action-list builders, the separation station script and the ERPNext
action-row planner.  No ERP, NAS or workflow engine is touched.

Run:  python scripts/test_forge_separation.py
"""

from __future__ import annotations

import gc
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
STATION = ROOT / "station"
AE = ROOT / "ae"
for folder in (SCRIPTS, STATION, AE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import add_forge_separation_action as action_row  # noqa: E402
import build_separation_action_list as eal_builder  # noqa: E402
import build_separation_workflow as wf_builder  # noqa: E402
import bg_ticket  # noqa: E402
import forge_separation_check as check  # noqa: E402
from forge_separation_split import split_separation  # noqa: E402
from build_forge_workflow import build_ticket  # noqa: E402

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
PYTHON = sys.executable
PROFILES = STATION / "profiles.json"
PASS_ID = "FP-2026-0009001"

ORDER_ROWS = [
    {"cylinder": 1, "color": "BLACK", "row": 1},
    {"cylinder": 2, "color": "P ORANGE 021", "row": 2},
    {"cylinder": 3, "color": "SP GREEN", "row": 3},
    {"cylinder": 4, "color": "P 265", "row": 4},
    {"cylinder": 5, "color": "CYAN", "row": 5},
    {"cylinder": 6, "color": "MAGENTA", "row": 6},
    {"cylinder": 7, "color": "YELLOW", "row": 7},
    {"cylinder": 8, "color": "WHITE", "row": 8},
]


def _tint() -> DictionaryObject:
    return DictionaryObject({
        NameObject("/FunctionType"): NumberObject(2),
        NameObject("/Domain"): ArrayObject([NumberObject(0), NumberObject(1)]),
        NameObject("/C0"): ArrayObject([NumberObject(0)] * 4),
        NameObject("/C1"): ArrayObject([NumberObject(1)] * 4),
        NameObject("/N"): NumberObject(1),
    })


def _separation(name: str) -> ArrayObject:
    return ArrayObject([
        NameObject("/Separation"), NameObject("/" + name),
        NameObject("/DeviceCMYK"), _tint(),
    ])


def _devicen(names: list[str]) -> ArrayObject:
    return ArrayObject([
        NameObject("/DeviceN"),
        ArrayObject([NameObject("/" + name) for name in names]),
        NameObject("/DeviceCMYK"), _tint(),
    ])


def make_separation_pdf(path: Path, *, extra_content: bytes = b"",
                        added_sets: bool = False, omit: str = "",
                        forgeplate: bool = False, pages: int = 1) -> None:
    """A small one-page (or multi-page) PDF with DeviceN / Separation spaces."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=300, height=300)

    spaces = {
        "/CSProc": _devicen(["Cyan", "Magenta", "Yellow", "Black"]),
        "/CSMain": _devicen([
            "Black", "Cyan", "Magenta", "Yellow", "PANTONE Orange 021 C",
            "PANTONE 265 C", "Dimensions and text", "WHITE", "SP GREEN",
        ]),
        "/CSWhite": _devicen(["Black", "WHITE"]),
        "/CSKre": _devicen(["Kre Red", "Kre Yellow"]),
        "/CSOrange": _separation("PANTONE Orange 021 C"),
        "/CS265": _separation("PANTONE 265 C"),
        "/CSGreen": _separation("SP GREEN"),
    }
    if added_sets:
        spaces["/CSNone"] = _devicen(["None", "None", "None", "Black"])
    if forgeplate:
        spaces["/CSPlate"] = _separation("ForgePlate")
    if omit and omit in spaces:
        del spaces[omit]

    form = DecodedStreamObject()
    form.set_data(b"q 1 0 0 1 0 0 cm Q\n")
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = ArrayObject([
        NumberObject(0), NumberObject(0), NumberObject(100), NumberObject(100)])
    form[NameObject("/Resources")] = DictionaryObject({
        NameObject("/ColorSpace"): DictionaryObject({
            NameObject("/CSForm"): _separation("WHITE"),
        }),
    })

    image = DecodedStreamObject()
    image.set_data(b"\x00" * 16)
    image[NameObject("/Type")] = NameObject("/XObject")
    image[NameObject("/Subtype")] = NameObject("/Image")
    image[NameObject("/Width")] = NumberObject(2)
    image[NameObject("/Height")] = NumberObject(2)
    image[NameObject("/BitsPerComponent")] = NumberObject(8)
    image[NameObject("/ColorSpace")] = NameObject("/CSMain")

    content = DecodedStreamObject()
    content.set_data(
        b"q /CSOrange cs 0.2 scn 0 0 10 10 re f /Fm1 Do /Im1 Do Q\n" + extra_content)

    for index, page in enumerate(writer.pages):
        page[NameObject("/Contents")] = ArrayObject([writer._add_object(content)])
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/ColorSpace"): DictionaryObject(
                {NameObject(k): v for k, v in spaces.items()}),
            NameObject("/XObject"): DictionaryObject({
                NameObject("/Fm1"): writer._add_object(form),
                NameObject("/Im1"): writer._add_object(image),
            }),
        })
        if index > 0:
            # second page gets its own resources so the page scan still works
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/ColorSpace"): DictionaryObject({
                    NameObject("/CSExtra"): _devicen(["Black"]),
                }),
            })

    with path.open("wb") as handle:
        writer.write(handle)

def make_split_source(path: Path, *, extra_content: bytes = b"") -> None:
    """A single-page composite with DeviceN / Separation spaces (splitter input).

    Mirrors ``make_separation_pdf`` but emits exactly one page so it is a valid
    input to ``forge_separation_split.split_separation``. CSMain carries all
    eight ORDER_ROWS inks as DeviceN components; each spot ink also has a named
    Separation space. Content references a form and an image so the splitter must
    rename both the XObject resources and the ``Do`` operators consistently.
    """
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)

    spaces = {
        "/CSProc": _devicen(["Cyan", "Magenta", "Yellow", "Black"]),
        "/CSMain": _devicen([
            "Black", "Cyan", "Magenta", "Yellow", "PANTONE Orange 021 C",
            "PANTONE 265 C", "Dimensions and text", "WHITE", "SP GREEN",
        ]),
        "/CSOrange": _separation("PANTONE Orange 021 C"),
        "/CS265": _separation("PANTONE 265 C"),
        "/CSGreen": _separation("SP GREEN"),
        "/CSWhite": _separation("WHITE"),
    }

    form = DecodedStreamObject()
    form.set_data(b"q 1 0 0 1 0 0 cm Q\n" + extra_content)
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = ArrayObject([
        NumberObject(0), NumberObject(0), NumberObject(100), NumberObject(100)])
    form[NameObject("/Resources")] = DictionaryObject({
        NameObject("/ColorSpace"): DictionaryObject({
            NameObject("/CSForm"): _separation("WHITE"),
        }),
    })

    image = DecodedStreamObject()
    image.set_data(b"\x00" * 16)
    image[NameObject("/Type")] = NameObject("/XObject")
    image[NameObject("/Subtype")] = NameObject("/Image")
    image[NameObject("/Width")] = NumberObject(2)
    image[NameObject("/Height")] = NumberObject(2)
    image[NameObject("/BitsPerComponent")] = NumberObject(8)
    image[NameObject("/ColorSpace")] = NameObject("/CSMain")

    content = DecodedStreamObject()
    content.set_data(
        b"q /CSOrange cs 0.2 scn 0 0 10 10 re f /Fm1 Do /Im1 Do Q\n" + extra_content)

    page = writer.pages[0]
    page[NameObject("/Contents")] = ArrayObject([writer._add_object(content)])
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/ColorSpace"): DictionaryObject(
            {NameObject(k): v for k, v in spaces.items()}),
        NameObject("/XObject"): DictionaryObject({
            NameObject("/Fm1"): writer._add_object(form),
            NameObject("/Im1"): writer._add_object(image),
        }),
    })

    with path.open("wb") as handle:
        writer.write(handle)


def make_multi_page_output(source_pdf: Path, target: Path, *,
                           page_count: int | None = None,
                           blank_pages: bool = False) -> None:
    """Write a separated output: page 1 composite plus one page per ink."""
    count = page_count if page_count is not None else 1 + len(ORDER_ROWS)
    reader = PdfReader(source_pdf)
    writer = PdfWriter()
    for index in range(count):
        if index == 0 or not blank_pages:
            writer.add_page(reader.pages[0])
        else:
            writer.add_blank_page(width=300, height=300)
    with target.open("wb") as handle:
        writer.write(handle)


class SeparationTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-sep-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.source = self.tmp / "source.pdf"
        self.transformed = self.tmp / "transformed-single.pdf"
        self.output = self.tmp / "transformed.pdf"
        make_separation_pdf(self.source)
        make_separation_pdf(self.transformed, extra_content=b"% transformed\n",
                            added_sets=True)
        make_multi_page_output(self.transformed, self.output)
        self.source_inventory = check.build_inventory(self.source)
        self.inventory_path = self.tmp / "source.json"
        self.inventory_path.write_text(
            json.dumps(self.source_inventory, indent=2), encoding="utf-8")
        self.spec_path = self.tmp / "spec.json"
        self.write_spec()

    def write_spec(self, **overrides):
        spec = {
            "pass_id": PASS_ID,
            "action_code": "separation",
            "action_label": "Separation",
            "output_suffix": "_separation",
            "result_state": "Converted",
            "job": "KG2627070043",
            "customer": "TEST CUSTOMER",
            "sales_order": "KG2627070043",
            "source_filename": "artwork.pdf",
            "source_sha256": self.source_inventory["source_sha256"],
            "source_size": self.source_inventory["source_size"],
            "separations": [dict(row) for row in ORDER_ROWS],
            "generated_on": "2026-12-23 00:00:00",
        }
        spec.update(overrides)
        self.spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
        return spec

    def run_check(self, *, input_path: Path | None = None,
                  output_name: str = f"{PASS_ID}__artwork_separation.pdf",
                  inventory: Path | None = None,
                  spec: Path | None = None, report: Path | None = None):
        return check.check_pdf(
            input_path=input_path or self.output,
            inventory_path=inventory or self.inventory_path,
            job_spec_path=spec or self.spec_path,
            profiles_path=PROFILES,
            report_path=report or (self.tmp / "report.json"),
            pass_id=PASS_ID,
            output_name=output_name,
        )


class TestSeparationChecker(SeparationTestBase):
    def test_inventory_records_the_source_spaces(self):
        inv = self.source_inventory
        self.assertTrue(inv["ok"], inv.get("error"))
        self.assertEqual(inv["pages"], 1)
        self.assertEqual(inv["forgeplate_resources"], 0)
        self.assertIn("PANTONE Orange 021 C", inv["separations"])
        self.assertIn("PANTONE 265 C", inv["separations"])
        self.assertIn("SP GREEN", inv["separations"])
        self.assertIn("WHITE", inv["separations"])
        flat = {name for nameset in inv["device_n_sets"] for name in nameset}
        self.assertIn("Dimensions and text", flat)
        self.assertIn("Kre Red", flat)
        self.assertNotIn("ForgePlate", flat)

    def test_the_transformed_output_passes_with_all_source_spaces(self):
        report = self.run_check()
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["result"]["pages"], 1 + len(ORDER_ROWS))
        self.assertEqual(report["source"]["sha256"], self.source_inventory["source_sha256"])
        self.assertNotEqual(report["output_sha256"], report["source"]["sha256"])
        self.assertTrue(report["preserved"]["separations"])
        self.assertTrue(report["preserved"]["device_n_sets"])
        self.assertEqual(report["result"]["forgeplate_resources"], 0)
        self.assertEqual(len(report["expected_inks"]), 8)
        inks = {row["color"]: row["ink"] for row in report["expected_inks"]}
        self.assertEqual(inks["P ORANGE 021"], "PANTONE Orange 021 C")
        self.assertEqual(inks["P 265"], "PANTONE 265 C")
        self.assertEqual(inks["SP GREEN"], "SP GREEN")
        for name in ("Kre Red", "Kre Yellow", "Dimensions and text", "None"):
            self.assertIn(name, report["non_printing_spaces"])
        self.assertNotIn("Kre Red", report["output_printing_inks"])
        self.assertNotIn("Dimensions and text", report["output_printing_inks"])
        self.assertTrue((self.tmp / "report.json").is_file())

    def test_the_checker_never_accepts_a_byte_identical_copy(self):
        report = self.run_check(input_path=self.source)
        self.assertFalse(report["ok"])
        self.assertTrue(any("identical to the source" in e for e in report["errors"]))

    def test_a_missing_source_separation_space_fails(self):
        single = self.tmp / "missing-sep-single.pdf"
        make_separation_pdf(single, extra_content=b"% changed\n", omit="/CSGreen")
        bad = self.tmp / "missing-sep.pdf"
        make_multi_page_output(single, bad)
        report = self.run_check(input_path=bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("Separation colour space is missing" in e
                            for e in report["errors"]), report["errors"])

    def test_a_missing_source_devicen_set_fails(self):
        single = self.tmp / "missing-set-single.pdf"
        make_separation_pdf(single, extra_content=b"% changed\n", omit="/CSMain")
        bad = self.tmp / "missing-set.pdf"
        make_multi_page_output(single, bad)
        report = self.run_check(input_path=bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("DeviceN colour space is missing" in e
                            for e in report["errors"]), report["errors"])

    def test_forgeplate_is_rejected(self):
        single = self.tmp / "plate-single.pdf"
        make_separation_pdf(single, extra_content=b"% changed\n", forgeplate=True)
        bad = self.tmp / "plate.pdf"
        make_multi_page_output(single, bad)
        report = self.run_check(input_path=bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("/ForgePlate" in e for e in report["errors"]),
                        report["errors"])

    def test_wrong_page_count_is_rejected(self):
        bad = self.tmp / "two-pages.pdf"
        make_multi_page_output(self.transformed, bad, page_count=2)
        report = self.run_check(input_path=bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("one full-colour composite page plus one page per colour row" in e
                            for e in report["errors"]), report["errors"])

    def test_a_page_missing_its_ink_is_rejected(self):
        bad = self.tmp / "missing-ink-page.pdf"
        make_multi_page_output(self.transformed, bad, blank_pages=True)
        report = self.run_check(input_path=bad)
        self.assertFalse(report["ok"])
        self.assertTrue(any("does not carry its ink" in e for e in report["errors"]),
                        report["errors"])

    def test_a_missing_order_ink_fails_with_an_ink_map_message(self):
        rows = [dict(row) for row in ORDER_ROWS]
        rows.append({"cylinder": 9, "color": "P 999", "row": 9})
        self.write_spec(separations=rows)
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertTrue(any("P 999" in e and "ink_map" in e
                            for e in report["errors"]), report["errors"])

    def test_a_non_printing_space_is_never_accepted_as_an_ink(self):
        for color in ("Kre Red", "Dimensions and text"):
            with self.subTest(color=color):
                rows = [dict(row) for row in ORDER_ROWS]
                rows.append({"cylinder": 9, "color": color, "row": 9})
                self.write_spec(separations=rows)
                report = self.run_check()
                self.assertFalse(report["ok"])
                self.assertTrue(any(color in e for e in report["errors"]),
                                report["errors"])

    def test_an_ink_map_pointing_to_a_non_printing_space_is_refused(self):
        ink_names = {"pantoneorange021c": "PANTONE Orange 021 C", "black": "Black"}
        with self.assertRaises(ValueError) as caught:
            check.match_order_colour("MY ORDER COLOUR", ink_names,
                                     {"myordercolour": "Kre Red"})
        self.assertIn("never a printing ink", str(caught.exception))

    def test_ink_matching_uses_ink_map_then_pantone_number(self):
        ink_names = {"pantoneorange021c": "PANTONE Orange 021 C",
                     "pantone265c": "PANTONE 265 C", "spgreen": "SP GREEN"}
        self.assertEqual(
            check.match_order_colour("P ORANGE 021", ink_names, {}),
            ("pantoneorange021c", "PANTONE Orange 021 C"))
        self.assertEqual(
            check.match_order_colour("SP GREEN", ink_names, {}),
            ("spgreen", "SP GREEN"))
        with self.assertRaises(ValueError) as caught:
            check.match_order_colour(
                "P ORANGE 021", ink_names,
                {"porange021": "PANTONE 999 C"})
        self.assertIn("no such printing ink", str(caught.exception))

    def test_output_name_and_action_are_validated(self):
        report = self.run_check(output_name=f"{PASS_ID}__artwork_processed.pdf")
        self.assertFalse(report["ok"])
        self.assertTrue(any("output name" in e for e in report["errors"]))

        self.write_spec(action_code="process")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertTrue(any("separation" in e for e in report["errors"]))

        self.write_spec(output_suffix="_processed")
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertTrue(any("output suffix" in e for e in report["errors"]))

    def test_source_hash_mismatch_is_rejected(self):
        self.write_spec(source_sha256="0" * 64)
        report = self.run_check()
        self.assertFalse(report["ok"])
        self.assertTrue(any("SHA-256" in e for e in report["errors"]),
                        report["errors"])

    def test_non_pdf_inventory_is_an_error_payload(self):
        not_pdf = self.tmp / "note.pdf"
        not_pdf.write_bytes(b"not a pdf at all")
        payload = check.build_inventory(not_pdf)
        self.assertFalse(payload["ok"])
        self.assertIn("not a PDF", payload["error"])

    def test_analysis_does_not_load_large_stream_payloads(self):
        big = self.tmp / "big-image.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        image = DecodedStreamObject()
        image.set_data(b"\x00" * (8 * 1024 * 1024))
        image[NameObject("/Type")] = NameObject("/XObject")
        image[NameObject("/Subtype")] = NameObject("/Image")
        image[NameObject("/Width")] = NumberObject(2048)
        image[NameObject("/Height")] = NumberObject(1024)
        image[NameObject("/BitsPerComponent")] = NumberObject(8)
        image[NameObject("/ColorSpace")] = _devicen(["Black", "WHITE"])
        page = writer.pages[0]
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({
                NameObject("/ImBig"): writer._add_object(image),
            }),
        })
        with big.open("wb") as handle:
            writer.write(handle)
        del writer, image, page
        gc.collect()

        tracemalloc.start()
        try:
            spaces = check.analyze_pdf(big)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(spaces.pages, 1)
        self.assertIn(["Black", "WHITE"], spaces.device_n_sets)
        # Reading the 8 MB stream would push the peak above the stream size.
        self.assertLess(peak, 2 * 1024 * 1024)

    def test_cli_inventory_and_check(self):
        result = subprocess.run(
            [PYTHON, str(STATION / "forge_separation_check.py"), "inventory",
             "--pdf", str(self.source)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["source_sha256"], self.source_inventory["source_sha256"])

        report_path = self.tmp / "cli-report.json"
        result = subprocess.run(
            [PYTHON, str(STATION / "forge_separation_check.py"), "check",
             "--input", str(self.output),
             "--inventory", str(self.inventory_path),
             "--job-spec", str(self.spec_path),
             "--profiles", str(PROFILES),
             "--report", str(report_path),
             "--pass-id", PASS_ID,
             "--output-name", f"{PASS_ID}__artwork_separation.pdf"],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("separation validation ok", result.stdout)
        self.assertTrue(json.loads(report_path.read_text(encoding="utf-8"))["ok"])

        result = subprocess.run(
            [PYTHON, str(STATION / "forge_separation_check.py"), "check",
             "--input", str(self.source),
             "--inventory", str(self.inventory_path),
             "--job-spec", str(self.spec_path),
             "--profiles", str(PROFILES),
             "--report", str(report_path),
             "--pass-id", PASS_ID,
             "--output-name", f"{PASS_ID}__artwork_separation.pdf"],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("identical to the source", result.stdout)
        self.assertEqual(result.stderr, "")


class TestSeparationSplit(unittest.TestCase):
    """Regression tests for forge_separation_split.split_separation.

    Covers the Adobe-critical correctness requirements: page 1 is the verbatim
    composite, every ink page renames its XObject resources consistently with
    the ``Do`` operators that reference them (no "XObject not found" errors),
    and no DeviceN component degenerates to ``/None``.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-sep-split-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.source = self.tmp / "source.pdf"
        self.output = self.tmp / "output.pdf"
        self.report = self.tmp / "report.json"
        self.spec_path = self.tmp / "spec.json"
        make_split_source(self.source)
        self._write_spec()
        profiles = json.loads(PROFILES.read_text(encoding="utf-8"))
        self.result = split_separation(
            self.source, self.output, self._spec, profiles,
            report_path=self.report)
        self.pdf = PdfReader(self.output)

    def _write_spec(self, **overrides):
        spec = {
            "pass_id": PASS_ID,
            "action_code": "separation",
            "action_label": "Separation",
            "output_suffix": "_separation",
            "result_state": "Converted",
            "job": "KG2627060203",
            "customer": "SHELL GRAPHICS Pvt. Ltd.",
            "sales_order": "KG2627060203",
            "source_filename": "artwork.pdf",
            "source_sha256": check.stream_sha256(self.source),
            "source_size": self.source.stat().st_size,
            "separations": [dict(row) for row in ORDER_ROWS],
            "generated_on": "2026-12-26 00:00:00",
        }
        spec.update(overrides)
        self._spec = spec
        self.spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
        return spec

    def test_split_produces_one_page_per_ink_plus_composite(self):
        self.assertTrue(self.result.ok, self.result.errors)
        self.assertEqual(self.result.pages, 1 + len(ORDER_ROWS))
        self.assertEqual(len(self.pdf.pages), 1 + len(ORDER_ROWS))
        self.assertEqual(len(self.result.ink_pages), len(ORDER_ROWS))

    def test_page1_is_the_verbatim_composite(self):
        src = PdfReader(self.source)
        src_cs = src.pages[0]["/Resources"]["/ColorSpace"]
        out_cs = self.pdf.pages[0]["/Resources"]["/ColorSpace"]
        # page 1 keeps the source's colour spaces unchanged
        self.assertEqual(len(out_cs), len(src_cs))
        self.assertEqual(set(str(k) for k in out_cs.keys()),
                         set(str(k) for k in src_cs.keys()))
        # page 1 keeps the same XObject count as the source
        self.assertEqual(len(self.pdf.pages[0]["/Resources"]["/XObject"]),
                         len(src.pages[0]["/Resources"]["/XObject"]))

    def test_ink_page_do_names_all_resolve(self):
        # Regression: every ``Do`` on an ink page must name an XObject that
        # exists in that page's resources. The Adobe "X322_black not found"
        # error came from renaming ``Do`` names without renaming the resource.
        import re as _re
        for page in self.pdf.pages[1:]:
            data = b"".join(s.get_data() for s in page["/Contents"])
            do = set(m.decode() for m in _re.findall(
                rb"/([^\s/<>\[\]()]+)\s+Do\b", data))
            xo = set(str(k).lstrip("/") for k in page["/Resources"]["/XObject"].keys())
            missing = sorted(do - xo)
            self.assertFalse(missing,
                             f"ink page has Do references with no XObject: {missing[:5]}")

    def test_no_devicen_component_is_none(self):
        # No colour space may degrade a DeviceN component to /None.
        for page in self.pdf.pages:
            csd = page["/Resources"].get("/ColorSpace")
            if not csd:
                continue
            for v in csd.values():
                if isinstance(v, ArrayObject) and str(v[0]) == "/DeviceN":
                    comps = [str(c) for c in v[1]]
                    self.assertNotIn("/None", comps,
                                     f"DeviceN space has a None component: {comps}")

    def test_ink_pages_match_spec_in_cylinder_order(self):
        keys = [row["ink_key"] for row in self.result.ink_pages]
        expected = ["black", "pantoneorange021c", "spgreen", "pantone265c",
                    "cyan", "magenta", "yellow", "white"]
        self.assertEqual(keys, expected)

    def test_split_rejects_multipage_source(self):
        multi = self.tmp / "multi.pdf"
        writer = PdfWriter()
        writer.add_page(PdfReader(self.source).pages[0])
        writer.add_blank_page(width=300, height=300)
        with multi.open("wb") as fh:
            writer.write(fh)
        result = split_separation(
            multi, self.tmp / "out.pdf", self._spec,
            json.loads(PROFILES.read_text(encoding="utf-8")))
        self.assertFalse(result.ok)
        self.assertTrue(any("single-page" in e for e in result.errors),
                        result.errors)

    def test_split_unknown_ink_fails(self):
        rows = [dict(row) for row in ORDER_ROWS]
        rows.append({"cylinder": 9, "color": "P 999", "row": 9})
        self._write_spec(separations=rows)
        profiles = json.loads(PROFILES.read_text(encoding="utf-8"))
        result = split_separation(
            self.source, self.tmp / "out.pdf", self._spec, profiles)
        self.assertFalse(result.ok)
        self.assertTrue(any("P 999" in e and "ink_map" in e for e in result.errors),
                        result.errors)


class TestSeparationBuilders(unittest.TestCase):
    def test_action_list_keeps_overprint_behaviour(self):
        data = eal_builder.build_eal()
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertIn(b"/0 1/100000 4339/100001 1", data)
        self.assertIn(b"/100000 1215/100001 4", data)
        self.assertIn(b"/Name(Forge Separation)", data)
        minimal = eal_builder.build_eal(keep_overprint=0)
        self.assertIn(b"/0 0/100000 4339", minimal)
        self.assertNotEqual(data, minimal)
        with self.assertRaises(ValueError):
            eal_builder.build_eal(keep_overprint=2)

    def test_workflow_ticket_has_pitstop_then_runscript(self):
        self.assertEqual(wf_builder.self_test(), 0)
        xml = wf_builder.workflow_xml()
        self.assertIn(b"<taskname>PITSTOPTASK</taskname>", xml)
        self.assertIn(b"<taskname>RUNSCRIPT</taskname>", xml)
        self.assertIn(b'<transition name="PITSTOPTASK_1PitStopOK/1" to="RUNSCRIPT_2" />', xml)
        self.assertIn(b'<transition name="PITSTOPTASK_1PitStopWarning/1" to="RUNSCRIPT_2" />', xml)
        self.assertIn(b"<label>Separation Transform</label>", xml)
        self.assertIn(b"<label>Forge - Finalize Separation</label>", xml)
        self.assertIn(b"Forge Separation.eal", xml)
        self.assertIn(b"Forge-Separation.ps1", xml)
        self.assertNotIn(b"Forge-Process.ps1", xml)
        self.assertIn(b'[ "OutputDir"  ] = "" ', xml)
        self.assertIn(b'[ "OutputName"  ] = "" ', xml)

        ticket = build_ticket(wf_builder.DEFAULT_NAME, xml)
        parsed = bg_ticket.parse_ticket(ticket)
        self.assertEqual(bg_ticket.map_get(parsed.ticket_info, "Name"),
                         "swft/FORGE Separation")
        block = bg_ticket.map_get_node(parsed.parameters, "WorkFlowDefinition")
        self.assertIsNotNone(block)
        import gzip
        self.assertEqual(gzip.decompress(block.value.data), xml)

    def test_builder_cli_writes_expected_files(self):
        tmp = Path(tempfile.mkdtemp(prefix="forge-sep-build-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(wf_builder.main(["--out", str(tmp)]), 0)
        self.assertTrue((tmp / "FORGE_Separation.workflow.xml").is_file())
        self.assertTrue((tmp / "FORGE_Separation.ticket").is_file())
        eal = tmp / "Forge_Separation.eal"
        self.assertEqual(eal_builder.main(["--out", str(eal)]), 0)
        self.assertEqual(eal.read_bytes(), eal_builder.build_eal())


if POWERSHELL:
    class TestSeparationStationScript(unittest.TestCase):
        def setUp(self):
            self.tmp = Path(tempfile.mkdtemp(prefix="forge-sep-station-"))
            self.addCleanup(shutil.rmtree, self.tmp, True)
            self.station_dir = self.tmp / "station"
            self.station_dir.mkdir()
            shutil.copy2(STATION / "Forge-Separation.ps1",
                         self.station_dir / "Forge-Separation.ps1")
            self.inbox = self.tmp / "inbox"
            self.outbox = self.tmp / "outbox"
            self.ae_out = self.tmp / "engine-out"
            for folder in (self.inbox / "separation", self.outbox / "separation",
                           self.ae_out):
                folder.mkdir(parents=True)
            self.config = {
                "version": 1,
                "enabled": True,
                "station": "TEST",
                "inbox_root": str(self.inbox),
                "outbox_root": str(self.outbox),
                "profiles_path": str(PROFILES),
                "python": PYTHON,
                "separation_checker": str(STATION / "forge_separation_check.py"),
                "separation_splitter": str(STATION / "forge_separation_split.py"),
                "separation_suffix": "_separation",
                "log_dir": str(self.tmp / "log"),
            }
            (self.station_dir / "forge-station.json").write_text(
                json.dumps(self.config, indent=2), encoding="utf-8")

            self.source = self.tmp / "original.pdf"
            self.transformed = self.tmp / "transformed.pdf"
            make_separation_pdf(self.source)
            make_separation_pdf(self.transformed, extra_content=b"% transformed\n",
                                added_sets=True)
            self.inventory = check.build_inventory(self.source)
            self.pass_id = PASS_ID
            self.staged_name = f"{PASS_ID}__artwork.pdf"
            self.create_pass()

        def create_pass(self):
            inbox = self.inbox / "separation"
            (inbox / self.staged_name).write_bytes(self.transformed.read_bytes())
            (inbox / f"{self.pass_id}.source.json").write_text(
                json.dumps(self.inventory, indent=2), encoding="utf-8")
            spec = {
                "pass_id": self.pass_id,
                "action_code": "separation",
                "action_label": "Separation",
                "output_suffix": "_separation",
                "result_state": "Converted",
                "job": "KG2627070043",
                "customer": "TEST CUSTOMER",
                "sales_order": "KG2627070043",
                "source_filename": "artwork.pdf",
                "source_sha256": self.inventory["source_sha256"],
                "source_size": self.inventory["source_size"],
                "separations": [dict(row) for row in ORDER_ROWS],
                "generated_on": "2026-12-23 00:00:00",
            }
            (inbox / f"{self.pass_id}.job.json").write_text(
                json.dumps(spec, indent=2), encoding="utf-8")
            return inbox / self.staged_name

        def run_station(self, paths: list[Path] | None = None):
            if paths is None:
                paths = [self.inbox / "separation" / self.staged_name]
            joined = ":".join(str(p) for p in paths)
            return subprocess.run(
                [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(self.station_dir / "Forge-Separation.ps1"),
                 joined, str(self.ae_out)],
                capture_output=True, text=True)

        def test_success_writes_output_report_done_and_engine_link(self):
            result = self.run_station()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            out_dir = self.outbox / "separation"
            produced = out_dir / f"{self.pass_id}__artwork_separation.pdf"
            self.assertTrue(produced.is_file())
            self.assertEqual(check.build_inventory(produced)["pages"],
                             1 + len(ORDER_ROWS))
            self.assertTrue((out_dir / f"{self.pass_id}.report.json").is_file())
            self.assertTrue((out_dir / f"{self.pass_id}.done").is_file())
            self.assertFalse((out_dir / f"{self.pass_id}.error").exists())
            self.assertTrue((self.ae_out / produced.name).is_file())
            report = json.loads(
                (out_dir / f"{self.pass_id}.report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["ok"], report.get("errors"))
            self.assertEqual(report["result"]["pages"], 1 + len(ORDER_ROWS))
            self.assertEqual(report["action_code"], "separation")
            self.assertEqual(report["output_name"], produced.name)
            # the original source is not touched
            self.assertEqual(check.build_inventory(self.source)["source_sha256"],
                             self.inventory["source_sha256"])
            log = self.tmp / "log" / "forge-events.jsonl"
            events = [json.loads(line) for line in
                      log.read_text(encoding="utf-8").splitlines() if line]
            names = [event["event"] for event in events]
            self.assertIn("run-start", names)
            self.assertIn("separation-check-end", names)
            self.assertIn("pass-done", names)
            self.assertIn("run-end", names)

        def test_second_run_with_same_content_is_accepted(self):
            self.assertEqual(self.run_station().returncode, 0)
            self.create_pass()
            result = self.run_station()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(
                (self.outbox / "separation" / f"{self.pass_id}.error").exists())

        def test_a_different_existing_output_is_never_overwritten(self):
            target = (self.outbox / "separation" /
                      f"{self.pass_id}__artwork_separation.pdf")
            target.write_bytes(b"someone else's file")
            result = self.run_station()
            self.assertEqual(result.returncode, 2)
            self.assertEqual(target.read_bytes(), b"someone else's file")
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertTrue(error.is_file())
            self.assertIn("different file", error.read_text(encoding="utf-8"))

        def test_an_untransformed_copy_is_refused(self):
            inbox = self.inbox / "separation"
            (inbox / self.staged_name).write_bytes(self.source.read_bytes())
            result = self.run_station()
            self.assertEqual(result.returncode, 2)
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertTrue(error.is_file())
            self.assertIn("identical to the source", error.read_text(encoding="utf-8"))
            self.assertFalse(
                (self.outbox / "separation" /
                 f"{self.pass_id}__artwork_separation.pdf").exists())

        def test_missing_source_inventory_is_refused(self):
            (self.inbox / "separation" /
             f"{self.pass_id}.source.json").unlink()
            result = self.run_station()
            self.assertEqual(result.returncode, 2)
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertIn("source inventory is missing",
                          error.read_text(encoding="utf-8"))

        def test_non_pdf_is_refused_with_a_reason(self):
            staged = self.inbox / "separation" / f"{self.pass_id}__artwork.cdr"
            staged.write_bytes(self.transformed.read_bytes())
            result = self.run_station([staged])
            self.assertEqual(result.returncode, 2)
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertIn("only processes PDF", error.read_text(encoding="utf-8"))

        def test_a_file_outside_the_inbox_is_refused(self):
            outsider = self.tmp / f"{self.pass_id}__artwork.pdf"
            shutil.copy2(self.transformed, outsider)
            result = self.run_station([outsider])
            self.assertEqual(result.returncode, 2)
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertIn("not in the configured inbox",
                          error.read_text(encoding="utf-8"))

        def test_missing_job_spec_is_reported_against_the_pass(self):
            (self.inbox / "separation" / f"{self.pass_id}.job.json").unlink()
            result = self.run_station()
            self.assertEqual(result.returncode, 2)
            error = self.outbox / "separation" / f"{self.pass_id}.error"
            self.assertIn("job spec is missing", error.read_text(encoding="utf-8"))


class TestSeparationActionRow(unittest.TestCase):
    def settings(self):
        return {
            "name": "Gravure Settings",
            "forge_actions": [{
                "name": "1muictcmeo",
                "owner": "graphics.api@kreativgravures.com",
                "idx": 1,
                "code": "process",
                "label": "Process",
                "engine_workflow": "AE Workflow",
                "output_suffix": "_processed",
                "result_state": "Converted",
                "active": 1,
            }],
        }

    def test_plan_appends_separation_and_keeps_process_untouched(self):
        settings = self.settings()
        plan = action_row.plan_separation_action(settings)
        self.assertEqual(plan["action"], "append")
        self.assertEqual(len(plan["rows"]), 2)
        self.assertEqual(plan["rows"][0], {
            "name": "1muictcmeo",
            "code": "process",
            "label": "Process",
            "engine_workflow": "AE Workflow",
            "output_suffix": "_processed",
            "result_state": "Converted",
            "active": 1,
        })
        new = plan["rows"][1]
        self.assertNotIn("name", new)
        self.assertEqual(new["code"], "separation")
        self.assertEqual(new["label"], "Separation")
        self.assertEqual(new["engine_workflow"], "swft/FORGE Separation")
        self.assertEqual(new["output_suffix"], "_separation")
        self.assertEqual(new["result_state"], "Converted")
        self.assertEqual(new["active"], 1)

        after = self.settings()
        after["forge_actions"].append({
            "name": "sep001", "code": "separation", "label": "Separation",
            "engine_workflow": "swft/FORGE Separation", "output_suffix": "_separation",
            "result_state": "Converted", "active": 1,
        })
        self.assertEqual(action_row.verify_applied(plan, after), [])
        after["forge_actions"][0]["output_suffix"] = "_changed"
        self.assertTrue(action_row.verify_applied(plan, after))

    def test_plan_is_idempotent_when_the_row_matches(self):
        settings = self.settings()
        settings["forge_actions"].append({
            "name": "sep001", "code": "separation", "label": "Separation",
            "engine_workflow": "swft/FORGE Separation", "output_suffix": "_separation",
            "result_state": "Converted", "active": 1,
        })
        plan = action_row.plan_separation_action(settings)
        self.assertEqual(plan["action"], "none")
        self.assertIsNone(plan["new_row"])

    def test_plan_refuses_to_edit_a_different_existing_row(self):
        settings = self.settings()
        settings["forge_actions"].append({
            "name": "sep001", "code": "separation", "label": "Separate",
            "engine_workflow": "x", "output_suffix": "_sep",
            "result_state": "Converted", "active": 1,
        })
        with self.assertRaises(ValueError) as caught:
            action_row.plan_separation_action(settings)
        self.assertIn("refusing to edit", str(caught.exception))

    def test_plan_refuses_duplicates_and_unexpected_tables(self):
        settings = self.settings()
        settings["forge_actions"].append({
            "name": "sep1", "code": "separation", "label": "Separation",
            "engine_workflow": "a", "output_suffix": "_separation",
            "result_state": "Converted", "active": 1})
        settings["forge_actions"].append({
            "name": "sep2", "code": "separation", "label": "Separation",
            "engine_workflow": "b", "output_suffix": "_separation",
            "result_state": "Converted", "active": 1})
        with self.assertRaises(ValueError):
            action_row.plan_separation_action(settings)

        empty = {"forge_actions": []}
        with self.assertRaises(ValueError):
            action_row.plan_separation_action(empty)


if __name__ == "__main__":
    unittest.main(verbosity=2)
