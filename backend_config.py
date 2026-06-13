from __future__ import annotations

import json
import logging
import os
import platform
import sys
import time
from typing import Any, Dict, List, Optional

from fastapi import Request
from pydantic import BaseModel
from trellis_runtime import get_trellis_runtime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
MODELS_DIR = os.path.join(DATA_DIR, "models")
OUTPUT_DIR = os.path.join(DATA_DIR, "outputs")
LOG_DIR = os.path.join(DATA_DIR, "logs")
DEFAULT_PUBLIC_URL = "http://127.0.0.1:8000"


def load_package_version(base_dir: str) -> str:
    package_path = os.path.join(base_dir, "package.json")
    try:
        with open(package_path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        version = str(payload.get("version") or "").strip()
        if version:
            return version
    except Exception:
        pass
    return "0.0.0"


VERSION = load_package_version(BASE_DIR)

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(MODELS_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(os.path.join(LOG_DIR, "backend.log"), encoding="utf-8", mode="a"),
    ],
)
logger = logging.getLogger("SynapseS1")

# Default target bounding-box size for generated models (mm on the longest axis).
DEFAULT_TARGET_SIZE_MM: float = 200.0


class GuidePayload(BaseModel):
    category: str = "auto"
    use_case: str = ""
    style: str = ""
    part_count_hint: int = 0
    needs_lid: bool = False
    needs_holes: bool = False
    needs_stackability: bool = False
    preferred_symmetry: str = ""
    fit_tolerance_mm: float = 0.30
    hollow_mode: str = ""
    assembly_required: bool = False


class GeneratePayload(BaseModel):
    prompt: str
    model_id: str = "trellis_text_4gb"
    quality_mode: str = "fast"
    guide: Optional[GuidePayload] = None
    debug: bool = False
    allow_partial: bool = False
    output_mode: str = "scene"
    steps: int = 32
    guidance: float = 7.5
    enrich_prompt: bool = False


class ArtifactRefPayload(BaseModel):
    generation_id: Optional[str] = None
    artifact_id: Optional[str] = None


def default_registry() -> Dict[str, Dict[str, Any]]:
    return {
        "trellis_text_4gb": {
            "id": "trellis_text_4gb",
            "name": "TRELLIS 4GB Optimized",
            "description": "Aggressively memory-capped local text-to-3D for 4GB-class GPUs.",
            "installed": True,
            "localPath": None,
            "minVRAM": 4,
            "recommendedVRAM": 8,
            "recVRAM": 8,
            "minRAM": 16,
            "recommendedRAM": 24,
            "recRAM": 24,
            "qualityTier": "fast",
            "speedEstimate": "90-300s",
            "sizeGb": 0,
            "license": "MIT",
            "tags": ["offline", "text-to-3d", "trellis", "docker", "4gb-optimized", "textured"],
            "capabilities": ["text-to-3d", "textured-glb", "scene-preview", "repair"],
            "notes": "Keeps TRELLIS local on very small GPUs by clamping candidate count, texture resolution, export views, and bake steps.",
            "runtime": get_trellis_runtime(),
            "serviceRequired": True,
            "wslRequired": False,
        },
    }


def load_registry_file(models_dir: str) -> Dict[str, Dict[str, Any]]:
    registry_path = os.path.join(models_dir, "registry.json")
    defaults = default_registry()
    try:
        if os.path.isfile(registry_path):
            with open(registry_path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            models = raw.get("models", raw)
            if isinstance(models, list):
                registry = {
                    str(model.get("id")): model
                    for model in models
                    if isinstance(model, dict) and model.get("id")
                }
            elif isinstance(models, dict):
                registry = {str(key): value for key, value in models.items() if isinstance(value, dict)}
            else:
                registry = {}
            if registry:
                merged = dict(defaults)
                merged.update(registry)
                return merged
    except Exception:
        logger.warning("Registry load failed; using fallback defaults.", exc_info=True)
    return defaults


def get_public_base_url(request: Optional[Request] = None) -> str:
    env_url = (os.environ.get("SYNAPSES1_PUBLIC_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    if request is not None:
        return str(request.base_url).rstrip("/")
    return DEFAULT_PUBLIC_URL


def build_output_url(filename: str, request: Optional[Request] = None) -> str:
    normalized = str(filename).replace("\\", "/").lstrip("/")
    return f"{get_public_base_url(request)}/outputs/{normalized}"


def normalize_relative_path(path: str) -> str:
    return str(path or "").replace("\\", "/").lstrip("/")


def safe_relative_to(path: str, base_dir: str) -> str:
    try:
        return os.path.relpath(path, base_dir).replace("\\", "/")
    except Exception:
        return os.path.basename(path)


def cleanup_old_outputs(output_dir: str, max_age_hours: int = 24) -> None:
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    try:
        for entry in os.scandir(output_dir):
            if entry.is_dir() and entry.name.startswith("gen_"):
                try:
                    if entry.stat().st_mtime < cutoff:
                        import shutil

                        shutil.rmtree(entry.path, ignore_errors=True)
                        removed += 1
                except Exception:
                    pass
    except Exception:
        pass
    if removed:
        logger.info("[Cleanup] Removed %s output bundle(s) older than %sh", removed, max_age_hours)


def normalize_payload_guide(guide_payload: Optional[GuidePayload]) -> Dict[str, Any]:
    if guide_payload is None:
        return {}
    if hasattr(guide_payload, "model_dump"):
        return dict(guide_payload.model_dump())
    return dict(guide_payload.dict())


def normalize_artifact_ref(
    payload: Optional[ArtifactRefPayload],
    generation_id: Optional[str],
    artifact_id: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    if payload is not None:
        generation_id = payload.generation_id or generation_id
        artifact_id = payload.artifact_id or artifact_id
    return (generation_id or None, artifact_id or None)


def resolve_target_size_mm(preset_id: str = "") -> float:
    # Legacy signature retained for internal callers; always returns the default size.
    return DEFAULT_TARGET_SIZE_MM


def fallback_hardware_summary() -> Dict[str, Any]:
    import psutil

    os_name = {
        "win32": "Windows",
        "cygwin": "Windows",
        "darwin": "macOS",
        "linux": "Linux",
    }.get(sys.platform, sys.platform)
    cpu_name = (
        os.environ.get("PROCESSOR_IDENTIFIER")
        or platform.machine()
        or os.environ.get("PROCESSOR_ARCHITECTURE")
        or "Unknown CPU"
    )

    return {
        "os": os_name,
        "cpu": cpu_name,
        "cpu_cores": psutil.cpu_count(logical=False) or psutil.cpu_count() or 0,
        "ram_gb": round(psutil.virtual_memory().total / (1024**3), 1),
        "gpu": "Unknown GPU",
        "gpu_count": 0,
        "vram_gb": 0.0,
        "device": "cpu",
        "detection": "fallback",
    }
