from __future__ import annotations

import asyncio
import os
import signal
import time
import traceback
from collections import deque
from contextlib import asynccontextmanager
from threading import Condition, Event, Thread
from typing import Any, Dict, List, Optional

import uvicorn

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend_artifacts import ArtifactRecord, ArtifactStore, build_operation_paths
from backend_exceptions import GenerationCancelledError
from backend_jobs import FINAL_JOB_STATUSES, GenerationJob, GenerationJobStore
from mesh_sanitizer import auto_finish_mesh
from mesh_sanitizer import repair_manifold_mesh
from backend_config import (
    MODELS_DIR,
    OUTPUT_DIR,
    VERSION,
    ArtifactRefPayload,
    GeneratePayload,
    build_output_url,
    cleanup_old_outputs,
    get_public_base_url,
    logger,
    normalize_artifact_ref,
    normalize_payload_guide,
    normalize_relative_path,
    resolve_target_size_mm,
    safe_relative_to,
)
from backend_services import EngineService, HardwareService
from trellis_runtime import query_trellis_sidecar_status


def build_artifact_rows(
    request: Optional[Request],
    generation_id: str,
    part_records: List[ArtifactRecord],
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for record in part_records:
        metadata = record.metadata or {}
        rows.append(
            {
                "artifact_id": record.artifact_id,
                "generation_id": generation_id,
                "id": metadata.get("id"),
                "name": metadata.get("name"),
                "role": metadata.get("role"),
                "backend": metadata.get("backend"),
                "stl_url": build_output_url(record.relative_stl_path, request) if record.relative_stl_path else None,
                "preview_mesh_url": build_output_url(record.relative_ply_path, request) if record.relative_ply_path else None,
                "transform": metadata.get("transform"),
                "warnings": metadata.get("warnings", []),
                "repair_actions": metadata.get("repair_actions", []),
                "dimensions_mm": metadata.get("dimensions_mm"),
                "color": metadata.get("color"),
                "print_orientation_hint": metadata.get("print_orientation_hint"),
                "clearance_mm": metadata.get("clearance_mm"),
            }
        )
    return rows


def build_generation_response(
    request: Optional[Request],
    result: Any,
    artifact_store: ArtifactStore,
    output_dir: str,
    model_id: str,
    duration: Optional[float] = None,
) -> Dict[str, Any]:
    duration = float(duration if duration is not None else getattr(result, "seconds", 0.0))
    has_files = bool(result.output_scene or result.output_ply or result.output_stl)
    placeholder = bool(result.meta.get("placeholder"))
    warnings = list(result.meta.get("warnings") or [])
    primary_warning = result.meta.get("warning")
    if primary_warning and primary_warning not in warnings:
        warnings.insert(0, primary_warning)

    if result.ok:
        status_label = "success"
        _has_print_warning = any(
            ("watertight" in w.lower() or "non_watertight" in w.lower() or "manifold" in w.lower())
            for w in warnings
        )
        message = (
            "Artifacts generated (mesh not fully watertight — may need repair before printing)."
            if _has_print_warning
            else "Artifacts generated successfully."
        )
    elif has_files:
        status_label = "partial"
        message = "Generation partially succeeded."
    else:
        status_label = "error"
        message = result.meta.get("hint") or result.meta.get("error") or "Generation failed."

    data = None
    generation_id = None
    preview_artifact_id = None
    if has_files:
        generation_record, preview_record, part_records = artifact_store.register_generation(result)
        generation_id = generation_record.generation_id
        preview_artifact_id = preview_record.artifact_id

        scene_relative = normalize_relative_path(
            result.meta.get("scene_relative_path")
            or (safe_relative_to(result.output_scene, output_dir) if result.output_scene else "")
        )
        manifest_relative = normalize_relative_path(
            result.meta.get("manifest_relative_path")
            or (safe_relative_to(result.output_manifest, output_dir) if result.output_manifest else "")
        )
        zip_relative = normalize_relative_path(
            result.meta.get("zip_relative_path")
            or (safe_relative_to(result.output_zip, output_dir) if result.output_zip else "")
        )

        data = {
            "generation_id": generation_id,
            "default_artifact_id": preview_artifact_id,
            "file_url": build_output_url(scene_relative, request)
            if scene_relative
            else (build_output_url(preview_record.relative_ply_path, request) if preview_record.relative_ply_path else None),
            "preview_ply_url": build_output_url(preview_record.relative_ply_path, request) if preview_record.relative_ply_path else None,
            "format": "glb" if scene_relative else "ply",
            "stl_url": build_output_url(preview_record.relative_stl_path, request) if preview_record.relative_stl_path else None,
            "stl_units": "mm",
            "scene_url": build_output_url(scene_relative, request) if scene_relative else None,
            "download_url": build_output_url(zip_relative, request) if zip_relative else None,
            "manifest_url": build_output_url(manifest_relative, request) if manifest_relative else None,
            "parts": build_artifact_rows(request, generation_id, part_records),
            "duration": duration,
            "model_id": model_id,
            "engine_used": result.meta.get("backend", model_id),
            "target_size_mm": resolve_target_size_mm(),
        }

    logger.info(
        "Generation response prepared | ok=%s | has_files=%s | status=%s",
        result.ok,
        has_files,
        status_label,
    )

    return {
        "ok": result.ok,
        "status": status_label,
        "message": message,
        "error": None if result.ok else result.meta.get("error") or message,
        "warnings": warnings,
        "data": data,
        "meta": {
            **result.meta,
            "backend": result.meta.get("backend", model_id),
            "pipeline": result.meta.get("pipeline", "unknown"),
            "runtime": result.meta.get("runtime"),
            "actual_model": result.meta.get("actual_model"),
            "placeholder": placeholder,
            "duration": duration,
            "generation_id": generation_id,
            "default_artifact_id": preview_artifact_id,
        },
    }


def mesh_dimensions_from_bounds(bounds: Any) -> Dict[str, float]:
    size = bounds[1] - bounds[0]
    return {
        "x": float(size[0]),
        "y": float(size[1]),
        "z": float(size[2]),
    }


def create_app(
    engine_service: Optional[EngineService] = None,
    hardware_service: Optional[HardwareService] = None,
    artifact_store: Optional[ArtifactStore] = None,
    output_dir: Optional[str] = None,
    models_dir: Optional[str] = None,
    trellis_status_provider=query_trellis_sidecar_status,
) -> FastAPI:
    hardware_service = hardware_service or HardwareService()
    output_dir = output_dir or getattr(engine_service, "output_dir", OUTPUT_DIR)
    models_dir = models_dir or getattr(engine_service, "models_dir", MODELS_DIR)
    engine_service = engine_service or EngineService(
        output_dir=output_dir,
        models_dir=models_dir,
        hardware_service=hardware_service,
    )
    artifact_store = artifact_store or ArtifactStore(output_dir=output_dir)
    job_store = GenerationJobStore()
    job_queue: deque[str] = deque()
    queue_condition = Condition()
    worker_stop_event = Event()
    maintenance_stop_event = Event()

    os.makedirs(output_dir, exist_ok=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        logger.info("SynapseS1 Backend online | Output: %s", output_dir)
        cleanup_old_outputs(output_dir)
        rehydrated_count = artifact_store.rehydrate_from_disk()
        if rehydrated_count:
            logger.info("Rehydrated %s generation bundle(s) from %s", rehydrated_count, output_dir)
        prime_hardware = getattr(hardware_service, "prime_hardware_async", None)
        if callable(prime_hardware):
            prime_hardware()

        # Eagerly initialize the engine in a background thread so that
        # /status reflects "ready" as soon as startup completes, rather than
        # staying "uninitialized" until the first generate request arrives.
        def _eager_engine_init() -> None:
            try:
                engine_service.ensure_engine()
                logger.info("Engine pre-initialized at startup (state=%s)", engine_service.state)
            except Exception as exc:
                logger.warning("Eager engine init failed (will retry on first request): %s", exc)

        Thread(target=_eager_engine_init, name="synapses1-engine-preinit", daemon=True).start()

        def maintenance_loop() -> None:
            while not maintenance_stop_event.wait(900):
                cleanup_old_outputs(output_dir)

        def worker_loop() -> None:
            while not worker_stop_event.is_set():
                with queue_condition:
                    while not job_queue and not worker_stop_event.is_set():
                        queue_condition.wait(timeout=0.5)
                    if worker_stop_event.is_set():
                        return
                    job_id = job_queue.popleft()

                try:
                    queued_job = job_store.get(job_id)
                except KeyError:
                    continue

                if queued_job.status == "cancelled" or queued_job.cancel_requested:
                    job_store.cancel(job_id)
                    continue

                generation_request = queued_job.request_payload
                started_at = time.time()

                def progress_callback(
                    progress: int,
                    stage: str,
                    message: str,
                    detail: Optional[Dict[str, Any]] = None,
                ) -> None:
                    if job_store.is_cancel_requested(job_id):
                        raise GenerationCancelledError("Generation cancelled by user.")
                    job_store.mark_running(job_id, progress=progress, stage=stage, message=message, detail=detail)

                def partial_result_callback(partial_result: Any) -> None:
                    if job_store.is_cancel_requested(job_id):
                        raise GenerationCancelledError("Generation cancelled by user.")
                    response_payload = build_generation_response(
                        request=None,
                        result=partial_result,
                        artifact_store=artifact_store,
                        output_dir=output_dir,
                        model_id=generation_request["model_id"],
                        duration=time.time() - started_at,
                    )
                    job_store.update_response(
                        job_id,
                        response_payload=response_payload,
                        result=partial_result,
                    )
                    job_store.mark_running(
                        job_id,
                        progress=max(66, int(job_store.get(job_id).progress)),
                        stage="geometry_ready",
                        message="Geometry ready; texturing continues in background.",
                    )

                def cancel_requested_callback() -> bool:
                    return job_store.is_cancel_requested(job_id)

                try:
                    job_store.mark_running(job_id, progress=2, stage="starting", message="Generation started.")
                    result = execute_generation(
                        generation_request,
                        progress_callback=progress_callback,
                        partial_result_callback=partial_result_callback,
                        cancel_requested_callback=cancel_requested_callback,
                    )
                    duration_seconds = time.time() - started_at
                    if job_store.is_cancel_requested(job_id):
                        job_store.cancel(job_id, duration_seconds=duration_seconds)
                        continue

                    # Geometry + textures are done; host is now packaging artifacts.
                    # Mark this immediately so the frontend stops showing progress=100/running.
                    job_store.mark_running(
                        job_id,
                        progress=100,
                        stage="packaging",
                        message="Packaging artifacts…",
                    )

                    response_payload = build_generation_response(
                        request=None,
                        result=result,
                        artifact_store=artifact_store,
                        output_dir=output_dir,
                        model_id=generation_request["model_id"],
                        duration=duration_seconds,
                    )
                    has_files = bool(result.output_scene or result.output_ply or result.output_stl)
                    if result.ok or has_files:
                        job_store.complete(
                            job_id,
                            result=result,
                            response_payload=response_payload,
                            duration_seconds=duration_seconds,
                        )
                    else:
                        job_store.fail(
                            job_id,
                            result.meta.get("error") or result.meta.get("hint") or "Generation failed.",
                            result=result,
                            response_payload=response_payload,
                            duration_seconds=duration_seconds,
                        )
                except GenerationCancelledError:
                    job_store.cancel(job_id, duration_seconds=time.time() - started_at)
                except Exception as exc:
                    logger.error("Async generation failed: %s", exc)
                    logger.error(traceback.format_exc())
                    engine_service.state = "degraded"
                    engine_service.error = str(exc)
                    job_store.fail(job_id, str(exc), duration_seconds=time.time() - started_at)

        worker_thread = Thread(target=worker_loop, name="synapses1-job-worker", daemon=True)
        maintenance_thread = Thread(target=maintenance_loop, name="synapses1-maintenance", daemon=True)
        worker_thread.start()
        maintenance_thread.start()
        yield
        worker_stop_event.set()
        maintenance_stop_event.set()
        with queue_condition:
            queue_condition.notify_all()
        if worker_thread.is_alive():
            worker_thread.join(timeout=2.0)
        if maintenance_thread.is_alive():
            maintenance_thread.join(timeout=2.0)
        logger.info("SynapseS1 Backend shutting down...")

    app = FastAPI(title="SynapseS1 Enhanced Engine", version=VERSION, lifespan=lifespan)
    app.state.engine_service = engine_service
    app.state.hardware_service = hardware_service
    app.state.artifact_store = artifact_store
    app.state.job_store = job_store

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.mount("/outputs", StaticFiles(directory=output_dir), name="outputs")

    @app.get("/")
    async def root():
        return {
            "status": "Running",
            "version": VERSION,
            "features": ["trellis-text", "hardware-detection", "compatibility-check", "artifact-store"],
            "engine_state": engine_service.get_status()["state"],
        }

    @app.get("/status")
    async def status(request: Request):
        trellis_status = trellis_status_provider()
        return {
            "ok": True,
            "version": VERSION,
            "backend": {
                "connected": True,
                "status": "running",
                "version": VERSION,
                "public_base_url": get_public_base_url(request),
            },
            "engine": engine_service.get_status(),
            "trellis": trellis_status,
            "models": engine_service.list_models(include_compatibility=True, allow_heavy=False),
            "stats": hardware_service.get_system_stats(),
            "requirements": {
                "trellis_sidecar": {
                    "required": True,
                    "available": bool(trellis_status.get("available")),
                    "runtime": trellis_status.get("runtime") or "trellis_docker",
                    "busy": bool(trellis_status.get("trellis_busy")),
                    "queue_depth": int(trellis_status.get("queue_depth") or 0),
                    "worker_mode": trellis_status.get("worker_mode") or "split",
                    "last_restart_reason": trellis_status.get("last_restart_reason"),
                },
            },
        }

    @app.get("/stats")
    async def system_stats():
        return hardware_service.get_system_stats()

    @app.get("/hardware")
    async def hardware_info():
        return hardware_service.get_hardware_summary(allow_heavy=True)

    @app.get("/trellis/status")
    async def trellis_status():
        return trellis_status_provider()

    @app.get("/models/status")
    async def models_status():
        trellis_status = trellis_status_provider()
        return {
            "models": engine_service.list_models(include_compatibility=True, allow_heavy=False),
            "trellis": trellis_status,
            "trellis_busy": bool(trellis_status.get("trellis_busy")),
            "queue_depth": int(trellis_status.get("queue_depth") or 0),
            "worker_mode": trellis_status.get("worker_mode") or "split",
        }

    def resolve_generation_request(
        payload: Optional[GeneratePayload],
        prompt: Optional[str],
        model_id: str,
        steps: int,
        guidance: float,
        detailed_mode: bool,
    ) -> Dict[str, Any]:
        if payload is not None:
            prompt = payload.prompt or prompt
            model_id = payload.model_id
            steps = payload.steps
            guidance = payload.guidance
            detailed_mode = payload.quality_mode.lower() == "detailed"
            quality_mode = payload.quality_mode.lower()
            allow_partial = False
            incoming_guide = normalize_payload_guide(payload.guide)
            enrich_prompt = bool(payload.enrich_prompt)
        else:
            quality_mode = "detailed" if detailed_mode else "fast"
            allow_partial = False
            incoming_guide = {}
            enrich_prompt = False

        if quality_mode not in {"fast", "balanced", "detailed", "detailed_plus"}:
            quality_mode = "balanced" if detailed_mode else "fast"
        if not prompt:
            raise HTTPException(status_code=422, detail="prompt is required")

        model_metadata = engine_service.get_model(model_id)
        if model_metadata:
            compatibility = hardware_service.check_model_compatibility(model_metadata, allow_heavy=False)
            if compatibility and not compatibility["compatible"]:
                raise HTTPException(
                    status_code=400,
                    detail=f"Model incompatible with your hardware: {compatibility['reason']}",
                )

        return {
            "prompt": prompt,
            "model_id": model_id,
            "steps": steps,
            "guidance": guidance,
            "detailed_mode": quality_mode == "detailed",
            "quality_mode": quality_mode,
            "guide": incoming_guide,
            "allow_partial": allow_partial,
            "enrich_prompt": enrich_prompt,
            "target_size_mm": resolve_target_size_mm(),
        }

    def execute_generation(
        generation_request: Dict[str, Any],
        progress_callback=None,
        partial_result_callback=None,
        cancel_requested_callback=None,
    ):
        return engine_service.generate(
            prompt=generation_request["prompt"],
            model_id=generation_request["model_id"],
            steps=generation_request["steps"],
            guidance=generation_request["guidance"],
            target_size_mm=generation_request["target_size_mm"],
            detailed_mode=generation_request["detailed_mode"],
            quality_mode=generation_request["quality_mode"],
            guide=generation_request["guide"],
            allow_partial=generation_request["allow_partial"],
            enrich_prompt=generation_request.get("enrich_prompt", False),
            progress_callback=progress_callback,
            partial_result_callback=partial_result_callback,
            cancel_requested_callback=cancel_requested_callback,
        )

    def build_job_status_response(_request: Request, job: GenerationJob) -> Dict[str, Any]:
        return {
            "ok": job.status not in ("error", "cancelled"),
            "job_id": job.job_id,
            "status": job.status,
            "progress": job.progress,
            "stage": job.stage,
            "message": job.message,
            "error": job.error,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "duration_seconds": job.duration_seconds,
            "events": [
                {
                    "progress": event.progress,
                    "stage": event.stage,
                    "message": event.message,
                    "created_at": event.created_at,
                    "detail": event.detail,
                }
                for event in job.events
            ],
            "response": job.response_payload,
        }

    @app.post("/generate")
    async def generate(
        request: Request,
        payload: Optional[GeneratePayload] = None,
        prompt: Optional[str] = None,
        model_id: str = "trellis_text_base",
        steps: int = 32,
        guidance: float = 7.5,
        detailed_mode: bool = False,
    ):
        generation_request = resolve_generation_request(
            payload=payload,
            prompt=prompt,
            model_id=model_id,
            steps=steps,
            guidance=guidance,
            detailed_mode=detailed_mode,
        )

        try:
            start_time = time.time()
            result = execute_generation(generation_request)
            return build_generation_response(
                request=request,
                result=result,
                artifact_store=artifact_store,
                output_dir=output_dir,
                model_id=generation_request["model_id"],
                duration=time.time() - start_time,
            )
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Generation failed: %s", exc)
            logger.error(traceback.format_exc())
            engine_service.state = "degraded"
            engine_service.error = str(exc)
            raise HTTPException(status_code=500, detail=f"Generation failed unexpectedly: {str(exc)}") from exc

    @app.post("/generate_async")
    async def generate_async(
        request: Request,
        payload: GeneratePayload,
    ):
        generation_request = resolve_generation_request(
            payload=payload,
            prompt=None,
            model_id=payload.model_id,
            steps=payload.steps,
            guidance=payload.guidance,
            detailed_mode=payload.quality_mode.lower() == "detailed",
        )
        job = job_store.create_job(generation_request)
        with queue_condition:
            job_queue.append(job.job_id)
            queue_condition.notify()
        return build_job_status_response(request, job_store.get(job.job_id))

    @app.post("/generate_cancel/{job_id}")
    async def generate_cancel(request: Request, job_id: str):
        try:
            job_store.request_cancel(job_id)
            job = job_store.get(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return build_job_status_response(request, job)

    @app.websocket("/ws/generate/{job_id}")
    async def ws_generate(websocket: WebSocket, job_id: str):
        await websocket.accept()
        last_event_count = 0
        try:
            while True:
                try:
                    job = job_store.get(job_id)
                except KeyError:
                    await websocket.send_json({"type": "error", "message": f"Unknown job_id: {job_id}"})
                    await websocket.close(1008)
                    return

                events = job.events
                for event in events[last_event_count:]:
                    await websocket.send_json({
                        "type": "progress",
                        "progress": event.progress,
                        "stage": event.stage,
                        "message": event.message,
                        "created_at": event.created_at,
                        "detail": event.detail,
                    })
                last_event_count = len(events)

                if job.status in FINAL_JOB_STATUSES:
                    await websocket.send_json({"type": "final", "status": job.status, "job_id": job_id})
                    await websocket.close()
                    return

                await asyncio.sleep(0.3)
        except WebSocketDisconnect:
            pass

    @app.get("/generate_status/{job_id}")
    async def generate_status(request: Request, job_id: str):
        try:
            job = job_store.get(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return build_job_status_response(request, job)

    @app.post("/check_compatibility")
    async def check_compatibility(model_id: str):
        model = engine_service.get_model(model_id)
        if model is None:
            raise HTTPException(status_code=404, detail=f"Model not found: {model_id}")
        hardware_summary = hardware_service.get_hardware_summary(allow_heavy=True)
        compatibility = hardware_service.check_model_compatibility(model)
        return {
            "model_id": model_id,
            "model_name": model["name"],
            "hardware": {
                "gpu": hardware_summary.get("gpu"),
                "vram_gb": hardware_summary.get("vram_gb"),
                "ram_gb": hardware_summary.get("ram_gb"),
                "device": hardware_summary.get("device"),
            },
            "compatibility": compatibility,
        }

    @app.post("/repair")
    async def repair_mesh(
        request: Request,
        operation: str,
        payload: Optional[ArtifactRefPayload] = None,
        generation_id: Optional[str] = None,
        artifact_id: Optional[str] = None,
    ):
        import trimesh

        generation_id, artifact_id = normalize_artifact_ref(payload, generation_id, artifact_id)
        try:
            generation, artifact = artifact_store.resolve(generation_id=generation_id, artifact_id=artifact_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        try:
            mesh = trimesh.load(artifact.source_mesh_path, force="mesh")
            if isinstance(mesh, trimesh.Scene):
                mesh = mesh.dump(concatenate=True)
            if not isinstance(mesh, trimesh.Trimesh):
                raise RuntimeError("Artifact mesh could not be loaded as Trimesh.")

            derived_metadata: Dict[str, Any] = {}
            if operation == "auto_finish":
                prefer_surface_finish = str((artifact.metadata or {}).get("backend") or "").strip().lower().startswith("trellis")
                mesh, finish_meta = auto_finish_mesh(mesh, prefer_surface_finish=prefer_surface_finish)
                derived_metadata["repair_actions"] = list(finish_meta.get("actions") or [])
                derived_metadata["warnings"] = list(finish_meta.get("warnings") or [])
            elif operation == "fix_manifold":
                mesh, manifold_meta = repair_manifold_mesh(mesh)
                derived_metadata["repair_actions"] = list(manifold_meta.get("actions") or [])
                derived_metadata["warnings"] = list(manifold_meta.get("warnings") or [])
            elif operation == "close_holes":
                trimesh.repair.fill_holes(mesh)
            elif operation == "recompute_normals":
                mesh.fix_normals()
            else:
                raise HTTPException(status_code=400, detail=f"Unknown operation: {operation}")

            ply_path, stl_path = build_operation_paths(output_dir, generation.generation_id, operation)
            mesh.export(ply_path)
            mesh.export(stl_path)
            dimensions_mm = mesh_dimensions_from_bounds(mesh.bounds)
            derived_record = artifact_store.register_derived_artifact(
                generation=generation,
                base_artifact=artifact,
                operation=operation,
                ply_path=ply_path,
                stl_path=stl_path,
                metadata={
                    **derived_metadata,
                    "vertices": len(mesh.vertices),
                    "faces": len(mesh.faces),
                    "dimensions_mm": dimensions_mm,
                },
            )
            message = f"Mesh repaired: {operation}"
            if operation == "auto_finish":
                message = "Mesh auto-finished for end-user printing."
            elif operation == "fix_manifold" and not bool(mesh.is_watertight):
                message = "Best-effort manifold repair completed; mesh is still not fully watertight."

            return {
                "status": "success",
                "message": message,
                "data": {
                    "generation_id": generation.generation_id,
                    "artifact_id": derived_record.artifact_id,
                    "ply_url": build_output_url(derived_record.relative_ply_path, request) if derived_record.relative_ply_path else None,
                    "stl_url": build_output_url(derived_record.relative_stl_path, request) if derived_record.relative_stl_path else None,
                    "vertices": len(mesh.vertices),
                    "faces": len(mesh.faces),
                    "is_watertight": bool(mesh.is_watertight),
                    "dimensions_mm": dimensions_mm,
                    "repair_actions": list(derived_metadata.get("repair_actions") or []),
                    "warnings": list(derived_metadata.get("warnings") or []),
                },
            }
        except HTTPException:
            raise
        except Exception as exc:
            logger.error("Repair failed: %s", exc)
            raise HTTPException(status_code=500, detail=f"Repair failed: {str(exc)}") from exc

    # ── Lifecycle endpoints ──────────────────────────────────────
    _start_time = time.time()

    @app.get("/health")
    async def health():
        return {"status": "ok", "uptime": round(time.time() - _start_time, 1)}

    @app.post("/shutdown")
    async def shutdown():
        logger.info("Shutdown requested via API; terminating in 0.5s")
        loop = asyncio.get_event_loop()
        loop.call_later(0.5, lambda: os.kill(os.getpid(), signal.SIGTERM))
        return {"status": "shutting_down"}

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
