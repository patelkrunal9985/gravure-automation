"""Prove the API user can now run `Create Folders`, without creating a NAS folder.

Uses a throwaway Gravure Job whose job_folder is set to a REAL temp directory
that this script creates first, so:

  * the worker never picks it up (its filter requires job_folder to be empty)
  * the value in the record is true, not invented
  * nothing is written to the NAS

Deletes the record and the temp directory at the end.
"""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

SO = "KG2627070283"
ACTION = "Create Folders"

print(f"record {SO} already exists: {fr.exists('Gravure Job', SO)}")
if fr.exists("Gravure Job", SO):
    raise SystemExit("refusing to run: that Gravure Job already exists")

tmp = Path(tempfile.mkdtemp(prefix="kgautomation_probe_"))
print(f"real temp dir: {tmp}  exists={tmp.exists()}")

doc = None
try:
    print("\n= create a throwaway Gravure Job (job_folder set, so the worker ignores it)")
    fr.insert({
        "doctype": "Gravure Job",
        "sales_order": SO,
        "job_folder": str(tmp),
    })
    doc = fr.get_doc("Gravure Job", SO)
    print(f"  name={doc['name']!r} state={doc.get('workflow_state')!r} "
          f"folder={doc.get('job_folder')!r} customer={doc.get('customer')!r}")

    print("\n= transitions the API user is offered right now")
    try:
        offered = fr.post("/api/method/frappe.model.workflow.get_transitions",
                          {"doc": {"doctype": "Gravure Job", "name": SO}})
        print(f"  {[t.get('action') for t in (offered or [])]}")
    except Exception as exc:
        print(f"  (get_transitions unavailable: {str(exc)[:90]})")

    print(f"\n= apply_workflow({ACTION!r}) as the API user")
    fr.post("/api/method/frappe.model.workflow.apply_workflow",
            {"doc": {"doctype": "Gravure Job", "name": SO}, "action": ACTION})
    done = fr.get_doc("Gravure Job", SO)
    print(f"  workflow_state = {done.get('workflow_state')!r}")
    ok = done.get("workflow_state") == "Folders Created"
    print(f"  RESULT: {'the worker can now advance the workflow itself' if ok else 'STILL BLOCKED'}")
finally:
    if fr.exists("Gravure Job", SO):
        fr.delete_doc("Gravure Job", SO)
    if tmp.exists():
        shutil.rmtree(tmp)
    print(f"\n= cleanup")
    print(f"  Gravure Job {SO} deleted: {not fr.exists('Gravure Job', SO)}")
    print(f"  temp dir removed: {not tmp.exists()}")
    print(f"  remaining Gravure Jobs: "
          f"{fr.get_list('Gravure Job', ['name', 'workflow_state', 'job_folder'], limit=0)}")

sys.exit(0 if ok else 1)
