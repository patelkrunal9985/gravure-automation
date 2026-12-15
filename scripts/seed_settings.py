"""Populate Gravure Settings with the values the worker should use.

Only sets fields that are currently empty, unless --force is passed, so an
operator's own values are never silently overwritten.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

FORCE = "--force" in sys.argv

DEFAULTS = {
    "erp_url": fr.SITE,
    "nas_root": "/share/KGAUTOMATION",
    "allowed_root_name": "KGAUTOMATION",
    "worker_enabled": 1,
    "worker_poll_seconds": 15,
}

cur = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
changes = {}
for k, v in DEFAULTS.items():
    have = cur.get(k)
    if FORCE or have in (None, "", 0):
        if str(have) != str(v):
            changes[k] = v

print("current:")
for k in DEFAULTS:
    print(f"  {k:22} = {cur.get(k)!r}")
print("\nto set:", changes or "(nothing)")
if changes:
    fr.update("Gravure Settings", "Gravure Settings", changes)
    print("written")

after = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
print("\nafter:")
for k in list(DEFAULTS) + ["ae_enabled", "ae_host", "ae_ticket", "navigator_enabled",
                           "rules_verified", "worker_last_seen", "worker_version"]:
    print(f"  {k:22} = {after.get(k)!r}")
