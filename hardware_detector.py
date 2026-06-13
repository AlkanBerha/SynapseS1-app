"""
Hardware Detection & Compatibility Module
==========================================
Detects system hardware and checks model compatibility.
"""

import platform
import psutil
import logging
from typing import Dict, Optional, List
from dataclasses import dataclass

logger = logging.getLogger("SynapseS1.Hardware")

# Try NVML for NVIDIA GPUs
try:
    import pynvml
    HAS_NVML = True
except ImportError:
    pynvml = None
    HAS_NVML = False

# Try torch for generic GPU detection
try:
    import torch
    HAS_TORCH = True
except ImportError:
    torch = None
    HAS_TORCH = False


@dataclass
class HardwareInfo:
    """System hardware information"""
    os: str
    cpu_name: str
    cpu_cores: int
    ram_total_gb: float
    gpu_name: str
    gpu_count: int
    vram_total_gb: float
    device: str  # 'cuda' or 'cpu'
    detection_method: str  # 'nvml', 'torch', or 'cpu_only'


@dataclass
class CompatibilityStatus:
    """Model compatibility status"""
    compatible: bool
    level: str  # 'optimal', 'compatible', 'risky', 'incompatible'
    warnings: List[str]
    reason: Optional[str] = None


def detect_hardware() -> HardwareInfo:
    """
    Detect system hardware capabilities.
    Tries multiple methods for maximum compatibility.
    """
    
    # OS and CPU (always available)
    os_name = platform.system()
    cpu_name = platform.processor() or "Unknown CPU"
    cpu_cores = psutil.cpu_count(logical=False) or psutil.cpu_count()
    ram_total = round(psutil.virtual_memory().total / (1024**3), 1)
    
    # Default to CPU mode
    gpu_name = "No GPU / CPU Mode"
    gpu_count = 0
    vram_total = 0.0
    device = "cpu"
    detection_method = "cpu_only"
    
    # Try NVML first (most accurate for NVIDIA)
    if HAS_NVML and pynvml:
        try:
            pynvml.nvmlInit()
            gpu_count = pynvml.nvmlDeviceGetCount()
            if gpu_count > 0:
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                gpu_name_bytes = pynvml.nvmlDeviceGetName(handle)
                gpu_name = gpu_name_bytes.decode('utf-8') if isinstance(gpu_name_bytes, bytes) else str(gpu_name_bytes)
                
                mem_info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                vram_total = round(mem_info.total / (1024**3), 1)

                # Generation runs inside the Docker TRELLIS sidecar, which has
                # its own CUDA-enabled torch. The host venv intentionally has
                # no torch, so host torch.cuda must NOT gate device detection.
                # NVML seeing the GPU means the driver is present, which is
                # exactly what Docker Desktop's WSL2 GPU passthrough needs.
                device = "cuda"
                detection_method = "nvml"
                
                logger.info(f"GPU detected via NVML: {gpu_name} ({vram_total} GB VRAM) | device={device}")
                
                # Return early, NVML is most reliable
                return HardwareInfo(
                    os=os_name,
                    cpu_name=cpu_name,
                    cpu_cores=cpu_cores,
                    ram_total_gb=ram_total,
                    gpu_name=gpu_name,
                    gpu_count=gpu_count,
                    vram_total_gb=vram_total,
                    device=device,
                    detection_method=detection_method
                )
        except Exception as e:
            logger.warning(f"NVML detection failed: {e}")
            # Fall through to torch detection
    
    # Try PyTorch CUDA detection (works for NVIDIA and some AMD)
    if HAS_TORCH and torch:
        try:
            if torch.cuda.is_available():
                gpu_count = torch.cuda.device_count()
                gpu_name = torch.cuda.get_device_name(0)
                props = torch.cuda.get_device_properties(0)
                vram_total = round(props.total_memory / (1024**3), 1)
                device = "cuda"
                detection_method = "torch"
                
                logger.info(f"GPU detected via PyTorch: {gpu_name} ({vram_total} GB VRAM)")
        except Exception as e:
            logger.warning(f"PyTorch CUDA detection failed: {e}")
    
    # Return final result
    if device == "cpu":
        logger.warning("No GPU detected. Running in CPU mode (VERY SLOW).")
    
    return HardwareInfo(
        os=os_name,
        cpu_name=cpu_name,
        cpu_cores=cpu_cores,
        ram_total_gb=ram_total,
        gpu_name=gpu_name,
        gpu_count=gpu_count,
        vram_total_gb=vram_total,
        device=device,
        detection_method=detection_method
    )


def check_model_compatibility(
    model_metadata: Dict,
    hardware: HardwareInfo
) -> CompatibilityStatus:
    """
    Check if a model is compatible with current hardware.
    
    Args:
        model_metadata: Model info from registry (with minVRAM, recVRAM, etc.)
        hardware: Detected hardware info
    
    Returns:
        CompatibilityStatus with compatibility level and warnings
    """
    
    warnings = []
    
    # Extract requirements
    min_vram = model_metadata.get("minVRAM", 0)
    rec_vram = model_metadata.get("recVRAM", 0)
    min_ram = model_metadata.get("minRAM", 0)
    rec_ram = model_metadata.get("recRAM", 0)
    tags = model_metadata.get("tags", []) or []
    cpu_capable = bool(min_vram == 0 or "cpu-only" in tags)
    
    # Check VRAM (GPU)
    if hardware.device == "cpu":
        if cpu_capable:
            warnings.append("ℹ️ CPU mode is supported for this pipeline. Performance will be significantly slower without a GPU.")
        else:
            warnings.append("⚠️ No GPU detected. Generation will be EXTREMELY slow (30min+).")
        if min_vram > 0 and not cpu_capable:
            return CompatibilityStatus(
                compatible=False,
                level="incompatible",
                warnings=warnings,
                reason=f"This model requires a GPU with {min_vram}GB VRAM. You have: CPU mode."
            )
    else:
        # GPU available, check VRAM
        if hardware.vram_total_gb < min_vram:
            return CompatibilityStatus(
                compatible=False,
                level="incompatible",
                warnings=warnings,
                reason=f"Insufficient VRAM: {hardware.vram_total_gb}GB < {min_vram}GB minimum."
            )
        elif hardware.vram_total_gb < rec_vram:
            warnings.append(f"⚠️ VRAM below recommended ({hardware.vram_total_gb}GB < {rec_vram}GB). May be slower or lower quality.")
    
    # Check RAM
    if hardware.ram_total_gb < min_ram:
        return CompatibilityStatus(
            compatible=False,
            level="incompatible",
            warnings=warnings,
            reason=f"Insufficient RAM: {hardware.ram_total_gb}GB < {min_ram}GB minimum."
        )
    elif hardware.ram_total_gb < rec_ram:
        warnings.append(f"ℹ️ RAM below recommended ({hardware.ram_total_gb}GB < {rec_ram}GB). Should work but may swap to disk.")
    
    # Determine level
    if len(warnings) == 0:
        level = "optimal"
    elif len(warnings) <= 1:
        level = "compatible"
    else:
        level = "risky"
    
    return CompatibilityStatus(
        compatible=True,
        level=level,
        warnings=warnings
    )


def get_hardware_summary() -> Dict:
    """Get hardware info as a dictionary for API responses"""
    hw = detect_hardware()
    return {
        "os": hw.os,
        "cpu": hw.cpu_name,
        "cpu_cores": hw.cpu_cores,
        "ram_gb": hw.ram_total_gb,
        "gpu": hw.gpu_name,
        "gpu_count": hw.gpu_count,
        "vram_gb": hw.vram_total_gb,
        "device": hw.device,
        "detection": hw.detection_method
    }


if __name__ == "__main__":
    # Test hardware detection
    logging.basicConfig(level=logging.INFO)
    
    print("\n" + "="*60)
    print("HARDWARE DETECTION TEST")
    print("="*60)
    
    hw = detect_hardware()
    
    print(f"\nOS: {hw.os}")
    print(f"CPU: {hw.cpu_name} ({hw.cpu_cores} cores)")
    print(f"RAM: {hw.ram_total_gb} GB")
    print(f"GPU: {hw.gpu_name}")
    print(f"VRAM: {hw.vram_total_gb} GB")
    print(f"Device: {hw.device}")
    print(f"Detection Method: {hw.detection_method}")
    
    print("\n" + "="*60)
    
    # Test compatibility check
    test_model = {
        "name": "Test Model",
        "minVRAM": 6.0,
        "recVRAM": 8.0,
        "minRAM": 12.0,
        "recRAM": 16.0
    }
    
    compat = check_model_compatibility(test_model, hw)
    
    print(f"\nCompatibility Test:")
    print(f"  Status: {compat.level.upper()}")
    print(f"  Compatible: {compat.compatible}")
    if compat.warnings:
        print(f"  Warnings:")
        for w in compat.warnings:
            print(f"    - {w}")
    if compat.reason:
        print(f"  Reason: {compat.reason}")
    
    print("\n" + "="*60)
