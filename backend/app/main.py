from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
import asyncio
import os

from app.config import settings
from app.i18n import L, set_lang
from app import auth
from app.auth import AuthMiddleware
from app.api import models, runner, chat, websockets, hardware, gguf, arena, studio, farm, speech
from app.services.process_manager import process_manager
from app.services.studio_manager import studio_manager
from app.services import idle, gufo_models, manual, model_links, usage, user_settings
from app.services.hf_downloader import hf_downloader
from app.services.websocket_manager import connection_manager
from app.services.hardware_monitor import hardware_monitor # Bu dosyayı önceki projeden alacağız

@asynccontextmanager
async def lifespan(app: FastAPI):
    print(f"Starting {settings.APP_NAME} v{settings.APP_VERSION}")
    print(f"Models directory: {settings.MODELS_DIR}")
    
    # Callback for process manager to update clients via WebSocket
    async def process_update_callback(processes):
        await connection_manager.broadcast(
            "processes",
            {"type": "process_list", "data": [p.model_dump(exclude={'log_file'}) for p in processes]}
        )
    process_manager.register_callback(process_update_callback)

    # Panel yeniden başlasa da yaşayan systemd birimlerini geri bul
    units = await process_manager.adopt_units()
    if units:
        print(f"Recovered runner units: {', '.join(units)}")
    # Önceki oturumdan kalan llama-server süreçlerini devral (port çakışmasını önler)
    adopted = await process_manager.adopt_existing()
    if adopted:
        print(f"Devralınan süreçler: {', '.join(adopted)}")
    hf_downloader.load()  # önceki oturumun indirmeleri (yarım kalanlar duraklatılmış)
    studio_manager.clean_leftovers(settings.MODELS_DIR)
    # Boşta durdurma döngüsü (ayar 0 iken bir şey yapmaz) ve bilgisayar açılışında bir kez açılış seçimi
    tasks = [asyncio.create_task(model_links.loop()), asyncio.create_task(gufo_models.loop(farm.GUFO)), asyncio.create_task(idle.loop()), asyncio.create_task(usage.loop()), asyncio.create_task(hardware_monitor.loop()), asyncio.create_task(farm.acilis()), asyncio.create_task(manual.loop(farm.elle_tur))]

    yield

    for t in tasks:
        t.cancel()
    usage.save()
    
    # systemd birimindeki modeller kapanışta durdurulmaz; yalnızca açık Durdur ile durur.
    print("Shutting down... Terminating model processes that are not in their own systemd unit.")
    for p in list(process_manager.active_processes.values()):
        if not p.unit:
            await process_manager.unload_model(p.model_name)

app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan)

app.add_middleware(AuthMiddleware)  # en içte: CORS ve dil ara katmanı önce çalışır
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def lang_middleware(request: Request, call_next):
    set_lang(request.headers.get("x-lang") or user_settings.load()["language"])
    return await call_next(request)


# API Routers
app.include_router(models.router)
app.include_router(runner.router)
app.include_router(chat.router)
app.include_router(websockets.router)
app.include_router(hardware.router)
app.include_router(gguf.router)
app.include_router(arena.router)
app.include_router(studio.router)
app.include_router(farm.router)
app.include_router(speech.router)
app.include_router(usage.router)
app.include_router(auth.router)

@app.get("/api/health")
async def health():
    return {"app": settings.APP_NAME, "status": "online", "version": settings.APP_VERSION}


@app.get("/api/config")
async def config():
    """Çalışan yapılandırmayı arayüze bildirir (Ayarlar sayfası bunu okur).

    Değerler ortam değişkenleriyle (.env) ezilebilir; arayüzde sabit yol
    göstermek yerine tek kaynak burasıdır.
    """
    return {
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "models_dir": settings.MODELS_DIR,
        "llama_server_path": settings.LLAMA_SERVER_PATH,
        "llama_quantize_path": settings.LLAMA_QUANTIZE_PATH,
        "llama_bench_path": settings.LLAMA_BENCH_PATH,
        "llama_server_host": settings.LLAMA_SERVER_HOST,
        "server_port_start": settings.LLAMA_SERVER_PORT_START,
        "backend_port": settings.PORT,
        "telemetry_interval": settings.TELEMETRY_INTERVAL,
    }


def _preset_list() -> list:
    return [{"id": k, "name": L(*a)} for k, (a, _) in farm.PRESET_ADLARI.items() if k not in farm.TUMUNU_KAPAT]


@app.get("/api/settings")
async def get_settings():
    """Arayüzden değiştirilebilen ayarlar (gizli bilgi yok) ve başlangıç düzeni seçenekleri."""
    return {"values": user_settings.load(farm.PRESETS), "defaults": user_settings.DEFAULTS,
            "ranges": user_settings.RANGES, "presets": _preset_list()}


@app.put("/api/settings")
async def put_settings(changes=Body(...)):
    if isinstance(changes, dict):
        changes.pop("auto_restart", None)  # yalnızca karttan değişir; eski kalmış form onu ezmesin
        changes.pop("saved_modes", None)  # yalnızca Çiftlik'ten kaydedilir
        changes.pop("startup_cards", None)  # yalnızca karttan değişir
    values = user_settings.update(changes, farm.PRESETS)
    if "startup_preset" in changes:
        farm._hata_temizle()
    return {"values": values, "defaults": user_settings.DEFAULTS,
            "ranges": user_settings.RANGES, "presets": _preset_list()}


# --- Üretim derlemesi (frontend/dist) varsa tek porttan servis edilir ---
DIST_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist")
)

if os.path.isdir(DIST_DIR):
    assets_dir = os.path.join(DIST_DIR, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """SPA yönlendirmesi: bilinmeyen yollar index.html'e düşer."""
        if full_path.startswith(("api/", "ws/")):
            raise HTTPException(status_code=404, detail=L("Not found", "Bulunamadı"))
        candidate = os.path.realpath(os.path.join(DIST_DIR, full_path.replace("\x00", "")))
        # dist dışına çıkan yollar (../, %2f, mutlak yol) ve NUL baytı dosya okutamaz
        if full_path and "\x00" not in full_path and candidate.startswith(os.path.realpath(DIST_DIR) + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(DIST_DIR, "index.html"))
else:

    @app.get("/")
    async def root():
        return {"app": settings.APP_NAME, "status": "online"}
