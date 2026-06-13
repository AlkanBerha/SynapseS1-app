from __future__ import annotations

import copy
import time
import psutil
import traceback
from threading import Lock, Thread
from typing import Any, Dict, List, Optional

from backend_config import fallback_hardware_summary, load_registry_file, logger


class HardwareService:
    def __init__(self) -> None:
        self._module = None
        self._module_loaded = False
        self._module_error: Optional[str] = None
        self._summary_cache: Optional[Dict[str, Any]] = None
        self._hardware_cache = None
        self._lock = Lock()
        self._prime_started = False

    def _load_module(self) -> None:
        if self._module_loaded:
            return
        with self._lock:
            if self._module_loaded:
                return
            try:
                import hardware_detector as hardware_module

                self._module = hardware_module
                self._module_error = None
                logger.info("Hardware detector loaded lazily.")
            except Exception as exc:
                self._module = None
                self._module_error = str(exc)
                logger.warning("Hardware detector unavailable; using fallback summary.")
            finally:
                self._module_loaded = True

    def detect_hardware(self):
        if self._hardware_cache is not None:
            return self._hardware_cache
        self._load_module()
        if self._module is None:
            return None
        with self._lock:
            if self._hardware_cache is not None:
                return self._hardware_cache
            try:
                self._hardware_cache = self._module.detect_hardware()
                self._summary_cache = self._module.get_hardware_summary()
            except Exception:
                logger.warning("Hardware detection failed; using fallback summary.", exc_info=True)
                self._hardware_cache = None
                if self._summary_cache is None:
                    self._summary_cache = fallback_hardware_summary()
            return self._hardware_cache

    def get_hardware_summary(self, allow_heavy: bool = True) -> Dict[str, Any]:
        if self._summary_cache is not None:
            return copy.deepcopy(self._summary_cache)
        if allow_heavy:
            hardware = self.detect_hardware()
            if hardware is not None and self._summary_cache is not None:
                return copy.deepcopy(self._summary_cache)
        self._summary_cache = fallback_hardware_summary()
        return copy.deepcopy(self._summary_cache)

    def prime_hardware_async(self) -> None:
        if self._prime_started:
            return
        with self._lock:
            if self._prime_started:
                return
            self._prime_started = True

        def _prime() -> None:
            try:
                self.detect_hardware()
            except Exception:
                logger.warning("Background hardware detection failed.", exc_info=True)

        Thread(target=_prime, name="synapses1-hardware-prime", daemon=True).start()

    def get_system_stats(self) -> Dict[str, Any]:
        summary = self.get_hardware_summary(allow_heavy=False)
        stats = {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "ram_used": round(psutil.virtual_memory().used / (1024**3), 1),
            "ram_total": summary.get("ram_gb", round(psutil.virtual_memory().total / (1024**3), 1)),
            "vram_used": 0.0,
            "vram_total": summary.get("vram_gb", 0.0),
            "gpu_name": summary.get("gpu", "Unknown GPU"),
        }
        # Use pynvml (nvidia-ml-py) to read real VRAM from the GPU driver.
        # torch.cuda.memory_allocated() only reflects host-process allocations and
        # misses the TRELLIS Docker sidecar's GPU usage entirely.
        try:
            import pynvml  # nvidia-ml-py, already in requirements.txt as nvidia-ml-py
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem_info = pynvml.nvmlDeviceGetMemoryInfo(handle)
            stats["vram_used"] = round(mem_info.used / (1024 ** 3), 1)
            stats["vram_total"] = round(mem_info.total / (1024 ** 3), 1)
        except Exception:
            # Fall back to torch host-process read if pynvml unavailable
            if self._module is not None and summary.get("device") == "cuda":
                try:
                    torch_module = getattr(self._module, "torch", None)
                    if torch_module is not None and torch_module.cuda.is_available():
                        stats["vram_used"] = round(torch_module.cuda.memory_allocated(0) / (1024 ** 3), 1)
                except Exception:
                    pass
        return stats

    def enrich_models_with_compatibility(
        self,
        models: List[Dict[str, Any]],
        allow_heavy: bool = True,
    ) -> List[Dict[str, Any]]:
        cloned = copy.deepcopy(models)
        hardware = self.detect_hardware() if allow_heavy else self._hardware_cache
        if hardware is None or self._module is None:
            return cloned
        for model in cloned:
            if not model.get("installed"):
                continue
            try:
                compatibility = self._module.check_model_compatibility(model, hardware)
                model["compatibility"] = {
                    "level": compatibility.level,
                    "compatible": compatibility.compatible,
                    "warnings": compatibility.warnings,
                    "reason": compatibility.reason,
                }
            except Exception:
                logger.warning("Compatibility enrichment failed.", exc_info=True)
        return cloned

    def check_model_compatibility(self, model: Dict[str, Any], allow_heavy: bool = True) -> Optional[Dict[str, Any]]:
        hardware = self.detect_hardware() if allow_heavy else self._hardware_cache
        if hardware is None or self._module is None:
            return None
        compatibility = self._module.check_model_compatibility(model, hardware)
        return {
            "level": compatibility.level,
            "compatible": compatibility.compatible,
            "warnings": compatibility.warnings,
            "reason": compatibility.reason,
        }


class EngineService:
    def __init__(
        self,
        output_dir: str,
        models_dir: str,
        hardware_service: HardwareService,
        engine_factory=None,
    ) -> None:
        self.output_dir = output_dir
        self.models_dir = models_dir
        self.hardware_service = hardware_service
        self._engine_factory = engine_factory or self._build_engine
        self._engine = None
        self._lock = Lock()
        self.state = "uninitialized"
        self.error: Optional[str] = None
        self.initialized_at: Optional[float] = None
        self._registry_cache = load_registry_file(self.models_dir)
        self._init_attempt: int = 0
        self._next_retry_at: float = 0.0

    def _build_engine(self):
        from ai_engine import AIGenerator

        hardware_summary = self.hardware_service.get_hardware_summary(allow_heavy=False)
        device = str(hardware_summary.get("device") or "cpu")

        # Log GPU state for diagnostics
        try:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            gpu_name = pynvml.nvmlDeviceGetName(handle)
            logger.info(
                "[GPU] %s — VRAM total=%.1fGB used=%.1fGB free=%.1fGB",
                gpu_name,
                mem.total / 1e9,
                mem.used / 1e9,
                mem.free / 1e9,
            )
        except Exception:
            logger.debug("[GPU] pynvml not available, skipping VRAM diagnostics.")

        return AIGenerator(device=device, output_dir=self.output_dir, models_dir=self.models_dir)

    def ensure_engine(self):
        if self._engine is not None:
            return self._engine
        with self._lock:
            if self._engine is not None:
                return self._engine
            # Respect backoff window after previous failures
            now = time.time()
            if self._init_attempt > 0 and now < self._next_retry_at:
                wait_secs = self._next_retry_at - now
                raise RuntimeError(
                    f"AI Engine initialization is backing off; retry in {wait_secs:.0f}s "
                    f"(attempt {self._init_attempt} failed: {self.error})"
                )
            self.state = "warming"
            self.error = None
            try:
                logger.info("Initializing AI engine (attempt %d)...", self._init_attempt + 1)
                self._engine = self._engine_factory()
                self._registry_cache = load_registry_file(self.models_dir)
                self.state = "ready"
                self.initialized_at = time.time()
                self._init_attempt = 0
                self._next_retry_at = 0.0
                logger.info("AI engine is ready.")
                return self._engine
            except Exception as exc:
                self._engine = None
                self.state = "degraded"
                self.error = str(exc)
                self._init_attempt += 1
                # Exponential backoff: 5s, 10s, 20s, 40s, capped at 60s
                backoff = min(5.0 * (2 ** (self._init_attempt - 1)), 60.0)
                self._next_retry_at = time.time() + backoff
                logger.error(
                    "AI engine initialization failed (attempt %d); next retry in %.0fs.",
                    self._init_attempt, backoff,
                )
                logger.error(traceback.format_exc())
                raise RuntimeError(f"AI Engine failed to initialize: {exc}") from exc

    def list_models(self, include_compatibility: bool = False, allow_heavy: bool = False) -> List[Dict[str, Any]]:
        models = [copy.deepcopy(model) for model in self._registry_cache.values()]
        if include_compatibility:
            return self.hardware_service.enrich_models_with_compatibility(models, allow_heavy=allow_heavy)
        return models

    def get_model(self, model_id: str) -> Optional[Dict[str, Any]]:
        model = self._registry_cache.get(model_id)
        return copy.deepcopy(model) if model else None

    def generate(self, **kwargs):
        engine = self.ensure_engine()
        result = engine.generate_trellis_text(**kwargs)
        self.state = "ready"
        self.error = None
        return result

    def get_status(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "error": self.error,
            "initialized_at": self.initialized_at,
            "device": getattr(self._engine, "device", "cpu"),
            "output_dir": self.output_dir,
            "models_dir": self.models_dir,
        }
