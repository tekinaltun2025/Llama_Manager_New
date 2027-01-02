from pydantic_settings import BaseSettings
import os


def _resolve_llama_bin(name: str) -> str:
    """llama.cpp ikilisini bulur; GPU destekli derlemeyi sistemdeki CPU-only
    pakete tercih eder. Debian/Ubuntu'nun /usr/bin/llama-server paketi GPU
    backend'i içermez ve "--gpu-layers yok sayıldı" uyarısı verir.
    """
    candidates = [
        os.path.expanduser("~/llama-cpp-src/build-vulkan/bin"),
        os.path.expanduser("~/llama-cpp-src/build-rocm/bin"),
        os.path.expanduser("~/llama-cpp-src/build/bin"),
        "/usr/local/bin",
    ]
    for directory in candidates:
        path = os.path.join(directory, name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return name  # PATH'e bırak


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "llama manager"
    APP_VERSION: str = "2.0.2"
    
    # Backend Server
    HOST: str = "0.0.0.0"
    PORT: int = 8001
    # Uzak (loopback dışı) istemciler için giriş parolası; boşsa uzak erişim kapalı
    AUTH_PASSWORD: str = ""

    # Llama Server Manager
    # Model dosyalarının bulunduğu mutlak yol
    MODELS_DIR: str = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../models")
    )
    # Yeni modeller için taranan klasörler (":" ile ayrılır); boşsa tarama kapalı
    MODEL_SOURCE_DIRS: str = "~/.lmstudio/models"
    LLAMA_SERVER_PATH: str = _resolve_llama_bin("llama-server")
    LLAMA_QUANTIZE_PATH: str = _resolve_llama_bin("llama-quantize")
    LLAMA_BENCH_PATH: str = _resolve_llama_bin("llama-bench")
    # FastFlowLM (NPU) ikilisi; boşsa PATH'e, sonra Lemonade önbelleğine bakılır
    FLM_BIN: str = ""
    # NPU motoruna vekil üzerinden gelebilecek adresler (virgülle; ör. http://10.0.0.5:52625); boşsa yalnızca bu makine
    FLM_CORS_ORIGINS: str = ""
    # Çiftlik kart tanımları (JSON); boşsa yerleşik tanımlar (app/farm_defaults.json)
    FARM_DEFINITIONS_FILE: str = ""
    # Ayarlar'daki API listesine eklenecek dış adresler (vekil vb.): "model|ad|adres", ";" ile ayrılır
    EXTRA_API_ADDRESSES: str = ""
    # Ses modellerini (STT, TTS) bildiren yerel uygulama; yalnız bu makine/özel ağ, boş = kapalı
    SPEECH_STATUS_URL: str = "http://127.0.0.1:8898/speech-models"
    # Kaynak kimlik isterse: token dosyası (her istekte okunur) ya da doğrudan değer; dosya önceliklidir
    SPEECH_STATUS_TOKEN_FILE: str = ""
    SPEECH_STATUS_TOKEN: str = ""
    LLAMA_SERVER_HOST: str = "127.0.0.1"
    LLAMA_SERVER_PORT_START: int = 9001  # 8081'de zaten çalışan bir llama-server olduğu için 9001'den başlıyoruz
    
    # Hardware Monitoring
    TELEMETRY_INTERVAL: int = 5  # seconds
    
    # Panele başka adresten erişebilecek siteler; panelin kendisi için gerekmez. start.sh --dev Vite'ı ekler
    CORS_ORIGINS: list[str] = []
    
    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
