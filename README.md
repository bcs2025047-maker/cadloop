# Cadloop

AI-powered CAD generation platform.
## Showcase

![CadLoop 3D Workbench UI](docs/workbench_ui.png)

| Clevis Mount (`job_95953e44`, iter 1) | Stepped Shaft Collar (`job_f9cf346c`, iter 3) |
| :---: | :---: |
| ![Clevis Mount Multi-View](docs/clevis_mount_multiview.png) | ![Stepped Shaft Collar Multi-View](docs/stepped_shaft_collar_multiview.png) |
## Architecture

- Backend: FastAPI
- Sandbox: CadQuery, Trimesh, PyVista
- Frontend: React, TypeScript, Three.js
- AI: Gemini / OpenRouter

## Backend Setup

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

API documentation:
http://127.0.0.1:8000/docs

## Sandbox

```powershell
cd sandbox
docker build -t cadloop-sandbox .
```

## Environment

Copy `.env.example` to `.env` and configure your API keys.
Never commit `.env`.

## Benchmark Results

Evaluated against cached Docker-compiled CadQuery ground-truth solids (`n_points=4096` uniform surface samples for symmetric Chamfer distance; `max_grid_dim=36` voxel grid, ~2 mm pitch, for 3D volumetric IoU; canonical 90° SO(3) rotation check enabled).

- **Pass Rate:** 5/5 (100.0%)
- **Avg Iterations:** 1.6
- **Avg Chamfer Distance:** 0.2161 mm
- **Avg 3D Voxel IoU:** 1.0

| Case | Difficulty | Job ID | Passed | Iters | Chamfer (mm) | 3D IoU | Max BBox Err (mm) | Vol Err (%) | Watertight | Rot. Aligned | Time (s) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `l_bracket` | easy | `8b04f420` | Yes | 1 | 0.0 | 1.0 | 0.0 | 0.0 | Yes | No | 0.0* |
| `bolt_flange` | easy-medium | `5b06476f` | Yes | 2 | 0.3421 | 1.0 | 0.0 | 0.0 | Yes | No | 0.0* |
| `sensor_box` | medium | `997fc646` | Yes | 1 | 0.4533 | 1.0 | 0.0 | 0.0 | Yes | No | 82.3† |
| `stepped_shaft_collar` | medium-hard | `f9cf346c` | Yes | 3 | 0.2393 | 1.0 | 0.0 | 0.0 | Yes | No | 247.1† |
| `clevis_mount` | hard | `95953e44` | Yes | 1 | 0.046 | 1.0 | 0.0 | 0.0 | Yes | No | 390.7 |

*\*Evaluated via `--eval-job` from previously generated STLs (`0.0s` generation timer in the summary run). `l_bracket` matched its cached reference script (`0.0 mm` Chamfer); `bolt_flange` self-healed a `cq.math` compile error on iteration 1 and was scored from its iteration 2 STL.*
*†Live generation times preserved from the initial Phase 4 run (recorded as `0.0s` when later merged via `--eval-job`). Minor non-zero Chamfer distances (`0.046–0.4533 mm`) with `0.0%` volume error reflect surface-sampling variance across differing triangle tessellations; `~2 mm` voxel pitch masks sub-millimeter edge differences in IoU.*

