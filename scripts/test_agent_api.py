"""End-to-end test of /api/config and /api/jobs/create against a temp KGAUTOMATION root.

Proves the agent (not the dashboard) decides the write path, and that the
documented folder scheme is what actually lands on disk.

Run: python scripts/test_agent_api.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

tmp = tempfile.TemporaryDirectory()
root_dir = Path(tmp.name) / "KGAUTOMATION"
root_dir.mkdir()
os.environ["OUTPUT_ROOT"] = str(root_dir)

from fastapi.testclient import TestClient  # noqa: E402

from agent.main import app  # noqa: E402

client = TestClient(app)


def so_payload(**over):
    data = {
        "name": "KG2627070283",
        "customer_name": "ACME Packaging",
        "customer": "ACME",
        "custom_job_name": "TEST JOB",
        "workflow_state": "Draft",
        "custom_jobtype": "New",
        "custom_no_of_cylinders": 2,
        "custom_printing_side": "Surface",
        "custom_print_on": "BOPP",
        "custom_fab_roll": 1,
        "custom_sup_roll": 1,
        "custom_design_width": 300.0,
        "custom_design_hight": 400.0,
        "custom_steps": 3.0,
        "custom_repeats": 2.0,
        "custom_final_height": 1200.0,
        "custom_final_dia": 381.97,
        "custom_ms_dia": 381.77,
        "custom_material_width": 600.0,
        "custom_r_width": 20.0,
        "custom_additional_width": 10.0,
        "custom_full_width": 630.0,
        "custom_bore_od": 130.0,
        "custom_bore_id": 90.0,
        "custom_keyway_type": "Standard",
        "custom_keyway_width": 10.0,
        "custom_keyway_depth": 5.0,
        "custom_degree": 0.0,
        "custom_pie_value": 3.14159,
        "custom_cylinder_tmm": 400.0,
        "custom_color_details": [
            {"color_name": "Cyan", "cylinder_no": 1, "panton_code": "P01"},
            {"color_name": "Magenta", "cylinder_no": 2, "panton_code": "P02"},
        ],
    }
    data.update(over)
    return data


print("--- /api/config ---")
r = client.get("/api/config")
print(r.status_code, r.json())
assert r.status_code == 200
assert Path(r.json()["output_root"]).name == "KGAUTOMATION"

print("\n--- /api/jobs/create (client sends a bogus laptop path; must be ignored) ---")
body = {
    "so_data": so_payload(),
    "storage_mode": "local",
    "local_root": r"C:\Users\patel\Desktop\KGAUTOMATION",
    "nas_root": r"\\100.114.232.106\KGAUTOMATION",
    "overwrite": False,
}
r = client.post("/api/jobs/create", json=body)
print(r.status_code)
res = r.json()
print({k: res[k] for k in ("success", "job_no", "output_path", "error")})
print("unresolved count:", len(res.get("unresolved", [])))
print("unresolved:", res.get("unresolved"))

# The engine's current policy: a job with any unresolved element writes nothing.
assert str(Path(res["output_path"])).startswith(str(root_dir)), "path escaped the agent root!"
if res["success"]:
    written = Path(res["output_path"])
    for sub in ("XML", "Artpro Approved", "Kreativ Files", "Customer Files"):
        assert (written / sub).is_dir(), f"missing {sub}/"
    xmls = sorted(p.name for p in (written / "XML").glob("*.xml"))
    print("XML files:", xmls)
    assert xmls, "no XML written into XML/"
    assert (written / "KG2627070283_summary.md").is_file()
    assert (written / "KG2627070283_erp_source.json").is_file()
    print("\n--- second create without overwrite must refuse ---")
    r2 = client.post("/api/jobs/create", json=body)
    assert r2.json()["success"] is False and "already exists" in r2.json()["error"]
    print("refused as expected:", r2.json()["error"])
    print("\n--- overwrite=true must succeed ---")
    r3 = client.post("/api/jobs/create", json={**body, "overwrite": True})
    assert r3.json()["success"] is True
    print("overwrite ok")
else:
    # Refused because plant policy/machine values are not approved yet
    # (rules.json machine/shopPolicy are null and verified=false).
    assert res.get("unresolved"), "refused without saying what is missing"
    assert not Path(res["output_path"]).exists() or not any(
        Path(res["output_path"]).rglob("*.xml")
    ), "refused but still wrote XML"
    print("refused with a concrete list, nothing written — matches the no-guess policy")

print("\nAgent API test passed. Nothing was written outside", root_dir)
