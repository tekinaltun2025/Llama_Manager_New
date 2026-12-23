from fastapi import APIRouter, WebSocket, WebSocketDisconnect
import asyncio
import os

from app.services.websocket_manager import connection_manager
from app.services.process_manager import process_manager
from app.api.hardware import get_hardware_metrics

router = APIRouter()


@router.websocket("/ws/processes")
async def websocket_processes(websocket: WebSocket):
    """WebSocket endpoint for active model process updates."""
    await connection_manager.connect(websocket, "processes")
    try:
        await connection_manager.send_personal(
            websocket,
            {"type": "process_list", "data": [p.model_dump(exclude={'log_file'}) for p in process_manager.get_all_processes()]},
        )
        while True:
            await websocket.receive_text()  # keepalive
    except WebSocketDisconnect:
        connection_manager.disconnect(websocket, "processes")


@router.websocket("/ws/hardware")
async def websocket_hardware(websocket: WebSocket):
    """Canlı donanım telemetrisi (CPU/RAM/GPU) — 2 saniyede bir push."""
    await websocket.accept()
    try:
        while True:
            metrics = await get_hardware_metrics()
            await websocket.send_json({"type": "hardware", "data": metrics.model_dump(mode="json")})
            await asyncio.sleep(2)
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.websocket("/ws/logs/{model_name:path}")
async def websocket_logs(websocket: WebSocket, model_name: str):
    """Canlı log akışı: llama-server stdout/stderr dosyasını tail eder."""
    await websocket.accept()

    proc = process_manager.get_process_by_model(model_name)
    if not proc:
        await websocket.send_json({"type": "error", "message": f"'{model_name}' is not loaded."})
        await websocket.close()
        return

    path = proc.log_file
    for _ in range(100):
        if os.path.exists(path):
            break
        await asyncio.sleep(0.1)

    try:
        with open(path, "r", errors="replace") as f:
            # Bağlanınca son 200 satırı gönder
            content = f.read()
            for line in content.splitlines()[-200:]:
                await websocket.send_json({"type": "log", "model": model_name, "line": line})

            while True:
                line = f.readline()
                if line:
                    await websocket.send_json({"type": "log", "model": model_name, "line": line.rstrip("\n")})
                    continue

                # Süreç hâlâ aktif mi?
                current = process_manager.get_process_by_model(model_name)
                if not current:
                    await websocket.send_json({"type": "closed", "model": model_name})
                    break
                await asyncio.sleep(0.25)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
