"""Gravure File: add the Missing (and Superseded) state options.

  state : Pending / Received / Converted / Generated / Manual /
          Superseded / Missing / Failed

The worker marks a row Missing only when its file has been absent from the NAS
on two consecutive scans. The row is kept (never deleted) and restored to its
previous state if the file reappears.

Idempotent. Dry run by default; pass --apply to write.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NEW_STATE_OPTIONS = "\n".join(
    ["Pending", "Received", "Converted", "Generated", "Manual",
     "Superseded", "Missing", "Failed"]
)

meta = fr.get("/api/resource/DocType/Gravure%20File")
fields = [dict(f) for f in meta["fields"]]
changed = False

for f in fields:
    if f["fieldname"] == "state":
        print(f"state : {f.get('options')!r} -> {NEW_STATE_OPTIONS!r}")
        if f.get("options") != NEW_STATE_OPTIONS:
            f["options"] = NEW_STATE_OPTIONS
            changed = True

if not changed:
    print("Already up to date - nothing to change.")
elif APPLY:
    fr.update("DocType", "Gravure File", {"fields": fields})
    print("Applied: state options")
else:
    print("Would change: state options - re-run with --apply")
