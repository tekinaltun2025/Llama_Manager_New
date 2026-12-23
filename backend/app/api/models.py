from fastapi import APIRouter, HTTPException
import os
from datetime import datetime
from typing import List

from app.config import settings
from app.models.schemas import ModelFile
from app.services.gguf_metadata import is_listable_model
from app.i18n import L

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
            stat = os.stat(file_path)
            models.append(
                ModelFile(
                    name=filename,
                    path=file_path,
                    size_bytes=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime)
                )
            )
    return models
