"""MODÜL B: llama-server süreç orkestratörü.

Tüm llama-server CLI bayraklarını destekler, preset kaydetme/yükleme,
canlı komut önizleme, sağlık kontrolü (HTTP health check) ve zombie
süreç temizleme sağlar.
"""
import asyncio
import json
import os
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
        self._callbacks: list[Callable] = []
        self._log_dir = os.path.join(settings.MODELS_DIR, ".logs")
        self._presets_dir = os.path.join(settings.MODELS_DIR, ".presets")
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
                        self.presets[preset.name] = preset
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
            if model_name in self.active_processes:
                continue

            log_path = os.path.join(self._log_dir, f"{model_name}_{port}.log")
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
            )
            self._used_ports.add(port)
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
            "--port", str(params.port or port),
            "--ctx-size", str(params.n_ctx),
            "--n-gpu-layers", str(params.n_gpu_layers),
            "--threads", str(params.n_threads),
            "--batch-size", str(params.n_batch),
            "--ubatch-size", str(params.n_ubatch),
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

        # Speculative decoding
        if params.n_draft > 0:
            cmd.extend(["--draft-max", str(params.n_draft)])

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
        model_path = os.path.join(settings.MODELS_DIR, model_name)
        port = self._get_next_available_port()
        cmd = self.build_llama_server_command(model_path, params, port)
        return CommandPreviewResponse(
            command=cmd,
            command_string=" ".join(cmd),
        )

    async def load_model(
        self, model_name: str, params: LlamaServerParams
    ) -> ActiveModelProcess:
        """llama-server subprocess başlatır."""
        if model_name in self.active_processes:
            existing = self.active_processes[model_name]
            if existing.status == ModelStatus.RUNNING:
                return existing

        model_path = os.path.join(settings.MODELS_DIR, model_name)
        if not os.path.exists(model_path):
            raise FileNotFoundError(L(f"Model file not found: {model_path}", f"Model dosyası bulunamadı: {model_path}"))

        port = self._get_next_available_port()
        log_file_path = os.path.join(self._log_dir, f"{model_name}_{port}.log")

        command = self.build_llama_server_command(model_path, params, port)

        log_file = await aiofiles.open(log_file_path, mode="w")

        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=log_file,
            stderr=log_file,
        )

        process_info = ActiveModelProcess(
            model_name=model_name,
            model_path=model_path,
            pid=process.pid,
            port=port,
            status=ModelStatus.LOADING,
            started_at=datetime.now(),
            log_file=log_file_path,
            params=params,
            command=command,
        )

        self.active_processes[model_name] = process_info
        self._used_ports.add(port)

        # Background health check
        asyncio.create_task(self._health_check_process(model_name, process, log_file))

        await self._notify_update()
        return process_info

    async def unload_model(self, model_name: str) -> bool:
        """Süreci SIGTERM ile durdurur, gerekirse SIGKILL."""
        # Kayıt defterinden önce düşür: sağlık kontrolü görevi süreç ölürken
        # aynı kaydı silebilir (yarış durumu -> KeyError).
        process_info = self.active_processes.pop(model_name, None)
        if process_info is None:
            return False

        try:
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
        # unload_model kaydı siler; parametreleri önceden al.
        saved_params = self.active_processes[model_name].params
        await self.unload_model(model_name)
        return await self.load_model(model_name, saved_params)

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

        # Poll up to 60 seconds
        ready = False
        for _ in range(60):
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
        if name not in self.presets:
            return False
        del self.presets[name]
        path = os.path.join(self._presets_dir, f"{name}.json")
        if os.path.exists(path):
            os.remove(path)
        return True

    def get_preset(self, name: str) -> Optional[ServerPreset]:
        return self.presets.get(name)

    def get_process_by_model(self, model_name: str) -> Optional[ActiveModelProcess]:
        return self.active_processes.get(model_name)

    def get_all_processes(self) -> List[ActiveModelProcess]:
        return list(self.active_processes.values())


process_manager = ProcessManager()