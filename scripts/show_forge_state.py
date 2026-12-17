"""Show the recent Forge Pass records and the Forge settings.

Read only. Run:  python scripts/show_forge_state.py [limit]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import frappe_rest as fr  # noqa: E402


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 15

    print("=== Forge settings ===")
    settings = fr.get("/api/resource/Gravure%20Settings/forge") or {}
    if isinstance(settings, list):
        settings = settings[0] if settings else {}
    for key in ("forge_enabled", "forge_inbox", "forge_outbox", "forge_worker_id",
                "forge_poll_seconds", "forge_stable_seconds"):
        if key in settings:
            print(f"  {key:22s} = {settings[key]}")

    print()
    print("=== recent Forge Pass records ===")
    rows = fr.get(
        "/api/resource/Forge%20Pass",
        fields=json.dumps(["name", "status", "action_code", "job", "source_file",
                           "modified", "creation", "worker_id", "log"]),
        order_by="creation desc",
        limit_page_length=limit,
    ) or []
    if not rows:
        print("  no passes")
    for row in rows:
        print(f"  {row.get('name')}  {row.get('status')}  {row.get('action_code')}  "
              f"job={row.get('job')}  file={row.get('source_file')}  "
              f"modified={row.get('modified')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
