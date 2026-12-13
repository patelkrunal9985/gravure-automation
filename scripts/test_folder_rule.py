"""Tests for the Sales Order -> folder rule and /api/folders/ensure.

Rule (confirmed with the plant):
    KG2627070283 -> year folder = "2627" (4 chars after the 2-letter prefix)
                    month folder = "July" (next 2 digits, 01-12)
                    customer     = Sales Order "customer" field, as shown
                    path         = <root>/2627/July/<customer>/KG2627070283/
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

failures = []


def check(label, got, want):
    if got == want:
        print(f"PASS {label}: {got}")
    else:
        failures.append(f"{label}: got {got!r}, want {want!r}")


from agent.main import parse_so_number, build_folder_path, clean_segment  # noqa: E402

# --- SO number decomposition ---
check("KG2627070283 year", parse_so_number("KG2627070283")["year_folder"], "2627")
check("KG2627070283 month", parse_so_number("KG2627070283")["month_name"], "July")
check("KG2528070123 year", parse_so_number("KG2528070123")["year_folder"], "2528")
check("KG2528070123 month", parse_so_number("KG2528070123")["month_name"], "July")
check("KG2527010001 month", parse_so_number("KG2527010001")["month_name"], "January")
check("KG2528120001 month", parse_so_number("KG2528120001")["month_name"], "December")
check("lowercase accepted", parse_so_number("kg2627070283")["so"], "KG2627070283")
check("whitespace trimmed", parse_so_number("  KG2627070283 ")["so"], "KG2627070283")


def expect_refused(label, func, *args):
    try:
        got = func(*args)
    except ValueError as e:
        print(f"PASS {label} refused: {e}")
        return
    failures.append(f"{label}: accepted -> {got}")


expect_refused("month 00", parse_so_number, "KG2627000283")
expect_refused("month 13", parse_so_number, "KG2627130283")
expect_refused("month 99", parse_so_number, "KG2627990283")
expect_refused("serial too short", parse_so_number, "KG262707028")
expect_refused("no prefix", parse_so_number, "2627070283")
expect_refused("digit in prefix", parse_so_number, "K12627070283")
expect_refused("traversal", parse_so_number, "../../etc")
expect_refused("empty", parse_so_number, "")

# --- customer segment ---
check("customer kept", clean_segment("PRINTEN ENTERPRISE", "Customer"), "PRINTEN ENTERPRISE")
check("slashes stripped", clean_segment("A/B\\C", "Customer"), "ABC")
check("whitespace collapsed", clean_segment("  ACME   PACKAGING ", "Customer"), "ACME PACKAGING")
check("trailing dot stripped", clean_segment("ACME.", "Customer"), "ACME")
expect_refused("empty customer", clean_segment, "", "Customer")
expect_refused("blank customer", clean_segment, "   ", "Customer")
expect_refused("dot-only customer", clean_segment, "...", "Customer")

# --- full path, and containment ---
root = Path(tempfile.gettempdir()) / "KGAUTOMATION"
p = build_folder_path(root, "KG2627070283", "PRINTEN ENTERPRISE")
check(
    "full path",
    str(p).replace("\\", "/"),
    str(root).replace("\\", "/") + "/2627/July/PRINTEN ENTERPRISE/KG2627070283",
)
# A hostile customer string must never escape the root; it is flattened to a
# single harmless segment instead.
p2 = build_folder_path(root, "KG2627070283", "../../Public")
inside = str(p2.resolve()).startswith(str(root.resolve()))
check("traversal customer flattened, still inside root", inside, True)
check("traversal customer segment", p2.parent.name, "Public")

# --- endpoint: create, then re-create (must reuse, never duplicate) ---
with tempfile.TemporaryDirectory() as tmp:
    os.environ["OUTPUT_ROOT"] = str(Path(tmp) / "KGAUTOMATION")
    (Path(tmp) / "KGAUTOMATION").mkdir()
    from fastapi.testclient import TestClient
    from agent.main import app

    client = TestClient(app)
    body = {"so": "KG2627070283", "customer": "PRINTEN ENTERPRISE"}

    r1 = client.post("/api/folders/ensure", json=body).json()
    print("\nfirst call:", {k: r1[k] for k in ("created", "already_existed", "path")})
    check("first call created", r1["created"], True)
    check("first call subs", sorted(r1["subfolders_created"]),
          sorted(["XML", "Artpro Approved", "Kreativ Files", "Customer Files"]))
    for sub in ("XML", "Artpro Approved", "Kreativ Files", "Customer Files"):
        check(f"exists {sub}", (Path(r1["path"]) / sub).is_dir(), True)

    r2 = client.post("/api/folders/ensure", json=body).json()
    print("second call:", {k: r2[k] for k in ("created", "already_existed")})
    check("second call reuses", r2["already_existed"], True)
    check("second call creates", r2["created"], False)
    check("second call subs", r2["subfolders_created"], [])

    # a missing subfolder inside an existing job is filled in, nothing else touched
    (Path(r2["path"]) / "XML").rmdir()
    r3 = client.post("/api/folders/ensure", json=body).json()
    check("repairs missing subfolder", r3["subfolders_created"], ["XML"])

    r4 = client.post("/api/folders/ensure", json={"so": "KG2627130283", "customer": "X"})
    check("bad month rejected", r4.status_code, 400)

    r5 = client.post("/api/folders/ensure", json={"so": "KG2627070283", "customer": ""})
    check("empty customer rejected", r5.status_code, 400)

    # --- shared-key auth: a tunnelled agent is on the public internet ---
    check("open mode reported", client.get("/api/config").json()["auth_required"], False)
    os.environ["AGENT_API_KEY"] = "test-key-123"
    try:
        check("no key -> 401", client.post("/api/folders/ensure", json=body).status_code, 401)
        check(
            "wrong key -> 401",
            client.post("/api/folders/ensure", json=body, headers={"X-Agent-Key": "nope"}).status_code,
            401,
        )
        check(
            "right key -> 200",
            client.post("/api/folders/ensure", json=body, headers={"X-Agent-Key": "test-key-123"}).status_code,
            200,
        )
        check("case-insensitive header name", client.get("/api/config", headers={"x-agent-key": "test-key-123"}).status_code, 200)
        check("config needs key", client.get("/api/config").status_code, 401)
        check("config reports auth", client.get("/api/config", headers={"X-Agent-Key": "test-key-123"}).json()["auth_required"], True)
        # /health is deliberately open: it reveals nothing about the filesystem
        check("/health stays open", client.get("/health").status_code, 200)
        # nothing was created by the rejected calls
        check(
            "401 wrote nothing",
            sorted(p.name for p in (Path(r1["path"]) / "XML").iterdir()),
            [],
        )
    finally:
        os.environ.pop("AGENT_API_KEY", None)
    os.environ.pop("OUTPUT_ROOT", None)

if failures:
    print("\nFAILURES:")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("\nAll folder-rule tests passed")
