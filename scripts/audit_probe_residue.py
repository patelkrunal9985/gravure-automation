"""Read-only audit: did any probe leave a trace on the live site?

Answers, by query rather than by memory:
  1. Is the Client Script probe still present?
  2. Are there Gravure Job records beyond the four real ones?
  3. Did any probe create a File row (i.e. upload bytes)?
  4. What is the current state of the four real jobs?
  5. Does any Gravure Job have file rows or a changed job_folder?
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("site:", fr.SITE)

print("\n= 1. Client Script probe residue")
rows = fr.get_list("Client Script", ["name", "dt", "enabled", "modified", "owner"],
                   [["name", "like", "%Probe%"]], limit=0)
print("   rows matching '%Probe%':", len(rows))
for r in rows:
    print("    ", r)
print("   'Gravure Artwork Upload Probe' exists:",
      fr.exists("Client Script", "Gravure Artwork Upload Probe"))

print("\n   any Client Script on Gravure Job at all?")
gjs = fr.get_list("Client Script", ["name", "dt", "enabled"],
                  [["dt", "=", "Gravure Job"]], limit=0)
print("   ", gjs or "none")

print("\n= 2. Gravure Job records (the four real jobs + anything else)")
jobs = fr.get_list("Gravure Job", ["name", "workflow_state", "job_folder", "modified"],
                   limit=0)
print("   total:", len(jobs))
for j in jobs:
    print(f"    {j['name']:16} {str(j['workflow_state']):18} {j['job_folder']}")
print("   probe SO KG2627070283 present as a job?:",
      fr.exists("Gravure Job", "KG2627070283"))
for probe_name in ("PROBE", "TEST", "ZZ", "KG0000"):
    hits = [j["name"] for j in jobs if probe_name.lower() in j["name"].lower()]
    if hits:
        print(f"   names containing {probe_name}:", hits)

print("\n= 3. File rows attached to Gravure Job (uploads would appear here)")
files = fr.get_list("File", ["name", "file_name", "attached_to_doctype",
                             "attached_to_name", "creation"],
                    [["attached_to_doctype", "=", "Gravure Job"]], limit=0)
print("   File rows attached to Gravure Job:", len(files))
for f in files:
    print("    ", f)

print("\n= 4. file rows inside each job's child table")
for j in jobs:
    d = fr.get_doc("Gravure Job", j["name"])
    print(f"    {j['name']:16} files={len(d.get('files') or [])} "
          f"stages={len(d.get('stages') or [])}")

print("\n= 5. Gravure Job DocType integrity (field count, no stray fields)")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
print("   fields:", len(meta["fields"]))
print("   modified:", meta.get("modified"), "| modified_by:", meta.get("modified_by"))
strays = [f["fieldname"] for f in meta["fields"] if "probe" in f["fieldname"].lower()]
print("   fields whose name contains 'probe':", strays or "none")
