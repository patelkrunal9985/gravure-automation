"""Guard tests for the agent write-safety rules. Run: python scripts/test_agent_guard.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))

from agent.main import safe_root, build_folder_path  # noqa: E402

failures = []


def expect(refused, func, *args, label=""):
    try:
        result = func(*args)
    except ValueError as e:
        if refused:
            print(f"PASS (refused) {label}: {e}")
        else:
            failures.append(f"{label}: unexpectedly refused: {e}")
        return
    if refused:
        failures.append(f"{label}: ACCEPTED but should be refused -> {result}")
    else:
        print(f"PASS (accepted) {label}: {result}")


# Root must be the KGAUTOMATION folder itself
expect(True, safe_root, r"\\NAS", label="bare UNC share root")
expect(True, safe_root, "/share/CACHEDEV1_DATA", label="qnap volume root")
expect(True, safe_root, r"\\NAS\KGAUTOMATION\Jobs", label="subfolder of KGAUTOMATION")
expect(True, safe_root, r"\\NAS\Public", label="other production share")
expect(False, safe_root, r"\\NAS\KGAUTOMATION", label="UNC KGAUTOMATION")
expect(False, safe_root, r"C:\Users\patel\Desktop\KGAUTOMATION", label="local KGAUTOMATION")
expect(False, safe_root, "/mnt/KGAUTOMATION", label="linux mount KGAUTOMATION")

root = safe_root(r"\\NAS\KGAUTOMATION")
expect(False, build_folder_path, root, "KG2627070283", "ACME", label="normal job")
expect(False, build_folder_path, root, "KG2627070283", "../../Public", label="traversal customer")
expect(True, build_folder_path, root, "..", "ACME", label="traversal SO")
expect(True, build_folder_path, root, "KG1", "...", label="dot-only customer")

if failures:
    print("\nFAILURES:")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("\nAll guard tests passed")

# ---------- folder scheme + agent-owned root ----------
import os
import tempfile

from agent.main import agent_root, ensure_job_dirs, JOB_SUBDIRS  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    root_dir = Path(tmp) / "KGAUTOMATION"
    root_dir.mkdir()
    os.environ["OUTPUT_ROOT"] = str(root_dir)
    try:
        root = agent_root()
        job_dir = build_folder_path(root, "KG2627070283", "ACME Packaging")
        ensure_job_dirs(job_dir)
        missing = [s for s in JOB_SUBDIRS if not (job_dir / s).is_dir()]
        assert not missing, f"missing subfolders: {missing}"
        print(f"PASS folder scheme: {job_dir}")
        for s in JOB_SUBDIRS:
            print(f"       - {s}/")

        # agent_root refuses a root that is not KGAUTOMATION
        other = Path(tmp) / "Public"
        other.mkdir()
        os.environ["OUTPUT_ROOT"] = str(other)
        try:
            agent_root()
        except ValueError:
            print("PASS agent_root refused non-KGAUTOMATION OUTPUT_ROOT")
        else:
            failures.append("agent_root accepted a non-KGAUTOMATION OUTPUT_ROOT")
    finally:
        os.environ.pop("OUTPUT_ROOT", None)

if failures:
    print("\nFAILURES:")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("\nAll folder-scheme tests passed")

