"""Device handling: every ONNX Runtime session is built here, on exactly one device.

- ``cpu``: providers = ['CPUExecutionProvider'] only (``openvino=True`` uses OpenVINO instead).
  Works in either venv.
- ``gpu``: providers = ['CUDAExecutionProvider']. After creating a session we check that CUDA is
  really the first active provider; if not we raise :class:`DeviceError` (callers exit with
  code 2). Never a silent CPU fallback; ``allow_cpu_fallback`` exists for testing only.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("facecore.device")

EXIT_DEVICE_ERROR = 2


class DeviceError(RuntimeError):
    """The requested device is not usable. Exit with code 2."""


@dataclass
class DeviceConfig:
    device: str = "cpu"                 # "cpu" | "gpu"
    openvino: bool = False
    allow_cpu_fallback: bool = False    # testing only
    gpu_id: int = 0
    fp16: bool = False                  # experiment (GPU recogniser)
    active_providers: dict[str, list[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.device not in ("cpu", "gpu"):
            raise ValueError(f"device must be 'cpu' or 'gpu', got {self.device!r}")


def _ort():
    import onnxruntime as ort

    return ort


def preload_cuda() -> None:
    """Load CUDA/cuDNN DLLs shipped by the onnxruntime-gpu[cuda,cudnn] wheels (ORT >= 1.21)."""
    ort = _ort()
    if hasattr(ort, "preload_dlls"):
        try:
            ort.preload_dlls()
        except Exception as e:  # pragma: no cover - depends on host
            log.warning("onnxruntime.preload_dlls failed: %s", e)


def available_providers() -> list[str]:
    return list(_ort().get_available_providers())


def make_session(model_path: str | Path, cfg: DeviceConfig, *, intra_threads: int | None = None,
                 inter_threads: int = 1, name: str | None = None):
    """Create an InferenceSession on cfg.device with explicit thread counts."""
    ort = _ort()
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    if intra_threads:
        so.intra_op_num_threads = int(intra_threads)
    so.inter_op_num_threads = int(inter_threads)
    so.log_severity_level = 3

    label = name or Path(model_path).stem
    if cfg.device == "cpu":
        if cfg.openvino:
            if "OpenVINOExecutionProvider" not in ort.get_available_providers():
                raise DeviceError("--openvino requested but onnxruntime-openvino is not installed")
            providers: list = [("OpenVINOExecutionProvider", {"device_type": "CPU"})]
        else:
            providers = ["CPUExecutionProvider"]
        sess = ort.InferenceSession(str(model_path), sess_options=so, providers=providers)
        active = sess.get_providers()
        want = "OpenVINOExecutionProvider" if cfg.openvino else "CPUExecutionProvider"
        if active[0] != want:
            raise DeviceError(f"{label}: expected {want}, got {active}")
    else:
        if "CUDAExecutionProvider" not in ort.get_available_providers() and not cfg.allow_cpu_fallback:
            raise DeviceError(
                "GPU mode needs onnxruntime-gpu with CUDAExecutionProvider; available providers: "
                f"{ort.get_available_providers()}. Use the GPU venv (requirements-gpu.txt).")
        preload_cuda()
        cuda_opts = {"device_id": cfg.gpu_id, "cudnn_conv_algo_search": "HEURISTIC",
                     "arena_extend_strategy": "kSameAsRequested"}
        providers = [("CUDAExecutionProvider", cuda_opts)]
        if cfg.allow_cpu_fallback:
            providers.append("CPUExecutionProvider")
        try:
            sess = ort.InferenceSession(str(model_path), sess_options=so, providers=providers)
        except Exception as e:
            if not cfg.allow_cpu_fallback:
                raise DeviceError(f"{label}: could not create a CUDA session: {e}") from e
            sess = ort.InferenceSession(str(model_path), sess_options=so,
                                        providers=["CPUExecutionProvider"])
        active = sess.get_providers()
        if active[0] != "CUDAExecutionProvider":
            msg = (f"{label}: CUDAExecutionProvider is not active (got {active}). Check the NVIDIA "
                   "driver (CUDA 12) and CUDA_VISIBLE_DEVICES. Refusing to fall back to CPU.")
            if not cfg.allow_cpu_fallback:
                raise DeviceError(msg)
            log.warning("%s (continuing: --allow-cpu-fallback)", msg)
    cfg.active_providers[label] = list(sess.get_providers())
    return sess


def physical_cores() -> int:
    try:
        import psutil

        n = psutil.cpu_count(logical=False)
        if n:
            return int(n)
    except Exception:  # pragma: no cover
        pass
    return max(1, (os.cpu_count() or 2) // 2)


def default_recognizer_workers() -> int:
    """CPU profile: W = physical cores - 3 worker threads (minimum 2)."""
    return max(2, physical_cores() - 3)


def gpu_stats(gpu_id: int = 0) -> dict | None:
    """GPU use and memory via nvidia-ml-py; None when unavailable."""
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(gpu_id)
        util = pynvml.nvmlDeviceGetUtilizationRates(h)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        name = pynvml.nvmlDeviceGetName(h)
        return {"name": name if isinstance(name, str) else name.decode(), "util_pct": util.gpu,
                "mem_used_mb": round(mem.used / 2**20), "mem_total_mb": round(mem.total / 2**20)}
    except Exception:
        return None
