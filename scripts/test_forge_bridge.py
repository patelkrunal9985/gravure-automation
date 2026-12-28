#!/usr/bin/env python3
"""Offline tests for the Forge station bridge.

No ERP, no NAS, no workflow engine: a temp folder, a fake ERPNext client and
the real bridge code.

Run:  python scripts/test_forge_bridge.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "station"))
sys.path.insert(0, str(ROOT / "worker"))

import forge_bridge  # noqa: E402
from forge_job_spec import build_job_spec  # noqa: E402


PASS_ID = "FP-2026-0003031"
STAGED_NAME = f"{PASS_ID}__KG2627070276.pdf"


class FakeErp:
    """A very small stand-in for the read-only ERPNext client."""

    def __init__(self, job: dict | None = None, action: dict | None = None):
        self.job = job if job is not None else {
            "name": "KG2627070043",
            "job_name": "VENUSIA CARAPLUS LOTION 100 ML-SALES PACK",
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
        self.action_row = action if action is not None else {
            "code": "process",
            "label": "Process",
            "output_suffix": "_processed",
            "result_state": "Converted",
            "active": 1,
        }
        self.pass_doc_value = {
            "name": PASS_ID,
            "job": "KG2627070043",
            "source_filename": "KG2627070276.pdf",
            "source_sha256": "abc123",
            "source_size": 75025,
            "action_code": "process",
            "action_label": "Process",
            "modified": "2026-12-17 19:50:42.000000",
        }

    def pass_doc(self, name: str) -> dict:
        return dict(self.pass_doc_value) if name == PASS_ID else {}

    def job_doc(self, name: str) -> dict:
        return dict(self.job) if name == self.job.get("name") else {}

    def action(self, code: str) -> dict:
        return dict(self.action_row) if code.lower() == self.action_row["code"].lower() else {}


class BridgeTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="forge-bridge-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self.nas_inbox = self.tmp / "nas" / "inbox"
        self.nas_outbox = self.tmp / "nas" / "outbox"
        self.local_root = self.tmp / "local"
        for folder in (self.nas_inbox / "process", self.nas_outbox / "process"):
            folder.mkdir(parents=True)

        self.staged = self.nas_inbox / "process" / STAGED_NAME
        self.staged.write_bytes(b"%PDF-1.4 fake artwork")

    def make_bridge(self, fallback: bool = False, grace: float = 45,
                    extra: dict | None = None) -> "forge_bridge.Bridge":
        config = {
            "enabled": True,
            "nas_inbox_root": str(self.nas_inbox),
            "nas_outbox_root": str(self.nas_outbox),
            "local_root": str(self.local_root),
            "state_file": str(self.tmp / "state.json"),
            "log_file": str(self.tmp / "events.jsonl"),
            "poll_seconds": 1,
            "keep_local_files": False,
            "erp_fallback": {
                "enabled": fallback,
                "site": "https://example.invalid",
                "credentials_file": str(self.tmp / "missing.env"),
                "grace_seconds": grace,
            },
        }
        if extra:
            config.update(extra)
        bridge = forge_bridge.Bridge(config)
        bridge.prepare()
        return bridge

    def age_the_staged_file(self, seconds: float) -> None:
        stamp = time.time() - seconds
        os.utime(self.staged, (stamp, stamp))


class TestIntake(BridgeTestBase):
    def test_a_file_without_a_spec_waits_for_the_worker(self):
        bridge = self.make_bridge(fallback=False)
        self.assertEqual(bridge.staged_files(), [])

    def test_the_workers_own_spec_is_used(self):
        spec = self.nas_inbox / "process" / f"{PASS_ID}.job.json"
        spec.write_text(json.dumps({"pass_id": PASS_ID, "action_code": "process"}),
                        encoding="utf-8")
        bridge = self.make_bridge(fallback=False)
        found = bridge.staged_files()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][1], PASS_ID)
        self.assertEqual([s.name for s in found[0][3]], [spec.name])

        bridge.intake()
        local = bridge.local_inbox / "process" / STAGED_NAME
        self.assertTrue(local.is_file())
        self.assertTrue((bridge.local_inbox / "process" / f"{PASS_ID}.job.json").is_file())
        self.assertEqual(bridge.state[PASS_ID]["state"], "staged")

    def test_the_parameter_ticket_is_copied_but_never_launched(self):
        spec = self.nas_inbox / "process" / f"{PASS_ID}.job.json"
        spec.write_text(json.dumps({"pass_id": PASS_ID, "action_code": "process"}),
                        encoding="utf-8")
        ticket = self.nas_inbox / "process" / f"{PASS_ID}__ticket.xml"
        ticket.write_text("<forge-ticket/>", encoding="utf-8")

        bridge = self.make_bridge(fallback=False)
        found = bridge.staged_files()
        # only the artwork is a candidate; the ticket is a sidecar
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][2], self.staged)

        bridge.intake()
        local_dir = bridge.local_inbox / "process"
        self.assertTrue((local_dir / STAGED_NAME).is_file())
        self.assertTrue((local_dir / f"{PASS_ID}.job.json").is_file())
        self.assertTrue((local_dir / f"{PASS_ID}__ticket.xml").is_file())

        # and the local copies are gone after the delivery
        bridge.state[PASS_ID]["state"] = "delivered"
        bridge.cleanup(PASS_ID, bridge.state[PASS_ID])
        self.assertFalse((local_dir / STAGED_NAME).exists())
        self.assertFalse((local_dir / f"{PASS_ID}.job.json").exists())
        self.assertFalse((local_dir / f"{PASS_ID}__ticket.xml").exists())

    def test_a_non_artwork_file_is_ignored(self):
        note = self.nas_inbox / "process" / f"{PASS_ID}__notes.txt"
        note.write_text("not artwork", encoding="utf-8")
        bridge = self.make_bridge(fallback=False)
        self.assertEqual(bridge.staged_files(), [])

    def test_the_fallback_waits_for_the_grace_period(self):
        bridge = self.make_bridge(fallback=True, grace=120)
        self.age_the_staged_file(10)
        self.assertEqual(bridge.staged_files(), [])

    def test_the_fallback_builds_the_spec_from_erp(self):
        bridge = self.make_bridge(fallback=True, grace=45)
        self.age_the_staged_file(120)
        bridge._erp = FakeErp()
        found = bridge.staged_files()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0][3], [])

        bridge.intake()
        local_spec = bridge.local_inbox / "process" / f"{PASS_ID}.job.json"
        self.assertTrue(local_spec.is_file())
        spec = json.loads(local_spec.read_text(encoding="utf-8"))
        self.assertEqual(spec["pass_id"], PASS_ID)
        self.assertEqual(spec["action_code"], "process")
        self.assertEqual(spec["output_suffix"], "_processed")
        self.assertEqual(spec["result_state"], "Converted")
        self.assertEqual(spec["job"], "KG2627070043")
        self.assertAlmostEqual(spec["target_width_mm"], 175.0)
        self.assertAlmostEqual(spec["target_height_mm"], 108.6)
        self.assertEqual(spec["source_filename"], "KG2627070276.pdf")
        self.assertEqual(spec["source_sha256"], "abc123")

    def test_the_fallback_spec_matches_the_worker_builder(self):
        bridge = self.make_bridge(fallback=True, grace=45)
        bridge._erp = FakeErp()
        spec = bridge.build_spec(PASS_ID, "process", self.staged)
        expected = build_job_spec(
            pass_id=PASS_ID,
            action_code="process",
            action_label="Process",
            output_suffix="_processed",
            result_state="Converted",
            job=dict(FakeErp().job, name="KG2627070043"),
            filename="KG2627070276.pdf",
            sha256="abc123",
            size=75025,
            generated_on="2026-12-17 19:50:42.000000",
        )
        self.assertEqual(spec, expected)

    def test_the_fallback_does_not_guess_a_missing_job(self):
        bridge = self.make_bridge(fallback=True, grace=45)
        bridge._erp = FakeErp()
        bridge._erp.pass_doc_value = {"name": PASS_ID}
        with self.assertRaises(forge_bridge.ErpReadError):
            bridge.build_spec(PASS_ID, "process", self.staged)

    def test_an_erp_failure_leaves_the_pass_alone(self):
        bridge = self.make_bridge(fallback=True, grace=45)
        self.age_the_staged_file(120)
        bridge._erp = FakeErp()
        bridge._erp.pass_doc_value = {"name": PASS_ID}

        class Broken:
            def pass_doc(self, name):
                raise forge_bridge.ErpReadError("ERPNext is not reachable")

        bridge._erp = Broken()
        bridge.intake()
        self.assertNotIn(PASS_ID, bridge.state)
        self.assertFalse((bridge.local_inbox / "process" / f"{PASS_ID}.job.json").exists())


class TestFileRules(BridgeTestBase):
    def test_a_different_file_is_never_overwritten(self):
        bridge = self.make_bridge()
        target = self.tmp / "target.bin"
        target.write_bytes(b"someone else's file")
        with self.assertRaises(FileExistsError):
            bridge.copy_verified(self.staged, target)
        self.assertEqual(target.read_bytes(), b"someone else's file")

    def test_the_same_file_is_accepted(self):
        bridge = self.make_bridge()
        target = self.tmp / "target.bin"
        target.write_bytes(self.staged.read_bytes())
        self.assertEqual(bridge.copy_verified(self.staged, target), "identical")

    def test_the_state_file_survives_a_restart(self):
        bridge = self.make_bridge()
        bridge.state = {PASS_ID: {"state": "delivered"}}
        bridge._save_state()
        again = self.make_bridge()
        self.assertIn(PASS_ID, again.state)

    def test_a_copy_that_does_not_fit_is_refused(self):
        # A gigabyte artwork needs its own size free on the station.
        bridge = self.make_bridge()
        big = self.tmp / "big.bin"
        big.write_bytes(b"x" * 4096)
        original = forge_bridge.shutil.disk_usage

        def no_space(path):
            usage = original(path)
            return type("Usage", (), {"total": usage.total,
                                     "used": usage.used,
                                     "free": 1024})()

        forge_bridge.shutil.disk_usage = no_space
        try:
            with self.assertRaises(OSError) as caught:
                bridge.copy_verified(big, self.tmp / "copy.bin")
        finally:
            forge_bridge.shutil.disk_usage = original
        self.assertIn("not enough free space", str(caught.exception))
        self.assertFalse((self.tmp / "copy.bin").exists())


class TestDelivery(BridgeTestBase):
    def _local_pass_files(self, bridge):
        in_dir = bridge.local_inbox / "process"
        out_dir = bridge.local_outbox / "process"
        in_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        (in_dir / STAGED_NAME).write_bytes(b"%PDF-1.4 fake artwork")
        (in_dir / f"{PASS_ID}.job.json").write_text("{}", encoding="utf-8")
        (in_dir / f"{PASS_ID}__ticket.xml").write_text("<forge-ticket/>", encoding="utf-8")
        (out_dir / f"{PASS_ID}.done").write_text("ok", encoding="utf-8")
        (out_dir / f"{PASS_ID}__KG2627070276_processed.pdf").write_bytes(b"%PDF-1.4 output")
        return in_dir, out_dir

    def test_a_slow_task_is_waited_for_instead_of_being_failed_or_relaunched(self):
        bridge = self.make_bridge(extra={
            "max_attempts": 1,
            "result_timeout_seconds": 900,
        })
        in_dir, out_dir = self._local_pass_files(bridge)
        (out_dir / f"{PASS_ID}.done").unlink()
        (out_dir / f"{PASS_ID}__KG2627070276_processed.pdf").unlink()
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "running",
            "attempts": 1,
            "started": forge_bridge.now(),
            "updated": forge_bridge.now(),
        }
        bridge._save_state()

        record = bridge.state[PASS_ID]
        bridge.deliver(PASS_ID, record)

        self.assertEqual(record["state"], "staged")
        self.assertEqual(record["attempts"], 1)
        self.assertNotIn("reason", record)
        self.assertIn("next_attempt", record)
        self.assertTrue((in_dir / STAGED_NAME).exists())

        # The marker arrives before the result timeout: the next poll delivers
        # the result without launching the task a second time.
        (out_dir / f"{PASS_ID}.done").write_text("ok", encoding="utf-8")
        (out_dir / f"{PASS_ID}__KG2627070276_processed.pdf").write_bytes(
            b"%PDF-1.4 output")
        with mock.patch.object(forge_bridge.subprocess, "Popen") as popen:
            bridge.poll()
        self.assertFalse(popen.called)
        self.assertEqual(record["state"], "delivered")
        self.assertEqual(record["attempts"], 1)

    def test_a_missing_marker_times_out_with_gravure_automation_wording(self):
        bridge = self.make_bridge(extra={
            "max_attempts": 1,
            "result_timeout_seconds": 900,
        })
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "staged",
            "attempts": 1,
            "started": "2020-01-01T00:00:00Z",
            "next_attempt": "2020-01-01T00:15:00Z",
            "updated": forge_bridge.now(),
        }
        bridge._save_state()

        with mock.patch.object(forge_bridge.subprocess, "Popen") as popen:
            bridge.poll()

        self.assertFalse(popen.called)
        record = bridge.state[PASS_ID]
        self.assertEqual(record["state"], "failed")
        self.assertIn("Gravure Automation", record["reason"])
        self.assertNotIn("Automation Engine", record["reason"])
        marker = self.nas_outbox / "process" / f"{PASS_ID}.error"
        self.assertTrue(marker.is_file())
        self.assertIn("Gravure Automation", marker.read_text(encoding="utf-8"))
        self.assertNotIn("Automation Engine", marker.read_text(encoding="utf-8"))

    def test_a_marker_that_arrives_while_waiting_for_retry_is_delivered_without_relaunch(self):
        bridge = self.make_bridge()
        in_dir, out_dir = self._local_pass_files(bridge)
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "staged",
            "attempts": 1,
            "next_attempt": "2099-01-01T00:00:00Z",
            "updated": forge_bridge.now(),
        }
        bridge._save_state()

        result = bridge.poll()

        record = bridge.state[PASS_ID]
        self.assertEqual(record["state"], "delivered")
        self.assertEqual(record["attempts"], 1)
        self.assertTrue(record.get("cleanup_done"))
        self.assertEqual(result["running"], [])
        delivered = self.nas_outbox / "process"
        self.assertTrue((delivered / f"{PASS_ID}.done").is_file())
        self.assertTrue((delivered / f"{PASS_ID}__KG2627070276_processed.pdf").is_file())
        self.assertEqual(list(in_dir.iterdir()), [])
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_delivery_copies_the_result_before_the_done_marker(self):
        # The worker finishes a pass as soon as it sees the marker, so the
        # marker must be the last file that reaches the NAS outbox.
        bridge = self.make_bridge()
        in_dir, out_dir = self._local_pass_files(bridge)
        (out_dir / f"{PASS_ID}.report.json").write_text("{}", encoding="utf-8")
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "staged",
            "attempts": 1,
            "updated": forge_bridge.now(),
        }
        bridge._save_state()
        copied = []
        original = bridge.copy_verified

        def record(source, target):
            copied.append(target.name)
            return original(source, target)

        with mock.patch.object(bridge, "copy_verified", side_effect=record):
            bridge.poll()

        pdf = f"{PASS_ID}__KG2627070276_processed.pdf"
        done = f"{PASS_ID}.done"
        self.assertEqual(copied[-1], done)
        self.assertLess(copied.index(pdf), copied.index(done))
        self.assertTrue((self.nas_outbox / "process" / done).is_file())
        self.assertTrue((self.nas_outbox / "process" / pdf).is_file())

    def test_a_copy_in_progress_is_hidden_from_the_worker(self):
        # A half-written staging copy must not start with the pass prefix;
        # otherwise the worker sees it as a finished output and fails when the
        # zero-byte or partial temp file is scanned.
        bridge = self.make_bridge()
        source = self.tmp / "source.bin"
        source.write_bytes(b"result bytes")
        target = self.nas_outbox / "separation" / (
            f"{PASS_ID}__KG2627070276_separation.pdf")
        seen = {}
        real_copy = forge_bridge.shutil.copy2

        def capture(src, dst, *args, **kwargs):
            dst = Path(dst)
            seen["name"] = dst.name
            self.assertTrue(dst.name.startswith("."))
            self.assertFalse(dst.name.startswith(f"{PASS_ID}__"))
            self.assertFalse(target.exists())
            return real_copy(src, dst, *args, **kwargs)

        with mock.patch.object(forge_bridge.shutil, "copy2", side_effect=capture):
            state = bridge.copy_verified(source, target)
        self.assertEqual(state, "copied")
        self.assertEqual(seen["name"], f".{target.name}.part")
        self.assertTrue(target.is_file())
        self.assertEqual([p.name for p in target.parent.iterdir()], [target.name])

    def test_a_failed_copy_leaves_no_temp_file(self):
        bridge = self.make_bridge()
        source = self.tmp / "source.bin"
        source.write_bytes(b"result bytes")
        target = self.tmp / "out" / "file.bin"

        def fail(src, dst, *args, **kwargs):
            Path(dst).write_bytes(b"partial")
            raise OSError("disk full")

        with mock.patch.object(forge_bridge.shutil, "copy2", side_effect=fail):
            with self.assertRaises(OSError):
                bridge.copy_verified(source, target)
        self.assertFalse(target.exists())
        self.assertEqual(list(target.parent.iterdir()), [])

    def test_cleanup_is_retried_when_a_local_file_was_locked(self):
        bridge = self.make_bridge()
        in_dir, out_dir = self._local_pass_files(bridge)
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "delivered",
            "updated": forge_bridge.now(),
        }
        def locked(self, *args, **kwargs):
            raise PermissionError(13, "locked by another process", str(self))

        with mock.patch.object(Path, "unlink", locked):
            bridge.retry_cleanup()
            self.assertFalse(bridge.state[PASS_ID].get("cleanup_done"))
            self.assertTrue((in_dir / STAGED_NAME).exists())

        bridge.retry_cleanup()
        self.assertTrue(bridge.state[PASS_ID].get("cleanup_done"))
        self.assertEqual(list(in_dir.iterdir()), [])
        self.assertEqual(list(out_dir.iterdir()), [])

    def test_a_running_pass_is_queued_again_after_a_bridge_restart(self):
        bridge = self.make_bridge()
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "running",
            "attempts": 1,
            "updated": forge_bridge.now(),
        }
        bridge._save_state()

        again = self.make_bridge()

        record = again.state[PASS_ID]
        self.assertEqual(record["state"], "staged")
        self.assertEqual(record["attempts"], 1)
        self.assertIn("next_attempt", record)
        self.assertNotIn(PASS_ID, again.running)

    def test_a_marker_left_by_an_earlier_task_is_not_processed_twice(self):
        # After a cold-start retry was queued, the first task finished and
        # wrote its marker. The next poll delivers it before the retry time.
        bridge = self.make_bridge()
        in_dir, out_dir = self._local_pass_files(bridge)
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "process",
            "source": STAGED_NAME,
            "state": "staged",
            "attempts": 1,
            "next_attempt": "2099-01-01T00:00:00Z",
            "updated": forge_bridge.now(),
        }
        bridge._save_state()
        bridge.deliver_ready()
        self.assertEqual(bridge.state[PASS_ID]["state"], "delivered")


class TestSeparationRouting(BridgeTestBase):
    def test_the_action_map_routes_tickets_and_keeps_the_default(self):
        bridge = self.make_bridge(extra={
            "ae_ticket": "swft/FORGE Process",
            "ae_ticket_by_action": {"separation": "swft/FORGE Separation"},
        })
        self.assertEqual(bridge.ticket_for_action("process"), "swft/FORGE Process")
        self.assertEqual(bridge.ticket_for_action("separation"), "swft/FORGE Separation")
        self.assertEqual(bridge.ticket_for_action("unknown"), "swft/FORGE Process")

    def test_the_repo_bridge_config_routes_separation(self):
        config = json.loads(
            (ROOT / "station" / "forge-bridge.json").read_text(encoding="utf-8"))
        self.assertEqual(config["ae_ticket"], "swft/FORGE Process")
        self.assertEqual(config["ae_ticket_by_action"]["separation"],
                         "swft/FORGE Separation")
        self.assertIn("separation", config["source_inventory_actions"])

    def test_a_local_action_is_launched_locally_not_through_ae(self):
        script = self.tmp / "pitstop_gui_check.ps1"
        script.write_text("param($InputPdf)\nexit 0", encoding="utf-8")
        bridge = self.make_bridge(extra={
            "local_actions": {
                "separation": {
                    "script": str(script),
                    "powershell": "powershell.exe",
                    "python": "python",
                    "checker": "x",
                    "profiles": "y",
                    "separation_timeout_seconds": 7200,
                }
            }
        })
        in_dir = bridge.local_inbox / "separation"
        in_dir.mkdir(parents=True, exist_ok=True)
        (in_dir / STAGED_NAME).write_bytes(b"%PDF-1.4 fake artwork")
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "separation",
            "source": STAGED_NAME,
            "state": "staged",
            "updated": forge_bridge.now(),
        }
        bridge._save_state()
        process = mock.Mock()
        process.poll.return_value = None
        process.pid = 1234
        with mock.patch.object(forge_bridge.subprocess, "Popen",
                               return_value=process) as popen:
            bridge.launch()
        # launch_local builds its own command; the script path must be in it
        command = popen.call_args[0][0]
        self.assertIn(str(script), command)
        self.assertIn("-SeparateChannels", command)
        self.assertEqual(bridge.state[PASS_ID]["state"], "running")
        self.assertEqual(bridge.state[PASS_ID]["runner"], "local")
        self.assertEqual(bridge.state[PASS_ID]["local_pid"], 1234)

    def test_a_local_action_uses_its_own_timeout_for_the_result_deadline(self):
        script = self.tmp / "pitstop_gui_check.ps1"
        script.write_text("param($InputPdf)\nexit 0", encoding="utf-8")
        bridge = self.make_bridge(extra={
            "result_timeout_seconds": 900,
            "local_actions": {
                "separation": {
                    "script": str(script),
                    "powershell": "powershell.exe",
                    "python": "python",
                    "checker": "x",
                    "profiles": "y",
                    "separation_timeout_seconds": 7200,
                }
            }
        })
        self.assertEqual(bridge.action_timeout("separation"), 7200.0)
        self.assertEqual(bridge.action_timeout("process"), 900.0)

    def test_a_restarted_bridge_stops_a_leftover_local_process_and_retries(self):
        script = self.tmp / "pitstop_gui_check.ps1"
        script.write_text("param($InputPdf)\nexit 0", encoding="utf-8")
        bridge = self.make_bridge(extra={
            "local_actions": {
                "separation": {
                    "script": str(script),
                    "powershell": "powershell.exe",
                    "python": "python",
                    "checker": "x",
                    "profiles": "y",
                    "separation_timeout_seconds": 7200,
                }
            }
        })
        bridge.state[PASS_ID] = {
            "pass_id": PASS_ID,
            "action": "separation",
            "source": STAGED_NAME,
            "state": "running",
            "attempts": 1,
            "local_pid": 12345,
            "started": forge_bridge.now(),
            "updated": forge_bridge.now(),
        }
        bridge._save_state()
        killed = []
        real_taskkill = forge_bridge.subprocess.run

        def capture(cmd, **kwargs):
            killed.append(cmd)
            return mock.Mock(returncode=0)

        with mock.patch.object(forge_bridge.subprocess, "run", side_effect=capture):
            again = self.make_bridge(extra={
                "local_actions": bridge.local_actions,
                "result_timeout_seconds": 900,
            })
        self.assertTrue(any("12345" in c for c in killed))
        record = again.state[PASS_ID]
        self.assertEqual(record["state"], "staged")
        self.assertEqual(record["attempts"], 1)
        self.assertNotIn("local_pid", record)
        self.assertNotIn(PASS_ID, again.running)

    def test_separation_intake_writes_the_source_inventory_and_cleanup_removes_it(self):
        nas_action = self.nas_inbox / "separation"
        nas_action.mkdir(parents=True)
        staged = nas_action / STAGED_NAME
        temp_pdf = self.tmp / "small.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        with temp_pdf.open("wb") as handle:
            writer.write(handle)
        shutil.copy2(temp_pdf, staged)
        spec = {
            "pass_id": PASS_ID, "action_code": "separation",
            "action_label": "Separation", "output_suffix": "_separation",
            "result_state": "Converted", "source_filename": "KG2627070276.pdf",
        }
        (nas_action / f"{PASS_ID}.job.json").write_text(
            json.dumps(spec), encoding="utf-8")

        bridge = self.make_bridge(extra={"source_inventory_actions": ["separation"]})
        found = bridge.staged_files()
        self.assertEqual([(a, p) for a, p, _f, _s in found],
                         [("separation", PASS_ID)])
        bridge.intake()

        local_dir = bridge.local_inbox / "separation"
        inventory_path = local_dir / f"{PASS_ID}.source.json"
        self.assertTrue((local_dir / STAGED_NAME).is_file())
        self.assertTrue(inventory_path.is_file())
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        self.assertTrue(inventory["ok"], inventory.get("error"))
        self.assertEqual(inventory["pages"], 1)
        self.assertEqual(inventory["source_size"], staged.stat().st_size)
        self.assertEqual(inventory["source_sha256"],
                         forge_bridge.sha256(staged))

        record = bridge.state[PASS_ID]
        self.assertEqual(record["action"], "separation")
        self.assertEqual(record["state"], "staged")
        self.assertTrue(bridge.cleanup(PASS_ID, record))
        self.assertFalse((local_dir / STAGED_NAME).exists())
        self.assertFalse((local_dir / f"{PASS_ID}.job.json").exists())
        self.assertFalse(inventory_path.exists())

    def test_process_intake_does_not_write_a_source_inventory(self):
        spec = self.nas_inbox / "process" / f"{PASS_ID}.job.json"
        spec.write_text(json.dumps({"pass_id": PASS_ID, "action_code": "process"}),
                        encoding="utf-8")
        bridge = self.make_bridge(extra={"source_inventory_actions": ["separation"]})
        bridge.intake()
        self.assertFalse(
            (bridge.local_inbox / "process" / f"{PASS_ID}.source.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
