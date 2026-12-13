#!/usr/bin/env python3
"""
Gravure job-card PDF -> generalized N-color XML job ticket.

Handles 1..10 color rows (one cylinder per filled color).
Reads the standard ERP "job card" PDF, applies shop rules (rules.json),
and writes:
  <JobNo>_master.xml              (one job, all cylinders)
  <JobNo>_CYL<n>_<color>.xml      (one per cylinder, for RIP hot folders)
  <JobNo>_summary.md              (human-readable)

Usage:
  python parse_jobcard.py "C:\\path\\to\\KG2627070276.pdf"
  python parse_jobcard.py --text some_extracted.txt --jobno TEST01   (offline test)
"""
import sys, os, re, json, math
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
OUT_ROOT = HERE.parent / "orders"

# ---------------------------------------------------------------- extraction
def extract_pdf_text(pdf_path):
    from pypdf import PdfReader
    r = PdfReader(str(pdf_path))
    return "\n".join((p.extract_text() or "") for p in r.pages)

def _search(pattern, text, default="", flags=re.IGNORECASE | re.MULTILINE):
    m = re.search(pattern, text, flags)
    return m.group(1).strip() if m else default

def _between(text, start, end):
    m = re.search(re.escape(start) + r"\s*([\s\S]*?)\s*" + re.escape(end), text, re.IGNORECASE)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""

# ---------------------------------------------------------------- color table
def parse_colors(text):
    """Return {row_number: color_name}. Handles 2-column (1-5 | 6-10) and single-column layouts."""
    m = re.search(r"Color Specifications\s*([\s\S]*?)Artwork Details", text, re.IGNORECASE)
    if not m:
        return {}
    block = m.group(1)
    colors = {}
    for line in block.splitlines():
        tokens = line.split()
        if not tokens or not tokens[0].isdigit():
            continue
        left = int(tokens[0])
        if left < 1 or left > 10:
            continue
        rest = tokens[1:]
        right = left + 5                       # right column is row+5
        idx = None
        for i, t in enumerate(rest):
            if t == str(right):
                idx = i
                break
        if idx is not None:
            left_color = " ".join(rest[:idx]).strip()
            right_color = " ".join(rest[idx + 1:]).strip()
            if left_color:
                colors[left] = left_color
            if right_color:
                colors[right] = right_color
        else:
            color = " ".join(rest).strip()
            if color:
                colors[left] = color
    return colors

# ---------------------------------------------------------------- descriptors
def parse_fields(text):
    f = {}
    f["OrderNo"]      = _search(r"Order No:\s*(\S+)", text)
    f["JobName"]      = _search(r"Job Name:\s*([^\n]+)", text)
    f["Fabrication"]  = _search(r"Fabrication:\s*(\d+)", text)
    f["TotalCyl"]     = _search(r"Total Cylinders:\s*(\d+)", text)
    f["OrderDate"]    = _search(r"\bDate:\s*([0-9]{2}-[0-9]{2}-[0-9]{4})", text)
    f["DeliveryDate"] = _search(r"Delivery:\s*([0-9]{2}-[0-9]{2}-[0-9]{4})", text)
    f["BillingName"]  = _search(r"^Name:\s*(.+)$", text)
    f["ShipTo"]       = _between(text, "Ship:", "Address:")
    f["ShipAddress"]  = _between(text, "Address:", "Drawing Specifications")

    # geometry
    f["BoreOD"]       = _search(r"Bore OD\s+([0-9.]+)", text)
    f["FinalDia"]     = _search(r"Final Dia\s+([0-9.]+)", text)
    f["MSDia"]        = _search(r"MS Dia\s+([0-9.]+)", text)
    f["KeywayDepth"]  = _search(r"Keyway\s+Depth\s+([0-9.]+)", text)
    f["KeywayWidth"]  = _search(r"Keyway\s+Width\s+([0-9.]+)", text)
    f["KeywayType"]   = _search(r"Keyway\s+Type\s+([A-Za-z]+)", text)
    f["Degrees"]      = _search(r"Degrees\s+([0-9.]+)", text)

    # design / layout
    dh = re.search(r"Design\s+Height\s+([0-9.]+)\s*X\s*([0-9.]+)", text, re.IGNORECASE)
    dw = re.search(r"Design\s+Width\s+([0-9.]+)\s*X\s*([0-9.]+)", text, re.IGNORECASE)
    f["DesignHeight"] = dh.group(1) if dh else ""
    f["RepeatsAround"]= dh.group(2) if dh else "1"
    f["DesignWidth"]  = dw.group(1) if dw else ""
    f["LanesAcross"]  = dw.group(2) if dw else "1"
    f["AddWidth"]     = _search(r"Add Width\s+([0-9.]+)", text)
    f["EngraveCircum"]= _search(r"Engrave\s+Circum\s+([0-9.]+)", text)
    f["EngraveWidth"] = _search(r"Engrave\s+Width\s+([0-9.]+)", text)
    f["CylCircum"]    = _search(r"Cyl\.\s*Circum\s+([0-9.]+)", text)
    f["CylLength"]    = _search(r"Cyl\.\s*Length\s+([0-9.]+)", text)

    # print
    f["PrintSide"]    = _search(r"Printing Side\s+([A-Za-z]+)", text)
    f["ProofOn"]      = _search(r"Proof On\s+([A-Za-z]+)", text)
    f["SubstrateRaw"] = _search(r"Proof On2\s+([^\n]+)", text)
    f["ScreenRuling"] = _search(r"(?:Screen Ruling|LPI|Ruling)\s*[:=]?\s*(\d+)", text)

    f["Colors"] = parse_colors(text)
    return f

# ---------------------------------------------------------------- rules
def _intify(x):
    try:
        f = float(x)
        return str(int(f)) if f == int(f) else str(f)
    except Exception:
        return str(x)

def load_rules():
    with open(HERE / "rules.json", encoding="utf-8") as fh:
        return json.load(fh)

def classify_color(name, rules):
    n = name.strip().lower()
    if any(k in n for k in rules["technicalInkKeywords"]):
        return "Technical"
    if any(k in n for k in rules["whiteKeywords"]):
        return "White_Backing"
    if n in rules["processColors"]:
        return "Process"
    if any(k in n for k in rules["spotKeywords"]):
        return "Spot"
    # Nothing matched. This used to return "Spot" silently, which turned every
    # unrecognised ink name into a spot colour by accident. It is not a rule,
    # so it is not a result: report UNKNOWN and let intake resolve it.
    return "UNKNOWN"

def ripr_folder_for(ruling, rules):
    try:
        r = int(round(float(ruling)))
    except Exception:
        return ""          # no ruling -> no routed folder; never assume one
    for band in rules["ripRouting"]:
        if band["minRuling"] <= r <= band["maxRuling"]:
            return band["ripFolder"]
    return ""              # outside every band is a real error, not RIP_500

def abbrev_for(name, rules):
    n = name.strip().lower()
    if n in rules["colorAbbrev"]:
        return rules["colorAbbrev"][n]
    # PANTONE 485 C -> P485
    if "pantone" in n or "pms" in n:
        digits = re.findall(r"\d+", name)
        return ("P" + digits[0]) if digits else "SPOT"
    # WHITE 1 -> W1, WHITE 2 -> W2
    if "white" in n:
        digits = re.findall(r"\d+", name)
        return ("W" + digits[-1]) if digits else "W"
    if "varnish" in n or "lacquer" in n:
        return "VARN"
    clean = re.sub(r"[^A-Za-z0-9]+", "", name)[:6]
    return clean.upper() or "SPOT"

def ink_name_for(name, ctype, rules):
    n = name.strip().lower()
    if n in rules["inkNameMap"]:
        return rules["inkNameMap"][n]
    if ctype == "White_Backing":
        return "Opaque_White"
    if ctype == "Technical":
        return re.sub(r"\s+", "_", name.strip())
    return re.sub(r"\s+", "_", name.strip())

# ---------------------------------------------------------------- provenance
# Every value in a ticket is one of these. A value that has no source is not a
# value; it is UNKNOWN and it blocks the ticket.
SOURCE = "SOURCE"      # read directly from a named ERP field
DERIVED = "DERIVED"    # produced by a documented rule from SOURCE values
MACHINE = "MACHINE"    # engraver setting, not job data (rules.json:machine)
POLICY = "POLICY"      # plant decision with no ERP field (rules.json:shopPolicy)
UNKNOWN = "UNKNOWN"    # nothing supplies it


def _prov(status, value="", source="", rule="", reason=""):
    return {"status": status, "value": value, "source": source,
            "rule": rule, "reason": reason}


def _from_source(value, source, what=""):
    if value in (None, ""):
        return _prov(UNKNOWN, "", source,
                     reason=f"{source} is empty{(' (' + what + ')') if what else ''}")
    return _prov(SOURCE, value, source)


def _setting(rules, section, key):
    """A value that only rules.json can supply, and only once it is verified."""
    status = MACHINE if section == "machine" else POLICY
    sec = rules.get(section) or {}
    value = sec.get(key)
    if sec.get("verified") is not True:
        return _prov(status, "", rule=f"{section}.{key}",
                     reason=f"{section}.{key} is not verified in rules.json")
    if value in (None, ""):
        return _prov(status, "", rule=f"{section}.{key}",
                     reason=f"{section}.{key} is unset in rules.json")
    return _prov(status, value, source=f"rules.json:{section}.{key}")


def _required(provenance, element):
    """True when the element cannot be written as a value."""
    return provenance[element]["status"] not in (SOURCE, DERIVED)


# ---------------------------------------------------------------- build job
def build_job(fields, rules, strict=True):
    warnings = []
    colors = fields.get("Colors") or {}
    if not colors:
        warnings.append("No colors found in Color Specifications table.")

    # print/substrate
    raw_side = fields.get("PrintSide") or ("" if strict else "REVERSE")
    print_side = raw_side.upper()
    if not print_side:
        warnings.append("Print side missing - MirrorRequired cannot be decided.")
    substrate_raw = fields.get("SubstrateRaw", "") or ""
    substrate = re.sub(r"[^A-Za-z0-9]+", "_", substrate_raw.strip()).strip("_") or "UNKNOWN"
    white_substrate = any(k in substrate_raw.lower() for k in rules["whiteSubstrateKeywords"])

    # ruling / rip
    if fields.get("ScreenRuling"):
        ruling = fields.get("ScreenRuling")
    elif strict:
        ruling = ""
    else:
        ruling = rules["_legacyDefaults"]["screenRuling"]
    if not fields.get("ScreenRuling"):
        warnings.append(
            "Screen ruling not on card"
            + ("" if strict else f" -> default {ruling} LPI (edit rules.json if wrong).")
        )
    rip_folder = ripr_folder_for(ruling, rules) if ruling else ""

    if strict:
        for key, label in (("LanesAcross", "Lanes across"),
                           ("RepeatsAround", "Repeats around")):
            if fields.get(key) in (None, ""):
                warnings.append(f"{label} missing - not assumed to be 1.")

    # sequence colors by row number
    seq_colors = sorted(colors.items(), key=lambda kv: kv[0])
    color_list = []
    has_white = False
    for i, (row, name) in enumerate(seq_colors, start=1):
        ctype = classify_color(name, rules)
        if ctype == "UNKNOWN":
            warnings.append(
                f"Colour '{name}' matches no rule (process/white/technical/spot). "
                f"Type is UNKNOWN - add a rule or resolve on intake."
            )
        if ctype == "White_Backing":
            has_white = True
        color_list.append({
            "seq": i,
            "row": row,
            "name": name.upper(),
            "type": ctype,
            "ink": ink_name_for(name, ctype, rules),
            "cylinder": f"CYL{i}",
            "abbrev": abbrev_for(name, rules),
        })

    # cylinder count sanity vs card
    try:
        declared = int(fields.get("TotalCyl") or 0)
        if declared and declared != len(color_list):
            warnings.append(f"Card says {declared} cylinders but {len(color_list)} colors found. Confirm.")
    except Exception:
        pass

    # white choke only when white ink is present AND substrate is not already white
    white_choke_required = has_white and not white_substrate
    mirror_required = print_side == "REVERSE"

    # geometry derived
    def fnum(x):
        try:
            return float(x)
        except Exception:
            return None
    final_dia = fnum(fields.get("FinalDia"))
    cyl_circum = fnum(fields.get("CylCircum")) or fnum(fields.get("EngraveCircum"))
    if not cyl_circum and final_dia:
        cyl_circum = round(math.pi * final_dia, 1)

    job = {
        "order_no": fields.get("OrderNo", ""),
        "order_type": (fields.get("OrderType") or "").upper(),
        "source": fields.get("Source") or "job card",
        "job_name": (fields.get("JobName") or "").strip(),
        "billing": fields.get("BillingName", ""),
        "ship_to": fields.get("ShipTo", ""),
        "ship_addr": fields.get("ShipAddress", ""),
        "order_date": fields.get("OrderDate", ""),
        "delivery": fields.get("DeliveryDate", ""),
        "print_side": print_side,
        "substrate_raw": substrate_raw,
        "substrate": substrate,
        "white_substrate": white_substrate,
        "proof_on": fields.get("ProofOn", ""),
        "ruling": ruling,
        "rip_folder": rip_folder,
        "mirror_required": mirror_required,
        "white_choke_required": white_choke_required,
        "has_white": has_white,
        "colors": color_list,
        "geometry": {
            "final_dia": fields.get("FinalDia", ""),
            "ms_dia": fields.get("MSDia", ""),
            "circumference": fields.get("CylCircum") or (f"{cyl_circum}" if cyl_circum else ""),
            "cyl_length": fields.get("CylLength", ""),
            "engrave_width": fields.get("EngraveWidth") or fields.get("DesignWidth", ""),
            "add_width": fields.get("AddWidth", ""),
            "bore_od": fields.get("BoreOD", ""),
            "keyway_width": fields.get("KeywayWidth", ""),
            "keyway_depth": fields.get("KeywayDepth", ""),
            "keyway_type": fields.get("KeywayType", ""),
            "keyway_angle": fields.get("Degrees", ""),
            "copper": "" if strict else rules["_legacyDefaults"]["copperThicknessMM"],
        },
        "layout": {
            "lanes": _intify(fields.get("LanesAcross") or ("" if strict else "1")),
            "repeats": _intify(fields.get("RepeatsAround") or ("" if strict else "1")),
            "design_w": fields.get("DesignWidth", ""),
            "design_h": fields.get("DesignHeight", ""),
        },
        "warnings": warnings,
    }

    # ---- provenance: every element the writers emit, and where it came from
    p = job["provenance"] = {}
    f = lambda k: fields.get(k, "")

    def s(element, key, what=""):
        p[element] = _from_source(f(key), key, what)

    p["JobNumber"] = _from_source(f("OrderNo"), "name")
    s("JobName", "JobName")
    p["OrderType"] = (_prov(DERIVED, job["order_type"], rule="order_type_v1")
                      if job["order_type"] else
                      _prov(UNKNOWN, "", reason="no job family / fab-sup roll data"))
    s("CustomerName", "BillingName")
    s("ShipToCustomer", "ShipTo")
    s("ShipToAddress", "ShipAddress")
    s("OrderDate", "OrderDate")
    s("DeliveryDate", "DeliveryDate")
    p["TotalCylinders"] = (_prov(DERIVED, len(color_list), rule="cylinder_count_v1")
                           if color_list else
                           _prov(UNKNOWN, 0, reason="no colour rows to count"))
    s("PrintSide", "PrintSide")
    s("Substrate", "SubstrateRaw")
    p["ProofOn"] = (_from_source(f("ProofOn"), "ProofOn")
                    if f("ProofOn") else _setting(rules, "shopPolicy", "proofOn"))
    p["InkSequence"] = (_prov(DERIVED, ", ".join(c["name"] for c in color_list),
                              rule="ink_sequence_v1")
                        if color_list else _prov(UNKNOWN, "", reason="no colours"))

    p["Color.name"] = _prov(SOURCE, "custom_color_details.color_name")
    p["Color.type"] = (_prov(DERIVED, "", rule="color_classification_v1")
                       if all(c["type"] != "UNKNOWN" for c in color_list)
                       else _prov(UNKNOWN, "", rule="color_classification_v1",
                                  reason="no rule matches one or more colour names"))
    p["Color.ink"] = (_prov(DERIVED, "", rule="ink_name_v1")
                      if all(c["type"] != "UNKNOWN" for c in color_list)
                      else _prov(UNKNOWN, "", rule="ink_name_v1",
                                 reason="ink name depends on an unresolved colour type"))
    p["CylinderCode"] = (_prov(DERIVED, "", rule="cylinder_code_v1")
                         if all(c["type"] != "UNKNOWN" for c in color_list)
                         else _prov(UNKNOWN, "", rule="cylinder_code_v1",
                                    reason="code embeds the colour abbreviation"))

    s("CylinderCircumferenceMM", "CylCircum")
    p["CylinderCircumferenceMM"] = (_prov(SOURCE, f("CylCircum"), "custom_final_height")
                                    if f("CylCircum") else
                                    _prov(DERIVED, job["geometry"]["circumference"],
                                          rule="circumference_from_diameter_v1")
                                    if job["geometry"]["circumference"] else
                                    _prov(UNKNOWN, "", reason="no circumference and no diameter"))
    s("CylinderDiameterMM", "FinalDia")
    s("MSDiameterMM", "MSDia")
    s("CylinderLengthMM", "CylLength")
    p["EngraveWidthMM"] = (_prov(DERIVED, f("EngraveWidth"), rule="engrave_width_v1")
                           if f("EngraveWidth") else _prov(UNKNOWN, "", reason="no material width"))
    s("AddWidthMM", "AddWidth")
    s("BoreODMM", "BoreOD")
    s("KeywayWidthMM", "KeywayWidth")
    s("KeywayDepthMM", "KeywayDepth")
    s("KeywayType", "KeywayType")
    s("KeywayAngleDeg", "Degrees")
    p["CopperThicknessMM"] = _setting(rules, "machine", "copperThicknessMM")

    s("LanesAcross", "LanesAcross")
    s("RepeatsAround", "RepeatsAround")
    s("DesignWidthMM", "DesignWidth")
    s("DesignHeightMM", "DesignHeight")
    p["EyeMarkPosition"] = _setting(rules, "shopPolicy", "eyeMarkPosition")

    p["Resolution"] = _setting(rules, "machine", "resolution")
    p["CellAngle"] = _setting(rules, "machine", "cellAngleDeg")
    p["CellDepth"] = _setting(rules, "machine", "cellDepthMicron")
    p["WallAngle"] = _setting(rules, "machine", "wallAngleDeg")
    p["LandWidth"] = _setting(rules, "machine", "landWidthMM")
    p["ScreenRuling"] = (_from_source(f("ScreenRuling"), "ScreenRuling")
                         if f("ScreenRuling") else _setting(rules, "shopPolicy", "screenRuling"))
    p["QualityMode"] = _setting(rules, "shopPolicy", "qualityMode")
    p["RIPFolder"] = (_prov(DERIVED, job["rip_folder"], rule="rip_routing_v1")
                      if job["rip_folder"] else
                      _prov(UNKNOWN, "", rule="rip_routing_v1",
                            reason="RIP routing needs a screen ruling"))

    p["GlobalTrapWidth"] = _setting(rules, "shopPolicy", "trapWidthMM")
    if white_choke_required:
        p["WhiteChoke"] = _setting(rules, "shopPolicy", "whiteChokeMM")
    else:
        p["WhiteChoke"] = _prov(DERIVED, 0, rule="white_choke_v1")

    p["MirrorRequired"] = (_prov(DERIVED, "true" if mirror_required else "false",
                                 rule="mirror_from_print_side_v1")
                           if print_side else
                           _prov(UNKNOWN, "", rule="mirror_from_print_side_v1",
                                 reason="print side is unknown"))
    p["WhiteInkRequired"] = (_prov(DERIVED, "true" if has_white else "false",
                                   rule="white_ink_from_colours_v1")
                             if all(c["type"] != "UNKNOWN" for c in color_list)
                             else _prov(UNKNOWN, "", rule="white_ink_from_colours_v1",
                                        reason="white detection needs every colour classified"))
    p["WhiteChokeRequired"] = (_prov(DERIVED, "true" if white_choke_required else "false",
                                     rule="white_choke_v1")
                               if all(c["type"] != "UNKNOWN" for c in color_list)
                               else _prov(UNKNOWN, "", rule="white_choke_v1",
                                          reason="white detection needs every colour classified"))
    p["ColumnColorSequencing"] = _setting(rules, "shopPolicy", "columnColorSequencing")
    p["ProofRequired"] = _setting(rules, "shopPolicy", "proofRequired")
    p["ProofSubstrate"] = p["ProofOn"]
    p["FirstArticleInspection"] = _setting(rules, "shopPolicy", "firstArticleInspection")

    job["unresolved"] = sorted(el for el, m in p.items()
                               if m["status"] not in (SOURCE, DERIVED))
    return job

# ---------------------------------------------------------------- XML writers
def _text(job, element, job_value=""):
    """Text and status attribute for one element, driven by provenance.

    A value is only written when a source or a rule supplies it. Otherwise the
    element is emitted empty and carries status="UNKNOWN"/"MACHINE"/"POLICY",
    so the consumer can see that the number is not real.
    """
    meta = (job.get("provenance") or {}).get(element)
    if meta is None:
        return escape(str(job_value)), ' status="UNCLASSIFIED"'
    if meta["status"] in (SOURCE, DERIVED):
        return escape(str(job_value)), ""
    return escape(str(meta["value"])), f' status="{meta["status"]}"'


def _el(a, indent, job, name, value):
    text, attr = _text(job, name, value)
    a(f'{indent}<{name}{attr}>{text}</{name}>')


def build_master_xml(job, rules):
    L = []
    a = L.append

    def el(indent, name, value):
        _el(a, indent, job, name, value)

    a('<?xml version="1.0" encoding="UTF-8"?>')
    a(f'<!-- AUTO-GENERATED from {escape(job["source"])} {escape(job["order_no"])} -->')
    a('<GravureJob>')
    el('  ', 'JobNumber', job["order_no"])
    el('  ', 'JobName', job["job_name"])
    el('  ', 'OrderType', job["order_type"])
    el('  ', 'CustomerName', job["billing"])
    el('  ', 'ShipToCustomer', job["ship_to"])
    el('  ', 'ShipToAddress', job["ship_addr"])
    el('  ', 'OrderDate', job["order_date"])
    el('  ', 'DeliveryDate', job["delivery"])
    el('  ', 'TotalCylinders', len(job["colors"]))
    el('  ', 'PrintSide', job["print_side"])
    el('  ', 'Substrate', job["substrate"])
    el('  ', 'ProofOn', job["proof_on"])
    el('  ', 'InkSequence', ",".join(c["name"] for c in job["colors"]))

    a('  <Colors count="%d">' % len(job["colors"]))
    for c in job["colors"]:
        a(f'    <Color seq="{c["seq"]}" row="{c["row"]}" name="{escape(c["name"])}" '
          f'type="{escape(c["type"])}" ink="{escape(c["ink"])}" cylinder="{c["cylinder"]}"/>')
    a('  </Colors>')

    a('  <Cylinders>')
    for c in job["colors"]:
        code = f'{job["order_no"]}_CYL{c["seq"]}_{c["abbrev"]}'
        a(f'    <Cylinder id="{c["cylinder"]}" seq="{c["seq"]}" code="{escape(code)}" '
          f'color="{escape(c["name"])}" inkType="{escape(c["type"])}"/>')
    a('  </Cylinders>')

    g = job["geometry"]
    a('  <CylinderGeometry>')
    el('    ', 'CylinderCircumferenceMM', g["circumference"])
    el('    ', 'CylinderDiameterMM', g["final_dia"])
    el('    ', 'MSDiameterMM', g["ms_dia"])
    el('    ', 'CylinderLengthMM', g["cyl_length"])
    el('    ', 'EngraveWidthMM', g["engrave_width"])
    el('    ', 'AddWidthMM', g["add_width"])
    el('    ', 'BoreODMM', g["bore_od"])
    el('    ', 'KeywayWidthMM', g["keyway_width"])
    el('    ', 'KeywayDepthMM', g["keyway_depth"])
    el('    ', 'KeywayType', g["keyway_type"])
    el('    ', 'KeywayAngleDeg', g["keyway_angle"])
    el('    ', 'CopperThicknessMM', g["copper"])
    a('  </CylinderGeometry>')

    lay = job["layout"]
    a('  <Layout>')
    el('    ', 'LanesAcross', lay["lanes"])
    el('    ', 'RepeatsAround', lay["repeats"])
    el('    ', 'DesignWidthMM', lay["design_w"])
    el('    ', 'DesignHeightMM', lay["design_h"])
    el('    ', 'EyeMarkPosition', "")
    a('  </Layout>')

    a('  <EngravingParameters>')
    el('    ', 'Resolution', "")
    el('    ', 'ScreenRuling', job["ruling"])
    el('    ', 'CellAngle', "")
    el('    ', 'CellDepth', "")
    el('    ', 'WallAngle', "")
    el('    ', 'LandWidth', "")
    el('    ', 'QualityMode', "")
    el('    ', 'RIPFolder', job["rip_folder"])
    a('  </EngravingParameters>')

    a('  <Trapping>')
    el('    ', 'GlobalTrapWidth', "")
    el('    ', 'WhiteChoke', "")
    a('  </Trapping>')

    a('  <Automation>')
    el('    ', 'MirrorRequired', "")
    el('    ', 'WhiteInkRequired', "")
    el('    ', 'WhiteChokeRequired', "")
    el('    ', 'ColumnColorSequencing', "")
    a('  </Automation>')

    a('  <QualityControl>')
    el('    ', 'ProofRequired', "")
    el('    ', 'ProofSubstrate', "")
    el('    ', 'FirstArticleInspection', "")
    a('  </QualityControl>')
    a('</GravureJob>')
    return "\n".join(L) + "\n"

def build_cylinder_xml(job, color, rules):
    g = job["geometry"]; lay = job["layout"]
    seq = color["seq"]
    code = f'{job["order_no"]}_CYL{seq}_{color["abbrev"]}'
    L = []
    a = L.append

    def el(indent, name, value):
        _el(a, indent, job, name, value)

    a('<?xml version="1.0" encoding="UTF-8"?>')
    a(f'<!-- AUTO-GENERATED per-cylinder ticket ({escape(job["source"])}): {escape(code)} -->')
    a('<GravureJob>')
    el('  ', 'JobNumber', job["order_no"])
    el('  ', 'JobName', job["job_name"])
    el('  ', 'OrderType', job["order_type"])
    el('  ', 'CustomerName', job["billing"])
    el('  ', 'CylinderCode', code)
    a(f'  <CylinderSequence>{seq}</CylinderSequence>')
    a(f'  <SingleColor>{escape(color["name"])}</SingleColor>')
    el('  ', 'InkName', color["ink"])
    el('  ', 'InkType', color["type"])
    el('  ', 'InkSequence', color["name"])
    el('  ', 'PrintSide', job["print_side"])
    el('  ', 'Substrate', job["substrate"])
    el('  ', 'ProofOn', job["proof_on"])
    a('  <CylinderGeometry>')
    el('    ', 'CylinderCircumferenceMM', g["circumference"])
    el('    ', 'CylinderDiameterMM', g["final_dia"])
    el('    ', 'MSDiameterMM', g["ms_dia"])
    el('    ', 'CylinderLengthMM', g["cyl_length"])
    el('    ', 'EngraveWidthMM', g["engrave_width"])
    el('    ', 'AddWidthMM', g["add_width"])
    el('    ', 'BoreODMM', g["bore_od"])
    el('    ', 'KeywayWidthMM', g["keyway_width"])
    el('    ', 'KeywayDepthMM', g["keyway_depth"])
    el('    ', 'KeywayType', g["keyway_type"])
    el('    ', 'KeywayAngleDeg', g["keyway_angle"])
    el('    ', 'CopperThicknessMM', g["copper"])
    a('  </CylinderGeometry>')
    a('  <Layout>')
    el('    ', 'LanesAcross', lay["lanes"])
    el('    ', 'RepeatsAround', lay["repeats"])
    el('    ', 'EyeMarkPosition', "")
    a('  </Layout>')
    a('  <EngravingParameters>')
    el('    ', 'Resolution', "")
    el('    ', 'ScreenRuling', job["ruling"])
    el('    ', 'CellAngle', "")
    el('    ', 'CellDepth', "")
    el('    ', 'WallAngle', "")
    el('    ', 'QualityMode', "")
    el('    ', 'RIPFolder', job["rip_folder"])
    a('  </EngravingParameters>')
    a('  <Trapping>')
    el('    ', 'GlobalTrapWidth', "")
    el('    ', 'WhiteChoke', "")
    a('  </Trapping>')
    a('  <Automation>')
    el('    ', 'MirrorRequired', "")
    el('    ', 'WhiteChokeRequired', "")
    a('  </Automation>')
    a('</GravureJob>')
    return "\n".join(L) + "\n"

def build_summary(job):
    lines = []
    a = lines.append
    a(f'# Job {job["order_no"]} — {job["job_name"]}')
    a('')
    a(f'- **Customer:** {job["billing"]}')
    a(f'- **Ship To:** {job["ship_to"]}')
    a(f'- **Order:** {job["order_date"]}  |  **Delivery:** {job["delivery"]}')
    a(f'- **Print Side:** {job["print_side"] or "UNKNOWN"}  (mirror: {"YES" if job["mirror_required"] else "no"})')
    a(f'- **Substrate:** {job["substrate_raw"] or "UNKNOWN"}  (white substrate: {"YES" if job["white_substrate"] else "no"})')
    a(f'- **Proof On:** {job["proof_on"] or "UNKNOWN"}')
    a(f'- **Colors:** {len(job["colors"])}  ->  ' + ", ".join(c["name"] for c in job["colors"]))
    a(f'- **Screen Ruling:** {job["ruling"] or "UNKNOWN"}  ->  **{job["rip_folder"] or "UNKNOWN"}**')
    a(f'- **White ink:** {"YES" if job["has_white"] else "no"}  |  **White choke:** {"YES" if job["white_choke_required"] else "no"}')
    g = job["geometry"]
    a(f'- **Cylinder:** Ø{g["final_dia"] or "UNKNOWN"} mm, circ {g["circumference"] or "UNKNOWN"} mm, '
      f'length {g["cyl_length"] or "UNKNOWN"} mm, engrave width {g["engrave_width"] or "UNKNOWN"} mm')
    a(f'- **Layout:** {job["layout"]["lanes"] or "UNKNOWN"} lane(s) x {job["layout"]["repeats"] or "UNKNOWN"} repeat(s)')
    a('')
    a('## Cylinders')
    a('')
    a('| Cyl | Color | Type | Code |')
    a('|-----|-------|------|------|')
    for c in job["colors"]:
        code = f'{job["order_no"]}_CYL{c["seq"]}_{c["abbrev"]}'
        a(f'| {c["seq"]} | {c["name"]} | {c["type"]} | {code} |')

    prov = job.get("provenance") or {}
    unresolved = job.get("unresolved") or []
    if unresolved:
        a('')
        a(f'## ⛔ Unresolved — {len(unresolved)} value(s), ticket must not be released')
        a('')
        a('| Element | State | Why |')
        a('|---|---|---|')
        for el in unresolved:
            metas = [m for k, m in prov.items() if k == el]
            meta = metas[0] if metas else {}
            a(f'| `{el}` | {meta.get("status", "UNKNOWN")} | '
              f'{meta.get("reason") or meta.get("rule") or "no source"} |')

    if job["warnings"]:
        a('')
        a('## ⚠ Warnings / confirm')
        for w in job["warnings"]:
            a(f'- {w}')
    return "\n".join(lines) + "\n"

# ---------------------------------------------------------------- outputs
class UnresolvedTicket(RuntimeError):
    def __init__(self, order_no, unresolved):
        self.order_no = order_no
        self.unresolved = unresolved
        super().__init__(
            f"{order_no}: {len(unresolved)} unresolved value(s), no ticket written"
        )


def write_outputs(job, rules, out_dir=None):
    unresolved = job.get("unresolved") or []
    if unresolved:
        raise UnresolvedTicket(job["order_no"], unresolved)
    out = Path(out_dir) if out_dir else OUT_ROOT / job["order_no"]
    out.mkdir(parents=True, exist_ok=True)
    # remove previously generated files for this job only
    for old in out.glob(f'{job["order_no"]}_*.xml'):
        old.unlink()
    (out / f'{job["order_no"]}_master.xml').write_text(build_master_xml(job, rules), encoding="utf-8")
    for c in job["colors"]:
        code = f'{job["order_no"]}_CYL{c["seq"]}_{c["abbrev"]}'
        (out / f'{code}.xml').write_text(build_cylinder_xml(job, c, rules), encoding="utf-8")
    (out / f'{job["order_no"]}_summary.md').write_text(build_summary(job), encoding="utf-8")
    return out

def process_text(text, jobno_hint=None):
    rules = load_rules()
    fields = parse_fields(text)
    if jobno_hint and not fields.get("OrderNo"):
        fields["OrderNo"] = jobno_hint
    job = build_job(fields, rules)
    out = write_outputs(job, rules)
    return job, out

def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    if argv[1] == "--text":
        text = Path(argv[2]).read_text(encoding="utf-8")
        jobno = argv[4] if len(argv) > 4 and argv[3] == "--jobno" else None
        job, out = process_text(text, jobno)
    else:
        text = extract_pdf_text(argv[1])
        job, out = process_text(text)
    print(f'Job {job["order_no"]}: {len(job["colors"])} colors -> {job["rip_folder"] or "NO RIP FOLDER"}')
    print("  " + ", ".join(f'{c["seq"]}:{c["name"]}({c["type"]})' for c in job["colors"]))
    if job["warnings"]:
        print("  WARNINGS:")
        for w in job["warnings"]:
            print("   -", w)
    print("  Output:", out)
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
