from __future__ import annotations

import argparse
import copy
import gc
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import trimesh
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from trellis_runtime import (
    DEFAULT_TRELLIS_MODEL,
    downgrade_quality_mode,
    normalize_trellis_runtime_profile,
    prompt_to_seed,
    quality_mode_bake_steps,
    quality_mode_candidate_count,
    quality_mode_export_views,
    quality_mode_fill_hole_views,
    quality_mode_render_resolution_floor,
    quality_mode_scorer_enabled,
    quality_mode_simplify_ratio,
    quality_mode_texture_size,
)


def _module_exists(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _json_dump(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def _json_load(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        loaded = json.load(handle)
    if not isinstance(loaded, dict):
        raise RuntimeError(f"Expected JSON object in {path}")
    return loaded


def _relative_to_bundle(bundle_dir: Path, absolute_path: Path) -> str:
    return str(absolute_path.resolve().relative_to(bundle_dir.resolve())).replace("\\", "/")


def _select_attention_backend() -> str:
    if _module_exists("flash_attn"):
        return "flash_attn"
    if _module_exists("xformers"):
        return "xformers"
    return "flash_attn"


def _cuda_memory_snapshot(torch_module: Any = None) -> Dict[str, int]:
    if torch_module is None:
        return {"allocated": 0, "reserved": 0, "max_reserved": 0}
    try:
        if not bool(torch_module.cuda.is_available()):
            return {"allocated": 0, "reserved": 0, "max_reserved": 0}
        return {
            "allocated": int(torch_module.cuda.memory_allocated()),
            "reserved": int(torch_module.cuda.memory_reserved()),
            "max_reserved": int(torch_module.cuda.max_memory_reserved()),
        }
    except Exception:
        return {"allocated": 0, "reserved": 0, "max_reserved": 0}


def _cleanup_cuda(torch_module: Any = None) -> Dict[str, int]:
    snapshot = _cuda_memory_snapshot(torch_module)
    gc.collect()
    if torch_module is not None:
        try:
            if bool(torch_module.cuda.is_available()):
                torch_module.cuda.empty_cache()
                torch_module.cuda.ipc_collect()
        except Exception:
            pass
    return snapshot


def _to_numpy(value: Any) -> np.ndarray:
    if isinstance(value, np.ndarray):
        return value
    detach = getattr(value, "detach", None)
    if callable(detach):
        value = detach()
    cpu = getattr(value, "cpu", None)
    if callable(cpu):
        value = cpu()
    numpy_value = getattr(value, "numpy", None)
    if callable(numpy_value):
        return np.asarray(numpy_value())
    return np.asarray(value)


def _cpu_materialize(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.copy()
    if isinstance(value, dict):
        return {key: _cpu_materialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_cpu_materialize(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_cpu_materialize(item) for item in value)
    if isinstance(value, (str, bytes, int, float, bool, type(None))):
        return value
    if value.__class__.__module__.startswith("torch"):
        detached = value.detach() if callable(getattr(value, "detach", None)) else value
        cpu_value = detached.cpu() if callable(getattr(detached, "cpu", None)) else detached
        return cpu_value.clone() if callable(getattr(cpu_value, "clone", None)) else cpu_value
    if hasattr(value, "__dict__"):
        cloned = copy.copy(value)
        for key, item in vars(value).items():
            setattr(cloned, key, _cpu_materialize(item))
        return cloned
    return copy.deepcopy(value)


def _coerce_trimesh(mesh_like: Any) -> trimesh.Trimesh:
    if isinstance(mesh_like, trimesh.Scene):
        mesh_like = mesh_like.dump(concatenate=True)
    if isinstance(mesh_like, trimesh.Trimesh):
        return mesh_like.copy()
    vertices = getattr(mesh_like, "vertices", None)
    faces = getattr(mesh_like, "faces", None)
    if vertices is None or faces is None:
        raise RuntimeError("Unsupported mesh type returned by TRELLIS.")
    return trimesh.Trimesh(
        vertices=_to_numpy(vertices),
        faces=_to_numpy(faces),
        process=False,
    )


def _mesh_score(mesh: trimesh.Trimesh) -> Tuple[float, List[str]]:
    warnings: List[str] = []
    if mesh.is_empty or len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        return 0.0, ["empty_mesh"]
    score = 35.0
    if np.all(np.isfinite(mesh.bounds)):
        score += 10.0
    else:
        warnings.append("invalid_bounds")
    face_count = int(len(mesh.faces))
    if face_count >= 2000:
        score += 20.0
    elif face_count >= 800:
        score += 14.0
    else:
        warnings.append("low_face_count")
    if bool(mesh.is_watertight):
        score += 20.0
    else:
        warnings.append("non_watertight")
    try:
        extents = mesh.extents
        if np.all(np.isfinite(extents)) and float(np.max(extents)) > 1e-5:
            score += 10.0
        else:
            warnings.append("degenerate_extent")
    except Exception:
        warnings.append("extent_check_failed")
    return score, warnings


def _normalize_quality_mode(value: str) -> str:
    normalized = str(value or "balanced").strip().lower()
    if normalized in {"fast", "balanced", "detailed", "detailed_plus"}:
        return normalized
    return "balanced"


def _sampler_profile(quality_mode: str, runtime_profile: str = "12gb") -> Tuple[Dict[str, Any], Dict[str, Any]]:
    normalized = _normalize_quality_mode(quality_mode)
    profile = normalize_trellis_runtime_profile(runtime_profile)
    if profile == "4gb":
        if normalized == "fast":
            return ({"steps": 4, "cfg_strength": 5.5}, {"steps": 4, "cfg_strength": 5.0})
        if normalized == "balanced":
            return ({"steps": 6, "cfg_strength": 6.0}, {"steps": 6, "cfg_strength": 5.8})
        if normalized == "detailed":
            return ({"steps": 8, "cfg_strength": 6.6}, {"steps": 8, "cfg_strength": 6.3})
        return ({"steps": 10, "cfg_strength": 7.0}, {"steps": 10, "cfg_strength": 6.8})
    if profile == "8gb":
        if normalized == "fast":
            return ({"steps": 6, "cfg_strength": 6.0}, {"steps": 6, "cfg_strength": 5.7})
        if normalized == "balanced":
            return ({"steps": 8, "cfg_strength": 6.5}, {"steps": 8, "cfg_strength": 6.2})
        if normalized == "detailed":
            return ({"steps": 10, "cfg_strength": 7.0}, {"steps": 10, "cfg_strength": 6.8})
        return ({"steps": 12, "cfg_strength": 7.4}, {"steps": 12, "cfg_strength": 7.2})
    if normalized == "fast":
        return ({"steps": 8, "cfg_strength": 6.5}, {"steps": 8, "cfg_strength": 6.0})
    if normalized == "balanced":
        return ({"steps": 10, "cfg_strength": 7.0}, {"steps": 10, "cfg_strength": 7.0})
    if normalized == "detailed":
        return ({"steps": 14, "cfg_strength": 7.8}, {"steps": 14, "cfg_strength": 7.8})
    return ({"steps": 16, "cfg_strength": 8.2}, {"steps": 16, "cfg_strength": 8.2})


def _export_profile(quality_mode: str, runtime_profile: str = "12gb") -> Dict[str, Any]:
    normalized = _normalize_quality_mode(quality_mode)
    profile = normalize_trellis_runtime_profile(runtime_profile)
    texture_size = quality_mode_texture_size(normalized, profile)
    return {
        "quality_mode": normalized,
        "runtime_profile": profile,
        "texture_size": texture_size,
        "render_views": quality_mode_export_views(normalized, profile),
        "render_resolution": min(1024, max(quality_mode_render_resolution_floor(normalized, profile), texture_size)),
        "bake_steps": quality_mode_bake_steps(normalized, profile),
        "simplify": quality_mode_simplify_ratio(normalized, profile),
        "fill_hole_views": quality_mode_fill_hole_views(normalized, profile),
    }


def _phase1_progress(quality_mode: str, elapsed_seconds: float) -> Tuple[int, str]:
    normalized = _normalize_quality_mode(quality_mode)
    per_tick = {"fast": 10, "balanced": 8, "detailed": 6, "detailed_plus": 5}.get(normalized, 8)
    progress = min(60, 8 + int(elapsed_seconds // 12.0) * per_tick)
    if progress < 24:
        return progress, "Sampling geometry candidates."
    if progress < 40:
        return progress, "Scoring candidate meshes."
    return progress, "Finalizing the selected geometry candidate."


def _phase2_progress(elapsed_seconds: float) -> Tuple[int, str]:
    progress = min(94, 72 + int(elapsed_seconds // 12.0) * 6)
    if progress < 82:
        return progress, "Baking material observations."
    if progress < 90:
        return progress, "Optimizing texture atlas."
    return progress, "Writing textured GLB."


def _classify_worker_error(message: str) -> str:
    normalized = str(message or "").lower()
    if "out of memory" in normalized or "cuda oom" in normalized:
        return "oom"
    if "cudacachingallocator" in normalized or "allocator" in normalized:
        return "allocator"
    return "generic"


class JobCreateRequest(BaseModel):
    prompt: str
    quality_mode: str = "balanced"
    runtime_profile: str = "12gb"
    seed: Optional[int] = None
    target_size_mm: float = 200.0
    bundle_dir_linux: str


class _SigLIPScorer:
    def __init__(self) -> None:
        self._model = None
        self._processor = None
        self._torch = None
        self.error: Optional[str] = None
        try:
            import torch
            from transformers import AutoModel, AutoProcessor

            self._torch = torch
            self._processor = AutoProcessor.from_pretrained("google/siglip-base-patch16-224")
            self._model = AutoModel.from_pretrained("google/siglip-base-patch16-224").cpu()
            self._model.eval()
        except Exception as exc:
            self.error = str(exc)

    @property
    def available(self) -> bool:
        return self._model is not None and self._processor is not None and self._torch is not None

    def score(self, prompt: str, frames: List[Any]) -> float:
        if not self.available or not frames:
            return 0.0
        encoded = self._processor(text=[prompt], images=frames, padding="max_length", return_tensors="pt")
        with self._torch.inference_mode():
            outputs = self._model(**encoded)
        image_embeds = outputs.image_embeds
        text_embeds = outputs.text_embeds
        image_embeds = image_embeds / image_embeds.norm(dim=-1, keepdim=True).clamp_min(1e-6)
        text_embeds = text_embeds / text_embeds.norm(dim=-1, keepdim=True).clamp_min(1e-6)
        similarities = (image_embeds @ text_embeds.T).squeeze(-1)
        return float(similarities.mean().item())


def _render_candidate_frames(render_utils: Any, mesh_repr: Any) -> List[Any]:
    try:
        video = render_utils.render_video(mesh_repr)["normal"]
        if len(video) == 0:
            return []
        from PIL import Image

        indexes = np.linspace(0, len(video) - 1, num=min(4, len(video)), dtype=int)
        frames: List[Any] = []
        for index in indexes.tolist():
            frame = _to_numpy(video[index])
            if frame.dtype != np.uint8:
                frame = np.clip(frame * 255.0, 0, 255).astype(np.uint8)
            frames.append(Image.fromarray(frame))
        return frames
    except Exception:
        return []


def _write_worker_result(result_path: Path, payload: Dict[str, Any]) -> int:
    _json_dump(result_path, payload)
    return 0


def _serialize_mesh_state(mesh_repr: Any) -> Dict[str, Any]:
    return {
        "vertices": mesh_repr.vertices.detach().cpu(),
        "faces": mesh_repr.faces.detach().cpu(),
        "res": int(getattr(mesh_repr, "res", 64)),
    }


def _serialize_gaussian_state(gaussian: Any) -> Dict[str, Any]:
    return {
        "init_params": dict(getattr(gaussian, "init_params", {}) or {}),
        "active_sh_degree": int(getattr(gaussian, "active_sh_degree", 0) or 0),
        "_xyz": gaussian._xyz.detach().cpu() if getattr(gaussian, "_xyz", None) is not None else None,
        "_features_dc": gaussian._features_dc.detach().cpu() if getattr(gaussian, "_features_dc", None) is not None else None,
        "_features_rest": gaussian._features_rest.detach().cpu() if getattr(gaussian, "_features_rest", None) is not None else None,
        "_scaling": gaussian._scaling.detach().cpu() if getattr(gaussian, "_scaling", None) is not None else None,
        "_rotation": gaussian._rotation.detach().cpu() if getattr(gaussian, "_rotation", None) is not None else None,
        "_opacity": gaussian._opacity.detach().cpu() if getattr(gaussian, "_opacity", None) is not None else None,
    }


def _restore_mesh_state(mesh_state: Dict[str, Any]) -> Any:
    from trellis.representations.mesh.cube2mesh import MeshExtractResult

    return MeshExtractResult(
        mesh_state["vertices"].float(),
        mesh_state["faces"].long(),
        vertex_attrs=None,
        res=int(mesh_state.get("res", 64)),
    )


def _restore_gaussian_state(gaussian_state: Dict[str, Any], device: str) -> Any:
    import torch
    from trellis.representations.gaussian.gaussian_model import Gaussian

    init_params = dict(gaussian_state.get("init_params") or {})
    gaussian = Gaussian(device=device, **init_params)
    gaussian.active_sh_degree = int(gaussian_state.get("active_sh_degree") or gaussian.active_sh_degree)
    for field_name in ["_xyz", "_features_dc", "_features_rest", "_scaling", "_rotation", "_opacity"]:
        value = gaussian_state.get(field_name)
        setattr(gaussian, field_name, value.to(device) if isinstance(value, torch.Tensor) else value)
    return gaussian


def _run_inference_worker(payload_path: Path) -> int:
    torch_module = None
    try:
        payload = _json_load(payload_path)
        bundle_dir = Path(str(payload["bundle_dir"])).resolve()
        bundle_dir.mkdir(parents=True, exist_ok=True)
        quality_mode = _normalize_quality_mode(str(payload.get("quality_mode") or "balanced"))
        runtime_profile = normalize_trellis_runtime_profile(str(payload.get("runtime_profile") or "12gb"))
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise RuntimeError("prompt is required")

        os.environ.setdefault("SPCONV_ALGO", "native")
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        os.environ.setdefault("ATTN_BACKEND", _select_attention_backend())

        import torch
        from trellis.pipelines import TrellisTextTo3DPipeline
        from trellis.utils import render_utils

        torch_module = torch
        model_name = str(payload.get("model_name") or os.environ.get("SYNAPSES1_TRELLIS_MODEL") or DEFAULT_TRELLIS_MODEL).strip()
        pipeline = TrellisTextTo3DPipeline.from_pretrained(model_name)
        if torch.cuda.is_available():
            pipeline.cuda()
            # Flush allocator cache after model load to consolidate fragmented blocks
            torch.cuda.empty_cache()
            torch.cuda.synchronize()
            free_bytes, _ = torch.cuda.mem_get_info()
            if free_bytes < 768 * 1024 * 1024:  # 768 MB minimum headroom
                raise RuntimeError(
                    f"CUDA out of memory: {free_bytes // (1024 ** 2)} MB free after model load — "
                    "insufficient headroom for inference. Close other GPU applications and retry."
                )

        sampler_sparse, sampler_slat = _sampler_profile(quality_mode, runtime_profile)
        scorer = _SigLIPScorer() if quality_mode_scorer_enabled(quality_mode, runtime_profile) else None
        seed_base = int(payload.get("seed") if payload.get("seed") is not None else prompt_to_seed(prompt))
        candidate_count = quality_mode_candidate_count(quality_mode, runtime_profile)

        best_index = -1
        best_score = float("-inf")
        best_mesh: Optional[trimesh.Trimesh] = None
        best_mesh_repr = None
        best_gaussian = None
        best_warnings: List[str] = []
        candidate_scores: List[Dict[str, Any]] = []

        for candidate_index in range(candidate_count):
            seed = seed_base + candidate_index
            with torch.inference_mode():
                outputs = pipeline.run(
                    prompt,
                    seed=seed,
                    sparse_structure_sampler_params=dict(sampler_sparse),
                    slat_sampler_params=dict(sampler_slat),
                )

            mesh_repr = outputs["mesh"][0]
            gaussian = outputs["gaussian"][0]
            mesh = _coerce_trimesh(mesh_repr)
            mesh_score, warnings = _mesh_score(mesh)
            render_score = 0.0
            if scorer is not None and scorer.available:
                render_score = scorer.score(prompt, _render_candidate_frames(render_utils, mesh_repr))
            total_score = mesh_score + (render_score * 35.0)

            candidate_scores.append(
                {
                    "index": candidate_index,
                    "seed": seed,
                    "score": round(float(total_score), 3),
                    "mesh_score": round(float(mesh_score), 3),
                    "render_score": round(float(render_score), 3),
                    "warnings": warnings,
                }
            )

            if total_score > best_score:
                best_score = total_score
                best_index = candidate_index
                best_mesh = mesh
                best_mesh_repr = _serialize_mesh_state(mesh_repr)
                best_gaussian = _serialize_gaussian_state(gaussian)
                best_warnings = list(warnings)

            del outputs, mesh_repr, gaussian, mesh
            _cleanup_cuda(torch)

        if best_mesh is None or best_mesh_repr is None or best_gaussian is None:
            raise RuntimeError("No TRELLIS candidate produced a usable mesh.")

        raw_mesh_path = bundle_dir / "mesh_raw.ply"
        mesh_state_path = bundle_dir / "selected_mesh_cpu.pt"
        gaussian_state_path = bundle_dir / "selected_gaussian_cpu.pt"
        candidate_metadata_path = bundle_dir / "candidate_metadata.json"

        best_mesh.export(raw_mesh_path)
        torch.save(best_mesh_repr, mesh_state_path)
        torch.save(best_gaussian, gaussian_state_path)
        _json_dump(
            candidate_metadata_path,
            {
                "candidate_scores": candidate_scores,
                "selected_candidate_index": best_index,
                "selected_seed": seed_base + max(best_index, 0),
                "quality_mode": quality_mode,
                "runtime_profile": runtime_profile,
            },
        )

        result = {
            "ok": True,
            "actual_model": model_name,
            "attention_backend": os.environ.get("ATTN_BACKEND"),
            "device": "cuda" if torch.cuda.is_available() else "cpu",
            "cuda_available": bool(torch.cuda.is_available()),
            "warnings": best_warnings,
            "candidate_count": candidate_count,
            "candidate_scores": candidate_scores,
            "selected_candidate_index": best_index,
            "runtime_profile": runtime_profile,
            "artifacts": {
                "relative_raw_mesh_path": _relative_to_bundle(bundle_dir, raw_mesh_path),
                "relative_mesh_state_path": _relative_to_bundle(bundle_dir, mesh_state_path),
                "relative_gaussian_state_path": _relative_to_bundle(bundle_dir, gaussian_state_path),
                "relative_candidate_metadata_path": _relative_to_bundle(bundle_dir, candidate_metadata_path),
            },
            "memory": _cleanup_cuda(torch),
        }
        return _write_worker_result(Path(str(payload["result_path"])), result)
    except Exception as exc:
        fallback_payload = _json_load(payload_path)
        error_payload = {
            "ok": False,
            "error": str(exc),
            "error_type": _classify_worker_error(str(exc)),
            "traceback": traceback.format_exc(),
            "memory": _cleanup_cuda(torch_module),
        }
        return _write_worker_result(Path(str(fallback_payload["result_path"])), error_payload)


def _bake_texture_with_budget(
    postprocessing_utils: Any,
    *,
    vertices: np.ndarray,
    faces: np.ndarray,
    uvs: np.ndarray,
    observations: List[np.ndarray],
    masks: List[np.ndarray],
    extrinsics: List[np.ndarray],
    intrinsics: List[np.ndarray],
    texture_size: int,
    total_steps: int,
) -> np.ndarray:
    torch = postprocessing_utils.torch
    utils3d = postprocessing_utils.utils3d
    dr = postprocessing_utils.dr
    cv2 = postprocessing_utils.cv2

    vertices_t = torch.tensor(vertices).cuda()
    faces_t = torch.tensor(faces.astype(np.int32)).cuda()
    uvs_t = torch.tensor(uvs).cuda()
    observations_t = [torch.tensor(obs / 255.0).float().cuda() for obs in observations]
    masks_t = [torch.tensor(mask > 0).bool().cuda() for mask in masks]
    views = [utils3d.torch.extrinsics_to_view(torch.tensor(extr).cuda()) for extr in extrinsics]
    projections = [utils3d.torch.intrinsics_to_perspective(torch.tensor(intr).cuda(), 0.1, 10.0) for intr in intrinsics]
    rastctx = utils3d.torch.RastContext(backend="cuda")

    observations_t = [observation.flip(0) for observation in observations_t]
    masks_t = [mask.flip(0) for mask in masks_t]
    cached_uv = []
    cached_uv_dr = []
    for observation_t, view_t, projection_t in zip(observations_t, views, projections):
        with torch.no_grad():
            rast = utils3d.torch.rasterize_triangle_faces(
                rastctx,
                vertices_t[None],
                faces_t,
                observation_t.shape[1],
                observation_t.shape[0],
                uv=uvs_t[None],
                view=view_t,
                projection=projection_t,
            )
            cached_uv.append(rast["uv"].detach())
            cached_uv_dr.append(rast["uv_dr"].detach())

    texture = torch.nn.Parameter(torch.zeros((1, texture_size, texture_size, 3), dtype=torch.float32).cuda())
    optimizer = torch.optim.Adam([texture], betas=(0.5, 0.9), lr=1e-2)

    def _cosine_annealing(step: int, max_steps: int) -> float:
        return 1e-5 + 0.5 * (1e-2 - 1e-5) * (1 + np.cos(np.pi * step / max_steps))

    def _tv_loss(texture_value: Any) -> Any:
        return (
            torch.nn.functional.l1_loss(texture_value[:, :-1, :, :], texture_value[:, 1:, :, :])
            + torch.nn.functional.l1_loss(texture_value[:, :, :-1, :], texture_value[:, :, 1:, :])
        )

    total_steps = max(8, int(total_steps))
    total_views = len(views)
    for step in range(total_steps):
        optimizer.zero_grad()
        selected = np.random.randint(0, total_views)
        uv = cached_uv[selected]
        uv_dr = cached_uv_dr[selected]
        observation_t = observations_t[selected]
        mask_t = masks_t[selected]
        render = dr.texture(texture, uv, uv_dr)[0]
        loss = torch.nn.functional.l1_loss(render[mask_t], observation_t[mask_t]) + (0.01 * _tv_loss(texture))
        loss.backward()
        optimizer.step()
        optimizer.param_groups[0]["lr"] = _cosine_annealing(step, total_steps)

    texture_np = np.clip(texture[0].flip(0).detach().cpu().numpy() * 255, 0, 255).astype(np.uint8)
    mask_np = 1 - utils3d.torch.rasterize_triangle_faces(
        rastctx,
        (uvs_t * 2 - 1)[None],
        faces_t,
        texture_size,
        texture_size,
    )["mask"][0].detach().cpu().numpy().astype(np.uint8)
    return cv2.inpaint(texture_np, mask_np, 3, cv2.INPAINT_TELEA)


def _export_textured_glb(
    postprocessing_utils: Any,
    *,
    gaussian: Any,
    mesh_repr: Any,
    scene_path: Path,
    export_profile: Dict[str, Any],
) -> None:
    vertices = mesh_repr.vertices.cpu().numpy()
    faces = mesh_repr.faces.cpu().numpy()

    vertices, faces = postprocessing_utils.postprocess_mesh(
        vertices,
        faces,
        simplify=True,
        simplify_ratio=float(export_profile["simplify"]),
        fill_holes=True,
        fill_holes_max_hole_size=0.04,
        fill_holes_max_hole_nbe=int(250 * np.sqrt(max(1e-6, 1 - float(export_profile["simplify"])))),
        fill_holes_resolution=min(1024, int(export_profile["render_resolution"])),
        fill_holes_num_views=int(export_profile["fill_hole_views"]),
        debug=False,
        verbose=False,
    )
    vertices, faces, uvs = postprocessing_utils.parametrize_mesh(vertices, faces)

    observations, extrinsics, intrinsics = postprocessing_utils.render_multiview(
        gaussian,
        resolution=int(export_profile["render_resolution"]),
        nviews=int(export_profile["render_views"]),
    )
    masks = [np.any(observation > 0, axis=-1) for observation in observations]
    extrinsics = [extrinsics[index].cpu().numpy() for index in range(len(extrinsics))]
    intrinsics = [intrinsics[index].cpu().numpy() for index in range(len(intrinsics))]
    texture = _bake_texture_with_budget(
        postprocessing_utils,
        vertices=vertices,
        faces=faces,
        uvs=uvs,
        observations=observations,
        masks=masks,
        extrinsics=extrinsics,
        intrinsics=intrinsics,
        texture_size=int(export_profile["texture_size"]),
        total_steps=int(export_profile["bake_steps"]),
    )

    texture_image = postprocessing_utils.Image.fromarray(texture)
    vertices = vertices @ np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    material = trimesh.visual.material.PBRMaterial(
        roughnessFactor=1.0,
        baseColorTexture=texture_image,
        baseColorFactor=np.array([255, 255, 255, 255], dtype=np.uint8),
    )
    mesh = trimesh.Trimesh(vertices, faces, visual=trimesh.visual.TextureVisuals(uv=uvs, material=material))
    mesh.export(scene_path)


def _run_export_worker(payload_path: Path) -> int:
    torch_module = None
    try:
        payload = _json_load(payload_path)
        bundle_dir = Path(str(payload["bundle_dir"])).resolve()
        bundle_dir.mkdir(parents=True, exist_ok=True)

        os.environ.setdefault("SPCONV_ALGO", "native")
        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        os.environ.setdefault("ATTN_BACKEND", _select_attention_backend())

        import torch
        from trellis.utils import postprocessing_utils

        torch_module = torch
        mesh_state_path = bundle_dir / str(payload["relative_mesh_state_path"]).replace("/", os.sep)
        gaussian_state_path = bundle_dir / str(payload["relative_gaussian_state_path"]).replace("/", os.sep)
        if not mesh_state_path.is_file():
            raise FileNotFoundError(f"Serialized mesh state not found: {mesh_state_path}")
        if not gaussian_state_path.is_file():
            raise FileNotFoundError(f"Serialized gaussian state not found: {gaussian_state_path}")

        mesh_state = torch.load(mesh_state_path, map_location="cpu")
        gaussian_state = torch.load(gaussian_state_path, map_location="cpu")
        device = "cuda" if torch.cuda.is_available() else "cpu"
        mesh_repr = _restore_mesh_state(mesh_state)
        gaussian = _restore_gaussian_state(gaussian_state, device=device)
        export_profile = dict(payload.get("export_profile") or {})
        quality_mode = _normalize_quality_mode(str(payload.get("quality_mode") or "balanced"))
        runtime_profile = normalize_trellis_runtime_profile(str(payload.get("runtime_profile") or export_profile.get("runtime_profile") or "12gb"))
        export_profile.setdefault("runtime_profile", runtime_profile)
        export_profile.setdefault("texture_size", quality_mode_texture_size(quality_mode, runtime_profile))
        export_profile.setdefault("render_views", quality_mode_export_views(quality_mode, runtime_profile))
        export_profile.setdefault(
            "render_resolution",
            min(1024, max(quality_mode_render_resolution_floor(quality_mode, runtime_profile), int(export_profile["texture_size"]))),
        )
        export_profile.setdefault("bake_steps", quality_mode_bake_steps(quality_mode, runtime_profile))
        export_profile.setdefault("simplify", quality_mode_simplify_ratio(quality_mode, runtime_profile))
        export_profile.setdefault("fill_hole_views", quality_mode_fill_hole_views(quality_mode, runtime_profile))

        scene_path = bundle_dir / "scene.glb"
        _export_textured_glb(
            postprocessing_utils,
            gaussian=gaussian,
            mesh_repr=mesh_repr,
            scene_path=scene_path,
            export_profile=export_profile,
        )

        result = {
            "ok": True,
            "warnings": [],
            "export_mode": "textured_glb",
            "artifacts": {
                "relative_scene_path": _relative_to_bundle(bundle_dir, scene_path),
            },
            "memory": _cleanup_cuda(torch),
        }
        return _write_worker_result(Path(str(payload["result_path"])), result)
    except Exception as exc:
        fallback_payload = _json_load(payload_path)
        error_payload = {
            "ok": False,
            "error": str(exc),
            "error_type": _classify_worker_error(str(exc)),
            "traceback": traceback.format_exc(),
            "memory": _cleanup_cuda(torch_module),
        }
        return _write_worker_result(Path(str(fallback_payload["result_path"])), error_payload)


class _CancelledJob(RuntimeError):
    pass


def _terminate_process(process: subprocess.Popen[str], *, grace_seconds: float = 1.5) -> None:
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except Exception:
        return
    deadline = time.monotonic() + max(0.1, grace_seconds)
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if process.poll() is None:
        try:
            process.kill()
        except Exception:
            pass


class _SidecarController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._queue: List[str] = []
        self._active_job_id: Optional[str] = None
        self._active_process: Optional[Dict[str, Any]] = None
        self._restart_count = 0
        self._last_restart_reason: Optional[str] = None
        self._last_actual_model: Optional[str] = None
        self._last_memory_reserved = 0
        self._env_error: Optional[str] = None
        self._cuda_available = False
        self._device = "unknown"
        self._attention_backend = _select_attention_backend()
        self._worker_mode = "split"
        self._gpu_profile = os.environ.get("SYNAPSES1_TRELLIS_GPU_PROFILE", "nvidia_12gb_split")
        self._inference_state: Dict[str, Any] = {"state": "idle", "pid": None, "last_job_id": None, "jobs_processed": 0}
        self._export_state: Dict[str, Any] = {"state": "idle", "pid": None, "last_job_id": None}
        self._probe_environment()

    def _probe_environment(self) -> None:
        try:
            import torch

            self._cuda_available = bool(torch.cuda.is_available())
            self._device = "cuda" if self._cuda_available else "cpu"
            if not _module_exists("trellis"):
                self._env_error = "trellis package not available"
            else:
                self._env_error = None
        except Exception as exc:
            self._env_error = str(exc)

    def health(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "available": self._env_error is None,
                "runtime": (os.environ.get("SYNAPSES1_TRELLIS_RUNTIME") or "trellis_wsl").strip(),
                "service_url": os.environ.get("SYNAPSES1_TRELLIS_URL"),
                "model": (os.environ.get("SYNAPSES1_TRELLIS_MODEL") or DEFAULT_TRELLIS_MODEL).strip(),
                "actual_model": self._last_actual_model or (os.environ.get("SYNAPSES1_TRELLIS_MODEL") or DEFAULT_TRELLIS_MODEL).strip(),
                "device": self._device,
                "cuda_available": self._cuda_available,
                "attention_backend": self._attention_backend,
                "preloaded": False,
                "controller_up": True,
                "worker_mode": self._worker_mode,
                "trellis_busy": self._active_job_id is not None,
                "queue_depth": len(self._queue),
                "restart_count": self._restart_count,
                "last_restart_reason": self._last_restart_reason,
                "gpu_profile": self._gpu_profile,
                "memory_reserved": self._last_memory_reserved,
                "inference_worker_state": copy.deepcopy(self._inference_state),
                "export_worker_state": copy.deepcopy(self._export_state),
                "error": self._env_error,
            }

    def _serialize_job(self, job: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "ok": str(job.get("status") or "").lower() not in {"error", "cancelled"},
            "job_id": job["job_id"],
            "status": job["status"],
            "phase": job["phase"],
            "progress": int(job["progress"]),
            "message": job["message"],
            "error": job.get("error"),
            "created_at": job["created_at"],
            "started_at": job.get("started_at"),
            "finished_at": job.get("finished_at"),
            "artifacts": copy.deepcopy(job.get("artifacts") or {}),
            "meta": copy.deepcopy(job.get("meta") or {}),
        }

    def get_job(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            return self._serialize_job(job)

    def create_job(self, request: JobCreateRequest) -> Dict[str, Any]:
        bundle_dir = Path(request.bundle_dir_linux).resolve()
        bundle_dir.mkdir(parents=True, exist_ok=True)
        runtime_profile = normalize_trellis_runtime_profile(request.runtime_profile)
        job = {
            "job_id": f"trellis_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}",
            "status": "queued",
            "phase": "queued",
            "progress": 0,
            "message": "TRELLIS job queued.",
            "error": None,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "request": {
                "prompt": request.prompt.strip(),
                "quality_mode": _normalize_quality_mode(request.quality_mode),
                "runtime_profile": runtime_profile,
                "seed": int(request.seed if request.seed is not None else prompt_to_seed(request.prompt)),
                "target_size_mm": float(request.target_size_mm),
                "bundle_dir": str(bundle_dir),
            },
            "artifacts": {},
            "meta": {
                "runtime": (os.environ.get("SYNAPSES1_TRELLIS_RUNTIME") or "trellis_wsl").strip(),
                "gpu_profile": self._gpu_profile,
                "quality_mode": _normalize_quality_mode(request.quality_mode),
                "runtime_profile": runtime_profile,
                "worker_restarted": False,
                "retry_reason": None,
                "phase": "queued",
            },
            "cancel_requested": False,
        }
        with self._lock:
            self._jobs[job["job_id"]] = job
            self._queue.append(job["job_id"])
            self._schedule_next_locked()
            return self._serialize_job(job)

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job["status"] in {"completed", "error", "cancelled"}:
                return self._serialize_job(job)

            job["cancel_requested"] = True
            if job_id in self._queue and self._active_job_id != job_id:
                self._queue = [queued_id for queued_id in self._queue if queued_id != job_id]
                job["status"] = "cancelled"
                job["phase"] = "cancelled"
                job["message"] = "TRELLIS job cancelled."
                job["finished_at"] = time.time()
                return self._serialize_job(job)

            job["status"] = "running"
            job["phase"] = "cancelling"
            job["message"] = "Cancellation requested."
            active_process = self._active_process

        if active_process is not None and active_process.get("job_id") == job_id:
            process = active_process.get("process")
            if process is not None and process.poll() is None:
                _terminate_process(process)

        with self._lock:
            return self._serialize_job(self._jobs[job_id])

    def _schedule_next_locked(self) -> None:
        if self._active_job_id is not None:
            return
        next_job_id = None
        while self._queue:
            candidate = self._queue.pop(0)
            job = self._jobs.get(candidate)
            if job is None or job.get("cancel_requested"):
                continue
            next_job_id = candidate
            break
        if next_job_id is None:
            return
        self._active_job_id = next_job_id
        threading.Thread(target=self._run_job, args=(next_job_id,), name=f"trellis-job-{next_job_id}", daemon=True).start()

    def _set_job_state(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        phase: Optional[str] = None,
        progress: Optional[int] = None,
        message: Optional[str] = None,
        error: Optional[str] = None,
        artifacts: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if status is not None:
                job["status"] = status
            if phase is not None:
                job["phase"] = phase
                job["meta"]["phase"] = phase
            if progress is not None:
                job["progress"] = max(0, min(int(progress), 100))
            if message is not None:
                job["message"] = message
            if error is not None:
                job["error"] = error
            if artifacts:
                job["artifacts"].update(copy.deepcopy(artifacts))
            if meta:
                job["meta"].update(copy.deepcopy(meta))

    def _finish_job(self, job_id: str, *, status: str, message: str, error: Optional[str] = None) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job["status"] = status
            job["phase"] = "final" if status == "completed" else status
            job["meta"]["phase"] = job["phase"]
            job["progress"] = 100 if status == "completed" else job["progress"]
            job["message"] = message
            job["error"] = error
            job["finished_at"] = time.time()

    def _prepare_worker_files(self, bundle_dir: Path, job_id: str, worker_kind: str) -> Tuple[Path, Path]:
        state_dir = bundle_dir / ".trellis_controller" / job_id
        state_dir.mkdir(parents=True, exist_ok=True)
        return state_dir / f"{worker_kind}_payload.json", state_dir / f"{worker_kind}_result.json"

    def _run_worker_process(
        self,
        *,
        job_id: str,
        worker_kind: str,
        payload: Dict[str, Any],
        quality_mode: str,
    ) -> Dict[str, Any]:
        bundle_dir = Path(str(payload["bundle_dir"])).resolve()
        payload_path, result_path = self._prepare_worker_files(bundle_dir, job_id, worker_kind)
        worker_payload = dict(payload)
        worker_payload["result_path"] = str(result_path)
        _json_dump(payload_path, worker_payload)

        command = [sys.executable, str(Path(__file__).resolve()), f"worker-{worker_kind}", str(payload_path)]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        started_at = time.monotonic()
        with self._lock:
            self._active_process = {
                "job_id": job_id,
                "kind": worker_kind,
                "process": process,
                "started_at": started_at,
                "quality_mode": quality_mode,
            }
            if worker_kind == "inference":
                self._inference_state.update({"state": "running", "pid": process.pid, "last_job_id": job_id})
            else:
                self._export_state.update({"state": "running", "pid": process.pid, "last_job_id": job_id})

        last_progress = -1
        while True:
            if process.poll() is not None:
                break

            with self._lock:
                job = self._jobs[job_id]
                cancel_requested = bool(job.get("cancel_requested"))

            if cancel_requested:
                _terminate_process(process)
                with self._lock:
                    self._active_process = None
                    if worker_kind == "inference":
                        self._inference_state.update({"state": "idle", "pid": None})
                    else:
                        self._export_state.update({"state": "idle", "pid": None})
                raise _CancelledJob("TRELLIS job cancelled.")

            elapsed_seconds = time.monotonic() - started_at
            if worker_kind == "inference":
                progress, message = _phase1_progress(quality_mode, elapsed_seconds)
                phase = "generating"
            else:
                progress, message = _phase2_progress(elapsed_seconds)
                phase = "texturing"
            if progress > last_progress:
                self._set_job_state(job_id, status="running", phase=phase, progress=progress, message=message)
                last_progress = progress
            time.sleep(1.0)

        stdout, stderr = process.communicate(timeout=5.0)
        if not result_path.is_file():
            raise RuntimeError((stderr or stdout or f"{worker_kind} worker exited without a result file").strip())
        result = _json_load(result_path)
        if stderr and not result.get("traceback"):
            result["stderr"] = stderr

        with self._lock:
            self._active_process = None
            if worker_kind == "inference":
                self._inference_state.update({"state": "idle", "pid": None, "jobs_processed": int(self._inference_state.get("jobs_processed") or 0) + 1})
            else:
                self._export_state.update({"state": "idle", "pid": None})
            self._last_memory_reserved = int(((result.get("memory") or {}).get("reserved")) or 0)

        if not bool(result.get("ok")):
            result.setdefault("error", (stderr or stdout or "Worker failed").strip())
            result.setdefault("error_type", _classify_worker_error(str(result.get("error") or "")))
        return result

    def _record_restart(self, reason: str) -> None:
        with self._lock:
            self._restart_count += 1
            self._last_restart_reason = reason

    def _run_job(self, job_id: str) -> None:
        try:
            with self._lock:
                job = self._jobs[job_id]
                request = dict(job["request"])
                job["status"] = "running"
                job["phase"] = "starting"
                job["progress"] = 6
                job["message"] = "Preparing TRELLIS split workers."
                job["started_at"] = time.time()
                job["meta"]["phase"] = "starting"

            prompt = str(request["prompt"])
            quality_mode = _normalize_quality_mode(str(request["quality_mode"]))
            runtime_profile = normalize_trellis_runtime_profile(str(request.get("runtime_profile") or "12gb"))
            bundle_dir = Path(str(request["bundle_dir"])).resolve()
            inference_quality = quality_mode
            worker_restarted = False
            retry_reason: Optional[str] = None

            while True:
                inference_result = self._run_worker_process(
                    job_id=job_id,
                    worker_kind="inference",
                    payload={
                        "prompt": prompt,
                        "quality_mode": inference_quality,
                        "runtime_profile": runtime_profile,
                        "seed": int(request["seed"]),
                        "bundle_dir": str(bundle_dir),
                        "model_name": (os.environ.get("SYNAPSES1_TRELLIS_MODEL") or DEFAULT_TRELLIS_MODEL).strip(),
                    },
                    quality_mode=inference_quality,
                )
                if bool(inference_result.get("ok")):
                    break

                error_type = str(inference_result.get("error_type") or "generic")
                if error_type in {"oom", "allocator"}:
                    downgraded = downgrade_quality_mode(inference_quality)
                    if downgraded:
                        # Step 1: downgrade quality mode (fewer sampler steps)
                        worker_restarted = True
                        retry_reason = f"phase1_{error_type}"
                        self._record_restart(retry_reason)
                        inference_quality = downgraded
                        self._set_job_state(
                            job_id,
                            status="running",
                            phase="starting",
                            progress=8,
                            message=f"Inference worker restarted after {error_type}; retrying in {inference_quality} mode.",
                            meta={
                                "worker_restarted": True,
                                "retry_reason": retry_reason,
                                "quality_mode": inference_quality,
                                "runtime_profile": runtime_profile,
                            },
                        )
                        continue
                    # Step 2: quality bottomed out — downgrade runtime profile for lighter sampler budget
                    downgraded_profile = "8gb" if runtime_profile == "12gb" else ("4gb" if runtime_profile == "8gb" else None)
                    if downgraded_profile:
                        worker_restarted = True
                        retry_reason = f"phase1_{error_type}_profile_downgrade"
                        self._record_restart(retry_reason)
                        runtime_profile = downgraded_profile
                        inference_quality = "fast"
                        self._set_job_state(
                            job_id,
                            status="running",
                            phase="starting",
                            progress=8,
                            message=f"Inference worker restarted after {error_type}; retrying with {runtime_profile} profile.",
                            meta={
                                "worker_restarted": True,
                                "retry_reason": retry_reason,
                                "quality_mode": inference_quality,
                                "runtime_profile": runtime_profile,
                            },
                        )
                        continue
                raise RuntimeError(str(inference_result.get("error") or "TRELLIS inference worker failed."))

            self._last_actual_model = str(inference_result.get("actual_model") or self._last_actual_model or DEFAULT_TRELLIS_MODEL)
            self._set_job_state(
                job_id,
                status="running",
                phase="geometry_ready",
                progress=66,
                message="Geometry ready; preparing printable artifacts while texturing continues.",
                artifacts=dict(inference_result.get("artifacts") or {}),
                meta={
                    "actual_model": inference_result.get("actual_model"),
                    "attention_backend": inference_result.get("attention_backend"),
                    "candidate_count": inference_result.get("candidate_count"),
                    "candidate_scores": inference_result.get("candidate_scores") or [],
                    "selected_candidate_index": inference_result.get("selected_candidate_index"),
                    "warnings": list(inference_result.get("warnings") or []),
                    "worker_restarted": worker_restarted,
                    "retry_reason": retry_reason,
                    "quality_mode": inference_quality,
                    "runtime_profile": inference_result.get("runtime_profile") or runtime_profile,
                },
            )

            export_profile = _export_profile(inference_quality, runtime_profile)
            export_retry_done = False
            export_result: Optional[Dict[str, Any]] = None
            while True:
                export_result = self._run_worker_process(
                    job_id=job_id,
                    worker_kind="export",
                    payload={
                        "bundle_dir": str(bundle_dir),
                        "quality_mode": inference_quality,
                        "runtime_profile": runtime_profile,
                        "relative_mesh_state_path": str((inference_result.get("artifacts") or {}).get("relative_mesh_state_path") or ""),
                        "relative_gaussian_state_path": str((inference_result.get("artifacts") or {}).get("relative_gaussian_state_path") or ""),
                        "export_profile": export_profile,
                    },
                    quality_mode=inference_quality,
                )
                if bool(export_result.get("ok")):
                    break

                error_type = str(export_result.get("error_type") or "generic")
                if not export_retry_done and error_type in {"oom", "allocator"}:
                    export_retry_done = True
                    worker_restarted = True
                    retry_reason = f"phase2_{error_type}"
                    self._record_restart(retry_reason)
                    export_profile = dict(export_profile)
                    export_profile["texture_size"] = max(
                        quality_mode_texture_size("fast", runtime_profile),
                        int(export_profile["texture_size"]) // 2,
                    )
                    export_profile["render_views"] = max(
                        quality_mode_export_views("fast", runtime_profile),
                        int(export_profile["render_views"]) // 2,
                    )
                    export_profile["bake_steps"] = max(
                        quality_mode_bake_steps("fast", runtime_profile),
                        int(export_profile["bake_steps"]) // 2,
                    )
                    export_profile["render_resolution"] = min(
                        1024,
                        max(quality_mode_render_resolution_floor(inference_quality, runtime_profile), int(export_profile["texture_size"])),
                    )
                    self._set_job_state(
                        job_id,
                        status="running",
                        phase="texturing",
                        progress=74,
                        message="Export worker restarted after CUDA pressure; retrying with reduced texture budget.",
                        meta={"worker_restarted": True, "retry_reason": retry_reason, "runtime_profile": runtime_profile},
                    )
                    continue

                warnings = list(dict.fromkeys(list((inference_result.get("warnings") or [])) + [f"textured_glb_unavailable:{export_result.get('error')}"]))
                self._set_job_state(
                    job_id,
                    status="completed",
                    phase="geometry_ready",
                    progress=100,
                    message="Geometry completed; textured GLB export failed, returning partial artifacts.",
                    meta={
                        "warnings": warnings,
                        "worker_restarted": worker_restarted,
                        "retry_reason": retry_reason,
                        "runtime_profile": runtime_profile,
                    },
                )
                self._finish_job(
                    job_id,
                    status="completed",
                    message="Geometry completed; textured GLB export failed, returning partial artifacts.",
                )
                return

            self._set_job_state(
                job_id,
                status="completed",
                phase="final",
                progress=100,
                message="TRELLIS textured GLB generation completed.",
                artifacts=dict(export_result.get("artifacts") or {}),
                meta={
                    "warnings": list(dict.fromkeys(list((inference_result.get("warnings") or [])) + list((export_result.get("warnings") or [])))),
                    "worker_restarted": worker_restarted,
                    "retry_reason": retry_reason,
                    "runtime_profile": runtime_profile,
                },
            )
            self._finish_job(job_id, status="completed", message="TRELLIS textured GLB generation completed.")
        except _CancelledJob:
            self._finish_job(job_id, status="cancelled", message="TRELLIS job cancelled.")
        except Exception as exc:
            self._finish_job(job_id, status="error", message=str(exc), error=str(exc))
        finally:
            with self._lock:
                if self._active_job_id == job_id:
                    self._active_job_id = None
                    self._active_process = None
                self._schedule_next_locked()


def _worker_main(mode: str, payload_path: str) -> int:
    payload = Path(payload_path).resolve()
    if mode == "worker-inference":
        return _run_inference_worker(payload)
    if mode == "worker-export":
        return _run_export_worker(payload)
    raise RuntimeError(f"Unknown worker mode: {mode}")


app = FastAPI(title="SynapseS1 TRELLIS Sidecar", version="2.0.0")
STATE = _SidecarController()


@app.get("/health")
def health() -> Dict[str, Any]:
    return STATE.health()


@app.post("/jobs")
def create_job(request: JobCreateRequest) -> Dict[str, Any]:
    try:
        return STATE.create_job(request)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    try:
        return STATE.get_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown job_id: {job_id}") from exc


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> Dict[str, Any]:
    try:
        return STATE.cancel_job(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown job_id: {job_id}") from exc


@app.post("/generate")
def generate_legacy(request: JobCreateRequest) -> Dict[str, Any]:
    created = STATE.create_job(request)
    job_id = str(created["job_id"])
    started_at = time.monotonic()
    while True:
        payload = STATE.get_job(job_id)
        if str(payload.get("status") or "").lower() not in {"queued", "running"}:
            return payload
        if (time.monotonic() - started_at) >= 900.0:
            raise HTTPException(status_code=504, detail=f"TRELLIS job {job_id} timed out.")
        time.sleep(1.0)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SynapseS1 TRELLIS sidecar controller")
    parser.add_argument("mode", nargs="?", default="serve")
    parser.add_argument("payload_path", nargs="?")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    if str(args.mode).startswith("worker-"):
        sys.exit(_worker_main(str(args.mode), str(args.payload_path)))

    host = os.environ.get("SYNAPSES1_TRELLIS_HOST") or "127.0.0.1"
    port = int(os.environ.get("SYNAPSES1_TRELLIS_PORT") or "8567")
    uvicorn.run(app, host=host, port=port, log_level="info")
