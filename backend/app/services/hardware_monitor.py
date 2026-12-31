import asyncio
import glob
import os
import psutil
import subprocess
import time
from collections import deque
from datetime import datetime
from typing import Optional, Dict, Any
from app.models.schemas import HardwareMetrics

CARD_GLOBS = ("/sys/class/drm/card[0-9]", "/sys/class/drm/card[0-9][0-9]")
HISTORY_STEP = 5  # sn


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path) as f:
            # vendor dosyası "0x1002" gibi hex yazar; int(x, 0) ikisini de çözer
            return int(f.read().strip(), 0)
    except (OSError, ValueError):
        return None


class HardwareMonitor:
    """Donanım telemetrisi.

    AMD APU'larda (gfx1151 gibi) VRAM ayrı bir bellek değil; mem_info_vram_used
    sürücünün ayırdığı havuzu gösterir ve tek başına yanıltıcıdır. GTT (paylaşımlı
    bellek) kullanımı da raporlanır ve toplam GPU kullanımı ikisinin toplamıdır.
    """

    def __init__(self):
        self._gpu_type = None
        self._amdgpu_card: Optional[str] = None
        self._detect_gpu()
        self._cpu_times = None
        self._cpu_percent = 0.0
        self.history = deque(maxlen=61)  # son 5 dakika, yalnızca bellekte

    # ── tespit ────────────────────────────────────────────────────────────────
    def _detect_gpu(self):
        try:
            result = subprocess.run(["nvidia-smi"], capture_output=True, text=True, timeout=2)
            if result.returncode == 0:
                self._gpu_type = "nvidia"
                return
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        card = self._find_amdgpu_card()
        if card:
            self._gpu_type = "amd"
            self._amdgpu_card = card
            return

        try:
            result = subprocess.run(["rocm-smi"], capture_output=True, text=True, timeout=2)
            if result.returncode == 0:
                self._gpu_type = "amd"
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    @staticmethod
    def _find_amdgpu_card() -> Optional[str]:
        for pattern in CARD_GLOBS:
            for card in sorted(glob.glob(pattern)):
                dev = os.path.join(card, "device")
                if os.path.exists(os.path.join(dev, "vendor")) and \
                   _read_int(os.path.join(dev, "vendor")) == 0x1002:
                    return dev
        return None

    # ── metrikler ─────────────────────────────────────────────────────────────
    async def get_all_metrics(self) -> HardwareMetrics:
        cpu_percent = self._cpu_usage()
        cpu_cores = psutil.cpu_count(logical=True)
        mem = psutil.virtual_memory()
        ram_used = round((mem.total - mem.available) / (1024 ** 2))
        ram_total = round(mem.total / (1024 ** 2))
        ram_percent = round(mem.percent, 1)

        gpu_metrics = self._gpu_metrics()

        return HardwareMetrics(
            timestamp=datetime.now(),
            cpu_percent=cpu_percent,
            cpu_cores=cpu_cores,
            ram_used=ram_used,
            ram_total=ram_total,
            ram_percent=ram_percent,
            **gpu_metrics,
        )

    def _gpu_metrics(self) -> Dict[str, Any]:
        if self._gpu_type == "nvidia":
            return self._get_nvidia_metrics()
        if self._gpu_type == "amd":
            return self._get_amd_metrics()
        return {}

    # ── geçmiş ────────────────────────────────────────────────────────────────
    def sample(self):
        # CPU için _cpu_usage kullanılmaz: canlı telemetrinin ölçüm aralığını bozar
        self.history.append({
            "t": time.time(),
            "cpu": psutil.cpu_percent(interval=None),
            "gpu": self._gpu_metrics().get("gpu_util"),
            "ram": psutil.virtual_memory().percent,
        })

    async def loop(self):
        psutil.cpu_percent(interval=None)  # ilk çağrı yalnızca taban alır
        while True:
            await asyncio.sleep(HISTORY_STEP)
            try:
                self.sample()  # ayrı iş parçacığında değil: psutil CPU tabanını iş parçacığı başına tutar
            except Exception as e:
                print(f"Hardware sampling failed: {e}")

    def _cpu_usage(self) -> float:
        """Ölçümler arası delta; 0.1 sn bloklamadan gerçek kullanım yüzdesi verir."""
        now = time.monotonic()
        if self._cpu_times is None:
            self._cpu_times = (now, psutil.cpu_times())
            return psutil.cpu_percent(interval=None)
        prev_t, prev = self._cpu_times
        cur = psutil.cpu_times()
        busy = (cur.user + cur.system + cur.nice) - (prev.user + prev.system + prev.nice)
        total = busy + (cur.idle - prev.idle) + (cur.iowait - prev.iowait)
        self._cpu_times = (now, cur)
        if total <= 0:
            return self._cpu_percent
        self._cpu_percent = round(max(0.0, min(100.0, busy / total * 100)), 1)
        return self._cpu_percent

    def _get_nvidia_metrics(self) -> Dict[str, Any]:
        try:
            result = subprocess.run(
                ["nvidia-smi",
                 "--query-gpu=name,memory.used,memory.total,temperature.gpu,utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2,
            )
            line = result.stdout.strip().split("\n")[0]
            parts = [p.strip() for p in line.split(",")]
            return {
                "gpu_name": parts[0],
                "vram_used": int(parts[1]),
                "vram_total": int(parts[2]),
                "vram_percent": round((int(parts[1]) / int(parts[2])) * 100, 1),
                "gpu_temp": int(float(parts[3])),
                "gpu_util": float(parts[4]),
                "gpu_backend": "CUDA",
            }
        except Exception:
            return {"gpu_backend": "CUDA"}

    def _get_amd_metrics(self) -> Dict[str, Any]:
        card = self._amdgpu_card or self._find_amdgpu_card()
        if not card:
            return self._get_amd_metrics_rocm_smi()

        self._amdgpu_card = card
        name = self._read_amdgpu_name(card)

        busy = _read_int(os.path.join(card, "gpu_busy_percent"))
        vram_used = _read_int(os.path.join(card, "mem_info_vram_used"))
        vram_total = _read_int(os.path.join(card, "mem_info_vram_total"))
        gtt_used = _read_int(os.path.join(card, "mem_info_gtt_used"))
        temp = None
        for hw in glob.glob(os.path.join(card, "hwmon", "hwmon*", "temp1_input")):
            raw = _read_int(hw)
            if raw is not None:
                temp = round(raw / 1000)
                break

        out: Dict[str, Any] = {
            "gpu_name": name,
            "gpu_backend": "ROCm/HIP",
            "gpu_util": float(busy) if busy is not None else None,
            "gpu_temp": temp,
        }

        # APU (birleşik bellek): mem_info_vram_* sabit bir carve-out havuzudur, canlı
        # kullanımı göstermez (model yüklenince değişmez). Bu durumda GPU belleği
        # sistem RAM'iyle aynıdır; RAM kullanımını raporlamak tek dürüst seçenek.
        sys_mem = psutil.virtual_memory()
        is_uma = bool(vram_total and vram_total > sys_mem.total * 0.5)

        if is_uma:
            out.update({
                "vram_used": round((sys_mem.total - sys_mem.available) / (1024 ** 2)),
                "vram_total": round(sys_mem.total / (1024 ** 2)),
                "vram_percent": round(sys_mem.percent, 1),
                "gpu_backend": "ROCm/UMA",
            })
        elif vram_total:
            used_total = vram_used or 0
            out.update({
                "vram_used": round(used_total / (1024 ** 2)),
                "vram_total": round(vram_total / (1024 ** 2)),
                "vram_percent": round(used_total / vram_total * 100, 1),
            })
        return out

    @staticmethod
    def _read_amdgpu_name(card: str) -> str:
        import re
        try:
            with open(os.path.join(card, "product_name")) as f:
                return f.read().strip()
        except OSError:
            pass
        try:
            with open(os.path.join(card, "uevent")) as f:
                for line in f:
                    if line.startswith("DRIVER="):
                        continue
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        return re.sub(r".*:\s*", "", line.strip())
        except OSError:
            pass
        return "AMD GPU"

    def _get_amd_metrics_rocm_smi(self) -> Dict[str, Any]:
        import json as _json
        try:
            result = subprocess.run(
                ["rocm-smi", "--showtemp", "--showuse", "--showmeminfo", "vram", "--json"],
                capture_output=True, text=True, timeout=3,
            )
            data = _json.loads(result.stdout)
            card = next(iter(data.values()))
            busy = card.get("GPU use (%)")
            temp = card.get("Temperature (Sensor edge) (C)") or card.get("Temperature (Sensor junction) (C)")
            used = card.get("VRAM Total Used Memory (B)")
            total = card.get("VRAM Total Memory (B)")
            out: Dict[str, Any] = {
                "gpu_name": "AMD GPU",
                "gpu_backend": "ROCm/HIP",
                "gpu_util": float(busy) if busy is not None else None,
                "gpu_temp": int(float(temp)) if temp is not None else None,
            }
            if used and total:
                out.update({
                    "vram_used": round(int(used) / (1024 ** 2)),
                    "vram_total": round(int(total) / (1024 ** 2)),
                    "vram_percent": round(int(used) / int(total) * 100, 1),
                })
            return out
        except Exception:
            return {"gpu_backend": "ROCm/HIP"}


hardware_monitor = HardwareMonitor()
