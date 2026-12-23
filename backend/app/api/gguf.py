"""MODÜL A: GGUF Dosya Yöneticisi ve Hugging Face İndirici API'leri."""
import asyncio
import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.config import settings
from app.services.gguf_metadata import read_gguf_metadata, detect_mmproj, detect_lora_adapters, is_listable_model
from app.services.hf_downloader import hf_downloader, DownloadProgress
from app.i18n import L
from app.services.process_manager import _model_file

router = APIRouter(prefix="/api/gguf", tags=["gguf"])


# ── Request/Response schemas ──────────────────────────────────────────

class HFSearchRequest(BaseModel):
    query: str = ""
    authors: Optional[List[str]] = None
    limit: int = 20
    sort: Literal["downloads", "likes", "createdAt"] = "downloads"
    fits: bool = False  # yalnızca bu makinenin belleğine sığanlar


class HFSearchResponse(BaseModel):
    models: List[Dict[str, Any]]


class RepoFilesResponse(BaseModel):
    standalone: List[Dict[str, Any]]
    split_groups: List[Dict[str, Any]]


class DownloadRequest(BaseModel):
    model_id: str
    filename: str
    target_dir: Optional[str] = None


class DownloadResponse(BaseModel):
    download_id: str
    status: str


class DownloadProgressResponse(BaseModel):
    download_id: str
    model_id: str
    filename: str
    total_bytes: int
    downloaded_bytes: int
    speed_mbps: float
    eta_seconds: Optional[float]
    percent: float
    status: str
    start_time: Optional[str]
    error_message: Optional[str]


class GGUFMetadataResponse(BaseModel):
    filename: str
    architecture: str
    block_count: int
    context_length: int
    embedding_length: int
    vocab_size: int
    file_type: str
    tensor_count: int
    kv_count: int
    chat_template: Optional[str]
    rope_type: Optional[str]
    mmproj_path: Optional[str]
    lora_adapters: List[str]
    size_bytes: int


class LocalModelWithMeta(BaseModel):
    name: str
    path: str
    size_bytes: int
    modified_at: datetime
    metadata: Optional[GGUFMetadataResponse] = None


# ── Endpoints ─────────────────────────────────────────────────────────

@router.get("/models", response_model=List[LocalModelWithMeta])
async def list_local_models_with_meta():
    """List local .gguf files with GGUF header metadata."""
    models_dir = settings.MODELS_DIR
    if not os.path.exists(models_dir):
        raise HTTPException(status_code=500, detail=L(f"Models directory not found: {models_dir}", f"Modeller klasörü bulunamadı: {models_dir}"))

    results: List[LocalModelWithMeta] = []
    for filename in sorted(os.listdir(models_dir)):
        file_path = os.path.join(models_dir, filename)
        if not is_listable_model(filename) or not os.path.exists(file_path):
            continue
        stat = os.stat(file_path)

        meta = None
        try:
            raw_meta = read_gguf_metadata(file_path)
            mmproj = detect_mmproj(models_dir, filename)
            loras = detect_lora_adapters(models_dir)
            meta = GGUFMetadataResponse(
                filename=filename,
                architecture=raw_meta.get("architecture", "unknown"),
                block_count=raw_meta.get("block_count", 0),
                context_length=raw_meta.get("context_length", 0),
                embedding_length=raw_meta.get("embedding_length", 0),
                vocab_size=raw_meta.get("vocab_size", 0),
                file_type=raw_meta.get("file_type", "unknown"),
                tensor_count=raw_meta.get("tensor_count", 0),
                kv_count=raw_meta.get("kv_count", 0),
                chat_template=raw_meta.get("chat_template"),
                rope_type=raw_meta.get("rope_type"),
                mmproj_path=mmproj,
                lora_adapters=loras,
                size_bytes=stat.st_size,
            )
        except Exception:
            # If GGUF reading fails, still list the file without metadata
            pass

        results.append(
            LocalModelWithMeta(
                name=filename,
                path=file_path,
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime),
                metadata=meta,
            )
        )
    return results


@router.post("/hf/search", response_model=HFSearchResponse)
async def search_hf_models(req: HFSearchRequest):
    """Search Hugging Face Hub for GGUF models."""
    try:
        models = await asyncio.to_thread(
            hf_downloader.search_gguf_models,
            query=req.query,
            authors=req.authors,
            limit=req.limit,
            sort=req.sort,
            fits=req.fits,
        )
    except Exception as e:
        raise HTTPException(
            status_code=502, detail=L(f"Hugging Face search failed: {e}", f"Hugging Face araması başarısız: {e}")
        )
    return HFSearchResponse(models=models)


@router.get("/hf/repo/{model_id:path}", response_model=RepoFilesResponse)
async def list_repo_files(model_id: str):
    """List .gguf files in a HF repo, detecting split/sharded groups."""
    files = hf_downloader.list_repo_gguf_files(model_id)
    return RepoFilesResponse(**files)


@router.post("/download", response_model=DownloadResponse)
async def start_download(req: DownloadRequest):
    """Start downloading a GGUF file from Hugging Face."""
    download_id = str(uuid.uuid4())
    progress = hf_downloader.start_download(
        download_id=download_id,
        model_id=req.model_id,
        filename=req.filename,
        target_dir=req.target_dir,
    )
    return DownloadResponse(download_id=download_id, status=progress.status)


@router.get("/downloads", response_model=List[DownloadProgressResponse])
async def list_downloads():
    """List all active/completed downloads."""
    downloads = hf_downloader.list_downloads()
    return [
        DownloadProgressResponse(
            download_id=d.model_id + "_" + d.filename,  # stable id
            model_id=d.model_id,
            filename=d.filename,
            total_bytes=d.total_bytes,
            downloaded_bytes=d.downloaded_bytes,
            speed_mbps=d.speed_mbps,
            eta_seconds=d.eta_seconds,
            percent=d.percent,
            status=d.status,
            start_time=d.start_time.isoformat() if d.start_time else None,
            error_message=d.error_message,
        )
        for d in downloads
    ]


@router.post("/downloads/{download_id}/pause")
async def pause_download(download_id: str):
    """Pause an in-progress download."""
    ok = hf_downloader.pause_download(download_id)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Download not found", "İndirme bulunamadı"))
    return {"status": "paused"}


@router.post("/downloads/{download_id}/cancel")
async def cancel_download(download_id: str):
    """Cancel a download."""
    ok = hf_downloader.cancel_download(download_id)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Download not found", "İndirme bulunamadı"))
    return {"status": "cancelled"}


@router.get("/metadata/{filename}")
async def get_gguf_metadata(filename: str):
    """Read GGUF header metadata for a local file without loading tensors."""
    file_path = _model_file(filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail=L("Model file not found", "Model dosyası bulunamadı"))

    try:
        raw_meta = read_gguf_metadata(file_path)
        mmproj = detect_mmproj(settings.MODELS_DIR, filename)
        loras = detect_lora_adapters(settings.MODELS_DIR)
        return {
            "filename": filename,
            "architecture": raw_meta.get("architecture", "unknown"),
            "block_count": raw_meta.get("block_count", 0),
            "context_length": raw_meta.get("context_length", 0),
            "embedding_length": raw_meta.get("embedding_length", 0),
            "vocab_size": raw_meta.get("vocab_size", 0),
            "file_type": raw_meta.get("file_type", "unknown"),
            "tensor_count": raw_meta.get("tensor_count", 0),
            "kv_count": raw_meta.get("kv_count", 0),
            "chat_template": raw_meta.get("chat_template"),
            "rope_type": raw_meta.get("rope_type"),
            "mmproj_path": mmproj,
            "lora_adapters": loras,
            "size_bytes": os.path.getsize(file_path),
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=L(f"Failed to read GGUF metadata: {str(exc)}", f"GGUF üst verisi okunamadı: {str(exc)}"))