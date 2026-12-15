import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

# Get the job doc, find the file row, update it
job = fr.get_doc("Gravure Job", "KG2627060163")
files = job.get("files") or []
print(f"Files on job: {len(files)}")
for f in files:
    print(f"  {f.get('filename')} | {f.get('state')} | attempts={f.get('attempts')} | error={str(f.get('error'))[:80]}")

# Find the failed row and update it via the job's child table
for f in files:
    if f.get("name") == "c9ffb5cdea" or f.get("filename") == "All items from the plan are complet.txt":
        f["state"] = "Pending"
        f["attempts"] = 0
        f["error"] = ""
        print(f"Resetting row: {f.get('name')}")

# Update the job with modified files
fr.update("Gravure Job", "KG2627060163", {"files": files})
print("Updated job files")
