"""Offline tests for the sidecar parameter ticket (worker/forge_ticket.py).

Covers:
  * the XML builder - values, marks, separations, UNKNOWN provenance, escaping
  * Sales Order lookup failures (must refuse, never emit an empty ticket)
  * the worker submit path - artwork AND ticket land in the inbox together,
    a missing Sales Order fails before anything is staged, and the ticket is
    cleaned up with the pass's other staging files

No ERP, NAS or station is contacted. Run:  py scripts/test_forge_ticket.py
"""

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "scripts"))

import forge_ticket as ft  # noqa: E402
import gravure_forge as gf  # noqa: E402
import test_forge_connection as base  # noqa: E402

PASS = "FP-2026-00099"


def build(so, **kw):
    args = dict(
        pass_name=PASS,
        job_name="KG2526080117",
        sales_order_name="KG2526080117",
        so_doc=so,
        source_filename="graphics.pdf",
        source_sha256="ab" * 32,
        source_size="12345",
        action_code="process",
        action_label="Process",
        generated_on="2026-12-17 10:00:00",
        worker_version="1.1",
    )
    args.update(kw)
    return ft.build_ticket_xml(**args)


class TestTicketBuilder(unittest.TestCase):
    def test_ticket_name(self):
        self.assertEqual(ft.ticket_name("FP-2026-00001"), "FP-2026-00001__ticket.xml")

    def test_values_and_provenance(self):
        root = ET.fromstring(build(base.SAMPLE_SALES_ORDER))
        self.assertEqual(root.get("pass"), PASS)
        self.assertEqual(root.get("sales_order"), "KG2526080117")
        self.assertEqual(root.get("action"), "process")
        self.assertEqual(root.findtext("job_name"), "NIMI STUMP BAT 3")
        self.assertEqual(root.findtext("jobtype"), "FABG")
        self.assertEqual(root.findtext("printing_side"), "Surface")
        self.assertEqual(root.findtext("print_on"), "BOPP")
        self.assertEqual(root.find("source").get("size"), "12345")

        marks = root.find("marks")
        self.assertEqual(marks.get("eye"), "1")
        for attr in ("tracker", "slitting", "sr", "monogram", "auto_tone", "coil_no"):
            self.assertEqual(marks.get(attr), "0", attr)

        size = root.find("size")
        self.assertEqual(size.get("design_height"), "212.0")
        self.assertEqual(size.get("design_width"), "416.0")
        self.assertEqual(size.get("no_of_cylinders"), "2")

        seps = root.findall("separations/sep")
        self.assertEqual(len(seps), 2)
        self.assertEqual(seps[0].get("color"), "SP YELLOW")
        self.assertEqual(seps[0].get("cylinder"), "1")
        self.assertEqual(root.find("separations").get("count"), "2")

        # ink_type is empty on the sample order -> UNKNOWN, never defaulted
        ink = root.find("ink_type")
        self.assertEqual(ink.get("provenance"), "UNKNOWN")
        self.assertIsNone(ink.text)
        unknown = root.findtext("unknown")
        self.assertIn("custom_ink_type", unknown)
        self.assertNotIn("custom_job_name", unknown)

    def test_empty_values_are_listed_as_unknown(self):
        root = ET.fromstring(build({"custom_job_name": "ONLY NAME"}))
        self.assertEqual(root.findtext("job_name"), "ONLY NAME")
        self.assertEqual(root.find("separations").get("count"), "0")
        self.assertEqual(root.find("separations").get("provenance"), "UNKNOWN")
        unknown = root.findtext("unknown")
        self.assertIn("custom_ink_type", unknown)
        self.assertIn("custom_color_details", unknown)
        self.assertIn("custom_design_hight", unknown)
        # an absent Check field is UNKNOWN, never assumed to be 0
        self.assertEqual(root.find("marks").get("eye"), "UNKNOWN")

    def test_xml_escaping(self):
        so = dict(base.SAMPLE_SALES_ORDER,
                  custom_job_name='A&B <"quoted"> 500ml',
                  custom_color_details=[{"color_name": "SP <RED> & BLUE", "cylinder_no": 1}])
        text = build(so)
        root = ET.fromstring(text)  # must stay well-formed
        self.assertEqual(root.findtext("job_name"), 'A&B <"quoted"> 500ml')
        self.assertEqual(root.find("separations/sep").get("color"), "SP <RED> & BLUE")
        self.assertIn("A&amp;B", text)

    def test_empty_sales_order_is_refused(self):
        with self.assertRaises(ft.TicketError):
            build({})

    def test_check_field_accepts_frappe_int_and_string(self):
        so = dict(base.SAMPLE_SALES_ORDER, custom_eye_mark="1", custom_tracker_line=1)
        root = ET.fromstring(build(so))
        self.assertEqual(root.find("marks").get("eye"), "1")
        self.assertEqual(root.find("marks").get("tracker"), "1")


class TestSalesOrderLookup(unittest.TestCase):
    class Erp:
        def __init__(self, job=None, so=None, fail=False):
            self.job, self.so, self.fail = job, so, fail

        def get_doc(self, doctype, name):
            if self.fail:
                raise RuntimeError("connection refused")
            if doctype == "Gravure Job":
                return self.job or {}
            if doctype == "Sales Order":
                return self.so or {}
            raise AssertionError(doctype)

    def test_no_job_linked(self):
        with self.assertRaises(ft.TicketError):
            ft.sales_order_for_job(self.Erp(), "")

    def test_job_without_sales_order(self):
        with self.assertRaises(ft.TicketError):
            ft.sales_order_for_job(self.Erp(job={"name": "J1"}), "J1")

    def test_unreadable_sales_order(self):
        with self.assertRaises(ft.TicketError):
            ft.sales_order_for_job(self.Erp(fail=True), "J1")

    def test_happy_path(self):
        so = {"name": "SO-1", "custom_job_name": "X"}
        name, doc = ft.sales_order_for_job(
            self.Erp(job={"name": "J1", "sales_order": "SO-1"}, so=so), "J1")
        self.assertEqual(name, "SO-1")
        self.assertEqual(doc["custom_job_name"], "X")


class TestSubmitWritesTicket(base.ForgeTestBase):
    def test_artwork_and_ticket_staged_together(self):
        result = self.poll()
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(self.inbox_file().name, self.PASS_NAME + "__graphics.pdf")

        ticket = self.ticket_file()
        self.assertEqual(ticket.name, self.PASS_NAME + "__ticket.xml")
        root = ET.parse(ticket).getroot()
        self.assertEqual(root.get("pass"), self.PASS_NAME)
        self.assertEqual(root.get("job"), self.job_name)
        self.assertEqual(root.get("sales_order"), self.so_name)
        self.assertEqual(root.findtext("job_name"), "NIMI STUMP BAT 3")
        self.assertEqual(root.find("marks").get("eye"), "1")
        self.assertEqual(len(root.findall("separations/sep")), 2)

    def test_missing_sales_order_fails_before_staging(self):
        self.erp.sales_orders.clear()
        self.proc.settings = dict(self.erp.settings)
        with self.assertRaises(gf.PassFailure) as ctx:
            self.proc._submit(self.proc._load_config(), self.erp.passes[self.PASS_NAME])
        self.assertIn("Sales Order", str(ctx.exception))
        # nothing handed to the station, and the pass was never marked Sent
        self.assertEqual(self.erp.passes[self.PASS_NAME]["status"], "Queued")
        inbox = self.inbox / "prepare"
        staged = list(inbox.iterdir()) if inbox.is_dir() else []
        self.assertEqual(staged, [])

    def test_ticket_removed_with_the_other_staging_files(self):
        self.poll()
        self.assertTrue(self.ticket_file().is_file())
        self.station_output(b"%PDF-1.4 forged output\n")
        result = self.poll()
        self.assertEqual(result["finished"], 1)
        self.assertEqual(self.staged_entries(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
