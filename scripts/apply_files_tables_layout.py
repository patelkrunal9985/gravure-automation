"""Gravure Job -> Files tab: four folder tables, raw table hidden.

Adds (additive):
  - Section Break + HTML field per folder:
      sb_f_customer / files_customer   Customer Files
      sb_f_kreativ  / files_kreativ    Kreativ Files
      sb_f_jpg      / files_jpg        JPG
      sb_f_artpro   / files_artpro     Artpro JPG (folder: Artpro Approved)
      sb_f_unfiled  / files_unfiled    Unfiled - unknown sub-folder (hidden until needed)
  - marks the existing child table `files` hidden=1 (still the single data store)
  - keeps `scan_requested` as the last field on the tab

Nothing else is renamed or removed. Idempotent. Dry run by default; --apply to write.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv


def field(defn):
    base = {"collapsible": 0, "hidden": 0, "read_only": 0, "reqd": 0}
    base.update(defn)
    return base


NEW_BLOCK = [
    field({"fieldname": "sb_f_customer", "fieldtype": "Section Break",
           "label": "Customer Files"}),
    field({"fieldname": "files_customer", "fieldtype": "HTML", "label": ""}),
    field({"fieldname": "sb_f_kreativ", "fieldtype": "Section Break",
           "label": "Kreativ Files"}),
    field({"fieldname": "files_kreativ", "fieldtype": "HTML", "label": ""}),
    field({"fieldname": "sb_f_jpg", "fieldtype": "Section Break", "label": "JPG"}),
    field({"fieldname": "files_jpg", "fieldtype": "HTML", "label": ""}),
    field({"fieldname": "sb_f_artpro", "fieldtype": "Section Break",
           "label": "Artpro JPG (folder: Artpro Approved)"}),
    field({"fieldname": "files_artpro", "fieldtype": "HTML", "label": ""}),
    field({"fieldname": "sb_f_unfiled", "fieldtype": "Section Break",
           "label": "Unfiled - unknown sub-folder", "hidden": 1}),
    field({"fieldname": "files_unfiled", "fieldtype": "HTML", "label": "", "hidden": 1}),
]
NEW_NAMES = {f["fieldname"] for f in NEW_BLOCK}

meta = fr.get("/api/resource/DocType/Gravure%20Job")
existing = [dict(f) for f in meta["fields"]]
by_name = {f["fieldname"]: f for f in existing}

# keep current order, minus the block we re-insert and minus scan_requested
ordered = [
    f for f in sorted(existing, key=lambda x: x.get("idx") or 0)
    if f["fieldname"] not in NEW_NAMES and f["fieldname"] != "scan_requested"
]
scan = by_name.get("scan_requested")

if "files" not in by_name:
    raise SystemExit("Gravure Job has no `files` child table - aborting")
for f in ordered:
    if f["fieldname"] == "files":
        f["hidden"] = 1

# insert the new block right after the hidden `files` table
anchor = next(i for i, f in enumerate(ordered) if f["fieldname"] == "files") + 1
ordered[anchor:anchor] = [dict(f) for f in NEW_BLOCK]
if scan:
    ordered.append(dict(scan))

for i, f in enumerate(ordered):
    f["idx"] = i + 1

# report
print("Files-tab order after apply:")
for f in ordered:
    if f["idx"] >= 50:
        print(f"  idx={f['idx']:>3} {f.get('fieldtype'):14} {f['fieldname']:22} "
              f"hidden={f.get('hidden', 0)} label={f.get('label')!r}")

if APPLY:
    fr.update("DocType", "Gravure Job", {"fields": ordered})
    print(f"\nApplied: {len(ordered)} fields")
else:
    print(f"\nDry run ({len(ordered)} fields) - re-run with --apply")
