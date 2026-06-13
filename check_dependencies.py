import importlib
import logging
import sys
from pathlib import Path

from backend_config import load_registry_file
from trellis_runtime import (
    detect_docker_status,
    query_trellis_docker_container_status,
    query_trellis_sidecar_status,
)


Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    filename='logs/system_check.log',
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)


def log_and_print(msg, level="info"):
    if level == "info":
        logging.info(msg)
        print(f"      [INFO] {msg}")
    elif level == "error":
        logging.error(msg)
        print(f"      [FAIL] {msg}")
    elif level == "warn":
        logging.warning(msg)
        print(f"      [WARN] {msg}")


def check_python_runtime():
    log_and_print(f"Python Runtime: {sys.version.split()[0]}")
    return True


def check_host_python_packages():
    required_modules = {
        "numpy": "numpy",
        "scipy": "scipy",
        "trimesh": "trimesh",
        "scikit-image": "skimage",
    }
    missing = []
    for label, module_name in required_modules.items():
        try:
            importlib.import_module(module_name)
        except Exception as exc:
            missing.append(f"{label} ({exc})")
    if missing:
        log_and_print(f"Host Python packages missing/broken: {', '.join(missing)}", "warn")
        return False
    log_and_print("Host Python packages: numpy + scipy + trimesh + scikit-image ready")
    return True


def check_registry():
    registry_path = Path("data/models/registry.json")
    if not registry_path.exists():
        log_and_print("Model registry missing: data/models/registry.json", "warn")
        return False

    try:
        models = load_registry_file(str(registry_path.parent))
        for model_id in ("trellis_text_base", "trellis_text_8gb", "trellis_text_4gb"):
            if not models.get(model_id):
                log_and_print(f"{model_id} registry entry not found.", "warn")
                return False
        log_and_print("Model registry: trellis_text_base + trellis_text_8gb + trellis_text_4gb entries found")
        return True
    except Exception as exc:
        log_and_print(f"Failed to parse registry: {exc}", "warn")
        return False


def check_docker():
    status = detect_docker_status()
    if not status.get("available"):
        log_and_print(f"Docker: unavailable ({status.get('error') or 'docker not found'})", "warn")
        return False
    if not status.get("daemon_reachable"):
        log_and_print(f"Docker: daemon offline ({status.get('error') or 'docker version failed'})", "warn")
        return False
    if not status.get("compose_available"):
        log_and_print(f"Docker Compose: unavailable ({status.get('error') or 'docker compose not found'})", "warn")
        return False
    log_and_print("Docker: ready (daemon + compose available)")
    return True


def check_trellis_container():
    status = query_trellis_docker_container_status()
    if not status.get("available"):
        log_and_print(
            f"TRELLIS container: offline ({status.get('container_name')} / {status.get('state')}, {status.get('error') or 'not running'})",
            "warn",
        )
        return False
    health = status.get("health") or "no-healthcheck"
    image = status.get("image") or "unknown-image"
    log_and_print(f"TRELLIS container: running ({health}, {image})")
    return True


def check_trellis_sidecar():
    status = query_trellis_sidecar_status()
    if not status.get("available"):
        log_and_print(
            f"TRELLIS sidecar: offline at {status.get('service_url')} ({status.get('error') or 'health check failed'})",
            "warn",
        )
        return False
    model = status.get("actual_model") or status.get("model") or "unknown"
    device = status.get("device") or "unknown"
    queue_depth = int(status.get("queue_depth") or 0)
    worker_mode = status.get("worker_mode") or "split"
    restart_count = int(status.get("restart_count") or 0)
    log_and_print(f"TRELLIS sidecar: online ({model} on {device}, mode={worker_mode}, queue={queue_depth}, restarts={restart_count})")
    return True


if __name__ == "__main__":
    print("      -----------------------------------")
    python_ok = check_python_runtime()
    python_packages_ok = check_host_python_packages()
    registry_ok = check_registry()
    docker_ok = check_docker()
    container_ok = check_trellis_container()
    trellis_ok = check_trellis_sidecar()
    print("      -----------------------------------")

    if not registry_ok:
        log_and_print("Check data/models/registry.json or restart the backend to regenerate defaults.", "warn")
    if not docker_ok:
        log_and_print("Install Docker Desktop (WSL2 backend) with an up-to-date host NVIDIA driver. Run INSTALL.bat for automatic setup.", "warn")
    if not container_ok:
        log_and_print("Build and start the Docker sidecar with INSTALL.bat or LAUNCH.bat option [1].", "warn")
    if not trellis_ok:
        log_and_print("Start the local Docker stack with `powershell -ExecutionPolicy Bypass -File .\\start_synapses1.ps1`.", "warn")

    sys.exit(0 if python_ok and python_packages_ok and registry_ok else 1)
