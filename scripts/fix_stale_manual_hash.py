"""Repair a stale Manual row fingerprint and queue one Forge Pass.

Why this exists: the NAS discovery scan skips files that are already in the
Files table (gravure_worker.py: scan_folder_for_manual_files -> known_paths),
so a row hashed mid-copy keeps that partial SHA-256 forever and every Forge
pass fails with "source file on the NAS does not match the SHA-256 recorded in
ERP". Refresh Now cannot repair it.

This script reads the real file (via the mapped drive), then:
  1. rewrites sha256 / size / uploaded_on on the existing Gravure File row,
  2. inserts one Forge Pass (status Queued) for the configured action.

Dry run by default. Pass --apply to write. Nothing on the NAS is modified.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

JOB = "KG2526090012"
ROW = "bebbp3j8nt"
NAS_FILE = Path(r"Z:\2526\September\SHRESAV PLASTIC PRIVTAE LIMITED\URBAN BOOM SOFT DRINKS 500ml"
                r"\Kreativ Files\Flight-Itinerary-415675-(0).pdf")
ACTION_CODE = "process"
ACTION_LABEL = "Process"
REQUESTED_BY = "graphics.api@kreativgravures.com"   # the account actually acting


def main():
    import hashlib
    from datetime import datetime

    if not NAS_FILE.is_file():
        raise SystemExit(f"cannot read the NAS file at {NAS_FILE}")

    h = hashlib.sha256()
    with NAS_FILE.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    sha = h.hexdigest()
    size = NAS_FILE.stat().st_size
    mtime = datetime.fromtimestamp(NAS_FILE.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    print(f"NAS file : size={size} sha256={sha} mtime={mtime}")

    doc = fr.get_doc("Gravure Job", JOB)
    files = [dict(f) for f in (doc.get("files") or [])]
    target = next((f for f in files if f.get("name") == ROW), None)
    if not target:
        raise SystemExit(f"row {ROW} not found on {JOB}")
    print(f"ERP row  : size={target.get('size')} sha256={target.get('sha256')}")
    if target.get("sha256") == sha:
        print("Row already matches the NAS file - no repair needed.")
    else:
        print("Row is STALE (partial hash from a mid-copy scan).")
        target["sha256"] = sha
        target["size"] = str(size)
        target["uploaded_on"] = mtime

    payload = {"files": files}
    pass_doc = {
        "doctype": "Forge Pass",
        "job": JOB,
        "source_file": ROW,
        "source_filename": target.get("filename"),
        "source_path": target.get("full_path"),
        "source_sha256": sha,
        "source_size": str(size),
        "action_code": ACTION_CODE,
        "action_label": ACTION_LABEL,
        "requested_by": REQUESTED_BY,
        "status": "Queued",
    }

    if not APPLY:
        print("\nDRY RUN - would:")
        print("  1. update the Gravure File row on", JOB)
        print("  2. insert Forge Pass:", json.dumps(pass_doc, indent=2)[:500])
        print("re-run with --apply")
        return 0

    fr.update("Gravure Job", JOB, payload)
    print("Row updated to the real fingerprint.")
    created = fr.insert(pass_doc)
    print("Forge Pass queued:", created.get("name") if isinstance(created, dict) else created)
    return 0


if __name__ == "__main__":
    sys.exit(main())
