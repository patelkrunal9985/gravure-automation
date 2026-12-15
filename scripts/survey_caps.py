"""Probe server-side-logic capability + verify the mock's sample values."""

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def head(t):
    print("\n" + "=" * 72)
    print(t)
    print("=" * 72)


head("can we write server-side logic without shell access?")
for dt in ("Server Script", "Client Script", "Custom Field", "Property Setter", "DocType"):
    try:
        n = fr.get_count(dt)
        print(f"  {dt:20} exists, {n} records")
    except Exception as exc:
        print(f"  {dt:20} UNREADABLE: {exc}")

try:
    ss = fr.get("/api/method/frappe.client.get_single_value", doctype="System Settings", field="enable_server_script")
    print(f"  System Settings.enable_server_script = {ss}")
except Exception as exc:
    print(f"  enable_server_script -> {exc}")

for key in ("server_script_enabled", "developer_mode", "allow_custom_docfields"):
    try:
        r = fr.get(f"/api/method/frappe.client.get_single_value?doctype=System%20Settings&field={key}")
        print(f"  {key} = {r}")
    except Exception as exc:
        print(f"  {key} -> {str(exc)[:120]}")

head("verify KG2627070283 — the job in my mock")
so = fr.get_doc("Sales Order", "KG2627070283")
truth = {
    "name": so.get("name"),
    "customer_name": so.get("customer_name"),
    "workflow_state": so.get("workflow_state"),
    "docstatus": so.get("docstatus"),
    "transaction_date": so.get("transaction_date"),
    "delivery_date": so.get("delivery_date"),
    "custom_job_name": so.get("custom_job_name"),
    "custom_jobtype": so.get("custom_jobtype"),
    "custom_no_of_cylinders": so.get("custom_no_of_cylinders"),
    "custom_cylinder_diameter": so.get("custom_cylinder_diameter"),
    "custom_design_width": so.get("custom_design_width"),
    "custom_design_hight": so.get("custom_design_hight"),
    "custom_full_width": so.get("custom_full_width"),
    "custom_material_width": so.get("custom_material_width"),
    "custom_repeats": so.get("custom_repeats"),
    "custom_steps": so.get("custom_steps"),
    "custom_pie_value": so.get("custom_pie_value"),
    "custom_degree": so.get("custom_degree"),
    "custom_printing_side": so.get("custom_printing_side"),
    "custom_print_on": so.get("custom_print_on"),
    "custom_ink_type": so.get("custom_ink_type"),
    "custom_eye_mark": so.get("custom_eye_mark"),
    "custom_tracker_line": so.get("custom_tracker_line"),
    "custom_slitting_mark": so.get("custom_slitting_mark"),
    "custom_sr_mark": so.get("custom_sr_mark"),
    "custom_artwork_approved": so.get("custom_artwork_approved"),
    "custom_artwork_received_as": so.get("custom_artwork_received_as"),
    "custom_urgency": so.get("custom_urgency"),
    "po_no": so.get("po_no"),
}
for k, v in truth.items():
    print(f"  {k:30} = {v!r}")

print("\n  items:")
for it in so.get("items", []):
    print(f"    {it.get('item_code')} | {it.get('item_name')} | qty={it.get('qty')} {it.get('uom')} | "
          f"desc={str(it.get('description'))[:60]!r}")

head("does the mock's 'TAJ ATTA 5KG' exist anywhere?")
for term in ("TAJ ATTA", "TAJ"):
    try:
        r = fr.get_list("Sales Order", ["name", "customer_name", "custom_job_name"],
                        [["custom_job_name", "like", f"%{term}%"]], limit=5)
        print(f"  custom_job_name like %{term}% -> {len(r)} rows")
        for x in r:
            print(f"    {x['name']} {x['customer_name']} {x['custom_job_name']}")
    except Exception as exc:
        print(f"  {term}: {exc}")
