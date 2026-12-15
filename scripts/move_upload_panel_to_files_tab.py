"""Move files_upload_panel to be inside the Files tab (between tab_files and tab_params)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
order = list(meta.get("field_order") or [f["fieldname"] for f in meta["fields"]])

# Current positions
idx_upload = order.index("files_upload_panel")
idx_tab_files = order.index("tab_files")
idx_tab_params = order.index("tab_params")

print(f"files_upload_panel at order index: {idx_upload}")
print(f"tab_files at order index: {idx_tab_files}")
print(f"tab_params at order index: {idx_tab_params}")

# Move files_upload_panel to be right after tab_files (inside Files tab)
# Insert before tab_params
order.remove("files_upload_panel")
order.insert(idx_tab_params, "files_upload_panel")

print(f"\nNew order:")
for name in order:
    if name in ("tab_files", "files_upload_panel", "files", "tab_params", "sb_prov"):
        print(f"  {name}")

if APPLY:
    fr.update("DocType", DT, {"field_order": order})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
