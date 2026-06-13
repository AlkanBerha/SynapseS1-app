# SynapseS1 — Attribution & Licensing

SynapseS1 is released under the **MIT License** (see [`LICENSE`](LICENSE)). This
document credits the third-party software and model weights the project builds on.

## Project

- **SynapseS1** — offline-first, text-to-3D desktop app (React + Vite + Electron
  frontend, FastAPI backend, Docker TRELLIS sidecar for generation).
- **License**: MIT.

## AI model

### microsoft/TRELLIS-text-base
- **Provider**: Microsoft (via Hugging Face)
- **License**: MIT
- **Purpose**: text-conditioned 3D asset generation (textured GLB output)
- **URL**: https://huggingface.co/microsoft/TRELLIS-text-base
- **Notes**: Weights are **not** bundled. They are downloaded from Hugging Face on
  first run into `data/docker/huggingface/`. The companion text encoder
  (`openai/clip-vit-large-patch14`, MIT-style terms) is fetched the same way.

## Python dependencies

Host backend (`requirements.txt`): **FastAPI** (MIT), **Uvicorn** (BSD-3-Clause),
**httpx** (BSD-3-Clause), **NumPy** (BSD-3-Clause), **SciPy** (BSD-3-Clause),
**trimesh** (MIT), **scikit-image** (BSD-3-Clause), **python-multipart** (Apache-2.0),
**psutil** (BSD-3-Clause), **nvidia-ml-py** (BSD-3-Clause).

TRELLIS sidecar image (`requirements_trellis_sidecar*.txt`, runs in Docker):
**PyTorch / torchvision** (BSD-style, Meta), **transformers / accelerate /
safetensors / huggingface_hub** (Apache-2.0, Hugging Face), **sentencepiece**
(Apache-2.0), **Pillow** (HPND/PIL), plus the TRELLIS source installed in-container.

## JavaScript / TypeScript dependencies

**React** (MIT), **Electron** (MIT), **Three.js** (MIT),
**@react-three/fiber** & **@react-three/drei** (MIT), **three-bvh-csg** (MIT),
**zustand** (MIT), **lucide-react** (ISC), **Vite** (MIT), **TailwindCSS** (MIT),
**TypeScript** (Apache-2.0).

## Compliance notes

- Keep upstream copyright/license notices when redistributing dependencies.
- TRELLIS weights are governed by Microsoft's model terms; download them yourself
  from Hugging Face (the app does this automatically) rather than redistributing them.
- NVIDIA GPU drivers / CUDA runtime are provided by the user's system or the Docker
  base image; they are not redistributed by this project.

---

*This document is informational, not legal advice. For commercial deployment,
review each dependency's license and consult counsel if needed.*
