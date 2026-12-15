"""Diagnose Gravure Settings (Single) 500, and re-check permlevel-masked fields."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("=" * 70)
print("Single DocType endpoints")
print("=" * 70)
probes = [
    ("get_single_value nas_root",
     "/api/method/frappe.client.get_single_value?doctype=Gravure%20Settings&field=nas_root"),
    ("get_single_value allowed_root_name",
     "/api/method/frappe.client.get_single_value?doctype=Gravure%20Settings&field=allowed_root_name"),
    ("resource single",
     "/api/resource/Gravure%20Settings"),
    ("resource named",
     "/api/resource/Gravure%20Settings/Gravure%20Settings"),
    ("get_count",
     "/api/method/frappe.client.get_count?doctype=Gravure%20Settings"),
]
for label, path in probes:
    try:
        r = fr.get(path)
        print(f"  OK    {label:36} -> {str(r)[:120]}")
    except Exception as exc:
        print(f"  FAIL  {label:36} -> {str(exc)[:170]}")

print("\n" + "=" * 70)
print("Try writing a single value (sets defaults explicitly)")
print("=" * 70)
try:
    r = fr.post("/api/method/frappe.client.set_value", {
        "doctype": "Gravure Settings",
        "name": "Gravure Settings",
        "fieldname": {"nas_root": "/share/KGAUTOMATION", "allowed_root_name": "KGAUTOMATION"},
    })
    print(f"  set_value OK: {str(r)[:200]}")
except Exception as exc:
    print(f"  set_value FAIL: {str(exc)[:300]}")

print("\n" + "=" * 70)
print("Which Sales Order fields are masked by permlevel for this API user?")
print("=" * 70)
so = fr.get_doc("Sales Order", "KG2627070283")
masked = []
for f in ("custom_artwork_approved", "custom_ink_type", "custom_web_direction",
          "custom_artwork_received_as", "custom_eye_mark", "custom_tracker_line",
          "custom_slitting_mark", "custom_sr_mark", "custom_job_name"):
    print(f"  {f:28} = {so.get(f)!r}")
    if so.get(f) is None:
        masked.append(f)
print(f"\n  None/absent: {masked}")

print("\n  Re-reading via get_list (which applies permissions differently):")
rows = fr.get_list("Sales Order",
                   ["name", "custom_artwork_approved", "custom_ink_type", "custom_job_name"],
                   [["name", "=", "KG2627070283"]])
print(f"    {rows}")
