"""Update Gravure File: remove Artpro Approved from role options, keep upload box on top."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

# New role options without Artpro Approved (Artwork Approved)
NEW_ROLE_OPTIONS = "\n".join(["Customer", "Kreativ", "XML", "Navigator"])

meta = fr.get("/api/resource/DocType/Gravure%20File")
fields = meta["fields"]

for f in fields:
    if f["fieldname"] == "role":
        if APPLY:
            f["options"] = NEW_ROLE_OPTIONS
        print(f"Current options: {f.get('options')}")
        print(f"New options: {NEW_ROLE_OPTIONS}")
        break

if APPLY:
    fr.update("DocType", "Gravure File", {"fields": fields})
    print("Applied")
else:
    print("Dry run - re-run with --apply")
