#!/usr/bin/env python3
"""
Gravure Agent — Phase 2 backend service
Receives Sales Order data from dashboard, runs the engine (parse_jobcard.py),
creates folders and writes XML files to local disk or NAS.

Run:
    pip install fastapi uvicorn pydantic python-dotenv
    python agent/main.py

Or as module:
    python -m agent.main
"""

import os
import re
import sys
import json
import secrets
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Add engine to path
ENGINE_DIR = Path(__file__).resolve().parent.parent / "engine"
sys.path.insert(0, str(ENGINE_DIR))

from parse_jobcard import build_job, write_outputs, load_rules, UnresolvedTicket

load_dotenv(ENGINE_DIR / ".env")
# Agent-specific settings (ALLOWED_ROOT_NAME, AGENT_PORT) live next to main.py.
# override=False so the shared engine .env still wins for ERP credentials.
load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("gravure-agent")

# ---------- Write-safety guard ----------
# The NAS volume also holds LIVE PRODUCTION folders. The agent must never write
# outside the dedicated automation share. Enforced on every request, not by
# convention: the configured output root's folder name must match exactly.
ALLOWED_ROOT_NAME = os.getenv("ALLOWED_ROOT_NAME", "KGAUTOMATION").strip().upper()

# ---------- Access control ----------
# The agent has to be reachable from the deployed dashboard, which is HTTPS, so
# it is exposed through a tunnel — i.e. from the internet. A tunnel therefore
# must not turn this into an open "create folders on the NAS" API: once
# AGENT_API_KEY is set, every /api/* call needs a matching X-Agent-Key header.
# /health stays open because it reveals nothing.
AGENT_ALLOWED_ORIGINS = [
    o.strip() for o in (os.getenv("AGENT_ALLOWED_ORIGINS") or "*").split(",") if o.strip()
]

app = FastAPI(title="Gravure Agent", version="2.0.0")

# Credentials are a header, not a cookie, so CORS never needs allow_credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=AGENT_ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    """Reject /api/* without the shared key, when one is configured.

    Read from the environment on every request (not at import) so the value can
    never drift from what is actually configured, and so tests can set it.
    """
    path = request.url.path
    if request.method == "OPTIONS" or not (path == "/api" or path.startswith("/api/")):
        return await call_next(request)

    expected = (os.getenv("AGENT_API_KEY") or "").strip()
    if not expected:
        return await call_next(request)  # open mode; /api/config says so

    supplied = (request.headers.get("x-agent-key") or "").strip()
    if not secrets.compare_digest(supplied, expected):
        log.warning("rejected %s %s: bad or missing X-Agent-Key", request.method, path)
        return JSONResponse(
            {"detail": "Missing or wrong X-Agent-Key (set AGENT_API_KEY in agent/.env)"},
            status_code=401,
        )
    return await call_next(request)


# ---------- Models ----------

class ColorDetail(BaseModel):
    color_name: str
    cylinder_no: int
    panton_code: Optional[str] = None


class SalesOrderData(BaseModel):
    # Identity
    name: str
    customer_name: str
    customer: str
    custom_job_name: str
    workflow_state: str
    transaction_date: Optional[str] = None
    delivery_date: Optional[str] = None
    
    # Print & Material
    custom_jobtype: str
    custom_no_of_cylinders: int
    custom_printing_side: str
    custom_print_on: str
    custom_print_on_2: Optional[str] = None
    custom_ink_type: Optional[str] = None
    custom_eye_mark: Optional[int] = None
    
    # Geometry
    custom_design_width: Optional[float] = None
    custom_design_hight: Optional[float] = None
    custom_steps: Optional[float] = None
    custom_repeats: Optional[float] = None
    custom_final_height: Optional[float] = None
    custom_final_dia: Optional[float] = None
    custom_ms_dia: Optional[float] = None
    custom_full_width: Optional[float] = None
    custom_material_width: Optional[float] = None
    custom_r_width: Optional[float] = None
    custom_additional_width: Optional[float] = None
    custom_bore_od: Optional[float] = None
    custom_bore_id: Optional[float] = None
    custom_keyway_type: Optional[str] = None
    custom_keyway_width: Optional[float] = None
    custom_keyway_depth: Optional[float] = None
    custom_degree: Optional[float] = None
    
    # Other
    custom_pie_value: Optional[float] = None
    custom_fab_roll: Optional[int] = None
    custom_sup_roll: Optional[int] = None
    custom_single_tmm: Optional[float] = None
    custom_cylinder_diameter: Optional[float] = None
    custom_cylinder_tmm: Optional[float] = None
    custom_pipe_diameter: Optional[float] = None
    custom_pipe_thickness: Optional[int] = None
    custom_pipe_kg: Optional[float] = None
    custom_artwork_received_as: Optional[str] = None
    custom_gravure_proof_no: Optional[str] = None
    custom_proof_match_with: Optional[str] = None
    custom_web_direction: Optional[str] = None
    custom_roller_type: Optional[str] = None
    custom_blue_match: Optional[int] = None
    custom_sr_mark: Optional[int] = None
    custom_coil_no: Optional[int] = None
    custom_monogram: Optional[int] = None
    custom_tracker_line: Optional[int] = None
    custom_slitting_mark: Optional[int] = None
    custom_chamfer: Optional[float] = None
    custom_radius: Optional[float] = None
    custom_st_bore: Optional[float] = None
    custom_keyway_depth: Optional[float] = None
    
    # Color details
    custom_color_details: List[ColorDetail] = []


class CreateJobRequest(BaseModel):
    so_data: SalesOrderData
    storage_mode: str = "local"  # "local" or "nas"
    local_root: str = ""
    nas_root: str = ""
    nas_user: str = ""
    nas_pass: str = ""
    overwrite: bool = False


class CreateJobResponse(BaseModel):
    success: bool
    job_no: str
    output_path: str
    files_created: List[str]
    warnings: List[str] = []
    unresolved: List[str] = []
    error: Optional[str] = None


class JobStatus(BaseModel):
    so: str
    exists: bool
    path: Optional[str] = None
    files: List[str] = []
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class EnsureFoldersRequest(BaseModel):
    so: str
    customer: str


class EnsureFoldersResponse(BaseModel):
    success: bool
    so: str
    path: str = ""
    created: bool = False
    already_existed: bool = False
    subfolders_created: List[str] = []
    year_folder: str = ""
    month_folder: str = ""
    error: Optional[str] = None


# ---------- Helpers ----------

def _ddmmyyyy(value: Optional[str]) -> str:
    """ERP dates are ISO; the XML contract wants DD-MM-YYYY.

    Only reformats a real value. Anything unparseable is passed through
    untouched so the field map verification can flag it.
    """
    if not value:
        return ""
    raw = str(value).strip()[:10]
    try:
        d = datetime.strptime(raw, "%Y-%m-%d")
    except ValueError:
        return str(value).strip()
    return d.strftime("%d-%m-%Y")


def _engrave_width(so: "SalesOrderData") -> str:
    """EngraveWidth = material width + R width (rule engrave_width_v1).

    Returns "" unless both ERP values exist — a missing component is not 0.
    """
    if so.custom_material_width and so.custom_r_width:
        return str(so.custom_material_width + so.custom_r_width)
    return ""


def map_so_to_fields(so: SalesOrderData) -> Dict[str, Any]:
    """Map dashboard SalesOrderData to engine's expected fields dict."""
    colors = {}
    for cd in so.custom_color_details:
        colors[cd.cylinder_no] = cd.color_name
    
    # Derive values the engine expects
    fab_roll = so.custom_fab_roll or 0
    sup_roll = so.custom_sup_roll or 0
    total_cyl = so.custom_no_of_cylinders or (fab_roll + sup_roll)
    
    # Substrate from print_on fields
    substrate_parts = []
    if so.custom_print_on:
        substrate_parts.append(so.custom_print_on)
    if so.custom_print_on_2:
        substrate_parts.append(so.custom_print_on_2)
    substrate_raw = " ".join(substrate_parts)
    
    fields = {
        "OrderNo": so.name,
        "JobName": so.custom_job_name,
        "BillingName": so.customer_name,   # -> CustomerName
        "OrderDate": _ddmmyyyy(so.transaction_date),
        "DeliveryDate": _ddmmyyyy(so.delivery_date),
        "Fabrication": str(fab_roll),
        "TotalCyl": str(total_cyl),
        "PrintSide": so.custom_printing_side or "",
        "SubstrateRaw": substrate_raw,
        "ScreenRuling": "",  # no ERP source; only rules.json shopPolicy may supply it
        "LanesAcross": str(so.custom_repeats) if so.custom_repeats else "",
        "RepeatsAround": str(so.custom_steps) if so.custom_steps else "",
        "FinalDia": str(so.custom_final_dia) if so.custom_final_dia else "",
        "MSDia": str(so.custom_ms_dia) if so.custom_ms_dia else "",
        "CylLength": str(so.custom_full_width) if so.custom_full_width else "",
        "EngraveWidth": _engrave_width(so),
        "AddWidth": str(so.custom_additional_width) if so.custom_additional_width else "",
        "CylCircum": str(so.custom_cylinder_tmm) if so.custom_cylinder_tmm else "",
        "EngraveCircum": "",
        "DesignWidth": str(so.custom_design_width) if so.custom_design_width else "",
        "DesignHeight": str(so.custom_design_hight) if so.custom_design_hight else "",
        "BoreOD": str(so.custom_bore_od) if so.custom_bore_od else "",
        "BoreID": str(so.custom_bore_id) if so.custom_bore_id else "",
        "KeywayType": so.custom_keyway_type or "",
        "KeywayWidth": str(so.custom_keyway_width) if so.custom_keyway_width else "",
        "KeywayDepth": str(so.custom_keyway_depth) if so.custom_keyway_depth else "",
        "Degrees": str(so.custom_degree) if so.custom_degree is not None else "",
        "Colors": colors,
        # Optional extras the engine can use when present
        "EyeMark": str(so.custom_eye_mark) if so.custom_eye_mark else "",
        "PieValue": str(so.custom_pie_value) if so.custom_pie_value else "",
        "CylinderDiameter": str(so.custom_cylinder_diameter) if so.custom_cylinder_diameter else "",
        "CylinderTmm": str(so.custom_cylinder_tmm) if so.custom_cylinder_tmm else "",
        "PipeDiameter": str(so.custom_pipe_diameter) if so.custom_pipe_diameter else "",
        "PipeThickness": str(so.custom_pipe_thickness) if so.custom_pipe_thickness else "",
        "PipeKg": str(so.custom_pipe_kg) if so.custom_pipe_kg else "",
        "SingleTmm": str(so.custom_single_tmm) if so.custom_single_tmm else "",
        "Steps": str(so.custom_steps) if so.custom_steps else "",
        "Repeats": str(so.custom_repeats) if so.custom_repeats else "",
        "FinalHeight": str(so.custom_final_height) if so.custom_final_height else "",
        "FullWidth": str(so.custom_full_width) if so.custom_full_width else "",
        "MaterialWidth": str(so.custom_material_width) if so.custom_material_width else "",
        "RWidth": str(so.custom_r_width) if so.custom_r_width else "",
        "AdditionalWidth": str(so.custom_additional_width) if so.custom_additional_width else "",
        "SupRoll": str(sup_roll),
        "InkType": so.custom_ink_type or "",
        "ArtworkReceivedAs": so.custom_artwork_received_as or "",
        "GravureProofNo": so.custom_gravure_proof_no or "",
        "ProofMatchWith": so.custom_proof_match_with or "",
        "WebDirection": so.custom_web_direction or "",
        "RollerType": so.custom_roller_type or "",
        "BlueMatch": str(so.custom_blue_match) if so.custom_blue_match else "",
        "SrMark": str(so.custom_sr_mark) if so.custom_sr_mark else "",
        "CoilNo": str(so.custom_coil_no) if so.custom_coil_no else "",
        "Monogram": str(so.custom_monogram) if so.custom_monogram else "",
        "TrackerLine": str(so.custom_tracker_line) if so.custom_tracker_line else "",
        "SlittingMark": str(so.custom_slitting_mark) if so.custom_slitting_mark else "",
        "Chamfer": str(so.custom_chamfer) if so.custom_chamfer else "",
        "Radius": str(so.custom_radius) if so.custom_radius else "",
        "StBore": str(so.custom_st_bore) if so.custom_st_bore else "",
    }
    return fields


def agent_root() -> Path:
    """The agent decides where it writes; client-supplied paths are ignored.

    Hard guard: the root must be a folder named ALLOWED_ROOT_NAME (default
    KGAUTOMATION). Anything else is refused before a single byte is written,
    because the rest of the volume contains live production folders.

    Configure with OUTPUT_ROOT (preferred) or LOCAL_ROOT / NAS_ROOT +
    AGENT_STORAGE_MODE in agent/.env. A browser cannot know where the agent's
    disk is, so the dashboard's Settings paths never decide this.
    """
    raw = (os.getenv("OUTPUT_ROOT") or "").strip()
    if not raw:
        mode = (os.getenv("AGENT_STORAGE_MODE") or os.getenv("STORAGE_MODE") or "local").strip().lower()
        raw = (os.getenv("NAS_ROOT") if mode == "nas" else os.getenv("LOCAL_ROOT")) or ""
    if not raw.strip():
        raise ValueError(
            "Agent has no output root configured. Set OUTPUT_ROOT "
            "(or LOCAL_ROOT/NAS_ROOT) in agent/.env"
        )
    return safe_root(raw)


def _leaf_name(raw: str) -> str:
    """Last path component, treating / and \\ as separators.

    Path(...).name cannot be used here: on Windows `Path(r'\\\\NAS\\KGAUTOMATION').name`
    is empty because that path parses as a UNC anchor, not a folder.
    """
    s = str(raw).strip().replace("\\", "/").rstrip("/")
    if "/" not in s:
        return s
    return s.rsplit("/", 1)[-1]


def safe_root(root: str) -> Path:
    """Validate the output root. Raises ValueError instead of guessing."""
    raw = str(root or "").strip().strip('"')
    if not raw:
        raise ValueError("Output root is empty")
    leaf = _leaf_name(raw)
    if leaf.upper() != ALLOWED_ROOT_NAME:
        raise ValueError(
            f"Refusing to write: output root '{raw}' must be a folder named "
            f"'{ALLOWED_ROOT_NAME}' (got '{leaf}'). The agent never writes "
            f"outside that folder."
        )
    return Path(raw).expanduser()


def _erp_posix_to_unc(raw: str, root: Path) -> Path | None:
    r"""Convert an ERP POSIX path (/share/KGAUTOMATION/...) to a UNC path
    comparable with the given root.

    ERP stores job_folder as POSIX (/share/KGAUTOMATION/...). On Windows that
    resolves to C:\share\KGAUTOMATION\... which does not match the UNC root
    (\\host\KGAUTOMATION\). Convert /share/KGAUTOMATION/... to
    \\<host>\KGAUTOMATION\... using the host from root.
    """
    s = str(raw)
    if not s.startswith("/share/KGAUTOMATION/"):
        return None
    root_str = str(root)
    if not root_str.startswith("\\\\"):
        return None
    unc_parts = root_str.strip("\\").split("\\", 1)
    if len(unc_parts) != 2:
        return None
    host = unc_parts[0]
    rest = s[len("/share/KGAUTOMATION/"):]
    unc_path = f"\\\\{host}\\KGAUTOMATION\\{rest}"
    return Path(unc_path)


def assert_inside(path: Path, root: Path) -> Path:
    """Fail closed if path escapes root (e.g. via '..' in a customer name)."""
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        converted = _erp_posix_to_unc(path, root)
        if converted is not None:
            try:
                converted.resolve().relative_to(root.resolve())
                return path
            except ValueError:
                pass
        raise ValueError(f"Refusing to write outside the configured root: {path}")
    return path


def build_folder_path(output_root: Path, so: str, customer: str) -> Path:
    """Build the job folder from the Sales Order number.

        <root>/<year-folder>/<MonthName>/<Customer>/<SO>/
        e.g.  KGAUTOMATION/2627/July/PRINTEN ENTERPRISE/KG2627070283/

    The path is a pure function of (SO, customer): re-running never lands in a
    different month or year, so "check, then create" is safe.
    """
    parsed = parse_so_number(so)
    cust = clean_segment(customer, "Customer")
    folder = output_root / parsed["year_folder"] / parsed["month_name"] / cust / parsed["so"]
    return assert_inside(folder, output_root)


JOB_SUBDIRS = ("XML", "Artpro Approved", "Kreativ Files", "Customer Files")

# Folder rule for a Sales Order number, e.g. KG2627070283:
#   KG | 2627 | 07 | 0283
#   ^    ^      ^    ^-- serial (>= 4 digits)
#   |    |      +------- month number -> month folder name
#   |    +-------------- "the 4 characters after the prefix" -> year folder, verbatim
#   +------------------- 2-letter prefix
# No dates are taken from the clock: the same SO always resolves to the same path.
SO_PATTERN = re.compile(r"^(?P<prefix>[A-Z]{2})(?P<fy>\d{4})(?P<month>\d{2})(?P<serial>\d{4,})$")
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def parse_so_number(so: str) -> Dict[str, str]:
    """Split a Sales Order number into the folder segments. Refuses anything else."""
    s = (so or "").strip().upper()
    m = SO_PATTERN.match(s)
    if not m:
        raise ValueError(
            f"Sales Order '{so}' does not match the folder rule "
            f"(2 letters + 4 year digits + 2 month digits + serial, e.g. KG2627070283)"
        )
    month = int(m["month"])
    if not 1 <= month <= 12:
        raise ValueError(f"Sales Order '{s}': month digits '{m['month']}' are not 01-12")
    return {
        "so": s,
        "year_folder": m["fy"],
        "month_digits": m["month"],
        "month_name": MONTH_NAMES[month - 1],
    }


def clean_segment(value: str, what: str) -> str:
    """Make one path segment safe. Refuses to invent one if nothing is left."""
    raw = "" if value is None else str(value)
    cleaned = "".join(ch for ch in raw if ch not in '/\\:*?"<>|\t\r\n')
    cleaned = " ".join(cleaned.split())   # collapse runs of whitespace
    cleaned = cleaned.strip(" .")         # no leading/trailing dots (hidden folders) or spaces
    if not cleaned:
        raise ValueError(f"{what} is empty or not usable as a folder name (got {raw!r})")
    return cleaned


def ensure_job_dirs(job_dir: Path) -> None:
    """Create the job folder and its fixed subfolders. Never deletes anything."""
    job_dir.mkdir(parents=True, exist_ok=True)
    for sub in JOB_SUBDIRS:
        (job_dir / sub).mkdir(exist_ok=True)


def check_existing_job(folder_path: Path, so: str) -> JobStatus:
    """Check if job already exists and list its files (job root + XML/)."""
    if not folder_path.exists():
        return JobStatus(so=so, exists=False, path=str(folder_path))

    files = []
    for base in (folder_path, folder_path / "XML"):
        if not base.is_dir():
            continue
        for pattern in (f"{so}_*.xml", f"{so}_*.md", f"{so}_*.json"):
            for f in base.glob(pattern):
                files.append(f.name if base == folder_path else f"XML/{f.name}")

    stat = folder_path.stat()
    return JobStatus(
        so=so,
        exists=len(files) > 0,
        path=str(folder_path),
        files=sorted(files),
        created_at=datetime.fromtimestamp(stat.st_ctime).isoformat(),
        updated_at=datetime.fromtimestamp(stat.st_mtime).isoformat()
    )


def run_engine(fields: Dict[str, Any], job_dir: Path, so_data: "SalesOrderData") -> Dict[str, Any]:
    """Build the job and write it into <job_dir>/XML, then file the summary.

    Layout written:
        <job_dir>/XML/<SO>_master.xml, <SO>_CYL..xml
        <job_dir>/<SO>_summary.md
        <job_dir>/<SO>_erp_source.json   (exact payload the job was built from)
        <job_dir>/Artpro Approved|Kreativ Files|Customer Files  (empty)
    """
    rules = load_rules()
    job = build_job(fields, rules)
    job_no = job["order_no"]

    try:
        ensure_job_dirs(job_dir)
        xml_dir = job_dir / "XML"
        out = write_outputs(job, rules, out_dir=xml_dir)

        # The summary belongs at the job root, not among the XML files.
        summary = out / f"{job_no}_summary.md"
        if summary.exists():
            summary.replace(job_dir / summary.name)

        # Provenance: keep the exact ERP payload this job was generated from.
        (job_dir / f"{job_no}_erp_source.json").write_text(
            json.dumps(
                {
                    "source": "ERP Sales Order (fetched by dashboard, POSTed to agent)",
                    "received_at": datetime.now().isoformat(timespec="seconds"),
                    "written_by": "gravure-agent",
                    "sales_order": so_data.model_dump(),
                },
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )

        return {
            "success": True,
            "job": job,
            "output_path": str(job_dir),
            "xml_path": str(out),
            "warnings": job.get("warnings", [])
        }
    except UnresolvedTicket as e:
        return {
            "success": False,
            "error": str(e),
            "unresolved": e.unresolved,
            "warnings": []
        }
    except Exception as e:
        log.exception("Engine error")
        return {"success": False, "error": str(e), "warnings": []}


# ---------- API Endpoints ----------

@app.get("/health")
def health():
    return {"status": "ok", "service": "gravure-agent", "version": "2.0.0"}


@app.post("/api/jobs/check", response_model=JobStatus)
def check_job(req: CreateJobRequest):
    """Check if a job already exists."""
    try:
        output_root = agent_root()
        folder_path = build_folder_path(output_root, req.so_data.name, req.so_data.customer)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return check_existing_job(folder_path, req.so_data.name)


@app.post("/api/jobs/create", response_model=CreateJobResponse)
def create_job(req: CreateJobRequest):
    """Create a new job from Sales Order data.

    The write location comes from the agent's own config, never from the
    request: a browser cannot know where this machine's disk is.
    """
    try:
        # Resolve + safety-check the root before touching the filesystem
        try:
            output_root = agent_root()
            folder_path = build_folder_path(output_root, req.so_data.name, req.so_data.customer)
        except ValueError as e:
            raise HTTPException(400, str(e))

        if req.local_root or req.nas_root:
            log.info(
                "ignoring client-supplied root(s) local=%r nas=%r; using %s",
                req.local_root, req.nas_root, output_root,
            )

        # Check existing
        existing = check_existing_job(folder_path, req.so_data.name)

        if existing.exists and not req.overwrite:
            return CreateJobResponse(
                success=False,
                job_no=req.so_data.name,
                output_path=str(folder_path),
                files_created=[],
                error="Job already exists. Use overwrite=true to replace.",
                warnings=[f"Existing files: {', '.join(existing.files)}"]
            )

        # Map SO data to engine fields
        fields = map_so_to_fields(req.so_data)

        # Run engine into <job_dir>/XML
        result = run_engine(fields, folder_path, req.so_data)

        if not result["success"]:
            return CreateJobResponse(
                success=False,
                job_no=req.so_data.name,
                output_path=str(folder_path),
                files_created=[],
                error=result.get("error", "Unknown error"),
                unresolved=result.get("unresolved", []),
                warnings=result.get("warnings", [])
            )

        out_path = assert_inside(Path(result["output_path"]), output_root)

        # List what is now on disk, relative to the job folder
        files = sorted(
            str(p.relative_to(out_path)).replace("\\", "/")
            for p in out_path.rglob("*")
            if p.is_file()
        )

        return CreateJobResponse(
            success=True,
            job_no=req.so_data.name,
            output_path=str(out_path),
            files_created=files,
            warnings=result.get("warnings", [])
        )

    except HTTPException:
        raise
    except Exception as e:
        log.exception("Create job failed")
        raise HTTPException(500, str(e))


@app.post("/api/folders/ensure", response_model=EnsureFoldersResponse)
def ensure_folders(req: EnsureFoldersRequest):
    """Create the job folders for one Sales Order. Idempotent, never destructive.

    No ERP access and no XML: the only inputs are the Sales Order number (which
    determines year/month) and the customer name shown on the order.
    """
    try:
        root = agent_root()
        folder = build_folder_path(root, req.so, req.customer)
    except ValueError as e:
        raise HTTPException(400, str(e))

    parsed = parse_so_number(req.so)
    existed = folder.is_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        subfolders_created = []
        for sub in JOB_SUBDIRS:
            p = folder / sub
            if not p.is_dir():
                p.mkdir()
                subfolders_created.append(sub)
    except OSError as e:
        log.exception("Folder creation failed")
        raise HTTPException(500, f"Could not create {folder}: {e}")

    log.info(
        "folders %s for %s (%s) -> %s",
        "reused" if existed else "created", parsed["so"], req.customer, folder,
    )
    return EnsureFoldersResponse(
        success=True,
        so=parsed["so"],
        path=str(folder),
        created=not existed,
        already_existed=existed,
        subfolders_created=subfolders_created,
        year_folder=parsed["year_folder"],
        month_folder=parsed["month_name"],
    )


@app.get("/api/config")
def config():
    """What this agent will actually do — so the dashboard can show it."""
    try:
        root = agent_root()
        root_error = None
    except ValueError as e:
        root = None
        root_error = str(e)
    return {
        "service": "gravure-agent",
        "version": "2.0.0",
        "allowed_root_name": ALLOWED_ROOT_NAME,
        "output_root": str(root) if root else None,
        "output_root_error": root_error,
        "job_subdirs": list(JOB_SUBDIRS),
        "auth_required": bool((os.getenv("AGENT_API_KEY") or "").strip()),
        "note": "Folders are written here, on the machine running this agent.",
    }


@app.get("/api/jobs/{so}/status", response_model=JobStatus)
def job_status(so: str):
    """Get status of a job, searching under the agent's own root."""
    try:
        output_root = agent_root()
    except ValueError as e:
        raise HTTPException(400, str(e))
    folder_path = output_root / so
    for root, dirs, _files in os.walk(output_root):
        if so in dirs:
            folder_path = Path(root) / so
            break
    return check_existing_job(folder_path, so)


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("AGENT_PORT", "8081"))
    # Loopback by default: the tunnel connects locally, so nothing else needs to
    # reach this port. Override with AGENT_HOST=0.0.0.0 only on a trusted LAN.
    host = (os.getenv("AGENT_HOST") or "127.0.0.1").strip()

    if (os.getenv("AGENT_API_KEY") or "").strip():
        log.info("agent listening on %s:%s — /api/* requires X-Agent-Key", host, port)
    else:
        log.warning(
            "AGENT_API_KEY is not set: anyone who can reach %s:%s can create "
            "folders. Set it before exposing this agent through a tunnel.",
            host, port,
        )
    uvicorn.run(app, host=host, port=port)