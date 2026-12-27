"""MODÜL B: llama-server süreç orkestratörü.

Tüm llama-server CLI bayraklarını destekler, preset kaydetme/yükleme,
canlı komut önizleme, sağlık kontrolü (HTTP health check) ve zombie
süreç temizleme sağlar.
"""
import asyncio
import json
import math
import os
import re
import shutil
import socket
import subprocess
from functools import lru_cache

import psutil
import aiofiles
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Callable, Any

from app.config import settings
from app.models.schemas import (
    ActiveModelProcess,
    ModelStatus,
    LlamaServerParams,
    ServerPreset,
    SavePresetRequest,
    CommandPreviewResponse,
)
from app.i18n import L
from fastapi import HTTPException
from app.services import manual, memory


def _systemd() -> bool:
    """Süreçler ayrı systemd kullanıcı birimi olarak başlatılabilir mi?"""
    return shutil.which("systemd-run") is not None


async def _exec(*args: str, timeout: int = 30) -> tuple:
    """Kabuksuz komut: (dönüş kodu, stdout). Sistem birimi olarak çalışırken
    systemctl --user için XDG_RUNTIME_DIR gerekir."""
    p = None
    try:
        env = {**os.environ}
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        p = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env
        )
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
        return p.returncode, out.decode(errors="replace")
    except Exception:
        if p and p.returncode is None:
            p.kill()
        return 1, ""


@lru_cache(maxsize=1)
def _systemd_run_help() -> str:
    """systemd-run --help çıktısı (desteklenen bayraklar için); bir kez okunur."""
    try:
        return subprocess.run(["systemd-run", "--help"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return ""


UNIT_READY_TIMEOUT = 600  # saniye: birimdeki model bu sürede hazır olmazsa durdurulur


def _model_file(model_name: str) -> str:
    """İstemcinin verdiği model adını modeller klasöründeki yola çevirir.
    Mutlak yol ya da normalleşince `..` içeren ad 400 ile reddedilir. realpath ile sınırlanmaz:
    klasördeki sembolik bağlar başka klasörleri gösterebilir ve öyle de yüklenmeli."""
    if os.path.isabs(model_name) or ".." in os.path.normpath(model_name).split(os.sep):
        raise HTTPException(status_code=400, detail=L(f"Invalid model name: {model_name}", f"Geçersiz model adı: {model_name}"))
    return os.path.join(settings.MODELS_DIR, model_name)


def _preset_name(name: str) -> str:
    """Ön ayar adı dosya adı olur: boş, mutlak, ayraçlı ya da `..` içeren ad 400 ile reddedilir."""
    if not name or os.path.isabs(name) or "/" in name or os.sep in name or ".." in name:
        raise HTTPException(status_code=400, detail=L(f"Invalid preset name: {name}", f"Geçersiz ön ayar adı: {name}"))
    return name


async def _main_pid(unit: str) -> int:
    _, out = await _exec("systemctl", "--user", "show", "-p", "MainPID", "--value", unit)
    try:
        return int(out.strip() or 0)
    except ValueError:
        return 0


@lru_cache(maxsize=4)
def _server_help_text(binary: str) -> str:
    """llama-server --help çıktısı (bayrak adları sürümler arasında değişiyor:
    --no-mmap  ->  --load-mode none gibi). Bir kez okunur, önbelleklenir."""
    try:
        proc = subprocess.run(
            [binary, "--help"], capture_output=True, text=True, timeout=20
        )
        return (proc.stdout or "") + (proc.stderr or "")
    except Exception:
        return ""


class ProcessManager:
    def __init__(self):
        self.active_processes: Dict[str, ActiveModelProcess] = {}
        self._used_ports: set[int] = set()
        self._guessed: set = set()  # parametreleri bilinmeyen (komuttan kurulan) kayıtlar: birim adı ya da pid
        self._callbacks: list[Callable] = []
        self.dropped: Dict[str, ActiveModelProcess] = {}  # çalışırken düşen, geri açılacak modeller
        self._log_dir = os.path.join(settings.MODELS_DIR, ".logs")
        self._presets_dir = os.path.join(settings.MODELS_DIR, ".presets")
        # systemd birimlerinde çalışan süreçlerin bilgisi (panel yeniden başlayınca geri bulmak için)
        self._units_file = os.path.join(settings.MODELS_DIR, ".runner-units.json")
        os.makedirs(self._log_dir, exist_ok=True)
        os.makedirs(self._presets_dir, exist_ok=True)
        self._load_presets()

    def _load_presets(self):
        """Presetleri diskten yükle."""
        self.presets: Dict[str, ServerPreset] = {}
        if not os.path.exists(self._presets_dir):
            return
        for f in os.listdir(self._presets_dir):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(self._presets_dir, f), "r") as fh:
                        data = json.load(fh)
                        preset = ServerPreset(**data)
                        self.presets[_preset_name(preset.name)] = preset
                except Exception:
                    continue

    def _save_preset_to_disk(self, preset: ServerPreset):
        """Tek bir preset'i diske yaz."""
        path = os.path.join(self._presets_dir, f"{preset.name}.json")
        with open(path, "w") as fh:
            json.dump(preset.model_dump(), fh, indent=2, default=str)

    def register_callback(self, callback: Callable):
        self._callbacks.append(callback)

    async def _notify_update(self):
        for callback in self._callbacks:
            await callback(list(self.active_processes.values()))

    def _port_is_free(self, port: int) -> bool:
        """Portu gerçekten dinleyebiliyor muyuz? (başka süreç tutuyor olabilir)"""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((settings.LLAMA_SERVER_HOST, port))
                return True
            except OSError:
                return False

    def _get_next_available_port(self) -> int:
        port = settings.LLAMA_SERVER_PORT_START
        while port in self._used_ports or not self._port_is_free(port):
            port += 1
            if port > settings.LLAMA_SERVER_PORT_START + 200:
                raise RuntimeError(L("No free port found (range 9001-9201 is full)", "Boş port bulunamadı (9001-9201 aralığı dolu)"))
        return port

    def _read_units(self) -> dict:
        try:
            with open(self._units_file, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_units(self, data: dict):
        tmp = self._units_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, default=str)
        os.replace(tmp, self._units_file)

    def _remember_unit(self, info: ActiveModelProcess):
        data = self._read_units()
        data[info.unit] = info.model_dump(mode="json", exclude={"pid", "status"})
        self._write_units(data)

    def _forget_unit(self, unit: str):
        data = self._read_units()
        if data.pop(unit, None) is not None:
            self._write_units(data)

    async def adopt_units(self) -> List[str]:
        """Panel yeniden başlayınca çalışan llama-runner-*.service birimlerini geri bulur.
        Model adı, port ve parametreler JSON kaydından; kayıt yoksa süreç komutundan okunur."""
        if not _systemd():
            return []
        rc, out = await _exec("systemctl", "--user", "list-units", "--plain", "--no-legend",
                              "--state=active,activating,deactivating,reloading", "llama-runner-*.service")
        if rc != 0:
            return []
        saved = self._read_units()
        kept, adopted = {}, []
        for line in out.splitlines():
            m = re.match(r"(llama-runner-(\d+))\.service\s", line.strip() + " ")
            if not m:
                continue
            unit, port = m.group(1), int(m.group(2))
            pid = await _main_pid(unit)
            entry = saved.get(unit)
            try:
                info = ActiveModelProcess(**{**entry, "pid": pid, "status": ModelStatus.LOADING, "unit": unit})
            except (TypeError, ValueError):  # kayıt yok ya da bozuk: süreç komutundan kur
                info = self._unit_from_cmdline(unit, pid, port)
            if unit not in self._guessed:  # tahmini ayar kaydedilirse sonraki açılışta gerçek sanılır
                kept[unit] = info.model_dump(mode="json", exclude={"pid", "status"})  # kayıtta gerçek dosya adı kalır
            if info.model_name in self.active_processes:
                # Aynı model başka bir birimde de çalışıyor: ikisini de göster (ikisi de durdurulabilsin)
                info.model_name = f"{info.model_name} :{info.port}"
            self.active_processes[info.model_name] = info
            self._used_ports.add(info.port)
            asyncio.create_task(self._watch_unit(info.model_name))
            adopted.append(info.model_name)
        for unit in saved.keys() - kept.keys():  # panel kapalıyken düşmüş: bu açılışta başlatıldıysa geri açılır
            try:
                info = ActiveModelProcess(**{**saved[unit], "pid": 0, "status": ModelStatus.RUNNING, "unit": unit})
                if info.started_at.timestamp() > psutil.boot_time() and info.model_name not in self.active_processes:
                    self.dropped[info.model_name] = info
            except (TypeError, ValueError):
                pass
        if kept != saved:
            self._write_units(kept)
        if adopted:
            await self._notify_update()
        return adopted

    def _unit_from_cmdline(self, unit: str, pid: int, port: int) -> ActiveModelProcess:
        """Kaydı olmayan birim için kayıt; komut okunamasa da birim listede kalır (durdurulabilsin)."""
        try:
            proc = psutil.Process(pid)
            cmd = proc.cmdline()
            path = next(cmd[i + 1] for i, c in enumerate(cmd[:-1]) if c in ("-m", "--model"))
            started = datetime.fromtimestamp(proc.create_time())
        except (psutil.Error, StopIteration, ValueError, OSError):
            cmd, path, started = [], "", datetime.now()
        name = os.path.basename(path) or unit
        log = os.path.join(self._log_dir, f"{name}_{port}.log")
        self._guessed.add(unit)  # varsayılan parametre: yeniden başlatma reddedilir
        return ActiveModelProcess(
            model_name=name, model_path=path, pid=pid, port=port, status=ModelStatus.LOADING,
            started_at=started, log_file=log if os.path.exists(log) else "",
            params=LlamaServerParams(), command=cmd, unit=unit,
        )

    async def adopt_existing(self) -> List[str]:
        """Backend yeniden başladığında sahipsiz kalan llama-server süreçlerini devralır.

        Aksi halde süreçler 9001+ portlarını tutmaya devam eder, kayıt defteri boş
        görünür ve aynı portta yeni model başlatma denemesi çakışır.
        """
        models_dir = os.path.realpath(settings.MODELS_DIR)
        adopted: List[str] = []

        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                cmd = proc.info.get("cmdline") or []
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            # Kabuk sarmalayıcılarını değil, gerçek llama-server ikilisini al
            if not cmd or os.path.basename(str(cmd[0])) != "llama-server":
                continue

            model_path, port = None, None
            for i, c in enumerate(cmd):
                nxt = cmd[i + 1] if i + 1 < len(cmd) else None
                if c in ("-m", "--model") and nxt:
                    model_path = nxt
                elif c == "--port" and nxt:
                    try:
                        port = int(nxt)
                    except ValueError:
                        pass

            if not model_path or not port:
                continue

            # Göreli model yolu sürecin kendi cwd'sine göre çözülür
            resolved = model_path
            if not os.path.isabs(resolved):
                try:
                    resolved = os.path.join(proc.cwd(), resolved)
                except (psutil.Error, OSError):
                    pass
            # realpath KULLANILMAZ: model dosyaları symlink olabilir ve realpath
            # hedefi models/ dışına taşır. abspath yeterli.
            resolved = os.path.abspath(resolved)

            # Yalnızca bu uygulamanın model dizinindeki süreçleri devral
            # Ad eşleşmesiyle devralma yok: models/ içindeki kısayollar yüzünden
            # LM Studio ve çiftlik süreçleri devralınıp kapanışta öldürülüyordu.
            if not resolved.startswith(models_dir):
                continue

            model_name = os.path.basename(resolved)
            if proc.info["pid"] in {p.pid for p in self.active_processes.values()}:
                continue  # zaten bilinen (ör. systemd biriminden geri bulunan) süreç

            log_path = os.path.join(self._log_dir, f"{model_name}_{port}.log")
            # Bir llama-runner-* biriminde çalışıyorsa birim adını tut: kapanışta durdurulmasın
            try:
                with open(f"/proc/{proc.info['pid']}/cgroup") as fh:
                    m = re.search(r"(llama-runner-\d+)\.service", fh.read())
            except OSError:
                m = None
            known = next((p for p in self.active_processes.values() if m and p.unit == m.group(1)), None)
            if known:  # birimden zaten geri bulundu (MainPID o an 0 dönmüş olabilir): ikinci kayıt açma
                known.pid = known.pid or proc.info["pid"]
                continue
            if model_name in self.active_processes:
                if not m:
                    continue
                model_name = f"{model_name} :{port}"  # birim gizlenmesin: ikinci kopya portuyla listelenir
            self.active_processes[model_name] = ActiveModelProcess(
                model_name=model_name,
                model_path=resolved,
                pid=proc.info["pid"],
                port=port,
                status=ModelStatus.RUNNING,
                started_at=datetime.fromtimestamp(proc.info.get("create_time") or 0),
                log_file=log_path if os.path.exists(log_path) else "",
                params=LlamaServerParams(),
                command=[str(c) for c in cmd],
                unit=m.group(1) if m else None,
            )
            self._used_ports.add(port)
            self._guessed.add(m.group(1) if m else proc.info["pid"])
            asyncio.create_task(self._watch_unit(model_name))  # süreç bitince kayıt silinsin
            adopted.append(model_name)

        if adopted:
            await self._notify_update()
        return adopted

    def build_llama_server_command(
        self, model_path: str, params: LlamaServerParams, port: int
    ) -> List[str]:
        """llama-server komut satırını parametrelerden oluşturur."""
        cmd = [
            settings.LLAMA_SERVER_PATH,
            "-m", model_path,
            "--host", params.host,
            "--port", str(port),  # params.port yok sayılır: kayıt, birim adı ve sağlık denetimi bu portu kullanır
            "--ctx-size", str(params.n_ctx),
            "--n-gpu-layers", str(params.n_gpu_layers),
            "--threads", str(params.n_threads),
            "--batch-size", str(params.n_batch),
            "--ubatch-size", str(params.n_ubatch),
            "--metrics",  # Ana sayfanın token sayaçları
        ]

        if params.flash_attn:
            cmd.extend(["--flash-attn", "on"])
        if params.no_mmap:
            # llama.cpp build'leri arasında bayrak adı değişiyor:
            # eski sürümler --no-mmap, yeni sürümler --load-mode none bekliyor.
            help_text = _server_help_text(settings.LLAMA_SERVER_PATH)
            if "--load-mode" in help_text:
                cmd.extend(["--load-mode", "none"])
            elif "--no-mmap" in help_text:
                cmd.append("--no-mmap")
        if params.mlock:
            cmd.append("--mlock")
        if params.cont_batching:
            cmd.append("--cont-batching")
        if params.verbose:
            cmd.append("--verbose")

        # Parallel slots
        if params.n_parallel > 1:
            cmd.extend(["--parallel", str(params.n_parallel)])

        # Sampling (passed as server defaults)
        cmd.extend(["--temp", str(params.temperature)])
        cmd.extend(["--top-k", str(params.top_k)])
        cmd.extend(["--top-p", str(params.top_p)])
        if params.min_p > 0:
            cmd.extend(["--min-p", str(params.min_p)])
        cmd.extend(["--repeat-penalty", str(params.repeat_penalty)])
        cmd.extend(["--repeat-last-n", str(params.repeat_last_n)])
        if params.presence_penalty != 0:
            cmd.extend(["--presence-penalty", str(params.presence_penalty)])
        if params.frequency_penalty != 0:
            cmd.extend(["--frequency-penalty", str(params.frequency_penalty)])

        # Mirostat
        if params.mirostat > 0:
            cmd.extend(["--mirostat", str(params.mirostat)])
            cmd.extend(["--mirostat-ent", str(params.mirostat_tau)])
            cmd.extend(["--mirostat-lr", str(params.mirostat_eta)])

        # Seed
        if params.seed >= 0:
            cmd.extend(["--seed", str(params.seed)])

        # Stop dizileri llama-server'da başlatma bayrağı DEĞİL; istek
        # gövdesinde gönderilir (chat proxy params.stop kullanır).

        # RoPE scaling
        if params.rope_scaling_type:
            cmd.extend(["--rope-scaling", params.rope_scaling_type])
        if params.rope_freq_base is not None:
            cmd.extend(["--rope-freq-base", str(params.rope_freq_base)])
        if params.rope_freq_scale is not None:
            cmd.extend(["--rope-freq-scale", str(params.rope_freq_scale)])

        # YARN
        if params.yarn_ext_factor is not None:
            cmd.extend(["--yarn-ext-factor", str(params.yarn_ext_factor)])
        if params.yarn_attn_factor is not None:
            cmd.extend(["--yarn-attn-factor", str(params.yarn_attn_factor)])
        if params.yarn_beta_fast is not None:
            cmd.extend(["--yarn-beta-fast", str(params.yarn_beta_fast)])
        if params.yarn_beta_slow is not None:
            cmd.extend(["--yarn-beta-slow", str(params.yarn_beta_slow)])
        if params.yarn_orig_ctx is not None:
            cmd.extend(["--yarn-orig-ctx", str(params.yarn_orig_ctx)])

        # KV cache quantization
        if params.type_k:
            cmd.extend(["--cache-type-k", params.type_k])
        if params.type_v:
            cmd.extend(["--cache-type-v", params.type_v])

        # LoRA
        if params.lora_adapter:
            cmd.extend(["--lora", params.lora_adapter])

        # mmproj (vision)
        if params.mmproj:
            cmd.extend(["--mmproj", params.mmproj])

        # Jinja chat template
        if params.jinja:
            cmd.append("--jinja")

        return cmd

    def preview_command(
        self, model_name: str, params: LlamaServerParams
    ) -> CommandPreviewResponse:
        """Komutu gerçekten çalıştırmadan önizleme döndürür."""
        model_path = _model_file(model_name)
        port = self._get_next_available_port()
        cmd = self.build_llama_server_command(model_path, params, port)
        return CommandPreviewResponse(
            command=cmd,
            command_string=" ".join(cmd),
        )

    def _need_gb(self, model_path: str, params: LlamaServerParams) -> float:
        """Bellek ihtiyacı (GB, bağlam payı dahil). Bellek denetimi ve birimin MemoryMax
        sınırı bu tek tahminden çıkar. Göreli mmproj model dizinine göre çözülür."""
        paths = [model_path]
        if params.mmproj:
            mp = os.path.join(settings.MODELS_DIR, params.mmproj)  # mutlak yolsa olduğu gibi kalır
            if os.path.isfile(mp):
                paths.append(mp)
        slots = params.n_parallel if params.n_parallel > 1 else 0  # 1 ise bayrak verilmez, llama-server seçer
        return memory.gerekli_gb(paths, params.n_ctx, params.type_k, params.type_v, slots)

    async def load_model(
        self, model_name: str, params: LlamaServerParams, force: bool = False, bekleyen: float = 0
    ) -> ActiveModelProcess:
        """llama-server başlatır: systemd varsa ayrı kullanıcı biriminde, yoksa alt süreç olarak.
        Bellek yetmiyorsa 409 (force=True denetimi atlar).
        `bekleyen`: yüklenmekte olan modellerin henüz ayırmadığı bellek (GB)."""
        existing = self.active_processes.get(model_name)
        if existing and existing.status in (ModelStatus.RUNNING, ModelStatus.LOADING):
            return existing  # çalışıyor ya da yükleniyor: ikinci kopya başlatma
        if existing:
            # Başarısız kayıt: süreci/birimi hâlâ yaşıyor olabilir; üzerine yazmadan önce durdur
            await self.unload_model(model_name)
            if model_name in self.active_processes:  # beklerken başka bir istek başlattı
                return self.active_processes[model_name]

        model_path = _model_file(model_name)
        if not os.path.exists(model_path):
            raise FileNotFoundError(L(f"Model file not found: {model_path}", f"Model dosyası bulunamadı: {model_path}"))
        try:
            gerekli = self._need_gb(model_path, params)
        except OSError:
            raise FileNotFoundError(L(f"Model file or a split part not found: {model_path}",
                                      f"Model dosyası ya da bir parçası bulunamadı: {model_path}"))
        if not force:
            memory.kontrol(gerekli, memory.bos_gb() - bekleyen)

        # Port ve kayıt ilk await'ten önce ayrılır: asyncio'da bu blok bölünmez, eşzamanlı
        # iki istek aynı portu alamaz; aynı model için ikinci istek yukarıda LOADING kaydı görür.
        params = params.model_copy(update={"port": None})
        port = self._get_next_available_port()
        log_file_path = os.path.join(self._log_dir, f"{model_name.replace('/', '_')}_{port}.log")  # alt klasördeki model
        info = ActiveModelProcess(
            model_name=model_name, model_path=model_path, pid=0, port=port,
            status=ModelStatus.LOADING, started_at=datetime.now(), log_file=log_file_path,
            params=params, command=self.build_llama_server_command(model_path, params, port),
            unit=f"llama-runner-{port}" if _systemd() else None,
        )
        self.active_processes[model_name] = info
        self._used_ports.add(port)
        self._guessed.discard(info.unit)
        try:
            if info.unit and await self._start_unit(info, gerekli):
                return info
            info.unit = None
            return await self._start_process(info)
        except BaseException:
            if self.active_processes.get(model_name) is info:
                del self.active_processes[model_name]
            self._used_ports.discard(port)
            raise

    async def _start_process(self, info: ActiveModelProcess) -> ActiveModelProcess:
        """Eski yöntem: panelin alt süreci (panel kapanınca o da kapanır)."""
        log_file = await aiofiles.open(info.log_file, mode="w")
        process = await asyncio.create_subprocess_exec(*info.command, stdout=log_file, stderr=log_file)
        info.pid = process.pid
        asyncio.create_task(self._health_check_process(info.model_name, process, log_file))
        await self._notify_update()
        return info

    async def _start_unit(self, info: ActiveModelProcess, gerekli: float) -> bool:
        """llama-server'ı geçici kullanıcı birimi olarak başlatır; panel yeniden başlasa da yaşar.
        Çıktı aynı log dosyasına yazılır (Canlı Terminal değişmeden izler).
        Kullanıcı yöneticisine ulaşılamıyorsa False (çağıran eski yönteme döner)."""
        if "--expand-environment" in _systemd_run_help():
            flags, args = ["--expand-environment=no"], info.command
        else:  # eski systemd: $ işaretleri değişken sanılmasın
            flags, args = [], [c.replace("$", "$$") for c in info.command]
        rc, _ = await _exec(
            "systemd-run", "--user", "--collect", "--unit", info.unit, *flags,
            f"--working-directory={os.getcwd()}",  # göreli mmproj/lora yolları eskisi gibi çözülsün
            "-p", f"MemoryMax={math.ceil(gerekli) + 4}G",
            "-p", f"StandardOutput=truncate:{info.log_file}",
            "-p", f"StandardError=truncate:{info.log_file}",
            *args,
        )
        # systemd-run zaman aşımına uğrasa da birim başlamış olabilir: etkinse kaydı bırakma
        if rc != 0 and (await _exec("systemctl", "--user", "is-active", info.unit))[1].strip() not in ("active", "activating", "reloading"):
            if (await _exec("systemctl", "--user", "show-environment"))[0] != 0:
                return False
            raise RuntimeError(L(f"systemd-run could not start {info.unit}", f"systemd-run {info.unit} birimini başlatamadı"))
        info.pid = await _main_pid(info.unit)
        if self.active_processes.get(info.model_name) is not info:  # başlarken Durdur'a basıldı
            await _exec("systemctl", "--user", "stop", info.unit, timeout=60)
            return True
        try:
            self._remember_unit(info)
        except Exception:
            pass  # kayıt yazılamadı: birim yine listede kalır, sonraki açılışta komutundan geri bulunur
        asyncio.create_task(self._watch_unit(info.model_name))
        await self._notify_update()
        return True

    async def _watch_unit(self, model_name: str):
        """Birimdeki sürecin hazır olmasını bekler; süreç bitince kaydı siler.
        Süreç yaşadıkça LOADING kalır; FAILED yalnızca süreç bitince ya da süre dolunca
        (o zaman birim durdurulur, FAILED etiketiyle çalışır halde kalmaz)."""
        import httpx

        info = self.active_processes.get(model_name)
        if not info:
            return
        mine = lambda: self.active_processes.get(model_name) is info

        async def alive() -> bool:
            if not info.pid:
                info.pid = await _main_pid(info.unit)  # MainPID ilk sorguda hazır olmayabilir
            return bool(info.pid) and psutil.pid_exists(info.pid)

        if info.status == ModelStatus.LOADING:
            ready = False
            for _ in range(UNIT_READY_TIMEOUT):
                await asyncio.sleep(1)
                if not mine() or not await alive():
                    break
                try:
                    async with httpx.AsyncClient(timeout=2.0) as client:
                        if (await client.get(f"http://{settings.LLAMA_SERVER_HOST}:{info.port}/health")).status_code == 200:
                            ready = True
                            break
                except Exception:
                    continue
            if not mine():
                return
            info.status = ModelStatus.RUNNING if ready else ModelStatus.FAILED
            await self._notify_update()
            if not ready and await alive():
                await _exec("systemctl", "--user", "stop", info.unit, timeout=60)
        while mine() and await alive():
            await asyncio.sleep(2)
        if mine():
            del self.active_processes[model_name]
            self._used_ports.discard(info.port)
            self._forget_unit(info.unit)
            if info.status == ModelStatus.RUNNING and (info.unit or info.pid) not in self._guessed:
                self.dropped[model_name] = info
            await self._notify_update()

    async def restore_dropped(self, now: float, ac: bool = True):
        """Durdur'a basılmadan düşen modelleri aynı ayarlarla, bellek yetiyorsa geri açar.
        Çağrı başına en çok bir model; `ac` False ise yalnızca sayaçları işler."""
        for ad in [a for a in self.active_processes if a not in self.dropped]:
            manual.saglam(ad, now)
        for ad, info in list(self.dropped.items()):
            if ad in self.active_processes:  # geri yükleniyor; hazır olana dek listede kalır
                if self.active_processes[ad].status == ModelStatus.RUNNING:
                    del self.dropped[ad]
            elif manual.bitti(ad):
                del self.dropped[ad]
            elif manual.sirada(ad, now) and ac:
                try:
                    memory.kontrol(self._need_gb(info.model_path, info.params), memory.bos_gb())
                except HTTPException:
                    continue  # bellek boşalınca yeniden denenir
                except OSError:  # dosya silinmiş
                    del self.dropped[ad]
                    continue
                manual.denendi(ad, now)
                print(f"Restarting dropped runner model: {ad}")
                await self.load_model(os.path.relpath(info.model_path, settings.MODELS_DIR), info.params)
                return

    async def unload_model(self, model_name: str) -> bool:
        """Süreci durdurur: birimdeyse systemctl --user stop, değilse SIGTERM (gerekirse SIGKILL)."""
        # Kayıt defterinden önce düşür: sağlık kontrolü görevi süreç ölürken
        # aynı kaydı silebilir (yarış durumu -> KeyError).
        self.dropped.pop(model_name, None)
        manual.reset(model_name)
        process_info = self.active_processes.pop(model_name, None)
        if process_info is None:
            return False

        if process_info.unit:
            rc, _ = await _exec("systemctl", "--user", "stop", process_info.unit, timeout=60)
            self._forget_unit(process_info.unit)
            if rc == 0 or not process_info.pid:
                self._used_ports.discard(process_info.port)
                await self._notify_update()
                return True
            # systemctl başarısız: süreci doğrudan durdur (birim de onunla biter)

        try:
            if process_info.pid:  # pid 0 = henüz başlamamış kayıt (0'a sinyal tüm süreç grubuna gider)
                proc = psutil.Process(process_info.pid)
                proc.terminate()
                await asyncio.sleep(2)
                if proc.is_running():
                    proc.kill()
        except psutil.NoSuchProcess:
            pass

        self._used_ports.discard(process_info.port)

        await self._notify_update()
        return True

    async def restart_model(self, model_name: str) -> ActiveModelProcess:
        """Süreci durdurup yeniden başlatır."""
        if model_name not in self.active_processes:
            raise ValueError(L(f"{model_name} is not running, cannot restart", f"{model_name} çalışmıyor, yeniden başlatılamaz"))
        info = self.active_processes[model_name]
        if (info.unit or info.pid) in self._guessed:
            raise HTTPException(status_code=409, detail=L(
                f"{model_name}: launch settings are unknown (found running at startup). Stop it and start it again from Advanced start.",
                f"{model_name}: başlatma ayarları bilinmiyor (açılışta çalışır bulundu). Durdurup Gelişmiş başlatma sayfasından yeniden başlat."))
        # Kayıttaki gerçek dosya adı ("m.gguf :9002" gibi liste adı değil) ve kayıtlı parametreler
        file_name = os.path.relpath(info.model_path, settings.MODELS_DIR)
        await self.unload_model(model_name)
        return await self.load_model(file_name, info.params, force=True)  # bellek az önce boşaldı

    async def get_logs(self, model_name: str, lines: int = 100) -> List[str]:
        """Son N satır log döndürür."""
        if model_name not in self.active_processes:
            return []
        log_path = self.active_processes[model_name].log_file
        if not os.path.exists(log_path):
            return []
        try:
            async with aiofiles.open(log_path, mode="r") as f:
                content = await f.read()
                all_lines = content.splitlines()
                return all_lines[-lines:] if lines > 0 else all_lines
        except Exception:
            return []

    async def _health_check_process(self, model_name, process, log_file):
        """HTTP üzerinden llama-server hazırlığını kontrol eder."""
        import httpx

        process_info = self.active_processes.get(model_name)
        if not process_info:
            return

        port = process_info.port
        health_url = f"http://{settings.LLAMA_SERVER_HOST}:{port}/health"

        # Süreç yaşadıkça bekle (en çok UNIT_READY_TIMEOUT); süre dolarsa süreci sonlandır
        ready = False
        for _ in range(UNIT_READY_TIMEOUT):
            await asyncio.sleep(1)
            if process.returncode is not None:
                # Process died
                break
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    resp = await client.get(health_url)
                    if resp.status_code == 200:
                        ready = True
                        break
            except Exception:
                continue

        if model_name not in self.active_processes:
            return

        if ready and process.returncode is None:
            self.active_processes[model_name].status = ModelStatus.RUNNING
        else:
            self.active_processes[model_name].status = ModelStatus.FAILED
            if process.returncode is None:
                process.terminate()

        await self._notify_update()

        # Wait for process to end and clean up
        await process.wait()
        await log_file.close()
        if model_name in self.active_processes:
            self._used_ports.discard(self.active_processes[model_name].port)
            del self.active_processes[model_name]
            await self._notify_update()

    # ── Preset management ──
    def list_presets(self) -> List[ServerPreset]:
        return list(self.presets.values())

    def save_preset(self, req: SavePresetRequest) -> ServerPreset:
        _preset_name(req.name)
        now = datetime.now()
        existing = self.presets.get(req.name)
        preset = ServerPreset(
            name=req.name,
            params=req.params,
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self.presets[req.name] = preset
        self._save_preset_to_disk(preset)
        return preset

    def delete_preset(self, name: str) -> bool:
        if _preset_name(name) not in self.presets:
            return False
        del self.presets[name]
        path = os.path.join(self._presets_dir, f"{name}.json")
        if os.path.exists(path):
            os.remove(path)
        return True

    def get_process_by_model(self, model_name: str) -> Optional[ActiveModelProcess]:
        return self.active_processes.get(model_name)

    def get_all_processes(self) -> List[ActiveModelProcess]:
        return list(self.active_processes.values())


process_manager = ProcessManager()