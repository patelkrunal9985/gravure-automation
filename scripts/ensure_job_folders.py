"""Ensure NAS folders exist for all Gravure Jobs that are missing job_folder.

Scans all Gravure Jobs in ERPNext, and for any job without a job_folder,
creates the folder structure on the NAS and updates the ERP row.

Usage:
    python scripts/ensure_job_folders.py          # dry run
    python scripts/ensure_job_folders.py --apply  # create folders and update ERP
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NAS_ROOT = Path("\\\\192.168.31.15\\KGAUTOMATION")
JOB_SUBDIRS = ("XML", "Artpro Approved", "Kreativ Files", "Customer Files")


def build_folder_path(so: str, customer: str) -> Path:
    """Build NAS folder path from Sales Order number: <root>/<year>/<Month>/<Customer>/<SO>/"""
    s = (so or "").strip().upper()
    # KG2627060203 -> prefix=KG, fy=2627, month=06, serial=0203
    prefix = s[:2]
    fy = s[2:6]
    month_digits = s[6:8]
    month = int(month_digits)
    month_names = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]
    month_name = month_names[month - 1]
    cust = "".join(ch for ch in (customer or "") if ch not in '/\\:*?"<>|\t\r\n')
    cust = " ".join(cust.split()).strip(" .")
    return NAS_ROOT / fy / month_name / cust / s


def main() -> int:
    jobs = fr.get_list(
        'Gravure Job',
        ['name', 'job_folder', 'sales_order', 'customer', 'workflow_state'],
        limit=500,
        order_by='creation desc',
    )
    print(f"Found {len(jobs)} Gravure Jobs")
    print()

    missing = [j for j in jobs if not j.get("job_folder")]
    print(f"Jobs missing job_folder: {len(missing)}")
    for j in missing:
        print(f"  {j['name']}: SO={j.get('sales_order')!r} customer={j.get('customer')!r} state={j.get('workflow_state')!r}")

    if not missing:
        print("\nAll jobs have folders. Nothing to do.")
        return 0

    print()
    if not APPLY:
        print("DRY RUN - re-run with --apply to create folders and update ERP")
        return 0

    created = 0
    failed = 0
    for j in missing:
        name = j["name"]
        so = j.get("sales_order") or name
        customer = j.get("customer") or ""
        folder_path = build_folder_path(so, customer)
        erp_path = str(folder_path).replace("\\", "/")

        try:
            folder_path.mkdir(parents=True, exist_ok=True)
            for sub in JOB_SUBDIRS:
                (folder_path / sub).mkdir(exist_ok=True)

            fr.update("Gravure Job", name, {"job_folder": erp_path})
            print(f"  CREATED {name}: {erp_path}")
            created += 1
        except Exception as exc:
            print(f"  FAILED  {name}: {exc}")
            failed += 1

    print()
    print(f"Done: {created} created, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
