r"""Re-issue the sidecar parameter ticket for an existing Forge Pass.

The worker writes <pass>__ticket.xml automatically on every submit (worker 1.1).
This tool regenerates one on demand - to inspect what a station would receive,
or to drop a ticket next to artwork that was staged before 1.1 was deployed.

    py scripts/write_ticket_for_pass.py FP-2026-0003026
    py scripts/write_ticket_for_pass.py FP-2026-0003026 --out "Y:\inbox\process" --apply

Without --apply it only prints the XML. Values come from the Sales Order via
the ERP API; nothing is invented and nothing on the NAS is read.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "worker"))

import frappe_rest as fr  # noqa: E402
import forge_ticket as ft  # noqa: E402
import gravure_forge as gf  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pass_name", help="Forge Pass name, e.g. FP-2026-0003026")
    ap.add_argument("--out", help="folder to write the ticket into (needs --apply)")
    ap.add_argument("--apply", action="store_true", help="write the file instead of only printing")
    args = ap.parse_args()

    p = fr.get("/api/resource/Forge%20Pass/" + args.pass_name.replace(" ", "%20"))
    so_name, so_doc = ft.sales_order_for_job(fr, p.get("job"))

    xml = ft.build_ticket_xml(
        pass_name=p.get("name"),
        job_name=p.get("job") or "",
        sales_order_name=so_name,
        so_doc=so_doc,
        source_filename=p.get("source_filename") or "",
        source_sha256=p.get("source_sha256") or "",
        source_size=p.get("source_size") or "",
        action_code=p.get("action_code") or "",
        action_label=p.get("action_label") or p.get("action_code") or "",
        generated_on=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        worker_version=gf.FORGE_VERSION,
    )
    print(xml)

    if not args.apply:
        print("Dry run - pass --out <folder> --apply to write the ticket.")
        return 0
    if not args.out:
        print("--apply needs --out <folder>")
        return 1

    target = Path(args.out) / ft.ticket_name(p.get("name"))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name("." + target.name + ".part")
    tmp.write_text(xml, encoding="utf-8", newline="\n")
    tmp.replace(target)
    print(f"Wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
