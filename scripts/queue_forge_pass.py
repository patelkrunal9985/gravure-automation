"""Queue a Forge Pass for a file row, exactly like the "Forge selected" button.

usage:
  python scripts/queue_forge_pass.py KG2627070043 170dh1h1mn
  python scripts/queue_forge_pass.py KG2627070043 170dh1h1mn --action process

The pass is created with the same fields the client script sends, so the
worker sees a normal operator request.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import frappe_rest as fr  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("job")
    parser.add_argument("file_row", help="name of the Gravure Job File row")
    parser.add_argument("--action", default="process", help="Forge action code")
    parser.add_argument("--user", default="graphics.api@kreativgravures.com")
    args = parser.parse_args()

    job = fr.get_doc("Gravure Job", args.job)
    row = next((f for f in (job.get("files") or []) if f.get("name") == args.file_row), None)
    if row is None:
        print(f"file row {args.file_row!r} is not on job {args.job}")
        print("rows on this job:")
        for f in (job.get("files") or []):
            print(f"  {f.get('name'):12s} {f.get('state'):10s} {f.get('filename')}")
        return 1

    settings = fr.get("/api/resource/Gravure%20Settings/forge") or {}
    if isinstance(settings, list):
        settings = settings[0] if settings else {}
    actions = settings.get("forge_actions") or []
    action = next((a for a in actions if a.get("code") == args.action), None)
    if action is None:
        print(f"Forge action {args.action!r} is not configured")
        return 1
    if not action.get("active"):
        print(f"Forge action {args.action!r} is not active")
        return 1

    doc = {
        "doctype": "Forge Pass",
        "job": args.job,
        "source_file": str(row.get("name") or ""),
        "source_filename": str(row.get("filename") or ""),
        "source_path": str(row.get("full_path") or ""),
        "source_sha256": str(row.get("sha256") or ""),
        "source_size": "" if row.get("size") is None else str(row.get("size")),
        "action_code": str(action.get("code") or ""),
        "action_label": str(action.get("label") or action.get("code") or ""),
        "requested_by": args.user,
        "status": "Queued",
    }

    created = fr.post("/api/resource/Forge%20Pass", doc)
    print("queued Forge Pass:", created.get("name") if isinstance(created, dict) else created)
    print(json.dumps(doc, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
