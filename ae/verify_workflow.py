"""Verify a built workflow ticket: parse it and check the definition."""

import gzip
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bg_ticket  # noqa: E402


def main() -> int:
    ticket_path = Path(sys.argv[1])
    xml_path = Path(sys.argv[2]) if len(sys.argv) > 2 else None

    data = ticket_path.read_bytes()
    ticket = bg_ticket.parse_ticket(data)
    rebuilt = bg_ticket.serialize_ticket(ticket)
    if rebuilt != data:
        print("FAIL: the ticket does not survive a byte round trip")
        return 1
    print(f"ticket round trip ok ({len(data)} bytes)")

    name = bg_ticket.map_get(ticket.ticket_info, "Name")
    task = bg_ticket.map_get(ticket.task_info, "Name")
    print(f"ticket name : {name}")
    print(f"task name   : {task}")

    block = bg_ticket.map_get_node(ticket.parameters, "WorkFlowDefinition")
    if block is None:
        print("FAIL: no WorkFlowDefinition")
        return 1
    xml = gzip.decompress(block.value.data).decode("utf-8")
    print(f"definition  : {len(xml)} bytes")

    if xml_path:
        expected = xml_path.read_bytes().decode("utf-8")
        if expected != xml:
            print("FAIL: the definition in the ticket differs from the xml file")
            return 1
        print("definition matches the xml file")

    checks = {
        "run script node": '<taskname>RUNSCRIPT</taskname>' in xml,
        "step label": '<label>FORGE - Prepare</label>' in xml,
        "script file": '[ "SCRIPT_FILE"  ] = "Forge-Process.ps1" ' in xml,
        "script type": '[ "SCRIPT_TYPE"  ] = "PWSH" ' in xml,
        "start transition": '<transition name="InputCondition_1OK/1" to="RUNSCRIPT_1" />' in xml,
        "ok transition": '<transition name="RUNSCRIPT_1OK/1" to="OutputCondition_2" />' in xml,
        "error transition": '<transition name="RUNSCRIPT_1Error/1" to="errorcontinue_implicit" />' in xml,
    }
    ok = True
    for label, passed in checks.items():
        print(f"  {'ok  ' if passed else 'FAIL'} {label}")
        ok = ok and passed
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
