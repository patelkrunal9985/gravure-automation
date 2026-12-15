"""Show `job_folder` in the Gravure Job list view.

Additive: flips one flag on a field that already exists. Without it the list
view cannot show the one thing the operator looks for after intake.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
WANT = ["job_folder"]
MAX_LIST_COLUMNS = 8

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta["fields"]
current = [f["fieldname"] for f in fields if f.get("in_list_view")]
print(f"list view columns now ({len(current)}): {current}")

if len(current) >= MAX_LIST_COLUMNS:
    raise SystemExit(f"refusing: already {len(current)} columns, limit is {MAX_LIST_COLUMNS}")

changed = []
for f in fields:
    if f["fieldname"] in WANT and not f.get("in_list_view"):
        f["in_list_view"] = 1
        f["columns"] = 3
        changed.append(f["fieldname"])

print(f"to change: {changed or '(nothing)'}")
if not changed:
    raise SystemExit(0)
if not APPLY:
    print("dry run — re-run with --apply")
    raise SystemExit(0)

fr.update("DocType", "Gravure Job", {"fields": fields})
after = fr.get("/api/resource/DocType/Gravure%20Job")
cols = [f["fieldname"] for f in after["fields"] if f.get("in_list_view")]
print(f"written. list view columns now ({len(cols)}): {cols}")
