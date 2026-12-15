"""Move files_upload_panel to be inside the Files tab (before tab_params)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])
order = list(meta.get("field_order") or [f["fieldname"] for f in fields])

# Find indices
idx_upload = order.index("files_upload_panel")
idx_tab_params = order.index("tab_params")

print(f"files_upload_panel at order index: {idx_upload}")
print(f"tab_params at order index: {idx_tab_params}")

if idx_upload < idx_tab_params:
    print("Already in correct position (before tab_params)")
    sys.exit(0)

# Move files_upload_panel right before tab_params
order.remove("files_upload_panel")
order.insert(idx_tab_params, "files_upload_panel")

print(f"New order: files_upload_panel now at index {order.index('files_upload_panel')}")
print(f"tab_params at index {order.index('tab_params')}")

if APPLY:
    fr.update("DocType", DT, {"field_order": order})
    print("Applied")
else:
    print("Dry run - re-run with --apply")
