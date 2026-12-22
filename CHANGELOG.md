# Changelog

Every change bumps the version and gets a `vX.Y.Z` tag.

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
