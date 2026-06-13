"""
MeshSanitizer
=============
Offline, deterministic mesh cleanup to prevent "broken" appearance in viewer.

Design goals:
- Never crash generation.
- Avoid changing the "semantic" shape; only stabilize topology/normals/transform.
- Keep everything offline and lightweight (CPU only).
"""

from __future__ import annotations

import logging
import os
import platform
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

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

logger = logging.getLogger(__name__)


def _safe_float32(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a)
    if a.dtype != np.float32:
        a = a.astype(np.float32, copy=False)
    return a


def remove_degenerate_faces_compat(mesh: trimesh.Trimesh) -> None:
    if hasattr(mesh, "remove_degenerate_faces"):
        mesh.remove_degenerate_faces()
        return
    if hasattr(mesh, "nondegenerate_faces"):
        mask = mesh.nondegenerate_faces()
        if mask is not None:
            mesh.update_faces(mask)


def remove_duplicate_faces_compat(mesh: trimesh.Trimesh) -> None:
    if hasattr(mesh, "remove_duplicate_faces"):
        mesh.remove_duplicate_faces()
        return
    if hasattr(mesh, "unique_faces"):
        mask = mesh.unique_faces()
        if mask is not None:
            mesh.update_faces(mask)


def cleanup_faces_compat(mesh: trimesh.Trimesh) -> None:
    remove_degenerate_faces_compat(mesh)
    remove_duplicate_faces_compat(mesh)
    if hasattr(mesh, "remove_unreferenced_vertices"):
        mesh.remove_unreferenced_vertices()


def _mesh_extents(mesh: trimesh.Trimesh) -> np.ndarray:
    try:
        bounds = np.asarray(mesh.bounds, dtype=np.float64)
    except Exception:
        return np.ones(3, dtype=np.float64)
    if bounds.shape != (2, 3) or not np.isfinite(bounds).all():
        return np.ones(3, dtype=np.float64)
    extents = bounds[1] - bounds[0]
    return np.maximum(extents.astype(np.float64, copy=False), 1e-6)


def _center_xy_and_ground_z(mesh: trimesh.Trimesh) -> None:
    bounds = mesh.bounds
    center = (bounds[0] + bounds[1]) * 0.5
    mesh.apply_translation([-center[0], -center[1], 0.0])
    grounded_bounds = mesh.bounds
    mesh.apply_translation([0.0, 0.0, -grounded_bounds[0][2]])


def _scale_mesh_to_extents(mesh: trimesh.Trimesh, target_extents: np.ndarray) -> None:
    current_extents = _mesh_extents(mesh)
    scale = np.ones(3, dtype=np.float64)
    for axis in range(3):
        if current_extents[axis] > 1e-6 and float(target_extents[axis]) > 1e-6:
            scale[axis] = float(target_extents[axis]) / float(current_extents[axis])
    if np.allclose(scale, 1.0, atol=1e-4, rtol=1e-3):
        return
    transform = np.eye(4, dtype=np.float64)
    transform[0, 0] = scale[0]
    transform[1, 1] = scale[1]
    transform[2, 2] = scale[2]
    mesh.apply_transform(transform)


def _has_skimage_marching_cubes() -> bool:
    try:
        from skimage import measure as _measure  # noqa: F401

        return True
    except Exception:
        return False


def _voxel_resolution_candidates(mesh: trimesh.Trimesh, *, max_extent_mm: float) -> Sequence[int]:
    face_count = int(len(mesh.faces))
    if max_extent_mm >= 320.0 or face_count >= 800_000:
        return (192, 160, 128)
    if max_extent_mm <= 120.0 and face_count <= 120_000:
        return (224, 192, 160)
    return (224, 192, 160)


def _voxel_pitch_for_resolution(extents_mm: np.ndarray, resolution: int) -> float:
    max_extent = float(np.max(extents_mm))
    nonzero_extents = extents_mm[extents_mm > 1e-6]
    min_extent = float(np.min(nonzero_extents)) if nonzero_extents.size else max_extent
    return max(max_extent / float(resolution), min_extent / 96.0, 0.25)


def _voxel_manifold_remesh(
    mesh: trimesh.Trimesh,
    *,
    original_extents: np.ndarray,
    max_extent_drift: float = 0.18,
) -> Tuple[Optional[trimesh.Trimesh], Dict[str, Any]]:
    actions: List[str] = []
    warnings: List[str] = []
    if not _has_skimage_marching_cubes():
        warnings.append("Adaptive voxel remesh is unavailable because scikit-image is not installed.")
        return None, {"actions": actions, "warnings": warnings}

    max_extent = float(np.max(original_extents))
    original_face_count = max(int(len(mesh.faces)), 1)
    for resolution in _voxel_resolution_candidates(mesh, max_extent_mm=max_extent):
        pitch = _voxel_pitch_for_resolution(original_extents, resolution)
        try:
            voxel_grid = mesh.voxelized(pitch)
            voxel_filled = voxel_grid.fill()
            remeshed = voxel_filled.marching_cubes
            if isinstance(remeshed, trimesh.Scene):
                remeshed = remeshed.dump(concatenate=True)
            if not isinstance(remeshed, trimesh.Trimesh):
                continue

            remeshed.remove_infinite_values()
            cleanup_faces_compat(remeshed)
            try:
                remeshed.merge_vertices()
            except Exception:
                logger.debug("repair_manifold_mesh: merge_vertices failed after voxel remesh", exc_info=True)
            try:
                trimesh.repair.fix_winding(remeshed)
            except Exception:
                logger.debug("repair_manifold_mesh: fix_winding failed after voxel remesh", exc_info=True)
            try:
                trimesh.repair.fix_inversion(remeshed)
            except Exception:
                logger.debug("repair_manifold_mesh: fix_inversion failed after voxel remesh", exc_info=True)
            try:
                remeshed.fix_normals()
            except Exception:
                logger.debug("repair_manifold_mesh: fix_normals failed after voxel remesh", exc_info=True)

            drift_before_scale = np.abs((_mesh_extents(remeshed) - original_extents) / np.maximum(original_extents, 1e-6))
            face_ratio = float(len(remeshed.faces)) / float(original_face_count)
            if float(np.max(drift_before_scale)) > float(max_extent_drift):
                continue
            if original_face_count >= 1_000 and face_ratio < 0.08:
                continue

            _scale_mesh_to_extents(remeshed, original_extents)
            _center_xy_and_ground_z(remeshed)
            cleanup_faces_compat(remeshed)

            if remeshed.is_empty or len(remeshed.faces) < 32:
                continue
            if not bool(remeshed.is_watertight):
                continue

            actions.append(f"Sealed open regions with adaptive voxel remesh ({pitch:.2f} mm pitch).")
            if float(np.max(drift_before_scale)) > 0.005:
                actions.append("Matched the repaired mesh back to the original outer dimensions.")
            return remeshed, {"actions": actions, "warnings": warnings}
        except Exception:
            logger.debug("repair_manifold_mesh: adaptive voxel remesh failed", exc_info=True)

    warnings.append("Adaptive voxel remesh could not produce a stable watertight mesh.")
    return None, {"actions": actions, "warnings": warnings}


def sanitize_mesh(mesh: trimesh.Trimesh, *, min_component_frac: float = 0.02) -> trimesh.Trimesh:
    """
    Clean up a mesh so it renders reliably:
      - Remove NaN/Inf vertices
      - Drop degenerate faces
      - Merge duplicates
      - Fix normals/winding/inversion
      - Keep largest components (optional)
      - Center and ground (Z-up in engine; viewer rotates to Three.js)

    This is conservative: if something fails, it returns the original mesh.
    """
    if mesh is None:
        raise ValueError("mesh is None")

    m = mesh.copy()

    # Ensure arrays are sane
    try:
        v = _safe_float32(m.vertices)
        if not np.isfinite(v).all():
            v = np.nan_to_num(v, nan=0.0, posinf=0.0, neginf=0.0)
        m.vertices = v
    except Exception:
        logger.debug("sanitize_mesh: vertex sanitization failed, returning original mesh", exc_info=True)
        return mesh

    # Basic cleanup
    try:
        remove_degenerate_faces_compat(m)
    except Exception:
        logger.debug("sanitize_mesh: remove_degenerate_faces failed", exc_info=True)
    try:
        remove_duplicate_faces_compat(m)
    except Exception:
        logger.debug("sanitize_mesh: remove_duplicate_faces failed", exc_info=True)
    try:
        m.remove_unreferenced_vertices()
    except Exception:
        logger.debug("sanitize_mesh: remove_unreferenced_vertices failed", exc_info=True)

    # Merge near-duplicate vertices (epsilon is scaled)
    try:
        bbox = m.bounds
        diag = float(np.linalg.norm(bbox[1] - bbox[0])) if bbox is not None else 1.0
        eps = max(1e-6, diag * 1e-5)
        m.merge_vertices(eps=eps)
    except Exception:
        logger.debug("sanitize_mesh: merge_vertices failed", exc_info=True)

    # Keep only meaningful components to avoid floating junk
    try:
        if m.faces is not None and len(m.faces) > 0:
            parts = m.split(only_watertight=False)
            if len(parts) > 1:
                # Keep components with area above threshold, otherwise keep largest
                areas = np.array([p.area if np.isfinite(p.area) else 0.0 for p in parts], dtype=np.float64)
                total = float(areas.sum()) if areas.size else 0.0
                if total > 0:
                    keep = [p for p, a in zip(parts, areas) if a / total >= float(min_component_frac)]
                    if not keep:
                        keep = [parts[int(areas.argmax())]]
                else:
                    keep = [max(parts, key=lambda p: len(p.faces))]
                m = trimesh.util.concatenate(keep)
    except Exception:
        logger.debug("sanitize_mesh: component filtering failed", exc_info=True)

    # Fix winding & inversion (safe)
    try:
        trimesh.repair.fix_winding(m)
    except Exception:
        logger.debug("sanitize_mesh: fix_winding failed", exc_info=True)
    try:
        trimesh.repair.fix_inversion(m)
    except Exception:
        logger.debug("sanitize_mesh: fix_inversion failed", exc_info=True)

    # Recompute normals for stable shading
    try:
        m.rezero()  # move close to origin
    except Exception:
        logger.debug("sanitize_mesh: rezero failed", exc_info=True)
    try:
        m.vertex_normals  # triggers compute
    except Exception:
        logger.debug("sanitize_mesh: vertex_normals compute failed, trying fix_normals", exc_info=True)
        try:
            m.fix_normals()
        except Exception:
            logger.debug("sanitize_mesh: fix_normals also failed", exc_info=True)

    # Center in XY and ground Z to 0
    try:
        _center_xy_and_ground_z(m)
    except Exception:
        pass

    return m


def repair_manifold_mesh(
    mesh: trimesh.Trimesh,
    *,
    min_component_frac: float = 0.02,
    allow_voxel_fallback: bool = True,
) -> Tuple[trimesh.Trimesh, Dict[str, Any]]:
    if mesh is None:
        raise ValueError("mesh is None")

    actions: List[str] = []
    warnings: List[str] = []
    repaired = sanitize_mesh(mesh, min_component_frac=min_component_frac)
    original_extents = _mesh_extents(repaired)

    try:
        repaired.remove_infinite_values()
    except Exception:
        logger.debug("repair_manifold_mesh: remove_infinite_values failed", exc_info=True)
    try:
        cleanup_faces_compat(repaired)
    except Exception:
        logger.debug("repair_manifold_mesh: cleanup_faces failed", exc_info=True)

    filled_boundaries = False
    for _ in range(4):
        try:
            if bool(repaired.is_watertight):
                break
            filled_boundaries = bool(trimesh.repair.fill_holes(repaired)) or filled_boundaries
            cleanup_faces_compat(repaired)
        except Exception:
            logger.debug("repair_manifold_mesh: fill_holes failed", exc_info=True)
            break
    if filled_boundaries:
        actions.append("Closed open boundaries where possible.")

    try:
        trimesh.repair.fix_winding(repaired)
    except Exception:
        logger.debug("repair_manifold_mesh: fix_winding failed", exc_info=True)
    try:
        trimesh.repair.fix_inversion(repaired)
    except Exception:
        logger.debug("repair_manifold_mesh: fix_inversion failed", exc_info=True)
    try:
        repaired.fix_normals()
        actions.append("Recomputed surface normals.")
    except Exception:
        logger.debug("repair_manifold_mesh: fix_normals failed", exc_info=True)

    if not bool(repaired.is_watertight) and allow_voxel_fallback:
        voxel_mesh, voxel_meta = _voxel_manifold_remesh(repaired, original_extents=original_extents)
        actions.extend(list(voxel_meta.get("actions") or []))
        warnings.extend(list(voxel_meta.get("warnings") or []))
        if voxel_mesh is not None:
            repaired = voxel_mesh

    try:
        _center_xy_and_ground_z(repaired)
        actions.append("Aligned the base for stable printing.")
    except Exception:
        logger.debug("repair_manifold_mesh: grounding failed", exc_info=True)

    if repaired.is_empty or len(repaired.faces) < 4:
        warnings.append("Mesh became critically sparse during manifold repair; using convex hull fallback.")
        try:
            repaired = mesh.convex_hull
            cleanup_faces_compat(repaired)
            _center_xy_and_ground_z(repaired)
            actions.append("Used convex hull fallback for a critically degenerate mesh.")
        except Exception:
            logger.debug("repair_manifold_mesh: convex hull fallback failed", exc_info=True)

    if not bool(repaired.is_watertight):
        warnings.append("Mesh is still not fully watertight after best-effort repair.")

    actions = list(dict.fromkeys(action for action in actions if action))
    warnings = list(dict.fromkeys(warning for warning in warnings if warning))
    return repaired, {
        "actions": actions,
        "warnings": warnings,
        "is_watertight": bool(repaired.is_watertight),
        "vertices": int(len(repaired.vertices)),
        "faces": int(len(repaired.faces)),
    }


def auto_finish_mesh(
    mesh: trimesh.Trimesh,
    *,
    min_component_frac: float = 0.02,
    prefer_surface_finish: bool = False,
    smoothing_iterations: int = 6,
) -> Tuple[trimesh.Trimesh, Dict[str, Any]]:
    """
    Prepare a mesh for end-user preview/printing:
      - conservative sanitize
      - remove detached fragments
      - fill holes and fix normals/winding
      - optionally relax rough surfaces for visual assets
      - ground the model on Z=0
    """
    if mesh is None:
        raise ValueError("mesh is None")

    actions: List[str] = []
    warnings: List[str] = []
    finished = sanitize_mesh(mesh, min_component_frac=min_component_frac)

    try:
        parts = finished.split(only_watertight=False)
        if len(parts) > 1:
            areas = np.array([float(p.area) if np.isfinite(p.area) else 0.0 for p in parts], dtype=np.float64)
            total_area = float(areas.sum()) if areas.size else 0.0
            keep: List[trimesh.Trimesh]
            if total_area > 0.0:
                keep = [part for part, area in zip(parts, areas) if (area / total_area) >= float(min_component_frac)]
            else:
                keep = [max(parts, key=lambda candidate: len(candidate.faces))]
            if keep:
                dropped = max(0, len(parts) - len(keep))
                finished = trimesh.util.concatenate(keep) if len(keep) > 1 else keep[0].copy()
                if dropped:
                    actions.append("Removed detached mesh fragments.")
    except Exception:
        logger.debug("auto_finish_mesh: component merge failed", exc_info=True)

    filled_holes = False
    for _ in range(4):
        try:
            if bool(finished.is_watertight):
                break
            trimesh.repair.fill_holes(finished)
            cleanup_faces_compat(finished)
            filled_holes = True
        except Exception:
            logger.debug("auto_finish_mesh: hole filling failed", exc_info=True)
            break
    if filled_holes:
        actions.append("Closed open holes where possible.")

    try:
        trimesh.repair.fix_winding(finished)
    except Exception:
        logger.debug("auto_finish_mesh: fix_winding failed", exc_info=True)
    try:
        trimesh.repair.fix_inversion(finished)
    except Exception:
        logger.debug("auto_finish_mesh: fix_inversion failed", exc_info=True)
    try:
        finished.fix_normals()
        actions.append("Recomputed surface normals.")
    except Exception:
        logger.debug("auto_finish_mesh: fix_normals failed", exc_info=True)

    if prefer_surface_finish and len(finished.vertices) >= 192 and len(finished.faces) >= 384:
        try:
            trimesh.smoothing.filter_taubin(
                finished,
                lamb=0.48,
                nu=-0.53,
                iterations=max(2, int(smoothing_iterations)),
            )
            cleanup_faces_compat(finished)
            actions.append("Applied surface relaxation to smooth rough areas.")
        except Exception:
            logger.debug("auto_finish_mesh: Taubin smoothing failed", exc_info=True)

    try:
        finished.rezero()
    except Exception:
        logger.debug("auto_finish_mesh: rezero failed", exc_info=True)

    try:
        _center_xy_and_ground_z(finished)
        actions.append("Aligned the base for stable printing.")
    except Exception:
        logger.debug("auto_finish_mesh: grounding failed", exc_info=True)

    if finished.is_empty or len(finished.faces) < 4:
        warnings.append("Mesh became too sparse during finishing; using convex hull fallback.")
        try:
            finished = mesh.convex_hull
            actions.append("Used convex hull fallback.")
        except Exception:
            logger.debug("auto_finish_mesh: convex hull fallback failed", exc_info=True)

    return finished, {
        "actions": actions,
        "warnings": warnings,
        "is_watertight": bool(finished.is_watertight),
        "vertices": int(len(finished.vertices)),
        "faces": int(len(finished.faces)),
    }
