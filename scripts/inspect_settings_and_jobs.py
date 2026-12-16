import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Settings")
print("=== Gravure Settings fields ===")
for f in sorted(meta["fields"], key=lambda x: x.get("idx") or 0):
    print(f"{f.get('idx'):>3} {f['fieldname']:22} {f['fieldtype']:10} opts={str(f.get('options') or '')[:40]!r}")

# How many jobs currently have a job_folder (upper bound on a NAS scan)?
jobs = fr.get_list("Gravure Job", fields=["name", "job_folder", "workflow_state"], limit=0)
with_folder = [j for j in jobs if (j.get("job_folder") or "").strip()]
print(f"\nGravure Jobs with job_folder: {len(with_folder)} / {len(jobs)}")
for j in with_folder[:10]:
    print("  ", j["name"], "|", j.get("workflow_state"), "|", j.get("job_folder"))
