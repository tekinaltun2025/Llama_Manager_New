from fastapi import APIRouter, BackgroundTasks, Body, HTTPException
import asyncio
import glob
import os
import re
import shutil
from datetime import datetime
from typing import List

from app.config import settings
from app.models.schemas import ModelFile
from app.services.gguf_metadata import is_listable_model
from app.i18n import L
from app.api import farm
from app.services import memory, model_links
from app.services.process_manager import process_manager, _model_file

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("/", response_model=List[ModelFile])
async def list_local_models():
    """List all .gguf model files in the models directory."""
    models = []
    if not os.path.exists(settings.MODELS_DIR):
        raise HTTPException(status_code=500, detail=L(f"Models directory not found: {settings.MODELS_DIR}", f"Modeller klasörü bulunamadı: {settings.MODELS_DIR}"))

    for filename in os.listdir(settings.MODELS_DIR):
        file_path = os.path.join(settings.MODELS_DIR, filename)
        if is_listable_model(filename) and os.path.exists(file_path):
            try:
                stat = os.stat(file_path)
            except OSError:  # arada silinmiş / disk çıkarılmış
                continue
            models.append(
                ModelFile(
                    name=filename,
                    path=file_path,
                    size_bytes=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime)
                )
            )
    return models


@router.get("/disk")
async def disk_usage():
    """Modeller klasörünün diski ve model başına boyut (çok parçalıysa tüm parçalar)."""
    du = shutil.disk_usage(settings.MODELS_DIR)
    out = []
    for f in sorted(os.listdir(settings.MODELS_DIR), key=str.lower):
        path = os.path.join(settings.MODELS_DIR, f)
        if is_listable_model(f) and os.path.lexists(path):
            try:
                size = memory.dosya_bayt(path)
            except OSError:
                size = None  # kırık kısayol ya da eksik parça
            out.append({"name": f, "size_bytes": size, "link": os.path.islink(path),
                        "harici": model_links.is_external(path)})
    return {"total_bytes": du.total, "used_bytes": du.used, "free_bytes": du.free, "models": out}


@router.get("/hidden")
async def hidden_models():
    """Silinip listeden gizlenen modeller; otomatik tarama bunları geri eklemez."""
    return {"hidden": sorted(model_links._hidden())}


@router.post("/hidden/restore")
async def restore_model(name: str = Body(..., embed=True)):
    """Gizlenen modeli yeniden gösterir."""
    if not await asyncio.to_thread(model_links.restore, name):
        raise HTTPException(status_code=404, detail=L("This model is not hidden.", "Bu model gizli değil."))
    return {"restored": name, "listed": os.path.exists(os.path.join(settings.MODELS_DIR, os.path.basename(name)))}


@router.get("/folders")
async def model_folders():
    """Taranan model klasörleri."""
    return await asyncio.to_thread(model_links.listing)


@router.post("/folders")
async def add_model_folder(background: BackgroundTasks, path: str = Body(..., embed=True)):
    await asyncio.to_thread(model_links.add_folder, path)
    background.add_task(model_links.sync)  # yanıt taramayı beklemez
    return await asyncio.to_thread(model_links.listing)


@router.delete("/folders")
async def remove_model_folder(path: str):
    await asyncio.to_thread(model_links.remove_folder, path)
    return await asyncio.to_thread(model_links.listing)


@router.post("/folders/rescan")
async def rescan_model_folders(background: BackgroundTasks):
    await asyncio.to_thread(model_links.rescan)
    background.add_task(model_links.sync)
    return await asyncio.to_thread(model_links.listing)


@router.get("/folders/browse")
async def browse_folders(path: str = None):
    return await asyncio.to_thread(model_links.browse, path)


def _parts(path: str) -> list:
    """Modelin klasördeki girdileri; çok parçalıysa yalnızca bu modelin tüm parçaları.
    Kısayollar çözülmez: silinen her zaman klasördeki girdinin kendisidir."""
    m = re.match(r"^(.*)-\d{5}-of-(\d{5})\.gguf$", path)
    return sorted(glob.glob(glob.escape(m.group(1)) + "-?????-of-" + m.group(2) + ".gguf")) if m else [path]


@router.delete("/{name:path}")
async def delete_model(name: str):
    """Modeller klasöründeki bir modeli siler. Kısayolsa yalnızca kısayol silinir; mmproj silinmez."""
    path = _model_file(name)
    if os.path.dirname(os.path.normpath(name)) or not is_listable_model(name):
        raise HTTPException(status_code=400, detail=L("Only model files in the models folder can be deleted.",
                                                      "Yalnızca modeller klasöründeki model dosyaları silinebilir."))
    if not os.path.lexists(path):
        raise HTTPException(status_code=404, detail=L("Model not found", "Model bulunamadı"))
    if os.path.isdir(path) and not os.path.islink(path):
        raise HTTPException(status_code=400, detail=L("This is a folder, not a model file.", "Bu bir klasör, model dosyası değil."))
    real = os.path.realpath(path)
    if any(os.path.realpath(p.model_path) == real for p in process_manager.get_all_processes()) or await farm.uses_file(real):
        raise HTTPException(status_code=409, detail=L("This model is running. Stop it first.", "Bu model çalışıyor. Önce durdur."))
    parts = _parts(path)
    model_links.hide(os.path.basename(path))  # otomatik tarama yeniden eklemesin
    for p in parts:
        os.unlink(p)  # kısayolun hedefine dokunmaz
    return {"deleted": [os.path.basename(p) for p in parts]}
