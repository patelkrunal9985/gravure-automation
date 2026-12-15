"""Compact the Gravure Job form: 3-column sections, tables moved to tabs.

Layout approved 2026-12-15. What changes:

  * Every section becomes a 3-column grid (Column Breaks, columns=0 = equal).
  * `job_name` gets its own full-width row at the top of the Job section.
  * The four mark fields are split off into their own section. Each check is
    shown only when its stored value is 1; otherwise an HTML field states
    "not recorded in ERP". Reason: all four read 0 today and 0 is not yet
    confirmed to mean "not required". Rendering an empty tick would assert
    something nobody has verified.
  * `ae_ticket` becomes read-only. It is the only prepress-ish field that was
    hand-editable, so it was a second source of truth.
  * The three child tables move into Tabs: Stages, Files, Parameters.

Nothing is renamed away or dropped. Every existing field keeps its fieldname,
type, fetch_from, read_only and options; only order and layout flags change.
Adds: 9 Column Breaks, 1 Section Break, 5 Tab Breaks, 4 HTML notes.

Dry run by default. Pass --apply to write.
"""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
DOCTYPE = "Gravure Job"
DESK = "gravure-job"

print("site:", fr.SITE)
print("mode:", "APPLY" if APPLY else "DRY RUN")

# --------------------------------------------------------------- new fields
# Only spacers and static notes. No data-bearing field is created here.

NOTE_HTML = (
    '<div style="display:flex;align-items:center;gap:7px;font-size:13px;'
    'color:#8a949e;padding-top:4px">'
    '<span style="width:15px;height:15px;border:1.5px dashed #c9d0d7;'
    'border-radius:4px;flex:0 0 auto"></span>'
    "<span><b style=\"color:#1f272e\">{label}</b> &middot; not recorded in ERP</span>"
    "</div>"
)

MARKS = [
    ("eye_mark", "Eye mark"),
    ("tracker_line", "Tracker line"),
    ("slitting_mark", "Slitting mark"),
    ("sr_mark", "SR mark"),
]

NEW = {}


def cb(name):
    NEW[name] = {"fieldname": name, "fieldtype": "Column Break", "columns": 0}


def tab(name, label):
    NEW[name] = {"fieldname": name, "fieldtype": "Tab Break", "label": label}


for n in ("cb_job_1", "cb_job_2",
          "cb_cyl_1", "cb_cyl_2",
          "cb_pol_1",
          "cb_marks_1", "cb_marks_2", "cb_marks_3",
          "cb_ae_1"):
    cb(n)

tab("tab_stages", "Stages")
tab("tab_files", "Files")
tab("tab_params", "Parameters")

NEW["sb_job"] = {
    "fieldname": "sb_job",
    "fieldtype": "Section Break",
    "label": "Job",
    "description": "Fetched from the Sales Order. Sales Order is the only field typed by hand.",
}

NEW["sb_marks"] = {
    "fieldname": "sb_marks",
    "fieldtype": "Section Break",
    "label": "Marks",
    "description": (
        "ERP holds 0 for all four marks. 0 is not yet confirmed to mean "
        "\u201cnot required\u201d, so each one reads \u201cnot recorded in ERP\u201d "
        "until the plant confirms. A mark appears as a tick only when the "
        "stored value is 1."
    ),
}

for fn, label in MARKS:
    NEW[f"{fn}_note"] = {
        "fieldname": f"{fn}_note",
        "fieldtype": "HTML",
        "options": NOTE_HTML.format(label=label),
        "depends_on": f"eval:doc.{fn} != 1",
    }

# --------------------------------------------------------------- target order
TARGET = [
    # --- Job name, full width. A field can only span the section when the
    # section has no column breaks, so it gets its own label-less section.
    "sb_so",
    "job_name",
    # --- Job, three columns
    "sb_job",
    "sales_order", "customer", "last_worker_poll",
    "cb_job_1",
    "job_type", "no_of_cylinders", "urgency",
    "cb_job_2",
    "delivery_date", "job_folder",
    # --- Cylinder & layout
    "sb_cyl",
    "cylinder_diameter", "design_width", "design_height",
    "cb_cyl_1",
    "full_width", "material_width", "repeats",
    "cb_cyl_2",
    "steps", "pie_value", "degree",
    # --- Print & policy
    "sb_pol",
    "printing_side", "print_on", "ink_type",
    "cb_pol_1",
    "web_direction", "artwork_approved", "artwork_received_as",
    # --- Marks (4 columns: tick when 1, else "not recorded")
    "sb_marks",
    "eye_mark", "eye_mark_note",
    "cb_marks_1",
    "tracker_line", "tracker_line_note",
    "cb_marks_2",
    "slitting_mark", "slitting_mark_note",
    "cb_marks_3",
    "sr_mark", "sr_mark_note",
    # --- Esko AE
    "sb_auto",
    "ae_ticket",
    "cb_ae_1",
    "ae_job_id",
    # --- Tables, one per tab
    "tab_stages", "sb_stages", "stages",
    "tab_files", "sb_files", "files",
    "tab_params", "sb_prov", "provenance",
]

# --------------------------------------------------------------- read current
meta = fr.get("/api/resource/DocType/Gravure%20Job")
current = meta["fields"]
by_name = {f["fieldname"]: f for f in current}

print(f"\nfields now : {len(current)}")
print(f"fields after: {len(TARGET)}")

missing = [fn for fn in TARGET if fn not in by_name and fn not in NEW]
if missing:
    raise SystemExit(f"target references unknown fields: {missing}")

dropped = [fn for fn in by_name if fn not in TARGET]
if dropped:
    raise SystemExit(f"refusing to drop existing fields: {dropped}")

dupes = {fn for fn in TARGET if TARGET.count(fn) > 1}
if dupes:
    raise SystemExit(f"duplicate fieldnames in target: {dupes}")

# --------------------------------------------------------------- build result
def base(fn):
    if fn in by_name:
        d = copy.deepcopy(by_name[fn])
        # these are re-assigned by Frappe; sending them back only causes noise
        for k in ("idx", "parent", "parentfield", "parenttype", "owner",
                  "creation", "modified", "modified_by", "docstatus"):
            d.pop(k, None)
        d.setdefault("doctype", "DocType Field")
        return d
    d = {"doctype": "DocType Field"}
    d.update(NEW[fn])
    return d


result = []
for i, fn in enumerate(TARGET, 1):
    row = base(fn)
    row["idx"] = i
    result.append(row)

# --------------------------------------------------------------- flag changes
flags = []


def flag(fn, key, value, why):
    rows = [r for r in result if r["fieldname"] == fn]
    if not rows:
        return
    old = rows[0].get(key)
    if old != value:
        rows[0][key] = value
        flags.append((fn, key, old, value, why))


flag("sb_so", "label", "", "label-less section: lets job_name span the full width")
flag("sb_so", "description", None, "the note belongs on the Job grid below")
flag("sb_cyl", "label", "Cylinder & layout", "shorter section title")
flag("sb_pol", "label", "Print & policy", "shorter section title")
flag("sb_auto", "label", "Esko AE", "section is about AE, not generic automation")
flag("sb_auto", "collapsible", 1, "keep the page short until AE is wired")
flag("sb_auto", "description",
     "Not configured. Esko AE is disabled in Gravure Settings, so these stay blank.",
     "state plainly that AE is not live")
flag("sb_stages", "label", "", "the tab is already called Stages")
flag("sb_files", "label", "", "the tab is already called Files")
flag("sb_prov", "label", "", "the tab is already called Parameters")
flag("sb_marks", "label", "Marks", "short heading above the four marks")
flag("ae_ticket", "read_only", 1,
     "only one source of truth: Gravure Settings holds the AE ticket name")
flag("job_folder", "description",
     "Written by the worker. Never typed by hand.",
     "one short line - the long text made column 3 three times taller than the others")
flag("stages", "read_only", 1,
     "the worker is the only writer; the stage rows are the audit trail")
flag("sb_job", "description",
     "Fetched from the Sales Order. Sales Order is the only field typed by hand.",
     "accurate on both the new and the saved form")
flag("last_worker_poll", "description", "",
     "empty string, not None: Frappe silently drops null from the field payload")

for fn, _label in MARKS:
    flag(fn, "depends_on", f"eval:doc.{fn} == 1",
         "show a tick only when the stored value is actually 1")
    flag(fn, "description", None, "the section-level note says it once")

# --------------------------------------------------------------- diff
print("\n= order: now -> after")
for i in range(max(len(current), len(result))):
    old = current[i]["fieldname"] if i < len(current) else ""
    new = result[i]["fieldname"] if i < len(result) else ""
    mark = "   " if old == new else ">> "
    print(f"  {mark}{i + 1:3} {old:26} -> {new}")

if flags:
    print("\n= flags")
    for fn, key, old, new, why in flags:
        print(f"  {fn:22} {key:16} {str(old)[:26]:28} -> {str(new)[:26]:28} ({why})")
else:
    print("\n= flags: none needed")

same = ([f["fieldname"] for f in current] == TARGET
        and not flags
        and all(fn in by_name for fn in NEW))
if same:
    print("\nAlready in the target layout. Nothing to do.")
    raise SystemExit(0)

# --------------------------------------------------------------- write
if not APPLY:
    print("\nDRY RUN - nothing written. Re-run with --apply.")
    raise SystemExit(0)

print("\n= writing")
fr.update("DocType", DOCTYPE, {"fields": result})

after = fr.get("/api/resource/DocType/Gravure%20Job")["fields"]
after_names = [f["fieldname"] for f in after]
if after_names != TARGET:
    raise SystemExit(f"\nWRITE MISMATCH\n  got: {after_names}")

print(f"  ok - {len(after)} fields, order matches exactly")
ro = [f for f in after if f["fieldname"] == "ae_ticket"][0].get("read_only")
print(f"  ae_ticket read_only = {ro}")
print(f"  sb_auto label = {[f for f in after if f['fieldname'] == 'sb_auto'][0].get('label')!r}")
print(f"\nform: {fr.SITE}/desk/{DESK}/{meta.get('name', '')}")
print("hard-refresh the form (Ctrl+F5) - Frappe caches form metadata.")
