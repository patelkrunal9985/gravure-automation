"""What customisation already exists on Sales Order, and can workflow conditions gate it?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def head(t):
    print("\n" + "=" * 72)
    print(t)
    print("=" * 72)


head("Client Scripts that touch Sales Order")
cs = fr.get_list("Client Script", ["name", "dt", "view", "enabled"], limit=0)
for c in cs:
    if c.get("dt") in ("Sales Order", "Sales Order Item", None):
        print(f"  {c['name']:40} dt={c.get('dt')} view={c.get('view')} enabled={c.get('enabled')}")
print(f"  (of {len(cs)} client scripts total)")

head("existing custom buttons on Sales Order (via Property Setter / Custom Field)?")
ps = fr.get_list("Property Setter", ["name", "doc_type", "field_name", "property", "value"], limit=0)
so_ps = [p for p in ps if p.get("doc_type") == "Sales Order"]
print(f"  {len(so_ps)} property setters on Sales Order")
for p in so_ps[:40]:
    print(f"    {p['field_name']:34} {p['property']:14} = {str(p.get('value'))[:40]}")

head("Sales Order Item — what is actually being sold")
so = fr.get_doc("Sales Order", "KG2627070283")
for it in so.get("items", []):
    print(f"  {it.get('name')} | item={it.get('item_code')} | qty={it.get('qty')} | rate={it.get('rate')} | amount={it.get('amount')}")

head("colour details = separation map")
for c in so.get("custom_color_details", []):
    print(f"  cylinder {c.get('cylinder_no')}  colour {c.get('color_name')}")

head("how many open SOs have 0/blank eye_mark & tracker_line (the ambiguity)")
total = fr.get_count("Sales Order")
openish = fr.get_count("Sales Order", [["workflow_state", "not in", ["Ready for Billing", "Canceled"]]])
eye = fr.get_count("Sales Order", [["custom_eye_mark", "=", 0]])
trk = fr.get_count("Sales Order", [["custom_tracker_line", "=", 0]])
slit = fr.get_count("Sales Order", [["custom_slitting_mark", "=", 0]])
art = fr.get_count("Sales Order", [["custom_artwork_approved", "is", "not set"]])
print(f"  total SOs                       {total}")
print(f"  not billing/cancelled           {openish}")
print(f"  custom_eye_mark = 0             {eye}  ({eye*100//max(total,1)}%)")
print(f"  custom_tracker_line = 0         {trk}")
print(f"  custom_slitting_mark = 0        {slit}")
print(f"  custom_artwork_approved blank   {art}")
