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
import sys
import json
import logging
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, Any, List

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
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

app = FastAPI(title="Gravure Agent", version="2.0.0")

# Allow dashboard to call (same origin in prod, but allow localhost for dev)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production, restrict to dashboard domain
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    error: Optional[str] = None


class JobStatus(BaseModel):
    so: str
    exists: bool
    path: Optional[str] = None
    files: List[str] = []
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


# ---------- Helpers ----------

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
        "Fabrication": str(fab_roll),
        "TotalCyl": str(total_cyl),
        "PrintSide": so.custom_printing_side or "",
        "SubstrateRaw": substrate_raw,
        "ScreenRuling": "",  # Not in ERP - will be unresolved unless in rules
        "LanesAcross": str(so.custom_repeats or 1),
        "RepeatsAround": str(so.custom_steps or 1),
        "FinalDia": str(so.custom_final_dia) if so.custom_final_dia else "",
        "CylCircum": str(so.custom_cylinder_tmm) if so.custom_cylinder_tmm else "",
        "EngraveCircum": "",
        "Colors": colors,
        # Extra fields for engine
        "DesignWidth": str(so.custom_design_width) if so.custom_design_width else "",
        "DesignHeight": str(so.custom_design_hight) if so.custom_design_hight else "",
        "Steps": str(so.custom_steps) if so.custom_steps else "",
        "Repeats": str(so.custom_repeats) if so.custom_repeats else "",
        "FinalHeight": str(so.custom_final_height) if so.custom_final_height else "",
        "MsDia": str(so.custom_ms_dia) if so.custom_ms_dia else "",
        "FullWidth": str(so.custom_full_width) if so.custom_full_width else "",
        "MaterialWidth": str(so.custom_material_width) if so.custom_material_width else "",
        "RWidth": str(so.custom_r_width) if so.custom_r_width else "",
        "AdditionalWidth": str(so.custom_additional_width) if so.custom_additional_width else "",
        "BoreOD": str(so.custom_bore_od) if so.custom_bore_od else "",
        "BoreID": str(so.custom_bore_id) if so.custom_bore_id else "",
        "KeywayType": so.custom_keyway_type or "",
        "KeywayWidth": str(so.custom_keyway_width) if so.custom_keyway_width else "",
        "KeywayDepth": str(so.custom_keyway_depth) if so.custom_keyway_depth else "",
        "Degree": str(so.custom_degree) if so.custom_degree else "",
        "EyeMark": str(so.custom_eye_mark) if so.custom_eye_mark else "",
        "PieValue": str(so.custom_pie_value) if so.custom_pie_value else "",
        "CylinderDiameter": str(so.custom_cylinder_diameter) if so.custom_cylinder_diameter else "",
        "CylinderTmm": str(so.custom_cylinder_tmm) if so.custom_cylinder_tmm else "",
        "PipeDiameter": str(so.custom_pipe_diameter) if so.custom_pipe_diameter else "",
        "PipeThickness": str(so.custom_pipe_thickness) if so.custom_pipe_thickness else "",
        "PipeKg": str(so.custom_pipe_kg) if so.custom_pipe_kg else "",
        "SingleTmm": str(so.custom_single_tmm) if so.custom_single_tmm else "",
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


def get_output_root(storage_mode: str, local_root: str, nas_root: str) -> Path:
    """Get the output root path based on storage mode, then validate it.

    Hard guard: the root must be a folder named ALLOWED_ROOT_NAME (default
    KGAUTOMATION). Anything else is refused before a single byte is written,
    because the rest of the volume contains live production folders.
    """
    if storage_mode == "nas":
        # For NAS, we expect the path to be already mounted
        # or we use a local path that symlinks to NAS
        root = nas_root or local_root
    else:
        root = local_root
    if not root:
        raise ValueError(f"No root path configured for storage_mode={storage_mode}")
    return safe_root(root)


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


def assert_inside(path: Path, root: Path) -> Path:
    """Fail closed if path escapes root (e.g. via '..' in a customer name)."""
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        raise ValueError(f"Refusing to write outside the configured root: {path}")
    return path


def build_folder_path(output_root: Path, so: str, customer: str) -> Path:
    """Build the folder path: <root>/<YYYY>/<MonthName>/<Customer>/<SO>/"""
    now = datetime.now()
    year = str(now.year)
    month = now.strftime("%B")  # Full month name
    cust = "".join(
        ch for ch in (customer or "")
        if ch not in '/\\:*?"<>|' and ch not in ".."
    ).strip()
    if not cust:
        raise ValueError("Customer name is empty or not usable as a folder name")
    so_clean = "".join(ch for ch in so if ch not in '/\\:*?"<>|').strip()
    if not so_clean or so_clean in (".", ".."):
        raise ValueError(f"Sales Order number is not usable as a folder name: {so!r}")
    folder = output_root / year / month / cust / so_clean
    return assert_inside(folder, output_root)


def check_existing_job(folder_path: Path, so: str) -> JobStatus:
    """Check if job already exists and list its files."""
    if not folder_path.exists():
        return JobStatus(so=so, exists=False, path=str(folder_path))
    
    files = []
    for f in folder_path.glob(f"{so}_*.xml"):
        files.append(f.name)
    for f in folder_path.glob(f"{so}_*.md"):
        files.append(f.name)
    for f in folder_path.glob(f"{so}_*.json"):
        files.append(f.name)
    
    stat = folder_path.stat()
    return JobStatus(
        so=so,
        exists=len(files) > 0,
        path=str(folder_path),
        files=sorted(files),
        created_at=datetime.fromtimestamp(stat.st_ctime).isoformat(),
        updated_at=datetime.fromtimestamp(stat.st_mtime).isoformat()
    )


def run_engine(fields: Dict[str, Any], output_root: Path, so: str) -> Dict[str, Any]:
    """Run the engine to build job and write outputs."""
    rules = load_rules()
    job = build_job(fields, rules)
    
    # Override output root
    import parse_jobcard as pj
    original_out_root = pj.OUT_ROOT
    pj.OUT_ROOT = output_root
    
    try:
        out = write_outputs(job, rules)
        return {
            "success": True,
            "job": job,
            "output_path": str(out),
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
    finally:
        pj.OUT_ROOT = original_out_root


# ---------- API Endpoints ----------

@app.get("/health")
def health():
    return {"status": "ok", "service": "gravure-agent", "version": "2.0.0"}


@app.post("/api/jobs/check", response_model=JobStatus)
def check_job(req: CreateJobRequest):
    """Check if a job already exists."""
    try:
        output_root = get_output_root(req.storage_mode, req.local_root, req.nas_root)
        folder_path = build_folder_path(output_root, req.so_data.name, req.so_data.customer_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return check_existing_job(folder_path, req.so_data.name)


@app.post("/api/jobs/create", response_model=CreateJobResponse)
def create_job(req: CreateJobRequest):
    """Create a new job from Sales Order data."""
    try:
        # Validate storage mode
        if req.storage_mode not in ("local", "nas"):
            raise HTTPException(400, "storage_mode must be 'local' or 'nas'")

        # Resolve + safety-check the root before touching the filesystem
        try:
            output_root = get_output_root(req.storage_mode, req.local_root, req.nas_root)
            folder_path = build_folder_path(output_root, req.so_data.name, req.so_data.customer_name)
        except ValueError as e:
            raise HTTPException(400, str(e))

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

        # Run engine
        result = run_engine(fields, output_root, req.so_data.name)

        if not result["success"]:
            return CreateJobResponse(
                success=False,
                job_no=req.so_data.name,
                output_path=str(folder_path),
                files_created=[],
                error=result.get("error", "Unknown error"),
                warnings=result.get("warnings", [])
            )

        out_path = assert_inside(Path(result["output_path"]), output_root)

        # List created files
        files = []
        for f in out_path.glob(f"{req.so_data.name}_*.xml"):
            files.append(f.name)
        for f in out_path.glob(f"{req.so_data.name}_*.md"):
            files.append(f.name)

        return CreateJobResponse(
            success=True,
            job_no=req.so_data.name,
            output_path=str(out_path),
            files_created=sorted(files),
            warnings=result.get("warnings", [])
        )

    except HTTPException:
        raise
    except Exception as e:
        log.exception("Create job failed")
        raise HTTPException(500, str(e))


@app.get("/api/jobs/{so}/status", response_model=JobStatus)
def job_status(so: str, storage_mode: str = "local", local_root: str = "", nas_root: str = ""):
    """Get status of a job."""
    try:
        output_root = safe_root(nas_root if storage_mode == "nas" else local_root)
    except ValueError as e:
        raise HTTPException(400, str(e))
    folder_path = build_folder_path(output_root, so, "")  # customer unknown, but we check by SO
    # Try to find the actual folder
    for root, dirs, files in os.walk(output_root):
        if so in dirs:
            folder_path = Path(root) / so
            break
    return check_existing_job(folder_path, so)


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("AGENT_PORT", "8081"))
    uvicorn.run(app, host="0.0.0.0", port=port)