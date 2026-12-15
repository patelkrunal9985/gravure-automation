import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

job = fr.get_doc("Gravure Job", "KG2627060163")
for f in job.get("files") or []:
    print(f'{f.get("filename")} | {f.get("state")} | attempts={f.get("attempts")} | error={str(f.get("error"))[:60]}')
