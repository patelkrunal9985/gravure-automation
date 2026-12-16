"""Add the (additive) fields needed for read-only NAS discovery.

  Gravure Job      : scan_requested        (Check, hidden)  - set by 'Refresh Now'
  Gravure Settings : scan_nas_enabled       (Check)         - pull files from NAS on/off
                     scan_interval_seconds  (Int)           - worker rescan cadence
  Gravure File     : note                 (Data, read-only) - provenance note for Manual rows

Nothing existing is modified. Run without --apply for a dry run.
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


def reindex(fields):
    for i, f in enumerate(fields):
        f["idx"] = i + 1
    return fields


def add_job():
    meta = fr.get("/api/resource/DocType/Gravure%20Job")
    fields = [dict(f) for f in meta["fields"]]
    if any(f["fieldname"] == "scan_requested" for f in fields):
        print("Gravure Job: scan_requested already exists - skip")
        return
    fields.append(field({
        "fieldname": "scan_requested",
        "fieldtype": "Check",
        "label": "Scan requested",
        "hidden": 1,
        "default": "0",
        "no_copy": 1,
        "description": "Set by the Refresh button; the worker clears it after a NAS scan.",
    }))
    reindex(fields)
    print(f"Gravure Job: append scan_requested (idx {len(fields)})")
    if APPLY:
        fr.update("DocType", "Gravure Job", {"fields": fields})


def add_settings():
    meta = fr.get("/api/resource/DocType/Gravure%20Settings")
    fields = [dict(f) for f in meta["fields"]]
    if any(f["fieldname"] == "scan_nas_enabled" for f in fields):
        print("Gravure Settings: scan fields already exist - skip")
        return
    anchor = 0
    for i, f in enumerate(fields):
        if f["fieldname"] == "file_upload_enabled":
            anchor = i + 1
            break
    fields[anchor:anchor] = [
        field({
            "fieldname": "scan_nas_enabled",
            "fieldtype": "Check",
            "label": "Pull files from NAS",
            "default": "1",
            "description": "Read-only: list the job's NAS folders and add Manual rows for files found there. Never writes to the NAS.",
        }),
        field({
            "fieldname": "scan_interval_seconds",
            "fieldtype": "Int",
            "label": "NAS scan interval (seconds)",
            "default": "60",
            "description": "How often the worker re-scans each job folder. Minimum 15.",
        }),
    ]
    reindex(fields)
    print(f"Gravure Settings: insert scan fields after file_upload_enabled")
    if APPLY:
        fr.update("DocType", "Gravure Settings", {"fields": fields})


def add_file_note():
    meta = fr.get("/api/resource/DocType/Gravure%20File")
    fields = [dict(f) for f in meta["fields"]]
    if any(f["fieldname"] == "note" for f in fields):
        print("Gravure File: note already exists - skip")
        return
    fields.append(field({
        "fieldname": "note",
        "fieldtype": "Data",
        "label": "Note",
        "read_only": 1,
        "length": 300,
    }))
    reindex(fields)
    print(f"Gravure File: append note (idx {len(fields)})")
    if APPLY:
        fr.update("DocType", "Gravure File", {"fields": fields})


add_job()
add_settings()
add_file_note()
print("\nAPPLIED" if APPLY else "\nDry run - re-run with --apply")
