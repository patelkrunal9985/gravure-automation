"""Offline test for the read-only NAS discovery scanner.

Uses a temp folder that mimics a job folder. No ERP and no NAS required.
Run:  py scripts/test_nas_discovery.py
"""

import copy
import hashlib
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))

import gravure_worker as gw  # noqa: E402

fail = 0


def check(name, cond, detail=""):
    global fail
    if cond:
        print(f"  OK    {name}")
    else:
        fail += 1
        print(f"  FAIL  {name}  {detail}")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "KGAUTOMATION"
        job = root / "2627" / "July" / "CUST" / "JOB"
        cust = job / "Customer Files"
        krea = job / "Kreativ Files"
        art = job / "Artpro Approved"
        jpg = job / "JPG"
        for d in (cust, krea, art, jpg):
            d.mkdir(parents=True)

        (cust / "a.pdf").write_bytes(b"AAA")
        (cust / "copy.pdf").write_bytes(b"AAA")     # same content as a.pdf
        (cust / "new.jpg").write_bytes(b"BBB")
        (krea / "b.ai").write_bytes(b"CCC")
        (art / "c.pdf").write_bytes(b"DDD")         # Artpro folder (role Artpro JPG)
        (jpg / "d.tif").write_bytes(b"FFF")         # JPG folder
        (cust / "pending.pdf").write_bytes(b"EEE")  # in-flight upload
        (cust / ".x.pdf.part-deadbeef").write_bytes(b"Z")  # leftover temp file

        # Discovery ignores files whose mtime is very recent (still being
        # copied). Age the fixtures so they count as settled.
        settled = time.time() - 3600
        for f in (cust / "a.pdf", cust / "copy.pdf", cust / "new.jpg", krea / "b.ai",
                  art / "c.pdf", jpg / "d.tif", cust / "pending.pdf",
                  cust / ".x.pdf.part-deadbeef"):
            os.utime(f, (settled, settled))

        existing = [
            {"filename": "a.pdf", "state": "Received",
             "full_path": str(cust / "a.pdf"), "sha256": sha(b"AAA")},
            {"filename": "pending.pdf", "state": "Pending", "full_path": ""},
        ]

        print("= 1. First scan")
        rows = gw.scan_folder_for_manual_files(job, existing, root)
        by_name = {r["filename"]: r for r in rows}
        check("found exactly 4 new files", len(rows) == 4, f"got {sorted(by_name)}")
        check("new.jpg picked up", "new.jpg" in by_name)
        check("b.ai picked up", "b.ai" in by_name)
        check("c.pdf picked up (Artpro folder)", "c.pdf" in by_name)
        check("d.tif picked up (JPG folder)", "d.tif" in by_name)
        check("a.pdf (Received) skipped", "a.pdf" not in by_name)
        check("copy.pdf (same sha) skipped", "copy.pdf" not in by_name)
        check("pending.pdf (in-flight) skipped", "pending.pdf" not in by_name)
        check("temp .part- file skipped", ".x.pdf.part-deadbeef" not in by_name)
        check("new.jpg role=Customer", by_name.get("new.jpg", {}).get("role") == "Customer")
        check("b.ai role=Kreativ", by_name.get("b.ai", {}).get("role") == "Kreativ")
        check("c.pdf role=Artpro JPG", by_name.get("c.pdf", {}).get("role") == "Artpro JPG")
        check("c.pdf subfolder=Artpro Approved",
              by_name.get("c.pdf", {}).get("subfolder") == "Artpro Approved")
        check("d.tif role=JPG", by_name.get("d.tif", {}).get("role") == "JPG")
        check("d.tif subfolder=JPG", by_name.get("d.tif", {}).get("subfolder") == "JPG")
        check("state=Manual", all(r["state"] == "Manual" for r in rows))
        check("uploaded_by=UNKNOWN", all(r["uploaded_by"] == "UNKNOWN" for r in rows))
        check("note mentions NAS", all("Found on NAS" in r["note"] for r in rows))
        check("sha256 correct", by_name.get("new.jpg", {}).get("sha256") == sha(b"BBB"))
        check("size correct", by_name.get("new.jpg", {}).get("size") == "3")
        check("subfolder set", by_name.get("b.ai", {}).get("subfolder") == "Kreativ Files")

        print("\n= 2. Second scan is idempotent")
        existing2 = existing + rows
        rows2 = gw.scan_folder_for_manual_files(job, existing2, root)
        check("no new rows on re-scan", rows2 == [], f"got {[r['filename'] for r in rows2]}")

        print("\n= 3. Read-only: files untouched")
        check("a.pdf still there", (cust / "a.pdf").read_bytes() == b"AAA")
        check("c.pdf still there", (art / "c.pdf").read_bytes() == b"DDD")
        check("d.tif still there", (jpg / "d.tif").read_bytes() == b"FFF")
        check("file count unchanged", len(list(cust.iterdir())) == 5)

        print("\n= 3b. Role/folder map matches the 4 live folders")
        check("roles", sorted(gw.ROLE_SUBFOLDER) == ["Artpro JPG", "Customer", "JPG", "Kreativ"],
              str(sorted(gw.ROLE_SUBFOLDER)))
        check("Artpro JPG -> Artpro Approved",
              gw.ROLE_SUBFOLDER.get("Artpro JPG") == "Artpro Approved")
        check("JPG -> JPG", gw.ROLE_SUBFOLDER.get("JPG") == "JPG")
        check("XML gone from roles", "XML" not in gw.ROLE_SUBFOLDER)
        check("discovery covers all 4 folders",
              sorted(gw.DISCOVERY_FOLDER_ROLE) ==
              ["Artpro Approved", "Customer Files", "JPG", "Kreativ Files"],
              str(sorted(gw.DISCOVERY_FOLDER_ROLE)))

        print("\n= 4. Path escape is refused")
        try:
            gw.scan_folder_for_manual_files(root / "..", [], root)
            check("escape refused", False, "no exception")
        except Exception as exc:  # noqa: BLE001
            check("escape refused", "inside" in str(exc).lower() or isinstance(exc, gw.RuleError),
                  str(exc))

        print("\n= 5. discover_manual_files writes only to ERP (fake)")

        class FakeErp:
            def __init__(self, jobs, docs):
                self.jobs = jobs
                self.docs = docs
                self.updates = []
                self.actions = []

            def get_list(self, doctype, fields, filters, limit=0):
                return self.jobs

            def get_doc(self, doctype, name):
                return self.docs[name]

            def update(self, doctype, name, payload):
                self.updates.append((doctype, name, payload))

            def apply_action(self, doctype, name, action):
                self.actions.append((doctype, name, action))

        base_files = [
            {"filename": "a.pdf", "state": "Received",
             "full_path": str(cust / "a.pdf"), "sha256": sha(b"AAA")},
            {"filename": "pending.pdf", "state": "Pending", "full_path": ""},
        ]
        fake = FakeErp(
            jobs=[{"name": "JOB", "job_folder": str(job), "scan_requested": 1}],
            docs={"JOB": {"name": "JOB", "files": list(base_files), "scan_requested": 1,
                          "workflow_state": "Folders Created", "stages": []}},
        )
        w = gw.Worker(fake, root)
        added = w.discover_manual_files()
        check("discover returned 4 added", added == 4, f"got {added}")
        files_updates = [u for u in fake.updates if "files" in u[2]]
        check("one files update", len(files_updates) == 1, f"got {len(fake.updates)} updates")
        if files_updates:
            dt, nm, payload = files_updates[0]
            check("updated Gravure Job JOB", dt == "Gravure Job" and nm == "JOB")
            check("scan_requested cleared", payload.get("scan_requested") == 0)
            check("files grew by 4", len(payload.get("files", [])) == len(base_files) + 4,
                  f"got {len(payload.get('files', []))}")
        check("workflow advanced on first Manual row",
              fake.actions == [("Gravure Job", "JOB", "Receive Artwork")],
              str(fake.actions))
        stages_updates = [u for u in fake.updates if "stages" in u[2]]
        check("stage row 'Files received' recorded", len(stages_updates) == 1)
        if stages_updates:
            st = stages_updates[0][2]["stages"][-1]
            check("stage says found on NAS",
                  "found on NAS" in st.get("log", "") and st.get("stage") == "Files received",
                  str(st))

        print("\n= 6. Job already past Folders Created is NOT moved back")
        fake2 = FakeErp(
            jobs=[{"name": "JOB", "job_folder": str(job), "scan_requested": 0}],
            docs={"JOB": {"name": "JOB", "files": list(base_files), "scan_requested": 0,
                          "workflow_state": "Prepress", "stages": []}},
        )
        w2 = gw.Worker(fake2, root)
        w2.discover_manual_files()
        check("no workflow action from Prepress", fake2.actions == [], str(fake2.actions))

        print("\n= 7. A file still being copied is skipped until it settles")
        inflight = krea / "inflight.pdf"
        inflight.write_bytes(b"INFLIGHT")
        rows_now = gw.scan_folder_for_manual_files(job, existing2, root)
        check("fresh mtime file skipped", "inflight.pdf" not in {r["filename"] for r in rows_now})
        old = time.time() - 3600
        os.utime(inflight, (old, old))
        rows_settled = gw.scan_folder_for_manual_files(job, existing2, root)
        check("settled file picked up", "inflight.pdf" in {r["filename"] for r in rows_settled})

        print("\n= 8. Manual fingerprints are refreshed when the file changed")
        settled_sha = sha(b"INFLIGHT")
        mtime = datetime.fromtimestamp(inflight.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        good_row = {"name": "r_good", "filename": "inflight.pdf", "state": "Manual",
                    "full_path": str(inflight), "sha256": settled_sha,
                    "size": str(inflight.stat().st_size), "uploaded_on": mtime}
        # A mid-copy scan leaves size matching but mtime = the scan time, which
        # is exactly what makes the refresh trigger.
        stale_row = dict(good_row, name="r_stale", sha256="0" * 64,
                         uploaded_on="2026-12-17 11:00:41")
        received_row = dict(good_row, name="r_received", state="Received", sha256="0" * 64)
        missing_row = dict(good_row, name="r_missing", full_path=str(krea / "gone.pdf"))
        # Same size AND same mtime -> trusted without re-reading (documented
        # trade-off, keeps the scanner from hashing every file every minute).
        trusted_row = dict(good_row, name="r_trusted", sha256="0" * 64)
        rows_in = [good_row, stale_row, received_row, missing_row, trusted_row]
        updates = gw.refresh_manual_fingerprints(job, rows_in, root)
        names = {u["name"] for u in updates}
        check("stale Manual row refreshed", "r_stale" in names, str(names))
        check("correct row untouched", "r_good" not in names)
        check("Received row never rewritten", "r_received" not in names)
        check("missing file left alone", "r_missing" not in names)
        check("matching size+mtime is trusted without re-read", "r_trusted" not in names)
        if "r_stale" in names:
            upd = next(u for u in updates if u["name"] == "r_stale")
            check("refresh has the real hash", upd["sha256"] == settled_sha)
            check("refresh has the real mtime", upd["uploaded_on"] == mtime)
        merged = gw._merge_refreshed(rows_in, updates)
        stale_after = next(r for r in merged if r["name"] == "r_stale")
        check("merge replaces the hash", stale_after["sha256"] == settled_sha)
        check("merge keeps other fields", stale_after["filename"] == "inflight.pdf")

        print("\n= 9. discover_manual_files writes the refreshed hash to ERP")
        stale_for_erp = {"name": "row_stale", "filename": "inflight.pdf", "state": "Manual",
                         "full_path": str(inflight), "sha256": "0" * 64,
                         "size": "1", "uploaded_on": "2026-01-01 00:00:00"}
        fake3 = FakeErp(
            jobs=[{"name": "JOB", "job_folder": str(job), "scan_requested": 0}],
            docs={"JOB": {"name": "JOB", "files": [stale_for_erp], "scan_requested": 0,
                          "workflow_state": "Files Received", "stages": []}},
        )
        w3 = gw.Worker(fake3, root)
        w3.discover_manual_files()
        payloads = [u[2] for u in fake3.updates if "files" in u[2]]
        check("files update written for the refresh", len(payloads) >= 1,
              str(len(fake3.updates)))
        if payloads:
            row_after = next(r for r in payloads[-1]["files"] if r["name"] == "row_stale")
            check("ERP got the real hash", row_after["sha256"] == settled_sha)
        check("no workflow action for an already-received job", fake3.actions == [])

        print("\n= 10. A row that Forge adds meanwhile is not dropped")
        # The Forge worker writes a row for the file it produced while the
        # scanner was reading the job. The scanner must not drop that row and
        # must not add a second row for the same file.
        forged = cust / "forged.pdf"
        forged.write_bytes(b"FORGED")
        old = time.time() - 3600
        os.utime(forged, (old, old))

        class RacingErp(FakeErp):
            def __init__(self, jobs, docs):
                super().__init__(jobs, docs)
                self.reads = 0

            def get_doc(self, doctype, name):
                doc = copy.deepcopy(self.docs[name])
                self.reads += 1
                if self.reads > 1:
                    # the Forge row is there now
                    doc["files"].append({
                        "name": "row_forge", "filename": "forged.pdf",
                        "state": "Converted", "full_path": str(forged),
                        "sha256": sha(b"FORGED"), "size": "6",
                    })
                return doc

        racing = RacingErp(
            jobs=[{"name": "JOB", "job_folder": str(job), "scan_requested": 0}],
            docs={"JOB": {"name": "JOB", "files": list(base_files), "scan_requested": 0,
                          "workflow_state": "Prepress", "stages": []}},
        )
        w4 = gw.Worker(racing, root)
        w4.discover_manual_files()
        payloads = [u[2] for u in racing.updates if "files" in u[2]]
        check("discovery wrote the files list", len(payloads) >= 1,
              str(len(racing.updates)))
        if payloads:
            written = payloads[-1]["files"]
            names = [r.get("name") for r in written]
            check("the Forge row survived", "row_forge" in names, str(names))
            check("no second row for the same file",
                  sum(1 for r in written
                      if r.get("full_path") == str(forged)) == 1,
                  str(written))

        print("\n= 11. Missing files: two scans, restore, guards")
        root2 = Path(td) / "KGAUTOMATION2"
        job2 = root2 / "2627" / "July" / "CUST2" / "JOB2"
        jpg2 = job2 / "JPG"
        jpg2.mkdir(parents=True)
        elsewhere = root2 / "2627" / "July" / "OTHER" / "JOB3" / "JPG"
        elsewhere.mkdir(parents=True)

        gone = jpg2 / "gone.jpg"
        gone.write_bytes(b"GONE-SOON")
        old = time.time() - 3600
        os.utime(gone, (old, old))
        row = {"name": "row_gone", "filename": "gone.jpg", "state": "Received",
               "full_path": str(gone), "sha256": sha(b"GONE-SOON")}
        check("present file -> no update",
              gw.scan_missing_files(job2, [row], root2) == [])

        gone.unlink()
        first = gw.scan_missing_files(job2, [row], root2)
        check("first absent scan -> first_seen only", len(first) == 1
              and first[0]["action"] == "first_seen"
              and first[0]["state"] == "Received", str(first))
        if first:
            check("first scan keeps state, stores marker",
                  first[0]["error"].startswith(gw.MISSING_FIRST_PREFIX))
            row_after_first = dict(row, error=first[0]["error"])
            second = gw.scan_missing_files(job2, [row_after_first], root2)
            check("second absent scan -> Missing", len(second) == 1
                  and second[0]["action"] == "marked"
                  and second[0]["state"] == "Missing", str(second))
            row_missing = dict(row_after_first, state="Missing",
                               error=second[0]["error"])
            if second:
                check("Missing note records previous state and path",
                      "(was Received, first absent " in second[0]["error"]
                      and str(gone) in second[0]["error"], second[0]["error"])
            check("third absent scan is idempotent",
                  gw.scan_missing_files(job2, [row_missing], root2) == [])

            gone.write_bytes(b"BACK")
            restored = gw.scan_missing_files(job2, [row_missing], root2)
            check("returning file restored to previous state", len(restored) == 1
                  and restored[0]["action"] == "restored"
                  and restored[0]["state"] == "Received"
                  and restored[0]["error"] == "", str(restored))

        # File returns before the second scan -> marker cleared, still Received.
        gone.unlink()
        row_marker = dict(row, error=f"{gw.MISSING_FIRST_PREFIX}2026-12-25 10:00:00); test")
        gone.write_bytes(b"BACK")
        cleared = gw.scan_missing_files(job2, [row_marker], root2)
        check("returning file clears first-scan marker",
              len(cleared) == 1 and cleared[0]["action"] == "cleared"
              and cleared[0]["state"] == "Received"
              and cleared[0]["error"] == "", str(cleared))

        # A row pointing outside this job folder is never touched.
        other_file = elsewhere / "other.jpg"
        other_row = {"name": "row_other", "filename": "other.jpg", "state": "Received",
                     "full_path": str(other_file), "sha256": "0" * 64}
        check("outside job folder skipped",
              gw.scan_missing_files(job2, [other_row], root2) == [])

        # Non-active states are ignored.
        ignored = [
            {"name": "r_pending", "state": "Pending", "full_path": str(gone)},
            {"name": "r_failed", "state": "Failed", "full_path": str(gone)},
            {"name": "r_super", "state": "Superseded", "full_path": str(gone)},
        ]
        check("Pending/Failed/Superseded ignored",
              gw.scan_missing_files(job2, ignored, root2) == [])

        # If the job folder itself is unavailable, mark nothing Missing.
        check("missing job folder -> no updates",
              gw.scan_missing_files(job2 / "nope", [row], root2) == [])

        print("\n= 12. discover_manual_files writes Missing state and stage to ERP")
        gone2 = jpg2 / "second.jpg"
        gone2.write_bytes(b"SECOND")
        gone2.unlink()
        marker_error = f"{gw.MISSING_FIRST_PREFIX}2026-12-25 10:00:00); marker"
        erp_row = {"name": "row_second", "filename": "second.jpg",
                   "state": "Received", "full_path": str(gone2),
                   "subfolder": "JPG", "error": marker_error,
                   "sha256": sha(b"SECOND")}
        fake5 = FakeErp(
            jobs=[{"name": "JOB2", "job_folder": str(job2), "scan_requested": 0}],
            docs={"JOB2": {"name": "JOB2", "files": [erp_row], "scan_requested": 0,
                           "workflow_state": "Files Received", "stages": []}},
        )
        w5 = gw.Worker(fake5, root2)
        w5.discover_manual_files()
        file_payloads = [u[2] for u in fake5.updates if "files" in u[2]]
        check("Missing state written to ERP", len(file_payloads) == 1
              and file_payloads[0]["files"][0]["state"] == "Missing",
              str(fake5.updates))
        stage_updates = [u[2] for u in fake5.updates if "stages" in u[2]]
        check("File missing stage recorded", len(stage_updates) == 1
              and stage_updates[0]["stages"][-1]["stage"] == "File missing",
              str(stage_updates))
        check("no workflow action on Missing", fake5.actions == [])

    print(f"\n{'ALL PASSED' if not fail else str(fail) + ' FAILED'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
