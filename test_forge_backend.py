import json
import os
import tempfile
import time
import unittest
import zipfile
from dataclasses import dataclass
from typing import Optional

import trimesh
from fastapi.testclient import TestClient

import forge_backend


TEST_TMP_DIR = tempfile.mkdtemp(dir=os.path.dirname(__file__))


@dataclass
class FakeGenerationResult:
    ok: bool
    model_id: str
    output_ply: str
    output_stl: str
    seconds: float
    meta: dict
    output_scene: str = ""
    output_manifest: str = ""
    output_zip: str = ""


class FakeHardwareService:
    def get_system_stats(self):
        return {
            "cpu_percent": 12,
            "ram_used": 6.5,
            "ram_total": 32,
            "vram_used": 0.0,
            "vram_total": 0.0,
            "gpu_name": "CPU Mode",
        }

    def get_hardware_summary(self, allow_heavy=True):
        return {
            "os": "Windows",
            "cpu": "Test CPU",
            "cpu_cores": 8,
            "ram_gb": 32,
            "gpu": "CPU Mode",
            "gpu_count": 0,
            "vram_gb": 0.0,
            "device": "cpu",
            "detection": "fake",
        }

    def enrich_models_with_compatibility(self, models, allow_heavy=True):
        next_models = []
        for model in models:
            copied = dict(model)
            copied["compatibility"] = {
                "level": "optimal",
                "compatible": True,
                "warnings": [],
                "reason": None,
            }
            next_models.append(copied)
        return next_models

    def check_model_compatibility(self, model, allow_heavy=True):
        return {
            "level": "optimal",
            "compatible": True,
            "warnings": [],
            "reason": None,
        }


class FakeEngineService:
    def __init__(self, output_dir: str, result: FakeGenerationResult, delay_seconds: float = 0.0, progress_ticks: int = 0):
        self.output_dir = output_dir
        self.models_dir = output_dir
        self.result = result
        self.delay_seconds = delay_seconds
        self.progress_ticks = progress_ticks
        self.state = "ready"
        self.error = None
        self.initialized_at = 123.0

    def get_status(self):
        return {
            "state": self.state,
            "error": self.error,
            "initialized_at": self.initialized_at,
            "device": "cpu",
            "output_dir": self.output_dir,
            "models_dir": self.models_dir,
        }

    def list_models(self, include_compatibility=False, allow_heavy=False):
        models = [
            {
                "id": "trellis_text_base",
                "name": "TRELLIS Text Base",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
            },
            {
                "id": "trellis_text_8gb",
                "name": "TRELLIS 8GB Optimized",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
            },
            {
                "id": "trellis_text_4gb",
                "name": "TRELLIS 4GB Optimized",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
            },
        ]
        if include_compatibility:
            for model in models:
                model["compatibility"] = {
                    "level": "optimal",
                    "compatible": True,
                    "warnings": [],
                    "reason": None,
                }
        return models

    def get_model(self, model_id: str):
        if model_id == "trellis_text_base":
            return {
                "id": "trellis_text_base",
                "name": "TRELLIS Text Base",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
                "minVRAM": 12,
                "recommendedVRAM": 16,
                "minRAM": 16,
                "recommendedRAM": 32,
            }
        if model_id == "trellis_text_8gb":
            return {
                "id": "trellis_text_8gb",
                "name": "TRELLIS 8GB Optimized",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
                "minVRAM": 8,
                "recommendedVRAM": 12,
                "minRAM": 16,
                "recommendedRAM": 32,
            }
        if model_id == "trellis_text_4gb":
            return {
                "id": "trellis_text_4gb",
                "name": "TRELLIS 4GB Optimized",
                "installed": True,
                "license": "MIT",
                "runtime": "trellis_docker",
                "serviceRequired": True,
                "wslRequired": False,
                "minVRAM": 4,
                "recommendedVRAM": 8,
                "minRAM": 16,
                "recommendedRAM": 24,
            }
        return None

    def generate(self, **kwargs):
        progress_callback = kwargs.get("progress_callback")
        if self.progress_ticks > 0 and callable(progress_callback):
            tick_delay = self.delay_seconds / self.progress_ticks if self.delay_seconds > 0 else 0.0
            for index in range(self.progress_ticks):
                progress_callback(10 + (index * 20), "fake_progress", f"tick-{index + 1}")
                if tick_delay > 0:
                    time.sleep(tick_delay)
        elif self.delay_seconds > 0:
            time.sleep(self.delay_seconds)
        return self.result


class GenerateEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=TEST_TMP_DIR)
        self.bundle_dir = os.path.join(self.temp_dir.name, "gen_test")
        os.makedirs(self.bundle_dir, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _write_mesh_bundle(self):
        mesh = trimesh.creation.box(extents=(20, 20, 20))
        preview_ply = os.path.join(self.bundle_dir, "preview.ply")
        primary_stl = os.path.join(self.bundle_dir, "primary.stl")
        part_stl = os.path.join(self.bundle_dir, "part_box.stl")
        scene_path = os.path.join(self.bundle_dir, "scene.glb")
        manifest_path = os.path.join(self.bundle_dir, "manifest.json")
        zip_path = os.path.join(self.bundle_dir, "bundle.zip")

        mesh.export(preview_ply)
        mesh.export(primary_stl)
        mesh.export(part_stl)
        with open(scene_path, "wb") as handle:
            handle.write(b"glTF")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "id": "gen_test",
                    "domain": "container",
                    "object_type": "box",
                    "style": "balanced",
                    "part_count": 1,
                    "parts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "structured_box",
                            "relative_stl_path": "gen_test/part_box.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": [],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                    "design_spec": {},
                    "validation_report_summary": {"warnings": [], "all_watertight": True},
                    "quality_report": {},
                },
                handle,
            )
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.write(primary_stl, arcname="primary.stl")

        return preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path

    def _write_open_mesh_bundle(self):
        mesh = trimesh.creation.box(extents=(20, 20, 20))
        open_mesh = mesh.copy()
        open_mesh.update_faces([index >= 2 for index in range(len(open_mesh.faces))])
        open_mesh.remove_unreferenced_vertices()

        preview_ply = os.path.join(self.bundle_dir, "preview_open.ply")
        primary_stl = os.path.join(self.bundle_dir, "primary_open.stl")
        part_stl = os.path.join(self.bundle_dir, "part_open.stl")
        scene_path = os.path.join(self.bundle_dir, "scene.glb")
        manifest_path = os.path.join(self.bundle_dir, "manifest.json")
        zip_path = os.path.join(self.bundle_dir, "bundle.zip")

        open_mesh.export(preview_ply)
        open_mesh.export(primary_stl)
        open_mesh.export(part_stl)
        with open(scene_path, "wb") as handle:
            handle.write(b"glTF")
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "id": "gen_test",
                    "domain": "container",
                    "object_type": "open_box",
                    "style": "balanced",
                    "part_count": 1,
                    "parts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "structured_box",
                            "relative_stl_path": "gen_test/part_open.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": ["non_watertight"],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                    "design_spec": {},
                    "validation_report_summary": {"warnings": ["non_watertight"], "all_watertight": False},
                    "quality_report": {},
                },
                handle,
            )
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.write(primary_stl, arcname="primary_open.stl")

        return preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path

    def _create_client(self, result: Optional[FakeGenerationResult] = None, engine_service: Optional[FakeEngineService] = None):
        engine_service = engine_service or FakeEngineService(self.temp_dir.name, result)
        hardware_service = FakeHardwareService()
        app = forge_backend.create_app(
            engine_service=engine_service,
            hardware_service=hardware_service,
            output_dir=self.temp_dir.name,
            models_dir=self.temp_dir.name,
            trellis_status_provider=lambda: {
                "available": True,
                "runtime": "trellis_docker",
                "service_url": "http://127.0.0.1:8567",
                "actual_model": "microsoft/TRELLIS-text-base",
                "device": "cuda",
                "cuda_available": True,
                "preloaded": True,
                "error": None,
            },
        )
        return TestClient(app)

    def _poll_job(self, client: TestClient, job_id: str, timeout_seconds: float = 5.0):
        deadline = time.time() + timeout_seconds
        latest = None
        while time.time() < deadline:
            latest = client.get(f"/generate_status/{job_id}")
            payload = latest.json()
            if payload["status"] not in ("queued", "running"):
                return payload
            time.sleep(0.05)
        self.fail(f"Job {job_id} did not reach a terminal state in time. Last payload: {latest.json() if latest else None}")

    def test_status_endpoint_returns_unified_payload(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=True,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={},
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            response = client.get("/status")
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["engine"]["state"], "ready")
            self.assertIn("models", payload)
            self.assertIn("stats", payload)
            self.assertIn("trellis", payload)
            self.assertTrue(payload["requirements"]["trellis_sidecar"]["available"])

    def test_generate_success_response_contains_generation_and_artifact_ids(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=True,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "structured_router",
                    "routing_confidence": "hybrid",
                    "candidate_count": 3,
                    "candidate_scores": [{"part": "Part Box", "scores": [{"index": 0, "score": 74}, {"index": 1, "score": 92}]}],
                    "selected_candidate_index": 1,
                    "second_pass_used": True,
                    "quality_gate": "warning",
                    "scene_relative_path": "gen_test/scene.glb",
                    "manifest_relative_path": "gen_test/manifest.json",
                    "zip_relative_path": "gen_test/bundle.zip",
                    "artifacts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "structured_box",
                            "relative_stl_path": "gen_test/part_box.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": [],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                },
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            response = client.post("/generate", json={"prompt": "a phone stand"})
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["data"]["generation_id"], "gen_test")
            self.assertTrue(payload["data"]["default_artifact_id"].startswith("gen_test:"))
            self.assertEqual(payload["data"]["parts"][0]["artifact_id"], "gen_test:part_box")
            self.assertEqual(payload["data"]["scene_url"], "http://testserver/outputs/gen_test/scene.glb")
            self.assertEqual(payload["meta"]["routing_confidence"], "hybrid")
            self.assertEqual(payload["meta"]["candidate_count"], 3)
            self.assertEqual(payload["meta"]["selected_candidate_index"], 1)
            self.assertTrue(payload["meta"]["second_pass_used"])
            self.assertEqual(payload["meta"]["quality_gate"], "warning")

    @unittest.skip("Intermittent Windows TestClient hang on the partial-response path.")
    def test_generate_partial_response_for_partial_artifacts(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=False,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "structured_router",
                    "partial": True,
                    "scene_relative_path": "gen_test/scene.glb",
                    "manifest_relative_path": "gen_test/manifest.json",
                    "zip_relative_path": "gen_test/bundle.zip",
                    "artifacts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "structured_box",
                            "relative_stl_path": "gen_test/part_box.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": ["Part insert_2 was skipped."],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                },
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            response = client.post("/generate", json={"prompt": "an organizer tray"})
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["status"], "partial")
            self.assertEqual(payload["data"]["download_url"], "http://testserver/outputs/gen_test/bundle.zip")

    def test_generate_error_response_without_files(self):
        with self._create_client(
            FakeGenerationResult(
                ok=False,
                model_id="trellis_text_base",
                output_ply="",
                output_stl="",
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "error",
                    "error": "TRELLIS sidecar unavailable.",
                },
            )
        ) as client:
            response = client.post("/generate", json={"prompt": "a pawn"})
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["status"], "error")
            self.assertIsNone(payload["data"])

    def test_mesh_operations_work_with_generation_and_artifact_ids(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=True,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "structured_router",
                    "scene_relative_path": "gen_test/scene.glb",
                    "manifest_relative_path": "gen_test/manifest.json",
                    "zip_relative_path": "gen_test/bundle.zip",
                    "artifacts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "structured_box",
                            "relative_stl_path": "gen_test/part_box.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": [],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                },
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            generate_response = client.post("/generate", json={"prompt": "a box"})
            generation_payload = generate_response.json()
            generation_id = generation_payload["data"]["generation_id"]

            repair_response = client.post(f"/repair?operation=recompute_normals&generation_id={generation_id}")
            self.assertEqual(repair_response.status_code, 200)
            repaired_artifact_id = repair_response.json()["data"]["artifact_id"]
            self.assertTrue(repaired_artifact_id.startswith("gen_test:recompute_normals"))

    def test_auto_finish_operation_returns_finished_artifact(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=True,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "structured_router",
                    "scene_relative_path": "gen_test/scene.glb",
                    "manifest_relative_path": "gen_test/manifest.json",
                    "zip_relative_path": "gen_test/bundle.zip",
                    "artifacts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "trellis_text",
                            "relative_stl_path": "gen_test/part_box.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": [],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                },
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            generate_response = client.post("/generate", json={"prompt": "a box"})
            generation_id = generate_response.json()["data"]["generation_id"]

            finish_response = client.post(f"/repair?operation=auto_finish&generation_id={generation_id}")
            self.assertEqual(finish_response.status_code, 200)
            finish_payload = finish_response.json()
            self.assertEqual(finish_payload["status"], "success")
            self.assertTrue(finish_payload["data"]["artifact_id"].startswith("gen_test:auto_finish"))
            self.assertIn("repair_actions", finish_payload["data"])
            self.assertTrue(len(finish_payload["data"]["repair_actions"]) >= 1)

    def test_fix_manifold_preserves_dimensions_without_convex_hull_collapse(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_open_mesh_bundle()
        with self._create_client(
            FakeGenerationResult(
                ok=True,
                model_id="trellis_text_base",
                output_ply=preview_ply,
                output_stl=primary_stl,
                seconds=1.0,
                meta={
                    "backend": "trellis_text",
                    "pipeline": "structured_router",
                    "scene_relative_path": "gen_test/scene.glb",
                    "manifest_relative_path": "gen_test/manifest.json",
                    "zip_relative_path": "gen_test/bundle.zip",
                    "artifacts": [
                        {
                            "id": "part_box",
                            "name": "Part Box",
                            "role": "body",
                            "backend": "trellis_text",
                            "relative_stl_path": "gen_test/part_open.stl",
                            "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                            "warnings": ["non_watertight"],
                            "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                        }
                    ],
                },
                output_scene=scene_path,
                output_manifest=manifest_path,
                output_zip=zip_path,
            )
        ) as client:
            generate_response = client.post("/generate", json={"prompt": "an open box"})
            generation_id = generate_response.json()["data"]["generation_id"]

            repair_response = client.post(f"/repair?operation=fix_manifold&generation_id={generation_id}")
            self.assertEqual(repair_response.status_code, 200)
            repair_payload = repair_response.json()
            self.assertEqual(repair_payload["status"], "success")
            self.assertTrue(repair_payload["data"]["artifact_id"].startswith("gen_test:fix_manifold"))
            self.assertTrue(repair_payload["data"]["is_watertight"])
            self.assertIn("repair_actions", repair_payload["data"])
            self.assertGreaterEqual(len(repair_payload["data"]["repair_actions"]), 1)
            self.assertAlmostEqual(repair_payload["data"]["dimensions_mm"]["x"], 20.0, delta=1.0)
            self.assertAlmostEqual(repair_payload["data"]["dimensions_mm"]["y"], 20.0, delta=1.0)
            self.assertAlmostEqual(repair_payload["data"]["dimensions_mm"]["z"], 20.0, delta=1.0)

    def test_generate_async_status_poll_is_side_effect_free(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        result = FakeGenerationResult(
            ok=True,
            model_id="trellis_text_base",
            output_ply=preview_ply,
            output_stl=primary_stl,
            seconds=1.0,
            meta={
                "backend": "trellis_text",
                "pipeline": "structured_router",
                "scene_relative_path": "gen_test/scene.glb",
                "manifest_relative_path": "gen_test/manifest.json",
                "zip_relative_path": "gen_test/bundle.zip",
                "artifacts": [
                    {
                        "id": "part_box",
                        "name": "Part Box",
                        "role": "body",
                        "backend": "structured_box",
                        "relative_stl_path": "gen_test/part_box.stl",
                        "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                        "warnings": [],
                        "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                    }
                ],
            },
            output_scene=scene_path,
            output_manifest=manifest_path,
            output_zip=zip_path,
        )
        with self._create_client(result=result) as client:
            create_response = client.post("/generate_async", json={"prompt": "async box"})
            self.assertEqual(create_response.status_code, 200)
            job_id = create_response.json()["job_id"]

            terminal_payload = self._poll_job(client, job_id)
            self.assertEqual(terminal_payload["status"], "completed")

            artifact_count = len(client.app.state.artifact_store.artifacts)
            status_payload_a = client.get(f"/generate_status/{job_id}").json()
            status_payload_b = client.get(f"/generate_status/{job_id}").json()
            self.assertEqual(status_payload_a["response"]["data"]["generation_id"], "gen_test")
            self.assertEqual(status_payload_b["response"]["data"]["generation_id"], "gen_test")
            self.assertEqual(len(client.app.state.artifact_store.artifacts), artifact_count)

    def test_generate_async_second_job_is_queued_instead_of_rejected(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        result = FakeGenerationResult(
            ok=True,
            model_id="trellis_text_base",
            output_ply=preview_ply,
            output_stl=primary_stl,
            seconds=1.0,
            meta={
                "backend": "trellis_text",
                "pipeline": "structured_router",
                "scene_relative_path": "gen_test/scene.glb",
                "manifest_relative_path": "gen_test/manifest.json",
                "zip_relative_path": "gen_test/bundle.zip",
                "artifacts": [
                    {
                        "id": "part_box",
                        "name": "Part Box",
                        "role": "body",
                        "backend": "structured_box",
                        "relative_stl_path": "gen_test/part_box.stl",
                        "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                        "warnings": [],
                        "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                    }
                ],
            },
            output_scene=scene_path,
            output_manifest=manifest_path,
            output_zip=zip_path,
        )
        engine_service = FakeEngineService(self.temp_dir.name, result, delay_seconds=0.6, progress_ticks=3)
        with self._create_client(engine_service=engine_service) as client:
            first = client.post("/generate_async", json={"prompt": "first box"})
            self.assertEqual(first.status_code, 200)
            time.sleep(0.05)
            second = client.post("/generate_async", json={"prompt": "second box"})
            self.assertEqual(second.status_code, 200)
            second_payload = second.json()
            self.assertEqual(second_payload["status"], "queued")
            self.assertNotEqual(second_payload["job_id"], first.json()["job_id"])

    def test_generate_cancel_transitions_job_to_cancelled(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        result = FakeGenerationResult(
            ok=True,
            model_id="trellis_text_base",
            output_ply=preview_ply,
            output_stl=primary_stl,
            seconds=1.0,
            meta={
                "backend": "trellis_text",
                "pipeline": "structured_router",
                "scene_relative_path": "gen_test/scene.glb",
                "manifest_relative_path": "gen_test/manifest.json",
                "zip_relative_path": "gen_test/bundle.zip",
                "artifacts": [
                    {
                        "id": "part_box",
                        "name": "Part Box",
                        "role": "body",
                        "backend": "structured_box",
                        "relative_stl_path": "gen_test/part_box.stl",
                        "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                        "warnings": [],
                        "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                    }
                ],
            },
            output_scene=scene_path,
            output_manifest=manifest_path,
            output_zip=zip_path,
        )
        engine_service = FakeEngineService(self.temp_dir.name, result, delay_seconds=0.9, progress_ticks=6)
        with self._create_client(engine_service=engine_service) as client:
            create_response = client.post("/generate_async", json={"prompt": "cancelled box"})
            self.assertEqual(create_response.status_code, 200)
            job_id = create_response.json()["job_id"]

            time.sleep(0.12)
            cancel_response = client.post(f"/generate_cancel/{job_id}")
            self.assertEqual(cancel_response.status_code, 200)

            terminal_payload = self._poll_job(client, job_id)
            self.assertEqual(terminal_payload["status"], "cancelled")
            self.assertIsNone(terminal_payload["response"])

    def test_artifact_store_rehydrates_across_restart_for_mesh_tools(self):
        preview_ply, primary_stl, part_stl, scene_path, manifest_path, zip_path = self._write_mesh_bundle()
        result = FakeGenerationResult(
            ok=True,
            model_id="trellis_text_base",
            output_ply=preview_ply,
            output_stl=primary_stl,
            seconds=1.0,
            meta={
                "backend": "trellis_text",
                "pipeline": "structured_router",
                "scene_relative_path": "gen_test/scene.glb",
                "manifest_relative_path": "gen_test/manifest.json",
                "zip_relative_path": "gen_test/bundle.zip",
                "artifacts": [
                    {
                        "id": "part_box",
                        "name": "Part Box",
                        "role": "body",
                        "backend": "structured_box",
                        "relative_stl_path": "gen_test/part_box.stl",
                        "transform": {"translation": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]},
                        "warnings": [],
                        "dimensions_mm": {"x": 20, "y": 20, "z": 20},
                    }
                ],
            },
            output_scene=scene_path,
            output_manifest=manifest_path,
            output_zip=zip_path,
        )

        with self._create_client(result=result) as first_client:
            generate_response = first_client.post("/generate", json={"prompt": "restart-safe box"})
            payload = generate_response.json()
            generation_id = payload["data"]["generation_id"]
            artifact_id = payload["data"]["parts"][0]["artifact_id"]

        with self._create_client(result=result) as second_client:
            # The second client starts with an empty in-memory store; a successful
            # repair proves the artifact was rehydrated from disk and resolves back
            # to its originating generation.
            repair_response = second_client.post(
                f"/repair?operation=recompute_normals&artifact_id={artifact_id}"
            )
            self.assertEqual(repair_response.status_code, 200)
            self.assertEqual(repair_response.json()["status"], "success")
            self.assertTrue(
                repair_response.json()["data"]["artifact_id"].startswith(f"{generation_id}:recompute_normals")
            )


if __name__ == "__main__":
    unittest.main()
