"""MODÜL B: llama-server süreç yönetim API'leri."""
from fastapi import APIRouter, HTTPException
from typing import List, Optional

from app.models.schemas import (
    LoadModelRequest,
    ActiveModelProcess,
    LlamaServerParams,
    ServerPreset,
    SavePresetRequest,
    CommandPreviewRequest,
    CommandPreviewResponse,
)
from app.api import farm
from app.services.process_manager import process_manager
from app.i18n import L

router = APIRouter(prefix="/api/runner", tags=["runner"])


@router.post("/load", response_model=ActiveModelProcess)
async def load_model(request: LoadModelRequest):
    """Bir modeli llama-server ile başlatır."""
    try:
        process_info = await process_manager.load_model(request.model_name, request.params, force=request.force)
        await farm.yeni_secim(request.model_name)
        return process_info
    except HTTPException:
        raise  # 409: bellek yetmiyor
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=L(f"Failed to load model: {str(e)}", f"Model yüklenemedi: {str(e)}"))


@router.post("/preview", response_model=CommandPreviewResponse)
async def preview_command(req: CommandPreviewRequest):
    """llama-server komut satırını gerçekten çalıştırmadan önizler."""
    try:
        return process_manager.preview_command(req.model_name, req.params)
    except HTTPException:
        raise  # 400: geçersiz model adı
    except Exception as e:
        raise HTTPException(status_code=500, detail=L(f"Preview failed: {str(e)}", f"Önizleme başarısız: {str(e)}"))


@router.post("/unload/{model_name:path}")
async def unload_model(model_name: str):
    """Çalışan model sürecini sonlandırır (SIGTERM / SIGKILL)."""
    success = await process_manager.unload_model(model_name)
    if not success:
        raise HTTPException(status_code=404, detail=L("Model not found or already unloaded", "Model bulunamadı ya da zaten kaldırılmış"))
    return {"status": "unloaded", "model": model_name}


@router.post("/restart/{model_name:path}", response_model=ActiveModelProcess)
async def restart_model(model_name: str):
    """Model sürecini durdurup yeniden başlatır."""
    try:
        return await process_manager.restart_model(model_name)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=L(f"Restart failed: {str(e)}", f"Yeniden başlatma başarısız: {str(e)}"))


@router.get("/active", response_model=List[ActiveModelProcess])
async def list_active_models():
    """Tüm aktif model süreçlerini listeler."""
    return process_manager.get_all_processes()


@router.get("/logs/{model_name:path}")
async def get_model_logs(model_name: str, lines: int = 100):
    """Model sürecinin son N satır logunu döndürür."""
    logs = await process_manager.get_logs(model_name, lines)
    return {"model": model_name, "logs": logs}


# ── Preset endpoints ──
@router.get("/presets", response_model=List[ServerPreset])
async def list_presets():
    """Kaydedilmiş başlatma presetlerini listeler."""
    return process_manager.list_presets()


@router.post("/presets", response_model=ServerPreset)
async def save_preset(req: SavePresetRequest):
    """Yeni bir başlatma presetini kaydeder."""
    return process_manager.save_preset(req)


@router.get("/presets/{name}", response_model=ServerPreset)
async def get_preset(name: str):
    preset = process_manager.get_preset(name)
    if not preset:
        raise HTTPException(status_code=404, detail=L("Preset not found", "Ön ayar bulunamadı"))
    return preset


@router.delete("/presets/{name}")
async def delete_preset(name: str):
    ok = process_manager.delete_preset(name)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Preset not found", "Ön ayar bulunamadı"))
    return {"status": "deleted"}


@router.post("/load-from-preset/{preset_name}", response_model=ActiveModelProcess)
async def load_from_preset(preset_name: str, model_name: str):
    """Bir preset'i kullanarak modeli başlatır."""
    preset = process_manager.get_preset(preset_name)
    if not preset:
        raise HTTPException(status_code=404, detail=L("Preset not found", "Ön ayar bulunamadı"))
    try:
        process_info = await process_manager.load_model(model_name, preset.params)
        await farm.yeni_secim(model_name)
        return process_info
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=L(f"Failed to load from preset: {str(e)}", f"Ön ayardan yüklenemedi: {str(e)}"))