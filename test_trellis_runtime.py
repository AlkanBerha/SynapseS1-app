import unittest
import http.client
from pathlib import Path
from unittest import mock

from trellis_runtime import (
    TrellisSidecarClient,
    get_trellis_runtime_profile_for_model,
    host_path_to_sidecar_path,
    quality_mode_candidate_count,
    quality_mode_texture_size,
    windows_to_wsl_path,
    wsl_to_windows_path,
)


class TrellisRuntimeTests(unittest.TestCase):
    def test_create_job_retries_on_remote_disconnect(self):
        client = TrellisSidecarClient("http://127.0.0.1:8567")

        class _FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return b'{"job_id":"trellis_test_job"}'

        with mock.patch(
            "trellis_runtime.urllib.request.urlopen",
            side_effect=[http.client.RemoteDisconnected("sidecar dropped the connection"), _FakeResponse()],
        ) as mocked_urlopen:
            result = client.create_job(
                prompt="small stool",
                quality_mode="balanced",
                target_size_mm=200.0,
                bundle_dir=r"C:\\tmp\\bundle",
                runtime_profile="8gb",
                seed=123,
            )

        self.assertEqual(result["job_id"], "trellis_test_job")
        self.assertEqual(mocked_urlopen.call_count, 2)

    def test_quality_mode_candidate_count_matches_plan(self):
        self.assertEqual(quality_mode_candidate_count("fast"), 1)
        self.assertEqual(quality_mode_candidate_count("balanced"), 1)
        self.assertEqual(quality_mode_candidate_count("detailed"), 2)
        self.assertEqual(quality_mode_candidate_count("detailed_plus"), 2)

    def test_quality_mode_texture_size_matches_12gb_profile(self):
        self.assertEqual(quality_mode_texture_size("fast"), 512)
        self.assertEqual(quality_mode_texture_size("balanced"), 768)
        self.assertEqual(quality_mode_texture_size("detailed"), 1024)
        self.assertEqual(quality_mode_texture_size("detailed_plus"), 1280)

    def test_quality_mode_budgets_drop_for_8gb_and_4gb_profiles(self):
        self.assertEqual(quality_mode_candidate_count("detailed", "8gb"), 1)
        self.assertEqual(quality_mode_candidate_count("detailed_plus", "4gb"), 1)
        self.assertEqual(quality_mode_texture_size("balanced", "8gb"), 512)
        self.assertEqual(quality_mode_texture_size("balanced", "4gb"), 384)

    def test_model_id_maps_to_expected_runtime_profile(self):
        self.assertEqual(get_trellis_runtime_profile_for_model("trellis_text_base"), "12gb")
        self.assertEqual(get_trellis_runtime_profile_for_model("trellis_text_8gb"), "8gb")
        self.assertEqual(get_trellis_runtime_profile_for_model("trellis_text_4gb"), "4gb")

    def test_windows_wsl_path_roundtrip_for_workspace_path(self):
        original = r"C:\repo\SynapseS1\data\outputs\gen_1"
        wsl_path = windows_to_wsl_path(original)
        self.assertTrue(wsl_path.startswith("/mnt/c/"))
        self.assertEqual(wsl_to_windows_path(wsl_path).lower(), original.lower())

    def test_host_path_to_sidecar_path_uses_workspace_mount_in_docker_mode(self):
        workspace_root = Path(r"C:\repo\SynapseS1_updated")
        bundle_path = workspace_root / "data" / "outputs" / "gen_test"
        with mock.patch("trellis_runtime.os.name", "nt"):
            with mock.patch("trellis_runtime.get_workspace_root", return_value=workspace_root):
                with mock.patch("trellis_runtime.get_trellis_container_workspace", return_value="/workspace"):
                    result = host_path_to_sidecar_path(str(bundle_path))
        self.assertEqual(result, "/workspace/data/outputs/gen_test")


if __name__ == "__main__":
    unittest.main()
