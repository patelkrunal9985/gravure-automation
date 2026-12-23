#!/usr/bin/env python3
"""Build the PitStop action list for the Forge Separation action.

The action list holds two PitStop actions:

1. *Convert process to DeviceN* (action id 4339) with the option
   "Keep overprint behaviour" (``/0 1``).  This converts DeviceCMYK objects
   to DeviceN separations while leaving existing DeviceN and Separation
   colour spaces intact.
2. The Enfocus action-list wrapper (id 1215) that runs it as one action list.

The opposite option (``/0 0``, "Use minimal color plates") rewrites the
colour spaces per object into degenerate ``/Cyan /None /None /None``-style
namesets.  It was tested on the FROOTOLA artwork and is deliberately not
offered here.

The generated file is the same small PDF-based ``.eal`` format PitStop Pro
reads.  It is written deterministically, so the file on the Automation
Engine/ PitStop server can be compared byte for byte with the repository
build.

Run::

    python ae/build_separation_action_list.py
    python ae/build_separation_action_list.py --out "Forge Separation.eal"

The result is written to ``ae/out/Forge_Separation.eal`` by default.
"""

from __future__ import annotations

import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"

ACTION_LIST_NAME = "Forge Separation"
ACTION_LIST_ID = 4339          # PitStop: Convert process to DeviceN
ACTION_TYPE = 1                # the conversion action
WRAPPER_ID = 1215              # Enfocus action list wrapper
WRAPPER_TYPE = 4
KEEP_OVERPRINT = 1             # /0 1 = Keep overprint behaviour
CREATED = "D:20261223000000+05'30'"

DESCRIPTION = (
    "Forge Separation: converts DeviceCMYK objects to DeviceN separations "
    "while leaving existing DeviceN and Separation colour spaces intact. "
    "Option keep_overprint=1 (Keep overprint behaviour)."
)


def _pdf_string(value: str) -> bytes:
    """A PDF literal string, with parentheses and backslashes escaped."""
    escaped = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return b"(" + escaped.encode("ascii") + b")"


def build_eal(*, keep_overprint: int = KEEP_OVERPRINT,
              created: str = CREATED) -> bytes:
    """Return the complete ``Forge Separation.eal`` bytes.

    ``keep_overprint`` is the value of the action's ``/0`` option: 1 is
    "Keep overprint behaviour" (the safe, nameset-preserving choice), 0 is
    "Use minimal color plates" (kept only so tests can prove it is not
    used).
    """
    if keep_overprint not in (0, 1):
        raise ValueError("keep_overprint must be 0 or 1")
    stamp = _pdf_string(created)

    objects: dict[int, bytes] = {}
    objects[1] = (
        b"<</Author" + _pdf_string("Forge")
        + b"/Company" + _pdf_string("Forge")
        + b"/Description" + _pdf_string(DESCRIPTION)
        + b"/LastChanged" + stamp
        + b"/LastChanged2" + stamp
        + b"/LastChanged3" + stamp
        + b"/Name" + _pdf_string(ACTION_LIST_NAME)
        + b"/Password()>>"
    )
    objects[2] = b"<</PitStop 7 0 R>>"
    objects[3] = b"<</CreationDate" + stamp + b"/ModDate" + stamp + b">>"
    objects[4] = b"<</Count 2/Kids[6 0 R 8 0 R]/Type/Pages>>"
    objects[5] = b"[1]"
    objects[6] = b"<</MediaBox[0 0 500 500]/Parent 4 0 R/Resources<</>>/Type/Page>>"
    objects[7] = b"<</NextIDWithinDatabase 1/ActionListDatabase[11 0 R]>>"
    objects[8] = b"<</MediaBox[0 0 500 500]/Parent 4 0 R/Resources<</>>/Type/Page>>"
    objects[9] = b"<</Pages 4 0 R/Metadata 12 0 R/Type/Catalog/FICL:Enfocus 2 0 R>>"
    objects[10] = b"[1]"
    data = (
        "<<"
        f"/0 {keep_overprint}/100000 {ACTION_LIST_ID}/100001 {ACTION_TYPE}"
        "/100003 true/100004 2/100005 10 0 R/100006 2/100007 false"
        ">>"
        "<<"
        f"/100000 {WRAPPER_ID}/100001 {WRAPPER_TYPE}"
        "/100003 false/100004 1/100005 10 0 R/100006 1/100007 false"
        ">>"
    )
    objects[11] = (
        "<<"
        "/IDWithinDatabase 0/Type/ActionList/Creator/PitStop/Version 1/Data"
        + data
        + "/Info 1 0 R>>"
    ).encode("ascii")

    date_text = created.replace("D:", "")
    xmp = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 9.1">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/">\n'
        f'   <xmp:CreateDate>{created}</xmp:CreateDate>'
        f'<xmp:MetadataDate>{created}</xmp:MetadataDate>'
        f'<xmp:ModifyDate>{created}</xmp:ModifyDate>\n'
        "  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    ).encode("utf-8")
    objects[12] = (
        b"<</Length " + str(len(xmp)).encode("ascii")
        + b"/Subtype/XML/Type/Metadata>>stream\n" + xmp + b"\nendstream"
    )

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for number in range(1, 13):
        offsets[number] = len(buf)
        buf += f"{number} 0 obj\n".encode("ascii") + objects[number] + b"\nendobj\n"
    xref = len(buf)
    buf += b"xref\n0 13\n0000000000 65535 f \n"
    for number in range(1, 13):
        buf += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    buf += (
        b"trailer\n"
        + b"<</Root 9 0 R/Info 3 0 R/Size 13"
        + b"/ID[<0123456789abcdef0123456789abcdef>"
        + b"<fedcba9876543210fedcba9876543210>]>>\n"
        + f"startxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(OUT / "Forge_Separation.eal"),
                        help="where to write the .eal file")
    args = parser.parse_args(argv)

    data = build_eal()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"action list : {out} ({len(data)} bytes)")
    print(f"action id   : {ACTION_LIST_ID} (Convert process to DeviceN)")
    print(f"option /0   : {KEEP_OVERPRINT} (Keep overprint behaviour)")
    print("install to  : <masterserver>\\PitStop\\Action Lists\\Forge Separation.eal")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
