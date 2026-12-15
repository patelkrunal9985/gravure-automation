"""Facts needed before planning file upload into a job folder. Read-only."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= 1. workflow states, in stored order")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
print(f"  state field: {wf.get('workflow_state_field')}   active: {wf.get('is_active')}")
for s in wf["states"]:
    print(f"    state={s['state']!r:28} doc_status={s.get('doc_status')} "
          f"allow_edit={s.get('allow_edit')!r}")

print("\n= 2. transitions")
for t in wf["transitions"]:
    print(f"    {t['state']:24} --{t['action']!r:26}--> {t['next_state']:24} "
          f"role={t.get('allowed')!r} cond={t.get('condition')}")

print("\n= 3. is there any state or action called 'Receive Artwork'?")
names = [s["state"] for s in wf["states"]] + [t["action"] for t in wf["transitions"]]
print("  matches:", [n for n in names if "artwork" in n.lower() or "receive" in n.lower()])

print("\n= 4. Gravure File child table fields")
fmeta = fr.get("/api/resource/DocType/Gravure%20File")
for f in fmeta["fields"]:
    print(f"    {f['fieldname']:24} {f['fieldtype']:12} reqd={f.get('reqd',0)} "
          f"label={f.get('label')!r} options={str(f.get('options') or '')[:30]!r}")

print("\n= 5. Gravure Stage child table fields")
smeta = fr.get("/api/resource/DocType/Gravure%20Stage")
for f in smeta["fields"]:
    print(f"    {f['fieldname']:24} {f['fieldtype']:12} reqd={f.get('reqd',0)} "
          f"label={f.get('label')!r}")

print("\n= 6. how does this site store uploaded files?")
for dt, name in (("System Settings", "System Settings"),):
    try:
        s = fr.get(f"/api/resource/{dt}/{name}")
        for k in ("file_storage_path", "backup_limit", "max_file_size"):
            if k in s:
                print(f"    {k} = {s.get(k)}")
    except Exception as exc:
        print("    ", dt, "unreadable:", str(exc)[:80])

print("\n= 7. existing File records a job would reuse")
rows = fr.get_list("File", ["name", "file_name", "file_url", "attached_to_doctype",
                            "attached_to_name", "file_size", "is_private"], limit=8)
print(f"    sample File rows: {len(rows)}")
for r in rows:
    print(f"      {str(r.get('file_name'))[:34]:36} {str(r.get('file_url'))[:44]:46} "
          f"-> {r.get('attached_to_doctype')}/{r.get('attached_to_name')}")

print("\n= 8. the real record's current state and file rows")
d = fr.get_doc("Gravure Job", "KG2627070268")
print("    workflow_state:", d.get("workflow_state"))
print("    job_folder    :", d.get("job_folder"))
print("    files rows    :", len(d.get("files") or []))
print("    stages rows   :", len(d.get("stages") or []))
for s in d.get("stages") or []:
    print(f"      stage={s.get('stage')!r} mode={s.get('mode')!r} state={s.get('state')!r}")
