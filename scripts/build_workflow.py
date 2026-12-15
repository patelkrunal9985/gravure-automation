"""Finish phase 1: create Workflow State records, then the Gravure Prepress workflow.

Additive only. Touches no existing DocType, field or workflow.
Workflow State is a shared master table; rows are only added, never edited.
"""

import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

# Style must be one of: "", Primary, Info, Success, Warning, Danger, Inverse
STATES = [
    ("Draft", 0, "Gravure Intake", "Inverse"),
    ("Folders Created", 0, "Gravure Worker", "Info"),
    ("Files Received", 0, "Gravure Intake", "Info"),
    ("Converted", 0, "Gravure Prepress", "Info"),
    ("Prepress", 0, "Gravure Prepress", "Primary"),
    ("Internal QC", 0, "Gravure QC", "Warning"),
    ("Awaiting Customer", 0, "Gravure CS", "Warning"),
    ("Approved", 0, "Gravure CS", "Success"),
    ("Imposed", 0, "Gravure Prepress", "Success"),
    ("Ready to Engrave", 0, "Gravure Prepress", "Success"),
    ("Delivered", 1, "Gravure CS", "Success"),
    ("Hold", 0, "Gravure CS", "Danger"),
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

print("1. Verify DocTypes")
for dt, single in (("Gravure Param", False), ("Gravure File", False), ("Gravure Stage", False),
                   ("Gravure Job", False), ("Gravure Settings", True)):
    try:
        url = f"/api/resource/{urllib.parse.quote(dt, safe='')}"
        if not single:
            url += "?limit_page_length=0"
        r = fr.get(url)
        if single:
            print(f"  OK      {dt:20} single doc read, fields={len(r)}")
        else:
            print(f"  OK      {dt:20} readable, {len(r)} rows")
    except Exception as exc:
        print(f"  PROBLEM {dt:20} {str(exc)[:160]}")

print("\n2. Workflow State master records")
existing = {r["name"] for r in fr.get_list("Workflow State", ["name"], limit=0)}
for name, _ds, _role, style in STATES:
    if name in existing:
        print(f"  SKIP    {name}")
        continue
    if not APPLY:
        print(f"  CREATE  {name}")
        continue
    fr.insert({
        "doctype": "Workflow State",
        "workflow_state_name": name,
        "style": style,
    })
    print(f"  OK      {name}")

print("\n3. Gravure Prepress workflow")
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
            {"state": s, "doc_status": ds, "allow_edit": role}
            for s, ds, role, _style in STATES
        ],
        "transitions": [
            {"state": a, "action": act, "next_state": b, "allowed": role,
             "allow_self_approval": 1}
            for a, act, b, role in TRANSITIONS
        ],
    }
    if not APPLY:
        print(f"  CREATE  Gravure Prepress ({len(STATES)} states, {len(TRANSITIONS)} transitions)")
    else:
        fr.insert(payload)
        print(f"  OK      Gravure Prepress created")

print("\n4. Verify workflow_state field landed on Gravure Job")
try:
    meta = fr.get("/api/resource/DocType/Gravure%20Job")
    names = [f["fieldname"] for f in meta["fields"]]
    print(f"  workflow_state present: {'workflow_state' in names}")
    print(f"  total fields: {len(names)}")
    for extra in ("provenance", "files", "stages", "job_folder", "ae_ticket"):
        print(f"    {extra:16} {'yes' if extra in names else 'NO'}")
except Exception as exc:
    print(f"  {exc}")
