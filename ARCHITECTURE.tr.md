# Mimari

llama manager'ın nasıl kurulduğu ve neden böyle kurulduğu. English: [ARCHITECTURE.md](ARCHITECTURE.md).

## Sistemin şekli

```
tarayıcı ─┬─ HTTP  /api/*        ─┐
          ├─ SSE   /api/chat/    ─┤ FastAPI (port 8001) ── asyncio subprocess ── llama-server :9001
          └─ WS    /ws/*         ─┘        │                                     llama-server :9002
                                           └─ statik: frontend/dist (SPA)        llama-server :900N
```

Tek süreç, tek port. `app/main.py` API yönlendiricilerini bağlar; `frontend/dist` varsa `/` altında
servis eder ve `/api` ile `/ws` dışındaki tüm yolları SPA'ya düşürür. Üretimde ikinci sunucu, proxy
veya CORS ayarı gerekmez.

## Backend

| Modül | Sorumluluk |
|---|---|
| `app/main.py` | Uygulama kurulumu, lifespan (telemetri başlat/durdur), `/api/health`, `/api/config`, statik SPA |
| `app/config.py` | `Settings` (pydantic-settings, `.env`), `_resolve_llama_bin()` — GPU'lu ikiliyi önceleyen keşif |
| `app/api/runner.py` | Yükle/kaldır/yeniden başlat, komut önizleme, günlükler, başlatma presetleri |
| `app/api/gguf.py` | Başlık bilgileriyle model listesi, Hugging Face arama, indirme işleri |
| `app/api/chat.py` | Hedef modelin portundaki `/v1/chat/completions` ucuna SSE proxy |
| `app/api/arena.py` | Paralel A/B; token/s, gecikme, benzerlik |
| `app/api/studio.py` | `llama-quantize` / `llama-bench` işleri, aygıt ve yöntem listeleri |
| `app/api/hardware.py` | Tek seferlik telemetri anlık görüntüsü |
| `app/api/websockets.py` | `/ws/processes`, `/ws/hardware`, `/ws/logs/{model}` |
| `app/services/process_manager.py` | Orkestratör: portlar, komut kurma, süreç başlatma, günlük halka tamponu, devralma |
| `app/services/hardware_monitor.py` | psutil + AMD sysfs/hwmon + `rocm-smi`/`nvidia-smi` yedekleri; UMA / VRAM ayrımı |
| `app/services/gguf_metadata.py` | GGUF ikili başlığını doğrudan okur (llama.cpp çağırmaz) |
| `app/services/usage.py` | Açık modellerin `/slots` ve `/metrics` uçlarını örnekler; anlık hız ve günlük toplamlar (`/api/usage`) |
| `app/services/studio_manager.py` | Quantize/bench için iş kuyruğu ve alt süreç yönetimi |
| `app/services/websocket_manager.py` | Kanal başına bağlantı kümeleri, JSON yayını |

### Süreç yaşam döngüsü

```
POST /api/runner/load {model, n_ctx, n_gpu_layers, ...}
      │
      ├─ model yolunu MODELS_DIR içinde çözer
      ├─ LLAMA_SERVER_PORT_START'tan (9001) yukarı tarayarak boş port bulur
      ├─ argv kurar: llama-server -m <yol> --host 127.0.0.1 --port <p> -c <n_ctx>
      │              -ngl <n_gpu_layers> -t <n_threads> -b <n_batch> ... [--jinja] [--flash-attn]
      ├─ asyncio.create_subprocess_exec(stdout=PIPE, stderr=STDOUT)
      ├─ okuyucu görev: her satır → halka tampon (son ~2000) + /ws/logs/{model} yayını
      ├─ sağlık görevi: http://127.0.0.1:<p>/health 200 olana kadar yoklar → durum "running"
      └─ kayıt: self.processes[model] = {pid, port, proc, params, started_at, status}
```

`unload` süreç grubunu sonlandırır, çıkışı bekler ve kaydı `pop(name, None)` ile siler — sağlık görevi
kaydı daha önce silmiş olabilir; bu yarış eskiden `KeyError` üretiyordu.

**llama.cpp sürümleri arasında bayrak kayması.** `--no-mmap` yerini `--load-mode none`'a bıraktı.
`ProcessManager._server_help_text()` bir kez `llama-server --help` çalıştırır (`lru_cache`) ve komut
kurucu, kurulu derlemenin duyurduğu varyantı üretir. Yeni bir llama.cpp sürümü kod değişikliği
gerektirmez.

**Devralma.** Açılışta `adopt_existing()` port aralığını tarar, dinleyen süreçlerin
`/proc/<pid>/cmdline` içeriğini okur ve `MODELS_DIR` içindeki bir modelle çalışan `llama-server`
örneklerini yeniden kaydeder. Böylece backend (veya `./start.sh`) yeniden başlarken yüklü modeller
ayakta kalır.

### Sohbet yolu

`POST /api/chat/` OpenAI biçimli `messages` alır (yalın `prompt` da çalışır), istenen modelin portunu
bulur ve o modelin `/v1/chat/completions` ucuna `stream: true` ile akışlı istek açar. Deltalar SSE
çerçeveleri olarak yeniden yayınlanır:

```
data: {"type":"delta","content":"Ank"}
data: {"type":"reasoning","content":"Kullanıcı soruyor…"}
data: {"type":"done","tokens":12,"tokens_per_s":31.4}
```

Düşünen modeller izlerini `reasoning_content` alanına koyar; arayüz bunu ayrı açılır panelde gösterir
ve yalnızca gerekirse `content`'e düşer. `think: false`,
`chat_template_kwargs: {"enable_thinking": false}` gönderir — bu olmadan kısa yanıtlar tamamen düşünme
izine gidebilir ve `content` boş döner.

### Karşılaştırma kipi

İki model de çalışıyor olmalı; `auto_load: true` eksik Runner modelini önce yükler. Aynı istem her birine
`chat_template_kwargs.enable_thinking = false` ile gönderilir — nihai yanıtları karşılaştırır,
düşünme izlerini değil. Taraf başına `tokens_per_s`, `prompt_tokens_per_s`, `elapsed_ms`; çapraz
olarak token düzeyinde benzerlik ve `faster` alanıyla `speedup` üretilir.

## Frontend

React 18 + Vite + Tailwind + Zustand. Yollar: `/` (Ana sayfa), `/farm` (Çiftlik), `/hub` (Hugging Face),
`/runner` (başlatma presetleri dahil; `/studio` buraya yönlenir), `/playground` (`/arena` buraya yönlenir), `/quantize`,
`/settings`.

| Dosya | Görev |
|---|---|
| `src/lib/api.js` | Kaynak başına ince fetch sarmalayıcıları; takma adlar (`loadModel`/`unloadModel`) sayfa kodunu sabit tutar |
| `src/hooks/useWebSocket.js` | Origin'e göre WS adresi (`ws:`/`wss:` + `location.host`), 1→15 s üstel geri çekilme, temiz kapanış |
| `src/store/index.js` | Zustand: aktif süreçler, donanım anlık görüntüsü |
| `src/components/layout/Dashboard.jsx` | Kenar çubuğu, telemetri üst barı (CPU/RAM/VRAM veya UMA/GPU/sıcaklık), terminal çekmecesi |
| `src/pages/Playground.jsx` | SSE okuyucu, reasoning paneli, istek başına örnekleme, `think` anahtarı |
| `src/pages/RunnerControl.jsx` | Model kartları, bayrak formu, komut önizleme, günlük görünümü, `/api/runner/presets` üzerinde preset CRUD |
| `src/components/ComparePanel.jsx` | Playground'ın karşılaştırma kipi: iki model, metrik gösterimi |
| `src/pages/Studio.jsx` | Quantize/bench iş başlatıcı ve canlı çıktı |

Tüm adresler görelidir — backend servis ettiği sürece SPA ters proxy arkasında veya başka bir
makinede değişmeden çalışır.

## Telemetri notları

`hardware_monitor` CPU/RAM için psutil'i, GPU için sırasıyla AMD `gpu_busy_percent` + `hwmon`
sıcaklığı, `rocm-smi --json`, `nvidia-smi --query-gpu` kaynaklarını kullanır. APU'larda ayrı VRAM
yoktur: `mem_info_gtt_used/total` bildirilir ve `gpu_backend` `ROCm/UMA` olur; arayüz de VRAM yüzdesi
uydurmak yerine çipi `UMA` olarak etiketler.

Örnekleme, lifespan görevi içinde `TELEMETRY_INTERVAL` saniyede bir çalışır ve `/ws/hardware` üzerinden
yayınlanır.

## Bilinçli sınırlar

- Model başına bir `llama-server`: çökme izolasyonu ve gerçek A/B, bedeli model başına bellek.
- Kimlik doğrulama, öteki aygıtlar için tek ortak paroladır (`AUTH_PASSWORD`); bu makine parola istemez,
  parola boşsa uzaktan erişim reddedilir. Kullanıcı hesabı yoktur.
- Docker gönderilmiyor: GPU geçişi ve host ağı iskelet dosyaları yanıltıcı yapıyordu; yarım
  çalışan dosya bırakmak yerine kaldırıldı.
