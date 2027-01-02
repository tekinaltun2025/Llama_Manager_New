# Changelog

Every change bumps the version and gets a `vX.Y.Z` tag.

## 2.0.2 — 2027-01-02

### Added
- Farm: a read-only "Speech models" section. It lists the speech models (STT, TTS and helpers) of another local app and shows each one as On or Off, with its role (main, backup, helper) and where it runs (GPU, CPU, cloud). When that app is closed, the last known list stays, all Off.
- New settings: `SPEECH_STATUS_URL` (empty turns the section off), and `SPEECH_STATUS_TOKEN_FILE` or `SPEECH_STATUS_TOKEN` when the other app asks for a token. Only this computer or a private network address is contacted, and the token is never shown or stored by the panel.

## 2.0.1 — 2026-12-31

### Added
- Farm: "Run at startup" on every mode (Daily, Deep dive, Media) and on every model card, NPU and Safetensors included. If a mode is ticked, only that mode starts; otherwise the ticked models start one after another. Only one mode can be ticked, and models that cannot stay open together untick each other.
- If something could not be started, the reason is shown on the Farm page.

### Changed
- Startup now runs once per computer start, not each time the panel restarts. It waits for the model service and for model files on a disk that is connected later (up to 10 minutes).
- Whatever you start, stop or untick while startup is still working wins over it.
- "Turn all off" can no longer be chosen as the startup preset.

### Fixed
- The startup preset was skipped after a computer start, because the panel came up before the model service.
- Saving the Settings page sends only what you changed, so an old tab no longer overwrites a choice made on the Farm page.

## 2.0.0 — 2026-12-31
The app is mature enough to leave the 1.0.x numbering; nothing breaks when updating from 1.0.48.
### Added
- Home page: memory, GPU and CPU usage are shown together at the top. Three layouts to choose from in Settings > Design: Three gauges, Large memory (default) and Last 5 minutes. Each layout has its own shapes in all four designs.
- `GET /api/hardware/history`: CPU, GPU and RAM use of the last 5 minutes, one sample every 5 seconds, kept in memory only.
### Changed
- Home page: the separate CPU/GPU/temperature/RAM tiles and the memory bar are replaced by this section.

## 1.0.48 — 2026-12-30
### Added
- `FLM_CORS_ORIGINS` setting: lets the NPU model answer requests that come through a proxy, such as a Tailscale gateway. Applies the next time the NPU model starts.

## 1.0.47 — 2026-12-29
### Fixed
- Memory check: the speed-up (MTP) part of a model file is no longer counted when the engine does not load it. GLM 5.3 Flash now needs about 99 GB instead of 107 GB.

## 1.0.46 — 2026-12-29
### Added
- Fast card: models that need a Gufo extension module (Swift 1.5, Qwen3.8 Flash-Next Coder, MiMo V2.6 Flash) are listed once that extension is installed in Gufo.
### Fixed
- Fast card: Qwen3.8 Flash-Next is no longer treated as too big. The part of its file that Gufo reads from disk is not counted as memory.

## 1.0.45 — 2026-12-29
### Added
- GGUF Hub: Safetensors, AWQ and GPTQ models can be downloaded (the whole repository, into its own folder) when vLLM is installed.
- Farm page: new "Safetensors model" card that opens those models with vLLM on the graphics card. Daily, Deep dive and Media mode save and restore it too.

## 1.0.44 — 2026-12-29
### Added
- Model lists on the Farm, Advanced start, Quantize & Bench and Settings pages show where each model is stored: 💻 this computer, 🔌 external disk.
### Changed
- Farm page: the NPU card is now right below the second model.

## 1.0.43 — 2026-12-29
### Added
- Farm page: Daily, Deep dive and Media mode now have Save and Start buttons. Save stores the models that are open now, with the model file selected on each card. Start brings the same set back and closes the cards that are not in it. If a file is missing or the set does not fit in memory, nothing is changed. A mode with no save works as before.

## 1.0.42 — 2026-12-29
### Added
- GGUF Hub: a model type picker (Safetensors, AWQ, GPTQ, EXL2, EXL3, ONNX, MLX and more). Types this machine cannot run are marked as unsupported hardware or unsupported software, with the reason, and cannot be downloaded.

## 1.0.41 — 2026-12-28
### Changed
- The "Deep model" card on the Farm page is now called "Second model". Its id (`flash-next`) and alias (`derin`) are unchanged.

## 1.0.40 — 2026-12-28
### Changed
- The Fast (Gufo) model list now scans the model folders added on the Farm page directly, so a model there is listed with its draft (speed-up) file, and Loom packages in those folders are found. Large folders are scanned less often; a folder that is gone (unplugged disk) is skipped without an error.
- A model deleted from the panel is no longer offered in the Fast list.

### Fixed
- A special file (such as a FIFO) named `*.gguf` no longer blocks the Fast list scan.

## 1.0.39 — 2026-12-28
### Changed
- Farm card ids renamed: `qwen4` is now `standart` and `Default` is now `Fast`. Rename the models in your llama-swap config (models, groups, `only:` profiles and their pins) and keep the old names under `aliases`, so clients that still send them keep working.
- The built-in definitions point to Gufo 0.45.0.

## 1.0.38 — 2026-12-28
### Added
- Model folders on the Farm page: browse to a folder (also on an external disk) and its models, including those in subfolders, are added to the model lists.

### Changed
- Models that are deleted or whose disk is unplugged now leave the lists by themselves, and come back when the files are back.

## 1.0.37 — 2026-12-28
### Added
- GGUF Hub loads more results as you scroll down, up to 100 models.

## 1.0.36 — 2026-12-28
### Added
- GGUF Hub tag chips show an icon for the kind of tag (format, engine, task, variant ...).

## 1.0.35 — 2026-12-28
### Changed
- GGUF Hub publisher logos are 50% larger (54 px).

## 1.0.34 — 2026-12-28
### Added
- GGUF Hub cards show the publisher logo of each model, fetched automatically from Hugging Face.

## 1.0.33 — 2026-12-28
### Fixed
- The memory estimate no longer adds more than 8 GiB on top of large model files, so big models that fit are not blocked.
- The "not enough memory" message now shows the safety margin.

## 1.0.32 — 2026-12-28
### Changed
- Daylight is now the default design. A design already picked in this browser is kept.

## 1.0.31 — 2026-12-28
### Added
- Three new designs, selectable in Settings > Design: Daylight (light, top navigation), Control room (graphite and amber, icon rail) and Glass (blue glass panels). Classic stays the default; the choice is remembered per browser.

### Fixed
- Settings no longer scrolls sideways on phones.

## 1.0.30 — 2026-12-27

### Added
- Farm: per-model "bring back if it drops" switch (off by default; models no longer come back unless it is on).
- Playground: saved chat history, copy reply, "compare two models" mode (replaces the Arena page).
- Memory estimate before start; disk space check before downloads; download list survives a restart.
- Settings: show deleted (hidden) models again.

### Fixed
- Quantize no longer overwrites existing files; models in use are not deleted when llama-swap state is unknown.
- Two quick starts can no longer both pass the memory check; context size is part of the estimate.
- Confirmations before actions that delete partial downloads or stop models.
- Chat errors are shown; several smaller crashes and status glitches.

### Changed
- "Runner Control" is now "Advanced start"; CORS is off by default.

### Removed
- Unused dependencies, Docker/nginx leftovers and dead code.

## 1.0.29 — 2026-12-27

### Fixed
- A model only gets its own mmproj (vision) file; downloaded mmproj files are saved with the model name in front.

### Changed
- The memory warning now appears above 90% (was 85%).

## 1.0.28 — 2026-12-27

### Changed
- GGUF Hub: compact layout with a result card grid, a file drawer per repository and a sticky download strip.
- Downloads are saved directly in the models folder.

### Fixed
- Pause and cancel really stop a download; resume continues the partial file.
- Split models download all parts; a partly downloaded model stays hidden.
- Progress, speed and time left are shown. Finished and failed rows can be removed.
- A broken server response can no longer make a download retry forever.

## 1.0.27 — 2026-12-27

### Changed
- GGUF Hub: the search box is white with black text. The local model list is removed from this page; the download queue
  (active and finished downloads) stays, and Refresh reloads it.

## 1.0.26 — 2026-12-27

### Added
- Home: "Avg tokens/s (1 min)" per model, the average of the last 60 seconds (Turkish: "Ortalama token/sn (1 dk)").

## 1.0.25 — 2026-12-25

### Added
- A model you open by hand comes back by itself if it goes down: only that model, with the same settings, when there
  is enough memory, at most three failed tries. Stop, idle unload and a computer restart do not bring it back.
- While a hand-opened model is in use, requests cannot start another chat model beside it (they get 404). This needs
  the `only:...` profiles in the llama-swap config, see the README.

### Changed
- The memory estimate for DeepSeek V4.1 Flash outside its expert cache is 18 GB instead of 24 GB (measured).

## 1.0.24 — 2026-12-25

### Changed
- Memory, model and disk sizes are shown in GB (1000-based), like the system monitor. Used memory is now total minus
  available, so used and free add up to the total. Memory checks and API values are still in GiB.

## 1.0.23 — 2026-12-25

### Changed
- DeepSeek V4.1 Flash now starts with its DSpark drafter when the drafter file is on disk. An existing selection
  is not rewritten: pick another model on the card, then DeepSeek again.
- The default expert cache (`stream_cache_gb`) is 72 GB instead of 64 GB.
- The memory check counts the drafter (5 GB more).

## 1.0.22 — 2026-12-24

### Added
- Home shows the peak tokens per second of each loaded model. It is kept per card and model file, and survives
  restarts.

## 1.0.21 — 2026-12-24

### Changed
- The Gufo card's model is now called `Default` instead of `qwen4-gufo`, because the model behind it is picked on
  the card. Rename the entry in your llama-swap config and keep `qwen4-gufo` in its `aliases` (and as an extra
  `--served-model-name`), so existing clients keep working.

## 1.0.20 — 2026-12-24

### Added
- DeepSeek V4.1 Flash on the Gufo card: larger than memory, so its experts are streamed from the SSD through a
  fixed cache (`stream_cache_gb` in the definitions). Memory checks use the cache size, not the file size.
- `deploy/gufo-serve.sh` stops Gufo when free memory stays below `GUFO_MIN_FREE_GB` (default 12 GB), so a second
  model cannot freeze the desktop.

## 1.0.19 — 2026-12-24

### Changed
- "System and apps" is light blue in the memory bar, and so is its label.

## 1.0.18 — 2026-12-24

### Fixed
- Live tokens per second read too low on short answers: samples in which generation started or stopped
  partway no longer pull the average down.
- System resource tiles on Home share one row on wide screens.

## 1.0.17 — 2026-12-24

### Added
- **Home page** at `/`: CPU, GPU, temperature and RAM tiles, the memory bar, loaded models with their live
  tokens per second, a 10-minute speed chart, a 14-day generated-token chart and the API address list.
- `GET /api/usage`, fed every 2 seconds from each open model's own `/slots` and `/metrics`. Daily totals are
  kept for 30 days in `backend/data/usage.json`. Models without token counters are marked as estimates (≈).
- Runner Control models now start with `--metrics`.

### Changed
- The Farm page moved off `/` and stays at `/farm`. Memory slices in `/api/farm/status` now carry an `id`,
  and each model keeps the same colour in the bar, the list and the charts.

### Removed
- The GGUF Inspector page and `GET /api/gguf/metadata/{file}`. `/inspector` redirects to Home.

## 1.0.16 — 2026-12-24

### Added
- **API addresses in Settings.** Address, model name and on/off state of Farm, NPU and running Runner
  Control models and of services with a known address, in one list, with copy buttons. Models that are off are listed too.
- `EXTRA_API_ADDRESSES` in `backend/.env` adds your own proxy addresses to that list.

## 1.0.15 — 2026-12-24

### Changed
- The Gufo card's model list also looks in `~/Downloads`, so models downloaded with the browser show up
  there without being moved.

## 1.0.14 — 2026-12-24

### Added
- **Model picker on the Gufo card.** It lists the models on this computer that Gufo can really open:
  its built-in models and [Loom](https://huggingface.co/loom-fun) packages whose files are complete on
  disk and fit in memory. New downloads show up within 30 seconds; the catalog is refreshed once a day.
- Picking a Loom package checks its files and links them into Gufo's model folder, so no weights are
  downloaded or copied. The card shows the progress and any error.
- `deploy/gufo-serve.sh` starts Gufo with the picked model. The choice is kept in its own file, so
  changing it never touches the llama-swap config or the other models.

### Changed
- The main and Gufo models can run together (needs the llama-swap groups shown in the README). The
  deep model still closes both.
- Farm definitions: new optional `gufo` section, and `"engine": "gufo"` on one model item.

## 1.0.13 — 2026-12-24

### Added
- **Gufo card.** The Farm can run the main model on the [Gufo](https://github.com/gufo-org/gufo) engine
  (Strix Halo only) through the `qwen4-gufo` entry of the llama-swap config. Only one of the main,
  Gufo and deep models runs at a time.
- Farm definitions: `fixed_model` hides the model picker of a card, and `swap_partners` also
  accepts a list of models.

## 1.0.12 — 2026-12-23

### Added
- **ComfyUI card.** The Farm's "Image and video" card is now named ComfyUI and, while it runs, has
  an "Open interface" button (shown only on this computer). Any item can set an optional `url`.
- **GGUF Hub sorting.** Sort by most downloaded, most liked or newest, and show only models that fit
  this machine (the smallest version takes at most 75% of memory). File size range is shown.

## 1.0.11 — 2026-12-23

### Added
- **New models appear by themselves.** The LM Studio folder (`MODEL_SOURCE_DIRS`) is scanned every
  30 seconds and new models are symlinked into the models folder. Incomplete split models are
  skipped. A model you delete in the panel stays hidden (listed in
  `backend/data/hidden_models.json`; remove its line to get it back).

## 1.0.10 — 2026-12-23

### Added
- **Editable settings.** Default language, memory safety margin, Runner default context / GPU
  layers, idle auto-unload and startup preset can be changed on the Settings page (stored in
  `backend/data/settings.json`). Host, port, paths and secrets stay read-only.
- **Model delete and disk usage** on the Settings page. Deleting asks you to type the model name,
  removes only the link when the model is a symlink, and is refused while the model is in use.
- **Connect** button on every running model (Farm, NPU, Runner): base URL, model name and a
  copyable `curl` example.
- **Why did it fail?** Farm and NPU cards show the last error and a "Show log" link.
- **Idle auto-unload** for Runner models (off by default; never unloads when activity is unknown).
- **Startup preset** (none by default; skipped when anything is already running).
- **Try boxes** on the speech recognition, voice and OCR cards while the service is running.

## 1.0.9 — 2026-12-23

### Changed
- **Farm is the home page.** The Model Hub page is gone (it duplicated Runner Control).
- **Parameter Studio merged into Runner Control.** Presets are a section of Runner Control;
  `/studio` redirects to `/runner`.
- **Runner models survive a panel restart.** They run as transient systemd user units
  (`llama-runner-<port>.service`) with a memory cap and are rediscovered on startup. "Stop all" and
  shutdown no longer stop them; only an explicit Stop does. Falls back to plain subprocesses when
  the systemd user manager is not available.
- Farm card definitions moved to `backend/app/farm_defaults.json`; an optional file named by
  `FARM_DEFINITIONS_FILE` replaces them.

### Added
- **Memory check everywhere a model is loaded** (Runner Control, Arena, Farm share one check).
  Runner Control offers "Start anyway".
- **Playground and Arena can talk to Farm and NPU models** that are already running (proxied by
  the backend; selecting one never loads or swaps a model).

### Fixed
- Runner Control parameters were ignored when starting a model.
- A model that was slow to load could be started a second time and left running unseen.
- Model and preset names with `..` or absolute paths are rejected.
- `backend/app/models/schemas.py` was missing from the repository (ignored by a too-broad rule).

## 1.0.8 — 2026-12-23

### Added
- **NPU model card on the Farm page.** Runs a small model on the AMD Ryzen AI NPU through
  FastFlowLM (`flm serve`), so the GPU stays free. Pick an installed NPU model, start and stop it;
  it goes through the same memory check, gets its own slice in the memory bar and is stopped by
  "Close all". OpenAI-compatible address: `http://127.0.0.1:52625/v1`.
- `FLM_BIN` setting to point at the `flm` binary (default: `flm` on PATH, then Lemonade's copy).
- The model runs as a transient systemd user unit (`model-farm-npu.service`), so it survives a
  panel restart.

## 1.0.7 — 2026-12-23

### Security
- **Password for other devices.** This machine (127.0.0.1 / ::1) never needs a password. Other
  devices must sign in with `AUTH_PASSWORD` from `backend/.env`; while it is empty, remote access
  is refused (403). Session cookie is HttpOnly and SameSite=Strict; failed sign-ins are rate limited.
- Requests from other web sites are refused (Origin must match Host), which blocks cross-site
  requests and DNS rebinding against the local panel.
- Fixed a path traversal in the page fallback that could read files outside `frontend/dist`.
- `/docs`, `/redoc` and `/openapi.json` need a session for remote devices.

### Fixed
- Model Hub was empty and Arena could not list models (wrong API path).
- Farm preset captions described a search model that no longer exists.
- Unknown addresses now show a "page not found" screen instead of silently going home.
- GGUF Inspector shows a quant label from the file name when the file type is unknown.
- GGUF Hub download counts use thousands separators.

## 1.0.6 — 2026-12-23

### Added
- **Two languages: English (default) and Turkish.** `EN | TR` switch in the top bar; the choice is
  kept in the browser. All pages, buttons, messages and Farm card names are translated.
- The API answers in the language of the `X-Lang` request header (`en` or `tr`; anything else is
  English): error messages, Farm card names and memory labels.

### Changed
- Messages produced outside a request (live terminal, WebSocket log stream, background job errors)
  are English only.
- README screenshots retaken with the English interface.

## 1.0.5 — 2026-12-22

First release in this repository.

### Added
- **Farm page**: start/stop cards for llama-swap models, speech (STT/TTS) and ComfyUI services;
  per-card model picker; stacked memory bar; free-memory check before start; one-click layouts.
- Farm shows models started in Runner Control on their own card (stoppable from there); unmatched
  runner processes are listed separately; "stop all" also stops runner processes.
- GGUF Hub: most-downloaded GGUF repos from Hugging Face on open, search by name, direct links.
- Selectable speech-recognition model, OCR card, fast TTS (Supertonic) card.
- Backend tests (`backend/tests`).

### Changed
- Runner Control: "Active processes" (with Stop) moved to the top of the page.
- Model lists hide `mmproj` files and the extra parts of split GGUF files; names shown without
  extension.

### Fixed
- GGUF Inspector showed no content: the metadata reader no longer depends on `GGUFReader`
  (incompatible with current numpy); it reads the header directly.
- GGUF Inspector crashed on click because of missing icon imports.
- Hugging Face search returned an error on every query.
- `systemctl --user` calls failed silently when the app runs as a system service.
- Restarting the manager no longer stops models it did not start (llama-swap, LM Studio).
