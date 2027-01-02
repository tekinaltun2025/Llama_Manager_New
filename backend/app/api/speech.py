from fastapi import APIRouter

from app.services import speech_models

router = APIRouter(prefix="/api/speech-models", tags=["speech"])


@router.get("")
async def get_speech_models():
    """Salt okunur: kaynak adresi yalnızca ayardan (SPEECH_STATUS_URL) gelir, istekten alınmaz."""
    return await speech_models.durum()
