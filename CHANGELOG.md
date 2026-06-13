# Changelog

All notable changes to this project are documented here.

## [2.4.0] — 2026-06-13

First public release. This version finalizes the move to a single, local,
Docker-based generation pipeline and removes the legacy code paths.

### Changed
- **Sole generation path is the Docker TRELLIS sidecar**: prompt → sidecar →
  textured GLB → STL/PLY derivatives in `data/outputs/`. No cloud calls during
  generation.
- Simplified the model surface to a single **TRELLIS 4GB Optimized** pipeline; the
  in-app model selector was removed.
- Streamlined the generation status card to a clean progress + elapsed-time view.

### Removed
- Ollama, OpenSCAD, WSL transport, and the old CAD DSL / OpenSCAD generation
  pipeline (including the `cad_dsl.py` and `structured_generation.py` modules and
  the unused `preset_manager.py`).
- Dead UI: the code viewer, engineering-plan panel, and advanced/style settings.
- Stale endpoints (`/generation/{id}/code`, `/check_manifold`) and the unused
  multi-model registry entries.

### Added
- One-click Windows first-run installer (`INSTALL.bat`) that provisions
  Python/Node/Docker via `winget` and a daily launcher menu (`LAUNCH.bat`).
- MIT `LICENSE`, refreshed `README.md`, and `CODE_ATTRIBUTION.md`.

### Fixed
- Offline model download reliability (HF offline mode + cross-repo checkpoint
  prewarm) for restrictive networks.
