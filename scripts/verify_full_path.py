import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

f = fr.get("/api/resource/DocType/Gravure%20File")
for field in f["fields"]:
    if field["fieldname"] == "full_path":
        print(f"New length: {field.get('length')}")
