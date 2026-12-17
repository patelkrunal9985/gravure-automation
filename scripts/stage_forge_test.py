"""Stage a test file for the Forge workflow on the NAS.

The file is put in the inbox of the processing station with a job spec, the
same way the Forge worker does it. It is used to test the workflow by hand.

usage: python scripts/stage_forge_test.py [--pass FP-2026-0009001]
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

INBOX = Path(r"\\192.168.31.15\forge_staging\inbox\process")
SOURCE = Path(r"Y:\2627\July\BULLION FLEXI PACK PVT LTD\VENUSIA CARAPLUS LOTION 100 ML-SALES PACK\Customer Files\KG2627070276.pdf")

# the values of sales order KG2627070043
JOB = {
    "job": "KG2627070043",
    "job_name": "VENUSIA CARAPLUS LOTION 100 ML-SALES PACK",
    "customer": "BULLION FLEXI PACK PVT LTD",
    "job_type": "DCRC",
    "design_width_mm": 175.0,
    "design_height_mm": 108.6,
    "repeats": 3.0,
    "steps": 5.0,
    "cylinder_diameter_mm": 172.84,
    "full_width_mm": 720.0,
    "material_width_mm": 525.0,
    "print_on": "Polyester",
    "printing_side": "Reverse",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pass-id", dest="pass_id", default="FP-2026-0009001")
    parser.add_argument("--source", default=str(SOURCE))
    parser.add_argument("--action", default="process")
    parser.add_argument("--suffix", default="_processed")
    parser.add_argument("--state", default="Converted")
    args = parser.parse_args()

    source = Path(args.source)
    if not source.is_file():
        print(f"source not found: {source}")
        return 1

    INBOX.mkdir(parents=True, exist_ok=True)
    staged = INBOX / f"{args.pass_id}__{source.name}"
    shutil.copy2(source, staged)

    spec = {
        "spec_version": 1,
        "pass_id": args.pass_id,
        "action_code": args.action,
        "action_label": args.action.capitalize(),
        "output_suffix": args.suffix,
        "result_state": args.state,
        "job": JOB["job"],
        "job_name": JOB["job_name"],
        "customer": JOB["customer"],
        "job_type": JOB["job_type"],
        "source_filename": source.name,
        "source_sha256": "",
        "source_size": source.stat().st_size,
        "design_width_mm": JOB["design_width_mm"],
        "design_height_mm": JOB["design_height_mm"],
        "repeats": JOB["repeats"],
        "steps": JOB["steps"],
        "cylinder_diameter_mm": JOB["cylinder_diameter_mm"],
        "full_width_mm": JOB["full_width_mm"],
        "material_width_mm": JOB["material_width_mm"],
        "print_on": JOB["print_on"],
        "printing_side": JOB["printing_side"],
        "target_width_mm": JOB["design_width_mm"],
        "target_height_mm": JOB["design_height_mm"],
        "target_source": "design_width/design_height",
        "job_checks": [],
        "generated_on": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    spec_path = INBOX / f"{args.pass_id}.job.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")

    print(f"staged : {staged} ({staged.stat().st_size} bytes)")
    print(f"spec   : {spec_path}")
    print()
    print("run the workflow with:")
    print(f'  java -cp "build;<ae classes>\\*" ForgeWorkflowLauncher 192.168.31.145 '
          f'"swft/FORGE Process" "{staged}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
