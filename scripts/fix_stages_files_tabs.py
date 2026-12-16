"""Fix the Stages and Files tabs on the LIVE Gravure Job DocType.

Changes:
  Stages tab : drop cb_pol_1 (Column Break) so `stages` and `web_direction`
               stack vertically instead of sitting side by side.
  Files tab  : remove `artwork_approved` and `artwork_received_as` completely.
               Order -> sb_files, files_upload_panel (TOP), files (BELOW).
               Drop cb_files_upload (the off-side column break).
               Move the "Marks" section (sb_marks) into the Parameters tab so
               its heading/description no longer sits between the file list
               and the upload box.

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

DROP = {"artwork_approved", "artwork_received_as", "cb_files_upload", "cb_pol_1"}

# Desired full order (explicit). Anything not listed is appended at the end.
ORDER = [
    # ---- Details tab ----
    "sb_so", "sales_order", "job_name",
    "sb_job", "customer", "last_worker_poll", "cb_job_1", "job_type",
    "sb_cyl", "no_of_cylinders", "urgency", "cb_job_2",
    "delivery_date", "cylinder_diameter", "design_width", "design_height",
    "sb_pol", "cb_cyl_1", "full_width", "material_width", "eye_mark", "repeats",
    "cb_cyl_2", "steps", "pie_value", "degree",
    "job_folder",
    "sb_prov", "printing_side", "provenance", "cb_prov_stages", "print_on",
    # ---- Stages tab (stages then web_direction, stacked) ----
    "tab_stages", "ink_type", "sb_stages", "stages", "web_direction",
    # ---- Files tab (upload box on top, file list below) ----
    "tab_files", "sb_files", "files_upload_panel", "files",
    # ---- Parameters tab ----
    "tab_params", "sb_marks", "eye_mark_note", "cb_marks_1", "sb_params",
    "tracker_line", "tracker_line_note", "cb_marks_2",
    "slitting_mark", "slitting_mark_note", "cb_marks_3",
    "sr_mark", "sr_mark_note",
    "sb_auto", "ae_ticket", "cb_ae_1", "ae_job_id",
    "sb_files_upload",
]

new_fields = []
seen = set()
for name in ORDER:
    if name in DROP:
        continue
    if name in seen:
        continue
    if name not in by_name:
        print(f"  ! skip missing fieldname: {name}")
        continue
    f = dict(by_name[name])
    new_fields.append(f)
    seen.add(name)

# Append anything the explicit order missed (nothing dropped, nothing duplicated)
for f in meta["fields"]:
    name = f["fieldname"]
    if name in DROP or name in seen:
        continue
    print(f"  + append extra field: {name}")
    new_fields.append(dict(f))
    seen.add(name)

# Re-index + tidy the sections we touch
for i, f in enumerate(new_fields):
    f["idx"] = i + 1
    if f["fieldname"] == "sb_files":
        f["label"] = ""
        f["collapsible"] = 0
    if f["fieldname"] == "sb_marks":
        f["collapsible"] = 0

# ---- Show the resulting Files / Stages tabs ----
print("\nResulting layout (idx | fieldname | type | label):")
for f in new_fields:
    if f["fieldtype"] == "Tab Break":
        print(f"  {f['idx']:>3} | ===== TAB: {f['label']} =====")
    elif f["fieldname"] in {"sb_files", "files_upload_panel", "files",
                            "sb_stages", "stages", "web_direction",
                            "sb_marks", "artwork_approved", "artwork_received_as"}:
        print(f"  {f['idx']:>3} | {f['fieldname']:22} | {f['fieldtype']:12} | {f.get('label')}")

print(f"\nFields: {len(meta['fields'])} -> {len(new_fields)} "
      f"(removed {len(meta['fields']) - len(new_fields)})")
removed = [n for n in DROP if n in by_name]
print("Removed/dropped:", ", ".join(sorted(removed)))

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nAPPLIED")
else:
    print("\nDry run - re-run with --apply")
