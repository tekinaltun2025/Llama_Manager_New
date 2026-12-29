from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime
from enum import Enum


class ModelStatus(str, Enum):
    UNLOADED = "unloaded"
    LOADING = "loading"
    RUNNING = "running"
    FAILED = "failed"


class ModelFile(BaseModel):
    name: str
    path: str
    size_bytes: int
    modified_at: datetime


class LlamaServerParams(BaseModel):
    """Tüm llama-server başlatma bayrakları."""

    # Model & Context
    model: Optional[str] = None
    n_ctx: int = 4096
    n_gpu_layers: int = 99  # GPU destekli derleme varsayılan; CPU-only'de yok sayılır
    n_threads: int = 8
    n_batch: int = 512
    n_ubatch: int = 512

    # Memory / mmap / mlock
    flash_attn: bool = False
    no_mmap: bool = True
    mlock: bool = False

    # Parallelism & batching
    n_parallel: int = 1
    cont_batching: bool = False

    # Sampling (runtime overrides)
    temperature: float = 0.8
    top_k: int = 40
    top_p: float = 0.95
    min_p: float = 0.0
    repeat_penalty: float = 1.1
    repeat_last_n: int = 64
    presence_penalty: float = 0.0
    frequency_penalty: float = 0.0
    mirostat: int = 0
    mirostat_tau: float = 5.0
    mirostat_eta: float = 0.1
    seed: int = -1
    stop: List[str] = []

    # RoPE / scaling
    rope_scaling_type: Optional[str] = None
    rope_freq_base: Optional[float] = None
    rope_freq_scale: Optional[float] = None
    yarn_ext_factor: Optional[float] = None
    yarn_attn_factor: Optional[float] = None
    yarn_beta_fast: Optional[float] = None
    yarn_beta_slow: Optional[float] = None
    yarn_orig_ctx: Optional[int] = None

    # KV cache
    type_k: Optional[str] = None
    type_v: Optional[str] = None

    # LoRA
    lora_adapter: Optional[str] = None

    # Vision / mmproj
    mmproj: Optional[str] = None

    # Jinja / chat
    jinja: bool = True  # llama-server'da değer almayan bayrak

    # Logging / verbose
    verbose: bool = False

    # Server
    host: str = "127.0.0.1"
    # None = otomatik port ataması (LLAMA_SERVER_PORT_START'tan itibaren)
    port: Optional[int] = None


class LoadModelRequest(BaseModel):
    model_name: str
    params: LlamaServerParams = Field(default_factory=LlamaServerParams)
    # Bellek denetimini atla ("Yine de başlat")
    force: bool = False


class EstimateRequest(BaseModel):
    model_path: str
    n_ctx: int = 4096
    mmproj_path: Optional[str] = None
    n_parallel: int = 1
    type_k: Optional[str] = None
    type_v: Optional[str] = None


class ActiveModelProcess(BaseModel):
    model_name: Optional[str] = None
    model_path: str
    pid: int
    port: int
    status: ModelStatus = ModelStatus.LOADING
    started_at: datetime
    log_file: str
    params: LlamaServerParams
    command: Optional[List[str]] = None
    # Süreç ayrı bir systemd kullanıcı biriminde çalışıyorsa birim adı (panel yeniden başlasa da yaşar)
    unit: Optional[str] = None


class ChatRequest(BaseModel):
    model_name: str
    # runner: Runner Control süreci; farm: llama-swap'ta hazır model; npu: çalışan NPU modeli
    source: Literal["runner", "farm", "npu", "vllm"] = "runner"
    prompt: str = ""
    # OpenAI uyumlu mesaj listesi tercih edilir; verilmezse prompt tek
    # kullanıcı mesajına dönüştürülür.
    messages: Optional[List[dict]] = None
    stream: bool = True
    temperature: float = 0.8
    n_predict: int = 512
    stop: List[str] = []
    # Qwen3.5 gibi reasoning modellerinde düşünmeyi kapatır (chat_template_kwargs).
    think: bool = True


class HardwareMetrics(BaseModel):
    timestamp: datetime
    cpu_percent: float
    cpu_cores: int
    ram_used: int
    ram_total: int
    ram_percent: float
    gpu_name: Optional[str] = None
    vram_used: Optional[int] = None
    vram_total: Optional[int] = None
    vram_percent: Optional[float] = None
    gpu_temp: Optional[int] = None
    gpu_util: Optional[float] = None
    gpu_backend: Optional[str] = None


# ── Preset schemas ──
class ServerPreset(BaseModel):
    name: str
    params: LlamaServerParams
    created_at: datetime
    updated_at: datetime


class SavePresetRequest(BaseModel):
    name: str
    params: LlamaServerParams


# ── Command preview ──
class CommandPreviewRequest(BaseModel):
    model_name: str
    params: LlamaServerParams


class CommandPreviewResponse(BaseModel):
    command: List[str]
    command_string: str