# SynapseS1

Offline-first **text-to-3D** desktop app. You type a prompt, a local Dockerized
[TRELLIS](https://huggingface.co/microsoft/TRELLIS-text-base) sidecar generates a
textured GLB, and the app packages printable **STL / PLY** derivatives — all on your
own machine, no cloud calls during generation.

- **Frontend**: React 18 + Vite + Zustand
- **Desktop shell**: Electron
- **Backend**: FastAPI + Uvicorn
- **Generation**: Docker TRELLIS sidecar → textured GLB → STL/PLY in `data/outputs/`

> **Platform:** Windows 10/11 only. The installer and launchers are PowerShell/batch
> based. macOS/Linux are not supported.

---

## Quick Start (Windows)

1. **First run on a clean PC** — double-click **`INSTALL.bat`**. It auto-installs
   Python 3.12, Node.js LTS, and Docker Desktop via `winget`, guides you through the
   NVIDIA driver if one is missing, builds the TRELLIS Docker image, and starts the app.
2. **Daily use** — double-click **`LAUNCH.bat`**.

The **first** launch downloads the TRELLIS model (~2.5 GB) and builds the Docker
image. Budget **30–60 minutes** for the very first boot depending on your connection;
subsequent launches start in seconds.

## Requirements

- Windows 10/11
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) with the WSL2 backend
- An **NVIDIA GPU** + up-to-date driver (generation runs in CUDA inside the container)
- ~15 GB free disk (Docker base image + model cache under `data/docker/huggingface/`)
- Internet access on first run (model + image download)

`INSTALL.bat` handles Python/Node/Docker automatically. If `winget` is unavailable on
your machine, install [App Installer](https://aka.ms/getwinget) from the Microsoft
Store first.

## Manual / developer setup

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt
npm install
```

Run pieces individually:

- `python forge_backend.py` — backend only (http://127.0.0.1:8000)
- `npm run dev` — frontend only (http://127.0.0.1:5173)
- `npm run electron` — desktop shell (starts backend + frontend)
- `docker compose -f docker-compose.trellis.yml up -d` — TRELLIS sidecar (http://127.0.0.1:8567)

## Configuration

The app runs fully on localhost by default. Useful overrides:

| Variable | Purpose | Default |
| --- | --- | --- |
| `VITE_API_BASE` | Frontend → backend base URL | `http://127.0.0.1:8000` |
| `SYNAPSES1_PUBLIC_URL` | Backend-generated output URLs | `http://127.0.0.1:8000` |
| `SYNAPSES1_TRELLIS_URL` | Sidecar endpoint | `http://127.0.0.1:8567` |
| `SYNAPSES1_TRELLIS_MODEL` | Hugging Face model id | `microsoft/TRELLIS-text-base` |

## Validation

```powershell
npm run check   # TypeScript typecheck + frontend test + Python unit tests
npm run build   # typecheck + Vite production build
```

## Troubleshooting

- **`TRELLIS OFFLINE` in the UI / generate disabled** — the sidecar container isn't
  ready. Make sure Docker Desktop is running and re-run `LAUNCH.bat`; the first build
  can take a while. Check `docker logs synapses1-trellis-sidecar`.
- **Backend offline** — start it with `python forge_backend.py` or relaunch the app.
- **Logs** live under `data/logs/`: `install.log`, `launch.log`, `backend.log`,
  `electron_session.log`. Generated artifacts land in `data/outputs/`.

## License

MIT — see [`LICENSE`](LICENSE). Third-party and model credits are in
[`CODE_ATTRIBUTION.md`](CODE_ATTRIBUTION.md).
