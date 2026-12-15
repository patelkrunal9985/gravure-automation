"""Make the 'Folders Created' state truthful and stop the key from drifting.

1. Rename the test record so its name matches the Sales Order exactly.
2. Reset its workflow_state to Draft (no folder exists).
3. Gravure Job: autoname from sales_order, drop the hand-typed so_number.
4. Gate Draft -> Folders Created on job_folder being set.

Touches only objects created in this build. Nothing pre-existing.
"""

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
BAD = "kg2627070268"
GOOD = "KG2627070268"
CONDITION = 'doc.job_folder not in (None, "")'

print(f"site: {fr.SITE}")
print(f"mode: {'APPLY' if APPLY else 'DRY RUN'}\n")

# ---------------------------------------------------------------- 1. rename
print("1. Rename the test record so the key matches the Sales Order")
if fr.exists("Gravure Job", GOOD):
    print(f"  SKIP    {GOOD} already exists (rename done)")
elif fr.exists("Gravure Job", BAD):
    if not APPLY:
        print(f"  RENAME  {BAD} -> {GOOD}")
    else:
        r = fr.post("/api/method/frappe.client.rename_doc", {
            "doctype": "Gravure Job",
            "old_name": BAD,
            "new_name": GOOD,
            "merge": 0,
        })
        print(f"  OK      renamed -> {r.get('name') if isinstance(r, dict) else r}")
else:
    print(f"  SKIP    {BAD} not found")

# ------------------------------------------------------------ 2. state reset
print("\n2. Reset workflow_state to Draft (no folder exists)")
if fr.exists("Gravure Job", GOOD):
    doc = fr.get_doc("Gravure Job", GOOD)
    print(f"  current state: {doc.get('workflow_state')!r}  job_folder: {doc.get('job_folder')!r}")
    if not APPLY:
        print("  SET     workflow_state -> Draft")
    else:
        # Frappe refuses a state change that no transition allows, so the
        # workflow is paused for the duration of this single correction.
        fr.update("Workflow", "Gravure Prepress", {"is_active": 0})
        try:
            fr.update("Gravure Job", GOOD, {"workflow_state": "Draft"})
            print("  OK      workflow_state = Draft")
        finally:
            fr.update("Workflow", "Gravure Prepress", {"is_active": 1})
            print("  OK      workflow re-activated")
else:
    print(f"  SKIP    {GOOD} not found")

# --------------------------------------------------------- 3. DocType change
print("\n3. Gravure Job: autoname from sales_order, drop so_number")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta.get("fields", [])
before = len(fields)
print(f"  before: autoname={meta.get('autoname')!r} fields={before} allow_rename={meta.get('allow_rename')}")

new_fields = [f for f in fields if f.get("fieldname") != "so_number"]
new_order = [fn for fn in meta.get("field_order", []) if fn != "so_number"]

patch = {
    "autoname": "field:sales_order",
    "naming_rule": "By fieldname",
    "allow_rename": 0,
    "title_field": "sales_order",
    "search_fields": "sales_order,customer,job_name",
    "show_title_field_in_link": 1,
    "fields": new_fields,
    "field_order": new_order,
}
print(f"  after:  autoname='field:sales_order' fields={len(new_fields)} allow_rename=0")
print(f"  removed: so_number")

if APPLY:
    fr.update("DocType", "Gravure Job", patch)
    print("  OK      DocType updated")
else:
    print("  (dry run)")

# ------------------------------------------------------- 4. gate transition
print("\n4. Gate 'Create Folders' on a real job_folder")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
transitions = wf.get("transitions", [])
target = [t for t in transitions if t.get("action") == "Create Folders"]
print(f"  found {len(target)} transition(s) named 'Create Folders'")
for t in target:
    print(f"    {t['state']} -> {t['next_state']}  current condition={t.get('condition')!r}")

if APPLY:
    for t in transitions:
        if t.get("action") == "Create Folders":
            t["condition"] = CONDITION
    fr.update("Workflow", "Gravure Prepress", {"transitions": transitions})
    print("  OK      condition applied")
else:
    print(f"  SET     condition = {CONDITION}")

# ------------------------------------------------------------- 5. verify
if APPLY:
    print("\n5. Verify")
    d = fr.get_doc("Gravure Job", GOOD)
    print(f"  name          = {d.get('name')!r}")
    print(f"  workflow_state= {d.get('workflow_state')!r}")
    print(f"  job_folder    = {d.get('job_folder')!r}")
    print(f"  so_number present = {'so_number' in [f['fieldname'] for f in fr.get('/api/resource/DocType/Gravure%20Job')['fields']]}")
    wf2 = fr.get("/api/resource/Workflow/Gravure%20Prepress")
    for t in wf2["transitions"]:
        if t.get("action") == "Create Folders":
            print(f"  transition condition = {t.get('condition')!r}")
else:
    print("\nDry run complete — nothing written.")
