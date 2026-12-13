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
