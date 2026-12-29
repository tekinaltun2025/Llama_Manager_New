"""Hugging Face GGUF model search and download service with progress tracking."""
import asyncio
import json
import os
import re
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import psutil
from huggingface_hub import HfApi, hf_hub_url
from huggingface_hub.utils import HfHubHTTPError, build_hf_headers

from app.config import settings
from app.i18n import L
from app.services import user_settings, vllm
from app.services.gguf_metadata import _base, is_listable_model

FIT_RAM_SHARE = 0.75  # gerisi sistem, uygulamalar ve bağlam için
SPLIT = re.compile(r"^(.+)-(\d{5})-of-(\d{5})(\.gguf)$", re.I)
ACTIVE = ("queued", "downloading")
RETRIES = 5
SEARCH_CAP = 100  # bir aramada en çok gösterilen model
HF_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")  # org ya da kullanıcı adı
AVATAR_BUDGET = 4  # aramanın logolar için en çok beklediği süre (sn)


def _root(filename: str) -> str:
    """.gguf modeller klasörüne, gerisi (tüm depo indirmeleri) vLLM model klasörüne iner."""
    return settings.MODELS_DIR if filename.lower().endswith(".gguf") else (vllm.CFG or {}).get("models_dir", "")


def _dest(model_id: str, filename: str) -> str:
    """.gguf: modeller klasörünün üst düzeyi; uzantı küçük harf (Çiftlik yalnızca .gguf listeler).
    Öteki dosyalar: deponun kendi klasörü (org__ad).

    mmproj adları geneldir (mmproj-F16.gguf); başka modele bağlanmasın diye depo adı öne eklenir."""
    if not filename.lower().endswith(".gguf"):
        root = _root(filename)
        if not root:  # motor ayarı kaldırılmış: göreli yola yazılmasın
            raise ValueError(L("Unsupported software: this panel has no engine for it yet",
                               "Desteklenmeyen yazılım: bu panelde motoru henüz yok"))
        return os.path.join(root, model_id.replace("/", "__"), os.path.basename(filename))
    name = os.path.basename(filename)[:-5]
    repo = re.sub(r"-GGUF$", "", model_id.split("/")[-1], flags=re.I)
    before, mm, _ = name.lower().partition("mmproj")
    named = _base(before) and _base(before) == _base(repo)  # ad zaten bu modelin
    if mm and not named and not name.lower().startswith(repo.lower()):
        name = f"{repo}-{name}"
    return os.path.join(settings.MODELS_DIR, name + ".gguf")


def _taken(path: str) -> str:
    name = os.path.basename(path if path.endswith(".gguf") else os.path.dirname(path))
    return L(f"Already in the models folder: {name}", f"Modeller klasöründe zaten var: {name}")


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


async def _settle(job):
    """Disk işi bitmeden dönmez (iptal gelse de): sonraki işçi aynı dosyaya karışmasın."""
    cancelled = False
    while not job.done():
        try:
            await asyncio.wait({job})
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return job.result()


def _remove(paths):
    for p in paths:
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass


class DiskFull(Exception):
    """İnecek dosya diske sığmıyor."""


def _file() -> str:
    return os.path.join(os.path.dirname(user_settings.FILE), "downloads.json")


def _partials(repo: dict, files: list, dests: list) -> list:
    """Yarım dosya adları. Ad içeriğe bağlı: başka depo ya da yeni sürüm eski yarım dosyaya eklenemez."""
    return [f"{d}.{str(repo[f].blob_id)[:12]}.part" for f, d in zip(files, dests)]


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
    files: List[str] = field(default_factory=list)  # depodaki adlar (parçalıysa tümü)
    partials: List[str] = field(default_factory=list)  # yarım dosyaların yolları


class HFDownloader:
    """Downloads GGUF files from Hugging Face Hub with resume/pause support."""

    def __init__(self):
        self.api = HfApi()
        self._sizes: Dict[tuple, tuple] = {}
        self._avatars: Dict[str, Optional[str]] = {}  # ad -> logo adresi (yoksa None)
        self.downloads: Dict[str, DownloadProgress] = {}  # download_id -> progress
        self._tasks: Dict[str, asyncio.Task] = {}
        self._locks: Dict[str, asyncio.Lock] = {}  # aynı kayıtta tek işçi dosyaya dokunur
        self._transport: Optional[httpx.AsyncBaseTransport] = None  # testler için

    def _save(self) -> None:
        """Listeyi atomik yazar; panel yeniden başlayınca yarım kalanlar sürdürülebilsin."""
        path = _file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({k: asdict(d) for k, d in self.downloads.items()}, f, indent=2, default=str)
            os.replace(path + ".tmp", path)
        except OSError as e:  # disk dolu vb.: indirmenin kendisi bozulmasın
            print(f"Download list could not be saved: {e}")

    def load(self) -> None:
        """Önceki oturumun listesi; bitmemiş indirmeler duraklatılmış döner, kendiliğinden sürmez."""
        try:
            with open(_file(), encoding="utf-8") as f:
                saved = json.load(f).items()
        except FileNotFoundError:
            return
        except Exception as e:  # bozuk dosya paneli durdurmasın
            print(f"Download list could not be read: {e}")
            return
        for k, v in saved:
            try:
                d = DownloadProgress(**v)
                d.start_time = datetime.fromisoformat(d.start_time) if d.start_time else None
                if d.status in ACTIVE:
                    d.status, d.speed_mbps, d.eta_seconds = "paused", 0.0, None
                if d.status == "paused":  # son kayıttan sonra inenler
                    self._report(d, sum(map(_size, [*d.partials, *(_dest(d.model_id, f) for f in d.files)])))
                self.downloads[k] = d
            except Exception as e:  # yalnızca bu kayıt atlanır
                print(f"Download list entry skipped ({k}): {e}")

    def search_gguf_models(
        self,
        query: str = "",
        authors: Optional[List[str]] = None,
        limit: int = 20,
        sort: str = "downloads",
        fits: bool = False,
        offset: int = 0,
        format: str = "gguf",
    ) -> tuple[List[Dict[str, Any]], int, bool]:
        """Search Hugging Face Hub for models containing GGUF files.

        format "gguf" değilse yalnızca o etiketli metin modelleri listelenir: dosya, boyut ve sığma bilgisi yok.

        offset: Hugging Face listesinde sayfanın başladığı ham sıra.
        Dönen: (sayfa, sonraki offset, devamı var mı)."""
        if not 0 <= offset < SEARCH_CAP:
            return [], offset, False
        gguf = format == "gguf"
        fits = fits and gguf
        asked = SEARCH_CAP if fits else min(offset + limit, SEARCH_CAP)
        ram = psutil.virtual_memory().total * FIT_RAM_SHARE
        models = list(self.api.list_models(
            search=query or None,
            author=authors[0] if authors else None,
            filter=format,
            **({} if gguf else {"pipeline_tag": "text-generation"}),
            limit=asked,
            sort=sort,
            direction=-1,
            expand=["author", "createdAt", "downloads", "lastModified", "likes", "siblings", "tags"],
        ))

        results, modified, index = [], {}, {}
        for n, m in enumerate(models[offset:], offset):
            gguf_files = [
                s for s in (m.siblings or []) if gguf and s.rfilename.lower().endswith(".gguf")
            ]
            if gguf and not gguf_files:
                continue
            modified[m.id], index[m.id] = m.last_modified, n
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
        found, examined = [], []
        next_offset = max(offset, len(models))  # sayfa dolmazsa bütün ham girdiler işlenmiştir
        if not gguf:
            found = [{**r, "min_gb": None, "max_gb": None} for r in results]
        with ThreadPoolExecutor(10) as pool:
            for i in range(0, len(results) if gguf else 0, 20):
                part = results[i:i + 20]
                for r, size in zip(part, pool.map(lambda r: self._size_range(r["model_id"], modified[r["model_id"]]), part)):
                    r["min_gb"], r["max_gb"] = [round(s / 1e9, 1) for s in size] if size else (None, None)
                    examined.append(r)
                    if not fits or (size and size[0] <= ram):
                        found.append(r)
                        if len(found) >= limit:  # parçanın kalanı sonraki sayfaya
                            next_offset = index[r["model_id"]] + 1
                            break
                if len(found) >= limit:
                    break
        if fits and examined and all(r["min_gb"] is None for r in examined):
            raise RuntimeError("file sizes could not be read, try again later")
        self._add_avatars(found)
        more = next_offset < SEARCH_CAP and (next_offset < len(models) or len(models) >= asked)
        return found, next_offset, more

    def _add_avatars(self, results: List[Dict[str, Any]]) -> None:
        """Her sonuca asıl modelin yayıncısının, o yoksa depo sahibinin logosunu ekler."""
        owners = []
        for r in results:
            base = next((t for t in r["tags"] or [] if t.startswith("base_model:")), "")
            base = base.rsplit(":", 1)[-1]
            owners.append((base.split("/")[0] if "/" in base else "", r["author"] or r["model_id"].split("/")[0]))
        names = list({n for pair in owners for n in pair if n})
        pool = ThreadPoolExecutor(10)  # "with" kullanılmaz: çıkışta bütün işleri bekler
        jobs = {n: pool.submit(self._avatar, n) for n in names}
        done = wait(jobs.values(), timeout=AVATAR_BUDGET).done
        pool.shutdown(wait=False, cancel_futures=True)  # süren istekler arkada önbelleği doldurabilir
        urls = {n: j.result() for n, j in jobs.items() if j in done}
        for r, (base, owner) in zip(results, owners):
            r["avatar_url"] = urls.get(base) or urls.get(owner)

    def _avatar(self, name: str) -> Optional[str]:
        """HF logosu. Hata aramayı bozmaz. 200 (https adresi yoksa None) ve iki 404 saklanır; gerisi saklanmaz."""
        if not HF_NAME.fullmatch(name):
            return None
        if name in self._avatars:
            return self._avatars[name]
        try:
            for kind in ("organizations", "users"):
                res = httpx.get(f"https://huggingface.co/api/{kind}/{name}/avatar", headers=build_hf_headers(), timeout=3)
                if res.status_code == 404:
                    continue
                if res.status_code != 200:
                    return None
                url = res.json().get("avatarUrl")
                self._avatars[name] = url if isinstance(url, str) and url.startswith("https://") else None
                return self._avatars[name]
        except Exception:
            return None
        self._avatars[name] = None
        return None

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
        files = self.api.model_info(model_id, files_metadata=True, timeout=10).siblings or []

        gguf_files = []
        for f in files:
            if f.rfilename.lower().endswith(".gguf"):
                gguf_files.append({"filename": f.rfilename, "size": f.size})

        limit = psutil.virtual_memory().total * FIT_RAM_SHARE

        def fits(size):  # boyut bilinmiyorsa None
            return size <= limit if size else None

        # Detect split/sharded GGUF files (00001-of-00003.gguf pattern)
        split_groups: Dict[str, List[Dict[str, Any]]] = {}
        standalone: List[Dict[str, Any]] = []

        for f in gguf_files:
            name = f["filename"]
            match = SPLIT.match(name)
            if match:
                base = match.group(1)
                split_groups.setdefault(base, []).append(f)
            else:
                standalone.append(f)

        groups = []
        for base, parts in split_groups.items():
            sizes = [p["size"] for p in parts]
            size = sum(sizes) if all(sizes) else None
            groups.append({
                "base": base,
                "parts": sorted(parts, key=lambda x: x["filename"]),
                "size": size,
                "fits": fits(size),
            })

        return {
            "standalone": [{**f, "fits": fits(f["size"])} for f in standalone],
            "split_groups": groups,
        }

    @staticmethod
    def _valid_id(model_id: str) -> bool:
        return bool(re.fullmatch(r"[\w.-]+(/[\w.-]+)?", model_id)) and ".." not in model_id and not model_id.startswith(".")

    async def repo(self, model_id: str) -> dict:
        """Tüm depo indirmesi (vLLM): dosyalar, boyut, bellek ihtiyacı ve açılamıyorsa nedeni."""
        if not self._valid_id(model_id):
            raise ValueError(L("Invalid model file name", "Geçersiz model dosyası adı"))
        info = await asyncio.to_thread(self.api.model_info, model_id, files_metadata=True, timeout=10)
        sizes = {s.rfilename: s.size for s in info.siblings or []}
        files = vllm.dosya_listesi(sizes)
        config = None
        if "config.json" in files and (sizes["config.json"] or 0) <= vllm.CONFIG_MAX:
            async with httpx.AsyncClient(follow_redirects=True, timeout=10, transport=self._transport) as client:
                r = await client.get(hf_hub_url(model_id, "config.json", revision=info.sha), headers=build_hf_headers())
                r.raise_for_status()
                try:
                    config = r.json()
                except (ValueError, RecursionError):
                    pass
        weights = sum(sizes[f] or 0 for f in files if f.endswith(".safetensors"))
        need = vllm.need_gb(weights)
        return {"files": files, "size": sum(sizes[f] or 0 for f in files), "need_gb": round(need, 1),
                "fits": need <= psutil.virtual_memory().total / 1024**3 * FIT_RAM_SHARE,
                "reason": vllm.check(config, weights > 0)}

    def _files(self, model_id: str, filename: str, files: Optional[list] = None) -> list:
        """Depodaki dosya adları (parçalıysa tüm parçalar). ValueError: geçersiz ad.
        `files`: tüm depo indirmesinin listesi (filename "config.json")."""
        if not self._valid_id(model_id):
            raise ValueError(L("Invalid model file name", "Geçersiz model dosyası adı"))
        if files is not None:
            if filename != "config.json" or files[:1] != [filename] or any(
                    os.path.basename(f) != f or f.startswith(".") or f.lower().endswith(".gguf") for f in files):
                raise ValueError(L("Invalid model file name", "Geçersiz model dosyası adı"))
            return files
        if (not filename.lower().endswith(".gguf") or filename.startswith("/") or ".." in filename.split("/")
                or os.path.basename(filename).startswith(".")):
            raise ValueError(L("Invalid model file name", "Geçersiz model dosyası adı"))
        m = SPLIT.match(filename)
        files = [f"{m[1]}-{i:05d}-of-{m[3]}{m[4]}" for i in range(1, int(m[3]) + 1)] if m else [filename]
        if not files:
            raise ValueError(L("Invalid model file name", "Geçersiz model dosyası adı"))
        return files

    def _find(self, model_id: str, first: str) -> Optional[str]:
        return next((k for k, d in self.downloads.items() if d.model_id == model_id and d.filename == first), None)

    async def check_space(self, model_id: str, filename: str, files: Optional[list] = None) -> None:
        """Başlatmadan önce: kalan bayt diske sığmıyorsa DiskFull. Boyut öğrenilemezse işçi bildirir."""
        files = self._files(model_id, filename, files)
        old = self.downloads.get(self._find(model_id, files[0]))
        if old and old.status in ACTIVE:
            return
        try:
            info = await asyncio.to_thread(self.api.model_info, model_id, files_metadata=True, timeout=10)
        except Exception:
            return
        repo = {s.rfilename: s for s in info.siblings or []}
        if any(f not in repo or repo[f].size is None for f in files):
            return
        dests = [_dest(model_id, f) for f in files]
        self._check_space(sum(repo[f].size - _size(p) for f, p, d in zip(files, _partials(repo, files, dests), dests)
                              if not os.path.lexists(d)), old, _root(files[0]))

    def _check_space(self, need: int, progress: Optional[DownloadProgress], root: str) -> None:
        """`need`: inecek bayt. Süren öteki indirmelerin kalanı da ayrılmış sayılır."""
        os.makedirs(root, exist_ok=True)
        free = shutil.disk_usage(root).free - sum(
            max(0, d.total_bytes - d.downloaded_bytes) for d in self.downloads.values() if d is not progress and d.status in ACTIVE)
        if need > free:
            need, free = f"{need / 1e9:.1f}", f"{max(0, free) / 1e9:.1f}"
            raise DiskFull(L(f"Not enough disk space: {need} GB to download, {free} GB free.",
                             f"Diskte yer yok: inecek {need} GB, boş {free} GB."))

    def start_download(self, model_id: str, filename: str, files: Optional[list] = None) -> str:
        """İndirmeyi başlatır ya da kaldığı yerden sürdürür; kayıt kimliğini döndürür.

        Parçalı modelde tüm parçalar tek kayıttır. Arada `await` yoktur: art arda iki istek iki işçi açamaz.
        ValueError: geçersiz ad. FileExistsError: hedef dolu ya da başka bir indirme aynı adı yazıyor."""
        files = self._files(model_id, filename, files)
        old_id = self._find(model_id, files[0])
        old = self.downloads.get(old_id)
        if old and old.status in ACTIVE:
            return old_id

        dests = {_dest(model_id, f) for f in files}
        # Parçalıda bir kısmı varsa işçi boyutlarına bakar (yalnızca eksikler iner)
        if all(os.path.lexists(p) for p in dests):
            raise FileExistsError(_taken(_dest(model_id, files[0])))
        for k, d in self.downloads.items():
            if k != old_id and d.status in (*ACTIVE, "paused") and dests & {_dest(d.model_id, f) for f in d.files}:
                raise FileExistsError(L("Another download is writing a file with the same name",
                                        "Başka bir indirme aynı adlı dosyayı yazıyor"))

        download_id = old_id or str(uuid.uuid4())
        progress = DownloadProgress(model_id=model_id, filename=files[0], total_bytes=0, start_time=datetime.now(),
                                    files=files, partials=old.partials if old else [])
        self.downloads[download_id] = progress
        self._save()
        lock = self._locks.setdefault(download_id, asyncio.Lock())
        self._tasks[download_id] = asyncio.create_task(self._download(progress, lock))
        return download_id

    async def _download(self, progress: DownloadProgress, lock: asyncio.Lock) -> None:
        # İptal (CancelledError) yakalanmaz: durumu pause/cancel yazar
        async with lock:
            try:
                await self._run(progress)
            except Exception as exc:
                if progress.status == "downloading":
                    progress.status = "failed"
                    progress.error_message = str(exc) or type(exc).__name__
            progress.speed_mbps, progress.eta_seconds = 0.0, None
            self._save()

    async def _run(self, progress: DownloadProgress) -> None:
        progress.status = "downloading"
        info = await asyncio.to_thread(self.api.model_info, progress.model_id, files_metadata=True, timeout=10)
        repo = {s.rfilename: s for s in info.siblings or []}
        missing = [f for f in progress.files if f not in repo or repo[f].size is None]
        if missing:
            raise ValueError(f"Not found in repository: {missing[0]}")
        sizes = [repo[f].size for f in progress.files]
        dests = [_dest(progress.model_id, f) for f in progress.files]
        # Zaten duran parça, boyutu tutuyorsa inmiş sayılır; tutmuyorsa üzerine yazılmaz
        have = [os.path.lexists(d) for d in dests]
        for dest, size, exists in zip(dests, sizes, have):
            if exists and _size(dest) != size:
                raise FileExistsError(_taken(dest))
        partials = _partials(repo, progress.files, dests)
        self._discard(progress, set(progress.partials) - set(partials))
        progress.partials = [p for p, exists in zip(partials, have) if not exists]
        progress.total_bytes = sum(sizes)

        done = [size if exists else _size(p) for p, size, exists in zip(partials, sizes, have)]
        self._report(progress, sum(done))
        self._check_space(sum(sizes) - sum(done), progress, _root(progress.filename))
        os.makedirs(os.path.dirname(dests[0]), exist_ok=True)
        self._save()
        session = [0, time.monotonic()]  # bu oturumda gelen bayt, başlangıç
        async with httpx.AsyncClient(follow_redirects=True, timeout=30, transport=self._transport) as client:
            for i, (name, part, size) in enumerate(zip(progress.files, partials, sizes)):
                if have[i]:
                    continue
                url = hf_hub_url(progress.model_id, name, revision=info.sha)
                await self._fetch(client, url, part, size, progress, sum(done[:i]) + sum(done[i + 1:]), session)
                done[i] = size

        # Hepsi indi; arada `await` yok. 1. parça en son: liste yarım model göstermesin
        for dest, size, exists in zip(dests, sizes, have):
            if exists and _size(dest) != size:
                raise FileNotFoundError(f"File changed during the download: {os.path.basename(dest)}")
            if not exists and os.path.lexists(dest):
                raise FileExistsError(_taken(dest))
        for part, dest, exists in reversed(list(zip(partials, dests, have))):
            if not exists:
                os.rename(part, dest)
        progress.partials = []
        self._report(progress, progress.total_bytes)
        progress.status = "completed"

    async def _fetch(self, client, url, part, size, progress, others, session) -> None:
        """Bir dosyayı `part` içine indirir; var olan baytlardan Range ile sürdürür."""
        failures, best = 0, _size(part)
        while True:
            offset = _size(part)
            if offset == size:
                return
            if offset > size:
                offset = 0
            headers = {**build_hf_headers(), "Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            received = 0
            try:
                # httpx başka sunucuya yönlendirmede Authorization başlığını düşürür
                async with client.stream("GET", url, headers=headers) as r:
                    r.raise_for_status()
                    if r.status_code == 206 and not r.headers.get("content-range", "").startswith(f"bytes {offset}-"):
                        raise ValueError("Server returned the wrong byte range")
                    if r.status_code != 206:
                        offset = 0  # sunucu Range'i yok saydı: baştan
                    with open(part, "ab" if offset else "wb") as f:
                        async for chunk in r.aiter_bytes():
                            if offset + received + len(chunk) > size:
                                f.close()
                                _remove([part])
                                raise ValueError("Server sent more data than expected")
                            # Disk yavaşsa yazma bekletir; paneli dondurmasın
                            await _settle(asyncio.get_running_loop().run_in_executor(None, f.write, chunk))
                            received += len(chunk)
                            session[0] += len(chunk)
                            self._report(progress, others + offset + received, session)
                if offset + received == size:
                    return
                raise httpx.RemoteProtocolError("Download ended early")
            except httpx.TransportError:
                # Sayaç yalnızca önceki en ileri noktayı geçince sıfırlanır
                saved = _size(part)
                failures, best = (1, saved) if saved > best else (failures + 1, best)
                if failures >= RETRIES:
                    raise
                await asyncio.sleep(failures)

    @staticmethod
    def _report(progress, done, session=None) -> None:
        progress.downloaded_bytes = done
        progress.percent = done / progress.total_bytes * 100 if progress.total_bytes else 0.0
        if session and (elapsed := time.monotonic() - session[1]) > 0:
            rate = session[0] / elapsed
            progress.speed_mbps = rate / 1e6
            progress.eta_seconds = max(progress.total_bytes - done, 0) / rate if rate else None

    def _stop(self, download_id: str, status: str) -> set:
        """Durumu hemen yazar (araya giren istekler bunu görür), sonra işçiyi iptal eder."""
        d = self.downloads[download_id]
        d.status, d.speed_mbps, d.eta_seconds = status, 0.0, None
        self._save()
        task = self._tasks.get(download_id)
        if not task or task.done():
            return set()
        task.cancel()
        return {task}

    def _discard(self, progress: DownloadProgress, paths) -> None:
        """Yarım dosyaları siler; süren ya da duraklatılmış başka bir indirmenin kullandığı adlara dokunmaz."""
        used = tuple(_dest(d.model_id, f) + "." for d in self.downloads.values()
                     if d is not progress and d.status in (*ACTIVE, "paused") for f in d.files)
        _remove(p for p in paths if not p.startswith(used))

    @staticmethod
    def _rmdir(d: DownloadProgress) -> None:
        """Tüm depo indirmesinin klasörü boş kaldıysa silinir."""
        if not d.filename.lower().endswith(".gguf"):
            try:
                os.rmdir(os.path.dirname(_dest(d.model_id, d.filename)))
            except (OSError, ValueError):
                pass

    async def pause_download(self, download_id: str) -> bool:
        d = self.downloads.get(download_id)
        if d and d.status in ACTIVE and (task := self._stop(download_id, "paused")):
            await asyncio.wait(task)
        return bool(d)

    async def cancel_download(self, download_id: str) -> bool:
        d = self.downloads.get(download_id)
        if d and d.status != "completed":
            task = self._stop(download_id, "cancelled")
            self._discard(d, d.partials)  # beklemeden: ardından gelen başlatma temiz başlar
            if task:
                await asyncio.wait(task)
            if self.downloads.get(download_id) is d:  # arada yeniden başlatıldıysa klasör onun
                self._rmdir(d)
        return bool(d)

    def dismiss_download(self, download_id: str) -> bool:
        """Bitmiş, başarısız ya da iptal edilmiş kaydı listeden siler (yarım dosyalarıyla)."""
        d = self.downloads.get(download_id)
        if not d or d.status in (*ACTIVE, "paused"):
            return False
        self._discard(d, d.partials)
        self._rmdir(d)
        del self.downloads[download_id]
        self._tasks.pop(download_id, None)
        self._locks.pop(download_id, None)
        self._save()
        return True


hf_downloader = HFDownloader()