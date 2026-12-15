"""Add the HTML host field for the upload panel, directly above the files grid.

An HTML field is used rather than injecting into the grid's wrapper because a
tab's fields are built when the tab is first shown; an HTML field gives the
client script a stable, already-existing node to render into.

Idempotent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
DT = "Gravure Job"
FIELD = {
    "fieldname": "files_upload_panel",
    "fieldtype": "HTML",
    "label": "",
}

meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
names = [f["fieldname"] for f in meta["fields"]]

if "files_upload_panel" in names:
    print("already present; field_order index:",
          (meta.get("field_order") or names).index("files_upload_panel"))
    sys.exit(0)

if "files" not in names:
    raise SystemExit("the 'files' table field is missing - refusing to guess a position")

fields = list(meta["fields"])
fields.append(FIELD)

order = list(meta.get("field_order") or names)
order.insert(order.index("files"), "files_upload_panel")

print(f"add HTML field 'files_upload_panel' immediately before 'files'")
print("order around it:",
      order[max(0, order.index("files_upload_panel") - 2):
            order.index("files_upload_panel") + 2])

if APPLY:
    fr.update("DocType", DT, {"fields": fields, "field_order": order})
    print("applied")
else:
    print("dry run - re-run with --apply")
