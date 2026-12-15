"""Inspect real records: Graphics Work usage, SO prepress values, job cards."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def head(t):
    print("\n" + "=" * 72)
    print(t)
    print("=" * 72)


head("Graphics Work — volume and recency")
rows = fr.get_list(
    "Graphics Work",
    ["name", "sales_order", "graphics_date", "completion_date", "workflow_state", "owner", "creation"],
    order_by="creation desc",
    limit=20,
)
print(f"  total: {fr.get_count('Graphics Work')}")
for r in rows:
    print(f"  {r['name']:22} so={str(r.get('sales_order')):18} state={str(r.get('workflow_state')):24} "
          f"date={r.get('graphics_date')} created={str(r.get('creation'))[:10]}")

head("Graphics Work — one full record with activities")
if rows:
    full = fr.get_doc("Graphics Work", rows[0]["name"])
    print(json.dumps(full, indent=2, default=str)[:4000])

head("Sales Order — workflow state distribution")
states = fr.get_list(
    "Sales Order",
    ["workflow_state"],
    order_by="workflow_state asc",
    limit=0,
)
from collections import Counter

c = Counter((s.get("workflow_state") or "(blank)") for s in states)
for k, v in c.most_common():
    print(f"  {k:28} {v}")

head("Sales Order — recent 5, prepress fields populated?")
prepress = [
    "name", "customer_name", "transaction_date", "delivery_date", "workflow_state",
    "custom_job_name", "custom_jobtype", "custom_no_of_cylinders",
    "custom_cylinder_diameter", "custom_design_width", "custom_design_hight",
    "custom_full_width", "custom_material_width", "custom_repeats", "custom_steps",
    "custom_pie_value", "custom_degree", "custom_printing_side", "custom_web_direction",
    "custom_eye_mark", "custom_tracker_line", "custom_slitting_mark", "custom_sr_mark",
    "custom_artwork_approved", "custom_artwork_received_as", "custom_ink_type",
    "custom_print_on", "custom_urgency", "docstatus",
]
so = fr.get_list("Sales Order", prepress, order_by="creation desc", limit=5)
for r in so:
    print(f"\n  {r['name']}  {r.get('customer_name')}  state={r.get('workflow_state')}  docstatus={r.get('docstatus')}")
    for k in prepress[5:]:
        v = r.get(k)
        flag = "  " if v not in (None, "", 0) else " ?"
        print(f"    {flag} {k:28} = {v!r}")

head("child tables on a recent Sales Order")
recent = so[0]["name"]
doc = fr.get_doc("Sales Order", recent)
for t in ("custom_color_details", "custom_engraving_details", "custom_graphics_details", "custom_proofing_details"):
    val = doc.get(t) or []
    print(f"  {t:30} {len(val)} rows")
    for row in val[:3]:
        print("     ", {k: v for k, v in row.items() if k not in ("doctype", "name", "parent", "parentfield", "parenttype", "idx", "owner")})

head("Job Card — is there a production job per cylinder?")
jc = fr.get_list(
    "Job Card",
    ["name", "work_order", "workflow_state", "status", "creation"],
    order_by="creation desc",
    limit=5,
)
print(f"  total: {fr.get_count('Job Card')}")
for r in jc:
    print(f"  {r['name']:26} wo={r.get('work_order')} state={r.get('workflow_state')} status={r.get('status')}")
