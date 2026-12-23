"""Hugging Face GGUF model search and download service with progress tracking."""
import asyncio
import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from huggingface_hub import HfApi, list_repo_files
from huggingface_hub.utils import HfHubHTTPError

from app.config import settings
from app.services.gguf_metadata import is_listable_model

FIT_RAM_SHARE = 0.75  # gerisi sistem, uygulamalar ve bağlam için


@dataclass
class DownloadProgress:
    model_id: str
    filename: str
    total_bytes: int
    downloaded_bytes: int = 0
    speed_mbps: float = 0.0
    eta_seconds: Optional[float] = None
    percent: float = 0.0
    status: str = "queued"  # queued, downloading, paused, completed, failed, cancelled
    start_time: Optional[datetime] = None
    error_message: Optional[str] = None
    temp_path: Optional[str] = None


class HFDownloader:
    """Downloads GGUF files from Hugging Face Hub with resume/pause support."""

    def __init__(self):
        self.api = HfApi()
        self._sizes: Dict[tuple, tuple] = {}
        self.downloads: Dict[str, DownloadProgress] = {}  # download_id -> progress
        self._tasks: Dict[str, asyncio.Task] = {}
        self._download_dir = settings.MODELS_DIR

    def search_gguf_models(
        self,
        query: str = "",
        authors: Optional[List[str]] = None,
        limit: int = 20,
        sort: str = "downloads",
        fits: bool = False,
    ) -> List[Dict[str, Any]]:
        """Search Hugging Face Hub for models containing GGUF files."""
        ram = psutil.virtual_memory().total * FIT_RAM_SHARE
        models = self.api.list_models(
            search=query or None,
            author=authors[0] if authors else None,
            filter="gguf",
            limit=100 if fits else limit,
            sort=sort,
            direction=-1,
            expand=["author", "createdAt", "downloads", "lastModified", "likes", "siblings", "tags"],
        )

        results, modified = [], {}
        for m in models:
            gguf_files = [
                s for s in (m.siblings or []) if s.rfilename.lower().endswith(".gguf")
            ]
            if not gguf_files:
                continue
            modified[m.id] = m.last_modified
            results.append({
                "created_at": m.created_at,
                "model_id": m.id,
                "url": f"https://huggingface.co/{m.id}",
                "author": m.author,
                "downloads": m.downloads,
                "likes": m.likes,
                "gguf_files": [
                    {"filename": f.rfilename, "size": getattr(f, "size", None)}
                    for f in gguf_files
                ],
                "tags": m.tags,
            })

        # Boyutlar listede yok; repo başına ayrı istekle alınır, yeterli sonuç çıkınca durulur
        found = []
        with ThreadPoolExecutor(10) as pool:
            for i in range(0, len(results), 20):
                part = results[i:i + 20]
                for r, size in zip(part, pool.map(lambda r: self._size_range(r["model_id"], modified[r["model_id"]]), part)):
                    r["min_gb"], r["max_gb"] = [round(s / 1e9, 1) for s in size] if size else (None, None)
                    if not fits or (size and size[0] <= ram):
                        found.append(r)
                if len(found) >= limit:
                    break
        if fits and results and all(r.get("min_gb") is None for r in results):
            raise RuntimeError("file sizes could not be read, try again later")
        return found[:limit]

    def _size_range(self, model_id: str, modified: Any = None) -> Optional[tuple]:
        """Repodaki en küçük ve en büyük model sürümü (bayt; parçalar toplanır). Bilinmiyorsa None."""
        key = (model_id, modified)  # repo güncellenince yeniden okunur
        if key not in self._sizes:
            try:
                files = self.api.model_info(model_id, files_metadata=True, timeout=10).siblings or []
            except Exception:
                return None
            groups: Dict[str, int] = {}
            for f in files:
                name = os.path.basename(f.rfilename)
                part = re.sub(r"-\d{5}-of-\d{5}(?=\.gguf$)", "", f.rfilename, flags=re.I)
                if f.size and is_listable_model(os.path.basename(part).lower()) and not name.lower().startswith(("mtp-", "dflash-")):
                    groups[part] = groups.get(part, 0) + f.size
            # Yanındaki küçük yardımcı dosyalar model sürümü sayılmaz
            sizes = [s for s in groups.values() if s >= max(groups.values()) * 0.05]
            if not sizes:  # henüz yükleniyor olabilir; saklama
                return None
            self._sizes[key] = (min(sizes), max(sizes))
        return self._sizes[key]

    def list_repo_gguf_files(self, model_id: str) -> List[Dict[str, Any]]:
        """List all .gguf files in a specific HF repo."""
        try:
            files = list_repo_files(model_id)
        except Exception:
            return []

        gguf_files = []
        for f in files:
            if f.lower().endswith(".gguf"):
                gguf_files.append({"filename": f})

        # Detect split/sharded GGUF files (00001-of-00003.gguf pattern)
        split_groups: Dict[str, List[Dict[str, Any]]] = {}
        standalone: List[Dict[str, Any]] = []

        for f in gguf_files:
            name = f["filename"]
            import re
            match = re.match(r"(.+)-(\d{5})-of-(\d{5})\.gguf$", name)
            if match:
                base = match.group(1)
                split_groups.setdefault(base, []).append(f)
            else:
                standalone.append(f)

        return {
            "standalone": standalone,
            "split_groups": [
                {"base": base, "parts": sorted(parts, key=lambda x: x["filename"])}
                for base, parts in split_groups.items()
            ],
        }

    def start_download(
        self,
        download_id: str,
        model_id: str,
        filename: str,
        target_dir: Optional[str] = None,
    ) -> DownloadProgress:
        """Start (or resume) a download. Returns progress tracker."""
        target = target_dir or self._download_dir
        os.makedirs(target, exist_ok=True)
        target_path = os.path.join(target, filename)

        progress = DownloadProgress(
            model_id=model_id,
            filename=filename,
            total_bytes=0,
            downloaded_bytes=0,
            status="queued",
            start_time=datetime.now(),
            temp_path=target_path + ".partial",
        )
        self.downloads[download_id] = progress

        self._tasks[download_id] = asyncio.create_task(
            self._download_file(download_id, model_id, filename, target_path, progress)
        )
        return progress

    async def _download_file(
        self,
        download_id: str,
        model_id: str,
        filename: str,
        target_path: str,
        progress: DownloadProgress,
    ) -> None:
        from huggingface_hub import hf_hub_download

        try:
            progress.status = "downloading"
            progress.start_time = datetime.now()

            # Run blocking hf_hub_download in a thread pool
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                lambda: hf_hub_download(
                    repo_id=model_id,
                    filename=filename,
                    local_dir=target_path.rsplit("/", 1)[0] if "/" in target_path else ".",
                    local_dir_use_symlinks=False,
                    resume_download=True,
                ),
            )

            progress.status = "completed"
            progress.percent = 100.0
            progress.downloaded_bytes = progress.total_bytes
        except Exception as exc:
            progress.status = "failed"
            progress.error_message = str(exc)

    def pause_download(self, download_id: str) -> bool:
        if download_id in self._tasks:
            self._tasks[download_id].cancel()
            if download_id in self.downloads:
                self.downloads[download_id].status = "paused"
            return True
        return False

    def cancel_download(self, download_id: str) -> bool:
        if download_id in self._tasks:
            self._tasks[download_id].cancel()
            if download_id in self.downloads:
                self.downloads[download_id].status = "cancelled"
            return True
        return False

    def get_progress(self, download_id: str) -> Optional[DownloadProgress]:
        return self.downloads.get(download_id)

    def list_downloads(self) -> List[DownloadProgress]:
        return list(self.downloads.values())


hf_downloader = HFDownloader()