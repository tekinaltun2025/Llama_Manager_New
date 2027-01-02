# llama manager

A web studio and process orchestrator for **llama.cpp** — run, compare, quantize and chat with
GGUF models, each in its own `llama-server` process on its own port.

**Türkçe doküman: [README.tr.md](README.tr.md)**

**Version 2.0.2** — see [CHANGELOG.md](CHANGELOG.md).

| Farm (one-click model farm) | Advanced start |
|---|---|
| ![Farm](docs/farm.jpg) | ![Advanced start](docs/runner-control.jpg) |

| GGUF Hub | Playground |
|---|---|
| ![GGUF Hub](docs/hub.jpg) | ![Playground](docs/playground.png) |

| Advanced start (launch flags) |
|---|
| ![Advanced start flags](docs/runner.png) |

```
┌──────────────┐   HTTP/SSE/WS    ┌───────────────┐   spawn / kill   ┌──────────────────┐
│ React + Vite │ ───────────────► │ FastAPI       │ ───────────────► │ llama-server :9001│
│  (SPA)       │ ◄─────────────── │ orchestrator  │ ◄─────────────── │ llama-server :9002│
└──────────────┘  telemetry/logs  └───────────────┘   OpenAI /v1     │ llama-server :900N│
                                                                      └──────────────────┘
```

## Why

`llama.cpp` ships excellent binaries and a bare web UI per process. What it does not ship is a
control plane: which models are loaded, on which port, with which flags, how fast they run side by
side, and what the machine is doing while they run. **llama manager** is that control plane — one
page for the whole box, no Ollama, no re-packaging of inference.

## Features

| Area | What you get |
|---|---|
| **Languages** | English (default) and Turkish; `EN \| TR` switch in the top bar, remembered per browser. The API follows the `X-Lang` header |
| **Home** | Memory, GPU and CPU at the top in one of three layouts (three gauges, large memory, last 5 minutes; Settings > Design), loaded models with live and peak tokens/s, speed and daily token charts, API addresses |
| **Farm** | One page for a whole local "model farm": start/stop cards for llama-swap models, speech (STT/TTS) and ComfyUI services, a per-card model picker, a stacked memory bar showing what holds the RAM, a free-memory check before every start (the estimate is shown on closed cards), an optional "restart if it drops" switch per chat model that has no idle timeout, and one-click layouts (daily, deep review, media, stop all); Save stores the models that are open now in a layout and Start brings the same set back. Models started in Advanced start show up on their card and can be stopped from there |
| **Advanced start** | Start/stop/restart any `.gguf` with full flag control (`n_ctx`, `n_gpu_layers`, `n_batch`, flash-attn, mlock, mmproj, LoRA…), command preview before launch, saved launch presets (apply/save/delete), a memory estimate (file size and context) and a free-memory check before every start. With systemd, models run as separate `llama-runner-<port>` user units and survive a panel restart |
| **GGUF Hub** | See the most-downloaded GGUF repos on Hugging Face or search by name (with direct links), download single or sharded GGUF with progress/pause/cancel. Free disk space is checked first; the download list survives a panel restart and unfinished ones can be resumed. With vLLM installed, Safetensors, AWQ and GPTQ repositories can be downloaded whole and opened from the Farm page |
| **Playground** | Streaming chat (SSE) against any loaded model, including ready Farm/NPU/vLLM models, reasoning (`reasoning_content`) in a collapsible panel, per-request sampling, thinking on/off. Compare mode sends the same prompt to two models in parallel — tokens/s, prompt tokens/s, elapsed time, answer similarity, speedup winner |
| **Quantize & Bench** | `llama-quantize` jobs and `llama-bench` runs as background jobs with live output, cancel, device list. An existing file is never overwritten and a cancelled job leaves no partial file |
| **Telemetry** | CPU, RAM, GPU util/temperature and VRAM (or UMA/GTT on APUs) over WebSocket |
| **Live terminal** | `llama-server` stdout/stderr streamed into a drawer, per process |

## Requirements

- Linux (tested on Ubuntu, AMD APU / Vulkan; ROCm and CUDA builds work the same way)
- **llama.cpp built with a GPU backend** — `llama-server`, `llama-quantize`, `llama-bench`.
  A distro package (`/usr/bin/llama-server`) is usually **CPU-only**: `--n-gpu-layers` is silently
  ignored and you get ~5 tok/s instead of ~30 on a 9B Q4 model.
- Python 3.10+ and Node.js 18+
- GGUF model files (nothing is downloaded automatically)

### Building llama.cpp with Vulkan

```bash
git clone https://github.com/ggml-org/llama.cpp ~/llama-cpp-src
cd ~/llama-cpp-src
cmake -B build-vulkan -DGGML_VULKAN=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build-vulkan -j$(nproc) --target llama-server llama-quantize llama-bench
```

`backend/app/config.py` looks for the binaries in this order:
`~/llama-cpp-src/build-vulkan/bin` → `build-rocm/bin` → `build/bin` → `/usr/local/bin` → `PATH`.
Override with `LLAMA_SERVER_PATH` / `LLAMA_QUANTIZE_PATH` / `LLAMA_BENCH_PATH` in `backend/.env`.

## Quick start

```bash
git clone https://github.com/tekinaltun2025/Llama_Manager_New.git
cd Llama_Manager_New

# put your models here (or set MODELS_DIR)
mkdir -p models && cp ~/Downloads/*.gguf models/

./start.sh
```

Open **http://127.0.0.1:8001** — the backend serves the built UI on the same port, so there is no
second server and no CORS to configure.

| Command | What it does |
|---|---|
| `./start.sh` | Build the UI if `dist/` is missing or stale, then serve everything on `:8001` |
| `./start.sh --dev` | Backend on `:8001` + Vite dev server on `:5173` (HMR, proxied `/api` and `/ws`) |
| `./start.sh --build` | Only rebuild the frontend |
| `PORT=8080 ./start.sh` | Use another port |
| `Ctrl+C` | Stops the backend. Models in their own systemd unit keep running; without systemd every `llama-server` it started stops too |

The script creates `backend/venv` and installs `frontend/node_modules` on first run.

### Manual run

```bash
cd backend && python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8001
# in another shell, only for development:
cd frontend && npm install && npm run dev
```

For the Vite dev server also set `CORS_ORIGINS=["http://localhost:5173","http://127.0.0.1:5173"]` in
`backend/.env` (`./start.sh --dev` does this for you).

## Configuration

Copy `backend/.env.example` to `backend/.env` and edit:

| Variable | Default | Meaning |
|---|---|---|
| `MODELS_DIR` | `<repo>/models` | Where `.gguf` files live |
| `EXTRA_API_ADDRESSES` | empty | Extra rows for the API list in Settings: `model\|name\|url`, separated by `;` |
| `SPEECH_STATUS_URL` | `http://127.0.0.1:8898/speech-models` | Local app that reports its speech models (STT/TTS), listed read only on the Farm page. This machine or private network only; empty turns it off |
| `SPEECH_STATUS_TOKEN_FILE` | empty | File holding the token for that app (e.g. `/path/to/control.token`), re-read on every request and sent as `Authorization: Bearer` |
| `SPEECH_STATUS_TOKEN` | empty | The token itself, used when no file is set |
| `MODEL_SOURCE_DIRS` | `~/.lmstudio/models` | Folders (`:`-separated) scanned every 30 s; new models are linked into `MODELS_DIR`. Empty turns it off. More folders (also on external disks) can be added on the Farm page under **Model folders**; subfolders are scanned, and models that are deleted or unplugged leave the lists by themselves |
| `LLAMA_SERVER_PATH` | auto-detected | `llama-server` binary |
| `LLAMA_QUANTIZE_PATH` | auto-detected | `llama-quantize` binary |
| `LLAMA_BENCH_PATH` | auto-detected | `llama-bench` binary |
| `LLAMA_SERVER_PORT_START` | `9001` | First port handed to a model process |
| `PORT` | `8001` | Backend/UI port |
| `TELEMETRY_INTERVAL` | `5` | Telemetry sampling, seconds |
| `CORS_ORIGINS` | `[]` | Other sites allowed to call the API (JSON list) |

Current values are surfaced to the UI at `GET /api/config` (see the Settings page).

## How it works

`ProcessManager` (backend) owns the lifecycle: it allocates a free port, builds the `llama-server`
command from the requested flags, spawns it with `asyncio`, tails its log into a ring buffer and
exposes it over WebSocket. Models are addressed by filename; the port is an implementation detail
but is shown everywhere so you can hit `llama-server` directly if you want.

Flags differ between llama.cpp releases (`--no-mmap` became `--load-mode none` in newer builds).
The manager reads `llama-server --help` once, caches it, and emits the variant your build accepts.

When the orchestrator restarts, `adopt_existing()` scans the port range, reads each process's
command line and re-registers still-running servers — models survive a backend reload.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the module map and data flow.

## API at a glance

All endpoints are under `/api`. Interactive docs: `http://127.0.0.1:8001/docs`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health`, `/api/config` | Liveness, effective configuration |
| `GET` | `/api/gguf/models` | Local GGUF files (+ metadata) |
| `GET`, `POST` | `/api/models/hidden`, `/hidden/restore` | Models removed from the list, and showing one again |
| `POST` | `/api/gguf/hf/search` | Search Hugging Face for GGUF repos |
| `POST` | `/api/gguf/download` | Queue a download (pause/cancel available) |
| `GET` | `/api/usage` | Live and peak tokens/s, 10-minute speed series, daily token and request totals |
| `GET` | `/api/farm/status` | Farm cards, running models, memory slices |
| `POST` | `/api/farm/{id}/start`, `/stop`, `/model` | Start / stop a card, pick its model |
| `POST` | `/api/farm/{id}/auto-restart` | Bring a chat model back if it drops (`{"on": true}`) |
| `POST` | `/api/farm/preset/{name}` | Apply a one-click layout (its saved set, if there is one) |
| `POST` | `/api/farm/preset/{name}/save` | Save the models that are open now as this layout |
| `POST` | `/api/runner/load` | Start a model |
| `POST` | `/api/runner/estimate` | Memory needed for a model and context, against free memory (GiB) |
| `POST` | `/api/runner/preview` | Build the command without running it |
| `POST` | `/api/runner/unload/{model}`, `/restart/{model}` | Stop / restart |
| `GET` | `/api/runner/active`, `/logs/{model}` | Running processes, captured log |
| `GET/POST/DELETE` | `/api/runner/presets…` | Launch presets |
| `POST` | `/api/chat/` | SSE chat (OpenAI-shaped messages, `think` toggle) |
| `POST` | `/api/arena/compare` | Parallel A/B comparison with metrics |
| `POST` | `/api/studio/quantize`, `/bench` | Quantize / benchmark jobs |
| `GET` | `/api/studio/jobs`, `/devices`, `/methods` | Job state, GPU devices, quant methods |
| `GET` | `/api/hardware/metrics` | One-shot telemetry snapshot |
| `WS` | `/ws/hardware`, `/ws/logs/{model}` | Telemetry stream, process log stream |

## Farm page setup

The Farm page is optional and drives things that live outside this repo:

- **[llama-swap](https://github.com/mostlygeek/llama-swap)** on `127.0.0.1:8080`, with its config at
  `~/Documents/Model_Farm/config.yaml` (model cards are the entries of that file).
- **systemd user services** for speech and media (`farm-stt`, `farm-tts`, ComfyUI…).

Card definitions (paths, service names, ports, layouts) ship as `backend/app/farm_defaults.json`; to
adjust them for your machine, point the `FARM_DEFINITIONS_FILE` setting at your own copy. Without llama-swap the rest of the app works as before and the Farm cards stay "off".

### Gufo card

The card's model list is filled by itself with the models on disk that
[Gufo](https://github.com/gufo-org/gufo) can open (built-in ones and `strix-halo` Loom packages). The
choice is written to the `state_file` of the `gufo` section in the definitions, one argument per line,
and `deploy/gufo-serve.sh` starts Gufo with it. Pick a model on the card before the first start. In the
llama-swap config:

```yaml
models:
  "Fast":
    proxy: "http://127.0.0.1:10010"
    checkEndpoint: /v1/models
    cmd: >
      /path/to/repo/deploy/gufo-serve.sh /path/to/bin/gufo /path/to/model.args
      --host 127.0.0.1 --port 10010 --served-model-name Fast
```

To run it next to the main model, put both in one group with `swap: false, exclusive: true`, and the
second model in its own `exclusive: true` group.

With the restart switch on its card (off by default), an open chat model comes back by itself if it goes down;
stopping it or opening another model instead does not bring it back. Models with an idle timeout (`ttl` in llama-swap) have
no switch, since an idle unload looks the same as a drop. To also keep requests from starting another chat
model beside it, add one profile per set of models that may be open. The name is `only:` plus the card ids in
definition order, and the pins block every other model, **aliases included**. The panel picks the profile:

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

Clients that still send the old names (`qwen4`, `Default`) keep working if those names are listed under `aliases` of
the model in the llama-swap config.

DeepSeek V4.1 Flash (`UD-IQ2_XXS`, 300 GB) is larger than memory: Gufo streams its experts from the SSD
through a cache of `stream_cache_gb` (in the `gufo` section; without it the model is not listed). Plan for the
cache plus 24 GB. `deploy/gufo-serve.sh` stops Gufo when free memory falls below `GUFO_MIN_FREE_GB` (12),
because GPU memory is not covered by a service's `MemoryMax`.
The DeepSeek DSpark drafter file is used when it is found in `gufo.dirs`; plan for 5 GB more.

## Versioning

Every change bumps the version (`backend/app/config.py`, `frontend/package.json`), gets an entry in
[CHANGELOG.md](CHANGELOG.md) and a `vX.Y.Z` git tag.

## Notes and limits

- **Reasoning models** (Qwen3.x, DeepSeek-R1 distills…): the answer lands in `reasoning_content`,
  not `content`. Playground shows it in a collapsible block; uncheck *Düşünme modu* to disable
  `enable_thinking` for short answers, or raise `n_predict` — thinking counts toward it.
- **APUs**: there is no dedicated VRAM; memory comes from GTT. Telemetry reports `UMA` and GTT usage
  instead of a VRAM percentage.
- **One process per model** is deliberate: it isolates crashes and lets you A/B two
  quantizations at the same time. It also means each model costs its own memory — watch the
  telemetry panel before loading a third.
- **Docker** is not supported yet; GPU pass-through + host networking made the scaffolded files
  misleading, so they were removed.

## License

MIT — see [LICENSE](LICENSE).
