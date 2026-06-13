import os
import tempfile
import unittest

from backend_services import EngineService

TEST_TMP_DIR = tempfile.mkdtemp(dir=os.path.dirname(__file__) if "__file__" in globals() else ".")


class FakeHardwareService:
    def get_hardware_summary(self, allow_heavy=True):
        return {
            "device": "cuda",
            "vram_gb": 12,
            "ram_gb": 32,
        }

    def enrich_models_with_compatibility(self, models, allow_heavy=True):
        return models


class FakeEngine:
    def __init__(self):
        self.calls = []

    def generate_trellis_text(self, **kwargs):
        self.calls.append(("trellis", kwargs))
        return {"path": "trellis"}


class EngineServiceDispatchTests(unittest.TestCase):
    def test_generate_routes_trellis_model_to_sidecar_method(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP_DIR) as temp_dir:
            fake_engine = FakeEngine()
            service = EngineService(
                output_dir=temp_dir,
                models_dir=temp_dir,
                hardware_service=FakeHardwareService(),
                engine_factory=lambda: fake_engine,
            )
            result = service.generate(prompt="sports car", model_id="trellis_text_base")
            self.assertEqual(result["path"], "trellis")
            self.assertEqual(fake_engine.calls[0][0], "trellis")

    def test_generate_routes_low_vram_trellis_profiles_to_sidecar_method(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMP_DIR) as temp_dir:
            for model_id in ("trellis_text_8gb", "trellis_text_4gb"):
                fake_engine = FakeEngine()
                service = EngineService(
                    output_dir=temp_dir,
                    models_dir=temp_dir,
                    hardware_service=FakeHardwareService(),
                    engine_factory=lambda: fake_engine,
                )
                result = service.generate(prompt="sports car", model_id=model_id)
                self.assertEqual(result["path"], "trellis")
                self.assertEqual(fake_engine.calls[0][0], "trellis")


if __name__ == "__main__":
    unittest.main()
