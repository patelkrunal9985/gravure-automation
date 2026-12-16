"""Read-only check of the discovery path against the LIVE ERP.

No writes. Confirms the new list query (includes scan_requested) and that the
scanner runs against a real job without error. The real NAS folders are not
mounted on this laptop, so the scanner correctly returns [] here.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "worker"))

import gravure_worker as gw  # noqa: E402

os.chdir(ROOT / "worker")
gw.load_config_file()
erp = gw.Erp(os.environ["ERPNEXT_URL"], os.environ["ERPNEXT_API_KEY"],
             os.environ["ERPNEXT_API_SECRET"])

jobs = erp.get_list(
    "Gravure Job",
    ["name", "job_folder", "scan_requested"],
    [["Gravure Job", "job_folder", "is", "set"]],
    limit=100,
) or []
print("Jobs with a folder (query incl. scan_requested):")
for j in jobs:
    print("  ", j)

settings = erp.get_settings()
print("\nscan_nas_enabled     =", settings.get("scan_nas_enabled"))
print("scan_interval_seconds=", settings.get("scan_interval_seconds"))
print("nas_root             =", settings.get("nas_root"))

root = Path(str(settings.get("nas_root") or ""))
for j in jobs:
    doc = erp.get_doc("Gravure Job", j["name"])
    files = doc.get("files") or []
    rows = gw.scan_folder_for_manual_files(Path(doc["job_folder"]), files, root)
    print(f"\n{doc['name']}")
    print("  job_folder:", doc["job_folder"])
    print("  files in ERP:", [(f.get("filename"), f.get("state")) for f in files])
    print("  discovered now (0 expected off-NAS):", len(rows))

print("\nOK - new query and scanner ran against live ERP with no errors.")
