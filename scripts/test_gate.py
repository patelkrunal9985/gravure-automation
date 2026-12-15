"""Prove the gate blocks 'Create Folders' while job_folder is empty."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NAME = "KG2627070268"

print("= 1. State before")
d = fr.get_doc("Gravure Job", NAME)
print(f"  name={d.get('name')!r} workflow_state={d.get('workflow_state')!r} job_folder={d.get('job_folder')!r}")

print("\n= 2. Attempt the workflow action 'Create Folders' directly over the API")
print("     (this is what the UI button calls — if the gate works it must be refused)")
try:
    r = fr.post("/api/method/frappe.model.workflow.apply_workflow", {
        "doc": json.dumps({"doctype": "Gravure Job", "name": NAME, "workflow_state": d.get("workflow_state")}),
        "action": "Create Folders",
    })
    print(f"  !!! ACTION SUCCEEDED — GATE FAILED: {r}")
except fr.FrappeError as exc:
    print(f"  REFUSED (expected): {str(exc.message)[:200]}")
except Exception as exc:
    print(f"  REFUSED (expected): {str(exc)[:200]}")

print("\n= 3. State after (must be unchanged)")
d2 = fr.get_doc("Gravure Job", NAME)
print(f"  workflow_state={d2.get('workflow_state')!r} job_folder={d2.get('job_folder')!r}")

print("\n= 4. Now give it a real folder path and retry — it must be allowed")
if "--set-folder" in sys.argv:
    fr.update("Gravure Job", NAME, {"job_folder": "/share/KGAUTOMATION/2627/July/YASHRAJ GRAPHICS/KG2627070268"})
    print(f"  job_folder set")
    try:
        fr.post("/api/method/frappe.model.workflow.apply_workflow", {
            "doc": json.dumps({"doctype": "Gravure Job", "name": NAME, "workflow_state": "Draft"}),
            "action": "Create Folders",
        })
        print("  ALLOWED — transition applied")
    except Exception as exc:
        print(f"  REFUSED (unexpected): {str(exc)[:200]}")
    d3 = fr.get_doc("Gravure Job", NAME)
    print(f"  workflow_state={d3.get('workflow_state')!r} job_folder={d3.get('job_folder')!r}")
else:
    print("  (skipped — pass --set-folder to run this half)")
