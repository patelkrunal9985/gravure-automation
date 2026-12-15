"""Prove that a read-only Stages grid still accepts the worker's REST writes.

`read_only` is a form-level flag. It must not block the API path the worker
uses: PUT /api/resource/Gravure Job/<name> with a `stages` child table.

Safety:
  * the probe record is created with `job_folder` already set, so the worker's
    "Draft with no folder" filter can never pick it up and never creates a
    real folder on the NAS;
  * the record is deleted at the end, including on failure;
  * nothing existing is touched.

Run: python scripts/probe_stages_readonly.py
"""

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

PROBE_SO = "KG2627070283"          # real Sales Order, not yet used by a Gravure Job
PROBE_FOLDER = "/share/KGAUTOMATION/_readonly_probe"   # keeps the worker away

print("site:", fr.SITE)
print("read_only on stages =",
      [f for f in fr.get("/api/resource/DocType/Gravure%20Job")["fields"]
       if f["fieldname"] == "stages"][0].get("read_only"))

if fr.exists("Gravure Job", PROBE_SO):
    existing = fr.get_doc("Gravure Job", PROBE_SO)
    if existing.get("job_folder") == PROBE_FOLDER:
        print(f"\n0. removing leftover probe record from an earlier failed run")
        fr.delete_doc("Gravure Job", PROBE_SO)
        print("   deleted:", PROBE_SO)
    else:
        raise SystemExit(f"{PROBE_SO} already has a real Gravure Job - pick another probe SO")

created = None
try:
    print(f"\n1. create Gravure Job {PROBE_SO} with job_folder set (worker will ignore it)")
    created = fr.insert({
        "doctype": "Gravure Job",
        "sales_order": PROBE_SO,
        "job_folder": PROBE_FOLDER,
    })["name"]
    print("   created:", created)

    print("\n2. write a stage row over REST - the same call the worker makes")
    row = {
        "doctype": "Gravure Stage",
        "stage": "Folder creation",
        "mode": "AUTO",
        "state": "DONE",
        "tool": "readonly_probe",
        "owner_role": "Gravure Worker",
        "log": "probe row - proves read_only on the grid does not block the API",
    }
    fr.update("Gravure Job", created, {"stages": [row]})

    doc = fr.get_doc("Gravure Job", created)
    stages = doc.get("stages") or []
    print(f"   stages after write: {len(stages)}")
    for s in stages:
        print(f"     {s.get('stage')!r} {s.get('mode')!r} {s.get('state')!r} "
              f"tool={s.get('tool')!r}")
    if len(stages) != 1:
        raise SystemExit("FAIL: the stage row was not written")
    print("   PASS - REST write accepted with read_only=1")

    print("\n3. append a second row (worker adds rows over time, not replaces)")
    stages.append({
        "doctype": "Gravure Stage",
        "stage": "Artwork check",
        "mode": "AUTO",
        "state": "PENDING",
        "tool": "readonly_probe",
        "owner_role": "Gravure Worker",
    })
    fr.update("Gravure Job", created, {"stages": stages})
    doc = fr.get_doc("Gravure Job", created)
    print(f"   stages now: {len(doc.get('stages') or [])}")
    if len(doc.get("stages") or []) != 2:
        raise SystemExit("FAIL: append did not persist")
    print("   PASS - rows can be appended")

except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    raise SystemExit("PROBE FAILED")
finally:
    if created:
        print(f"\n4. delete probe record {created}")
        fr.delete_doc("Gravure Job", created)
        print("   exists after delete:", fr.exists("Gravure Job", created))
