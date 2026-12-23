#!/usr/bin/env python3
"""Build the Forge Separation workflow ticket for the Automation Engine.

The workflow is::

    Start  ->  PITSTOPTASK  ->  RUNSCRIPT  ->  OK
               (Forge Separation.eal)   (Forge-Separation.ps1)

The PitStop task runs ``Forge Separation.eal`` from the PitStop Action Lists
folder on the master server.  Its OutputDir / OutputName are empty, so it
transforms the local staged PDF in place.  The Run Script task then calls
``Forge-Separation.ps1``, which validates the transformed PDF, copies it to
the Forge outbox and writes the report, done and error markers.

The workflow is separate from ``swft/FORGE Process``.  The Process workflow
and ``Forge-Process.ps1`` are not touched by this builder.

Run::

    python ae/build_separation_workflow.py
    python ae/build_separation_workflow.py --name "swft/FORGE Separation"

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
from build_forge_workflow import (  # noqa: E402
    CR_ENTITY,
    LINE_END,
    build_ticket,
    resource_block,
)

OUT = HERE / "out"

DEFAULT_NAME = "swft/FORGE Separation"
PITSTOP_NODE = "PITSTOPTASK_1"
PITSTOP_LABEL = "Separation Transform"
RUNSCRIPT_NODE = "RUNSCRIPT_2"
RUNSCRIPT_LABEL = "Forge - Finalize Separation"
SCRIPT_FILE = "Forge-Separation.ps1"
SCRIPT_TYPE = "PWSH"
SCRIPT_ASSISTANT = "NONE"
ACTION_LIST_FILE = "Forge Separation.eal"
ACTION_LIST_URL = (
    "file://&lt;masterserver/&gt;/PitStop/Action Lists/" + ACTION_LIST_FILE
)

# The PITSTOPTASK ticket as the engine writes it.  The empty OutputDir and
# OutputName make PitStop modify the input file in place; the URL is XML
# escaped because this text lives inside the <AT_TTICKET> XML element.
PITSTOP_TICKET_LINES = [
    "AT_TTicket   {",
    '   [TICKET] = BG_TDict   {',
    '      [ "Name"  ] = "PITSTOPTASK/Default" ',
    '      [ "OutputContextsDefs"  ] = BG_TArray  {',
    '         [ 0 ] = "PitStopOK" ',
    '         [ 1 ] = "PitStopWarning" ',
    '         [ 2 ] = "PitStopError" ',
    '         [ 3 ] = "Error" ',
    '      } ',
    '      [ "PublicParameters"  ] = BG_TArray  {',
    '      } ',
    '      [ "CanHandleMultipleInput"  ] = TRUE ',
    '      [ "OutputContextsDefInfos"  ] = BG_TDict   {',
    '         [ "PitStopWarning"  ] = BG_TDict   {',
    '            [ "Name"  ] = "PitStopTask.OutputContext.PitStopWarning" ',
    '            [ "Type"  ] = "Warning" ',
    '         } ',
    '         [ "PitStopOK"  ] = BG_TDict   {',
    '            [ "Name"  ] = "PitStopTask.OutputContext.PitStopOk" ',
    '            [ "Type"  ] = "OK" ',
    '         } ',
    '         [ "PitStopError"  ] = BG_TDict   {',
    '            [ "Name"  ] = "PitStopTask.OutputContext.PitStopError" ',
    '            [ "Type"  ] = "Error" ',
    '         } ',
    '         [ "Error"  ] = BG_TDict   {',
    '            [ "Name"  ] = "PitStopTask.OutputContext.Error" ',
    '            [ "Type"  ] = "Error" ',
    '         } ',
    '      } ',
    '      [ "Revision"  ] = 0S ',
    '      [ "CreationTime"  ] = BG_TTime   {  5/3/2021 14:9:2.080  } ',
    '      [ "Version"  ] = 1S ',
    '   }',
    '   [TASK] = BG_TDict   {',
    '      [ "Name"  ] = "PITSTOPTASK" ',
    '      [ "DebugFlags"  ] = 0UL ',
    '      [ "OutputName_TE"  ] = "" ',
    '      [ "OutputName"  ] = "" ',
    '      [ "UserName"  ] = BG_TUserInfo   {"admin@eskw190090"       } ',
    '      [ "DebugLevel"  ] = 0UL ',
    '      [ "OutputDir_TE"  ] = "" ',
    '      [ "OutputDir"  ] = "" ',
    '   }',
    '   [INPUTS] = BG_TArray  {',
    '   }',
    '   [OUTPUTS] = BG_TArray  {',
    '   }',
    '   [PARAMETERS] = BG_TDict   {',
    '      [ "PitStopTask.Certified.UserState"  ] = "" ',
    '      [ "PitStopTask.FailError"  ] = TRUE ',
    '      [ "PitStopTask.Certified.UserPhone"  ] = "" ',
    '      [ "PitStopTask.Certified.UserCompany"  ] = "" ',
    '      [ "PitStopTask.Certified.User"  ] = "&lt;operator/&gt;" ',
    '      [ "PitStopTask.Certified.PreserveHistory"  ] = TRUE ',
    '      [ "PitStopTask.Report.Units"  ] = "MM" ',
    '      [ "PitStopTask.ICC.CMYK"  ] = "" ',
    '      [ "PitStopTask.Certified.UserMessage"  ] = "" ',
    '      [ "PitStopTask.WarnError"  ] = 1 ',
    '      [ "PitStopTask.Report.Type"  ] = "PDF" ',
    '      [ "PitStopTask.Profile"  ] = "" ',
    '      [ "PitStopTask.Certified.UserEmail"  ] = "" ',
    '      [ "PitStopTask.AllowChangesToNormalizedPDF"  ] = FALSE ',
    '      [ "PitStopTask.Certified.Comment"  ] = "" ',
    '      [ "PitStopTask.Certified.UserFax"  ] = "" ',
    '      [ "PitStopTask.Certified.UserCountry"  ] = "" ',
    '      [ "PitStopTask.Report.Language"  ] = "enUS" ',
    '      [ "PitStopTask.Certified.UserCity"  ] = "" ',
    '      [ "PitStopTask.Certified.UserStreet"  ] = "" ',
    '      [ "PitStopTask.ICC.Grayscale"  ] = "" ',
    '      [ "PitStopTask.Report"  ] = "&lt;fileurl/&gt;/&lt;file/&gt;_report" ',
    '      [ "PitStopTask.ICC.Enable"  ] = FALSE ',
    '      [ "PitStopTask.Actions"  ] = BG_TArray  {',
    '         [ 0 ] = BG_TDict   {',
    '            [ "URL"  ] = "{action_list_url}" ',
    '         } ',
    '      } ',
    '      [ "PitStopTask.ICC.Lab"  ] = "" ',
    '      [ "PitStopTask.Certified.UserPostalCode"  ] = "" ',
    '      [ "PitStopTask.GenerateReport"  ] = FALSE ',
    '      [ "PitStopTask.Certified.Certify"  ] = "MAKE_UNCERTIFIED" ',
    '      [ "PitStopTask.ICC.RGB"  ] = "" ',
    '   }',
    '   [RESULTS] = BG_TDict   {',
    '   }',
    "}",
]


def _ticket_text(lines: list[str]) -> bytes:
    return LINE_END.join(
        line.encode("utf-8") + CR_ENTITY for line in lines
    )


def pitstop_resource_block(node_name: str = PITSTOP_NODE,
                           action_list_url: str = ACTION_LIST_URL) -> bytes:
    lines = [line.replace("{action_list_url}", action_list_url)
             for line in PITSTOP_TICKET_LINES]
    return (
        b'<resources><resource id="' + node_name.encode("ascii") + b'"><AT_TTICKET>'
        + _ticket_text(lines) + LINE_END
        + b"</AT_TTICKET></resource></resources>"
    )


def _inner_resource(block: bytes) -> bytes:
    prefix = b"<resources>"
    suffix = b"</resources>"
    if not (block.startswith(prefix) and block.endswith(suffix)):
        raise ValueError("not a resources block")
    return block[len(prefix):-len(suffix)]


def workflow_xml(*,
                 pitstop_node: str = PITSTOP_NODE,
                 pitstop_label: str = PITSTOP_LABEL,
                 runscript_node: str = RUNSCRIPT_NODE,
                 runscript_label: str = RUNSCRIPT_LABEL,
                 script_file: str = SCRIPT_FILE,
                 script_type: str = SCRIPT_TYPE,
                 assistant: str = SCRIPT_ASSISTANT,
                 action_list_url: str = ACTION_LIST_URL) -> bytes:
    """Return the complete jBPM process definition of the workflow."""
    pitstop_res = _inner_resource(pitstop_resource_block(pitstop_node, action_list_url))
    runscript_res = _inner_resource(resource_block(
        node_name=runscript_node,
        ticket="RUNSCRIPT/Default",
        task="RUNSCRIPT",
        script_file=script_file,
        script_type=script_type,
        assistant=assistant,
    ))
    resources = b"<resources>" + pitstop_res + runscript_res + b"</resources>"

    pitstop_task = (
        f'<node name="{pitstop_node}">'
        '<action class="bstask">'
        '<warningpolicy>dedicatedhandling</warningpolicy>'
        '<taskname>PITSTOPTASK</taskname>'
        f'<resourceref>{pitstop_node}</resourceref>'
        f'<label>{pitstop_label}</label>'
        '<extrapins>'
        '<extrapin enabled="0" exitstate="0,1" name="Inputs" typ="inputs"/>'
        '<extrapin enabled="0" name="Reports" typ="reports"/>'
        '</extrapins>'
        '</action>'
        f'<transition name="{pitstop_node}PitStopOK/1" to="{runscript_node}" />'
        f'<transition name="{pitstop_node}PitStopWarning/1" to="{runscript_node}" />'
        f'<transition name="{pitstop_node}PitStopError/1" to="errorcontinue_implicit" />'
        f'<transition name="{pitstop_node}Error/1" to="errorcontinue_implicit" />'
        '</node>'
    )
    runscript_task = (
        f'<node name="{runscript_node}">'
        '<action class="bstask">'
        '<warningpolicy>okonwarning</warningpolicy>'
        '<taskname>RUNSCRIPT</taskname>'
        f'<resourceref>{runscript_node}</resourceref>'
        f'<label>{runscript_label}</label>'
        '<extrapins>'
        '<extrapin name="Inputs" enabled="0" typ="inputs" exitstate="0,1" />'
        '</extrapins>'
        '</action>'
        f'<transition name="{runscript_node}OK/1" to="OutputCondition_3" />'
        f'<transition name="{runscript_node}Warning/1" to="OutputCondition_3" />'
        f'<transition name="{runscript_node}Error/1" to="errorcontinue_implicit" />'
        '</node>'
    )
    start = (
        '<start-state name="InputCondition_1">'
        f'<transition name="InputCondition_1OK/1" to="{pitstop_node}" />'
        '</start-state>'
    )
    ends = (
        '<end-state name="OutputCondition_3" outctxt="OutputCondition_3" />'
        '<end-state name="errorcontinue_implicit" type="errorcontinue" '
        'outctxt="errorcontinue_implicit" implicit="1" />'
    )
    layout = (
        '<layout>'
        '<wfelement name="InputCondition_1"><preflocx>4500</preflocx>'
        '<preflocy>5867</preflocy><label>Start</label></wfelement>'
        f'<wfelement name="{pitstop_node}"><preflocx>4800</preflocx>'
        f'<preflocy>5867</preflocy><label>{pitstop_label}</label></wfelement>'
        f'<wfelement name="{runscript_node}"><preflocx>5200</preflocx>'
        f'<preflocy>5867</preflocy><label>{runscript_label}</label></wfelement>'
        '<wfelement name="OutputCondition_3"><preflocx>5500</preflocx>'
        '<preflocy>5867</preflocy><label>OK</label></wfelement>'
        '</layout>'
    )
    return (
        b'<?xml version="1.0" encoding="UTF-8"?>' + LINE_END
        + b'<bswf:process-definition xmlns:bswf="urn:jbpm.org:jpdl-3.2">'
        + (pitstop_task + runscript_task + start + ends).encode("utf-8")
        + resources + layout.encode("utf-8")
        + b'<extra><stickynotes /></extra></bswf:process-definition>' + LINE_END
    )


def self_test() -> int:
    xml = workflow_xml()
    ticket = build_ticket(DEFAULT_NAME, xml)
    parsed = bg_ticket.parse_ticket(ticket)
    name = bg_ticket.map_get(parsed.ticket_info, "Name")
    block = bg_ticket.map_get_node(parsed.parameters, "WorkFlowDefinition")
    if block is None or gzip.decompress(block.value.data) != xml:
        print("SELF TEST FAILED: the definition is not in the ticket")
        return 1
    checks = [
        name == DEFAULT_NAME,
        b"<taskname>PITSTOPTASK</taskname>" in xml,
        b"<taskname>RUNSCRIPT</taskname>" in xml,
        b"[ \"OutputDir\"  ] = \"\" " in xml,
        b"[ \"OutputName\"  ] = \"\" " in xml,
        b"[ \"OutputDir_TE\"  ] = \"\" " in xml,
        b"[ \"OutputName_TE\"  ] = \"\" " in xml,
        ACTION_LIST_URL.encode() in xml,
        ('[ "SCRIPT_FILE"  ] = "%s" ' % SCRIPT_FILE).encode() in xml,
        ('[ "SCRIPT_TYPE"  ] = "%s" ' % SCRIPT_TYPE).encode() in xml,
        b'<transition name="PITSTOPTASK_1PitStopOK/1" to="RUNSCRIPT_2" />' in xml,
        b'<transition name="RUNSCRIPT_2OK/1" to="OutputCondition_3" />' in xml,
    ]
    if not all(checks):
        print("SELF TEST FAILED: workflow structure differs")
        for index, ok in enumerate(checks):
            print(f"  {'ok  ' if ok else 'FAIL'} check {index}")
        return 1
    print(f"self test ok: separation workflow ticket ({len(ticket)} bytes)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default=DEFAULT_NAME,
                        help="the ticket name, for example 'swft/FORGE Separation'")
    parser.add_argument("--out", default=str(OUT),
                        help="output folder (default: ae/out)")
    parser.add_argument("--self-test", action="store_true",
                        help="only run the round-trip self test")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    xml = workflow_xml()
    stem = args.name.split("/")[-1].replace(" ", "_")
    xml_path = out / f"{stem}.workflow.xml"
    xml_path.write_bytes(xml)
    ticket = build_ticket(args.name, xml)
    ticket_path = out / f"{stem}.ticket"
    ticket_path.write_bytes(ticket)
    parsed = bg_ticket.parse_ticket(ticket)
    if gzip.decompress(bg_ticket.map_get_node(
            parsed.parameters, "WorkFlowDefinition").value.data) != xml:
        print("FAIL: the workflow definition did not survive the ticket", file=sys.stderr)
        return 1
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
