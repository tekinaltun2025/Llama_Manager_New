# Architecture

How llama manager is put together, and why. Turkish version: [ARCHITECTURE.tr.md](ARCHITECTURE.tr.md).

## Shape of the system

```
browser ──┬─ HTTP  /api/*        ─┐
          ├─ SSE   /api/chat/    ─┤ FastAPI (port 8001) ── asyncio subprocess ── llama-server :9001
          └─ WS    /ws/*         ─┘        │                                     llama-server :9002
                                           └─ static: frontend/dist (the SPA)     llama-server :900N
```

One process, one port. `app/main.py` mounts the API routers and, if `frontend/dist` exists, serves it
at `/` with a catch-all that excludes `/api` and `/ws`. That is why production needs no second server
and no proxy config.

## Backend

| Module | Responsibility |
|---|---|
| `app/main.py` | App wiring, lifespan (start/stop telemetry), `/api/health`, `/api/config`, static SPA hosting |
| `app/config.py` | `Settings` (pydantic-settings, `.env`), `_resolve_llama_bin()` GPU-first binary discovery |
| `app/api/runner.py` | Load/unload/restart, command preview, logs, launch presets |
| `app/api/gguf.py` | Model list with header metadata, Hugging Face search, download jobs |
| `app/api/chat.py` | SSE proxy to `/v1/chat/completions` of the target model's port |
| `app/api/arena.py` | Parallel A/B run with token/s, latency, similarity |
| `app/api/studio.py` | `llama-quantize` / `llama-bench` jobs, device + method lists |
| `app/api/hardware.py` | One-shot telemetry snapshot |
| `app/api/websockets.py` | `/ws/processes`, `/ws/hardware`, `/ws/logs/{model}` |
| `app/services/process_manager.py` | The orchestrator: ports, command building, spawn, log ring buffer, adoption |
| `app/services/hardware_monitor.py` | psutil + AMD sysfs/hwmon + `rocm-smi`/`nvidia-smi` fallbacks; UMA vs VRAM |
| `app/services/gguf_metadata.py` | Reads the GGUF binary header (no llama.cpp call) |
| `app/services/usage.py` | Samples `/slots` and `/metrics` of open models; live speed and daily totals (`/api/usage`) |
| `app/services/studio_manager.py` | Job queue and subprocess handling for quantize/bench |
| `app/services/websocket_manager.py` | Per-channel connection sets, JSON broadcast |

### Process lifecycle

```
POST /api/runner/load {model, n_ctx, n_gpu_layers, ...}
      │
      ├─ resolve model path in MODELS_DIR
      ├─ pick a free port from LLAMA_SERVER_PORT_START (default 9001, scanned upward)
      ├─ build argv: llama-server -m <path> --host 127.0.0.1 --port <p> -c <n_ctx>
      │              -ngl <n_gpu_layers> -t <n_threads> -b <n_batch> ... [--jinja] [--flash-attn]
      ├─ asyncio.create_subprocess_exec(stdout=PIPE, stderr=STDOUT)
      ├─ reader task: every line → ring buffer (last ~2000) + broadcast on /ws/logs/{model}
      ├─ health task: poll http://127.0.0.1:<p>/health until 200 → status "running"
      └─ register in self.processes[model] = {pid, port, proc, params, started_at, status}
```

`unload` terminates the process group, awaits exit, and removes the registry entry with
`pop(name, None)` — the health task may have removed it first, and that race used to raise
`KeyError`.

**Flag drift between llama.cpp releases.** `--no-mmap` was replaced by `--load-mode none`.
`ProcessManager._server_help_text()` runs `llama-server --help` once (`lru_cache`) and the command
builder emits whichever variant the installed build advertises. This is why a fresh llama.cpp
checkout does not need code changes.

**Adoption.** On startup `adopt_existing()` walks the port range, reads `/proc/<pid>/cmdline` for
listening processes, and re-registers those that are `llama-server` instances with a model inside
`MODELS_DIR`. Restarting the backend (or `./start.sh`) therefore keeps loaded models alive.

### Chat path

`POST /api/chat/` takes OpenAI-shaped `messages` (a bare `prompt` still works), resolves the port of
the requested model, and opens a streaming POST to that model's `/v1/chat/completions` with
`stream: true`. Deltas are re-emitted as SSE frames:

```
data: {"type":"delta","content":"Ank"}
data: {"type":"reasoning","content":"The user asks…"}
data: {"type":"done","tokens":12,"tokens_per_s":31.4}
```

Reasoning models put their trace in `reasoning_content`; the frontend renders that in a separate
collapsible panel and only falls back to `content`. `think: false` sends
`chat_template_kwargs: {"enable_thinking": false}` — without it, short answers can be entirely
consumed by the thinking trace and `content` comes back empty.

### Compare mode

Both models must be running; `auto_load: true` loads a missing Runner model first. Then the same prompt is sent to each with
`chat_template_kwargs.enable_thinking = false` — it compares final answers, not thinking traces.
Metrics per side: `tokens_per_s`, `prompt_tokens_per_s`, `elapsed_ms`; cross-metrics: a token-level
similarity score and `speedup` with a `faster` field.

## Frontend

React 18 + Vite + Tailwind + Zustand. Routes: `/` (Home), `/farm`, `/hub` (Hugging Face),
`/runner` (incl. launch presets; `/studio` redirects here), `/playground` (`/arena` redirects here), `/quantize`, `/settings`.

| File | Role |
|---|---|
| `src/lib/api.js` | Thin fetch wrappers per resource; aliases (`loadModel`/`unloadModel`) keep page code stable |
| `src/hooks/useWebSocket.js` | Origin-relative WS URL (`ws:`/`wss:` + `location.host`), exponential backoff 1→15 s, clean close |
| `src/store/index.js` | Zustand store: active processes, hardware snapshot |
| `src/components/layout/Dashboard.jsx` | Sidebar, telemetry top bar (CPU/RAM/VRAM-or-UMA/GPU/temp), terminal drawer |
| `src/pages/Playground.jsx` | SSE reader, reasoning panel, per-request sampling, `think` toggle |
| `src/pages/RunnerControl.jsx` | Model cards, flag form, command preview, log view, preset CRUD against `/api/runner/presets` |
| `src/components/ComparePanel.jsx` | Playground's compare mode: two models, metric display |
| `src/pages/Studio.jsx` | Quantize/bench job launcher and live output |

All URLs are relative — the SPA works unchanged behind a reverse proxy or on another host, as long as
the backend serves it.

## Telemetry notes

`hardware_monitor` prefers psutil for CPU/RAM, then GPU data from, in order: AMD `gpu_busy_percent`
+ `hwmon` temperature, `rocm-smi --json`, `nvidia-smi --query-gpu`. On APUs there is no separate
VRAM: `mem_info_gtt_used/total` is reported and `gpu_backend` is `ROCm/UMA`, so the UI labels the chip
`UMA` instead of pretending a VRAM percentage.

Sampling runs in a lifespan task every `TELEMETRY_INTERVAL` seconds and broadcasts on `/ws/hardware`.

## Deliberate limits

- One `llama-server` per model: crash isolation and true A/B, at the cost of memory per model.
- Auth is one shared password (`AUTH_PASSWORD`) for other devices; this machine never needs it, and with
  no password set remote access is refused. There are no user accounts.
- Docker is not shipped: GPU pass-through plus host networking made the scaffolded files
  misleading, so they were removed rather than left half-working.
