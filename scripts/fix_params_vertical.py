"""Fix Parameters tab: stack provenance and stages tables vertically."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

# Add Column Break between provenance and stages in Parameters tab
FIXTURE_ORDER = [
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance", "cb_prov_stages", "stages",
    "tab_stages", "sb_stages", "stages",
    "tab_files", "sb_files", "files", "cb_files_upload", "files_upload_panel",
    "tab_params", "sb_params"
]

meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
live_fields = {f["fieldname"]: f for f in meta["fields"]}

# Add Column Break between provenance and stages
if "cb_prov_stages" not in live_fields:
    live_fields["cb_prov_stages"] = {"fieldname": "cb_prov_stages", "fieldtype": "Column Break", "label": "", "collapsible": 0}

# Build new fields array with correct idx
new_fields = []
for i, name in enumerate([
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance", "cb_prov_stages", "stages",
    "tab_stages", "sb_stages", "stages",
    "tab_files", "sb_files", "files", "cb_files_upload", "files_upload_panel",
    "tab_params", "sb_params"
]):
    if name in {"cb_prov_stages"}:
        f = {"fieldname": name, "fieldtype": "Column Break", "label": "", "collapsible": 0, "idx": 0}
    elif name in fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))["fields"]:
        f = next(f for f in fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))["fields"] if f["fieldname"] == name)
    else:
        continue
    f = dict(f)
    f["idx"] = len([f for f in []]) + 1  # placeholder
    continue

# Simpler approach: get live fields, insert Column Break, re-idx all
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = meta["fields"]

# Insert Column Break after provenance
new_fields = []
for f in fields:
    new_fields.append(f)
    if f["fieldname"] == "provenance":
        new_fields.append({"fieldname": "cb_prov_stages", "fieldtype": "Column Break", "label": "", "collapsible": 0})

# Re-index all fields
for i, f in enumerate(new_fields):
    f["idx"] = i + 1

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("provenance", "cb_prov_stages", "stages", "tab_params", "sb_params"):
        print(f"[{i}] {f['fieldname']:25} | idx={f.get('idx')} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
