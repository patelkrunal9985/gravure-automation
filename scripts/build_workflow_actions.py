"""Create Workflow Action Master rows, then the Gravure Prepress workflow.

Additive only.
"""

import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

STATES = [
    ("Draft", 0, "Gravure Intake"),
    ("Folders Created", 0, "Gravure Worker"),
    ("Files Received", 0, "Gravure Intake"),
    ("Converted", 0, "Gravure Prepress"),
    ("Prepress", 0, "Gravure Prepress"),
    ("Internal QC", 0, "Gravure QC"),
    ("Awaiting Customer", 0, "Gravure CS"),
    ("Approved", 0, "Gravure CS"),
    ("Imposed", 0, "Gravure Prepress"),
    ("Ready to Engrave", 0, "Gravure Prepress"),
    ("Delivered", 0, "Gravure Viewer"),
    ("Hold", 0, "Gravure CS"),
]

TRANSITIONS = [
    ("Draft", "Create Folders", "Folders Created", "Gravure Intake"),
    ("Folders Created", "Receive Artwork", "Files Received", "Gravure Intake"),
    ("Files Received", "Convert to PDF", "Converted", "Gravure Prepress"),
    ("Converted", "Run Prepress", "Prepress", "Gravure Prepress"),
    ("Prepress", "Send to Internal QC", "Internal QC", "Gravure Prepress"),
    ("Internal QC", "Pass QC", "Awaiting Customer", "Gravure QC"),
    ("Internal QC", "Fail QC", "Prepress", "Gravure QC"),
    ("Awaiting Customer", "Customer Approved", "Approved", "Gravure CS"),
    ("Awaiting Customer", "Customer Change Request", "Prepress", "Gravure CS"),
    ("Approved", "Impose", "Imposed", "Gravure Prepress"),
    ("Imposed", "Submit to Navigator", "Ready to Engrave", "Gravure Prepress"),
    ("Ready to Engrave", "Mark Delivered", "Delivered", "Gravure CS"),
    ("Files Received", "Put on Hold", "Hold", "Gravure CS"),
    ("Prepress", "Put on Hold", "Hold", "Gravure CS"),
    ("Awaiting Customer", "Put on Hold", "Hold", "Gravure CS"),
    ("Hold", "Resume Prepress", "Prepress", "Gravure Prepress"),
]

print(f"site: {fr.SITE}")
print(f"mode: {'APPLY' if APPLY else 'DRY RUN'}\n")

print("1. Workflow Action Master rows")
existing_actions = {r["name"] for r in fr.get_list("Workflow Action Master", ["name"], limit=0)}
print(f"   ({len(existing_actions)} already exist)")
for a in dict.fromkeys(t[1] for t in TRANSITIONS):
    if a in existing_actions:
        print(f"  SKIP    {a}")
        continue
    if not APPLY:
        print(f"  CREATE  {a}")
        continue
    fr.insert({"doctype": "Workflow Action Master", "workflow_action_name": a})
    print(f"  OK      {a}")

print("\n2. Gravure Prepress workflow")
if fr.exists("Workflow", "Gravure Prepress"):
    print("  SKIP    workflow already exists")
else:
    payload = {
        "doctype": "Workflow",
        "workflow_name": "Gravure Prepress",
        "document_type": "Gravure Job",
        "workflow_state_field": "workflow_state",
        "is_active": 1,
        "send_email_alert": 0,
        "states": [
            {"state": s, "doc_status": ds, "allow_edit": role} for s, ds, role in STATES
        ],
        "transitions": [
            {"state": a, "action": act, "next_state": b, "allowed": role,
             "allow_self_approval": 1}
            for a, act, b, role in TRANSITIONS
        ],
    }
    if not APPLY:
        print("  CREATE  Gravure Prepress")
    else:
        fr.insert(payload)
        print("  OK      Gravure Prepress created")

print("\n3. Verify")
try:
    wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
    print(f"  workflow: {wf['name']} on {wf['document_type']} active={wf.get('is_active')}")
    print(f"  states: {len(wf.get('states', []))}  transitions: {len(wf.get('transitions', []))}")
except Exception as exc:
    print(f"  workflow: {exc}")

try:
    meta = fr.get("/api/resource/DocType/Gravure%20Job")
    names = [f["fieldname"] for f in meta["fields"]]
    print(f"  Gravure Job fields: {len(names)}  workflow_state present: {'workflow_state' in names}")
except Exception as exc:
    print(f"  Gravure Job: {exc}")
