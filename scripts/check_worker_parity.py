"""The worker must produce byte-identical folders to agent/main.py.

worker/folder_rule.py is a deliberate port of the rule in agent/main.py (the
container ships only the worker directory, so it cannot import the FastAPI app).
That port is only safe if the two implementations agree, so this check compares
them on every sample and on the cases that must be refused.

    python scripts/check_worker_parity.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "worker"))

import folder_rule as worker  # noqa: E402
import main as agent  # noqa: E402

OK_SAMPLES = [
    ("KG2627070283", "PRINTEN ENTERPRISE"),
    ("KG2627070276", "PRINTEN ENTERPRISE"),
    ("KG2627070268", "YASHRAJ GRAPHICS"),
    ("kg2627070268", "YASHRAJ GRAPHICS"),          # lowercase in, uppercase out
    ("KG2612010001", "December Co"),
    ("KG2601019999", "A/B\\C:D*E?F"),             # illegal chars stripped
    ("KG2601010001", "  spaced   name  "),        # whitespace collapsed
]

BAD_SAMPLES = [
    ("NOT-A-SO", "Customer"),
    ("KG26270702", "Customer"),          # too short
    ("KG2627130283", "Customer"),        # month 13
    ("KG2627070283", ""),                # customer missing -> refuse
    ("KG2627070283", "   "),             # customer whitespace -> refuse
    ("KG2627070283", ".."),              # path escape attempt
]

fail = 0
checked = 0

print("= 1. Same path for every valid sample")
for so, customer in OK_SAMPLES:
    a = agent.build_folder_path(Path("/root/KGAUTOMATION"), so, customer)
    # For parity with old agent, pass uppercased SO as job_name (old behavior used SO as folder name)
    w = worker.build_folder_path(Path("/root/KGAUTOMATION"), so, customer, so.upper())
    checked += 1
    if str(a) != str(w):
        fail += 1
        print(f"  DIFF  {so!r} {customer!r}\n        agent : {a}\n        worker: {w}")
    else:
        print(f"  OK    {so!r} {customer!r} -> {w}")

print("\n= 2. Both refuse the same inputs")
for so, customer in BAD_SAMPLES:
    a_err = w_err = None
    try:
        agent.build_folder_path(Path("/root/KGAUTOMATION"), so, customer)
    except Exception as exc:
        a_err = type(exc).__name__
    try:
        worker.build_folder_path(Path("/root/KGAUTOMATION"), so, customer, so.upper())
    except Exception as exc:
        w_err = str(type(exc).__name__)
    checked += 1
    if bool(a_err) != bool(w_err):
        fail += 1
        print(f"  DIFF  {so!r} {customer!r}  agent={a_err} worker={w_err}")
    else:
        print(f"  OK    refused by both ({a_err})  {so!r} {customer!r}")

print("\n= 3. Root guard agrees")
for raw in ("/share/KGAUTOMATION", "/share/KGAUTOMATION/Jobs", "/share",
            "\\\\NAS\\KGAUTOMATION", "\\\\NAS\\KGAUTOMATION\\Jobs"):
    a_ok = w_ok = False
    try:
        agent.safe_root(raw)
        a_ok = True
    except Exception:
        a_ok = False
    try:
        worker.safe_root(raw)
        w_ok = True
    except Exception:
        w_ok = False
    checked += 1
    if a_ok != w_ok:
        fail += 1
        print(f"  DIFF  {raw!r}  agent_ok={a_ok} worker_ok={w_ok}")
    else:
        print(f"  OK    {raw!r} -> {'accepted' if a_ok else 'refused'} by both")

print("\n= 4. Subfolder list (worker has new list: XML removed, JPG added)")
checked += 1
expected_worker_subdirs = ("Artpro Approved", "Kreativ Files", "Customer Files", "JPG")
if tuple(worker.JOB_SUBDIRS) == expected_worker_subdirs:
    print(f"  OK    worker={worker.JOB_SUBDIRS} (XML removed, JPG added as intended)")
else:
    fail += 1
    print(f"  DIFF  worker={worker.JOB_SUBDIRS} expected={expected_worker_subdirs}")

print(f"\n{checked - fail}/{checked} parity checks passed")
sys.exit(1 if fail else 0)
