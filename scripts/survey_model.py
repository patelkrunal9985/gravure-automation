"""Deep read of the existing gravure job model. Read-only."""

import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def head(t):
    print("\n" + "=" * 72)
    print(t)
    print("=" * 72)


def meta(dt):
    return fr.get(f"/api/resource/DocType/{urllib.parse.quote(dt, safe='')}")


def dump_fields(dt):
    m = meta(dt)
    print(f"\n--- {dt}  (autoname={m.get('autoname')}  istable={m.get('istable')}  "
          f"issingle={m.get('issingle')}  track={m.get('track_changes')}) ---")
    print(f"    {len(m.get('fields', []))} fields")
    for f in m.get("fields", []):
        ft = f.get("fieldtype")
        if ft in ("Section Break", "Column Break", "Tab Break"):
            print(f"      [{ft}] {f.get('label') or ''}")
            continue
        extra = ""
        if f.get("options"):
            extra = f" options={f['options']}"
        if f.get("reqd"):
            extra += " REQD"
        print(f"      {f['fieldname']:34} {ft:14} {f.get('label') or ''}{extra}")
    perms = m.get("permissions", [])
    print(f"    permissions: {', '.join(p['role'] for p in perms)}")
    return m


head("Graphics Work — the existing artwork/prepress job")
dump_fields("Graphics Work")

head("Graphics Activity (child)")
dump_fields("Graphics Activity")

head("Engraving Details (child)")
dump_fields("Engraving Details")

head("Proofing Details (child)")
dump_fields("Proofing Details")

head("active workflows — full definitions")
for wf_name in ("Sales order", "Graphics"):
    try:
        wf = fr.get(f"/api/resource/Workflow/{urllib.parse.quote(wf_name, safe='')}")
    except Exception as exc:
        print(f"\n  {wf_name}: {exc}")
        continue
    print(f"\n--- Workflow '{wf['name']}' on {wf['document_type']}  active={wf.get('is_active')} ---")
    print(f"    state field: {wf.get('workflow_state_field')}")
    for s in wf.get("states", []):
        print(f"      STATE {s.get('state'):28} doc_status={s.get('doc_status')} allow_edit={s.get('allow_edit')}")
    for t in wf.get("transitions", []):
        print(f"      {t.get('state'):24} --[{t.get('action')}]--> {t.get('next_state'):24} "
              f"role={t.get('allowed')} cond={t.get('condition') or '-'}")
