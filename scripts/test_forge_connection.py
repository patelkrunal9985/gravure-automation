#!/usr/bin/env python3
"""Offline tests for the Forge connection (ERP schema plan + worker loop).

No ERP, no NAS, no processing station: an in-memory fake ERP, a temp job tree
and a fake "station" that reads the staging inbox and writes the staging outbox.

Run:  python scripts/test_forge_connection.py
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))
sys.path.insert(0, str(ROOT / "scripts"))

import gravure_forge as gf  # noqa: E402
import forge_ticket as ft  # noqa: E402
import build_forge_connection as schema  # noqa: E402
from gravure_worker import ErpError  # noqa: E402

GOOD = b"%PDF-1.4 original source artwork bytes\n"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# A small but realistic Sales Order: every Forge submit now also writes a
# sidecar <pass>__ticket.xml built from this document (worker/forge_ticket.py).
SAMPLE_SALES_ORDER = {
    "name": "KG2526080117",
    "custom_job_name": "NIMI STUMP BAT 3",
    "custom_jobtype": "FABG",
    "custom_printing_side": "Surface",
    "custom_print_on": "BOPP",
    "custom_ink_type": "",
    "custom_eye_mark": 1,
    "custom_tracker_line": 0,
    "custom_slitting_mark": 0,
    "custom_sr_mark": 0,
    "custom_monogram": 0,
    "custom__auto_tone_mark": 0,
    "custom_coil_no": 0,
    "custom_design_hight": 212.0,
    "custom_design_width": 416.0,
    "custom_repeats": 1.0,
    "custom_steps": 2.0,
    "custom_no_of_cylinders": 2,
    "custom_color_details": [
        {"color_name": "SP YELLOW", "cylinder_no": 1},
        {"color_name": "BLACK", "cylinder_no": 2},
    ],
}


class FakeErp:
    """In-memory stand-in for gravure_worker.Erp (only what Forge uses)."""

    def __init__(self, settings, jobs, passes, sales_orders=None):
        self.settings = copy.deepcopy(settings)
        self.jobs = copy.deepcopy(jobs)
        self.passes = copy.deepcopy(passes)
        self.sales_orders = copy.deepcopy(sales_orders or {})
        self.calls = []
        self.fail_next_job_update = False
        self._row_seq = 0
        # optional hook: called before every Gravure Job read, so a test can
        # let another worker write the job at the same time
        self.on_job_get = None
        # optional hook: called after every Gravure Job write, so a test can
        # let another worker overwrite the job right after Forge's write
        self.on_job_update = None

    # -- queries ---------------------------------------------------------------

    def get_settings(self):
        return copy.deepcopy(self.settings)

    def _match(self, doc, filters):
        for flt in filters or []:
            if len(flt) == 4:
                _, field, op, value = flt
            else:
                field, op, value = flt
            got = doc.get(field)
            if op == "=":
                if got != value:
                    return False
            elif op == "!=":
                if got == value:
                    return False
            elif op == "in":
                if got not in value:
                    return False
            else:
                raise AssertionError(f"fake ERP does not support filter op {op!r}")
        return True

    def get_list(self, doctype, fields, filters, limit=0, order_by=None):
        self.calls.append(("get_list", doctype, filters))
        rows = [doc for doc in self.passes.values() if self._match(doc, filters)]
        if order_by:
            key = order_by.split()[0]
            reverse = "desc" in order_by.lower()
            rows.sort(key=lambda d: str(d.get(key) or ""), reverse=reverse)
        if limit:
            rows = rows[:limit]
        return [{f: copy.deepcopy(doc.get(f)) for f in fields} for doc in rows]

    def get_doc(self, doctype, name):
        self.calls.append(("get_doc", doctype, name))
        if doctype == "Gravure Job":
            if name not in self.jobs:
                raise ErpError(404, f"Gravure Job {name} not found")
            if self.on_job_get:
                self.on_job_get(self, name)
            return copy.deepcopy(self.jobs[name])
        if doctype == "Forge Pass":
            if name not in self.passes:
                raise ErpError(404, f"Forge Pass {name} not found")
            return copy.deepcopy(self.passes[name])
        if doctype == "Sales Order":
            if name not in self.sales_orders:
                raise ErpError(404, f"Sales Order {name} not found")
            return copy.deepcopy(self.sales_orders[name])
        raise AssertionError(f"unexpected doctype {doctype}")

    # -- writes ----------------------------------------------------------------

    def _apply_row_update(self, doc, values):
        for k, v in values.items():
            if k == "files" and isinstance(v, list):
                rows = []
                for row in v:
                    r = copy.deepcopy(row)
                    if not r.get("name"):
                        self._row_seq += 1
                        r["name"] = f"row{self._row_seq}"
                    rows.append(r)
                doc["files"] = rows
            elif k == "stages" and isinstance(v, list):
                rows = []
                for row in v:
                    r = copy.deepcopy(row)
                    if not r.get("name"):
                        self._row_seq += 1
                        r["name"] = f"stg{self._row_seq}"
                    rows.append(r)
                doc["stages"] = rows
            else:
                doc[k] = copy.deepcopy(v)

    def update(self, doctype, name, values):
        self.calls.append(("update", doctype, name, sorted(values)))
        if doctype == "Gravure Job":
            if self.fail_next_job_update:
                self.fail_next_job_update = False
                raise ErpError(500, "simulated ERP failure")
            if name not in self.jobs:
                raise ErpError(404, f"Gravure Job {name} not found")
            self._apply_row_update(self.jobs[name], values)
            if self.on_job_update:
                self.on_job_update(self, name)
            return copy.deepcopy(self.jobs[name])
        if doctype == "Forge Pass":
            if name not in self.passes:
                raise ErpError(404, f"Forge Pass {name} not found")
            self._apply_row_update(self.passes[name], values)
            return copy.deepcopy(self.passes[name])
        if doctype == "Gravure Settings":
            self._apply_row_update(self.settings, values)
            return copy.deepcopy(self.settings)
        raise AssertionError(f"unexpected update doctype {doctype}")

    def insert(self, doc):
        raise AssertionError("Forge must not insert orphan child rows")


class ForgeTestBase(unittest.TestCase):
    PASS_NAME = "FP-2026-00001"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge_test_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "KGAUTOMATION"
        self.job_dir = self.root / "2526" / "August" / "JPINX" / "NIMI STUMP BAT 3"
        self.kreativ = self.job_dir / "Kreativ Files"
        self.kreativ.mkdir(parents=True)
        self.src = self.kreativ / "graphics.pdf"
        self.src.write_bytes(GOOD)
        self.staging = self.tmp / "forge-staging"
        self.inbox = self.staging / "inbox"
        self.outbox = self.staging / "outbox"
        self.inbox.mkdir(parents=True)
        self.outbox.mkdir(parents=True)

        self.job_name = "KG2526080117"
        self.source_row = "row_artwork"
        self.action = {
            "code": "prepare",
            "label": "Prepare PDF",
            "engine_workflow": "Forge Prepare",
            "output_suffix": "_prepared",
            "result_state": "Converted",
            "active": 1,
        }
        self.settings = {
            "nas_root": str(self.root),
            "allowed_root_name": "KGAUTOMATION",
            "forge_enabled": 1,
            "forge_station": "Forge",
            "forge_inbox": str(self.inbox),
            "forge_outbox": str(self.outbox),
            "forge_poll_seconds": 1,
            "forge_timeout_minutes": 20,
            "forge_stable_seconds": 10,
            "forge_max_parallel": 1,
            "forge_actions": [dict(self.action)],
        }
        self.so_name = self.job_name
        self.jobs = {
            self.job_name: {
                "name": self.job_name,
                "customer": "JPINX",
                "job_type": "FABG",
                "design_width": 520.0,
                "design_height": 433.0,
                "repeats": 1.0,
                "steps": 1.0,
                "cylinder_diameter": 137.9,
                "material_width": 520.0,
                "full_width": 520.0,
                "print_on": "PVC",
                "printing_side": "Reverse",
                "sales_order": self.so_name,
                "files": [{
                    "name": self.source_row,
                    "filename": "graphics.pdf",
                    "role": "Kreativ",
                    "state": "Received",
                    "size": str(len(GOOD)),
                    "sha256": sha(GOOD),
                    "full_path": str(self.src),
                    "version": 1,
                    "subfolder": "Kreativ Files",
                    "uploaded_by": "Administrator",
                    "uploaded_on": "2026-12-17 09:00:00",
                    "erp_file": "",
                    "attempts": 1,
                    "error": "",
                    "note": "",
                }],
                "stages": [],
            }
        }
        self.passes = {
            self.PASS_NAME: self._pass(self.PASS_NAME),
        }
        self.erp = FakeErp(self.settings, self.jobs, self.passes,
                           sales_orders={self.so_name: SAMPLE_SALES_ORDER})
        self.proc = gf.ForgeProcessor(self.erp, worker_id="test-worker",
                                      heartbeat_seconds=0)

    def _pass(self, name, **kw):
        row = {
            "name": name,
            "creation": "2026-12-17 10:00:00",
            "job": self.job_name,
            "source_file": self.source_row,
            "source_filename": "graphics.pdf",
            "source_path": str(self.src),
            "source_sha256": sha(GOOD),
            "source_size": str(len(GOOD)),
            "action_code": "prepare",
            "action_label": "",
            "status": "Queued",
            "requested_on": "2026-12-17 10:00:00",
            "sent_on": "",
            "finished_on": "",
            "attempts": 0,
            "worker_id": "",
            "output_file": "",
            "output_path": "",
            "output_row": "",
            "error": "",
            "log": "",
        }
        for k in ("source_filename", "source_path", "source_sha256", "source_size"):
            row[k] = kw.pop(k, row[k])
        row.update(kw)
        return row

    def poll(self):
        return self.proc.poll_once()

    # -- fake station ----------------------------------------------------------

    def inbox_file(self, pass_name=None):
        """The staged artwork file (the sidecar ticket is a separate file)."""
        pass_name = pass_name or self.PASS_NAME
        entries = [p for p in (self.inbox / "prepare").iterdir()
                   if p.is_file() and p.name.startswith(pass_name + "__")
                   and not p.name.endswith("__" + ft.TICKET_SUFFIX)]
        self.assertEqual(len(entries), 1, f"expected one staged artwork file, got {entries}")
        return entries[0]

    def ticket_file(self, pass_name=None):
        """The sidecar parameter ticket staged next to the artwork."""
        pass_name = pass_name or self.PASS_NAME
        path = self.inbox / "prepare" / ft.ticket_name(pass_name)
        self.assertTrue(path.is_file(), f"no sidecar ticket at {path}")
        return path

    def station_output(self, data: bytes, out_name="prepared.pdf",
                       marker="done", error_text=""):
        """Act like the processing station: consume inbox, write outbox."""
        staged = self.inbox_file()
        self.assertTrue(staged.name.startswith(self.PASS_NAME + "__"))
        out_dir = self.outbox / "prepare"
        out_dir.mkdir(parents=True, exist_ok=True)
        if error_text:
            (out_dir / f"{self.PASS_NAME}.error").write_text(error_text, encoding="utf-8")
            return
        (out_dir / f"{self.PASS_NAME}__{out_name}").write_bytes(data)
        if marker == "done":
            (out_dir / f"{self.PASS_NAME}.done").write_text("ok", encoding="utf-8")

    def staged_entries(self):
        found = []
        for d in (self.inbox / "prepare", self.outbox / "prepare"):
            if d.is_dir():
                found.extend(p.name for p in d.iterdir())
        return sorted(found)

    def job_spec(self, pass_name=None):
        pass_name = pass_name or self.PASS_NAME
        path = self.inbox / "prepare" / f"{pass_name}.job.json"
        self.assertTrue(path.is_file(), f"expected a job spec at {path}")
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)


class TestForgeHappyPath(ForgeTestBase):
    def test_submit_then_done_end_to_end(self):
        result = self.poll()
        self.assertEqual(result["submitted"], 1)
        staged = self.inbox_file()
        self.assertEqual(staged.name, self.PASS_NAME + "__graphics.pdf")
        self.assertEqual(staged.read_bytes(), GOOD)
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Sent")
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["worker_id"], "test-worker")
        self.assertEqual(row["source_sha256"], sha(GOOD))
        self.assertTrue(row["sent_on"])

        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        result = self.poll()
        self.assertEqual(result["finished"], 1)

        row = self.erp.passes[self.PASS_NAME]
        dest = self.kreativ / "graphics_prepared.pdf"
        self.assertEqual(row["status"], "Done")
        self.assertEqual(row["output_file"], "graphics_prepared.pdf")
        self.assertEqual(row["output_path"], str(dest))
        self.assertTrue(row["output_row"])
        self.assertTrue(row["finished_on"])
        self.assertEqual(row["action_label"], "Prepare PDF")
        self.assertEqual(row["source_path"], str(self.src))
        # Output verified on disk.
        self.assertEqual(dest.read_bytes(), out)
        # Source untouched.
        self.assertEqual(self.src.read_bytes(), GOOD)
        # New row in the job's Files table, not an orphan.
        files = self.erp.jobs[self.job_name]["files"]
        self.assertEqual(len(files), 2)
        new_row = next(f for f in files if f.get("name") == row["output_row"])
        self.assertEqual(new_row["filename"], "graphics_prepared.pdf")
        self.assertEqual(new_row["state"], "Converted")
        self.assertEqual(new_row["role"], "Kreativ")
        self.assertEqual(new_row["subfolder"], "Kreativ Files")
        self.assertEqual(new_row["sha256"], sha(out))
        self.assertEqual(new_row["size"], str(len(out)))
        self.assertEqual(new_row["full_path"], str(dest))
        self.assertEqual(new_row["uploaded_by"], "Forge")
        self.assertIn("Forged from graphics.pdf · Prepare PDF", new_row["note"])
        self.assertNotIn("Esko", new_row["note"])
        # Stage audit row recorded.
        stages = self.erp.jobs[self.job_name]["stages"]
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0]["stage"], "Forge · Prepare PDF")
        self.assertEqual(stages[0]["state"], "DONE")
        self.assertEqual(stages[0]["tool"], "gravure_forge")
        self.assertIn(f"Forge pass {self.PASS_NAME}", stages[0]["log"])
        self.assertIn("graphics_prepared.pdf", stages[0]["log"])
        # Staging cleaned: inbox copy, outbox output and markers are gone.
        self.assertEqual(self.staged_entries(), [])

    def test_a_row_the_discovery_worker_found_is_reused_and_marked_converted(self):
        # The NAS discovery worker finds the output on the share and adds a
        # Manual row before Forge registers its own row.
        dest = self.kreativ / "graphics_prepared.pdf"
        self.erp.jobs[self.job_name]["files"].append({
            "name": "row_discovered",
            "filename": "graphics_prepared.pdf",
            "role": "Kreativ",
            "state": "Manual",
            "size": "0",
            "sha256": "",
            "full_path": str(dest),
            "version": 1,
            "subfolder": "Kreativ Files",
            "uploaded_by": "UNKNOWN",
            "uploaded_on": "2026-12-17 09:00:00",
            "erp_file": "",
            "attempts": 0,
            "error": "",
            "note": "Found on NAS (not uploaded through ERP).",
        })
        self.poll()
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        # the row that was already there is reused, no second row is added
        self.assertEqual(row["output_row"], "row_discovered")
        files = self.erp.jobs[self.job_name]["files"]
        self.assertEqual(len(files), 2)
        reused = next(f for f in files if f.get("name") == "row_discovered")
        self.assertEqual(reused["state"], "Converted")
        self.assertEqual(reused["uploaded_by"], "Forge")
        self.assertIn("Forged from graphics.pdf", reused["note"])

    def test_the_staged_file_keeps_the_source_modification_time(self):
        # The station stamps its output with the mtime of the file it receives.
        # Losing the source date while staging would break byte-determinism.
        stamp = 1_700_000_000
        os.utime(self.src, (stamp, stamp))
        self.poll()
        staged = self.inbox_file()
        self.assertEqual(int(staged.stat().st_mtime), stamp)

    def test_a_manual_row_added_while_the_pass_runs_becomes_the_forge_row(self):
        # The discovery worker scans the NAS every minute. If it adds a Manual
        # row for the output just before Forge registers its own, the result
        # must still say Converted / uploaded by Forge, with the real size,
        # hash and pass note (not Manual / UNKNOWN / Found on NAS).
        reads = {"n": 0}

        def discovery(erp, name):
            reads["n"] += 1
            if reads["n"] != 2:
                return
            rows = list(erp.jobs[name]["files"])
            rows.append({
                "name": "row_discovered_late",
                "filename": "graphics_prepared.pdf",
                "role": "Kreativ",
                "state": "Manual",
                "size": "1",
                "sha256": "old",
                "full_path": str(self.kreativ / "graphics_prepared.pdf"),
                "version": 1,
                "subfolder": "Kreativ Files",
                "uploaded_by": "UNKNOWN",
                "uploaded_on": "2026-12-17 09:00:00",
                "erp_file": "",
                "attempts": 0,
                "error": "",
                "note": "Found on NAS (not uploaded through ERP).",
            })
            erp.jobs[name]["files"] = rows

        self.erp.on_job_get = discovery
        self.poll()
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        self.assertEqual(row["output_row"], "row_discovered_late")
        files = self.erp.jobs[self.job_name]["files"]
        matches = [f for f in files if f.get("name") == "row_discovered_late"]
        self.assertEqual(len(matches), 1)
        reused = matches[0]
        self.assertEqual(reused["state"], "Converted")
        self.assertEqual(reused["uploaded_by"], "Forge")
        self.assertEqual(reused["size"], str(len(out)))
        self.assertEqual(reused["sha256"], sha(out))
        self.assertIn("Forged from graphics.pdf", reused["note"])
        self.assertIn(self.PASS_NAME, reused["note"])
        self.assertNotIn("UNKNOWN", str(reused))

    def test_an_existing_output_row_is_refreshed_not_left_stale(self):
        # A previous pass (or an interrupted retry) left a row at this path
        # with an old size, hash and note. The row is reused, but its data
        # must describe the output this pass just produced.
        dest = self.kreativ / "graphics_prepared.pdf"
        self.erp.jobs[self.job_name]["files"].append({
            "name": "row_old_output",
            "filename": "graphics_prepared.pdf",
            "role": "Kreativ",
            "state": "Converted",
            "size": "123",
            "sha256": "old-sha",
            "full_path": str(dest),
            "version": 1,
            "subfolder": "Kreativ Files",
            "uploaded_by": "Forge",
            "uploaded_on": "2026-12-17 09:00:00",
            "erp_file": "",
            "attempts": 1,
            "error": "",
            "note": "Forged from graphics.pdf · Prepare PDF (FP-OLD)",
        })
        self.poll()
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        self.assertEqual(row["output_row"], "row_old_output")
        files = self.erp.jobs[self.job_name]["files"]
        matches = [f for f in files if f.get("full_path") == str(dest)]
        self.assertEqual(len(matches), 1)
        refreshed = matches[0]
        self.assertEqual(refreshed["state"], "Converted")
        self.assertEqual(refreshed["uploaded_by"], "Forge")
        self.assertEqual(refreshed["size"], str(len(out)))
        self.assertEqual(refreshed["sha256"], sha(out))
        self.assertIn(self.PASS_NAME, refreshed["note"])
        self.assertNotEqual(refreshed["uploaded_on"], "2026-12-17 09:00:00")

    def test_a_row_added_between_the_read_and_the_write_survives(self):
        # The discovery worker adds its row after Forge has read the job but
        # before Forge writes the Files table. Forge re-reads right before
        # writing, so the discovered row is kept and registered as the result
        # row instead of being overwritten by Forge's stale list.
        reads = {"n": 0}

        def discovery_before_write(erp, name):
            # read 1 is the submit poll, read 2 the start of _finish and
            # read 3 the re-read right before the update
            reads["n"] += 1
            if reads["n"] != 3:
                return
            rows = list(erp.jobs[name]["files"])
            rows.append({
                "name": "row_discovered_late",
                "filename": "graphics_prepared.pdf",
                "role": "Kreativ",
                "state": "Manual",
                "size": "1",
                "sha256": "old",
                "full_path": str(self.kreativ / "graphics_prepared.pdf"),
                "version": 1,
                "subfolder": "Kreativ Files",
                "uploaded_by": "UNKNOWN",
                "uploaded_on": "2026-12-17 09:00:00",
                "erp_file": "",
                "attempts": 0,
                "error": "",
                "note": "Found on NAS (not uploaded through ERP).",
            })
            erp.jobs[name]["files"] = rows

        self.erp.on_job_get = discovery_before_write
        self.poll()
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        self.assertGreaterEqual(reads["n"], 3)
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        self.assertEqual(row["output_row"], "row_discovered_late")
        files = self.erp.jobs[self.job_name]["files"]
        at_path = [f for f in files
                   if f.get("full_path") == str(self.kreativ / "graphics_prepared.pdf")]
        self.assertEqual(len(at_path), 1)
        self.assertEqual(at_path[0]["state"], "Converted")
        self.assertEqual(at_path[0]["uploaded_by"], "Forge")

    def test_a_write_that_is_overwritten_right_after_is_written_again(self):
        # Another worker writes the job immediately after Forge's update and
        # its version does not contain Forge's new row. Forge reads the table
        # back, sees its row is missing, and writes it again next to the
        # other worker's row instead of reporting the row id of a lost row.
        def competing_writer(erp, name):
            rows = [f for f in erp.jobs[name]["files"]
                    if f.get("state") != "Converted"]
            rows.append({
                "name": "row_competing",
                "filename": "competing.pdf",
                "role": "Kreativ",
                "state": "Manual",
                "size": "1",
                "sha256": "x",
                "full_path": str(self.kreativ / "competing.pdf"),
                "version": 1,
                "subfolder": "Kreativ Files",
                "uploaded_by": "UNKNOWN",
                "uploaded_on": "2026-12-17 09:00:00",
                "erp_file": "",
                "attempts": 0,
                "error": "",
                "note": "Found on NAS (not uploaded through ERP).",
            })
            erp.jobs[name]["files"] = rows

        self.poll()
        step = {"done": False}

        def overwrite_once(erp, name):
            if not step["done"]:
                step["done"] = True
                competing_writer(erp, name)

        self.erp.on_job_update = overwrite_once
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        files = self.erp.jobs[self.job_name]["files"]
        names = [f.get("name") for f in files]
        self.assertIn("row_competing", names)
        self.assertIn(row["output_row"], names)
        output = next(f for f in files if f.get("name") == row["output_row"])
        self.assertEqual(output["state"], "Converted")
        self.assertEqual(output["sha256"], sha(out))
        self.assertEqual(output["uploaded_by"], "Forge")

    def test_a_row_that_appears_while_the_pass_runs_is_not_lost(self):
        # The NAS discovery worker writes the job at the same time as Forge.
        # Its row must survive the write of the Forge worker.
        reads = {"n": 0}

        def other_worker(erp, name):
            reads["n"] += 1
            if reads["n"] != 2:
                return
            rows = list(erp.jobs[name]["files"])
            rows.append({
                "name": "row_other_worker",
                "filename": "other.pdf",
                "role": "Kreativ",
                "state": "Manual",
                "size": "1",
                "sha256": "x",
                "full_path": str(self.kreativ / "other.pdf"),
                "version": 1,
                "subfolder": "Kreativ Files",
                "uploaded_by": "UNKNOWN",
                "uploaded_on": "2026-12-17 09:00:00",
                "erp_file": "",
                "attempts": 0,
                "error": "",
                "note": "Found on NAS (not uploaded through ERP).",
            })
            erp.jobs[name]["files"] = rows

        self.erp.on_job_get = other_worker
        self.poll()
        out = b"%PDF-1.4 forged output\n"
        self.station_output(out)
        self.poll()

        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        files = self.erp.jobs[self.job_name]["files"]
        names = [f.get("name") for f in files]
        self.assertIn("row_other_worker", names)
        self.assertIn(row["output_row"], names)

    def test_job_spec_is_written_next_to_the_staged_file(self):
        result = self.poll()
        self.assertEqual(result["submitted"], 1)
        spec = self.job_spec()
        self.assertEqual(spec["pass_id"], self.PASS_NAME)
        self.assertEqual(spec["action_code"], "prepare")
        self.assertEqual(spec["action_label"], "Prepare PDF")
        self.assertEqual(spec["output_suffix"], "_prepared")
        self.assertEqual(spec["job"], self.job_name)
        self.assertEqual(spec["customer"], "JPINX")
        self.assertEqual(spec["design_width_mm"], 520.0)
        self.assertEqual(spec["design_height_mm"], 433.0)
        self.assertEqual(spec["target_width_mm"], 520.0)
        self.assertEqual(spec["target_height_mm"], 433.0)
        self.assertEqual(spec["target_source"], "design_width/design_height")
        self.assertEqual(spec["print_on"], "PVC")
        self.assertEqual(spec["printing_side"], "Reverse")
        self.assertEqual(spec["source_sha256"], sha(GOOD))
        self.assertEqual(spec["source_filename"], "graphics.pdf")
        self.assertEqual(spec["job_checks"], [])
        # v2: the plate plan comes from the sales order, never guessed
        self.assertEqual(spec["spec_version"], 2)
        self.assertEqual(spec["sales_order"], self.so_name)
        self.assertAlmostEqual(spec["circumference_mm"], 433.227)
        self.assertEqual(spec["additional_width_mm"], 0.0)
        self.assertEqual(spec["panel_width_mm"], 520.0)
        self.assertEqual(spec["panel_height_mm"], spec["circumference_mm"])
        self.assertEqual(spec["no_of_cylinders"], 2)
        self.assertEqual(spec["separations"], [
            {"cylinder": 1, "color": "SP YELLOW", "row": 1},
            {"cylinder": 2, "color": "BLACK", "row": 2},
        ])
        # the spec is a staging file of this pass and is cleaned up with it
        self.assertIn(self.PASS_NAME + ".job.json", self.staged_entries())

    def test_job_spec_reports_a_job_that_disagrees_with_itself(self):
        self.erp.jobs[self.job_name]["steps"] = 2.0
        self.poll()
        spec = self.job_spec()
        self.assertTrue(spec["job_checks"])
        self.assertIn("circumference", spec["job_checks"][0])

    def test_job_without_design_size_fails_before_anything_is_staged(self):
        self.erp.jobs[self.job_name]["design_width"] = 0
        self.erp.jobs[self.job_name]["design_height"] = 0
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("design width/height", row["error"])
        self.assertEqual(self.staged_entries(), [])
        self.assertFalse((self.kreativ / "graphics_prepared.pdf").exists())

    def test_existing_identical_output_is_accepted_without_duplicate_row(self):
        dest = self.kreativ / "graphics_prepared.pdf"
        out = b"%PDF-1.4 same output\n"
        dest.write_bytes(out)
        self.poll()
        self.station_output(out)
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        self.assertEqual(dest.read_bytes(), out)
        files = self.erp.jobs[self.job_name]["files"]
        self.assertEqual(len(files), 2)
        self.assertIn("[already on NAS with same content]", row["log"])

    def test_done_marker_without_output_fails_cleanly(self):
        self.poll()
        out_dir = self.outbox / "prepare"
        (out_dir / f"{self.PASS_NAME}.done").write_text("ok", encoding="utf-8")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("no output", row["error"])
        self.assertFalse((self.kreativ / "graphics_prepared.pdf").exists())
        self.assertEqual(self.src.read_bytes(), GOOD)
        stages = self.erp.jobs[self.job_name]["stages"]
        self.assertEqual(stages[-1]["state"], "FAILED")
        self.assertEqual(self.staged_entries(), [])

    def test_output_without_done_marker_is_accepted_once_stable(self):
        self.erp.settings["forge_stable_seconds"] = 0
        self.poll()
        self.station_output(b"%PDF-1.4 no marker\n", marker=None)
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        self.assertEqual((self.kreativ / "graphics_prepared.pdf").read_bytes(),
                         b"%PDF-1.4 no marker\n")
        self.assertEqual(self.staged_entries(), [])

    def test_output_not_settled_yet_waits_as_working(self):
        self.erp.settings["forge_stable_seconds"] = 3600
        self.poll()
        self.station_output(b"%PDF-1.4 not settled\n", marker=None)
        result = self.poll()
        self.assertEqual(result["active"], 1)
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Working")
        self.assertFalse((self.kreativ / "graphics_prepared.pdf").exists())
        # Staging is left alone while the pass is still in flight.
        self.assertIn(self.PASS_NAME + "__prepared.pdf", self.staged_entries())

    def test_retry_after_partial_erp_failure_does_not_duplicate(self):
        self.poll()
        out = b"%PDF-1.4 forged once\n"
        self.station_output(out)
        self.erp.fail_next_job_update = True
        with self.assertRaises(ErpError):
            self.poll()
        # File was placed and pass is still in flight; nothing cleaned.
        dest = self.kreativ / "graphics_prepared.pdf"
        self.assertEqual(dest.read_bytes(), out)
        self.assertEqual(self.erp.passes[self.PASS_NAME]["status"], "Sent")

        result = self.poll()
        self.assertEqual(result["finished"], 1)
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Done")
        files = [f for f in self.erp.jobs[self.job_name]["files"]
                 if f.get("full_path") == str(dest)]
        self.assertEqual(len(files), 1)
        self.assertEqual(len(self.erp.jobs[self.job_name]["stages"]), 1)
        self.assertEqual(self.staged_entries(), [])

    def test_long_source_filename_keeps_pass_prefix_in_staging(self):
        long_name = "a" * 104 + ".pdf"
        long_src = self.kreativ / long_name
        long_src.write_bytes(GOOD)
        self.erp.jobs[self.job_name]["files"][0].update({
            "filename": long_name, "full_path": str(long_src),
        })
        p = self.erp.passes[self.PASS_NAME]
        p.update({
            "source_filename": long_name, "source_path": str(long_src),
            "source_file": self.source_row,
        })
        self.poll()
        staged = self.inbox_file()
        self.assertTrue(staged.name.startswith(self.PASS_NAME + "__"))
        self.assertLessEqual(len(staged.name), 120)
        self.assertTrue(staged.name.endswith(".pdf"))
        self.assertEqual(self.erp.passes[self.PASS_NAME]["status"], "Sent")


class TestForgeFailures(ForgeTestBase):
    def test_station_error_marker_fails_pass(self):
        self.poll()
        self.station_output(b"", error_text="input file format is not supported")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("processing station reported an error", row["error"])
        self.assertIn("input file format is not supported", row["error"])
        self.assertFalse((self.kreativ / "graphics_prepared.pdf").exists())
        self.assertEqual(self.src.read_bytes(), GOOD)
        stages = self.erp.jobs[self.job_name]["stages"]
        self.assertEqual(stages[-1]["state"], "FAILED")
        self.assertIn("input file format is not supported", stages[-1]["log"])
        self.assertEqual(self.staged_entries(), [])

    def test_existing_different_output_is_never_overwritten(self):
        dest = self.kreativ / "graphics_prepared.pdf"
        dest.write_bytes(b"keep me\n")
        self.poll()
        self.station_output(b"%PDF-1.4 new result\n")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("already exists with different content", row["error"])
        self.assertIn("not overwriting", row["error"])
        self.assertEqual(dest.read_bytes(), b"keep me\n")
        self.assertEqual(self.src.read_bytes(), GOOD)
        files = self.erp.jobs[self.job_name]["files"]
        self.assertEqual(len(files), 1)  # no row was added for the rejected result
        self.assertEqual(self.erp.jobs[self.job_name]["stages"][-1]["state"], "FAILED")
        self.assertEqual(self.staged_entries(), [])

    def test_timeout_marks_pass_timed_out(self):
        self.poll()
        old = (datetime.now() - timedelta(minutes=90)).strftime("%Y-%m-%d %H:%M:%S")
        self.erp.passes[self.PASS_NAME]["sent_on"] = old
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Timed out")
        self.assertIn("within 20 minute(s)", row["error"])
        self.assertEqual(self.erp.jobs[self.job_name]["stages"][-1]["state"], "FAILED")
        self.assertEqual(self.staged_entries(), [])

    def test_source_sha_mismatch_fails_before_staging(self):
        self.src.write_bytes(b"changed after the pass was queued\n")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("does not match the SHA-256", row["error"])
        inbox_dir = self.inbox / "prepare"
        staged = [p.name for p in inbox_dir.iterdir()
                  if p.name.startswith(self.PASS_NAME)] if inbox_dir.is_dir() else []
        self.assertEqual(staged, [])
        self.assertEqual(self.erp.jobs[self.job_name]["stages"][-1]["state"], "FAILED")

    def test_row_path_changed_fails(self):
        self.erp.passes[self.PASS_NAME]["source_path"] = str(self.kreativ / "other.pdf")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("path changed", row["error"])
        self.assertEqual(self.staged_entries(), [])

    def test_missing_action_fails(self):
        self.erp.passes[self.PASS_NAME]["action_code"] = "unknown"
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("not configured", row["error"])

    def test_inactive_action_fails(self):
        self.erp.settings["forge_actions"][0]["active"] = 0
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("inactive", row["error"])

    def test_output_name_equal_to_source_is_rejected(self):
        self.erp.settings["forge_actions"][0]["output_suffix"] = ""
        self.poll()
        self.station_output(b"%PDF-1.4 same name\n")
        self.poll()
        row = self.erp.passes[self.PASS_NAME]
        self.assertEqual(row["status"], "Failed")
        self.assertIn("would overwrite the source file", row["error"])
        self.assertEqual(self.src.read_bytes(), GOOD)
        self.assertEqual(self.staged_entries(), [])

    def test_duplicate_active_pass_is_failed_not_run_twice(self):
        self.erp.settings["forge_max_parallel"] = 2
        second = self._pass("FP-2026-00002", creation="2026-12-17 10:00:01")
        self.erp.passes["FP-2026-00002"] = second
        self.poll()
        first_row = self.erp.passes[self.PASS_NAME]
        second_row = self.erp.passes["FP-2026-00002"]
        self.assertEqual(first_row["status"], "Sent")
        self.assertEqual(second_row["status"], "Failed")
        self.assertIn("another Forge pass", second_row["error"])
        self.assertIn(self.PASS_NAME, second_row["error"])
        staged = sorted(p.name for p in (self.inbox / "prepare").iterdir() if p.is_file())
        # Only the first pass is staged (artwork, its job spec and its sidecar
        # ticket); the duplicate is failed before it can stage anything.
        self.assertEqual(staged, [self.PASS_NAME + ".job.json",
                                  self.PASS_NAME + "__graphics.pdf",
                                  self.PASS_NAME + "__ticket.xml"])

    def test_disabled_forge_does_nothing(self):
        self.erp.settings["forge_enabled"] = 0
        result = self.poll()
        self.assertFalse(result["enabled"])
        self.assertEqual(self.erp.passes[self.PASS_NAME]["status"], "Queued")
        self.assertFalse((self.inbox / "prepare").exists())
        self.assertEqual(self.src.read_bytes(), GOOD)


class TestForgeConfig(ForgeTestBase):
    def test_staging_inside_root_is_refused(self):
        settings = dict(self.settings, forge_inbox=str(self.root / "inbox"))
        with self.assertRaises(gf.ForgeConfigError):
            gf.ForgeConfig.load(settings)

    def test_root_and_missing_staging_refused(self):
        with self.assertRaises(gf.ForgeConfigError):
            gf.ForgeConfig.load(dict(self.settings, forge_outbox=str(self.tmp / "nope")))
        with self.assertRaises(gf.ForgeConfigError):
            gf.ForgeConfig.load(dict(self.settings, forge_inbox=str(self.tmp)))

    def test_unsafe_nas_root_refused(self):
        other = self.tmp / "NotTheRoot"
        settings = dict(self.settings, nas_root=str(other))
        with self.assertRaises(gf.ForgeConfigError):
            gf.ForgeConfig.load(settings)

    def test_invalid_action_rows_refused(self):
        for bad in (
            {"code": "Prepare PDF!", "label": "x", "output_suffix": "_p", "active": 1},
            {"code": "prepare", "label": "x", "output_suffix": "a/b", "active": 1},
            {"code": "prepare", "label": "x", "output_suffix": "_p",
             "result_state": "Failed", "active": 1},
        ):
            settings = dict(self.settings, forge_actions=[bad])
            with self.assertRaises(gf.ForgeConfigError):
                gf.ForgeConfig.load(settings)
        dup = [dict(self.action), dict(self.action)]
        with self.assertRaises(gf.ForgeConfigError):
            gf.ForgeConfig.load(dict(self.settings, forge_actions=dup))

    def test_actions_parsed_with_defaults(self):
        cfg = gf.ForgeConfig.load(dict(self.settings, forge_actions=[
            {"code": "Check", "label": "Check file", "active": 1},
        ]))
        self.assertTrue(cfg.enabled)
        self.assertEqual(list(cfg.actions), ["check"])
        a = cfg.actions["check"]
        self.assertEqual(a.result_state, "Converted")
        self.assertTrue(a.active)
        self.assertEqual(cfg.poll_seconds, 1)
        self.assertEqual(cfg.max_parallel, 1)


class TestJobSpecV2(unittest.TestCase):
    """The job spec fields the multi-plate station reads."""

    def build(self, sales_order=None, **job_overrides):
        from forge_job_spec import build_job_spec

        job = {
            "name": "KG2627070043",
            "job_name": "ALOO LELO",
            "customer": "BULLION FLEXI PACK PVT LTD",
            "job_type": "DCRC",
            "design_width": 175.0,
            "design_height": 108.6,
            "repeats": 3.0,
            "steps": 5.0,
            "cylinder_diameter": 172.84,
            "material_width": 525.0,
            "full_width": 720.0,
            "print_on": "Polyester",
            "printing_side": "Reverse",
        }
        job.update(job_overrides)
        return build_job_spec(
            pass_id="FP-1", action_code="process", action_label="Process",
            output_suffix="_processed", result_state="Converted", job=job,
            filename="artwork.pdf", sha256="abc", size=10,
            generated_on="2026-12-17 00:00:00", sales_order=sales_order,
        )

    def so(self, **fields):
        so = {
            "name": "KG2627070043",
            "custom_design_width": 175.0,
            "custom_design_hight": 108.6,
            "custom_repeats": 3.0,
            "custom_steps": 5.0,
            "custom_cylinder_diameter": 172.84,
            "custom_material_width": 525.0,
            "custom_full_width": 720.0,
            "custom_final_height": 543.0,
            "custom_additional_width": 195.0,
            "custom_no_of_cylinders": 1,
            "custom_color_details": [
                {"color_name": "P 3272", "cylinder_no": 6},
            ],
        }
        so.update(fields)
        return so

    def test_final_height_and_additional_width_come_from_the_sales_order(self):
        spec = self.build(self.so())
        self.assertEqual(spec["spec_version"], 2)
        self.assertEqual(spec["sales_order"], "KG2627070043")
        self.assertEqual(spec["circumference_mm"], 543.0)
        self.assertEqual(spec["panel_width_mm"], 525.0)
        self.assertEqual(spec["panel_height_mm"], 543.0)
        self.assertEqual(spec["additional_width_mm"], 195.0)
        self.assertEqual(spec["no_of_cylinders"], 1)
        self.assertEqual(spec["separations"], [
            {"cylinder": 6, "color": "P 3272", "row": 1}])
        self.assertEqual(spec["job_checks"], [])

    def test_circumference_and_additional_width_fall_back_to_the_job_only(self):
        so = self.so(custom_final_height=None, custom_additional_width=None,
                     custom_no_of_cylinders=None)
        spec = self.build(so, no_of_cylinders=4)
        self.assertEqual(spec["circumference_mm"], round(3.1416 * 172.84, 3))
        self.assertEqual(spec["additional_width_mm"], 195.0)
        self.assertEqual(spec["no_of_cylinders"], 4)
        # design height x steps (108.6 x 5 = 543) against pi x diameter (542.994)
        # is within tolerance, so only the cylinder count mismatch is reported
        checks = spec["job_checks"]
        self.assertEqual(len(checks), 1, checks)
        self.assertIn("4 cylinder(s)", checks[0])
        self.assertIn("1 colour row(s)", checks[0])

    def test_colour_rows_are_sorted_by_cylinder_and_empty_rows_are_skipped(self):
        so = self.so(custom_no_of_cylinders=None, custom_color_details=[
            {"color_name": "YELLOW", "cylinder_no": 7},
            {"color_name": "", "cylinder_no": None},
            {"color_name": "BLACK", "cylinder_no": 1},
            {"color_name": "SP GREEN", "cylinder_no": 3},
        ])
        spec = self.build(so)
        self.assertEqual(spec["separations"], [
            {"cylinder": 1, "color": "BLACK", "row": 3},
            {"cylinder": 3, "color": "SP GREEN", "row": 4},
            {"cylinder": 7, "color": "YELLOW", "row": 1},
        ])
        self.assertEqual(spec["job_checks"], [])

    def test_a_colour_row_without_a_cylinder_keeps_none_and_is_reported(self):
        so = self.so(custom_color_details=[
            {"color_name": "CYAN", "cylinder_no": None},
            {"color_name": "MAGENTA", "cylinder_no": 2},
        ])
        spec = self.build(so)
        # rows with a cylinder come first; a row without one stays listed
        self.assertEqual(spec["separations"][0],
                         {"cylinder": 2, "color": "MAGENTA", "row": 2})
        self.assertEqual(spec["separations"][1],
                         {"cylinder": None, "color": "CYAN", "row": 1})
        checks = " | ".join(spec["job_checks"])
        self.assertIn("colour row 1 (CYAN) has no cylinder number", checks)
        self.assertIn("2 colour row(s)", checks)

    def test_an_orphan_colour_row_is_reported(self):
        so = self.so(custom_no_of_cylinders=None, custom_color_details=[
            {"color_name": "", "cylinder_no": 4},
            {"color_name": "CYAN", "cylinder_no": 1},
        ])
        spec = self.build(so)
        self.assertEqual(len(spec["separations"]), 1)
        self.assertIn("colour row 1 has a cylinder number but no colour name",
                      " | ".join(spec["job_checks"]))

    def test_a_sales_order_without_colour_rows_is_reported_not_guessed(self):
        so = self.so(custom_no_of_cylinders=None, custom_color_details=[])
        spec = self.build(so)
        self.assertEqual(spec["separations"], [])
        checks = " | ".join(spec["job_checks"])
        self.assertIn("no colour rows", checks)
        # without a sales order document there is nothing to report
        self.assertEqual(self.build(None)["job_checks"], [])

    def test_panel_rules_are_reported_not_corrected(self):
        so = self.so(custom_final_height=520.0, custom_no_of_cylinders=None,
                     custom_color_details=[
                         {"color_name": "CYAN", "cylinder_no": 1}])
        spec = self.build(so, repeats=3.5)
        checks = " | ".join(spec["job_checks"])
        self.assertIn("repeats 3.5 is not a whole number", checks)
        self.assertIn("design tile repeated 5 time(s) around is 543 mm", checks)
        self.assertIn("cylinder circumference is 520 mm", checks)
        self.assertIn("is not pi x the cylinder diameter", checks)
        # the spec keeps the values the sales order holds
        self.assertEqual(spec["repeats"], 3.5)
        self.assertEqual(spec["circumference_mm"], 520.0)
        self.assertEqual(spec["panel_height_mm"], 520.0)

    def test_a_whole_number_of_tiles_and_a_matching_panel_are_accepted(self):
        so = self.so(custom_design_width=175.0, custom_design_hight=108.6,
                     custom_repeats=3.0, custom_steps=5.0,
                     custom_cylinder_diameter=172.84, custom_final_height=543.0)
        spec = self.build(so)
        self.assertEqual(spec["job_checks"], [])
        self.assertEqual(spec["panel_width_mm"], 525.0)
        self.assertEqual(spec["panel_height_mm"], 543.0)


class TestForgeSchemaPlan(unittest.TestCase):
    def _existing(self):
        return [
            {"fieldname": "sb_nas", "fieldtype": "Section Break", "label": "NAS", "idx": 1},
            {"fieldname": "nas_root", "fieldtype": "Data", "label": "NAS root", "idx": 2},
            {"fieldname": "sb_erp", "fieldtype": "Section Break", "label": "ERP", "idx": 3},
            {"fieldname": "erp_url", "fieldtype": "Data", "label": "ERP URL", "idx": 4},
            {"fieldname": "sb_worker", "fieldtype": "Section Break", "label": "Worker", "idx": 5},
            {"fieldname": "worker_enabled", "fieldtype": "Check", "label": "Worker enabled", "idx": 6},
            {"fieldname": "sb_ae", "fieldtype": "Section Break",
             "label": "Esko Automation Engine", "idx": 7},
            {"fieldname": "ae_enabled", "fieldtype": "Check", "label": "AE enabled", "idx": 8},
            {"fieldname": "ae_host", "fieldtype": "Data", "label": "AE host", "idx": 9},
            {"fieldname": "col_break_sb_ae", "fieldtype": "Column Break", "label": "", "idx": 10},
            {"fieldname": "ae_ticket", "fieldtype": "Data", "label": "AE ticket name", "idx": 11},
            {"fieldname": "sb_nav", "fieldtype": "Section Break", "label": "Navigator", "idx": 12},
            {"fieldname": "navigator_enabled", "fieldtype": "Check",
             "label": "Navigator enabled", "idx": 13},
            {"fieldname": "sb_rules", "fieldtype": "Section Break", "label": "Shop rules", "idx": 14},
            {"fieldname": "rules_verified", "fieldtype": "Check",
             "label": "Shop rules verified by the plant", "idx": 15},
        ]

    def test_blank_ae_placeholders_are_replaced_by_forge_block(self):
        values = {"ae_enabled": 0, "ae_host": None, "ae_ticket": ""}
        plan = schema.plan_settings_fields(self._existing(), values)
        names = plan["field_order"]
        for old in ("sb_ae", "ae_enabled", "ae_host", "col_break_sb_ae", "ae_ticket"):
            self.assertNotIn(old, names)
        for n in schema.FORGE_BLOCK_NAMES:
            self.assertIn(n, names)
        # Forge block sits between Worker and Navigator, in canonical order.
        self.assertLess(names.index("worker_enabled"), names.index("sb_forge"))
        self.assertLess(names.index("forge_worker_error"), names.index("sb_nav"))
        start = names.index("sb_forge")
        self.assertEqual(names[start:start + len(schema.FORGE_BLOCK_NAMES)],
                         schema.FORGE_BLOCK_NAMES)
        self.assertEqual([f["idx"] for f in plan["fields"]],
                         list(range(1, len(plan["fields"]) + 1)))
        self.assertEqual(plan["removed"], ["sb_ae", "ae_enabled", "ae_host",
                                           "col_break_sb_ae", "ae_ticket"])

    def test_plan_is_idempotent(self):
        values = {"ae_enabled": 0}
        first = schema.plan_settings_fields(self._existing(), values)
        second = schema.plan_settings_fields(first["fields"], values)
        self.assertEqual(second["added"], [])
        self.assertEqual(second["removed"], [])
        self.assertEqual(second["field_order"], first["field_order"])
        # Existing Forge field definitions are preserved, not duplicated.
        self.assertEqual(len(second["fields"]), len(first["fields"]))

    def test_filled_ae_placeholder_blocks_removal(self):
        with self.assertRaises(ValueError) as ctx:
            schema.plan_settings_fields(self._existing(), {"ae_host": "10.0.0.5"})
        self.assertIn("ae_host", str(ctx.exception))
        with self.assertRaises(ValueError):
            schema.plan_settings_fields(self._existing(), {"ae_enabled": 1})

    def test_forge_schema_has_no_old_engine_names(self):
        docs = [schema.FORGE_ACTION, schema.FORGE_PASS]
        blobs = []
        for doc in docs:
            for f in doc["fields"]:
                blobs.append(f.get("label") or "")
                if f.get("fieldtype") == "Select":
                    blobs.append(f.get("options") or "")
        for f in schema.FORGE_BLOCK:
            blobs.append(f.get("label") or "")
        joined = "\n".join(blobs)
        for banned in ("Esko", " esk", "AE ", " AE", "Automation Engine"):
            self.assertNotIn(banned.lower(), joined.lower(), banned)
        for doc in docs:
            fields = [f["fieldname"] for f in doc["fields"]]
            self.assertEqual(len(fields), len(set(fields)), doc["name"])

    def test_pass_and_action_model_matches_worker_contract(self):
        action_fields = {f["fieldname"] for f in schema.FORGE_ACTION["fields"]}
        for key in ("code", "label", "engine_workflow", "output_suffix",
                    "result_state", "active"):
            self.assertIn(key, action_fields)
        pass_fields = {f["fieldname"] for f in schema.FORGE_PASS["fields"]}
        for key in gf.PASS_FIELDS:
            if key in ("name", "creation", "modified"):
                continue
            self.assertIn(key, pass_fields, key)
        statuses = next(f["options"] for f in schema.FORGE_PASS["fields"]
                        if f["fieldname"] == "status").split("\n")
        for status in (gf.STATUS_QUEUED, gf.STATUS_SENT, gf.STATUS_WORKING,
                       gf.STATUS_DONE, gf.STATUS_FAILED, gf.STATUS_TIMED_OUT):
            self.assertIn(status, statuses)
        settings_names = {f["fieldname"] for f in schema.FORGE_BLOCK}
        for key in ("forge_enabled", "forge_station", "forge_inbox", "forge_outbox",
                    "forge_poll_seconds", "forge_timeout_minutes",
                    "forge_stable_seconds", "forge_max_parallel", "forge_actions",
                    "forge_worker_version", "forge_worker_host",
                    "forge_worker_last_seen", "forge_worker_error"):
            self.assertIn(key, settings_names)
        table = next(f for f in schema.FORGE_BLOCK if f["fieldname"] == "forge_actions")
        self.assertEqual(table["fieldtype"], "Table")
        self.assertEqual(table["options"], "Forge Action")


class TestForgePermissions(unittest.TestCase):
    def test_forge_pass_roles_cover_all_job_editors(self):
        perms = {p["role"]: p for p in schema.FORGE_PASS["permissions"]}
        for role in ("Gravure Intake", "Gravure Prepress", "Gravure Imaging",
                     "Gravure QC", "Gravure CS", "Gravure Engraving"):
            self.assertIn(role, perms)
            self.assertEqual(perms[role].get("read"), 1, role)
            self.assertEqual(perms[role].get("create"), 1, role)
            self.assertEqual(perms[role].get("write"), 1, role)
        self.assertEqual(perms["Gravure Worker"].get("create"), 1)
        self.assertEqual(perms["Gravure Worker"].get("read"), 1)
        self.assertEqual(perms["Gravure Viewer"].get("read"), 1)
        self.assertFalse(perms["Gravure Viewer"].get("create"))
        self.assertFalse(perms["Gravure Viewer"].get("write"))

    def test_settings_read_permissions_are_additive_and_idempotent(self):
        existing = [{"role": "Gravure Intake", "read": 1, "write": 1,
                     "create": 1, "delete": 1, "share": 1}]
        plan = schema.plan_settings_permissions(existing)
        self.assertEqual(plan["added"], list(schema.SETTINGS_READ_ROLES))
        by_role = {p["role"]: p for p in plan["permissions"]}
        for role in schema.SETTINGS_READ_ROLES:
            row = by_role[role]
            self.assertEqual(row["read"], 1, role)
            for denied in ("write", "create", "delete", "share", "report", "export"):
                self.assertEqual(row[denied], 0, f"{role}.{denied}")
        # Existing permission rows are preserved, not rewritten.
        self.assertEqual(by_role["Gravure Intake"]["share"], 1)
        self.assertEqual(by_role["Gravure Intake"]["delete"], 1)

        again = schema.plan_settings_permissions(plan["permissions"])
        self.assertEqual(again["added"], [])
        self.assertEqual(again["permissions"], plan["permissions"])
        self.assertEqual(len(again["permissions"]), len(plan["permissions"]))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    unittest.main(verbosity=2)
