"""Offline tests for worker 1.4: overwrite in place, Superseded rows,
auto 'Files Received', and --repair-dirs.

No ERP and no NAS required — a fake ERP and a temp folder stand in.
Run:  py scripts/test_worker_overwrite.py
"""

import hashlib
import sys
import tempfile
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


class FakeErp:
    """Minimal stand-in for Erp, enough for process_file / repair_job_dirs."""

    def __init__(self, rows, files_meta, workflow_state="Folders Created"):
        self.rows = rows                  # Gravure File name -> row dict
        self.files_meta = files_meta      # File name -> {"file_url", "file_name"}
        self.bytes = {}                   # file_url -> bytes
        self.workflow_state = workflow_state
        self.stages = []
        self.deleted = []
        self.actions = []
        self.updates = []

    def get_doc(self, doctype, name):
        if doctype == "File":
            return self.files_meta[name]
        if doctype == "Gravure Job":
            files = [dict(v, name=k) for k, v in self.rows.items()]
            return {"workflow_state": self.workflow_state, "files": files,
                    "stages": list(self.stages)}
        raise AssertionError(f"unexpected doctype {doctype}")

    def download(self, url, timeout=300):
        return self.bytes[url]

    def update(self, doctype, name, payload):
        self.updates.append((doctype, name, dict(payload)))
        if doctype == "Gravure File":
            self.rows[name].update(payload)
        elif doctype == "Gravure Job":
            if "stages" in payload:
                self.stages = list(payload["stages"])
            if "files" in payload:
                for r in payload["files"]:
                    self.rows[r["name"]] = r
        else:
            raise AssertionError(f"unexpected update {doctype}")

    def delete_doc(self, doctype, name):
        self.deleted.append((doctype, name))

    def apply_action(self, doctype, name, action):
        self.actions.append((doctype, name, action))
        if doctype == "Gravure Job" and action == "Receive Artwork":
            self.workflow_state = "Files Received"

    def get_list(self, doctype, fields, filters, limit=0):
        if doctype == "Gravure Job":
            folder = self.rows.get("__job_folder__")
            return [{"name": "JOB", "job_folder": folder}] if folder else []
        return []


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "KGAUTOMATION"
        job = root / "2627" / "July" / "CUST" / "JOB"
        jpg = job / "JPG"
        jpg.mkdir(parents=True)

        print("= 1. write_over_file: new file")
        r = gw.write_over_file(jpg, "art.pdf", b"ONE", sha(b"ONE"))
        check("target is exact name", r["target"] == jpg / "art.pdf", str(r["target"]))
        check("previous is None", r["previous"] is None)
        check("sha matches", r["sha256"] == sha(b"ONE"))
        check("no _v2 anywhere", sorted(p.name for p in jpg.iterdir()) == ["art.pdf"],
              str(sorted(p.name for p in jpg.iterdir())))
        check("no temp leftovers", not any(gw.TEMP_MARKER in p.name for p in jpg.iterdir()))

        print("\n= 2. write_over_file: same name is REPLACED in place")
        r2 = gw.write_over_file(jpg, "art.pdf", b"TWO-LONGER", sha(b"TWO-LONGER"))
        check("still one file, no _v2", sorted(p.name for p in jpg.iterdir()) == ["art.pdf"],
              str(sorted(p.name for p in jpg.iterdir())))
        check("content replaced", (jpg / "art.pdf").read_bytes() == b"TWO-LONGER")
        check("previous captured", r2["previous"] is not None and
              r2["previous"]["sha256"] == sha(b"ONE") and r2["previous"]["size"] == 3,
              str(r2["previous"]))
        check("previous has modified time", "modified" in (r2["previous"] or {}))

        print("\n= 3. write_over_file: hash mismatch is reported, not swallowed")
        try:
            gw.write_over_file(jpg, "bad.pdf", b"XYZ", sha(b"OTHER"))
            check("mismatch raises RuleError", False, "no exception")
        except gw.RuleError as exc:
            check("mismatch message says NOT verified", "NOT verified" in str(exc), str(exc))
        check("no temp leftovers after failure",
              not any(gw.TEMP_MARKER in p.name for p in jpg.iterdir()))

        # fresh folder for the process_file tests
        job = root / "2627" / "July" / "CUST" / "JOB2"
        jpg = job / "JPG"
        jpg.mkdir(parents=True)
        (job / "Customer Files").mkdir()
        (job / "Kreativ Files").mkdir()
        (job / "Artpro Approved").mkdir()

        rows = {
            "row-1": {"name": "row-1", "parent": "JOB", "role": "JPG", "state": "Pending",
                      "filename": "art.pdf", "attempts": 0, "version": 1,
                      "erp_file": "FILE-1", "full_path": "", "sha256": "", "note": ""},
        }
        files_meta = {
            "FILE-1": {"file_name": "art.pdf", "file_url": "/private/files/f1"},
            "FILE-2": {"file_name": "art.pdf", "file_url": "/private/files/f2"},
            "FILE-3": {"file_name": "art.pdf", "file_url": "/private/files/f3"},
        }
        erp = FakeErp(rows, files_meta)
        erp.bytes["/private/files/f1"] = b"FIRST VERSION"
        w = gw.Worker(erp, root)

        print("\n= 4. process_file: first upload -> Received, v1, Files Received")
        row = dict(rows["row-1"], job_folder=str(job))
        res = w.process_file(row)
        check("returned received", res == "received", res)
        check("JPG folder has exact name", (jpg / "art.pdf").read_bytes() == b"FIRST VERSION")
        check("no _v files", sorted(p.name for p in jpg.iterdir()) == ["art.pdf"])
        check("row Received", rows["row-1"]["state"] == "Received")
        check("subfolder JPG", rows["row-1"]["subfolder"] == "JPG")
        check("version 1", rows["row-1"]["version"] == 1)
        check("ERP copy deleted", erp.deleted == [("File", "FILE-1")], str(erp.deleted))
        check("workflow advanced", erp.actions == [("Gravure Job", "JOB", "Receive Artwork")],
              str(erp.actions))
        check("state now Files Received", erp.workflow_state == "Files Received")

        print("\n= 5. process_file: same name, new content -> replaced, Superseded, v2")
        rows["row-2"] = {"name": "row-2", "parent": "JOB", "role": "JPG", "state": "Pending",
                         "filename": "art.pdf", "attempts": 0, "version": 1,
                         "erp_file": "FILE-2", "full_path": "", "sha256": "", "note": ""}
        erp.bytes["/private/files/f2"] = b"SECOND VERSION - DIFFERENT"
        res2 = w.process_file(dict(rows["row-2"], job_folder=str(job)))
        check("returned received", res2 == "received", res2)
        check("still one file, same name", sorted(p.name for p in jpg.iterdir()) == ["art.pdf"],
              str(sorted(p.name for p in jpg.iterdir())))
        check("content is second version",
              (jpg / "art.pdf").read_bytes() == b"SECOND VERSION - DIFFERENT")
        check("new row Received v2", rows["row-2"]["state"] == "Received" and
              rows["row-2"]["version"] == 2,
              f"{rows['row-2'].get('state')} v{rows['row-2'].get('version')}")
        check("note records replaced sha",
              "Replaced existing file" in rows["row-2"]["note"] and
              sha(b"FIRST VERSION")[:16] in rows["row-2"]["note"],
              rows["row-2"].get("note", ""))
        check("older row Superseded",
              rows["row-1"]["state"] == "Superseded", rows["row-1"].get("state", ""))
        check("older row note keeps old sha",
              sha(b"FIRST VERSION")[:16] in rows["row-1"]["note"],
              rows["row-1"].get("note", ""))
        check("workflow NOT advanced again (was already Files Received)",
              len(erp.actions) == 1, str(erp.actions))
        check("stage mentions replaced in place",
              any("Replaced existing file in place" in s.get("log", "") for s in erp.stages),
              str([s.get("log", "")[:60] for s in erp.stages]))
        check("ERP copy deleted for row-2", ("File", "FILE-2") in erp.deleted)

        print("\n= 6. process_file: identical content is NOT rewritten")
        rows["row-3"] = {"name": "row-3", "parent": "JOB", "role": "JPG", "state": "Pending",
                         "filename": "art.pdf", "attempts": 0, "version": 1,
                         "erp_file": "FILE-3", "full_path": "", "sha256": "", "note": ""}
        erp.bytes["/private/files/f3"] = b"SECOND VERSION - DIFFERENT"
        mtime_before = (jpg / "art.pdf").stat().st_mtime_ns
        res3 = w.process_file(dict(rows["row-3"], job_folder=str(job)))
        check("returned received", res3 == "received", res3)
        check("file not rewritten (mtime unchanged)",
              (jpg / "art.pdf").stat().st_mtime_ns == mtime_before)
        check("no _v files", sorted(p.name for p in jpg.iterdir()) == ["art.pdf"])
        check("row-3 note says identical", "Identical content" in rows["row-3"]["note"],
              rows["row-3"].get("note", ""))
        check("row-2 still active (not Superseded)",
              rows["row-2"]["state"] == "Received", rows["row-2"].get("state", ""))

        print("\n= 7. repair_job_dirs creates only the missing JPG folder")
        job3 = root / "2627" / "July" / "CUST" / "JOB3"
        (job3 / "Customer Files").mkdir(parents=True)
        (job3 / "Kreativ Files").mkdir()
        (job3 / "Artpro Approved").mkdir()
        marker = job3 / "Customer Files" / "keep.pdf"
        marker.write_bytes(b"KEEP")
        erp2 = FakeErp({}, {}, workflow_state="Files Received")
        erp2.rows["__job_folder__"] = str(job3)
        w2 = gw.Worker(erp2, root)
        total = w2.repair_job_dirs()
        check("created 1 dir (JPG)", total == 1, str(total))
        check("JPG exists", (job3 / "JPG").is_dir())
        check("existing file untouched", marker.read_bytes() == b"KEEP")
        check("second run creates nothing", w2.repair_job_dirs() == 0)

        print("\n= 8. repair_job_dirs refuses a folder outside the root")
        outside = Path(td) / "ELSEWHERE" / "JOB"
        outside.mkdir(parents=True)
        erp3 = FakeErp({}, {})
        erp3.rows["__job_folder__"] = str(outside)
        w3 = gw.Worker(erp3, root)
        check("outside folder skipped", w3.repair_job_dirs() == 0)
        check("nothing created outside", not (outside / "JPG").exists())

    print(f"\n{'ALL PASSED' if not fail else str(fail) + ' FAILED'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
