"""
SynapseS1 — Offline AI CAD Engine
=================================
Primary pipeline: Docker Trellis sidecar → raw mesh → trimesh sanitize → export bundle.
"""

from __future__ import annotations

import ast
import gc
import hashlib
import json
import logging
import os
import platform
import shutil
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

if sys.platform.startswith("win"):
    def _safe_platform_machine() -> str:
        return os.environ.get("PROCESSOR_ARCHITECTURE") or "AMD64"

    def _safe_platform_system() -> str:
        return "Windows"

    def _safe_platform_processor() -> str:
        return os.environ.get("PROCESSOR_IDENTIFIER") or _safe_platform_machine()

    platform.machine = _safe_platform_machine
    platform.system = _safe_platform_system
    platform.processor = _safe_platform_processor

import numpy as np
import trimesh
from trimesh.transformations import translation_matrix

from backend_exceptions import GenerationCancelledError

from design_spec import DesignSpec, PartSpec
from mesh_sanitizer import auto_finish_mesh, cleanup_faces_compat, repair_manifold_mesh
from trellis_runtime import (
    TrellisSidecarClient,
    get_trellis_runtime,
    get_trellis_runtime_profile_for_model,
    prompt_to_seed,
)

logger = logging.getLogger("SynapseS1.Engine")

# Dedicated generation diagnostics logger — writes to data/logs/generation_debug.log
_gen_debug_logger = logging.getLogger("SynapseS1.GenDebug")
_gen_debug_logger.propagate = False  # don't spam main backend.log
_gen_debug_logger.setLevel(logging.DEBUG)

def _setup_gen_debug_logger() -> None:
    """Lazily attach a file handler once DATA_DIR is known."""
    if _gen_debug_logger.handlers:
        return
    try:
        from backend_config import LOG_DIR  # noqa: PLC0415
        import os as _os
        _fh = logging.FileHandler(_os.path.join(LOG_DIR, "generation_debug.log"), encoding="utf-8", mode="a")
        _fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))
        _gen_debug_logger.addHandler(_fh)
    except Exception:
        pass  # if config import fails, we just lose debug logs

ProgressCallback = Optional[Callable[[int, str, str, Optional[Dict[str, Any]]], None]]


@dataclass
class GenerationResult:
    ok: bool
    model_id: str
    output_ply: str
    output_stl: str
    seconds: float
    meta: Dict[str, Any]
    output_scene: str = ""
    output_manifest: str = ""
    output_zip: str = ""


def _safe_mkdir(p: str) -> None:
    os.makedirs(p, exist_ok=True)


def _resolve_models_dir(base_dir: str) -> str:
    env = os.environ.get("SYNAPSES1_DATA", "").strip()
    if env:
        return os.path.join(os.path.abspath(env), "models")
    return os.path.join(os.path.abspath(base_dir), "data", "models")


def _target_scale_to_mm(mesh: trimesh.Trimesh, target_mm: float = 200.0) -> trimesh.Trimesh:
    m = mesh.copy()
    if m.is_empty:
        return m
    bounds = m.bounds
    ext = (bounds[1] - bounds[0]).astype(np.float64)
    max_ext = float(np.max(ext)) if np.all(np.isfinite(ext)) else 0.0
    if max_ext <= 1e-9:
        return m
    s = float(target_mm) / max_ext
    m.apply_scale(s)
    return m


def _mesh_max_extent(mesh: trimesh.Trimesh) -> float:
    if mesh.is_empty:
        return 0.0
    try:
        extents = np.asarray(mesh.bounding_box.extents, dtype=np.float64)
    except Exception:
        return 0.0
    if extents.size == 0 or not np.all(np.isfinite(extents)):
        return 0.0
    return float(np.max(extents))


def _sanitize_mesh(mesh: trimesh.Trimesh, copy: bool = True) -> trimesh.Trimesh:
    m = mesh.copy() if copy else mesh
    try:
        cleanup_faces_compat(m)
        m.remove_infinite_values()
    except Exception:
        pass
    return m


_DECORATIVE_DOMAINS = {"decor_rotational", "decor_vase", "decor_sculptural", "decor_ornament", "decor_lamp"}


def _smooth_decorative(mesh: trimesh.Trimesh, domain: str) -> trimesh.Trimesh:
    """Apply Laplacian smoothing for decorative objects to improve surface quality."""
    if domain not in _DECORATIVE_DOMAINS:
        return mesh
    try:
        trimesh.smoothing.filter_laplacian(mesh, iterations=2)
    except Exception:
        logger.debug("[Mesh] Laplacian smoothing failed, skipping", exc_info=True)
    return mesh


def _align_z_base(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Ensure the model sits flat on Z=0 with its base aligned."""
    if mesh.is_empty:
        return mesh
    try:
        bounds = mesh.bounds
        z_min = float(bounds[0][2])
        if abs(z_min) > 0.01:
            mesh.apply_translation([0, 0, -z_min])
    except Exception:
        pass
    return mesh


def _filter_resolved_export_warnings(
    warnings: List[str],
    *,
    watertight: bool = False,
    base_aligned: bool = False,
) -> List[str]:
    filtered: List[str] = []
    for warning in list(warnings or []):
        text = str(warning or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if watertight and (lowered == "non_watertight" or "mesh is not watertight" in lowered):
            continue
        if base_aligned and "flat base contact is weak" in lowered:
            continue
        filtered.append(text)
    return list(dict.fromkeys(filtered))


def _emit_progress(
    callback: ProgressCallback,
    progress: int,
    stage: str,
    message: str,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    if callback is None:
        return
    try:
        callback(int(progress), stage, message, detail or {})
    except GenerationCancelledError:
        raise
    except Exception:
        logger.debug("Progress callback failed.", exc_info=True)


def _start_trellis_progress_heartbeat(
    callback: ProgressCallback,
    *,
    quality_mode: str,
) -> threading.Event:
    stop_event = threading.Event()
    if callback is None:
        return stop_event

    normalized = str(quality_mode or "balanced").strip().lower()
    interval_seconds = 15.0
    per_tick_progress = {
        "fast": 8,
        "balanced": 6,
        "detailed": 4,
        "detailed_plus": 3,
    }.get(normalized, 6)

    def _message_for(progress_value: int) -> tuple[str, str]:
        if progress_value < 24:
            return "generating", "TRELLIS is sampling geometry candidates."
        if progress_value < 38:
            return "generating", "TRELLIS is refining candidate meshes."
        if progress_value < 52:
            return "generating", "TRELLIS is baking textures and materials."
        return "generating", "TRELLIS is finalizing the selected candidate."

    def _worker() -> None:
        started_at = time.monotonic()
        last_progress = 8
        while not stop_event.wait(interval_seconds):
            elapsed_seconds = int(max(0.0, time.monotonic() - started_at))
            next_progress = min(60, 8 + int(elapsed_seconds // interval_seconds) * per_tick_progress)
            if next_progress <= last_progress:
                continue
            stage, base_message = _message_for(next_progress)
            _emit_progress(
                callback,
                next_progress,
                stage,
                f"{base_message} ({elapsed_seconds}s elapsed)",
                {
                    "elapsed_seconds": elapsed_seconds,
                    "estimated": True,
                    "source": "trellis_heartbeat",
                },
            )
            last_progress = next_progress

    threading.Thread(target=_worker, name="trellis-progress-heartbeat", daemon=True).start()
    return stop_event


def _make_printable(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    m, _repair_meta = repair_manifold_mesh(_sanitize_mesh(mesh, copy=True))

    # Pick largest component by volume (preserves shape detail)
    try:
        if hasattr(m, "split"):
            parts = m.split(only_watertight=False)
            if len(parts) > 1:
                parts = sorted(
                    parts,
                    key=lambda x: (x.volume if np.isfinite(x.volume) else 0.0, x.area),
                    reverse=True,
                )
                old_m = m
                m = parts[0]
                del old_m, parts
    except Exception:
        pass

    try:
        m.rezero()
        m.fix_normals()
    except Exception:
        pass

    # Only use convex hull as last resort when mesh is completely degenerate
    if m.is_empty or len(m.faces) < 4:
        try:
            m = mesh.convex_hull
        except Exception:
            m = trimesh.creation.box(extents=(1.0, 1.0, 1.0))

    return m


def _duration_ms(ns_value: Any) -> Optional[int]:
    if ns_value in (None, ""):
        return None
    try:
        return int(round(float(ns_value) / 1_000_000.0))
    except (TypeError, ValueError):
        return None


def _merge_timings_ms(*timings: Optional[Dict[str, Any]]) -> Dict[str, int]:
    merged: Dict[str, int] = {}
    for timing in timings:
        if not isinstance(timing, dict):
            continue
        for key, value in timing.items():
            try:
                amount = int(value)
            except (TypeError, ValueError):
                continue
            merged[key] = merged.get(key, 0) + amount
    return merged


def _cleanup_stale_temp_files(tmp_dir: str, max_age_seconds: float = 24 * 3600.0) -> None:
    if not os.path.isdir(tmp_dir):
        return
    cutoff = time.time() - max_age_seconds
    try:
        for name in os.listdir(tmp_dir):
            path = os.path.join(tmp_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except Exception:
                continue
    except Exception:
        logger.debug("Temp cleanup skipped for %s", tmp_dir, exc_info=True)


def _attribute_chain(node: ast.AST) -> Tuple[str, ...]:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return tuple(reversed(parts))
    return ()


_FORBIDDEN_AST_NODES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.Raise,
    ast.While,
    ast.For,
    ast.AsyncFor,
    ast.If,
    ast.Delete,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Global,
    ast.Nonlocal,
    ast.ImportFrom,
    ast.Assert,
    ast.Await,
    ast.Yield,
    ast.YieldFrom,
)
_ALLOWED_ROOT_IMPORTS = {"trimesh", "numpy"}
_ALLOWED_BUILTIN_CALLS = {"abs", "range", "len", "int", "float", "min", "max", "round", "zip", "enumerate", "print"}
_ALLOWED_ABSOLUTE_CALLS = {
    ("trimesh", "creation", "box"),
    ("trimesh", "creation", "uv_sphere"),
    ("trimesh", "creation", "icosphere"),
    ("trimesh", "creation", "cylinder"),
    ("trimesh", "creation", "cone"),
    ("trimesh", "creation", "torus"),
    ("trimesh", "util", "concatenate"),
    ("trimesh", "transformations", "rotation_matrix"),
    ("np", "array"),
    ("np", "eye"),
    ("np", "identity"),
    ("np", "deg2rad"),
    ("np", "radians"),
    ("np", "sin"),
    ("np", "cos"),
    ("np", "zeros"),
    ("numpy", "array"),
    ("numpy", "eye"),
    ("numpy", "identity"),
    ("numpy", "deg2rad"),
    ("numpy", "radians"),
    ("numpy", "sin"),
    ("numpy", "cos"),
    ("numpy", "zeros"),
}
_ALLOWED_METHOD_CALLS = {"apply_translation", "apply_transform", "apply_scale", "copy", "dump"}
_BLOCKED_NAMES = {
    "__import__",
    "compile",
    "delattr",
    "dir",
    "eval",
    "exec",
    "getattr",
    "globals",
    "help",
    "input",
    "locals",
    "open",
    "os",
    "pathlib",
    "requests",
    "setattr",
    "socket",
    "subprocess",
    "sys",
    "urllib",
    "vars",
}


def _validate_primitives_code(code: str) -> None:
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        raise RuntimeError(f"Primitives code syntax error: {e}") from e

    for stmt in tree.body:
        if not isinstance(stmt, (ast.Import, ast.Assign, ast.Expr)):
            raise RuntimeError(f"Unsupported statement in primitives code: {type(stmt).__name__}")

    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_AST_NODES):
            raise RuntimeError(f"Forbidden Python construct in primitives code: {type(node).__name__}")

        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _ALLOWED_ROOT_IMPORTS:
                    raise RuntimeError(f"Unsupported import in primitives code: {alias.name}")
                if alias.name == "numpy" and alias.asname not in (None, "np"):
                    raise RuntimeError("numpy may only be imported as 'np'")

        if isinstance(node, ast.Name):
            if node.id.startswith("__") or node.id in _BLOCKED_NAMES:
                raise RuntimeError(f"Blocked name in primitives code: {node.id}")

        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise RuntimeError(f"Private attribute access is not allowed: {node.attr}")

        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in _ALLOWED_BUILTIN_CALLS:
                    raise RuntimeError(f"Unsupported function call in primitives code: {node.func.id}")
            elif isinstance(node.func, ast.Attribute):
                chain = _attribute_chain(node.func)
                if chain in _ALLOWED_ABSOLUTE_CALLS:
                    continue
                if node.func.attr in _ALLOWED_METHOD_CALLS and not node.func.attr.startswith("_"):
                    continue
                if chain and chain[-1] in _ALLOWED_METHOD_CALLS and not any(part.startswith("_") for part in chain):
                    continue
                raise RuntimeError(f"Unsupported attribute call in primitives code: {'.'.join(chain) or '<dynamic>'}")
            else:
                raise RuntimeError("Dynamic calls are not allowed in primitives code")


def _extract_code_block(text: str, language: str = "") -> str:
    if language.strip():
        pat = re.compile(
            r"```\s*" + re.escape(language.strip()) + r"\s*\n?(.*?)```",
            re.DOTALL | re.IGNORECASE,
        )
        m = pat.search(text)
        if m:
            return m.group(1).strip()
    pat2 = re.compile(r"```\s*\n(.*?)```", re.DOTALL)
    m2 = pat2.search(text)
    if m2:
        return m2.group(1).strip()
    return text.strip()


def _extract_json_object(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<reasoning>.*?</reasoning>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    cleaned = cleaned.strip()
    if not cleaned:
        raise RuntimeError("Model returned empty JSON blueprint output.")
    fenced = _extract_code_block(cleaned, "json")
    candidate = fenced if fenced and fenced != cleaned else cleaned
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise RuntimeError("Model did not return a JSON object.")
    return candidate[start : end + 1].strip()


@dataclass
class PartArtifact:
    id: str
    name: str
    role: str
    backend: str
    mesh: trimesh.Trimesh
    export_name: str
    color: str
    clearance_mm: float
    warnings: List[str] = field(default_factory=list)
    repair_actions: List[str] = field(default_factory=list)
    print_orientation_hint: str = "flat_base_down"
    transform: Dict[str, List[float]] = field(
        default_factory=lambda: {
            "translation": [0.0, 0.0, 0.0],
            "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
        }
    )


def _hex_to_rgba(color: str) -> List[int]:
    value = (color or "#60a5fa").lstrip("#")
    if len(value) != 6:
        return [96, 165, 250, 255]
    try:
        return [int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), 255]
    except ValueError:
        return [96, 165, 250, 255]


def _mesh_bounds_mm(mesh: trimesh.Trimesh) -> Dict[str, float]:
    if mesh.is_empty:
        return {"x": 0.0, "y": 0.0, "z": 0.0}
    bounds = mesh.bounds
    size = bounds[1] - bounds[0]
    return {
        "x": float(size[0]),
        "y": float(size[1]),
        "z": float(size[2]),
    }


def _clamp_score(value: float) -> int:
    return int(max(0, min(100, round(float(value)))))


def _quality_rating(score: float) -> str:
    score = float(score)
    if score >= 94.0:
        return "excellent"
    if score >= 82.0:
        return "good"
    if score >= 68.0:
        return "fair"
    return "needs_work"


def _has_failed_checks(checks: Any) -> bool:
    if isinstance(checks, dict):
        return any(_has_failed_checks(value) for value in checks.values())
    if isinstance(checks, list):
        return any(_has_failed_checks(value) for value in checks)
    if isinstance(checks, bool):
        return not checks
    return False


def _quality_rating_with_context(score: float, warnings: Optional[List[str]] = None, checks: Any = None) -> str:
    base_rating = _quality_rating(score)
    if warnings or _has_failed_checks(checks):
        if base_rating == "excellent":
            return "good"
        if base_rating == "good":
            return "fair"
    return base_rating


def _flat_base_contact_ratio(mesh: trimesh.Trimesh) -> float:
    if mesh.is_empty:
        return 0.0
    try:
        bounds = mesh.bounds
        extents = bounds[1] - bounds[0]
        max_extent = float(np.max(extents)) if np.all(np.isfinite(extents)) else 0.0
        tol = max(0.25, max_extent * 0.005)
        z_min = float(bounds[0][2])
        centers = mesh.triangles_center
        normals = mesh.face_normals
        areas = mesh.area_faces
        vertices = mesh.vertices
        near_bottom = np.abs(centers[:, 2] - z_min) <= tol
        horizontal = np.abs(normals[:, 2]) >= 0.92
        base_area = float(np.sum(areas[near_bottom & horizontal]))
        total_area = max(float(np.sum(areas)), 1e-6)
        vertex_ratio = float(np.mean(np.abs(vertices[:, 2] - z_min) <= tol)) if len(vertices) else 0.0
        return max(base_area / total_area, vertex_ratio * 0.25)
    except Exception:
        return 0.0


class AIGenerator:
    def __init__(
        self,
        device: str = "cpu",
        output_dir: Optional[str] = None,
        models_dir: Optional[str] = None,
    ) -> None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.models_dir = models_dir or _resolve_models_dir(base_dir)
        self.output_dir = output_dir or os.path.join(base_dir, "data", "outputs")
        self.device = device if device in ("cpu", "cuda") else "cpu"
        _safe_mkdir(self.output_dir)
        self._registry_path = os.path.join(self.models_dir, "registry.json")
        self.registry = self._load_registry()
        self._trellis = TrellisSidecarClient()

    def _normalize_mesh(self, mesh: trimesh.Trimesh, domain: str = "") -> trimesh.Trimesh:
        normalized = _sanitize_mesh(mesh, copy=True)
        normalized = _make_printable(normalized)
        normalized = _sanitize_mesh(normalized, copy=False)
        if normalized.is_empty:
            raise RuntimeError("Generated mesh is empty.")
        bounds = normalized.bounds
        if not np.all(np.isfinite(bounds)):
            raise RuntimeError("Generated mesh bounds are invalid.")
        if not bool(normalized.is_watertight):
            logger.warning("[Mesh] Generated mesh is not fully watertight; continuing with best-effort result.")
        normalized = _smooth_decorative(normalized, domain)
        normalized = _align_z_base(normalized)
        gc.collect()
        return normalized

    def _build_validation_summary(
        self,
        artifacts: List[PartArtifact],
        warnings: Optional[List[str]] = None,
        failed_parts: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        preview_meshes: List[trimesh.Trimesh] = []
        for artifact in artifacts:
            transformed = artifact.mesh.copy()
            transformed.apply_translation(artifact.transform["translation"])
            preview_meshes.append(transformed)
        assembled_preview = (
            trimesh.util.concatenate(preview_meshes)
            if len(preview_meshes) > 1
            else preview_meshes[0]
        )
        return {
            "part_count": len(artifacts),
            "generated_parts": len(artifacts),
            "failed_parts": list(failed_parts or []),
            "all_watertight": all(bool(artifact.mesh.is_watertight) for artifact in artifacts),
            "assembled_dimensions_mm": _mesh_bounds_mm(assembled_preview),
            "warnings": list(warnings or []),
        }

    def _quality_gate(self, quality_report: Dict[str, Any]) -> str:
        overall_score = float(quality_report.get("overall_score", 0.0))
        warnings = list(quality_report.get("warnings") or [])
        checks = quality_report.get("checks") or {}
        if overall_score >= 90.0 and not warnings and not _has_failed_checks(checks):
            return "passed"
        if overall_score >= 70.0:
            return "warning"
        return "failed"

    def _score_part_quality(
        self,
        spec: DesignSpec,
        part: PartSpec,
        artifact: PartArtifact,
        target_mm: float,
    ) -> Dict[str, Any]:
        dims = _mesh_bounds_mm(artifact.mesh)
        max_dim = max(dims.values()) if dims else 0.0
        non_zero_dims = [value for value in dims.values() if value > 0.2]
        min_dim = min(non_zero_dims) if non_zero_dims else 0.0
        flat_ratio = _flat_base_contact_ratio(artifact.mesh)
        has_flat_base = flat_ratio >= 0.018
        fits_target = max_dim <= target_mm * 1.05
        watertight = bool(artifact.mesh.is_watertight)
        stable_ratio = min(dims["x"], dims["y"]) / max(dims["z"], 1.0) if dims["z"] > 0.0 else 1.0
        stable_footprint = True
        if part.role in {"body", "tray", "base", "bracket", "stand", "plaque", "primary", "decor"}:
            stable_footprint = stable_ratio >= 0.24
        semantic_ready = True
        if spec.domain == "stand_holder" and part.role == "stand":
            semantic_ready = dims["y"] >= dims["z"] * 0.42 and dims["z"] >= 40.0
        elif spec.domain in {"container", "enclosure"} and part.role == "body":
            semantic_ready = dims["x"] >= 60.0 and dims["y"] >= 50.0 and dims["z"] >= 30.0
        elif spec.domain == "organizer_tray" and part.role == "insert":
            semantic_ready = dims["z"] <= max(spec.target_mm * 0.28, 60.0)
        elif spec.domain == "decor_rotational":
            semantic_ready = dims["z"] >= min(dims["x"], dims["y"])
        elif spec.domain == "generic_composed" and part.backend == "structured_generic_scad":
            blueprint = part.params.get("blueprint") if isinstance(part.params, dict) else {}
            family = str((blueprint or {}).get("family") or "").strip().lower()
            if family == "block_shell":
                semantic_ready = dims["x"] >= 28.0 and dims["y"] >= 24.0 and dims["z"] >= 18.0
            elif family == "radial_shell":
                semantic_ready = dims["z"] >= min(dims["x"], dims["y"]) * 0.72
            elif family == "extruded_profile":
                semantic_ready = max(dims["x"], dims["y"]) >= min(target_mm * 0.24, 42.0) and dims["z"] >= 8.0
            elif family == "organic_hull":
                semantic_ready = dims["z"] <= max(dims["x"], dims["y"]) * 1.85 and stable_ratio >= 0.18
            else:
                semantic_ready = min_dim >= 6.0 and max_dim >= min(target_mm * 0.22, 40.0)
        elif spec.domain == "generic_composed" and part.backend == "llm_openscad":
            semantic_ready = (
                min_dim >= 6.0
                and max_dim >= min(target_mm * 0.22, 40.0)
                and flat_ratio >= 0.02
                and stable_ratio >= 0.22
            )
        elif spec.domain == "ai_dsl":
            feature_tags = [str(tag).strip().lower() for tag in list(part.params.get("feature_tags") or [])]
            semantic_ready = min_dim >= 1.2 and (bool(feature_tags) or max_dim >= 20.0)
            if "flat_base" in feature_tags:
                semantic_ready = semantic_ready and has_flat_base
            if part.params.get("semantic_eval") is False:
                semantic_ready = False

        warnings: List[str] = []
        if not watertight:
            warnings.append(f"{part.name}: mesh is not watertight.")
        if not fits_target:
            warnings.append(f"{part.name}: exceeds target size envelope.")
        if not has_flat_base and part.role not in {"lid", "insert"}:
            warnings.append(f"{part.name}: flat base contact is weak.")
        if min_dim < 1.6:
            warnings.append(f"{part.name}: contains thin geometry below 1.6 mm.")
        if not stable_footprint:
            warnings.append(f"{part.name}: low footprint-to-height ratio may reduce stability.")
        if not semantic_ready:
            warnings.append(f"{part.name}: geometry proportions look weak for its family.")

        geometry_score = _clamp_score(
            100.0
            - (0.0 if watertight else 50.0)
            - (0.0 if fits_target else 20.0)
            - (0.0 if min_dim >= 1.6 else 18.0)
        )
        printability_score = _clamp_score(
            100.0
            - (0.0 if has_flat_base or part.role in {"lid", "insert"} else 26.0)
            - (0.0 if stable_footprint else 20.0)
        )
        semantic_score = _clamp_score(100.0 - (0.0 if semantic_ready else 28.0))
        overall_score = _clamp_score(
            geometry_score * 0.45
            + printability_score * 0.35
            + semantic_score * 0.20
        )
        if spec.domain == "generic_composed" and part.backend == "llm_openscad":
            overall_score = _clamp_score(overall_score - 12.0)

        return {
            "id": artifact.id,
            "name": artifact.name,
            "role": artifact.role,
            "backend": artifact.backend,
            "score": overall_score,
            "rating": _quality_rating_with_context(overall_score, warnings),
            "geometry_score": geometry_score,
            "printability_score": printability_score,
            "semantic_score": semantic_score,
            "checks": {
                "watertight": watertight,
                "fits_target": fits_target,
                "has_flat_base": has_flat_base,
                "stable_footprint": stable_footprint,
                "semantic_ready": semantic_ready,
            },
            "metrics": {
                "dimensions_mm": dims,
                "flat_base_contact_ratio": round(flat_ratio, 4),
                "stability_ratio": round(stable_ratio, 4),
                "min_dimension_mm": round(min_dim, 3),
            },
            "warnings": warnings,
            "repair_actions": list(artifact.repair_actions),
        }

    def _score_assembly_quality(
        self,
        spec: DesignSpec,
        artifacts: List[PartArtifact],
    ) -> Dict[str, Any]:
        checks: Dict[str, bool] = {
            "assembly_required": bool(spec.assembly.get("required")),
            "positions_defined": all(len(artifact.transform.get("translation", [])) == 3 for artifact in artifacts),
        }
        warnings: List[str] = []

        role_map: Dict[str, List[PartArtifact]] = {}
        for artifact in artifacts:
            role_map.setdefault(artifact.role, []).append(artifact)

        if not checks["assembly_required"]:
            return {
                "score": 100,
                "rating": "excellent",
                "checks": checks,
                "warnings": warnings,
            }

        if spec.domain in {"container", "enclosure"}:
            body = (role_map.get("body") or [None])[0]
            lid = (role_map.get("lid") or [None])[0]
            if body and lid:
                body_dims = _mesh_bounds_mm(body.mesh)
                lid_dims = _mesh_bounds_mm(lid.mesh)
                lid_covers = lid_dims["x"] + 0.2 >= body_dims["x"] and lid_dims["y"] + 0.2 >= body_dims["y"]
                lid_above = float(lid.transform["translation"][2]) >= max(body_dims["z"] - 16.0, 0.0)
                checks["lid_covers_body"] = lid_covers
                checks["lid_positioned_above_body"] = lid_above
                if not lid_covers:
                    warnings.append("Lid footprint does not fully cover the body.")
                if not lid_above:
                    warnings.append("Lid preview transform is not positioned above the body.")

        if spec.domain == "organizer_tray":
            tray = (role_map.get("tray") or [None])[0]
            inserts = role_map.get("insert") or []
            if tray:
                tray_dims = _mesh_bounds_mm(tray.mesh)
                tray_fit_ok = True
                placement_ok = True
                tray_tx, tray_ty, tray_tz = [float(v) for v in tray.transform["translation"]]
                for insert in inserts:
                    insert_dims = _mesh_bounds_mm(insert.mesh)
                    tx, ty, _ = insert.transform["translation"]
                    fits_inside = insert_dims["x"] <= tray_dims["x"] - 6.0 and insert_dims["y"] <= tray_dims["y"] - 6.0
                    positioned_inside = (
                        float(tx) >= tray_tx - 0.5
                        and float(ty) >= tray_ty - 0.5
                        and float(tx) + insert_dims["x"] <= tray_tx + tray_dims["x"] + 0.5
                        and float(ty) + insert_dims["y"] <= tray_ty + tray_dims["y"] + 0.5
                        and tray_tz <= float(insert.transform["translation"][2]) + 0.5
                    )
                    tray_fit_ok = tray_fit_ok and fits_inside
                    placement_ok = placement_ok and positioned_inside
                checks["insert_fit_inside_tray"] = tray_fit_ok
                checks["insert_transforms_inside_tray"] = placement_ok
                if not tray_fit_ok:
                    warnings.append("One or more inserts are too large for the tray shell.")
                if not placement_ok:
                    warnings.append("One or more inserts are not positioned inside the tray preview.")

        if spec.domain == "stand_holder":
            stand = (role_map.get("stand") or [None])[0]
            brace = (role_map.get("brace") or [None])[0]
            if stand and brace:
                stand_dims = _mesh_bounds_mm(stand.mesh)
                brace_dims = _mesh_bounds_mm(brace.mesh)
                brace_supported = brace_dims["x"] <= stand_dims["x"] and brace_dims["z"] <= stand_dims["z"]
                checks["brace_matches_stand"] = brace_supported
                if not brace_supported:
                    warnings.append("Brace proportions do not match the stand body.")

        penalty = 0.0
        for passed in checks.values():
            if not passed:
                penalty += 18.0
        score = _clamp_score(100.0 - penalty)
        return {
            "score": score,
            "rating": _quality_rating_with_context(score, warnings, checks),
            "checks": checks,
            "warnings": warnings,
        }

    def _build_quality_report(
        self,
        spec: DesignSpec,
        artifacts: List[PartArtifact],
        target_mm: float,
        validation_summary: Dict[str, Any],
    ) -> Dict[str, Any]:
        part_reports = [
            self._score_part_quality(spec=spec, part=part, artifact=artifact, target_mm=target_mm)
            for part, artifact in zip(spec.parts, artifacts)
        ]
        assembly_report = self._score_assembly_quality(spec=spec, artifacts=artifacts)
        geometry_score = _clamp_score(np.mean([report["geometry_score"] for report in part_reports]) if part_reports else 0.0)
        printability_score = _clamp_score(np.mean([report["printability_score"] for report in part_reports]) if part_reports else 0.0)
        semantic_score = _clamp_score(np.mean([report["semantic_score"] for report in part_reports]) if part_reports else 0.0)
        assembly_score = int(assembly_report["score"])
        overall_score = _clamp_score(
            geometry_score * 0.35
            + printability_score * 0.30
            + semantic_score * 0.20
            + assembly_score * 0.15
        )
        warnings = list(validation_summary.get("warnings") or [])
        for report in part_reports:
            warnings.extend(report["warnings"])
        warnings.extend(assembly_report["warnings"])
        unique_warnings = list(dict.fromkeys(warnings))
        overall_checks = {
            "all_watertight": bool(validation_summary.get("all_watertight")),
            "generated_parts_match_plan": int(validation_summary.get("generated_parts", 0)) == int(validation_summary.get("part_count", 0)),
            "assembly_ready": assembly_score >= 70,
        }
        return {
            "overall_score": overall_score,
            "rating": _quality_rating_with_context(
                overall_score,
                unique_warnings,
                {
                    "overall": overall_checks,
                    "assembly": assembly_report.get("checks"),
                    "parts": [report.get("checks") for report in part_reports],
                },
            ),
            "geometry_score": geometry_score,
            "printability_score": printability_score,
            "semantic_score": semantic_score,
            "assembly_score": assembly_score,
            "part_reports": part_reports,
            "assembly": assembly_report,
            "warnings": unique_warnings,
            "checks": overall_checks,
        }

    def _export_bundle(
        self,
        bundle_id: str,
        spec: DesignSpec,
        artifacts: List[PartArtifact],
        build_meta: Dict[str, Any],
        *,
        bundle_dir_override: Optional[str] = None,
        scene_path_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        bundle_dir = bundle_dir_override or os.path.join(self.output_dir, bundle_id)
        _safe_mkdir(bundle_dir)
        parts_dir = os.path.join(bundle_dir, "parts")
        _safe_mkdir(parts_dir)

        scene = trimesh.Scene()
        preview_meshes: List[trimesh.Trimesh] = []
        part_records: List[Dict[str, Any]] = []
        exported_part_paths: Dict[str, str] = {}
        first_stl_path = ""
        prefer_surface_finish = (
            str(spec.domain or "").strip().lower() == "trellis_text"
            or str(spec.primary_use or "").strip().lower() in {"visual_asset", "decorative"}
        )

        for artifact in artifacts:
            finished_mesh, finish_meta = auto_finish_mesh(
                artifact.mesh,
                prefer_surface_finish=prefer_surface_finish,
            )
            export_mesh = finished_mesh
            printable_meta: Dict[str, Any] = {"actions": [], "warnings": []}
            if not bool(finished_mesh.is_watertight):
                export_mesh, printable_meta = repair_manifold_mesh(finished_mesh)
            artifact.mesh = export_mesh
            artifact.repair_actions = list(
                dict.fromkeys(
                    list(artifact.repair_actions)
                    + list(finish_meta.get("actions") or [])
                    + list(printable_meta.get("actions") or [])
                )
            )
            artifact.warnings = _filter_resolved_export_warnings(
                list(artifact.warnings)
                + list(finish_meta.get("warnings") or [])
                + list(printable_meta.get("warnings") or []),
                watertight=bool(export_mesh.is_watertight),
                base_aligned=any(
                    "aligned the base for stable printing" in str(action).strip().lower()
                    for action in artifact.repair_actions
                ),
            )
            if not bool(export_mesh.is_watertight):
                artifact.warnings = list(
                    dict.fromkeys(
                        artifact.warnings
                        + [f"{artifact.name}: mesh is still not watertight after automatic printable repair."]
                    )
                )

            stl_path = os.path.join(parts_dir, f"{artifact.export_name}.stl")
            artifact.mesh.export(stl_path)
            exported_part_paths[artifact.id] = stl_path
            if not first_stl_path:
                first_stl_path = stl_path

            preview_copy = artifact.mesh.copy()
            preview_copy.visual.face_colors = _hex_to_rgba(artifact.color)
            translation = artifact.transform["translation"]
            preview_mesh = preview_copy.copy()
            preview_mesh.apply_translation(translation)
            preview_meshes.append(preview_mesh)
            scene.add_geometry(
                preview_copy,
                geom_name=artifact.id,
                transform=translation_matrix(translation),
            )

        preview_scene_path: Optional[str] = scene_path_override
        if preview_scene_path and not os.path.isfile(preview_scene_path):
            preview_scene_path = None
        if preview_scene_path is None and len(artifacts) > 1:
            preview_scene_path = os.path.join(bundle_dir, "scene.glb")
            scene.export(preview_scene_path)

        combined_preview = trimesh.util.concatenate(preview_meshes) if len(preview_meshes) > 1 else preview_meshes[0]
        preview_ply_path = os.path.join(bundle_dir, "preview.ply")
        combined_preview.export(preview_ply_path)

        all_exported_watertight = all(bool(artifact.mesh.is_watertight) for artifact in artifacts)
        base_alignment_applied = any(
            any("aligned the base for stable printing" in str(action).strip().lower() for action in artifact.repair_actions)
            for artifact in artifacts
        )
        exported_warning_seed: List[str] = []
        exported_warning_seed.extend(
            _filter_resolved_export_warnings(
                list(build_meta.get("warnings") or []),
                watertight=all_exported_watertight,
                base_aligned=base_alignment_applied,
            )
        )
        for artifact in artifacts:
            exported_warning_seed.extend(list(artifact.warnings))
        exported_warning_seed = list(dict.fromkeys(exported_warning_seed))
        validation_summary = self._build_validation_summary(artifacts, warnings=exported_warning_seed)
        quality_report = self._build_quality_report(
            spec=spec,
            artifacts=artifacts,
            target_mm=float(spec.target_mm),
            validation_summary=validation_summary,
        )
        combined_warnings = list(
            dict.fromkeys(
                list(validation_summary.get("warnings") or [])
                + list(quality_report.get("warnings") or [])
            )
        )
        validation_summary["warnings"] = combined_warnings
        quality_report["warnings"] = combined_warnings
        build_meta["warnings"] = combined_warnings
        build_meta["validation_report_summary"] = validation_summary
        build_meta["quality_report"] = quality_report

        quality_warnings_by_artifact = {
            str(report.get("id") or ""): list(report.get("warnings") or [])
            for report in list(quality_report.get("part_reports") or [])
        }
        for artifact in artifacts:
            artifact.warnings = list(
                dict.fromkeys(
                    _filter_resolved_export_warnings(
                        artifact.warnings,
                        watertight=bool(artifact.mesh.is_watertight),
                        base_aligned=any(
                            "aligned the base for stable printing" in str(action).strip().lower()
                            for action in artifact.repair_actions
                        ),
                    )
                    + quality_warnings_by_artifact.get(artifact.id, [])
                )
            )
            stl_path = exported_part_paths[artifact.id]
            part_records.append(
                {
                    "id": artifact.id,
                    "name": artifact.name,
                    "role": artifact.role,
                    "backend": artifact.backend,
                    "relative_stl_path": os.path.relpath(stl_path, self.output_dir).replace("\\", "/"),
                    "color": artifact.color,
                    "transform": artifact.transform,
                    "print_orientation_hint": artifact.print_orientation_hint,
                    "clearance_mm": artifact.clearance_mm,
                    "warnings": artifact.warnings,
                    "repair_actions": artifact.repair_actions,
                    "dimensions_mm": _mesh_bounds_mm(artifact.mesh),
                    "is_watertight": bool(artifact.mesh.is_watertight),
                }
            )

        manifest = {
            "id": bundle_id,
            "domain": spec.domain,
            "object_type": spec.object_type,
            "style": spec.style,
            "part_count": len(part_records),
            "parts": part_records,
            "design_spec": spec.to_dict(),
            "validation_report_summary": validation_summary,
            "quality_report": quality_report,
        }
        manifest_path = os.path.join(bundle_dir, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2)

        zip_path = os.path.join(bundle_dir, f"{bundle_id}.zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.write(manifest_path, arcname="manifest.json")
            if preview_scene_path:
                archive.write(preview_scene_path, arcname="scene.glb")
            archive.write(preview_ply_path, arcname="preview.ply")
            for part_record in part_records:
                absolute = os.path.join(self.output_dir, part_record["relative_stl_path"])
                archive.write(absolute, arcname=part_record["relative_stl_path"])

        return {
            "bundle_dir": bundle_dir,
            "preview_ply_path": preview_ply_path,
            "first_stl_path": first_stl_path,
            "scene_path": preview_scene_path,
            "manifest_path": manifest_path,
            "zip_path": zip_path,
            "parts": part_records,
        }

    def _load_trellis_raw_mesh(self, bundle_dir: str, relative_raw_mesh_path: str) -> trimesh.Trimesh:
        raw_mesh_path = os.path.join(bundle_dir, str(relative_raw_mesh_path or "mesh_raw.ply").replace("/", os.sep))
        if not os.path.isfile(raw_mesh_path):
            raise FileNotFoundError(f"Raw mesh not found: {raw_mesh_path}")
        raw_mesh = trimesh.load(raw_mesh_path)
        if isinstance(raw_mesh, trimesh.Scene):
            raw_mesh = raw_mesh.dump(concatenate=True)
        if not isinstance(raw_mesh, trimesh.Trimesh):
            raise RuntimeError("TRELLIS raw mesh could not be converted to a Trimesh instance.")
        return raw_mesh

    def _wait_for_trellis_raw_mesh(
        self,
        bundle_dir: str,
        relative_raw_mesh_path: str,
        *,
        timeout_s: float,
        poll_interval_s: float = 0.25,
    ) -> str:
        raw_mesh_relative_path = str(relative_raw_mesh_path or "mesh_raw.ply").replace("/", os.sep)
        raw_mesh_path = os.path.join(bundle_dir, raw_mesh_relative_path)
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        last_error: Optional[Exception] = None
        while True:
            if os.path.isfile(raw_mesh_path):
                try:
                    self._load_trellis_raw_mesh(bundle_dir, raw_mesh_relative_path)
                    return raw_mesh_path
                except Exception as exc:
                    last_error = exc
            if time.monotonic() >= deadline:
                break
            time.sleep(max(0.05, float(poll_interval_s)))
        if last_error is not None:
            logger.info("[TRELLIS] Raw mesh exists but is not ready yet: %s (%s)", raw_mesh_path, last_error)
        return ""

    def _build_trellis_result_from_job(
        self,
        *,
        prompt: str,
        model_id: str,
        steps: int,
        guidance: float,
        seed: Optional[int],
        target_mm: float,
        bundle_id: str,
        bundle_dir: str,
        quality_mode: str,
        job_payload: Dict[str, Any],
        elapsed_seconds: float,
        partial: bool,
        phase: str,
    ) -> GenerationResult:
        artifacts_payload = dict(job_payload.get("artifacts") or {})
        meta_payload = dict(job_payload.get("meta") or {})
        raw_mesh = self._load_trellis_raw_mesh(bundle_dir, str(artifacts_payload.get("relative_raw_mesh_path") or "mesh_raw.ply"))
        # Save the raw bounding-box max before normalization so we can derive
        # the same scale factor for the sidecar's scene.glb below.
        _raw_extent_max = _mesh_max_extent(raw_mesh)
        normalized_mesh = self._normalize_mesh(raw_mesh, domain="trellis_text")
        normalized_mesh = _target_scale_to_mm(normalized_mesh, target_mm=target_mm)
        _mm_extent_max = _mesh_max_extent(normalized_mesh)

        warnings = list(dict.fromkeys(list(meta_payload.get("warnings") or [])))
        artifact = PartArtifact(
            id="main",
            name=prompt[:60].strip() or "TRELLIS Asset",
            role="primary",
            backend="trellis_text",
            mesh=normalized_mesh,
            export_name="model",
            color="#60a5fa",
            clearance_mm=0.3,
            warnings=warnings,
        )
        spec = DesignSpec(
            domain="trellis_text",
            object_type=prompt[:80].strip() or "Generated Asset",
            style="ai_generated",
            primary_use="visual_asset",
            print_goal="textured_asset",
            target_mm=target_mm,
            manufacturing={"wall_mm": 1.2, "min_feature_mm": 0.8},
            assembly={"required": False, "part_count": 1, "parts": []},
            parts=[
                PartSpec(
                    name=artifact.name,
                    role="primary",
                    backend="trellis_text",
                    export_name="model",
                    color=artifact.color,
                )
            ],
            constraints={},
            symmetry="auto",
            base_requirement="flat_base_optional",
            hollowing="solid",
            notes_for_compiler=["Generated by TRELLIS split-worker sidecar."],
            planner="trellis_text_sidecar",
        )
        validation_summary = self._build_validation_summary([artifact], warnings=warnings)
        quality_report = self._build_quality_report(
            spec=spec,
            artifacts=[artifact],
            target_mm=target_mm,
            validation_summary=validation_summary,
        )
        relative_scene_path = str(artifacts_payload.get("relative_scene_path") or "").replace("\\", "/")
        scene_path = os.path.join(bundle_dir, relative_scene_path.replace("/", os.sep)) if relative_scene_path else ""
        if scene_path and not os.path.isfile(scene_path):
            scene_path = ""

        # Rescale the sidecar's textured GLB to match the host's mm-scale PLY/STL.
        # TRELLIS exports scene.glb with raw normalized-space vertices (~0–1 units).
        # Without rescaling the viewer reads ~1 mm extents and reports ~20000% zoom;
        # the visual asset and the printable mesh look like different objects.
        if scene_path and _raw_extent_max > 1e-6 and _mm_extent_max > 1e-6:
            _glb_to_mm = _mm_extent_max / _raw_extent_max
            try:
                _glb = trimesh.load(scene_path, force="scene")
                _glb.apply_scale(_glb_to_mm)
                _scaled_scene_path = os.path.join(bundle_dir, "scene_mm.glb")
                _glb.export(_scaled_scene_path)
                scene_path = _scaled_scene_path
                logger.info("[TRELLIS] scene.glb rescaled to mm (×%.4f) → %s", _glb_to_mm, _scaled_scene_path)
            except Exception as _glb_exc:
                logger.warning(
                    "[TRELLIS] Could not rescale scene.glb to mm; SCENE view may show wrong dimensions. %s",
                    _glb_exc,
                )

        build_meta = {
            "validation_report_summary": validation_summary,
            "quality_report": quality_report,
        }
        bundle = self._export_bundle(
            bundle_id=bundle_id,
            spec=spec,
            artifacts=[artifact],
            build_meta=build_meta,
            bundle_dir_override=bundle_dir,
            scene_path_override=scene_path or None,
        )
        validation_summary = dict(build_meta.get("validation_report_summary") or validation_summary)
        quality_report = dict(build_meta.get("quality_report") or quality_report)
        warnings = list(dict.fromkeys(list(build_meta.get("warnings") or [])))
        meta = {
            "prompt": prompt,
            "model_id": model_id,
            "backend": model_id,
            "runtime": get_trellis_runtime(),
            "pipeline": "trellis_text_sidecar",
            "domain": "trellis_text",
            "object_type": prompt[:80].strip(),
            "steps": int(steps),
            "guidance": float(guidance),
            "seed": seed,
            "device": self.device,
            "models_dir": self.models_dir,
            "actual_model": meta_payload.get("actual_model"),
            "quality_mode": meta_payload.get("quality_mode") or quality_mode,
            "placeholder": False,
            "partial": partial,
            "phase": phase,
            "warning": warnings[0] if warnings else None,
            "warnings": warnings,
            "planner_model": "trellis_text_sidecar",
            "design_spec": spec.to_dict(),
            "route": {"supported": True, "reason": "trellis_text_sidecar"},
            "intent_summary": prompt[:120].strip(),
            "repair_count": 0,
            "failure_code": None,
            "candidate_count": int(meta_payload.get("candidate_count") or 1),
            "candidate_scores": list(meta_payload.get("candidate_scores") or []),
            "selected_candidate_index": meta_payload.get("selected_candidate_index"),
            "second_pass_used": False,
            "quality_gate": self._quality_gate(quality_report),
            "validation_report_summary": validation_summary,
            "quality_report": quality_report,
            "artifacts": bundle["parts"],
            "scene_relative_path": os.path.relpath(bundle["scene_path"], self.output_dir).replace("\\", "/") if bundle["scene_path"] else "",
            "manifest_relative_path": os.path.relpath(bundle["manifest_path"], self.output_dir).replace("\\", "/"),
            "zip_relative_path": os.path.relpath(bundle["zip_path"], self.output_dir).replace("\\", "/") if bundle["zip_path"] else "",
            "timings_ms": {"total_request": int(round(elapsed_seconds * 1000.0))},
            "runtime_job_id": job_payload.get("job_id"),
            "retry_reason": meta_payload.get("retry_reason"),
            "worker_restarted": bool(meta_payload.get("worker_restarted")),
            "gpu_profile": meta_payload.get("gpu_profile"),
            "runtime_profile": meta_payload.get("runtime_profile"),
        }
        try:
            with open(os.path.join(bundle["bundle_dir"], f"{bundle_id}_meta.json"), "w", encoding="utf-8") as handle:
                json.dump(meta, handle, indent=2)
        except Exception:
            pass

        return GenerationResult(
            ok=not partial,
            model_id=model_id,
            output_ply=bundle["preview_ply_path"],
            output_stl=bundle["first_stl_path"],
            seconds=float(elapsed_seconds),
            meta=meta,
            output_scene=bundle["scene_path"] or "",
            output_manifest=bundle["manifest_path"],
            output_zip=bundle["zip_path"] or "",
        )

    def generate_trellis_text(
        self,
        prompt: str,
        model_id: str = "trellis_text_base",
        steps: int = 32,
        guidance: float = 7.5,
        seed: Optional[int] = None,
        **kwargs,
    ) -> GenerationResult:
        t0 = time.time()
        quality_mode = str(kwargs.get("quality_mode") or "").strip().lower()
        if quality_mode not in {"fast", "balanced", "detailed", "detailed_plus"}:
            quality_mode = "balanced"
        progress_callback = kwargs.get("progress_callback")
        partial_result_callback = kwargs.get("partial_result_callback")
        cancel_requested_callback = kwargs.get("cancel_requested_callback")
        runtime_profile = get_trellis_runtime_profile_for_model(model_id)
        target_mm = float(kwargs.get("target_size_mm", 200.0))
        bundle_id = f"gen_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        bundle_dir = os.path.join(self.output_dir, bundle_id)
        _safe_mkdir(bundle_dir)
        job_id = ""
        cancel_forwarded = False

        try:
            submitted = self._trellis.create_job(
                prompt=prompt,
                quality_mode=quality_mode,
                runtime_profile=runtime_profile,
                target_size_mm=target_mm,
                bundle_dir=bundle_dir,
                seed=seed if seed is not None else prompt_to_seed(prompt),
            )
            job_id = str(submitted.get("job_id") or "").strip()
            if not job_id:
                raise RuntimeError("TRELLIS sidecar did not return a job_id.")

            partial_emitted = False
            last_signature: Tuple[Any, ...] = ()
            while True:
                if callable(cancel_requested_callback) and cancel_requested_callback():
                    if job_id and not cancel_forwarded:
                        try:
                            self._trellis.cancel_job(job_id, timeout=5.0)
                        except Exception as cancel_exc:
                            logger.warning("[TRELLIS] Sidecar cancel failed for %s: %s", job_id, cancel_exc)
                        cancel_forwarded = True
                    raise GenerationCancelledError("TRELLIS generation cancelled.")

                job_payload = self._trellis.get_job(job_id)
                progress = int(job_payload.get("progress") or 0)
                phase = str(job_payload.get("phase") or "starting")
                message = str(job_payload.get("message") or "TRELLIS is processing.")
                meta_payload = dict(job_payload.get("meta") or {})
                artifacts_payload = dict(job_payload.get("artifacts") or {})
                signature = (job_payload.get("status"), phase, progress, message, bool(artifacts_payload.get("relative_scene_path")))
                if signature != last_signature:
                    _emit_progress(
                        progress_callback,
                        progress,
                        phase,
                        message,
                        {
                            "source": "trellis_sidecar",
                            "job_id": job_id,
                            "model": meta_payload.get("actual_model") or "TRELLIS-text-base",
                            "actual_model": meta_payload.get("actual_model"),
                            "runtime": meta_payload.get("runtime") or get_trellis_runtime(),
                            "phase": phase,
                        },
                    )
                    last_signature = signature

                relative_raw_mesh_path = str(artifacts_payload.get("relative_raw_mesh_path") or "").strip()
                if not partial_emitted and relative_raw_mesh_path:
                    raw_mesh_path = self._wait_for_trellis_raw_mesh(
                        bundle_dir,
                        relative_raw_mesh_path,
                        timeout_s=1.5,
                    )
                    if raw_mesh_path:
                        partial_result = self._build_trellis_result_from_job(
                            prompt=prompt,
                            model_id=model_id,
                            steps=steps,
                            guidance=guidance,
                            seed=seed,
                            target_mm=target_mm,
                            bundle_id=bundle_id,
                            bundle_dir=bundle_dir,
                            quality_mode=quality_mode,
                            job_payload=job_payload,
                            elapsed_seconds=(time.time() - t0),
                            partial=True,
                            phase="geometry_ready",
                        )
                        if callable(partial_result_callback):
                            partial_result_callback(partial_result)
                        partial_emitted = True

                status = str(job_payload.get("status") or "").lower()
                if status == "cancelled":
                    raise GenerationCancelledError("TRELLIS generation cancelled.")
                if status == "error":
                    raise RuntimeError(job_payload.get("error") or message or "TRELLIS sidecar generation failed.")
                if status == "completed":
                    # Sidecar is done; host now runs the printable-mesh pipeline
                    # (sanitize → repair → adaptive remesh → export bundle).
                    # Emit a stage update so the frontend stops showing "final/running"
                    # during this post-processing window (which can take 30-60 s).
                    _emit_progress(
                        progress_callback,
                        100,
                        "post_processing",
                        "TRELLIS done — running printable mesh pipeline (repair → export)…",
                        {"bundle_id": bundle_id, "job_id": job_id, "source": "trellis_sidecar"},
                    )
                    if not relative_raw_mesh_path:
                        raise RuntimeError("TRELLIS sidecar completed without a raw mesh artifact.")
                    raw_mesh_path = self._wait_for_trellis_raw_mesh(
                        bundle_dir,
                        relative_raw_mesh_path,
                        timeout_s=15.0,
                    )
                    if not raw_mesh_path:
                        expected_raw_mesh_path = os.path.join(bundle_dir, relative_raw_mesh_path.replace("/", os.sep))
                        raise RuntimeError(
                            f"TRELLIS sidecar completed but raw mesh never became available on the host: {expected_raw_mesh_path}"
                        )
                    final_phase = "final" if artifacts_payload.get("relative_scene_path") else "geometry_ready"
                    final_result = self._build_trellis_result_from_job(
                        prompt=prompt,
                        model_id=model_id,
                        steps=steps,
                        guidance=guidance,
                        seed=seed,
                        target_mm=target_mm,
                        bundle_id=bundle_id,
                        bundle_dir=bundle_dir,
                        quality_mode=quality_mode,
                        job_payload=job_payload,
                        elapsed_seconds=(time.time() - t0),
                        partial=not bool(artifacts_payload.get("relative_scene_path")),
                        phase=final_phase,
                    )
                    _emit_progress(
                        progress_callback,
                        100,
                        "completed",
                        "TRELLIS generation finished successfully." if final_result.ok else "TRELLIS geometry finished; textured GLB is unavailable.",
                        {"bundle_id": bundle_id, "job_id": job_id},
                    )
                    return final_result

                time.sleep(1.0)
        except GenerationCancelledError:
            if job_id and not cancel_forwarded:
                try:
                    self._trellis.cancel_job(job_id, timeout=5.0)
                except Exception as cancel_exc:
                    logger.warning("[TRELLIS] Sidecar cancel failed for %s: %s", job_id, cancel_exc)
            raise
        except Exception as exc:
            logger.error("[TRELLIS] Generation failed: %s", exc)
            logger.error(traceback.format_exc())
            meta = {
                "error": str(exc),
                "pipeline": "trellis_error",
                "backend": model_id,
                "runtime": get_trellis_runtime(),
                "actual_model": None,
                "hint": "Verify the TRELLIS sidecar, Docker runtime, and model setup.",
                "placeholder": False,
                "partial": False,
                "warning": None,
                "warnings": [],
                "quality_report": {},
                "quality_mode": quality_mode,
                "route": {"supported": False, "reason": "trellis_sidecar_error"},
                "intent_summary": None,
                "repair_count": 0,
                "failure_code": "trellis_sidecar_error",
                "candidate_count": 0,
                "candidate_scores": [],
                "selected_candidate_index": None,
                "timings_ms": {"total_request": int(round((time.time() - t0) * 1000.0))},
            }
            _emit_progress(progress_callback, 100, "error", f"TRELLIS generation failed: {exc}")
            return GenerationResult(
                ok=False,
                model_id=model_id,
                output_ply="",
                output_stl="",
                seconds=float(time.time() - t0),
                meta=meta,
                output_scene="",
                output_manifest="",
                output_zip="",
            )

    def _default_registry(self) -> Dict[str, Dict[str, Any]]:
        return {
            "trellis_text_base": {
                "id": "trellis_text_base",
                "name": "TRELLIS Text Base",
                "description": "Pure local text-to-3D through a Dockerized TRELLIS sidecar with textured GLB output.",
                "installed": True,
                "localPath": None,
                "minVRAM": 12,
                "recommendedVRAM": 16,
                "recVRAM": 16,
                "minRAM": 16,
                "recommendedRAM": 32,
                "recRAM": 32,
                "qualityTier": "detailed",
                "speedEstimate": "45-180s",
                "sizeGb": 0,
                "license": "MIT",
                "tags": ["offline", "text-to-3d", "trellis", "docker", "textured", "experimental"],
                "capabilities": ["text-to-3d", "textured-glb", "scene-preview", "repair"],
                "notes": "Requires: Docker Desktop + NVIDIA container support + TRELLIS sidecar image. Experimental on 12GB VRAM GPUs.",
                "runtime": get_trellis_runtime(),
                "serviceRequired": True,
                "wslRequired": False,
            },
            "trellis_text_8gb": {
                "id": "trellis_text_8gb",
                "name": "TRELLIS 8GB Optimized",
                "description": "Local text-to-3D with reduced geometry and texture budgets for 8GB-class GPUs.",
                "installed": True,
                "localPath": None,
                "minVRAM": 8,
                "recommendedVRAM": 12,
                "recVRAM": 12,
                "minRAM": 16,
                "recommendedRAM": 32,
                "recRAM": 32,
                "qualityTier": "balanced",
                "speedEstimate": "60-220s",
                "sizeGb": 0,
                "license": "MIT",
                "tags": ["offline", "text-to-3d", "trellis", "docker", "8gb-optimized", "textured"],
                "capabilities": ["text-to-3d", "textured-glb", "scene-preview", "repair"],
                "notes": "Uses the same TRELLIS sidecar with tighter 8GB-safe budgets: fewer candidates, smaller textures, lighter exports.",
                "runtime": get_trellis_runtime(),
                "serviceRequired": True,
                "wslRequired": False,
            },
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

    def _load_registry(self) -> Dict[str, Dict[str, Any]]:
        try:
            defaults = self._default_registry()
            if os.path.isfile(self._registry_path):
                with open(self._registry_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                models = raw.get("models", raw)
                if isinstance(models, list):
                    reg = {m.get("id"): m for m in models if isinstance(m, dict) and m.get("id")}
                elif isinstance(models, dict):
                    reg = {k: v for k, v in models.items() if isinstance(v, dict)}
                else:
                    reg = {}
                if not reg:
                    reg = defaults
                else:
                    merged = dict(defaults)
                    merged.update(reg)
                    reg = merged
            else:
                reg = defaults

            try:
                os.makedirs(self.models_dir, exist_ok=True)
                with open(self._registry_path, "w", encoding="utf-8") as f:
                    json.dump({"models": list(reg.values())}, f, indent=2)
            except Exception:
                pass
            return reg
        except Exception:
            return self._default_registry()

    def list_models(self):
        return list(self.registry.values())

