from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import PurePosixPath
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional


DEFAULT_TRELLIS_MODEL = "microsoft/TRELLIS-text-base"
DEFAULT_TRELLIS_URL = "http://127.0.0.1:8567"
DEFAULT_TRELLIS_CONTAINER_WORKSPACE = "/workspace"
DEFAULT_TRELLIS_DOCKER_COMPOSE_FILE = "docker-compose.trellis.yml"
DEFAULT_TRELLIS_DOCKER_SERVICE = "trellis-sidecar"
DEFAULT_TRELLIS_DOCKER_CONTAINER = "synapses1-trellis-sidecar"
DEFAULT_TRELLIS_DOCKER_PROJECT = "synapses1"
DEFAULT_TRELLIS_RUNTIME_PROFILE = "12gb"
TRELLIS_MODEL_RUNTIME_PROFILES: Dict[str, str] = {
    "trellis_text_base": "12gb",
    "trellis_text_8gb": "8gb",
    "trellis_text_4gb": "4gb",
}
TRELLIS_PROFILE_BUDGETS: Dict[str, Dict[str, Dict[str, Any]]] = {
    "12gb": {
        "candidate_count": {"fast": 1, "balanced": 1, "detailed": 2, "detailed_plus": 2},
        "texture_size": {"fast": 512, "balanced": 768, "detailed": 1024, "detailed_plus": 1280},
        "export_views": {"fast": 24, "balanced": 36, "detailed": 48, "detailed_plus": 64},
        "bake_steps": {"fast": 384, "balanced": 640, "detailed": 896, "detailed_plus": 1280},
        "simplify_ratio": {"fast": 0.92, "balanced": 0.95, "detailed": 0.975, "detailed_plus": 0.985},
        "fill_hole_views": {"fast": 160, "balanced": 224, "detailed": 320, "detailed_plus": 384},
        "render_resolution_floor": {"fast": 512, "balanced": 512, "detailed": 512, "detailed_plus": 512},
        "scorer_enabled": {"fast": False, "balanced": False, "detailed": True, "detailed_plus": True},
    },
    "8gb": {
        "candidate_count": {"fast": 1, "balanced": 1, "detailed": 1, "detailed_plus": 2},
        "texture_size": {"fast": 384, "balanced": 512, "detailed": 640, "detailed_plus": 768},
        "export_views": {"fast": 16, "balanced": 24, "detailed": 32, "detailed_plus": 40},
        "bake_steps": {"fast": 256, "balanced": 384, "detailed": 512, "detailed_plus": 640},
        "simplify_ratio": {"fast": 0.9, "balanced": 0.93, "detailed": 0.955, "detailed_plus": 0.97},
        "fill_hole_views": {"fast": 96, "balanced": 144, "detailed": 192, "detailed_plus": 256},
        "render_resolution_floor": {"fast": 384, "balanced": 384, "detailed": 512, "detailed_plus": 512},
        "scorer_enabled": {"fast": False, "balanced": False, "detailed": False, "detailed_plus": True},
    },
    "4gb": {
        "candidate_count": {"fast": 1, "balanced": 1, "detailed": 1, "detailed_plus": 1},
        "texture_size": {"fast": 256, "balanced": 384, "detailed": 512, "detailed_plus": 640},
        "export_views": {"fast": 12, "balanced": 16, "detailed": 20, "detailed_plus": 24},
        "bake_steps": {"fast": 160, "balanced": 256, "detailed": 352, "detailed_plus": 448},
        "simplify_ratio": {"fast": 0.88, "balanced": 0.9, "detailed": 0.93, "detailed_plus": 0.95},
        "fill_hole_views": {"fast": 72, "balanced": 96, "detailed": 128, "detailed_plus": 160},
        "render_resolution_floor": {"fast": 256, "balanced": 320, "detailed": 384, "detailed_plus": 512},
        "scorer_enabled": {"fast": False, "balanced": False, "detailed": False, "detailed_plus": False},
    },
}


def get_trellis_model_name() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_MODEL") or DEFAULT_TRELLIS_MODEL).strip()


def get_trellis_base_url() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_URL") or DEFAULT_TRELLIS_URL).strip().rstrip("/")


def get_trellis_runtime() -> str:
    return "trellis_docker"


def get_trellis_container_workspace() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE") or DEFAULT_TRELLIS_CONTAINER_WORKSPACE).strip().rstrip("/")


def get_trellis_docker_compose_file() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_DOCKER_COMPOSE_FILE") or DEFAULT_TRELLIS_DOCKER_COMPOSE_FILE).strip()


def get_trellis_docker_service_name() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_DOCKER_SERVICE") or DEFAULT_TRELLIS_DOCKER_SERVICE).strip()


def get_trellis_docker_container_name() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_DOCKER_CONTAINER") or DEFAULT_TRELLIS_DOCKER_CONTAINER).strip()


def get_trellis_docker_project() -> str:
    return (os.environ.get("SYNAPSES1_TRELLIS_DOCKER_PROJECT") or DEFAULT_TRELLIS_DOCKER_PROJECT).strip()


def get_workspace_root() -> Path:
    return Path(__file__).resolve().parent


def prompt_to_seed(prompt: str) -> int:
    digest = hashlib.sha256(str(prompt or "").encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def normalize_trellis_runtime_profile(runtime_profile: Optional[str] = None) -> str:
    normalized = str(runtime_profile or DEFAULT_TRELLIS_RUNTIME_PROFILE).strip().lower()
    if normalized in TRELLIS_PROFILE_BUDGETS:
        return normalized
    return DEFAULT_TRELLIS_RUNTIME_PROFILE


def get_trellis_runtime_profile_for_model(model_id: str) -> str:
    return normalize_trellis_runtime_profile(TRELLIS_MODEL_RUNTIME_PROFILES.get(str(model_id or "").strip().lower()))


def is_trellis_model_id(model_id: str) -> bool:
    return str(model_id or "").strip().lower() in TRELLIS_MODEL_RUNTIME_PROFILES


def _quality_budget(budget_name: str, quality_mode: str, runtime_profile: Optional[str] = None) -> Any:
    normalized_quality = str(quality_mode or "balanced").strip().lower()
    normalized_profile = normalize_trellis_runtime_profile(runtime_profile)
    profile_budget = TRELLIS_PROFILE_BUDGETS.get(normalized_profile, TRELLIS_PROFILE_BUDGETS[DEFAULT_TRELLIS_RUNTIME_PROFILE])
    quality_budget = profile_budget.get(budget_name, {})
    if normalized_quality in quality_budget:
        return quality_budget[normalized_quality]
    fallback_quality = str(quality_mode or "balanced").strip().lower()
    return TRELLIS_PROFILE_BUDGETS[DEFAULT_TRELLIS_RUNTIME_PROFILE][budget_name].get(fallback_quality, TRELLIS_PROFILE_BUDGETS[DEFAULT_TRELLIS_RUNTIME_PROFILE][budget_name]["balanced"])


def quality_mode_candidate_count(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("candidate_count", normalized, runtime_profile))


def quality_mode_texture_size(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("texture_size", normalized, runtime_profile))


def quality_mode_export_views(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("export_views", normalized, runtime_profile))


def quality_mode_bake_steps(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("bake_steps", normalized, runtime_profile))


def quality_mode_simplify_ratio(quality_mode: str, runtime_profile: Optional[str] = None) -> float:
    normalized = str(quality_mode or "balanced").strip().lower()
    return float(_quality_budget("simplify_ratio", normalized, runtime_profile))


def quality_mode_fill_hole_views(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("fill_hole_views", normalized, runtime_profile))


def quality_mode_render_resolution_floor(quality_mode: str, runtime_profile: Optional[str] = None) -> int:
    normalized = str(quality_mode or "balanced").strip().lower()
    return int(_quality_budget("render_resolution_floor", normalized, runtime_profile))


def quality_mode_scorer_enabled(quality_mode: str, runtime_profile: Optional[str] = None) -> bool:
    normalized = str(quality_mode or "balanced").strip().lower()
    return bool(_quality_budget("scorer_enabled", normalized, runtime_profile))


def downgrade_quality_mode(quality_mode: str) -> Optional[str]:
    normalized = str(quality_mode or "balanced").strip().lower()
    if normalized == "detailed_plus":
        return "detailed"
    if normalized == "detailed":
        return "balanced"
    if normalized == "balanced":
        return "fast"
    return None


def windows_to_wsl_path(path: str) -> str:
    normalized = str(Path(path).resolve())
    if len(normalized) >= 2 and normalized[1] == ":":
        drive = normalized[0].lower()
        suffix = normalized[2:].replace("\\", "/")
        return f"/mnt/{drive}{suffix}"
    return normalized.replace("\\", "/")


def wsl_to_windows_path(path: str) -> str:
    normalized = str(path or "").strip()
    if normalized.startswith("/mnt/") and len(normalized) > 6:
        drive = normalized[5]
        suffix = normalized[6:].replace("/", "\\")
        return f"{drive.upper()}:{suffix}"
    return normalized.replace("/", "\\")


def host_path_to_sidecar_path(path: str) -> str:
    resolved = Path(path).resolve()
    if os.name != "nt":
        return str(resolved)
    workspace_root = get_workspace_root()
    container_workspace = get_trellis_container_workspace() or DEFAULT_TRELLIS_CONTAINER_WORKSPACE
    try:
        relative = resolved.relative_to(workspace_root)
        return str(PurePosixPath(container_workspace) / PurePosixPath(relative.as_posix()))
    except ValueError:
        return windows_to_wsl_path(str(resolved))


def _run_subprocess(command: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _normalize_cli_text(value: str) -> str:
    text = str(value or "")
    if "\x00" in text:
        text = text.replace("\x00", "")
    return text.replace("\ufeff", "").strip()


def detect_docker_status(timeout: float = 8.0) -> Dict[str, Any]:
    docker_bin = shutil.which("docker.exe") or shutil.which("docker")
    status: Dict[str, Any] = {
        "available": False,
        "binary": docker_bin,
        "compose_available": False,
        "daemon_reachable": False,
        "container_name": get_trellis_docker_container_name(),
        "service_name": get_trellis_docker_service_name(),
        "project": get_trellis_docker_project(),
        "error": None,
    }
    if not docker_bin:
        status["error"] = "docker not found"
        return status

    status["available"] = True
    try:
        version = _run_subprocess([docker_bin, "version"], timeout=timeout)
        if version.returncode == 0:
            status["daemon_reachable"] = True
        else:
            status["error"] = _normalize_cli_text(version.stderr) or _normalize_cli_text(version.stdout) or "docker daemon unavailable"
            return status
        compose = _run_subprocess([docker_bin, "compose", "version"], timeout=timeout)
        status["compose_available"] = compose.returncode == 0
        if compose.returncode != 0 and not status.get("error"):
            status["error"] = _normalize_cli_text(compose.stderr) or _normalize_cli_text(compose.stdout) or "docker compose unavailable"
    except Exception as exc:
        status["error"] = str(exc)
    return status


def query_trellis_docker_container_status(timeout: float = 8.0) -> Dict[str, Any]:
    docker = detect_docker_status(timeout=timeout)
    status: Dict[str, Any] = {
        "available": False,
        "container_name": get_trellis_docker_container_name(),
        "service_name": get_trellis_docker_service_name(),
        "project": get_trellis_docker_project(),
        "state": "missing",
        "health": None,
        "image": None,
        "error": docker.get("error"),
    }
    if not docker.get("daemon_reachable"):
        return status

    docker_bin = str(docker.get("binary"))
    container_name = get_trellis_docker_container_name()
    inspect = _run_subprocess(
        [
            docker_bin,
            "inspect",
            container_name,
            "--format",
            "{{json .State}}|{{json .Config.Image}}",
        ],
        timeout=timeout,
    )
    if inspect.returncode != 0:
        status["error"] = _normalize_cli_text(inspect.stderr) or _normalize_cli_text(inspect.stdout) or status.get("error")
        return status
    raw = _normalize_cli_text(inspect.stdout)
    if "|" not in raw:
        status["error"] = "Unexpected docker inspect output"
        return status
    state_json, image_json = raw.split("|", 1)
    try:
        state = json.loads(state_json)
        image = json.loads(image_json)
    except Exception as exc:
        status["error"] = str(exc)
        return status
    status["image"] = image
    if isinstance(state, dict):
        status["state"] = "running" if state.get("Running") else "stopped"
        health = state.get("Health") or {}
        if isinstance(health, dict):
            status["health"] = health.get("Status")
        status["available"] = bool(state.get("Running"))
    return status


def query_trellis_sidecar_status(timeout: float = 1.5) -> Dict[str, Any]:
    base_url = get_trellis_base_url()
    status: Dict[str, Any] = {
        "available": False,
        "runtime": "trellis_docker",
        "service_url": base_url,
        "model": get_trellis_model_name(),
        "cuda_available": False,
        "device": "unknown",
        "actual_model": None,
        "attention_backend": None,
        "preloaded": False,
        "error": None,
    }
    try:
        request = urllib.request.Request(
            f"{base_url}/health",
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        if isinstance(payload, dict):
            status.update(payload)
            status["available"] = bool(payload.get("available"))
            status.setdefault("runtime", "trellis_docker")
            status.setdefault("service_url", base_url)
        return status
    except urllib.error.URLError as exc:
        status["error"] = str(exc.reason)
    except Exception as exc:
        status["error"] = str(exc)
    return status


class TrellisSidecarClient:
    def __init__(self, base_url: Optional[str] = None) -> None:
        self.base_url = (base_url or get_trellis_base_url()).rstrip("/")

    @staticmethod
    def _should_retry_request(exc: Exception) -> bool:
        if isinstance(exc, urllib.error.HTTPError):
            return False
        if isinstance(exc, (http.client.RemoteDisconnected, TimeoutError, ConnectionError)):
            return True
        if isinstance(exc, urllib.error.URLError):
            return isinstance(exc.reason, (http.client.RemoteDisconnected, TimeoutError, ConnectionError, OSError))
        return False

    def _request_json(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 30.0) -> Dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method.upper())
        attempts = 3 if method.upper() == "POST" and path == "/jobs" else 1
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    body = response.read().decode("utf-8", errors="replace")
                parsed = json.loads(body)
                if not isinstance(parsed, dict):
                    raise RuntimeError("Sidecar returned a non-object JSON response.")
                return parsed
            except Exception as exc:
                last_error = exc
                if attempt >= attempts - 1 or not self._should_retry_request(exc):
                    raise
                time.sleep(0.35 * (attempt + 1))
        if last_error is not None:
            raise last_error
        raise RuntimeError("Sidecar request failed without an exception.")

    def health(self, timeout: float = 2.0) -> Dict[str, Any]:
        return self._request_json("GET", "/health", timeout=timeout)

    def create_job(
        self,
        *,
        prompt: str,
        quality_mode: str,
        runtime_profile: Optional[str] = None,
        target_size_mm: float,
        bundle_dir: str,
        seed: Optional[int] = None,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        payload = {
            "prompt": str(prompt or "").strip(),
            "quality_mode": str(quality_mode or "balanced").strip().lower(),
            "runtime_profile": normalize_trellis_runtime_profile(runtime_profile),
            "seed": int(seed) if seed is not None else prompt_to_seed(prompt),
            "target_size_mm": float(target_size_mm),
            "bundle_dir_linux": host_path_to_sidecar_path(bundle_dir),
        }
        return self._request_json("POST", "/jobs", payload=payload, timeout=timeout)

    def get_job(self, job_id: str, timeout: float = 30.0) -> Dict[str, Any]:
        return self._request_json("GET", f"/jobs/{job_id}", timeout=timeout)

    def cancel_job(self, job_id: str, timeout: float = 10.0) -> Dict[str, Any]:
        return self._request_json("POST", f"/jobs/{job_id}/cancel", timeout=timeout)

    def generate(
        self,
        *,
        prompt: str,
        quality_mode: str,
        runtime_profile: Optional[str] = None,
        target_size_mm: float,
        bundle_dir: str,
        seed: Optional[int] = None,
        timeout: float = 900.0,
        poll_interval: float = 1.0,
    ) -> Dict[str, Any]:
        created = self.create_job(
            prompt=prompt,
            quality_mode=quality_mode,
            runtime_profile=runtime_profile,
            target_size_mm=target_size_mm,
            bundle_dir=bundle_dir,
            seed=seed,
            timeout=min(timeout, 30.0),
        )
        job_id = str(created.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("TRELLIS sidecar did not return a job_id.")

        started_at = time.monotonic()
        while True:
            job = self.get_job(job_id, timeout=min(30.0, timeout))
            if str(job.get("status") or "").lower() not in {"queued", "running"}:
                return job
            if (time.monotonic() - started_at) >= float(timeout):
                raise TimeoutError(f"TRELLIS sidecar job {job_id} exceeded {timeout:.0f}s.")
            time.sleep(max(0.2, float(poll_interval)))
