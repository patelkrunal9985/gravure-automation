"""End-to-end test of worker/gravure_worker.py on a throwaway record.

Uses a local test root (C:\\temp\\KGAUTOMATION) and a throwaway Gravure Job for
KG2627070283. The operator's real record (KG2627070268) is not touched, and
nothing is written to the NAS.

Cleans up after itself: deletes the throwaway Gravure Job and the local folder.
"""

import shutil
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import frappe_rest as fr  # noqa: E402

SO = "KG2627070283"
TEST_ROOT = Path(r"C:\temp\KGAUTOMATION")


def env():
    e = dict(os.environ)
    e.update({
        "ERPNEXT_URL": fr.SITE,
        "ERPNEXT_API_KEY": fr.CFG.get("key", ""),
        "ERPNEXT_API_SECRET": fr.CFG.get("secret", ""),
        "OUTPUT_ROOT": str(TEST_ROOT),
        "ALLOWED_ROOT_NAME": "KGAUTOMATION",
    })
    return e


print("= 1. clean slate")
if fr.exists("Gravure Job", SO):
    fr.delete_doc("Gravure Job", SO)
if TEST_ROOT.exists():
    shutil.rmtree(TEST_ROOT)
print(f"  Gravure Job {SO} exists: {fr.exists('Gravure Job', SO)}")
print(f"  {TEST_ROOT} exists: {TEST_ROOT.exists()}")

print("\n= 1b. snapshot the operator's real record - it must not change")
REAL = "KG2627070268"
real_before = fr.get_doc("Gravure Job", REAL)
print(f"  {REAL}: state={real_before.get('workflow_state')!r} "
      f"folder={real_before.get('job_folder')!r} "
      f"stages={len(real_before.get('stages') or [])}")

print("\n= 2. create a throwaway Gravure Job")
fr.insert({"doctype": "Gravure Job", "sales_order": SO})
d = fr.get_doc("Gravure Job", SO)
print(f"  name={d.get('name')!r} state={d.get('workflow_state')!r} "
      f"job_folder={d.get('job_folder')!r} customer={d.get('customer')!r}")

print("\n= 3. run the worker once (LIVE)")
proc = subprocess.run([sys.executable, str(ROOT / "worker" / "gravure_worker.py"),
                       "--once", "--only", SO],
                      capture_output=True, text=True, env=env(), cwd=str(ROOT / "worker"))
print("  --- worker stdout ---")
for line in (proc.stdout or "").splitlines():
    print("  " + line)
if proc.stderr.strip():
    print("  --- worker stderr ---")
    for line in proc.stderr.splitlines():
        print("  " + line)

print("\n= 4. what now exists on disk")
if TEST_ROOT.exists():
    for p in sorted(TEST_ROOT.rglob("*")):
        kind = "DIR " if p.is_dir() else "FILE"
        print(f"  {kind} {p}")
else:
    print("  NOTHING CREATED")

print("\n= 5. what ERPNext now says")
d2 = fr.get_doc("Gravure Job", SO)
print(f"  workflow_state = {d2.get('workflow_state')!r}")
print(f"  job_folder     = {d2.get('job_folder')!r}")
for s in d2.get("stages") or []:
    print(f"  stage: {s.get('stage')!r} mode={s.get('mode')!r} state={s.get('state')!r} "
          f"started={s.get('started')!r}")
    log = (s.get("log") or "").replace("\n", " | ")
    print(f"         log: {log[:160]}")

print("\n= 6. does the gate now behave correctly?")
print(f"  job_folder set: {bool(d2.get('job_folder'))}")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
cond = [t.get("condition") for t in wf["transitions"] if t["action"] == "Create Folders"][0]
print(f"  condition: {cond}")

print("\n= 7. idempotency: run again, must not duplicate or error")
proc2 = subprocess.run([sys.executable, str(ROOT / "worker" / "gravure_worker.py"),
                        "--once", "--only", SO],
                       capture_output=True, text=True, env=env(), cwd=str(ROOT / "worker"))
for line in (proc2.stdout or "").splitlines():
    print("  " + line)
d3 = fr.get_doc("Gravure Job", SO)
print(f"  stages rows now: {len(d3.get('stages') or [])} (must still be 1)")
print(f"  subfolders now : {sorted(p.name for p in (TEST_ROOT / '2627' / 'July').rglob('*') if p.is_dir())}")

print("\n= 8. cleanup")
fr.delete_doc("Gravure Job", SO)
if TEST_ROOT.exists():
    shutil.rmtree(TEST_ROOT)
print(f"  Gravure Job {SO} deleted: {not fr.exists('Gravure Job', SO)}")
print(f"  {TEST_ROOT} removed: {not TEST_ROOT.exists()}")
print(f"  remaining Gravure Jobs: {fr.get_list('Gravure Job', ['name', 'workflow_state'], limit=0)}")

print("\n= 9. the operator's real record must be untouched")
real_after = fr.get_doc("Gravure Job", REAL)
unchanged = (
    real_after.get("workflow_state") == real_before.get("workflow_state")
    and real_after.get("job_folder") == real_before.get("job_folder")
    and len(real_after.get("stages") or []) == len(real_before.get("stages") or [])
)
print(f"  state  : {real_before.get('workflow_state')!r} -> {real_after.get('workflow_state')!r}")
print(f"  folder : {real_before.get('job_folder')!r} -> {real_after.get('job_folder')!r}")
print(f"  stages : {len(real_before.get('stages') or [])} -> {len(real_after.get('stages') or [])}")
print(f"  UNCHANGED: {unchanged}")
sys.exit(0 if unchanged else 1)
