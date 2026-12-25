"""Gravure File: set the upload roles and add the Superseded state.

  role  : Customer / Kreativ / JPG / Artpro JPG / Navigator   (XML removed)
  state : Pending / Received / Converted / Generated / Manual / Superseded / Failed

Verified before applying: no live Gravure File row uses role XML or the old
'Artpro Approved' role, so removing them orphans nothing.

Idempotent. Dry run by default; pass --apply to write.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NEW_ROLE_OPTIONS = "\n".join(["Customer", "Kreativ", "JPG", "Artpro JPG", "Navigator"])
NEW_STATE_OPTIONS = "\n".join(
    ["Pending", "Received", "Converted", "Generated", "Manual", "Superseded", "Missing", "Failed"]
)

meta = fr.get("/api/resource/DocType/Gravure%20File")
fields = [dict(f) for f in meta["fields"]]
changed = []

for f in fields:
    if f["fieldname"] == "role":
        print(f"role  : {f.get('options')!r} -> {NEW_ROLE_OPTIONS!r}")
        if f.get("options") != NEW_ROLE_OPTIONS:
            f["options"] = NEW_ROLE_OPTIONS
            changed.append("role")
    elif f["fieldname"] == "state":
        print(f"state : {f.get('options')!r} -> {NEW_STATE_OPTIONS!r}")
        if f.get("options") != NEW_STATE_OPTIONS:
            f["options"] = NEW_STATE_OPTIONS
            changed.append("state")

# Safety check: no live row may hold a role that is being removed.
removed = {"XML", "Artpro Approved"}
jobs = fr.get_list("Gravure Job", fields=["name"], limit=0) or []
orphans = []
for j in jobs:
    doc = fr.get_doc("Gravure Job", j["name"])
    for row in doc.get("files") or []:
        if (row.get("role") or "").strip() in removed:
            orphans.append((j["name"], row.get("role"), row.get("filename")))

if orphans:
    print("\nREFUSING: these live rows still use a removed role:")
    for o in orphans:
        print("  ", o)
    sys.exit(1)
print(f"\nChecked {len(jobs)} job(s): no live row uses a removed role.")

if not changed:
    print("Already up to date - nothing to change.")
elif APPLY:
    fr.update("DocType", "Gravure File", {"fields": fields})
    print(f"Applied: {', '.join(changed)}")
else:
    print(f"Would change: {', '.join(changed)} - re-run with --apply")
