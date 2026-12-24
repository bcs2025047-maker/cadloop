# Cadloop

AI-powered CAD generation platform.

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
