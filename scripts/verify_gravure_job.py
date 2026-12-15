"""Verify the Gravure Job machinery against a real Sales Order, then clean up.

Creates one test Gravure Job, checks fetch_from and the workflow state field,
then deletes it. Leaves no records behind.
"""

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

SO = "KG2627070283"

print("=" * 70)
print("1. custom fields added to Gravure Job (workflow_state lives here)")
print("=" * 70)
cf = fr.get_list("Custom Field", ["fieldname", "label", "fieldtype", "options"],
                 [["dt", "=", "Gravure Job"]], order_by="fieldname asc", limit=0)
print(f"  {len(cf)} custom fields")
for c in cf:
    print(f"    {c['fieldname']:24} {c['fieldtype']:12} {c.get('label')}")

print("\n" + "=" * 70)
print("2. Gravure Settings — why did it 500?")
print("=" * 70)
for path in ("/api/resource/Gravure%20Settings",
             "/api/resource/DocType/Gravure%20Settings"):
    try:
        r = fr.get(path)
        if isinstance(r, dict) and "fields" in r:
            print(f"  {path}\n    DocType record OK, {len(r['fields'])} fields, issingle={r.get('issingle')}")
        else:
            print(f"  {path}\n    single doc OK, {len(r)} values")
    except Exception as exc:
        print(f"  {path}\n    {str(exc)[:200]}")

print("\n" + "=" * 70)
print(f"3. Create a Gravure Job from {SO} and check fetch_from")
print("=" * 70)
try:
    existing = fr.get_list("Gravure Job", ["name"], [["name", "=", SO]])
    if existing:
        print(f"  already exists: {existing[0]['name']}")
        created = False
    else:
        doc = fr.insert({
            "doctype": "Gravure Job",
            "so_number": SO,
            "sales_order": SO,
        })
        created = True
        print(f"  created: {doc['name']}")
except Exception as exc:
    print(f"  CREATE FAILED: {str(exc)[:600]}")
    raise SystemExit(1)

doc = fr.get_doc("Gravure Job", SO)
print(f"\n  name / workflow_state: {doc.get('name')} / {doc.get('workflow_state')!r}")
checks = [
    ("customer", "PRINTEN ENTERPRISE"),
    ("job_name", "DAF BESAN 30KG"),
    ("job_type", "FABG"),
    ("no_of_cylinders", 2),
    ("cylinder_diameter", 283.3),
    ("design_width", 620.0),
    ("design_height", 890.0),
    ("full_width", 700.0),
    ("material_width", 620.0),
    ("repeats", 1.0),
    ("steps", 1.0),
    ("pie_value", 3.1416),
    ("degree", 18.0),
    ("printing_side", "Reverse"),
    ("print_on", "BOPP"),
    ("urgency", "Regular"),
    ("delivery_date", "2026-08-04"),
]
ok = 0
for field, expected in checks:
    got = doc.get(field)
    match = (str(got) == str(expected))
    ok += match
    print(f"    {'OK  ' if match else 'DIFF'} {field:22} = {got!r:22} expected {expected!r}")
print(f"\n  {ok}/{len(checks)} fetched correctly")

blank = ["ink_type", "web_direction", "artwork_approved", "artwork_received_as"]
print("\n  genuinely blank upstream (correctly shown as blank, not defaulted):")
for f in blank:
    print(f"    {f:22} = {doc.get(f)!r}")

print("\n  Check flags (0 — meaning still unconfirmed):")
for f in ("eye_mark", "tracker_line", "slitting_mark", "sr_mark"):
    print(f"    {f:22} = {doc.get(f)!r}")

print("\n" + "=" * 70)
print("4. Available workflow transitions from Draft")
print("=" * 70)
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
state = doc.get("workflow_state") or "Draft"
for t in wf["transitions"]:
    if t["state"] == state:
        print(f"    [{t['action']}] -> {t['next_state']}   (role {t['allowed']})")

print("\n" + "=" * 70)
print("5. Clean up")
print("=" * 70)
if created:
    fr.delete_doc("Gravure Job", SO)
    print(f"  deleted test Gravure Job {SO}")
else:
    print("  nothing to delete")
print(f"  remaining Gravure Job records: {fr.get_count('Gravure Job')}")
