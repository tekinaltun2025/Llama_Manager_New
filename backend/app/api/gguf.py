"""MODÜL A: GGUF Dosya Yöneticisi ve Hugging Face İndirici API'leri."""
import asyncio
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.config import settings
from app.services import model_links, vllm
from app.services.formats import FORMATS, list_formats
from app.services.gguf_metadata import read_gguf_metadata, detect_mmproj, detect_lora_adapters, is_listable_model
from app.services.hf_downloader import DiskFull, hf_downloader
from app.i18n import L

router = APIRouter(prefix="/api/gguf", tags=["gguf"])


# ── Request/Response schemas ──────────────────────────────────────────

class HFSearchRequest(BaseModel):
    query: str = ""
    authors: Optional[List[str]] = None
    limit: int = 20
    sort: Literal["downloads", "likes", "createdAt"] = "downloads"
    fits: bool = False  # yalnızca bu makinenin belleğine sığanlar
    offset: int = 0  # Hugging Face listesinde sayfanın başladığı ham sıra
    format: Literal[tuple(FORMATS)] = "gguf"  # model türü


class HFSearchResponse(BaseModel):
    models: List[Dict[str, Any]]
    has_more: bool = False
    next_offset: int = 0


class RepoFilesResponse(BaseModel):
    standalone: List[Dict[str, Any]]
    split_groups: List[Dict[str, Any]]
    repo: Optional[Dict[str, Any]] = None  # yalnızca vLLM türlerinde: tüm depo


class DownloadRequest(BaseModel):
    model_id: str
    filename: str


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
    harici: bool = False  # takılıp çıkarılan diskte
    metadata: Optional[GGUFMetadataResponse] = None


# ── Endpoints ─────────────────────────────────────────────────────────

@router.get("/models", response_model=List[LocalModelWithMeta])
async def list_local_models_with_meta():
    """List local .gguf files with GGUF header metadata."""
    models_dir = settings.MODELS_DIR
    if not os.path.exists(models_dir):
        raise HTTPException(status_code=500, detail=L(f"Models directory not found: {models_dir}", f"Modeller klasörü bulunamadı: {models_dir}"))

    return await asyncio.to_thread(_local_models, models_dir)  # dosya okuma paneli bekletmesin


def _local_models(models_dir: str) -> List[LocalModelWithMeta]:
    results: List[LocalModelWithMeta] = []
    loras = detect_lora_adapters(models_dir)
    for filename in sorted(os.listdir(models_dir)):
        file_path = os.path.join(models_dir, filename)
        if not is_listable_model(filename) or not os.path.exists(file_path):
            continue
        try:
            stat = os.stat(file_path)
        except OSError:  # arada silinmiş / disk çıkarılmış
            continue

        meta = None
        try:
            raw_meta = read_gguf_metadata(file_path)
            mmproj = detect_mmproj(models_dir, filename)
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
                harici=model_links.is_external(file_path),
                metadata=meta,
            )
        )
    return results


@router.get("/formats")
async def formats():
    """Aranabilen model türleri ve bu makinedeki durumları."""
    return list_formats()


@router.post("/hf/search", response_model=HFSearchResponse)
async def search_hf_models(req: HFSearchRequest):
    """Search Hugging Face Hub for GGUF models."""
    try:
        models, next_offset, has_more = await asyncio.to_thread(
            hf_downloader.search_gguf_models,
            query=req.query,
            authors=req.authors,
            limit=req.limit,
            sort=req.sort,
            fits=req.fits,
            offset=req.offset,
            format=req.format,
        )
    except Exception as e:
        raise HTTPException(
            status_code=502, detail=L(f"Hugging Face search failed: {e}", f"Hugging Face araması başarısız: {e}")
        )
    return HFSearchResponse(models=models, has_more=has_more, next_offset=next_offset)


async def _repo(model_id: str) -> dict:
    try:
        return await hf_downloader.repo(model_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=L(f"Could not list the repository files: {e}",
                                                      f"Depo dosyaları listelenemedi: {e}"))


@router.get("/hf/repo/{model_id:path}", response_model=RepoFilesResponse, response_model_exclude_unset=True)
async def list_repo_files(model_id: str, format: str = "gguf"):
    """List .gguf files in a HF repo, detecting split/sharded groups."""
    try:
        files = await asyncio.to_thread(hf_downloader.list_repo_gguf_files, model_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=L(f"Could not list the repository files: {e}",
                                                      f"Depo dosyaları listelenemedi: {e}"))
    if format in vllm.FORMATS and vllm.motor():
        repo = await _repo(model_id)
        files["repo"] = {**repo, "files": len(repo["files"])}
    return RepoFilesResponse(**files)


@router.post("/download", response_model=DownloadResponse)
async def start_download(req: DownloadRequest):
    """Start downloading a GGUF file (all parts of a split model) from Hugging Face."""
    files = None
    if req.filename == "config.json":  # tüm depo (vLLM)
        if not vllm.motor():
            raise HTTPException(status_code=409, detail=L("Unsupported software: this panel has no engine for it yet",
                                                          "Desteklenmeyen yazılım: bu panelde motoru henüz yok"))
        repo = await _repo(req.model_id)
        if repo["reason"]:
            raise HTTPException(status_code=409, detail=repo["reason"])
        files = repo["files"]
    try:
        await hf_downloader.check_space(req.model_id, req.filename, files)
        download_id = hf_downloader.start_download(req.model_id, req.filename, files)
    except DiskFull as e:
        raise HTTPException(status_code=507, detail=str(e))
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return DownloadResponse(download_id=download_id, status=hf_downloader.downloads[download_id].status)


@router.get("/downloads", response_model=List[DownloadProgressResponse])
async def list_downloads():
    """List all active/completed downloads."""
    return [
        DownloadProgressResponse(
            download_id=download_id,  # duraklat/iptal bu anahtarı bekler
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
        for download_id, d in hf_downloader.downloads.items()
    ]


@router.post("/downloads/{download_id}/pause")
async def pause_download(download_id: str):
    """Pause an in-progress download."""
    ok = await hf_downloader.pause_download(download_id)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Download not found", "İndirme bulunamadı"))
    return {"status": "paused"}


@router.post("/downloads/{download_id}/cancel")
async def cancel_download(download_id: str):
    """Cancel a download."""
    ok = await hf_downloader.cancel_download(download_id)
    if not ok:
        raise HTTPException(status_code=404, detail=L("Download not found", "İndirme bulunamadı"))
    return {"status": "cancelled"}


@router.delete("/downloads/{download_id}")
async def dismiss_download(download_id: str):
    """Remove a finished, failed or cancelled download from the list."""
    if not hf_downloader.dismiss_download(download_id):
        raise HTTPException(status_code=409, detail=L("This download cannot be removed now", "Bu indirme şu an kaldırılamaz"))
    return {"status": "removed"}
