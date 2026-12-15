"""Read-only check that the Gravure Job form layout is what was intended."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta["fields"]
by = {f["fieldname"]: f for f in fields}

print(f"fields: {len(fields)}   autoname: {meta.get('autoname')}")

print("\n= layout walk")
for f in fields:
    ft = f["fieldtype"]
    if ft == "Tab Break":
        print(f"  -- TAB {f.get('label')!r}")
    elif ft == "Section Break":
        print(f"    ## {f.get('label')!r}  collapsible={f.get('collapsible')}")
    elif ft == "Column Break":
        print("      |")
    else:
        flags = []
        if f.get("read_only"):
            flags.append("read_only")
        if f.get("depends_on"):
            flags.append(f"depends_on={f['depends_on']}")
        if f.get("description"):
            flags.append("desc")
        print(f"      {f['fieldname']:24} {ft:10} {' '.join(flags)}")

print("\n= the three decisions, as stored")
print("  ae_ticket read_only      =", by["ae_ticket"].get("read_only"))
print("  sb_auto collapsible      =", by["sb_auto"].get("collapsible"))
print("  sb_auto label            =", repr(by["sb_auto"].get("label")))
print("  last_worker_poll desc    =", repr(by["last_worker_poll"].get("description")))
print("  job_folder desc          =", repr(by["job_folder"].get("description")))
for m in ("eye_mark", "tracker_line", "slitting_mark", "sr_mark"):
    print(f"  {m:16} depends_on = {by[m].get('depends_on')!r}")
print("  mark notes (HTML):",
      [n for n in by if n.endswith("_note") and by[n]["fieldtype"] == "HTML"])
