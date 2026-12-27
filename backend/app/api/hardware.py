from fastapi import APIRouter

from app.models.schemas import HardwareMetrics
from app.services.hardware_monitor import hardware_monitor

router = APIRouter(prefix="/api/hardware", tags=["hardware"])


@router.get("/metrics", response_model=HardwareMetrics)
async def get_hardware_metrics() -> HardwareMetrics:
    """Tek kaynak: hardware_monitor (NVIDIA / AMD sysfs / rocm-smi)."""
    return await hardware_monitor.get_all_metrics()
