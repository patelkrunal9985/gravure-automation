#!/usr/bin/env python3
"""Build the Forge workflow ticket for the Automation Engine.

The workflow is written as a ticket file in the Automation Engine's own
binary format. The ticket is then handed to the ticket server with the
``Save`` call of the AE client library (see ``ForgeTicketTool.java``), so the
server performs its normal handling: it writes the ticket file, updates
``tickets.idx`` and publishes the change to the running clients.

The workflow itself is::

    Start  ->  FORGE - Prepare  ->  OK

``FORGE - Prepare`` is a Run Script task that calls ``Forge-Process.ps1``
from the script runner folder of the engine. The script reads its settings
from ``forge-station.json``, so the workflow carries no parameters.

Run::

    python ae/build_forge_workflow.py --name "swft/FORGE Process"

The result is written to ``ae/out/``.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bg_ticket  # noqa: E402

TEMPLATES = HERE / "templates"
OUT = HERE / "out"

TEMPLATE_TICKET = TEMPLATES / "workflow_ticket.template"
REFERENCE_XML = TEMPLATES / "runscript_probe_reference.xml"

# --- what the workflow contains -------------------------------------------------

NODE_NAME = "RUNSCRIPT_1"
STEP_LABEL = "FORGE - Prepare"
TASK_NAME = "RUNSCRIPT"
TASK_TICKET = "RUNSCRIPT/Default"
SCRIPT_FILE = "Forge-Process.ps1"
SCRIPT_TYPE = "PWSH"          # PowerShell script
SCRIPT_ASSISTANT = "NONE"    # the master sends the script to its own script runner
SCRIPT_PARAMETERS: list[str] = []

# The engine writes the ticket text with a carriage return entity and a
# carriage return / line feed pair behind every line.
LINE_END = b"\r\r\n"
CR_ENTITY = b"&#xD;"

RESOURCE_LINES = [
    "AT_TTicket   {",
    '   [TICKET] = BG_TDict   {',
    '      [ "Name"  ] = "{ticket}" ',
    '      [ "Version"  ] = 1S ',
    '      [ "CanHandleMultipleInput"  ] = TRUE ',
    '      [ "Revision"  ] = 0S ',
    '      [ "PublicParameters"  ] = BG_TArray  {',
    '      } ',
    '   }',
    '   [TASK] = BG_TDict   {',
    '      [ "OutputDir"  ] = "" ',
    '      [ "Name"  ] = "{task}" ',
    '   }',
    '   [INPUTS] = BG_TArray  {',
    '   }',
    '   [OUTPUTS] = BG_TArray  {',
    '   }',
    '   [PARAMETERS] = BG_TDict   {',
    '      [ "SCRIPT_APPLICATION"  ] = "" ',
    '      [ "SCRIPT_FILE"  ] = "{script_file}" ',
    '      [ "SCRIPT_TYPE"  ] = "{script_type}" ',
    '      [ "SCRIPT_ASSISTANT"  ] = "{assistant}" ',
    '      [ "SCRIPT_PARAMETERS"  ] = BG_TArray  {',
    '      } ',
    '   }',
    '   [RESULTS] = BG_TDict   {',
    '   }',
    "}",
]


def xml_escape(value: str) -> str:
    amp, lt, gt, quot = chr(38), chr(60), chr(62), chr(34)
    return (value.replace(amp, amp + "amp;").replace(lt, amp + "lt;")
            .replace(gt, amp + "gt;").replace(quot, amp + "quot;"))


def _fill(line: str, ticket: str, task: str, script_file: str,
          script_type: str, assistant: str) -> str:
    for token, value in (("{ticket}", ticket), ("{task}", task),
                         ("{script_file}", script_file),
                         ("{script_type}", script_type),
                         ("{assistant}", assistant)):
        line = line.replace(token, value)
    return line


def resource_block(node_name: str = NODE_NAME,
                   ticket: str = TASK_TICKET,
                   task: str = TASK_NAME,
                   script_file: str = SCRIPT_FILE,
                   script_type: str = SCRIPT_TYPE,
                   assistant: str = SCRIPT_ASSISTANT,
                   parameters: list[str] | None = None) -> bytes:
    """The ``<resources>`` part: the Run Script task as the engine writes it."""
    parameters = SCRIPT_PARAMETERS if parameters is None else parameters

    lines: list[str] = []
    for line in RESOURCE_LINES:
        if '"SCRIPT_PARAMETERS"' in line:
            lines.append(_fill(line, ticket, task, script_file, script_type, assistant))
            for index, value in enumerate(parameters):
                lines.append(f'         [ {index} ] = "{xml_escape(value)}" ')
            continue
        lines.append(_fill(line, ticket, task, script_file, script_type, assistant))

    text = LINE_END.join(line.encode("utf-8") + CR_ENTITY for line in lines)
    return (b"<resources><resource id=\"" + node_name.encode("ascii") +
            b"\"><AT_TTICKET>" + text + LINE_END +
            b"</AT_TTICKET></resource></resources>")


def workflow_xml(node_name: str = NODE_NAME,
                 step_label: str = STEP_LABEL,
                 resources: bytes | None = None) -> bytes:
    """The complete jBPM process definition of the workflow."""
    if resources is None:
        resources = resource_block(node_name)

    node = (
        f'<node name="{node_name}">'
        '<action class="bstask">'
        '<warningpolicy>okonwarning</warningpolicy>'
        f'<taskname>{TASK_NAME}</taskname>'
        f'<resourceref>{node_name}</resourceref>'
        f'<label>{step_label}</label>'
        '<extrapins><extrapin name="Inputs" enabled="0" typ="inputs" exitstate="0,1" /></extrapins>'
        '</action>'
        f'<transition name="{node_name}OK/1" to="OutputCondition_2" />'
        f'<transition name="{node_name}Warning/1" to="OutputCondition_2" />'
        f'<transition name="{node_name}Error/1" to="errorcontinue_implicit" />'
        '</node>'
    )

    start = ('<start-state name="InputCondition_1">'
             f'<transition name="InputCondition_1OK/1" to="{node_name}" />'
             '</start-state>')

    ends = ('<end-state name="OutputCondition_2" outctxt="OutputCondition_2" />'
            '<end-state name="errorcontinue_implicit" type="errorcontinue" '
            'outctxt="errorcontinue_implicit" implicit="1" />')

    layout = (
        '<layout>'
        f'<wfelement name="{node_name}"><preflocx>5162</preflocx><preflocy>5867</preflocy>'
        f'<label>{step_label}</label></wfelement>'
        '<wfelement name="InputCondition_1"><preflocx>4941</preflocx><preflocy>5867</preflocy>'
        '<label>Start</label></wfelement>'
        '<wfelement name="OutputCondition_2"><preflocx>5376</preflocx><preflocy>5867</preflocy>'
        '<label>OK</label></wfelement>'
        '</layout>'
    )

    return (b'<?xml version="1.0" encoding="UTF-8"?>' + LINE_END +
            b'<bswf:process-definition xmlns:bswf="urn:jbpm.org:jpdl-3.2">' +
            node.encode("utf-8") + start.encode("utf-8") + ends.encode("utf-8") +
            resources + layout.encode("utf-8") +
            b'<extra><stickynotes /></extra></bswf:process-definition>' + LINE_END)


def _data_block(data: bytes) -> bg_ticket.BGValue:
    block = bg_ticket.BGDataBlock(declared_size=len(data),
                                  payload_length=len(data),
                                  data=data)
    return bg_ticket.BGValue("data_block", block)


def build_ticket(name: str, xml: bytes,
                 template: Path = TEMPLATE_TICKET) -> bytes:
    """Clone a workflow ticket and give it the new name and definition."""
    ticket = bg_ticket.parse_ticket(template.read_bytes())

    # the ticket name, for example "swft/FORGE Process"
    bg_ticket.map_set(ticket.ticket_info, "Name", bg_ticket.BGValue("string", name))

    # the workflow definition, stored as a compressed data block
    compressed = gzip.compress(xml, 9, mtime=0)
    bg_ticket.map_set(ticket.parameters, "WorkFlowDefinition", _data_block(compressed))

    # a fresh creation time, the engine uses it to order the ticket list
    stamp = bg_ticket.BGDate(seconds=int(__import__("time").time()),
                             fraction_microseconds=0,
                             seconds_width=4)
    bg_ticket.map_set(ticket.ticket_info, "CreationTime",
                      bg_ticket.BGValue("date", stamp))

    data = bg_ticket.serialize_ticket(ticket)
    return data


def self_test() -> int:
    """Rebuild the engine's own Run Script workflow and compare it byte for byte."""
    if not REFERENCE_XML.exists():
        print("no reference file, skipping")
        return 0

    reference = REFERENCE_XML.read_bytes()
    # the reference workflow is the same shape but without the transitions
    node = (
        '<node name="RUNSCRIPT_3"><action class="bstask">'
        '<warningpolicy>okonwarning</warningpolicy>'
        '<taskname>RUNSCRIPT</taskname>'
        '<resourceref>RUNSCRIPT_3</resourceref>'
        '<label>Run Script</label>'
        '<extrapins><extrapin name="Inputs" enabled="0" typ="inputs" exitstate="0,1" /></extrapins>'
        '</action>'
        '<transition name="RUNSCRIPT_3Error/1" to="errorcontinue_implicit" />'
        '</node>'
    )
    start = '<start-state name="InputCondition_1" />'
    ok_end = '<end-state name="OutputCondition_2" outctxt="OutputCondition_2" />'
    error_end = ('<end-state name="errorcontinue_implicit" type="errorcontinue" '
                 'outctxt="errorcontinue_implicit" implicit="1" />')
    layout = (
        '<layout>'
        '<wfelement name="InputCondition_1"><preflocx>5511</preflocx><preflocy>5895</preflocy>'
        '<label>Start</label></wfelement>'
        '<wfelement name="OutputCondition_2"><preflocx>6813</preflocx><preflocy>5895</preflocy>'
        '<label>OK</label></wfelement>'
        '<wfelement name="RUNSCRIPT_3"><preflocx>6041</preflocx><preflocy>5657</preflocy>'
        '<label>Run Script</label></wfelement>'
        '</layout>'
    )
    resources = resource_block(node_name="RUNSCRIPT_3", ticket="RUNSCRIPT/Default",
                               script_file="", script_type="", assistant="NONE")
    rebuilt = (b'<?xml version="1.0" encoding="UTF-8"?>' + LINE_END +
               b'<bswf:process-definition xmlns:bswf="urn:jbpm.org:jpdl-3.2">' +
               start.encode() + ok_end.encode() + node.encode() + error_end.encode() +
               resources + layout.encode() +
               b'<extra><stickynotes /></extra></bswf:process-definition>' + LINE_END)

    if rebuilt != reference:
        print("SELF TEST FAILED: the rebuilt workflow differs from the engine's own")
        for index, (a, b) in enumerate(zip(rebuilt, reference)):
            if a != b:
                print(f"  first difference at byte {index}")
                print(f"  rebuilt : {rebuilt[max(0, index - 40):index + 40]!r}")
                print(f"  original: {reference[max(0, index - 40):index + 40]!r}")
                break
        else:
            print(f"  length differs: {len(rebuilt)} vs {len(reference)}")
        return 1

    print(f"self test ok: the workflow is rebuilt byte for byte ({len(rebuilt)} bytes)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="swft/FORGE Process",
                        help="the ticket name, for example 'swft/FORGE Process'")
    parser.add_argument("--label", default=STEP_LABEL,
                        help="the label of the step on the canvas")
    parser.add_argument("--script", default=SCRIPT_FILE,
                        help="the script the Run Script task calls")
    parser.add_argument("--self-test", action="store_true",
                        help="only run the byte for byte self test")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    OUT.mkdir(exist_ok=True)

    xml = workflow_xml(step_label=args.label,
                       resources=resource_block(script_file=args.script))
    xml_path = OUT / (args.name.split("/")[-1].replace(" ", "_") + ".workflow.xml")
    xml_path.write_bytes(xml)

    ticket = build_ticket(args.name, xml)
    ticket_path = OUT / (args.name.split("/")[-1].replace(" ", "_") + ".ticket")
    ticket_path.write_bytes(ticket)

    print(f"workflow xml  : {xml_path} ({len(xml)} bytes)")
    print(f"ticket file   : {ticket_path} ({len(ticket)} bytes)")
    print(f"ticket name   : {args.name}")
    print()
    print("save it with:")
    print('  java -cp "build;<ae classes>\\*" ForgeTicketTool <host> save '
          f'"{ticket_path}" "{args.name}"')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
