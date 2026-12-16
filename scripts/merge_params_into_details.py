"""Merge the Parameters tab into Details, delete the tab, and drop the
provenance 'Parameters' table from Details.

Removed:
  tab_params        (the whole Parameters tab)
  provenance        (the 'Parameters' table on Details)
  cb_prov_stages    (column break that existed only for provenance/stages)
  cb_marks_1        (pointless column break before a Section Break)
  sb_files_upload   (empty trailing section)

Moved into Details:
  ink_type, web_direction
  sb_marks + eye_mark_note + sb_params + tracker/slitting/sr marks
  sb_auto (Esko AE) + ae_ticket + ae_job_id

Run without --apply for a dry run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
DT = "Gravure Job"

meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
by_name = {f["fieldname"]: f for f in meta["fields"]}

DROP = {"tab_params", "provenance", "cb_prov_stages", "cb_marks_1", "sb_files_upload"}

ORDER = [
    # ---- Details tab ----
    "sb_so", "sales_order", "job_name",
    "sb_job", "customer", "last_worker_poll", "cb_job_1", "job_type",
    "sb_cyl", "no_of_cylinders", "urgency", "cb_job_2",
    "delivery_date", "cylinder_diameter", "design_width", "design_height",
    "sb_pol", "cb_cyl_1", "full_width", "material_width", "eye_mark", "repeats",
    "cb_cyl_2", "steps", "pie_value", "degree",
    "job_folder",
    "sb_prov", "printing_side", "print_on", "ink_type", "web_direction",
    # ---- Marks (moved from Parameters) ----
    "sb_marks", "eye_mark_note",
    "sb_params", "tracker_line", "tracker_line_note", "cb_marks_2",
    "slitting_mark", "slitting_mark_note", "cb_marks_3",
    "sr_mark", "sr_mark_note",
    # ---- Esko AE (moved from Parameters) ----
    "sb_auto", "ae_ticket", "cb_ae_1", "ae_job_id",
    # ---- Stages tab ----
    "tab_stages", "sb_stages", "stages",
    # ---- Files tab ----
    "tab_files", "sb_files", "files_upload_panel", "files",
]

new_fields = []
seen = set()
for name in ORDER:
    if name in DROP or name in seen:
        continue
    if name not in by_name:
        print(f"  ! skip missing: {name}")
        continue
    new_fields.append(dict(by_name[name]))
    seen.add(name)

for f in meta["fields"]:
    n = f["fieldname"]
    if n in DROP or n in seen:
        continue
    print(f"  + append extra: {n}")
    new_fields.append(dict(f))
    seen.add(n)

for i, f in enumerate(new_fields):
    f["idx"] = i + 1

print("\nResulting layout:")
for f in new_fields:
    if f["fieldtype"] == "Tab Break":
        print(f"  {f['idx']:>3} | ===== TAB: {f['label']} =====")
    else:
        print(f"  {f['idx']:>3} | {f['fieldname']:22} | {f['fieldtype']:14} | {f.get('label')}")

print(f"\nFields: {len(meta['fields'])} -> {len(new_fields)}")
print("Removed:", ", ".join(sorted(n for n in DROP if n in by_name)))

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nAPPLIED")
else:
    print("\nDry run - re-run with --apply")
