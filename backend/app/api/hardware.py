import time

from fastapi import APIRouter

from app.models.schemas import HardwareMetrics
from app.services.hardware_monitor import hardware_monitor

router = APIRouter(prefix="/api/hardware", tags=["hardware"])


@router.get("/metrics", response_model=HardwareMetrics)
async def get_hardware_metrics() -> HardwareMetrics:
    """Tek kaynak: hardware_monitor (NVIDIA / AMD sysfs / rocm-smi)."""
    return await hardware_monitor.get_all_metrics()


@router.get("/history")
async def get_hardware_history():
    """Son 5 dakikanın örnekleri (5 sn arayla): {t, cpu, gpu, ram}."""
    return {"now": time.time(), "samples": list(hardware_monitor.history)}
