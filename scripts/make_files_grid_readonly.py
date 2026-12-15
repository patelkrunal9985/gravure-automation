"""Make the 'files' grid read-only on Gravure Job (form flag only, API still works)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

meta = fr.get("/api/resource/DocType/Gravure%20Job")
for f in meta["fields"]:
    if f["fieldname"] == "files" and f["fieldtype"] == "Table":
        if f.get("read_only") == 1:
            print("already read_only=1")
            sys.exit(0)
        print(f"current read_only: {f.get('read_only', 0)}")
        if APPLY:
            f["read_only"] = 1
            fr.update("DocType", "Gravure Job", {"fields": meta["fields"]})
            print("applied read_only=1")
        else:
            print("dry run - re-run with --apply")
        sys.exit(0)

print("files table field not found")
