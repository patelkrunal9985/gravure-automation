"""Offline test for the read-only NAS discovery scanner.

Uses a temp folder that mimics a job folder. No ERP and no NAS required.
Run:  py scripts/test_nas_discovery.py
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


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "KGAUTOMATION"
        job = root / "2627" / "July" / "CUST" / "JOB"
        cust = job / "Customer Files"
        krea = job / "Kreativ Files"
        art = job / "Artpro Approved"
        for d in (cust, krea, art):
            d.mkdir(parents=True)

        (cust / "a.pdf").write_bytes(b"AAA")
        (cust / "copy.pdf").write_bytes(b"AAA")     # same content as a.pdf
        (cust / "new.jpg").write_bytes(b"BBB")
        (krea / "b.ai").write_bytes(b"CCC")
        (art / "c.pdf").write_bytes(b"DDD")         # deferred folder
        (cust / "pending.pdf").write_bytes(b"EEE")  # in-flight upload

        existing = [
            {"filename": "a.pdf", "state": "Received",
             "full_path": str(cust / "a.pdf"), "sha256": sha(b"AAA")},
            {"filename": "pending.pdf", "state": "Pending", "full_path": ""},
        ]

        print("= 1. First scan")
        rows = gw.scan_folder_for_manual_files(job, existing, root)
        by_name = {r["filename"]: r for r in rows}
        check("found exactly 2 new files", len(rows) == 2, f"got {sorted(by_name)}")
        check("new.jpg picked up", "new.jpg" in by_name)
        check("b.ai picked up", "b.ai" in by_name)
        check("a.pdf (Received) skipped", "a.pdf" not in by_name)
        check("copy.pdf (same sha) skipped", "copy.pdf" not in by_name)
        check("c.pdf (Artpro) skipped", "c.pdf" not in by_name)
        check("pending.pdf (in-flight) skipped", "pending.pdf" not in by_name)
        check("new.jpg role=Customer", by_name.get("new.jpg", {}).get("role") == "Customer")
        check("b.ai role=Kreativ", by_name.get("b.ai", {}).get("role") == "Kreativ")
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
        check("file count unchanged", len(list(cust.iterdir())) == 4)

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

            def get_list(self, doctype, fields, filters, limit=0):
                return self.jobs

            def get_doc(self, doctype, name):
                return self.docs[name]

            def update(self, doctype, name, payload):
                self.updates.append((doctype, name, payload))

        base_files = [
            {"filename": "a.pdf", "state": "Received",
             "full_path": str(cust / "a.pdf"), "sha256": sha(b"AAA")},
            {"filename": "pending.pdf", "state": "Pending", "full_path": ""},
        ]
        fake = FakeErp(
            jobs=[{"name": "JOB", "job_folder": str(job), "scan_requested": 1}],
            docs={"JOB": {"name": "JOB", "files": list(base_files), "scan_requested": 1}},
        )
        w = gw.Worker(fake, root)
        added = w.discover_manual_files()
        check("discover returned 2 added", added == 2, f"got {added}")
        check("exactly one ERP update", len(fake.updates) == 1, f"got {len(fake.updates)}")
        if fake.updates:
            dt, nm, payload = fake.updates[0]
            check("updated Gravure Job JOB", dt == "Gravure Job" and nm == "JOB")
            check("scan_requested cleared", payload.get("scan_requested") == 0)
            check("files grew by 2", len(payload.get("files", [])) == len(base_files) + 2,
                  f"got {len(payload.get('files', []))}")

    print(f"\n{'ALL PASSED' if not fail else str(fail) + ' FAILED'}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
