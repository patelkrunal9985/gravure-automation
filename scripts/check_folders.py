"""What actually happened when 'Create Folders' was clicked?"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= 1. Gravure Job records")
rows = fr.get_list(
    "Gravure Job",
    ["name", "so_number", "sales_order", "workflow_state", "job_folder",
     "ae_ticket", "ae_job_id", "last_worker_poll", "owner", "creation", "modified"],
    limit=0,
)
print(f"  count = {len(rows)}")
for r in rows:
    print(f"\n  {r['name']}")
    for k in ("sales_order", "workflow_state", "job_folder", "ae_ticket",
              "ae_job_id", "last_worker_poll", "owner", "creation", "modified"):
        print(f"    {k:20} = {r.get(k)!r}")

print("\n= 2. Child rows on each job")
for r in rows:
    doc = fr.get_doc("Gravure Job", r["name"])
    for table in ("provenance", "files", "stages"):
        print(f"  {r['name']} {table:12} {len(doc.get(table) or [])} rows")
    for s in doc.get("stages") or []:
        print(f"      stage={s.get('stage')!r} state={s.get('state')!r} "
              f"tool={s.get('tool')!r} started={s.get('started')!r}")

print("\n= 3. Audit trail (version log) for the transition")
for r in rows:
    try:
        versions = fr.get_list(
            "Version",
            ["name", "creation", "owner", "data"],
            [["ref_doctype", "=", "Gravure Job"], ["docname", "=", r["name"]]],
            order_by="creation desc", limit=10,
        )
        print(f"  {r['name']}: {len(versions)} version records")
        for v in versions:
            data = v.get("data")
            changed = ""
            try:
                parsed = json.loads(data) if isinstance(data, str) else data
                changed = json.dumps(parsed.get("changed", parsed))[:180]
            except Exception:
                changed = str(data)[:120]
            print(f"    {str(v['creation'])[:19]} {v['owner']} {changed}")
    except Exception as exc:
        print(f"  versions: {str(exc)[:160]}")

print("\n= 4. Does anything in this repo create folders?")
import subprocess
out = subprocess.run(
    ["rg", "-n", "--no-heading", "-S",
     "os.makedirs|mkdir|makedirs|parents=True|exist_ok", "."],
    capture_output=True, text=True, cwd=str(Path(__file__).resolve().parent.parent),
)
print(out.stdout[:2500] or "  (no matches)")
