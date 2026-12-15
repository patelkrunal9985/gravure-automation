"""Read-only survey of the live ERPNext site.

Answers: what app modules exist, which DocTypes gravures_custom already owns,
whether a gravure job-like doctype already exists, and what the Sales Order
actually stores. Changes nothing.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def head(t):
    print("\n" + "=" * 68)
    print(t)
    print("=" * 68)


head("user / versions")
versions = fr.get("/api/method/frappe.utils.change_log.get_versions")
for name, info in versions.items():
    print(f"  {name:22} {info.get('version'):10} branch={info.get('branch')}")

head("modules belonging to gravures_custom")
mods = fr.get_list("Module Def", ["name", "app_name"], [["app_name", "=", "gravures_custom"]])
for m in mods:
    print(f"  {m['name']}")

head("all non-standard app modules")
allmods = fr.get_list("Module Def", ["name", "app_name"], order_by="app_name asc")
byapp = {}
for m in allmods:
    byapp.setdefault(m.get("app_name") or "-", []).append(m["name"])
for app, names in sorted(byapp.items()):
    if app in ("frappe", "erpnext", "payments", "hrms", "india_compliance", "lms", "helpdesk"):
        continue
    print(f"  {app}: {', '.join(names)}")

head("DocTypes by module (custom app modules only)")
custom_modules = [m["name"] for m in mods] or []
if not custom_modules:
    print("  (no module found for gravures_custom)")
dts = []
for mod in custom_modules:
    rows = fr.get_list(
        "DocType",
        ["name", "istable", "issingle", "custom", "module", "autoname"],
        [["module", "=", mod]],
        order_by="name asc",
    )
    dts.extend(rows)
    print(f"\n  --- module {mod} ({len(rows)} doctypes) ---")
    for r in rows:
        flag = "CHILD" if r["istable"] else ("SINGLE" if r["issingle"] else "doc")
        print(f"    {r['name']:34} {flag:7} custom={r['custom']} autoname={r.get('autoname') or '-'}")

head("any existing doctype that looks like a gravure job")
candidates = [
    d for d in fr.get_list("DocType", ["name", "module"])
    if any(k in d["name"].lower() for k in ("gravure", "engrav", "cylinder", "prepress", "artwork"))
]
for c in candidates:
    print(f"  {c['name']:36} module={c['module']}")

head("Sales Order field inventory (what we can actually source)")
import urllib.parse

meta = fr.get(f"/api/resource/DocType/{urllib.parse.quote('Sales Order', safe='')}")
print(f"  doctype: {meta['name']}  modified={meta.get('modified')}")
print(f"  total fields: {len(meta.get('fields', []))}")
interesting = [
    "customer", "customer_name", "transaction_date", "delivery_date", "po_no",
    "project", "status", "grand_total", "currency", "shipping_address_name",
    "customer_address", "territory", "sales_partner", "remarks", "item_code",
]
idx = {f["fieldname"]: f for f in meta.get("fields", [])}
for fn in interesting:
    f = idx.get(fn)
    print(f"    {fn:26} {'present ' + f['fieldtype'] if f else 'ABSENT'}")

head("Sales Order custom fields (plant-added)")
cf = fr.get_list(
    "Custom Field",
    ["fieldname", "label", "fieldtype", "options", "insert_after", "dt"],
    [["dt", "=", "Sales Order"]],
    order_by="fieldname asc",
)
print(f"  {len(cf)} custom fields on Sales Order")
for c in cf:
    print(f"    {c['fieldname']:30} {c['fieldtype']:14} label={c.get('label')}")

head("Sales Order Item custom fields")
cfi = fr.get_list(
    "Custom Field",
    ["fieldname", "label", "fieldtype", "dt"],
    [["dt", "=", "Sales Order Item"]],
    order_by="fieldname asc",
)
print(f"  {len(cfi)} custom fields on Sales Order Item")
for c in cfi:
    print(f"    {c['fieldname']:30} {c['fieldtype']:14} label={c.get('label')}")
