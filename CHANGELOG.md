# Changelog

All notable changes to the Audio Segmentation GUI are documented here.

## [Unreleased]

### Added
- **Inline job progress cards** — Progress bar with status messages now appears directly in the current view (Upload, Generate, Mix) instead of only in the Jobs tab (#5)
- **Button loading states** — Action buttons show a spinner and stay disabled while jobs are running (#5)
- **Cold start feedback** — SAM Audio separation shows "cold start may take a few minutes" message with pulsing progress bar animation (#5)
- **Status messages** — Human-readable descriptions at each processing stage (e.g., "Running Demucs model...", "Generating speech...") replace bare percentages in the Jobs view (#5)
- **Audio chunking for long files** — SAM Audio now splits files >45 seconds into 30s chunks with 5s overlap and linear crossfade, preventing GPU OOM errors (#3)
- **SAM Audio span passthrough** — Non-overlapping chunks in span-based separation pass through as silence instead of running unnecessary inference (#3)

### Fixed
- **TTS voice IDs** — Replaced invalid voice IDs with real `minimax/speech-02-turbo` voices (e.g., `English_ManWithDeepVoice`, `English_CalmWoman`) (#3)
- **TTS/generation jobs not visible** — Jobs now appear in the library immediately on completion; WebSocket broadcasts final status correctly (#4)
- **WebSocket toast spam** — Terminal job states (completed/failed) are now sent only once per WebSocket connection (#4)
- **SAM Audio tensor shape errors** — Fixed `IndexError` from 1D tensors in crossfade by normalizing all outputs to 2D `(channels, samples)` (#3)
- **SAM Audio autocast on CPU** — `torch.autocast("cuda")` is now conditional, falling back to `nullcontext()` on non-CUDA devices (#3)
- **SAM Audio Modal endpoint** — Baked model weights into container image, added `span_predictor=None` to skip unused model, upgraded to A100-80GB (#1, #2)

### Changed
- **GPU upgrade** — SAM Audio Modal endpoint upgraded from A100-40GB to A100-80GB for better headroom on long audio (#3)
