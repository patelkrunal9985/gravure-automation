"""Why is the worker not seeing any job? Look at the real records."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

rows = fr.get_list("Gravure Job",
                   ["name", "workflow_state", "job_folder", "customer", "modified"],
                   limit=0)
print(f"Gravure Job records: {len(rows)}")
for r in rows:
    print(f"  {r['name']:16} state={r.get('workflow_state')!r:20} "
          f"folder={r.get('job_folder')!r}")
    print(f"  {'':16} customer={r.get('customer')!r} modified={r.get('modified')}")

if not rows:
    raise SystemExit("\nno records at all")

name = rows[0]["name"]
print(f"\n= raw values for {name} (what the filter actually sees)")
doc = fr.get_doc("Gravure Job", name)
for k in ("workflow_state", "job_folder", "customer", "sales_order"):
    v = doc.get(k)
    print(f"  {k:15} = {v!r}   type={type(v).__name__}")

print("\n= what the worker's filters match")
for label, filters in (
    ("state in (Draft, Folders Requested) + folder not set",
     [["Gravure Job", "workflow_state", "in", ["Draft", "Folders Requested"]],
      ["Gravure Job", "job_folder", "is", "not set"]]),
    ("state only",
     [["Gravure Job", "workflow_state", "in", ["Draft", "Folders Requested"]]]),
    ("folder not set only",
     [["Gravure Job", "job_folder", "is", "not set"]]),
    ("folder empty string",
     [["Gravure Job", "job_folder", "=", ""]]),
):
    try:
        got = fr.get_list("Gravure Job", ["name"], filters, limit=0)
        print(f"  {label:48} -> {[g['name'] for g in got]}")
    except Exception as exc:
        print(f"  {label:48} -> ERROR {str(exc)[:100]}")

print("\n= stages on the record")
for s in doc.get("stages") or []:
    print(f"  {s.get('stage')!r} {s.get('state')!r} {str(s.get('log'))[:120]!r}")
