# llama manager

**llama.cpp** için web stüdyosu ve süreç orkestratörü — her GGUF modelini kendi `llama-server`
sürecinde, kendi portunda çalıştırın; yan yana karşılaştırın, niceleyin (quantize) ve sohbet edin.

**English docs: [README.md](README.md)**

| Gelişmiş başlatma | Playground |
|---|---|
| ![Gelişmiş başlatma](docs/runner.png) | ![Playground](docs/playground.png) |

```
┌──────────────┐   HTTP/SSE/WS    ┌───────────────┐   başlat / durdur  ┌───────────────────┐
│ React + Vite │ ───────────────► │ FastAPI       │ ─────────────────► │ llama-server :9001 │
│  (SPA)       │ ◄─────────────── │ orkestratör   │ ◄───────────────── │ llama-server :9002 │
└──────────────┘  telemetri/log   └───────────────┘   OpenAI /v1      │ llama-server :900N │
                                                                       └───────────────────┘
```

## Neden

`llama.cpp` çok iyi ikililer ve süreç başına bir web arayüzü verir; vermediği şey **kontrol
katmanıdır**: hangi model yüklü, hangi portta, hangi bayraklarla, ne kadar hızlı ve makine bu sırada
ne yapıyor? **llama manager** tam olarak bu katmandır — tek sayfada bütün makine. Ollama yok,
çıkarım yeniden paketlenmiyor.

## Özellikler

| Bölüm | Ne sunar |
|---|---|
| **Ana sayfa** | CPU/GPU/RAM kutucukları, bellek çubuğu, yüklü modeller ve anlık ve en yüksek token/sn, hız ve günlük token grafikleri, API adresleri |
| **Gelişmiş başlatma** | Herhangi bir `.gguf` dosyasını tüm bayraklarla başlat/durdur/yeniden başlat (`n_ctx`, `n_gpu_layers`, `n_batch`, flash-attn, mlock, mmproj, LoRA…), başlatmadan önce komut önizlemesi, kayıtlı başlatma presetleri (uygula/kaydet/sil), her başlatmadan önce bellek tahmini (dosya boyutu ve bağlam) ve boş bellek denetimi. systemd varsa modeller ayrı `llama-runner-<port>` kullanıcı biriminde çalışır, panel yeniden başlasa da kapanmaz |
| **Çiftlik** | llama-swap modelleri, konuşma ve ComfyUI servisleri için başlat/durdur kartları; kapalı kartta bellek tahmini, boşta kapanmayan sohbet modellerinde isteğe bağlı "düşerse geri kaldır" seçeneği |
| **GGUF Hub** | Hugging Face'te arar, tek/parçalı GGUF indirir (ilerleme, duraklat, iptal). Önce boş disk alanına bakılır; indirme listesi panel yeniden başlasa da kalır, yarım kalanlar sürdürülebilir |
| **Playground** | Yüklü herhangi bir modelle (hazır Çiftlik/NPU modelleri dahil) akışlı sohbet (SSE), `reasoning_content` için açılır panel, istek başına örnekleme, düşünme aç/kapa. Karşılaştırma kipi aynı istemi iki modele paralel gönderir — token/s, istem token/s, süre, yanıt benzerliği, hız farkı ve kazanan |
| **Quantize & Bench** | `llama-quantize` ve `llama-bench` işleri arka planda, canlı çıktı, iptal, aygıt listesi. Var olan dosyanın üzerine yazılmaz, iptal edilen iş yarım dosya bırakmaz |
| **Telemetri** | WebSocket üzerinden CPU, RAM, GPU kullanımı/sıcaklığı ve VRAM (APU'da UMA/GTT) |
| **Canlı terminal** | `llama-server` çıktısı süreç bazında çekmecede akar |

## Gereksinimler

- Linux (Ubuntu, AMD APU / Vulkan üzerinde test edildi; ROCm ve CUDA derlemeleri de aynı şekilde çalışır)
- **GPU destekli llama.cpp derlemesi** — `llama-server`, `llama-quantize`, `llama-bench`.
  Dağıtım paketi (`/usr/bin/llama-server`) genelde **CPU-only**'dir: `--n-gpu-layers` sessizce
  yok sayılır ve 9B Q4 modelde ~30 token/s yerine ~5 token/s alırsınız.
- Python 3.10+ ve Node.js 18+
- GGUF model dosyaları (hiçbir şey otomatik indirilmez)

### llama.cpp'yi Vulkan ile derlemek

```bash
git clone https://github.com/ggml-org/llama.cpp ~/llama-cpp-src
cd ~/llama-cpp-src
cmake -B build-vulkan -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-vulkan -j$(nproc) --target llama-server llama-quantize llama-bench
```

`backend/app/config.py` ikilileri şu sırayla arar:
`~/llama-cpp-src/build-vulkan/bin` → `build-rocm/bin` → `build/bin` → `/usr/local/bin` → `PATH`.
`backend/.env` içinde `LLAMA_SERVER_PATH` / `LLAMA_QUANTIZE_PATH` / `LLAMA_BENCH_PATH` ile sabitleyin.

## Hızlı başlangıç

```bash
git clone https://github.com/<kullanici>/llama-manager.git
cd llama-manager

# modelleri buraya koyun (veya MODELS_DIR ayarlayın)
mkdir -p models && cp ~/Downloads/*.gguf models/

./start.sh
```

**http://127.0.0.1:8001** adresini açın — backend derlenmiş arayüzü aynı porttan servis eder;
ikinci sunucu ve CORS ayarı yok.

| Komut | Ne yapar |
|---|---|
| `./start.sh` | `dist/` yoksa/eskiyse arayüzü derler, her şeyi `:8001` üzerinden sunar |
| `./start.sh --dev` | Backend `:8001` + Vite geliştirme sunucusu `:5173` (HMR, `/api` ve `/ws` proxy'li) |
| `./start.sh --build` | Yalnızca arayüzü yeniden derler |
| `PORT=8080 ./start.sh` | Başka port kullanır |
| `Ctrl+C` | Backend'i kapatır. Kendi systemd biriminde çalışan modeller açık kalır; systemd yoksa başlattığı `llama-server` süreçleri de kapanır |

İlk çalıştırmada `backend/venv` oluşturulur ve `frontend/node_modules` kurulur.

### Elle çalıştırma

```bash
cd backend && python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8001
# yalnızca geliştirme için, başka bir kabukta:
cd frontend && npm install && npm run dev
```

Vite geliştirme sunucusu için `backend/.env` dosyasına
`CORS_ORIGINS=["http://localhost:5173","http://127.0.0.1:5173"]` da ekleyin (`./start.sh --dev` bunu kendisi yapar).

## Yapılandırma

`backend/.env.example` dosyasını `backend/.env` olarak kopyalayıp düzenleyin:

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `MODELS_DIR` | `<repo>/models` | `.gguf` dosyalarının yeri |
| `SPEECH_STATUS_URL` | `http://127.0.0.1:8898/speech-models` | Ses modellerini (STT/TTS) bildiren yerel uygulama; Çiftlik sayfasında salt okunur listelenir. Yalnız bu makine ya da özel ağ; boş bırakılırsa kapalı |
| `SPEECH_STATUS_TOKEN_FILE` | boş | O uygulamanın token dosyası (ör. `/path/to/control.token`); her istekte yeniden okunur, `Authorization: Bearer` olarak gönderilir |
| `SPEECH_STATUS_TOKEN` | boş | Token değerinin kendisi; dosya ayarlı değilse kullanılır |
| `LLAMA_SERVER_PATH` | otomatik | `llama-server` ikilisi |
| `LLAMA_QUANTIZE_PATH` | otomatik | `llama-quantize` ikilisi |
| `LLAMA_BENCH_PATH` | otomatik | `llama-bench` ikilisi |
| `LLAMA_SERVER_PORT_START` | `9001` | Model süreçlerine verilen ilk port |
| `PORT` | `8001` | Backend/arayüz portu |
| `TELEMETRY_INTERVAL` | `5` | Telemetri örnekleme aralığı (saniye) |
| `CORS_ORIGINS` | `[]` | API'yi çağırabilecek başka siteler (JSON listesi) |

Etkin değerler arayüze `GET /api/config` ile bildirilir (Ayarlar sayfası).

## Nasıl çalışır

Backend'deki `ProcessManager` yaşam döngüsünü yönetir: boş bir port bulur, istenen bayraklardan
`llama-server` komutunu kurar, `asyncio` ile başlatır, günlüğünü halka tampona (ring buffer) akıtır ve
WebSocket'ten yayınlar. Modeller dosya adıyla adreslenir; port bir ayrıntıdır ama her yerde
gösterilir — isterseniz `llama-server`'a doğrudan da istek atabilirsiniz.

Bayraklar sürümden sürüme değişir (`--no-mmap` yeni derlemelerde `--load-mode none` oldu). Yönetici
`llama-server --help` çıktısını bir kez okuyup önbelleğe alır ve sizin derlemenizin kabul ettiği
varyantı üretir.

Orkestratör yeniden başladığında `adopt_existing()` port aralığını tarar, her sürecin komut satırını
okur ve hâlâ çalışan sunucuları yeniden kaydeder — modeller backend yeniden yüklenirken ayakta kalır.

Modül haritası ve veri akışı için [ARCHITECTURE.tr.md](ARCHITECTURE.tr.md).

## API özeti

Tüm uçlar `/api` altındadır. Etkileşimli doküman: `http://127.0.0.1:8001/docs`.

| Yöntem | Yol | Amaç |
|---|---|---|
| `GET` | `/api/health`, `/api/config` | Sağlık, etkin yapılandırma |
| `GET` | `/api/gguf/models` | Yerel GGUF dosyaları (+ meta veri) |
| `GET`, `POST` | `/api/models/hidden`, `/hidden/restore` | Listeden kaldırılan modeller, birini yeniden gösterme |
| `POST` | `/api/gguf/hf/search` | Hugging Face'te GGUF deposu arar |
| `POST` | `/api/gguf/download` | İndirme kuyruğu (duraklat/iptal) |
| `GET` | `/api/usage` | Anlık ve en yüksek token/sn, son 10 dakikanın hızı, günlük token ve istek toplamları |
| `POST` | `/api/farm/{id}/auto-restart` | Sohbet modeli düşerse geri kaldırır (`{"on": true}`) |
| `POST` | `/api/runner/load` | Modeli başlatır |
| `POST` | `/api/runner/estimate` | Model ve bağlam için gereken bellek, boş bellekle karşılaştırmalı (GiB) |
| `POST` | `/api/runner/preview` | Komutu çalıştırmadan kurar |
| `POST` | `/api/runner/unload/{model}`, `/restart/{model}` | Durdur / yeniden başlat |
| `GET` | `/api/runner/active`, `/logs/{model}` | Çalışan süreçler, yakalanan günlük |
| `GET/POST/DELETE` | `/api/runner/presets…` | Başlatma presetleri |
| `POST` | `/api/chat/` | SSE sohbet (OpenAI biçimli mesajlar, `think` anahtarı) |
| `POST` | `/api/arena/compare` | Metriklerle paralel A/B karşılaştırma |
| `POST` | `/api/studio/quantize`, `/bench` | Quantize / benchmark işleri |
| `GET` | `/api/studio/jobs`, `/devices`, `/methods` | İş durumu, GPU aygıtları, quant yöntemleri |
| `GET` | `/api/hardware/metrics` | Tek seferlik telemetri |
| `WS` | `/ws/hardware`, `/ws/logs/{model}` | Telemetri akışı, süreç günlüğü |

## Gufo kartı

Çiftlik sayfasındaki kartın model listesi, diskteki modellerden
[Gufo](https://github.com/gufo-org/gufo)'nun açabildikleriyle kendiliğinden dolar (yerleşik modeller ve
`strix-halo` etiketli Loom paketleri). Seçim, tanım dosyasındaki `gufo` bölümünün `state_file` yoluna satır
başına bir argüman olarak yazılır; `deploy/gufo-serve.sh` Gufo'yu bu seçimle açar. İlk açılıştan önce karttan
bir model seçin. llama-swap ayarında:

```yaml
models:
  "Fast":
    proxy: "http://127.0.0.1:10010"
    checkEndpoint: /v1/models
    cmd: >
      /path/to/repo/deploy/gufo-serve.sh /path/to/bin/gufo /path/to/model.args
      --host 127.0.0.1 --port 10010 --served-model-name Fast
```

Ana modelle birlikte açık kalması için ikisini `swap: false, exclusive: true` olan tek gruba, ikinci modeli
kendi `exclusive: true` grubuna koyun.

Kartındaki geri kaldırma seçeneği açıksa (varsayılan kapalı) açık sohbet modeli düşünce kendiliğinden geri kalkar;
durdurulan ya da yerine başkası açılan model geri kalkmaz. Boşta kalınca kapanan (llama-swap'ta `ttl` verilmiş) modellerde
bu seçenek yoktur, çünkü boşta kapanma düşmeden ayırt edilemez. İsteklerin onun yanında başka sohbet modeli açmasını da
önlemek için, birlikte açık kalabilecek her model kümesine bir profil ekleyin. Ad, `only:` ve tanım sırasıyla
kart kimlikleridir; `pins` geri kalan her modeli **takma adlarıyla birlikte** engeller. Profili panel seçer:

```yaml
profiles:
  "only:none":
    pins: {"standart": ~, "qwen4": ~, "ana": ~, "Fast": ~, "Default": ~, "flash-next": ~, "derin": ~}
  "only:standart":
    pins: {"Fast": ~, "Default": ~, "flash-next": ~, "derin": ~}
  "only:Fast":
    pins: {"standart": ~, "qwen4": ~, "ana": ~, "flash-next": ~, "derin": ~}
  "only:standart+Fast":
    pins: {"flash-next": ~, "derin": ~}
  "only:flash-next":
    pins: {"standart": ~, "qwen4": ~, "ana": ~, "Fast": ~, "Default": ~}
```

Eski adları (`qwen4`, `Default`) gönderen istemciler, bu adlar llama-swap ayarında modelin `aliases` listesine
yazılırsa çalışmaya devam eder.

DeepSeek V4.1 Flash (`UD-IQ2_XXS`, 300 GB) belleğe sığmaz: Gufo uzmanları SSD'den, `gufo` bölümündeki
`stream_cache_gb` boyutunda bir önbellekten akıtır (alan yoksa model listelenmez). Önbellek + 24 GB bellek
ayır. Boş bellek `GUFO_MIN_FREE_GB` (12) altına inerse `deploy/gufo-serve.sh` Gufo'yu kapatır; çünkü ekran
kartı belleği servisin `MemoryMax` sınırına sayılmaz.
DeepSeek'in DSpark tahminci dosyası `gufo.dirs` içinde bulunursa kullanılır; 5 GB daha ayır.

## Notlar ve sınırlar

- **Düşünen modeller** (Qwen3.x, DeepSeek-R1 damıtmaları…): yanıt `content` yerine
  `reasoning_content` alanına düşer. Playground bunu açılır panelde gösterir; kısa yanıtlar için
  *Düşünme modu* kutusunu kaldırın (`enable_thinking` kapanır) veya `n_predict` değerini artırın —
  düşünme de bu bütçeden yer.
- **APU'lar**: ayrı VRAM yoktur; bellek GTT'den gelir. Telemetri VRAM yüzdesi yerine `UMA` ve GTT
  kullanımını gösterir.
- **Model başına tek süreç** bilinçli bir tercihtir: çökmeleri izole eder, iki niceleme seviyesini
  aynı anda karşılaştırmanızı sağlar. Bedeli, her modelin kendi belleğini istemesidir — üçüncü modeli
  yüklemeden önce telemetri panelini izleyin.
- **Docker** henüz desteklenmiyor; GPU geçişi + host ağı gerektirdiği için iskelet dosyalar
  yanıltıcıydı ve kaldırıldı.

## Lisans

MIT — bkz. [LICENSE](LICENSE).
