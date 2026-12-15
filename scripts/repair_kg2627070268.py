"""Repair KG2627070268 after the worker test wrote a temporary path into it.

The worker processes every Draft job, so the end-to-end test also touched the
operator's real record and wrote C:\\temp\\... into job_folder, plus a
'Folder creation DONE' stage row. The C:\\temp tree was deleted by the test
cleanup, so both now assert something that does not exist.

This restores the record to exactly its pre-test state:
    workflow_state = Draft, job_folder = empty, stages = []
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NAME = "KG2627070268"

print("= before")
d = fr.get_doc("Gravure Job", NAME)
print(f"  workflow_state = {d.get('workflow_state')!r}")
print(f"  job_folder     = {d.get('job_folder')!r}")
print(f"  stages rows    = {len(d.get('stages') or [])}")
for s in d.get("stages") or []:
    print(f"    {s.get('stage')!r} {s.get('state')!r} {str(s.get('log'))[:80]!r}")

disk = d.get("job_folder")
if disk:
    print(f"  path exists on disk: {Path(disk).exists()}")

print("\n= resetting")
fr.update("Gravure Job", NAME, {"job_folder": None, "stages": []})
print("  job_folder cleared, stage rows removed")

print("\n= after")
d2 = fr.get_doc("Gravure Job", NAME)
print(f"  workflow_state = {d2.get('workflow_state')!r}")
print(f"  job_folder     = {d2.get('job_folder')!r}")
print(f"  stages rows    = {len(d2.get('stages') or [])}")
print(f"\n  all Gravure Jobs: "
      f"{fr.get_list('Gravure Job', ['name', 'workflow_state', 'job_folder'], limit=0)}")
