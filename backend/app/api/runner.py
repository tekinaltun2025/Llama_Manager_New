"""MODÜL B: llama-server süreç yönetim API'leri."""
import os
from typing import List

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.models.schemas import (
    LoadModelRequest,
    ActiveModelProcess,
    LlamaServerParams,
    ServerPreset,
    SavePresetRequest,
    CommandPreviewRequest,
    CommandPreviewResponse,
    EstimateRequest,
)
from app.api import farm
from app.services import memory, user_settings
from app.services.process_manager import _model_file, process_manager
from app.i18n import L

router = APIRouter(prefix="/api/runner", tags=["runner"])


@router.post("/load", response_model=ActiveModelProcess)
async def load_model(request: LoadModelRequest):
    """Bir modeli llama-server ile başlatır."""
    try:
        process_info = await farm.runner_baslat(request.model_name, request.params, request.force)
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


@router.post("/estimate")
async def estimate(req: EstimateRequest):
    """Başlatmadan önce bellek tahmini; `/load` ile aynı hesap. Hiçbir şeyi başlatmaz."""
    path = _model_file(os.path.relpath(req.model_path, settings.MODELS_DIR) if os.path.isabs(req.model_path) else req.model_path)
    params = LlamaServerParams(n_ctx=req.n_ctx, mmproj=req.mmproj_path, n_parallel=req.n_parallel, type_k=req.type_k, type_v=req.type_v)
    try:
        need = process_manager._need_gb(path, params)
    except OSError:
        raise HTTPException(status_code=404, detail=L("Model file or a split part not found", "Model dosyası ya da bir parçası bulunamadı"))
    free, margin = max(0, memory.bos_gb() - await farm._bekleyen_gb()), user_settings.load()["memory_margin_gb"]
    return {"need_gb": round(need, 1), "free_gb": round(free, 1), "margin_gb": margin, "fits": need <= free - margin}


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


@router.delete("/presets/{name}")
async def delete_preset(name: str):
    ok = process_manager.delete_preset(name)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Preset not found", "Ön ayar bulunamadı"))
    return {"status": "deleted"}
